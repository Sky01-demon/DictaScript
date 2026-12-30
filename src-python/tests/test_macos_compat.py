"""Cross-platform & macOS compatibility tests for DictaScript Python backend."""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from rpa_backend import (  # noqa: E402
    fsops,
    officeops,
    platform_utils,
    procops,
    pyops,
    sysops,
    uia,
    windows,
)


class MacOSCompatTests(unittest.TestCase):
    def test_all_backend_modules_import_cleanly(self):
        modules = [
            "rpa_backend.platform_utils",
            "rpa_backend.common",
            "rpa_backend.sysops",
            "rpa_backend.procops",
            "rpa_backend.windows",
            "rpa_backend.dialogs",
            "rpa_backend.fsops",
            "rpa_backend.desktop_ops",
            "rpa_backend.uia",
            "rpa_backend.pyops",
            "rpa_backend.browser",
            "rpa_backend.page_probe",
            "rpa_backend.ai",
            "rpa_backend.scheduler",
            "rpa_backend.officeops",
            "rpa_backend.imageocr",
            "rpa_backend.screen_overlay",
            "rpa_backend.dbops",
            "rpa_backend.mailops",
        ]
        for mod in modules:
            with self.subTest(module=mod):
                loaded = importlib.import_module(mod)
                self.assertIsNotNone(loaded)

    def test_app_data_dir_respects_platform_and_env(self):
        old = os.environ.get("APPDATA")
        try:
            os.environ.pop("APPDATA", None)
            d = platform_utils.get_app_data_dir()
            if sys.platform == "darwin":
                self.assertTrue(d.endswith(os.path.join("Library", "Application Support", "free-rpa")))
            os.environ["APPDATA"] = "/tmp/dictascript-test-appdata"
            self.assertEqual(platform_utils.get_app_data_dir(), "/tmp/dictascript-test-appdata/free-rpa")
        finally:
            if old is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = old

    def test_system_info_and_run_command(self):
        info = sysops.system_info()
        self.assertTrue(info["hostname"])
        self.assertGreater(info["cpus"], 0)
        self.assertGreater(info["totalMemoryGb"], 0)
        res = sysops.run_command("echo dictascript_macos_ok")
        self.assertEqual(res["exitCode"], 0)
        self.assertIn("dictascript_macos_ok", res["stdout"])

    def test_cursor_pos_returns_int_tuple(self):
        x, y = sysops.cursor_pos()
        self.assertIsInstance(x, int)
        self.assertIsInstance(y, int)

    @unittest.skipUnless(sys.platform == "darwin", "macOS pbcopy/pbpaste round-trip")
    def test_clipboard_roundtrip_macos(self):
        original = sysops.clipboard_read()
        marker = "dictascript-macos-clipboard-test-ok"
        try:
            wr = sysops.clipboard_write(marker)
            self.assertTrue(wr.get("success"))
            self.assertEqual(sysops.clipboard_read(), marker)
        finally:
            sysops.clipboard_write(original)

    def test_procops_list_and_start_wait(self):
        listed = procops.list_processes()
        self.assertTrue(listed["success"])
        self.assertGreater(len(listed["processes"]), 0)
        sample = listed["processes"][0]
        self.assertIn("ProcessName", sample)
        self.assertIn("Id", sample)
        self.assertIn("memMB", sample)

        if sys.platform != "win32":
            started = procops.start("/bin/echo", args="hello", wait_for_exit=True)
            self.assertTrue(started["success"])
            self.assertEqual(started.get("exitCode"), 0)

    def test_pyops_detect_python(self):
        det = pyops.detect("auto")
        self.assertTrue(det.get("ok"), f"detect_python failed: {det}")
        self.assertTrue(det.get("version"))
        self.assertTrue(os.path.isfile(det["exePath"]))

    def test_fsops_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "hello.txt")
            fsops.write_file(p, "你好 DictaScript")
            self.assertTrue(fsops.exists(p)["exists"])
            read_res = fsops.read_file(p)
            self.assertEqual(read_res, "你好 DictaScript")
            fsops.delete(p)
            self.assertFalse(fsops.exists(p)["exists"])

    @unittest.skipIf(sys.platform == "win32", "non-Windows platform guard check")
    def test_windows_only_components_return_structured_errors(self):
        with self.assertRaises(uia.UiaError) as ctx:
            uia._ensure_com()
        self.assertEqual(ctx.exception.code, "unsupported_platform")
        self.assertIn("暂不支持", ctx.exception.message)

        with tempfile.NamedTemporaryFile(suffix=".docx") as tf:
            try:
                officeops.word_to_pdf(tf.name)
            except officeops.OfficeError as exc:
                self.assertIn(exc.code, ("unsupported_platform", "word_to_pdf_failed"))

    @unittest.skipUnless(sys.platform == "darwin", "macOS window helpers check")
    def test_windows_module_safe_on_macos(self):
        wins = windows.list_windows()
        self.assertIsInstance(wins, list)
        with self.assertRaises(windows.WindowError):
            windows.move_resize(1, 0, 0, 100, 100)


if __name__ == "__main__":
    unittest.main()

