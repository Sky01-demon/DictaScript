"""浏览器自动化（Playwright，Python 后端）+ 页内元素拾取。

为什么用 Python Playwright：
- 沿用既有桌面版的定位/操作语义，浏览器组件执行器无需改动；
- 使用系统已有的 Edge/Chrome 或 Playwright 缓存里的 Chromium（`executable_path` / `channel=msedge`），
  不强制重新下载浏览器；
- 复用仓库的智能定位器（browser-extension/smart-locator.js → picker_scripts.py），拾取结果与插件版一致。

线程模型：Playwright 同步 API 的对象只能在其创建线程使用，所以所有浏览器操作都投递到唯一的
`rpa-browser` 工作线程串行执行；`poll_events` 只读事件队列，不占工作线程，供前端轮询事件。
"""
from __future__ import annotations

import base64
import glob
import json
import os
import sys
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Optional

from .picker_scripts import PICK_SCRIPT

# 所有浏览器命令的串行工作线程
_jobs: "list[tuple]" = []
_lock = threading.Lock()
_jobs_cond = threading.Condition(_lock)
_worker: Optional[threading.Thread] = None


def _worker_loop() -> None:
    while True:
        with _jobs_cond:
            while not _jobs:
                _jobs_cond.wait()
            fn, fut = _jobs.pop(0)
        if fn is None:
            return
        try:
            fut.set_result(fn())
        except BaseException as exc:  # noqa: BLE001
            fut.set_exception(exc)


def _ensure_worker() -> None:
    global _worker
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_worker_loop, name="rpa-browser", daemon=True)
            _worker.start()


def _submit(fn, timeout: Optional[float] = None):
    _ensure_worker()
    fut: Future = Future()
    with _jobs_cond:
        _jobs.append((fn, fut))
        _jobs_cond.notify()
    return fut.result(timeout=timeout)


class BrowserError(Exception):
    def __init__(self, code: str, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


# ---------------------------------------------------------------------------
# Playwright driver 路径兜底（Nuitka 打包时 driver 数据目录与源码树不同）
# ---------------------------------------------------------------------------
def _patch_playwright_driver() -> None:
    try:
        import inspect

        import playwright

        base = Path(inspect.getfile(playwright)).parent
        if (base / "driver" / "package" / "cli.js").is_file():
            return
        candidates: list[Path] = []
        env = os.environ.get("PLAYWRIGHT_DRIVER_DIR")
        if env:
            candidates.append(Path(env))
        exe_dir = Path(sys.executable).resolve().parent
        candidates += [
            exe_dir / "playwright" / "driver",
            exe_dir / "_internal" / "playwright" / "driver",
            Path(__file__).resolve().parent / "playwright_driver",
        ]
        for c in candidates:
            if (c / "package" / "cli.js").is_file() and (c / "node.exe").is_file():
                import playwright._impl._driver as drv

                drv.compute_driver_executable = lambda _c=c: (str(_c / "node.exe"), str(_c / "package" / "cli.js"))
                return
    except Exception:
        pass


def _system_browsers() -> dict[str, str]:
    """按常见安装路径找系统 Edge / Chrome（支持 Windows 与 macOS）。"""
    import shutil as _shutil
    from .platform_utils import IS_MACOS, IS_WINDOWS
    found: dict[str, str] = {}
    if IS_WINDOWS:
        edge_paths = [
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)") + r"\Microsoft\Edge\Application\msedge.exe",
            os.environ.get("ProgramFiles", r"C:\Program Files") + r"\Microsoft\Edge\Application\msedge.exe",
            os.environ.get("LOCALAPPDATA", "") + r"\Microsoft\Edge\Application\msedge.exe",
        ]
        chrome_paths = [
            os.environ.get("ProgramFiles", r"C:\Program Files") + r"\Google\Chrome\Application\chrome.exe",
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)") + r"\Google\Chrome\Application\chrome.exe",
            os.environ.get("LOCALAPPDATA", "") + r"\Google\Chrome\Application\chrome.exe",
        ]
    elif IS_MACOS:
        home = os.path.expanduser("~")
        edge_paths = [
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            os.path.join(home, "Applications", "Microsoft Edge.app", "Contents", "MacOS", "Microsoft Edge"),
        ]
        chrome_paths = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            os.path.join(home, "Applications", "Google Chrome.app", "Contents", "MacOS", "Google Chrome"),
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            os.path.join(home, "Applications", "Chromium.app", "Contents", "MacOS", "Chromium"),
        ]
    else:
        edge_paths = [p for p in (_shutil.which("microsoft-edge"), _shutil.which("microsoft-edge-stable")) if p]
        chrome_paths = [p for p in (_shutil.which("google-chrome"), _shutil.which("chromium"), _shutil.which("chromium-browser")) if p]
    for p in edge_paths:
        if p and os.path.isfile(p):
            found["edge"] = p
            break
    for p in chrome_paths:
        if p and os.path.isfile(p):
            found["chrome"] = p
            break
    return found


def _cached_chromium() -> str:
    """Playwright 缓存里的 Chromium（Node 版 Playwright 可能已下载过，直接复用）。"""
    from .platform_utils import IS_MACOS, get_local_data_root
    roots = []
    local = get_local_data_root()
    roots += [os.path.join(local, "ms-playwright"), os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright")]
    if IS_MACOS:
        roots.append(os.path.join(os.path.expanduser("~"), "Library", "Caches", "ms-playwright"))
    pats = [
        "chromium-*/chrome-win64/chrome.exe",
        "chromium-*/chrome-win/chrome.exe",
        "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
        "chromium-*/chrome-linux/chrome",
    ]
    hits: list[str] = []
    for root in roots:
        for pat in pats:
            hits += glob.glob(os.path.join(root, pat))
    hits.sort(reverse=True)
    return hits[0] if hits else ""


# 外部浏览器（Edge / Chrome）使用独立配置目录保存登录态；目录名沿用旧桌面版的
# picker-profile-edge / picker-profile-chrome，升级后原来的登录记录还能接着用。
_EXTERNAL_KINDS = ("edge", "chrome")


def _profile_root() -> str:
    override = os.environ.get("RPA_PICKER_PROFILE_ROOT", "").strip()
    if override:
        return override
    from .platform_utils import get_app_data_dir
    return get_app_data_dir()


def _picker_profile_dir(kind: str) -> str:
    name = "picker-profile-edge" if kind == "edge" else "picker-profile-chrome"
    return os.path.join(_profile_root(), name)


def _clear_stale_profile_locks(profile_dir: str) -> None:
    """上次浏览器没干净退出时，Singleton* 锁会让新进程把请求转交给不存在的旧实例。"""
    for n in ("SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile"):
        p = os.path.join(profile_dir, n)
        try:
            if os.path.lexists(p):
                os.remove(p)
        except Exception:
            pass


class BrowserManager:
    def __init__(self) -> None:
        self._pw: Any = None
        self._browser: Any = None
        self._ctx: Any = None
        self._browser_key: Any = None
        self._kind: str = "internal"
        self._persistent: bool = False
        self._profile_dir: str = ""
        self._pages: dict[str, dict] = {}
        self._page_ids: dict[int, str] = {}
        self._active_id: str = ""
        self._seq = 0
        self._events: list[dict] = []
        self._event_seq = 0
        self._events_lock = threading.Lock()
        self._ctx_hooked = False

    # ---------- 事件 ----------
    def _emit(self, etype: str, data: dict) -> None:
        with self._events_lock:
            self._event_seq += 1
            self._events.append({"id": self._event_seq, "type": etype, "data": data})
            if len(self._events) > 400:
                self._events = self._events[-300:]

    def _emit_screenshot(self, entry: dict) -> None:
        try:
            page = entry["page"]
            if page.is_closed():
                return
            try:
                entry["title"] = page.title()
                entry["url"] = page.url
            except Exception:
                pass
            buf = page.screenshot(full_page=False, timeout=8000)
            data_url = "data:image/png;base64," + base64.b64encode(buf).decode("ascii")
            self._emit("screenshot", {"pageId": entry["id"], "dataUrl": data_url, "title": entry["title"], "url": entry["url"]})
        except Exception:
            pass

    def _emit_action(self, entry: dict, action: str, selector: str, result: Any) -> None:
        self._emit("action", {"pageId": entry["id"], "action": action, "selector": selector, "result": result})

    # ---------- Playwright 启动 ----------
    def _resolve_browser(self, kind: str) -> tuple[str, str]:
        kind = (kind or "internal").lower()
        override = os.environ.get("RPA_BROWSER_EXECUTABLE") or os.environ.get("RPA_BROWSER_PATH")
        if override and os.path.isfile(override):
            return ("exe", override)
        sysb = _system_browsers()
        if kind == "edge" and "edge" in sysb:
            return ("exe", sysb["edge"])
        if kind == "chrome" and "chrome" in sysb:
            return ("exe", sysb["chrome"])
        cached = _cached_chromium()
        if cached:
            return ("exe", cached)
        if "edge" in sysb:
            return ("exe", sysb["edge"])
        if "chrome" in sysb:
            return ("exe", sysb["chrome"])
        return ("default", "")

    def _ensure_browser(self, kind: str, headless: bool, timeout: int = 30, user_data_dir: str = "") -> None:
        _patch_playwright_driver()
        from playwright.sync_api import sync_playwright

        if self._pw is None:
            self._pw = sync_playwright().start()
        kind_norm = (kind or "internal").lower()
        custom_profile = str(user_data_dir or "").strip().strip('"')
        custom_profile = os.path.abspath(os.path.expanduser(custom_profile)) if custom_profile else ""
        persistent = kind_norm in _EXTERNAL_KINDS or bool(custom_profile)
        mode, target = self._resolve_browser(kind)
        profile_dir = custom_profile or (_picker_profile_dir(kind_norm) if persistent else "")
        key = ("persistent" if persistent else "temp", mode, target, bool(headless), profile_dir)
        # 已启动且上下文仍可用 → 复用（含用户自己开的标签页与登录态）
        if self._ctx is not None and self._browser_key == key:
            try:
                _ = self._ctx.pages
                return
            except Exception:
                pass
        if self._browser is not None or self._ctx is not None:
            self._close_all_internal(emit=True)
        args = [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
            "--start-maximized",
        ]
        if persistent:
            # 外部系统 Edge/Chrome：用独立配置目录持久化登录态（Cookie / localStorage / 扩展）
            args += ["--no-first-run", "--no-default-browser-check"]
            dbg = os.environ.get("RPA_EXTERNAL_DEBUG_PORT", "").strip()
            if dbg.isdigit():
                args.append(f"--remote-debugging-port={dbg}")
            try:
                os.makedirs(profile_dir, exist_ok=True)
            except Exception as exc:
                raise BrowserError("profile_dir_failed", f"无法创建外部浏览器配置目录：{profile_dir}（{exc}）")
            _clear_stale_profile_locks(profile_dir)
            kwargs: dict[str, Any] = {
                "user_data_dir": profile_dir,
                "headless": bool(headless),
                "args": args,
                "timeout": max(10, int(timeout or 30)) * 1000,
                "no_viewport": True,
                "accept_downloads": True,
                "ignore_https_errors": True,
            }
            if mode == "exe":
                kwargs["executable_path"] = target
            elif mode == "channel":
                kwargs["channel"] = target
            self._ctx = self._pw.chromium.launch_persistent_context(**kwargs)
            self._browser = None
            self._persistent = True
            self._profile_dir = profile_dir
            self._browser_key = key
            self._kind = kind_norm
            self._ctx_hooked = False
            try:
                self._ctx.set_default_timeout(15000)
            except Exception:
                pass
            self._hook_context()
            # persistent context 启动时自带的初始标签页也要登记，用户之后新开的标签页靠 page 事件登记
            try:
                for pg in list(self._ctx.pages):
                    self._register_page(pg, kind_norm)
            except Exception:
                pass
            return
        kwargs: dict[str, Any] = {"headless": bool(headless), "args": args, "timeout": max(5, int(timeout or 30)) * 1000}
        if mode == "exe":
            kwargs["executable_path"] = target
        elif mode == "channel":
            kwargs["channel"] = target
        self._browser = self._pw.chromium.launch(**kwargs)
        self._persistent = False
        self._profile_dir = ""
        self._browser_key = key
        self._kind = kind_norm
        self._ctx = self._browser.new_context(viewport=None, accept_downloads=True, ignore_https_errors=True)
        try:
            self._ctx.set_default_timeout(15000)
        except Exception:
            pass
        self._hook_context()

    def _hook_context(self) -> None:
        if self._ctx_hooked or self._ctx is None:
            return
        try:
            self._ctx.on("page", self._on_context_page)
            self._ctx_hooked = True
        except Exception:
            self._ctx_hooked = False

    def _on_context_page(self, page: Any) -> None:
        try:
            pid, created = self._register_page(page, self._kind)
            if not created:
                return
            entry = self._pages.get(pid)
            if not entry:
                return
            self._update_info(entry)
            # 新弹窗/新标签页自动成为当前页（与旧桌面版「新开页会切过去」一致）
            self._active_id = pid
            self._emit("page-opened", {"pageId": pid, "url": entry["url"], "title": entry["title"]})
            self._emit("active-changed", {"pageId": pid, "url": entry["url"], "title": entry["title"]})
            self._emit_screenshot(entry)
        except Exception:
            pass

    # ---------- 页面登记 ----------
    def _register_page(self, page: Any, kind: str) -> tuple[str, bool]:
        oid = id(page)
        if oid in self._page_ids and self._page_ids[oid] in self._pages:
            return self._page_ids[oid], False
        self._seq += 1
        pid = f"p{self._seq}"
        self._page_ids[oid] = pid
        try:
            page.set_default_timeout(15000)
        except Exception:
            pass
        entry = {"id": pid, "page": page, "kind": kind or "internal", "title": "", "url": "", "closed": False}
        self._pages[pid] = entry
        try:
            page.on("close", lambda *_a, _pid=pid: self._on_page_closed(_pid))
        except Exception:
            pass
        return pid, True

    def _on_page_closed(self, pid: str) -> None:
        entry = self._pages.pop(pid, None)
        if entry is None:
            return
        entry["closed"] = True
        try:
            self._page_ids.pop(id(entry["page"]), None)
        except Exception:
            pass
        if self._active_id == pid:
            remaining = [k for k, v in self._pages.items() if not v["page"].is_closed()]
            self._active_id = remaining[0] if remaining else ""
            if self._active_id:
                e = self._pages[self._active_id]
                self._update_info(e)
                self._emit("active-changed", {"pageId": self._active_id, "url": e["url"], "title": e["title"]})
        self._emit("page-closed", {"pageId": pid})

    def _update_info(self, entry: dict) -> dict:
        try:
            page = entry["page"]
            if not page.is_closed():
                entry["title"] = page.title() or ""
                entry["url"] = page.url or ""
        except Exception:
            pass
        return {"id": entry["id"], "pageId": entry["id"], "title": entry["title"], "url": entry["url"], "kind": entry["kind"]}

    def _cleanup_closed(self) -> None:
        for pid in list(self._pages.keys()):
            try:
                if self._pages[pid]["page"].is_closed():
                    self._on_page_closed(pid)
            except Exception:
                pass

    def _page(self, page_id: str) -> dict:
        self._cleanup_closed()
        entry = self._pages.get(str(page_id or ""))
        if entry is None:
            raise BrowserError(
                "page_not_found",
                f"这个网页对象已经不存在了（{page_id}）：可能标签页已关闭，请重新选一个页面或重新「打开网页」",
            )
        return entry

    # ---------- 选择器/作用域 ----------
    @staticmethod
    def _pw_selector(selector: str, selector_type: str = "css") -> str:
        t = str(selector_type or "css").lower()
        s = str(selector or "")
        if t == "xpath":
            s = s.strip()
            return "xpath=" + s if (s.startswith("/") or s.startswith("(")) else "xpath=.//" + s
        if t == "text":
            return "text=" + s
        return s

    @staticmethod
    def _nth(index: Any) -> int:
        try:
            n = int(float(index))
        except Exception:
            n = 1
        return n if n > 0 else 1

    def _scope(self, entry: dict, frame_sel: str = ""):
        page = entry["page"]
        sel = str(frame_sel or "").strip()
        if not sel:
            return page
        try:
            for f in page.frames:
                try:
                    if f == page.main_frame:
                        continue
                    if f.name == sel or (f.url and sel in f.url):
                        return f
                except Exception:
                    continue
        except Exception:
            pass
        try:
            el = page.locator(sel).first.element_handle(timeout=5000)
            if el:
                cf = el.content_frame()
                if cf:
                    return cf
        except Exception:
            pass
        raise BrowserError("frame_not_found", f"未找到 iframe（{sel}）：可填 iframe 的 name、网址的一部分或 CSS 选择器")

    def _locator(self, scope: Any, selector: str, selector_type: str = "css", index: Any = 1):
        if not str(selector or "").strip():
            raise BrowserError("invalid_args", "缺少选择器")
        return scope.locator(self._pw_selector(selector, selector_type)).nth(self._nth(index) - 1)

    # ---------- 打开 / 导航 / 页面管理 ----------
    def _open_page(self, url: str, kind: str = "internal", headless: bool = False, timeout: int = 30, new_tab: bool = True, user_data_dir: str = "") -> dict:
        self._ensure_browser(kind, headless, timeout, user_data_dir=user_data_dir)
        target_url = str(url or "").strip() or "about:blank"
        page = None
        if not new_tab:
            self._cleanup_closed()
            if self._active_id and self._active_id in self._pages:
                page = self._pages[self._active_id]["page"]
                self._pages[self._active_id]["kind"] = kind or "internal"
        if page is None and new_tab and self._persistent:
            # 外部浏览器启动时自带的 about:blank 初始页直接复用，避免每次多开一个空白标签
            self._cleanup_closed()
            if len(self._pages) == 1:
                only = next(iter(self._pages.values()))
                try:
                    if (only["page"].url or "") in ("", "about:blank", "chrome://newtab/", "edge://newtab/"):
                        page = only["page"]
                except Exception:
                    pass
        if page is None:
            page = self._ctx.new_page()
        pid, _created = self._register_page(page, kind or "internal")
        entry = self._pages[pid]
        entry["kind"] = kind or "internal"
        try:
            page.goto(target_url, wait_until="load", timeout=max(3, int(timeout or 30)) * 1000)
        except Exception as exc:
            raise BrowserError("open_failed", f"打开网页失败：{str(exc).splitlines()[0][:300]}")
        info = self._update_info(entry)
        self._active_id = pid
        self._emit("page-opened", {"pageId": pid, "url": info["url"], "title": info["title"]})
        self._emit("active-changed", {"pageId": pid, "url": info["url"], "title": info["title"]})
        self._emit_screenshot(entry)
        return {"success": True, "pageId": pid, "id": pid, "title": info["title"], "url": info["url"], "kind": entry["kind"]}

    def _navigate(self, page_id: str, url: str, wait_until: str = "load") -> dict:
        entry = self._page(page_id)
        try:
            entry["page"].goto(str(url or ""), wait_until=wait_until or "load", timeout=30000)
        except Exception as exc:
            raise BrowserError("navigate_failed", f"导航失败：{str(exc).splitlines()[0][:300]}")
        info = self._update_info(entry)
        self._emit("title-changed", {"pageId": entry["id"], "title": info["title"]})
        self._emit_screenshot(entry)
        return {"success": True, **info}

    def _get_pages(self) -> list[dict]:
        self._cleanup_closed()
        out = []
        for pid, entry in list(self._pages.items()):
            try:
                if entry["page"].is_closed():
                    self._on_page_closed(pid)
                    continue
            except Exception:
                self._on_page_closed(pid)
                continue
            info = self._update_info(entry)
            out.append({"id": info["id"], "pageId": info["id"], "url": info["url"], "title": info["title"], "kind": info["kind"], "active": pid == self._active_id})
        out.sort(key=lambda p: (0 if p["active"] else 1, p["id"]))
        return out

    def _get_active_page(self) -> Optional[dict]:
        self._cleanup_closed()
        if not self._active_id or self._active_id not in self._pages:
            return None
        entry = self._pages[self._active_id]
        info = self._update_info(entry)
        return {"pageId": info["id"], "id": info["id"], "title": info["title"], "url": info["url"], "kind": info["kind"]}

    def _set_active(self, page_id: str) -> dict:
        entry = self._page(page_id)
        self._active_id = entry["id"]
        info = self._update_info(entry)
        self._emit("active-changed", {"pageId": info["id"], "url": info["url"], "title": info["title"]})
        return {"success": True, **info}

    def _close_page(self, page_id: str) -> dict:
        entry = self._pages.get(str(page_id or ""))
        if entry is None:
            return {"success": True, "missing": True}
        try:
            entry["page"].close()
        except Exception:
            pass
        self._on_page_closed(entry["id"])
        return {"success": True}

    def _close_all_internal(self, emit: bool = False) -> None:
        for pid in list(self._pages.keys()):
            entry = self._pages.pop(pid, None)
            if entry is not None:
                try:
                    entry["page"].close()
                except Exception:
                    pass
                if emit:
                    self._emit("page-closed", {"pageId": pid})
        self._page_ids.clear()
        self._active_id = ""
        try:
            if self._ctx is not None:
                self._ctx.close()
        except Exception:
            pass
        try:
            if self._browser is not None:
                self._browser.close()
        except Exception:
            pass
        self._ctx = None
        self._browser = None
        self._ctx_hooked = False
        self._browser_key = None
        self._persistent = False
        self._profile_dir = ""

    def _close_all(self) -> dict:
        self._close_all_internal(emit=True)
        return {"success": True}

    # ---------- 动作 ----------
    def _click(self, page_id: str, selector: str, click_type: str = "click", selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
        entry = self._page(page_id)
        scope = self._scope(entry, frame_sel)
        base = scope.locator(self._pw_selector(selector, selector_type))
        match_count = 0
        try:
            match_count = base.count()
            target = base.nth(self._nth(index) - 1)
            text = ""
            try:
                text = target.evaluate("(el) => ((el.textContent || '').trim().slice(0, 100))")
            except Exception:
                text = ""
            ct = str(click_type or "click").lower()
            if ct == "dblclick":
                target.dblclick(timeout=15000)
            elif ct == "rightclick":
                target.click(button="right", timeout=15000)
            else:
                target.click(timeout=15000)
            result = {"success": True, "text": text, "matchCount": match_count}
            self._emit_action(entry, "click", selector, {"success": True})
            self._emit_screenshot(entry)
            return result
        except Exception as exc:
            result = {"success": False, "error": str(exc).splitlines()[0][:300], "matchCount": match_count}
            self._emit_action(entry, "click", selector, {"success": False})
            return result

    def _type(self, page_id: str, selector: str, text: str, delay: int = 0, selector_type: str = "css", clear_first: bool = True, index: Any = 1, frame_sel: str = "") -> dict:
        entry = self._page(page_id)
        scope = self._scope(entry, frame_sel)
        try:
            target = self._locator(scope, selector, selector_type, index)
            value = str(text if text is not None else "")
            if clear_first:
                try:
                    target.fill(value, timeout=15000)
                except Exception:
                    # 非标准输入框（contenteditable 等）：聚焦 + 全选 + 逐步输入
                    target.click(timeout=15000)
                    try:
                        target.press("Control+A")
                    except Exception:
                        pass
                    target.press_sequentially(value, delay=max(0, int(delay or 0)), timeout=30000)
            else:
                target.click(timeout=15000)
                target.press_sequentially(value, delay=max(0, int(delay or 0)), timeout=30000)
            result = {"success": True}
            self._emit_action(entry, "type", selector, {"success": True})
            self._emit_screenshot(entry)
            return result
        except Exception as exc:
            result = {"success": False, "error": str(exc).splitlines()[0][:300]}
            self._emit_action(entry, "type", selector, {"success": False})
            return result

    def _select_option(self, page_id: str, selector: str, select_by: str = "value", value: str = "", selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
        entry = self._page(page_id)
        scope = self._scope(entry, frame_sel)
        try:
            target = self._locator(scope, selector, selector_type, index)
            by = str(select_by or "value").lower()
            if by == "text":
                target.select_option(label=str(value), timeout=15000)
            elif by == "index":
                try:
                    idx = int(float(value))
                except Exception:
                    idx = 0
                target.select_option(index=idx, timeout=15000)
            else:
                target.select_option(value=str(value), timeout=15000)
            selected = ""
            try:
                selected = target.evaluate("(el) => (el.selectedOptions && el.selectedOptions[0]) ? (el.selectedOptions[0].textContent || '').trim() : ''")
            except Exception:
                pass
            result = {"success": True, "selectedText": selected}
            self._emit_action(entry, "select", selector, {"success": True})
            self._emit_screenshot(entry)
            return result
        except Exception as exc:
            result = {"success": False, "error": str(exc).splitlines()[0][:300]}
            self._emit_action(entry, "select", selector, {"success": False})
            return result

    def _extract(self, page_id: str, selector: str, attribute: str = "text", selector_type: str = "css", extract_all: bool = False, index: Any = 1, frame_sel: str = "") -> dict:
        entry = self._page(page_id)
        scope = self._scope(entry, frame_sel)
        try:
            base = scope.locator(self._pw_selector(selector, selector_type))
            count = base.count()
        except Exception as exc:
            raise BrowserError("extract_failed", f"选择器无效或页面不可用：{str(exc).splitlines()[0][:200]}")
        if count <= 0:
            self._emit_action(entry, "extract", selector, {"success": False})
            return {"success": False, "data": None, "matchCount": 0}
        attr = str(attribute or "text").lower()

        def one(loc):
            if attr == "text":
                return (loc.inner_text(timeout=5000) or "").strip()
            if attr == "html":
                return loc.inner_html(timeout=5000)
            if attr == "value":
                return loc.input_value(timeout=5000)
            if attr == "links":
                return loc.evaluate("(el) => ({ text: ((el.textContent || '').trim().slice(0, 100)), href: el.getAttribute('href') || '' })")
            return loc.get_attribute(str(attribute))

        try:
            if extract_all:
                data = [one(base.nth(i)) for i in range(count)]
            else:
                n = self._nth(index) - 1
                if n >= count:
                    return {"success": False, "data": None, "matchCount": count}
                data = one(base.nth(n))
        except Exception as exc:
            return {"success": False, "data": None, "matchCount": count, "error": str(exc).splitlines()[0][:250]}
        self._emit_action(entry, "extract", selector, {"success": True})
        return {"success": True, "data": data, "matchCount": count}

    def _wait_for_element(self, page_id: str, selector: str, timeout_ms: int = 10000, selector_type: str = "css", wait_type: str = "visible", index: Any = 1, frame_sel: str = "") -> dict:
        entry = self._page(page_id)
        scope = self._scope(entry, frame_sel)
        state = str(wait_type or "visible").lower()
        if state not in ("visible", "attached", "hidden", "detached"):
            state = "visible"
        try:
            target = self._locator(scope, selector, selector_type, index)
            target.wait_for(state=state, timeout=max(50, int(timeout_ms or 10000)))
            return {"found": True}
        except Exception as exc:
            msg = str(exc)
            if "Timeout" in msg or "timeout" in msg.lower():
                return {"found": False}
            return {"found": False, "error": msg.splitlines()[0][:250]}

    def _element_state(self, page_id: str, selector: str, selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
        try:
            entry = self._page(page_id)
            scope = self._scope(entry, frame_sel)
            base = scope.locator(self._pw_selector(selector, selector_type))
            count = base.count()
            if count <= 0:
                return {"exists": False, "visible": False}
            n = min(self._nth(index) - 1, count - 1)
            visible = False
            try:
                visible = bool(base.nth(n).is_visible())
            except Exception:
                visible = False
            return {"exists": True, "visible": visible}
        except Exception as exc:
            return {"exists": False, "visible": False, "error": str(exc).splitlines()[0][:250]}

    def _screenshot(self, page_id: str, full_page: bool = False, selector: str = "", index: Any = 1, frame_selector: str = "") -> dict:
        entry = self._page(page_id)
        try:
            page = entry["page"]
            if selector:
                scope = self._scope(entry, frame_selector)
                loc = self._locator(scope, selector, "css", index)
                buf = loc.screenshot(timeout=15000)
            else:
                buf = page.screenshot(full_page=bool(full_page))
            data_url = "data:image/png;base64," + base64.b64encode(buf).decode("ascii")
            info = self._update_info(entry)
            self._emit("screenshot", {"pageId": entry["id"], "dataUrl": data_url, "title": info["title"], "url": info["url"]})
            return {"success": True, "dataUrl": data_url}
        except Exception as exc:
            return {"success": False, "error": str(exc).splitlines()[0][:250]}

    def _execute_js(self, page_id: str, code: str) -> dict:
        entry = self._page(page_id)
        src = str(code or "")
        try:
            result = None
            errors = []
            for expr in ("() => (" + src + ")", "() => { " + src + " }"):
                try:
                    result = entry["page"].evaluate(expr)
                    errors = []
                    break
                except Exception as exc:
                    errors.append(str(exc))
            if errors:
                return {"success": False, "error": errors[-1].splitlines()[0][:300]}
            self._emit_action(entry, "executeJs", "", {"success": True})
            self._emit_screenshot(entry)
            return {"success": True, "result": result}
        except Exception as exc:
            return {"success": False, "error": str(exc).splitlines()[0][:300]}

    def _hover(self, page_id: str, selector: str, selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
        entry = self._page(page_id)
        scope = self._scope(entry, frame_sel)
        try:
            self._locator(scope, selector, selector_type, index).hover(timeout=15000)
            self._emit_action(entry, "hover", selector, {"success": True})
            self._emit_screenshot(entry)
            return {"success": True}
        except Exception as exc:
            self._emit_action(entry, "hover", selector, {"success": False})
            return {"success": False, "error": str(exc).splitlines()[0][:250]}

    def _drag(self, page_id: str, source: str, target: str, selector_type: str = "css", source_index: Any = 1, target_index: Any = 1, frame_sel: str = "") -> dict:
        entry = self._page(page_id)
        scope = self._scope(entry, frame_sel)
        try:
            from_loc = self._locator(scope, source, selector_type, source_index)
            to_loc = self._locator(scope, target, selector_type, target_index)
            from_loc.drag_to(to_loc, timeout=20000)
            self._emit_action(entry, "drag", source, {"success": True})
            self._emit_screenshot(entry)
            return {"success": True}
        except Exception as exc:
            self._emit_action(entry, "drag", source, {"success": False})
            return {"success": False, "error": str(exc).splitlines()[0][:250]}

    def _upload(self, page_id: str, selector: str, file_paths: str, selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
        entry = self._page(page_id)
        scope = self._scope(entry, frame_sel)
        raw = str(file_paths or "").replace("\r", "")
        paths = [p.strip().strip('"') for p in raw.split("\n") if p.strip()]
        if len(paths) == 1 and not os.path.exists(paths[0]) and ";" in paths[0]:
            paths = [p.strip().strip('"') for p in paths[0].split(";") if p.strip()]
        try:
            self._locator(scope, selector, selector_type, index).set_input_files(paths, timeout=15000)
            self._emit_action(entry, "upload", selector, {"success": True})
            return {"success": True, "count": len(paths)}
        except Exception as exc:
            self._emit_action(entry, "upload", selector, {"success": False})
            return {"success": False, "count": 0, "error": str(exc).splitlines()[0][:250]}

    def _download(self, page_id: str, trigger_selector: str = "", trigger_selector_type: str = "css", trigger_index: Any = 1, frame_sel: str = "", save_path: str = "", timeout_sec: int = 120) -> dict:
        entry = self._page(page_id)
        page = entry["page"]
        timeout_ms = max(1000, int(float(timeout_sec or 120)) * 1000)
        if not save_path:
            return {"success": False, "error": "缺少保存路径"}
        try:
            with page.expect_download(timeout=timeout_ms) as dl_info:
                if trigger_selector:
                    scope = self._scope(entry, frame_sel)
                    self._locator(scope, trigger_selector, trigger_selector_type, trigger_index).click(timeout=15000)
            download = dl_info.value
            suggested = download.suggested_filename or "download.bin"
            sp = str(save_path)
            is_dir = sp.endswith(os.sep) or sp.endswith("/") or sp.endswith("\\")
            out = os.path.abspath(os.path.join(sp, suggested) if is_dir else sp)
            os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
            download.save_as(out)
            self._emit_action(entry, "download", trigger_selector, {"success": True})
            return {"success": True, "fileName": suggested, "path": out}
        except Exception as exc:
            msg = str(exc).splitlines()[0][:300]
            self._emit_action(entry, "download", trigger_selector, {"success": False})
            return {"success": False, "error": msg}

    def _handle_dialog(self, page_id: str, action: str = "accept", prompt_text: str = "", timeout: int = 5000) -> dict:
        entry = self._page(page_id)
        page = entry["page"]
        state: dict[str, Any] = {}
        done = threading.Event()

        def on_dialog(dialog: Any) -> None:
            try:
                msg = ""
                try:
                    msg = dialog.message or ""
                except Exception:
                    pass
                if str(action or "accept").lower() == "dismiss":
                    dialog.dismiss()
                else:
                    dialog.accept(str(prompt_text if prompt_text is not None else ""))
                state.update({"handled": True, "message": msg})
            except Exception as exc:  # noqa: BLE001
                state.update({"handled": False, "message": "", "error": str(exc)[:200]})
            finally:
                done.set()

        try:
            page.on("dialog", on_dialog)
        except Exception as exc:
            return {"handled": False, "message": "", "error": str(exc)[:200]}
        try:
            deadline = time.time() + max(0.5, float(timeout or 5000) / 1000.0)
            while time.time() < deadline and not done.is_set():
                try:
                    page.wait_for_timeout(100)
                except Exception:
                    break
        finally:
            try:
                page.remove_listener("dialog", on_dialog)
            except Exception:
                try:
                    page.off("dialog", on_dialog)
                except Exception:
                    pass
        if not done.is_set():
            return {"handled": False, "message": ""}
        return dict(state)

    def _wait_for_load(self, page_id: str, state: str = "load", timeout: int = 30000) -> dict:
        entry = self._page(page_id)
        st = str(state or "load")
        if st not in ("load", "domcontentloaded", "networkidle"):
            st = "load"
        try:
            entry["page"].wait_for_load_state(st, timeout=max(100, int(timeout or 30000)))
            self._emit_screenshot(entry)
            return {"success": True, "state": st}
        except Exception as exc:
            return {"success": False, "state": st, "error": str(exc).splitlines()[0][:250]}

    def _scroll(self, page_id: str, direction: str = "down", amount: int = 3) -> dict:
        entry = self._page(page_id)
        d = str(direction or "down").lower()
        n = max(1, int(amount or 3))
        dx, dy = 0, 0
        if d == "right":
            dx = 300 * n
        elif d == "left":
            dx = -300 * n
        elif d == "up":
            dy = -300 * n
        else:
            dy = 300 * n
        try:
            entry["page"].mouse.wheel(dx, dy)
            try:
                entry["page"].wait_for_timeout(200)
            except Exception:
                pass
            self._emit_action(entry, "scroll", "", {"success": True})
            self._emit_screenshot(entry)
            return {"success": True}
        except Exception as exc:
            return {"success": False, "error": str(exc).splitlines()[0][:250]}

    def _get_html(self, page_id: str) -> str:
        return self._page(page_id)["page"].content()

    def _get_links(self, page_id: str) -> list[dict]:
        return self._page(page_id)["page"].eval_on_selector_all(
            "a[href]",
            "els => els.map(a => ({ text: ((a.textContent || '').trim().slice(0, 100)), href: a.getAttribute('href') || '' }))",
        )

    def _get_form_fields(self, page_id: str) -> list[dict]:
        js = (
            "els => els.map(el => ({"
            " selector: el.id ? '#' + el.id : (el.name ? '[name=\"' + el.name + '\"]' : el.tagName.toLowerCase()),"
            " type: el.type || el.tagName.toLowerCase(),"
            " name: el.name || '',"
            " placeholder: el.placeholder || '',"
            " value: el.value || ''"
            " }))"
        )
        return self._page(page_id)["page"].eval_on_selector_all("input, textarea, select", js)

    # ---------- 外部浏览器（Edge / Chrome，独立登录态配置） ----------
    def _external_status(self) -> dict:
        sysb = _system_browsers()
        return {
            "browsers": {"edge": sysb.get("edge", ""), "chrome": sysb.get("chrome", "")},
            "profiles": {k: _picker_profile_dir(k) for k in _EXTERNAL_KINDS},
            "persistent": True,
            "running": bool(self._persistent and self._ctx is not None),
            "kind": self._kind if self._persistent else "",
            "profileDir": self._profile_dir,
            "pages": self._get_pages() if self._ctx is not None else [],
            "debugPort": os.environ.get("RPA_EXTERNAL_DEBUG_PORT", "").strip(),
        }

    def _external_pick(self, url: str = "", kind: str = "", timeout_sec: int = 180, headless: bool = False) -> dict:
        """在真实系统浏览器（Edge/Chrome，独立登录态配置目录）里拾取元素。

        不依赖浏览器扩展：用 Playwright 驱动系统浏览器 + 注入页内拾取器（与内置浏览器同一套智能定位器）。
        已有外部浏览器页面时优先复用当前页（方便登录/跳转后再拾取）；第一次启动会打开 url 或空白页。
        """
        sysb = _system_browsers()
        want = str(kind or "").strip().lower()
        if want not in _EXTERNAL_KINDS or want not in sysb:
            want = "edge" if "edge" in sysb else ("chrome" if "chrome" in sysb else "")
        if not want:
            return {
                "success": False,
                "canceled": False,
                "error": "未找到本机 Edge / Chrome：请先安装其中一个，或继续用内置浏览器「桌内拾取」",
            }
        try:
            self._ensure_browser(want, headless=bool(headless), timeout=30)
        except Exception as exc:
            return {"success": False, "canceled": False, "error": f"启动外部浏览器失败：{str(exc).splitlines()[0][:300]}"}
        target_url = str(url or "").strip()
        self._cleanup_closed()
        existing = [e for e in self._pages.values() if not e.get("closed")]
        entry = None
        if existing:
            entry = self._pages.get(self._active_id) or existing[-1]
            try:
                cur_url = entry["page"].url or ""
                if target_url and cur_url in ("", "about:blank", "chrome://newtab/", "edge://newtab/"):
                    entry["page"].goto(target_url, wait_until="load", timeout=30000)
            except Exception:
                pass
        else:
            try:
                page = self._ctx.new_page()
                pid, _ = self._register_page(page, want)
                entry = self._pages[pid]
                if target_url:
                    page.goto(target_url, wait_until="load", timeout=30000)
            except Exception as exc:
                return {"success": False, "canceled": False, "error": f"打开外部浏览器页面失败：{str(exc).splitlines()[0][:300]}"}
        if entry is None:
            return {"success": False, "canceled": False, "error": "外部浏览器已打开但没有可用页面"}
        pid = entry["id"]
        self._active_id = pid
        entry["kind"] = want
        info = self._update_info(entry)
        self._emit("page-opened", {"pageId": pid, "url": info["url"], "title": info["title"]})
        self._emit("active-changed", {"pageId": pid, "url": info["url"], "title": info["title"]})
        try:
            self._emit_screenshot(entry)
        except Exception:
            pass
        page = entry["page"]
        try:
            page.bring_to_front()
        except Exception:
            pass
        try:
            result = page.evaluate(PICK_SCRIPT)
        except Exception as exc:
            info = self._update_info(entry)
            return {
                "success": False,
                "canceled": False,
                "error": str(exc).splitlines()[0][:300],
                "pageId": pid,
                "pageUrl": info["url"],
                "pageTitle": info["title"],
                "kind": want,
            }
        info = self._update_info(entry)
        try:
            self._emit_screenshot(entry)
        except Exception:
            pass
        if not result:
            return {"success": False, "canceled": True, "pageId": pid, "pageUrl": info["url"], "pageTitle": info["title"], "kind": want}
        return {
            "success": True,
            "element": result,
            "pageId": pid,
            "pageUrl": info["url"],
            "pageTitle": info["title"],
            "kind": want,
        }

    def _start_pick(self, page_id: str) -> dict:
        try:
            entry = self._page(page_id)
        except BrowserError as exc:
            return {"success": False, "cancelled": False, "error": exc.message}
        page = entry["page"]
        try:
            page.bring_to_front()
        except Exception:
            pass
        try:
            result = page.evaluate(PICK_SCRIPT)
        except Exception as exc:
            return {"success": False, "cancelled": False, "error": str(exc).splitlines()[0][:300]}
        if not result:
            return {"success": False, "cancelled": True}
        return {"success": True, "element": result}


manager = BrowserManager()


# ---------------------------------------------------------------------------
# 模块级命令入口（全部投递到工作线程；poll_events 除外）
# ---------------------------------------------------------------------------
def open_page(url: str, kind: str = "internal", headless: bool = False, timeout: int = 30, new_tab: bool = True, user_data_dir: str = "") -> dict:
    return _submit(lambda: manager._open_page(url, kind=kind, headless=headless, timeout=timeout, new_tab=new_tab, user_data_dir=user_data_dir))


def navigate(page_id: str, url: str, wait_until: str = "load") -> dict:
    return _submit(lambda: manager._navigate(page_id, url, wait_until=wait_until))


def click(page_id: str, selector: str, click_type: str = "click", selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
    return _submit(lambda: manager._click(page_id, selector, click_type=click_type, selector_type=selector_type, index=index, frame_sel=frame_sel))


def type_text(page_id: str, selector: str, text: str, delay: int = 0, selector_type: str = "css", clear_first: bool = True, index: Any = 1, frame_sel: str = "") -> dict:
    return _submit(lambda: manager._type(page_id, selector, text, delay=delay, selector_type=selector_type, clear_first=clear_first, index=index, frame_sel=frame_sel))


def extract(page_id: str, selector: str, attribute: str = "text", selector_type: str = "css", extract_all: bool = False, index: Any = 1, frame_sel: str = "") -> dict:
    return _submit(lambda: manager._extract(page_id, selector, attribute=attribute, selector_type=selector_type, extract_all=extract_all, index=index, frame_sel=frame_sel))


def execute_js(page_id: str, code: str) -> dict:
    return _submit(lambda: manager._execute_js(page_id, code))


def select_option(page_id: str, selector: str, select_by: str = "value", value: str = "", selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
    return _submit(lambda: manager._select_option(page_id, selector, select_by=select_by, value=value, selector_type=selector_type, index=index, frame_sel=frame_sel))


def screenshot(page_id: str, full_page: bool = False, selector: str = "", index: Any = 1, frame_selector: str = "") -> dict:
    return _submit(lambda: manager._screenshot(page_id, full_page=full_page, selector=selector, index=index, frame_selector=frame_selector))


def wait_for_element(page_id: str, selector: str, timeout: int = 10000, selector_type: str = "css", wait_type: str = "visible", index: Any = 1, frame_sel: str = "") -> dict:
    return _submit(lambda: manager._wait_for_element(page_id, selector, timeout_ms=timeout, selector_type=selector_type, wait_type=wait_type, index=index, frame_sel=frame_sel))


def element_state(page_id: str, selector: str, selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
    return _submit(lambda: manager._element_state(page_id, selector, selector_type=selector_type, index=index, frame_sel=frame_sel))


def start_pick(page_id: str) -> dict:
    return _submit(lambda: manager._start_pick(page_id))


def external_status() -> dict:
    return _submit(lambda: manager._external_status())


def external_pick(url: str = "", kind: str = "", timeout_sec: int = 180, headless: bool = False) -> dict:
    return _submit(lambda: manager._external_pick(url=url, kind=kind, timeout_sec=timeout_sec, headless=headless))


def hover(page_id: str, selector: str, selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
    return _submit(lambda: manager._hover(page_id, selector, selector_type=selector_type, index=index, frame_sel=frame_sel))


def drag(page_id: str, source: str, target: str, selector_type: str = "css", source_index: Any = 1, target_index: Any = 1, frame_sel: str = "") -> dict:
    return _submit(lambda: manager._drag(page_id, source, target, selector_type=selector_type, source_index=source_index, target_index=target_index, frame_sel=frame_sel))


def upload(page_id: str, selector: str, file_paths: str, selector_type: str = "css", index: Any = 1, frame_sel: str = "") -> dict:
    return _submit(lambda: manager._upload(page_id, selector, file_paths, selector_type=selector_type, index=index, frame_sel=frame_sel))


def download(page_id: str, trigger_selector: str = "", trigger_selector_type: str = "css", trigger_index: Any = 1, frame_sel: str = "", save_path: str = "", timeout_sec: int = 120) -> dict:
    return _submit(lambda: manager._download(page_id, trigger_selector=trigger_selector, trigger_selector_type=trigger_selector_type, trigger_index=trigger_index, frame_sel=frame_sel, save_path=save_path, timeout_sec=timeout_sec))


def handle_dialog(page_id: str, action: str = "accept", prompt_text: str = "", timeout: int = 5000) -> dict:
    return _submit(lambda: manager._handle_dialog(page_id, action=action, prompt_text=prompt_text, timeout=timeout))


def wait_for_load(page_id: str, state: str = "load", timeout: int = 30000) -> dict:
    return _submit(lambda: manager._wait_for_load(page_id, state=state, timeout=timeout))


def scroll(page_id: str, direction: str = "down", amount: int = 3) -> dict:
    return _submit(lambda: manager._scroll(page_id, direction=direction, amount=amount))


def get_html(page_id: str) -> str:
    return _submit(lambda: manager._get_html(page_id))


def get_links(page_id: str) -> list[dict]:
    return _submit(lambda: manager._get_links(page_id))


def get_form_fields(page_id: str) -> list[dict]:
    return _submit(lambda: manager._get_form_fields(page_id))


def close_page(page_id: str) -> dict:
    return _submit(lambda: manager._close_page(page_id))


def close_all() -> dict:
    return _submit(lambda: manager._close_all())


def get_pages() -> list[dict]:
    return _submit(lambda: manager._get_pages())


def get_active_page() -> Optional[dict]:
    return _submit(lambda: manager._get_active_page())


def set_active(page_id: str) -> dict:
    return _submit(lambda: manager._set_active(page_id))


def poll_events(since: int = 0) -> dict:
    """读取事件队列（不占浏览器工作线程；供前端桥接层轮询派发 onPageOpened/onScreenshot 等）。"""
    with manager._events_lock:
        events = [e for e in manager._events if e["id"] > int(since or 0)]
        nxt = manager._event_seq
    return {"events": events, "nextSince": nxt}


def status() -> dict:
    def _st():
        mgr = manager
        running = False
        try:
            running = bool(mgr._ctx is not None and mgr._ctx.pages is not None)
        except Exception:
            running = False
        return {
            "browserRunning": running,
            "kind": mgr._kind,
            "pages": len(mgr._pages),
            "activePageId": mgr._active_id,
            "browserKey": list(mgr._browser_key) if mgr._browser_key else None,
            "persistent": bool(mgr._persistent),
            "profileDir": mgr._profile_dir,
        }

    return _submit(_st)
