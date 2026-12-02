import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from patcher import i18n
from patcher.utils import console


class I18nAndLayoutTests(unittest.TestCase):
    def setUp(self):
        self.prev_lang = i18n.get_lang()
        i18n.set_lang("en", persist=False)
        self.addCleanup(i18n.set_lang, self.prev_lang, False)

    def test_translate_and_toggle_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "OpenAGPatcher", "settings.json")
            with patch.dict(os.environ, {"OPEN_AG_CONFIG_PATH": cfg}, clear=False):
                self.assertEqual(i18n.get_lang(), "en")
                self.assertEqual(i18n.t("Hello", "你好"), "Hello")

                new_lang = i18n.toggle_lang(persist=True)
                self.assertEqual(new_lang, "zh")
                self.assertTrue(i18n.is_zh())
                self.assertEqual(i18n.t("Hello", "你好"), "你好")
                self.assertEqual(i18n.load_saved_lang(), "zh")

                back = i18n.toggle_lang(persist=True)
                self.assertEqual(back, "en")
                self.assertEqual(i18n.load_saved_lang(), "en")

    def test_init_i18n_priority_and_flag_stripping(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "settings.json")
            with patch.dict(
                os.environ,
                {"OPEN_AG_CONFIG_PATH": cfg, "OPEN_AG_LANG": "en"},
                clear=False,
            ):
                i18n.save_lang("en")
                # CLI --lang overrides env and saved config, while stripping language flags
                cleaned = i18n.init_i18n(["--lang", "zh-CN", "--check-ide", "/opt/ide"])
                self.assertEqual(cleaned, ["--check-ide", "/opt/ide"])
                self.assertEqual(i18n.get_lang(), "zh")

                cleaned2 = i18n.init_i18n(["--lang=en", "/opt/app"])
                self.assertEqual(cleaned2, ["/opt/app"])
                self.assertEqual(i18n.get_lang(), "en")

                cleaned3 = i18n.init_i18n(["--zh"])
                self.assertEqual(cleaned3, [])
                self.assertEqual(i18n.get_lang(), "zh")

                # Without CLI flags, OPEN_AG_LANG takes precedence over saved config
                i18n.save_lang("zh")
                i18n.init_i18n(["/some/path"])
                self.assertEqual(i18n.get_lang(), "en")

            # Without CLI or env, saved config wins over OS locale
            with patch.dict(os.environ, {"OPEN_AG_CONFIG_PATH": cfg}, clear=False):
                os.environ.pop("OPEN_AG_LANG", None)
                i18n.save_lang("zh")
                with patch.object(i18n, "detect_system_lang", return_value="en"):
                    i18n.init_i18n([])
                    self.assertEqual(i18n.get_lang(), "zh")

    def test_cjk_wide_character_frame_and_section_alignment(self):
        self.assertEqual(console._visible_len("ABC"), 3)
        self.assertEqual(console._visible_len("中文测试"), 8)
        self.assertEqual(console._visible_len("\x1b[32m中文\x1b[0m"), 4)

        expected_outer = console.BANNER_INNER_WIDTH + 2
        for lang in ("en", "zh"):
            i18n.set_lang(lang, persist=False)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                console.print_banner()
                console.print_menu_section(i18n.t("PATCH", "应用补丁 (PATCH)"))
                console.print_panel(
                    i18n.t("PATCH COMPLETE", "补丁修补完成"),
                    [
                        (i18n.t("Target", "目标文件"), "language_server.exe"),
                        (
                            i18n.t("Note", "超长路径截断测试"),
                            "very_long_value_" + "测试路径_" * 8,
                        ),
                    ],
                )
            for raw_line in buf.getvalue().splitlines():
                stripped = raw_line.strip()
                if not stripped:
                    continue
                # Every non-empty banner/section/panel line starts with 2 leading spaces + MENU_WIDTH columns
                self.assertEqual(
                    console._visible_len(raw_line),
                    2 + expected_outer,
                    f"Misaligned line in lang={lang}: {raw_line!r}",
                )


if __name__ == "__main__":
    unittest.main()
