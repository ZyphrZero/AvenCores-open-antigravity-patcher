import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from patcher.agy import patcher as agy_mod
from patcher.ide.backend import (
    _loader_transform,
    bundle_status,
    patch_bundle,
    restore_bundle,
    transform_backend,
)
from patcher.vscode.patcher import _apply_part1


BACKEND = (
    b"MZ" + b"\x00" * 100
    + bytes.fromhex("80780800743b488b54247048895060")
    + b"\x00" * 100
    + bytes.fromhex("4885c00f8411223344807808000f8544010000")
    + b"\x00" * 100
)

CLI_X64_MULTI = (
    b"\x90" * 32
    + bytes.fromhex("4885c00f844e010000807808000f8544010000")
    + b"\x90" * 32
    + bytes.fromhex("4885c90f841e020000807908000f85140200004889c8")
    + b"\x90" * 32
    + bytes.fromhex("493b66100f86f3010000554889e54883ec684885c00f84dc010000488b4830904885c90f84ce010000")
    + b"\x90" * 32
)

CLI_ARM64_1522 = (
    b"\x00" * 32
    + bytes.fromhex("210100b5400100b4022040392201003710000094")
    + b"\x00" * 32
    + bytes.fromhex("400900b4082040390809003708a444a9")
    + b"\x00" * 32
    + bytes.fromhex("900b40f9ff6330eba90e0054fe0f18f8fd831ff8fd2300d1800d00b4020c43a9420d00b4")
    + b"\x00" * 32
)

LOADER = (
    "async function acquire(a){let {targetPathOverride:t}=a;"
    'let la=t!=null?t:Ac(),ua=(0,pa.dirname)(la);return "download";}'
    "// [INSTALL] Initializing update check."
)


class BackendTests(unittest.TestCase):
    def test_both_backend_checks_are_patched_and_size_is_preserved(self):
        result, state, gates = transform_backend(BACKEND)
        self.assertEqual(state, "unpatched")
        self.assertEqual(len(gates), 2)
        self.assertEqual(len(result), len(BACKEND))
        again, state, gates = transform_backend(result)
        self.assertEqual(state, "patched")
        self.assertEqual(gates, [])
        self.assertEqual(again, result)

    def test_old_cli_patch_alone_is_partial(self):
        partial = BACKEND.replace(bytes.fromhex("807808000f85"), bytes.fromhex("4885c0900f85"))
        result, state, gates = transform_backend(partial)
        self.assertEqual(state, "partial")
        self.assertEqual(len(gates), 1)
        self.assertEqual(transform_backend(result)[1], "patched")

    def test_unknown_backend_is_rejected(self):
        with self.assertRaises(LookupError):
            transform_backend(b"unknown build")

    def test_loader_is_idempotent_and_rejects_ambiguous_target(self):
        first = _loader_transform(LOADER.encode())
        self.assertNotEqual(first, LOADER.encode())
        self.assertEqual(_loader_transform(first), first)
        self.assertEqual(_apply_part1(LOADER + LOADER)[1], "not-found")

    @unittest.skipUnless(shutil.which("node"), "Node is needed for the JavaScript behavior check")
    def test_loader_keeps_backed_up_binary_and_downloads_when_missing(self):
        content = _loader_transform(LOADER.encode()).decode()
        for files, expected in (
            (["backend", "backend.agybak"], "backend"),
            (["backend"], "download"),
            ([], "download"),
        ):
            script = (
                'const vm=require("vm");'
                'const context={pa:require("path"),Ac:()=>"backend",'
                f'require:()=>({{existsSync:p=>{json.dumps(files)}.includes(p)}})}};'
                "vm.createContext(context);"
                f"vm.runInContext({json.dumps(content)},context);"
                'context.acquire({targetPathOverride:"backend"}).then(v=>process.stdout.write(v));'
            )
            result = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout, expected)

    def test_bundle_round_trip_and_backup_preservation(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            main = base / "out" / "main.js"
            loader = base / "extensions" / "agy" / "vscode" / "extension.js"
            loader.parent.mkdir(parents=True)
            loader.write_bytes(LOADER.encode())
            binary = base / "agy.exe"
            binary.write_bytes(BACKEND)
            with contextlib.redirect_stdout(io.StringIO()), patch(
                "patcher.ide.backend.find_gemini_antigravity_binary", return_value=str(binary)
            ):
                self.assertTrue(patch_bundle(main))
                self.assertEqual(set(bundle_status(main).values()), {"patched"})
                self.assertTrue(patch_bundle(main))
                self.assertEqual(Path(str(binary) + ".agybak").read_bytes(), BACKEND)
                self.assertEqual(Path(str(loader) + ".vscodebak").read_bytes(), LOADER.encode())
                self.assertTrue(restore_bundle(main))
                self.assertEqual(binary.read_bytes(), BACKEND)
                self.assertEqual(loader.read_bytes(), LOADER.encode())

    def test_unknown_installer_leaves_backend_and_backups_untouched(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            loader = base / "extensions" / "agy" / "vscode" / "extension.js"
            loader.parent.mkdir(parents=True)
            loader.write_bytes(b"unknown installer")
            binary = base / "agy.exe"
            binary.write_bytes(BACKEND)
            with contextlib.redirect_stdout(io.StringIO()), patch(
                "patcher.ide.backend.find_gemini_antigravity_binary", return_value=str(binary)
            ):
                self.assertFalse(patch_bundle(base / "out" / "main.js"))
            self.assertEqual(binary.read_bytes(), BACKEND)
            self.assertFalse(Path(str(binary) + ".agybak").exists())

    def test_partial_patch_keeps_original_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            loader = base / "extensions" / "agy" / "vscode" / "extension.js"
            loader.parent.mkdir(parents=True)
            loader.write_bytes(LOADER.encode())
            binary = base / "agy.exe"
            partial = BACKEND.replace(bytes.fromhex("807808000f85"), bytes.fromhex("4885c0900f85"))
            binary.write_bytes(partial)
            backup = Path(str(binary) + ".agybak")
            backup.write_bytes(BACKEND)
            with contextlib.redirect_stdout(io.StringIO()), patch(
                "patcher.ide.backend.find_gemini_antigravity_binary", return_value=str(binary)
            ):
                self.assertTrue(patch_bundle(base / "out" / "main.js"))
            self.assertEqual(backup.read_bytes(), BACKEND)
            self.assertEqual(transform_backend(binary.read_bytes())[1], "patched")

    def test_agy_x64_and_arm64_multigate_partial_and_pristine_backup(self):
        with tempfile.TemporaryDirectory() as temp:
            x64_bin = Path(temp) / "agy_x64.exe"
            x64_bin.write_bytes(CLI_X64_MULTI)
            self.assertEqual(agy_mod.get_status(str(x64_bin))[0], "unpatched")

            # Simulate legacy CLI patcher having patched only CLI_GATE_X64 while leaving .agybak pristine
            bak = Path(str(x64_bin) + ".agybak")
            bak.write_bytes(CLI_X64_MULTI)
            legacy = CLI_X64_MULTI.replace(bytes.fromhex("807808000f85"), bytes.fromhex("4885c0900f85"))
            x64_bin.write_bytes(legacy)
            self.assertEqual(agy_mod.get_status(str(x64_bin))[0], "partial")

            with contextlib.redirect_stdout(io.StringIO()), patch.object(
                agy_mod, "_copy_to_user_bin", return_value=None
            ):
                agy_mod.do_patch_agy(str(x64_bin))
            self.assertEqual(agy_mod.get_status(str(x64_bin))[0], "patched")
            self.assertEqual(len(x64_bin.read_bytes()), len(CLI_X64_MULTI))
            self.assertEqual(bak.read_bytes(), CLI_X64_MULTI)

            # Verify ARM64 1.5.22+ multi-gate (w2 + w8 + EligibilityError)
            arm_bin = Path(temp) / "agy_arm64"
            arm_bin.write_bytes(CLI_ARM64_1522)
            self.assertEqual(agy_mod.get_status(str(arm_bin))[0], "unpatched")
            with contextlib.redirect_stdout(io.StringIO()), patch.object(
                agy_mod, "_copy_to_user_bin", return_value=None
            ):
                agy_mod.do_patch_agy(str(arm_bin))
            self.assertEqual(agy_mod.get_status(str(arm_bin))[0], "patched")
            self.assertEqual(len(arm_bin.read_bytes()), len(CLI_ARM64_1522))

    def test_agy_embedded_server_gate_and_pe_authenticode_detection(self):
        with tempfile.TemporaryDirectory() as temp:
            # BACKEND contains both MANAGER_GATE_X64 (embedded PersonalAuthValidator) and CLI_GATE_X64
            combo = Path(temp) / "agy_full.exe"
            combo.write_bytes(BACKEND)
            self.assertEqual(agy_mod.get_status(str(combo))[0], "unpatched")
            with contextlib.redirect_stdout(io.StringIO()), patch.object(
                agy_mod, "_copy_to_user_bin", return_value=None
            ):
                agy_mod.do_patch_agy(str(combo))
            self.assertEqual(agy_mod.get_status(str(combo))[0], "patched")
            self.assertEqual(transform_backend(combo.read_bytes())[1], "patched")

        # Verify PE64 SecurityDir (Authenticode) detection
        pe = bytearray(0x200)
        pe[:2] = b"MZ"
        pe[0x3C:0x40] = (0x80).to_bytes(4, "little")
        pe[0x80:0x84] = b"PE\x00\x00"
        pe[0x98:0x9A] = (0x20B).to_bytes(2, "little")  # PE32+
        self.assertFalse(agy_mod._has_pe_authenticode(bytes(pe)))
        sec_off = 0x98 + 112 + 4 * 8
        pe[sec_off:sec_off + 8] = (0x1000).to_bytes(4, "little") + (0x400).to_bytes(4, "little")
        self.assertTrue(agy_mod._has_pe_authenticode(bytes(pe)))


if __name__ == "__main__":
    unittest.main()
