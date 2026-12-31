"""Windows 窗口枚举与窗口级操作（纯 ctypes，不依赖第三方库）。"""
from __future__ import annotations

import ctypes
import time

from .common import ensure_dpi_aware
from .platform_utils import IS_MACOS, IS_WINDOWS, escape_applescript_string, run_osascript, unsupported_platform_message

ensure_dpi_aware()

if IS_WINDOWS:
    from ctypes import wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
else:
    wt = None  # type: ignore[assignment]
    user32 = None  # type: ignore[assignment]
    kernel32 = None  # type: ignore[assignment]

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
GW_OWNER = 4

SW_HIDE = 0
SW_SHOWNORMAL = 1
SW_SHOWMINIMIZED = 2
SW_MAXIMIZE = 3
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5
SW_MINIMIZE = 6
SW_RESTORE = 9

WM_CLOSE = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

if IS_WINDOWS:

    EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    user32.EnumWindows.argtypes = [EnumWindowsProc, wt.LPARAM]
    user32.EnumWindows.restype = wt.BOOL
    user32.IsWindow.argtypes = [wt.HWND]
    user32.IsWindow.restype = wt.BOOL
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.IsWindowEnabled.argtypes = [wt.HWND]
    user32.IsWindowEnabled.restype = wt.BOOL
    user32.IsIconic.argtypes = [wt.HWND]
    user32.IsIconic.restype = wt.BOOL
    user32.IsZoomed.argtypes = [wt.HWND]
    user32.IsZoomed.restype = wt.BOOL
    user32.GetForegroundWindow.restype = wt.HWND
    user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
    user32.GetWindow.restype = wt.HWND
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.BringWindowToTop.argtypes = [wt.HWND]
    user32.BringWindowToTop.restype = wt.BOOL
    user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    user32.AttachThreadInput.restype = wt.BOOL
    user32.SetFocus.argtypes = [wt.HWND]
    user32.SetFocus.restype = wt.HWND
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostMessageW.restype = wt.BOOL
    user32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
    user32.MoveWindow.restype = wt.BOOL
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.GetWindowRect.restype = wt.BOOL
    user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos.restype = wt.BOOL

    kernel32.GetCurrentThreadId.restype = wt.DWORD
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    # 这些系统壳窗口对自动化没有意义，列表里过滤掉
    _SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Button", "Static"}

    _process_name_cache: dict[int, str] = {}


class WindowError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _to_hwnd(hwnd: int) -> int:
    try:
        return int(hwnd)
    except Exception:
        raise WindowError("invalid_hwnd", f"无效的窗口句柄: {hwnd!r}")


def exists(hwnd: int) -> bool:
    try:
        return bool(user32.IsWindow(_to_hwnd(hwnd)))
    except Exception:
        return False


def _window_text(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 2)
    user32.GetWindowTextW(hwnd, buf, length + 2)
    return buf.value


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(260)
    n = user32.GetClassNameW(hwnd, buf, 260)
    return buf.value if n else ""


def _window_pid(hwnd: int) -> int:
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def process_name(pid: int) -> str:
    """按 PID 取进程可执行文件名（带缓存）。"""
    if pid in _process_name_cache:
        return _process_name_cache[pid]
    name = ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if handle:
        try:
            size = wt.DWORD(1024)
            buf = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                path = buf.value
                name = path.replace("/", "\\").rstrip("\\").split("\\")[-1]
        finally:
            kernel32.CloseHandle(handle)
    _process_name_cache[pid] = name
    return name


def _rect(hwnd: int) -> dict:
    r = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return {"x": 0, "y": 0, "width": 0, "height": 0}
    return {
        "x": int(r.left),
        "y": int(r.top),
        "width": max(0, int(r.right - r.left)),
        "height": max(0, int(r.bottom - r.top)),
    }


def get_window_info(hwnd: int) -> dict:
    hwnd = _to_hwnd(hwnd)
    if not user32.IsWindow(hwnd):
        raise WindowError("window_not_found", f"窗口已不存在（hwnd={hwnd}）")
    pid = _window_pid(hwnd)
    return {
        "hwnd": int(hwnd),
        "title": _window_text(hwnd),
        "className": _class_name(hwnd),
        "processName": process_name(pid),
        "pid": pid,
        "bounds": _rect(hwnd),
        "visible": bool(user32.IsWindowVisible(hwnd)),
        "enabled": bool(user32.IsWindowEnabled(hwnd)),
        "minimized": bool(user32.IsIconic(hwnd)),
        "maximized": bool(user32.IsZoomed(hwnd)),
        "active": bool(user32.GetForegroundWindow() == hwnd),
    }


def _is_alt_tab_window(hwnd: int) -> bool:
    """是否属于「任务栏/Alt+Tab 会显示」的普通应用窗口。"""
    exstyle = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if exstyle & WS_EX_TOOLWINDOW and not (exstyle & WS_EX_APPWINDOW):
        return False
    if user32.GetWindow(hwnd, GW_OWNER):
        return False
    return True


def list_windows(
    visible_only: bool = True,
    title_only: bool = False,
    include_tool_windows: bool = False,
    min_width: int = 0,
    min_height: int = 0,
) -> list[dict]:
    """枚举顶层窗口（按 Z 序，前台的在前）。"""
    foreground = user32.GetForegroundWindow()
    hwnds: list[int] = []

    def _cb(hwnd, _lparam):
        hwnds.append(int(hwnd))
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)

    out: list[dict] = []
    for hwnd in hwnds:
        try:
            if visible_only and not user32.IsWindowVisible(hwnd):
                continue
            if not include_tool_windows and not _is_alt_tab_window(hwnd):
                continue
            title = _window_text(hwnd)
            cls = _class_name(hwnd)
            if cls in _SKIP_CLASSES:
                continue
            if title_only and not title:
                continue
            bounds = _rect(hwnd)
            if min_width and bounds["width"] < min_width:
                continue
            if min_height and bounds["height"] < min_height:
                continue
            info = get_window_info(hwnd)
            info["title"] = title
            info["className"] = cls
            info["active"] = bool(foreground == hwnd)
            out.append(info)
        except Exception:
            continue
    return out


def find_windows(
    process_name_filter: str = "",
    title_contains: str = "",
    title_exact: str = "",
    class_name: str = "",
    visible_only: bool = True,
) -> list[dict]:
    proc_key = (process_name_filter or "").lower().replace(".exe", "")
    title_l = (title_contains or "").lower()
    title_e = (title_exact or "").strip()
    cls_key = (class_name or "").strip()
    hits = []
    for w in list_windows(visible_only=visible_only, include_tool_windows=True):
        if proc_key and w["processName"].lower().replace(".exe", "") != proc_key:
            continue
        if title_e and w["title"] != title_e:
            continue
        if title_l and title_l not in w["title"].lower():
            continue
        if cls_key and w["className"] != cls_key:
            continue
        hits.append(w)
    # 标题精确匹配的优先，其次有标题的
    hits.sort(key=lambda x: (0 if (title_e and x["title"] == title_e) else 1, 0 if x["title"] else 1))
    return hits


def active_window() -> dict | None:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    try:
        return get_window_info(hwnd)
    except Exception:
        return None


def _require(hwnd: int) -> int:
    h = _to_hwnd(hwnd)
    if not user32.IsWindow(h):
        raise WindowError("window_not_found", f"窗口已不存在（hwnd={h}）")
    return h


def activate(hwnd: int, timeout_ms: int = 800) -> dict:
    """把窗口带到前台并尽量激活（绕过 Windows 前台锁）。"""
    h = _require(hwnd)
    if user32.IsIconic(h):
        user32.ShowWindow(h, SW_RESTORE)
    else:
        user32.ShowWindow(h, SW_SHOW)
    target_tid = user32.GetWindowThreadProcessId(h, None)
    self_tid = kernel32.GetCurrentThreadId()
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached_fg = False
    attached_target = False
    try:
        if fg_tid and fg_tid != self_tid:
            attached_fg = bool(user32.AttachThreadInput(self_tid, fg_tid, True))
        if target_tid and target_tid != self_tid:
            attached_target = bool(user32.AttachThreadInput(self_tid, target_tid, True))
        user32.BringWindowToTop(h)
        user32.SetForegroundWindow(h)
        user32.SetFocus(h)
    finally:
        if attached_target:
            user32.AttachThreadInput(self_tid, target_tid, False)
        if attached_fg:
            user32.AttachThreadInput(self_tid, fg_tid, False)

    deadline = time.time() + max(0.1, timeout_ms / 1000.0)
    while time.time() < deadline:
        if user32.GetForegroundWindow() == h:
            break
        time.sleep(0.05)
    info = get_window_info(h)
    info["activated"] = bool(info["active"])
    return info


def minimize(hwnd: int) -> dict:
    h = _require(hwnd)
    user32.ShowWindow(h, SW_MINIMIZE)
    time.sleep(0.08)
    return get_window_info(h)


def maximize(hwnd: int) -> dict:
    h = _require(hwnd)
    user32.ShowWindow(h, SW_MAXIMIZE)
    time.sleep(0.12)
    return get_window_info(h)


def restore(hwnd: int) -> dict:
    h = _require(hwnd)
    user32.ShowWindow(h, SW_RESTORE)
    time.sleep(0.12)
    return get_window_info(h)


def close_window(hwnd: int, wait_ms: int = 500) -> dict:
    h = _require(hwnd)
    user32.PostMessageW(h, WM_CLOSE, 0, 0)
    deadline = time.time() + max(0.0, wait_ms / 1000.0)
    while time.time() < deadline:
        if not user32.IsWindow(h):
            return {"hwnd": int(h), "closed": True}
        time.sleep(0.05)
    return {"hwnd": int(h), "closed": not bool(user32.IsWindow(h))}


def move_resize(hwnd: int, x: int, y: int, width: int, height: int) -> dict:
    h = _require(hwnd)
    if user32.IsIconic(h):
        user32.ShowWindow(h, SW_RESTORE)
    ok = bool(user32.MoveWindow(h, int(x), int(y), max(1, int(width)), max(1, int(height)), True))
    time.sleep(0.08)
    info = get_window_info(h)
    info["success"] = ok
    return info


if not IS_WINDOWS:
    def _mac_frontmost_pid() -> int:
        if not IS_MACOS:
            return 0
        try:
            from AppKit import NSWorkspace  # type: ignore
            app = NSWorkspace.sharedWorkspace().frontmostApplication()
            if app is not None:
                return int(app.processIdentifier())
        except Exception:
            pass
        return 0

    def _mac_list_windows(include_invisible: bool = False, include_untitled: bool = False, only_top_level: bool = True) -> list[dict]:
        if not IS_MACOS:
            return []
        try:
            import Quartz  # type: ignore
            opts = Quartz.kCGWindowListExcludeDesktopElements
            if not include_invisible:
                opts |= Quartz.kCGWindowListOptionOnScreenOnly
            raw = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []
            front_pid = _mac_frontmost_pid()
            items: list[dict] = []
            seen_per_pid: dict[int, int] = {}
            for w in raw:
                layer = int(w.get("kCGWindowLayer", 0) or 0)
                if only_top_level and layer != 0:
                    continue
                pid = int(w.get("kCGWindowOwnerPID", 0) or 0)
                if pid <= 0:
                    continue
                pname = str(w.get("kCGWindowOwnerName", "") or "")
                wtitle = str(w.get("kCGWindowName", "") or "")
                b = w.get("kCGWindowBounds") or {}
                x = int(round(float(b.get("X", 0) or 0)))
                y = int(round(float(b.get("Y", 0) or 0)))
                width = int(round(float(b.get("Width", 0) or 0)))
                height = int(round(float(b.get("Height", 0) or 0)))
                if not include_invisible and (width <= 1 or height <= 1):
                    continue
                if not include_untitled and not wtitle.strip():
                    continue
                idx = seen_per_pid.get(pid, 0) + 1
                seen_per_pid[pid] = idx
                hwnd = pid * 1000 + idx
                items.append({
                    "hwnd": hwnd,
                    "title": wtitle or pname,
                    "className": pname,
                    "pid": pid,
                    "processName": pname,
                    "bounds": {"x": x, "y": y, "width": width, "height": height},
                    "visible": width > 0 and height > 0,
                    "minimized": False,
                    "maximized": False,
                    "active": (pid == front_pid and idx == 1),
                })
            return items
        except Exception:
            pass

        # 回退到 System Events AppleScript
        script = "\n".join([
            'tell application "System Events"',
            '  set out to ""',
            '  repeat with p in (every application process whose background only is false)',
            '    set pname to name of p',
            '    set pid to unix id of p',
            '    set isFront to frontmost of p',
            '    try',
            '      repeat with w in windows of p',
            '        set wtitle to name of w',
            '        set pos to position of w',
            '        set sz to size of w',
            '        set out to out & pid & "\\t" & pname & "\\t" & wtitle & "\\t" & (item 1 of pos) & "\\t" & (item 2 of pos) & "\\t" & (item 1 of sz) & "\\t" & (item 2 of sz) & "\\t" & isFront & "\\n"',
            '      end repeat',
            '    end try',
            '  end repeat',
            '  return out',
            'end tell',
        ])
        rc, out, _ = run_osascript(script, timeout=8)
        items = []
        if rc != 0 or not out:
            return items
        for idx, line in enumerate(out.splitlines(), start=1):
            parts = line.split("\t")
            if len(parts) < 8:
                continue
            pid = int(parts[0]) if parts[0].isdigit() else 0
            pname, wtitle = parts[1], parts[2]
            if not include_untitled and not wtitle.strip():
                continue
            try:
                x, y, w, h = int(parts[3]), int(parts[4]), int(parts[5]), int(parts[6])
            except Exception:
                x, y, w, h = 0, 0, 0, 0
            hwnd = pid * 1000 + idx
            items.append({
                "hwnd": hwnd,
                "title": wtitle,
                "className": pname,
                "pid": pid,
                "processName": pname,
                "bounds": {"x": x, "y": y, "width": w, "height": h},
                "visible": True,
                "minimized": False,
                "maximized": False,
                "active": parts[7].strip().lower() == "true",
            })
        return items

    def list_windows(  # type: ignore[misc]
        visible_only: bool = True,
        title_only: bool = False,
        include_tool_windows: bool = False,
        min_width: int = 0,
        min_height: int = 0,
        include_invisible: bool = False,
        include_untitled: bool = False,
        only_top_level: bool = True,
    ) -> list[dict]:
        """macOS 兼容签名：同时接受 Win32 风格过滤参数与内部 include_* 参数。"""
        wins = _mac_list_windows(
            include_invisible=include_invisible or not visible_only,
            include_untitled=include_untitled or not title_only,
            only_top_level=only_top_level,
        )
        out = []
        for w in wins:
            if min_width and int(w["bounds"]["width"]) < min_width:
                continue
            if min_height and int(w["bounds"]["height"]) < min_height:
                continue
            out.append(w)
        return out

    def find_windows(title_contains: str = "", process_name_filter: str = "", class_name: str = "", hwnd: int | None = None, **kwargs) -> list[dict]:  # type: ignore[misc]
        all_wins = list_windows(include_untitled=True)
        out = []
        tc = str(title_contains or kwargs.get("title") or "").lower()
        pf = str(process_name_filter or kwargs.get("process") or "").lower()
        cf = str(class_name or "").lower()
        for w in all_wins:
            if hwnd is not None and int(w["hwnd"]) != int(hwnd):
                continue
            if tc and tc not in str(w.get("title") or "").lower():
                continue
            if pf and pf not in str(w.get("processName") or "").lower():
                continue
            if cf and cf not in str(w.get("className") or "").lower():
                continue
            out.append(w)
        return out

    def active_window() -> dict | None:  # type: ignore[misc]
        wins = list_windows(include_untitled=True)
        for w in wins:
            if w.get("active"):
                return w
        if IS_MACOS:
            try:
                from AppKit import NSWorkspace  # type: ignore
                app = NSWorkspace.sharedWorkspace().frontmostApplication()
                if app is not None:
                    pid = int(app.processIdentifier())
                    pname = str(app.localizedName() or "")
                    return {
                        "hwnd": pid * 1000 + 1,
                        "title": pname,
                        "className": pname,
                        "pid": pid,
                        "processName": pname,
                        "bounds": {"x": 0, "y": 0, "width": 0, "height": 0},
                        "visible": True,
                        "minimized": False,
                        "maximized": False,
                        "active": True,
                    }
            except Exception:
                pass
        return wins[0] if wins else None

    def get_window_info(hwnd: int) -> dict:  # type: ignore[misc]
        for w in list_windows(include_untitled=True):
            if int(w["hwnd"]) == int(hwnd):
                return w
        raise WindowError("not_found", f"未找到窗口句柄 {hwnd}")

    def activate(hwnd: int, timeout_ms: int = 800) -> dict:  # type: ignore[misc]
        if not IS_MACOS:
            raise WindowError("unsupported_platform", unsupported_platform_message("窗口激活"))
        pid = int(hwnd) // 1000 if int(hwnd) >= 1000 else int(hwnd)
        try:
            from AppKit import NSRunningApplication, NSApplicationActivateIgnoringOtherApps  # type: ignore
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app is not None and app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps):
                return {"hwnd": int(hwnd), "activated": True}
        except Exception:
            pass
        rc, _, err = run_osascript(f'tell application "System Events" to set frontmost of (first application process whose unix id is {pid}) to true', timeout=5)
        if rc != 0:
            raise WindowError("activate_failed", err or f"无法激活窗口 {hwnd}")
        return {"hwnd": int(hwnd), "activated": True}

    def minimize(hwnd: int) -> dict:  # type: ignore[misc]
        if not IS_MACOS:
            raise WindowError("unsupported_platform", unsupported_platform_message("按 HWND 最小化窗口"))
        from . import macos_ax
        try:
            return macos_ax.ax_minimize_window(int(hwnd))
        except macos_ax.MacAXError as exc:
            raise WindowError(exc.code, exc.message)

    def maximize(hwnd: int) -> dict:  # type: ignore[misc]
        if not IS_MACOS:
            raise WindowError("unsupported_platform", unsupported_platform_message("按 HWND 最大化窗口"))
        from . import macos_ax
        try:
            return macos_ax.ax_maximize_window(int(hwnd))
        except macos_ax.MacAXError as exc:
            raise WindowError(exc.code, exc.message)

    def restore(hwnd: int) -> dict:  # type: ignore[misc]
        return activate(hwnd)

    def close_window(hwnd: int, wait_ms: int = 500) -> dict:  # type: ignore[misc]
        if not IS_MACOS:
            raise WindowError("unsupported_platform", unsupported_platform_message("按 HWND 关闭窗口"))
        from . import macos_ax
        try:
            return macos_ax.ax_close_window(int(hwnd))
        except macos_ax.MacAXError as exc:
            raise WindowError(exc.code, exc.message)

    def move_resize(hwnd: int, x: int, y: int, width: int, height: int) -> dict:  # type: ignore[misc]
        if not IS_MACOS:
            raise WindowError("unsupported_platform", unsupported_platform_message("按 HWND 移动/缩放窗口"))
        from . import macos_ax
        try:
            return macos_ax.ax_move_resize_window(int(hwnd), int(x), int(y), int(width), int(height))
        except macos_ax.MacAXError as exc:
            raise WindowError(exc.code, exc.message)
