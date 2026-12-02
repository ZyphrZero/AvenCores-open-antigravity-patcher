import contextlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from patcher.ide.commands import run_ide_command
from patcher.ide.discovery import get_ag_version
from patcher.ide.patcher import apply_patches, do_patch, do_restore, is_already_patched
from patcher.utils.atomic import atomic_write_text


ORIGINAL = (
    "// " + "test fixture " * 400 + "\r\n"
    "class Auth {async confirmUserForService(t){"
    "if(this._cloudCodeMainService.resetIsTierGCPTos(),this._productService.isGoogleInternal)"
    '{return "internal"}return "external"}}\r\n'
)


class IdeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = self.root / "out" / "main.js"
        self.target.parent.mkdir()
        self.target.write_bytes(ORIGINAL.encode("utf-8"))
        (self.root / "product.json").write_text('{"ideVersion":"2.9.0"}', encoding="utf-8")
        (self.root / "package.json").write_text('{"version":"1.107.0"}', encoding="utf-8")
        for name, value in (("_ide_cache_dirs", []), ("resign_macos_bundle", None)):
            p = patch("patcher.ide.patcher." + name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_patch_repeat_and_restore_preserve_original_bytes(self):
        original = self.target.read_bytes()
        self.assertTrue(do_patch(str(self.target), interactive=False))
        patched = self.target.read_bytes()
        self.assertNotEqual(original, patched)
        self.assertTrue(is_already_patched(patched.decode("utf-8")))
        self.assertEqual(patched.count(b"\r\n"), original.count(b"\r\n"))
        backup = Path(str(self.target) + ".bak")
        self.assertEqual(backup.read_bytes(), original)
        before = self.target.stat().st_mtime_ns
        self.assertTrue(do_patch(str(self.target), interactive=False))
        self.assertEqual(before, self.target.stat().st_mtime_ns)
        self.assertEqual(backup.read_bytes(), original)
        self.assertTrue(do_restore(str(self.target), interactive=False))
        self.assertEqual(self.target.read_bytes(), original)

    def test_app_update_keeps_old_backup_and_backs_up_new_original(self):
        self.assertTrue(do_patch(str(self.target), interactive=False))
        updated = ORIGINAL.replace("external", "new release")
        self.target.write_bytes(updated.encode("utf-8"))
        self.assertTrue(do_patch(str(self.target), interactive=False))
        self.assertEqual(Path(str(self.target) + ".bak").read_bytes(), updated.encode("utf-8"))
        archives = list(self.target.parent.glob("main.js.bak.*"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(archives[0].read_bytes(), ORIGINAL.encode("utf-8"))
        self.assertTrue(do_restore(str(self.target), interactive=False))
        self.assertEqual(self.target.read_bytes(), updated.encode("utf-8"))

    def test_unknown_build_is_unchanged_and_has_no_backup(self):
        self.target.write_bytes(b"unknown build\r\n")
        with patch("patcher.ide.patcher.handle_patch_failure") as failure:
            self.assertFalse(do_patch(str(self.target), interactive=False))
            failure.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b"unknown build\r\n")
        self.assertFalse(Path(str(self.target) + ".bak").exists())

    def test_restore_rejects_backup_from_another_release(self):
        self.assertTrue(do_patch(str(self.target), interactive=False))
        updated = ORIGINAL.replace("external", "new release").encode("utf-8")
        self.target.write_bytes(updated)
        self.assertFalse(do_restore(str(self.target), interactive=False))
        self.assertEqual(self.target.read_bytes(), updated)

    def test_failed_atomic_replace_keeps_original_and_cleans_temporary(self):
        with patch("patcher.utils.atomic.os.replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                atomic_write_text(str(self.target), "changed")
        self.assertEqual(self.target.read_bytes(), ORIGINAL.encode("utf-8"))
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_version_comes_from_selected_product_instead_of_vscode(self):
        self.assertEqual(get_ag_version(str(self.target)), ("2.9.0", True))

    def test_patch_only_changes_auth_check(self):
        unrelated = "const other = this._productService.isGoogleInternal;"
        patched, results = apply_patches(ORIGINAL + unrelated)
        self.assertTrue(all(result["Applied"] for result in results))
        self.assertTrue(patched.endswith(unrelated))
        self.assertEqual(
            patched.replace(
                "resetIsTierGCPTos(),true",
                "resetIsTierGCPTos(),this._productService.isGoogleInternal",
            ),
            ORIGINAL + unrelated,
        )

    def test_direct_commands_report_status_and_restore(self):
        path = str(self.root)
        self.assertEqual(run_ide_command(["--check-ide", path]), 1)
        self.assertEqual(run_ide_command(["--patch-ide", path]), 0)
        self.assertEqual(run_ide_command(["--check-ide", path]), 0)
        self.assertEqual(run_ide_command(["--restore-ide", path]), 0)
        self.assertEqual(run_ide_command(["--check-ide", path]), 1)

    def test_missing_target_does_not_fall_back_to_another_installation(self):
        self.assertEqual(run_ide_command(["--patch-ide", str(self.root / "missing")]), 2)

    def test_legacy_arguments_still_use_menu(self):
        self.assertIsNone(run_ide_command([str(self.root)]))


if __name__ == "__main__":
    unittest.main()
