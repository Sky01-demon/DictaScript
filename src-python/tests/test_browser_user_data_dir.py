"""Offline regression tests for browser.open userDataDir forwarding and isolation (no real browser, no real APPDATA)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import main  # noqa: E402
from rpa_backend import browser as browser_mod  # noqa: E402

try:
    from tauri_runtime.command import bind_arguments, build_handler
    _HAS_PY_RUNTIME = True
except Exception:
    _HAS_PY_RUNTIME = False


class _FakePage:
    def __init__(self, url="about:blank"):
        self._url = url
        self._closed = False
        self._handlers = {}

    def set_default_timeout(self, ms):
        pass

    def on(self, ev, cb):
        self._handlers.setdefault(ev, []).append(cb)

    def goto(self, url, wait_until=None, timeout=None):
        self._url = url

    def title(self):
        return "FakePageTitle"

    @property
    def url(self):
        return self._url

    def is_closed(self):
        return self._closed

    def close(self):
        if self._closed:
            return
        self._closed = True
        for cb in self._handlers.get("close", []):
            cb()


class _FakeContext:
    def __init__(self, user_data_dir):
        self.user_data_dir = user_data_dir
        self.closed = False
        self.pages = []
        self._handlers = {}

    def set_default_timeout(self, ms):
        pass

    def on(self, ev, cb):
        self._handlers.setdefault(ev, []).append(cb)

    def new_page(self):
        p = _FakePage()
        self.pages.append(p)
        return p

    def close(self):
        self.closed = True


class _FakeBrowser:
    def __init__(self):
        self.closed = False
        self.ctx = _FakeContext("")

    def new_context(self, **kwargs):
        self.ctx = _FakeContext("")
        return self.ctx

    def close(self):
        self.closed = True


class _FakeChromium:
    def __init__(self):
        self.persistent_calls = []
        self.launch_calls = []
        self.contexts = []

    def launch_persistent_context(self, **kwargs):
        self.persistent_calls.append(kwargs)
        ctx = _FakeContext(kwargs.get("user_data_dir"))
        self.contexts.append(ctx)
        return ctx

    def launch(self, **kwargs):
        self.launch_calls.append(kwargs)
        return _FakeBrowser()


class BrowserUserDataDirTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.chromium = _FakeChromium()
        self.enterContext(mock.patch.object(browser_mod, "_patch_playwright_driver", lambda: None))
        self.default_dirs = {
            k: str(self.root / f"default-picker-{k}") for k in ("chrome", "edge")
        }
        self.enterContext(mock.patch.object(browser_mod, "_picker_profile_dir", lambda k: self.default_dirs.get(k, str(self.root / f"default-{k}"))))

    def _make_mgr(self):
        bm = browser_mod.BrowserManager()
        bm._pw = NS(chromium=self.chromium)
        bm._emit_screenshot = lambda entry: None
        bm._resolve_browser = lambda kind: ("channel", "chrome")
        return bm

    def test_custom_user_data_dir_forwarded_and_isolated(self):
        bm = self._make_mgr()
        dir_a = str(self.root / "profile-account-a")
        dir_b = str(self.root / "profile-account-b")
        abs_a = os.path.abspath(dir_a)
        abs_b = os.path.abspath(dir_b)

        r1 = bm._open_page("https://example.test/a", kind="chrome", user_data_dir=dir_a)
        self.assertTrue(r1["success"])
        self.assertEqual(len(self.chromium.persistent_calls), 1)
        self.assertEqual(self.chromium.persistent_calls[0]["user_data_dir"], abs_a)
        self.assertEqual(bm._profile_dir, abs_a)

        # 相同目录（带引号/空白）复用同一持久化上下文，不重启
        bm._open_page("https://example.test/a2", kind="chrome", user_data_dir=f'  "{dir_a}"  ')
        self.assertEqual(len(self.chromium.persistent_calls), 1, "同用户目录应复用上下文")
        self.assertFalse(self.chromium.contexts[0].closed)

        # 切换不同用户目录：关闭旧上下文并启动指向新目录的新上下文
        bm._open_page("https://example.test/b", kind="chrome", user_data_dir=dir_b)
        self.assertEqual(len(self.chromium.persistent_calls), 2, "换用户目录应启动新上下文")
        self.assertTrue(self.chromium.contexts[0].closed, "换目录时旧上下文未关闭")
        self.assertFalse(self.chromium.contexts[1].closed)
        self.assertEqual(self.chromium.persistent_calls[1]["user_data_dir"], abs_b)
        self.assertEqual(bm._profile_dir, abs_b)

    def test_empty_user_data_dir_keeps_default_profile_behavior(self):
        bm = self._make_mgr()
        bm._open_page("https://example.test", kind="chrome", user_data_dir="")
        self.assertEqual(len(self.chromium.persistent_calls), 1)
        self.assertEqual(self.chromium.persistent_calls[0]["user_data_dir"], self.default_dirs["chrome"])
        self.assertTrue(bm._persistent)

    def test_internal_without_user_data_dir_keeps_temp_context_and_positional_compat(self):
        bm = self._make_mgr()
        # 原有按位置传参调用（不带新参数）必须继续可用
        bm._open_page("https://example.test", "internal", False, 30, True)
        self.assertEqual(len(self.chromium.launch_calls), 1)
        self.assertEqual(len(self.chromium.persistent_calls), 0)

    def test_ipc_command_and_module_entry_forward_user_data_dir(self):
        bm = self._make_mgr()
        dir_c = str(self.root / "ipc-profile")
        with mock.patch.object(browser_mod, "manager", bm), \
                mock.patch.object(browser_mod, "_submit", side_effect=lambda fn: fn()):
            # 直接走 @app.command 原函数（含关键字新参数）
            r = main.browser_open("https://example.test", kind="chrome", user_data_dir=dir_c)
            self.assertTrue(r["success"])
            self.assertEqual(self.chromium.persistent_calls[0]["user_data_dir"], os.path.abspath(dir_c))

            # 走 py-runtime 真实参数绑定：前端 camelCase userDataDir 键应绑定到 user_data_dir 形参
            if _HAS_PY_RUNTIME:
                h = build_handler("browser.open", main.browser_open, type(main.app))
                bound = bind_arguments(
                    h,
                    {"url": "https://example.test", "kind": "chrome", "userDataDir": str(self.root / "camel-dir"), "newTab": False},
                    None, {}, None, None,
                )
                self.assertEqual(bound.get("user_data_dir"), str(self.root / "camel-dir"))
                self.assertIs(bound.get("new_tab"), False)
                main.browser_open(**bound)
                self.assertEqual(
                    self.chromium.persistent_calls[-1]["user_data_dir"],
                    os.path.abspath(str(self.root / "camel-dir")),
                )

            # 老调用方不传 userDataDir：不出现在绑定 kwargs 中，Python 默认 "" 走默认配置目录
            if _HAS_PY_RUNTIME:
                h = build_handler("browser.open", main.browser_open, type(main.app))
                bound_old = bind_arguments(h, {"url": "https://example.test", "kind": "chrome"}, None, {}, None, None)
                self.assertNotIn("user_data_dir", bound_old)
            # 重置干净实例再验证老调用
            bm2 = self._make_mgr()
            with mock.patch.object(browser_mod, "manager", bm2):
                r_old = main.browser_open("https://example.test", kind="chrome")
                self.assertTrue(r_old["success"])
                self.assertEqual(self.chromium.persistent_calls[-1]["user_data_dir"], self.default_dirs["chrome"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
