"""macOS 录制器键盘布局读取的主线程保护：后台线程绝不调用 TIS/TSM，也不等待主线程。

不创建窗口、不注入任何鼠标键盘事件。
运行：.venv/bin/python -m unittest discover -s tests -p 'test_recorder_macos_keycode_guard.py' -v
"""
from __future__ import annotations

import contextlib
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rpa_backend import recorder as rec_mod  # noqa: E402


@unittest.skipUnless(sys.platform == "darwin", "macOS keycode context guard")
class MacKeycodeContextGuardTests(unittest.TestCase):
    def setUp(self):
        from pynput._util import darwin as pynput_darwin
        from pynput.keyboard import _darwin as pynput_keyboard_darwin

        self.pd = pynput_darwin
        self.kd = pynput_keyboard_darwin
        self.saved_cache = rec_mod._MAC_KEYCODE_CACHE["context"]

    def tearDown(self):
        rec_mod._MAC_KEYCODE_CACHE["context"] = self.saved_cache

    def _in_thread(self, fn):
        out: dict = {}

        def run():
            t0 = time.time()
            try:
                out["value"] = fn()
            except BaseException as exc:  # noqa: BLE001
                out["error"] = exc
            out["elapsed"] = time.time() - t0

        t = threading.Thread(target=run)
        t.start()
        t.join(5)
        self.assertFalse(t.is_alive(), "background keycode_context blocked")
        if "error" in out:
            raise out["error"]
        return out["value"], out["elapsed"]

    def test_guard_installed_on_both_pynput_modules(self):
        self.assertTrue(getattr(self.pd.keycode_context, "_dictascript_main_thread_guard", False))
        self.assertTrue(getattr(self.kd.keycode_context, "_dictascript_main_thread_guard", False))

    def test_background_thread_uses_cache_without_calling_tis(self):
        cached = (46, b"layout")
        rec_mod._MAC_KEYCODE_CACHE["context"] = cached

        def read():
            with self.kd.keycode_context() as ctx:
                return ctx

        value, elapsed = self._in_thread(read)
        self.assertEqual(value, cached)
        self.assertLess(elapsed, 1.0)

    def test_background_thread_without_cache_returns_empty_layout_quickly(self):
        rec_mod._MAC_KEYCODE_CACHE["context"] = None

        def read():
            with self.pd.keycode_context() as ctx:
                return ctx

        value, elapsed = self._in_thread(read)
        self.assertEqual(value, (0, None))
        self.assertLess(elapsed, 1.0)

    def test_main_thread_reads_real_layout_and_refreshes_cache(self):
        rec_mod._MAC_KEYCODE_CACHE["context"] = None
        with self.kd.keycode_context() as ctx:
            self.assertIsInstance(ctx, tuple)
            self.assertEqual(len(ctx), 2)
        self.assertIsNotNone(rec_mod._MAC_KEYCODE_CACHE["context"])


if __name__ == "__main__":
    unittest.main()
