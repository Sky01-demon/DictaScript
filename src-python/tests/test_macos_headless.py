"""剪贴板与文本输入的 macOS 无桌面测试。

子进程与 Quartz 全部替换为假实现：不读写剪贴板、不注入按键，也不需要 PyObjC，任意平台可跑。
运行：python -m unittest discover -s src-python/tests -p 'test_macos_headless.py' -v
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from rpa_backend import common, macos_ax  # noqa: E402


class ClipboardEncodingTests(unittest.TestCase):
    TEXT = "中文 😀\n第二行"

    def setUp(self):
        self.enterContext(mock.patch.multiple(common, IS_WINDOWS=False, IS_MACOS=True))
        # 从访达启动的 .app 没有 LANG / LC_*。
        self.enterContext(mock.patch.dict(os.environ, {"KEEP": "1"}, clear=True))
        self.run = self.enterContext(mock.patch.object(common.subprocess, "run"))

    def assert_utf8_env(self):
        env = self.run.call_args.kwargs["env"]
        self.assertEqual(env["LC_ALL"], "en_US.UTF-8")
        self.assertEqual(env["KEEP"], "1", "其余环境变量应原样保留")

    def test_write_forces_utf8(self):
        self.run.return_value = NS(returncode=0)
        self.assertTrue(common.set_clipboard_text(self.TEXT))
        self.assertEqual(self.run.call_args.kwargs["input"], self.TEXT.encode("utf-8"))
        self.assert_utf8_env()

    def test_read_forces_utf8(self):
        self.run.return_value = NS(returncode=0, stdout=self.TEXT.encode("utf-8"))
        self.assertEqual(common.get_clipboard_text(), self.TEXT)
        self.assert_utf8_env()


class TypingTests(unittest.TestCase):
    def test_length_is_counted_in_utf16_units(self):
        sent = []
        quartz = NS(
            kCGHIDEventTap=0,
            CGEventCreateKeyboardEvent=lambda _source, _code, down: {"down": down},
            CGEventKeyboardSetUnicodeString=lambda event, units, text: event.update(units=units, text=text),
            CGEventPost=lambda _tap, event: sent.append((event["text"], event["units"], event["down"])),
        )
        with mock.patch.object(macos_ax, "_Quartz", quartz), \
                mock.patch.object(macos_ax, "require_accessibility_trusted"):
            macos_ax.cg_type_text("a中😀𠮷")
        self.assertEqual(sent, [(ch, units, down) for ch, units in (("a", 1), ("中", 1), ("😀", 2), ("𠮷", 2))
                                for down in (True, False)])


if __name__ == "__main__":
    unittest.main()
