"""原生对话框（消息框 / 确认框 / 文件与目录选择），用 Win32 公共对话框 ctypes 实现。

不依赖 tkinter：Tauri 的 Python 运行时是 Nuitka 打包，Tk 的数据文件与插件容易成为额外负担；
comdlg32 / shell32 是系统自带，最轻量。
"""
from __future__ import annotations

import ctypes
import os
import threading

from .platform_utils import IS_MACOS, IS_WINDOWS, escape_applescript_string, run_osascript

if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    comdlg32 = ctypes.WinDLL("comdlg32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
else:
    wintypes = None  # type: ignore[assignment]
    user32 = comdlg32 = shell32 = ole32 = None  # type: ignore[assignment]

MB_OK = 0x00000000
MB_YESNO = 0x00000004
MB_ICONERROR = 0x00000010
MB_ICONQUESTION = 0x00000020
MB_ICONWARNING = 0x00000030
MB_ICONINFORMATION = 0x00000040
IDYES = 6

OFN_READONLY = 0x00000001
OFN_OVERWRITEPROMPT = 0x00000002
OFN_HIDEREADONLY = 0x00000004
OFN_NOCHANGEDIR = 0x00000008
OFN_PATHMUSTEXIST = 0x00000800
OFN_FILEMUSTEXIST = 0x00001000
OFN_ALLOWMULTISELECT = 0x00000200
OFN_EXPLORER = 0x00080000
OFN_NODEREFERENCELINKS = 0x00100000

BIF_RETURNONLYFSDIRS = 0x00000001
BIF_NEWDIALOGSTYLE = 0x00000040
BIF_EDITBOX = 0x00000010
BIF_USENEWUI = BIF_NEWDIALOGSTYLE | BIF_EDITBOX

MAX_PATH = 260
_FILE_BUFFER_CHARS = 65536


if IS_WINDOWS:
    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", ctypes.c_void_p),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", ctypes.c_void_p),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]


    class BROWSEINFOW(ctypes.Structure):
        _fields_ = [
            ("hwndOwner", wintypes.HWND),
            ("pidlRoot", ctypes.c_void_p),
            ("pszDisplayName", wintypes.LPWSTR),
            ("lpszTitle", wintypes.LPCWSTR),
            ("ulFlags", wintypes.UINT),
            ("lpfn", ctypes.c_void_p),
            ("lParam", wintypes.LPARAM),
            ("iImage", ctypes.c_int),
        ]


    user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    user32.MessageBoxW.restype = ctypes.c_int
    user32.GetForegroundWindow.restype = wintypes.HWND
    comdlg32.GetOpenFileNameW.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
    comdlg32.GetOpenFileNameW.restype = wintypes.BOOL
    comdlg32.GetSaveFileNameW.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
    comdlg32.GetSaveFileNameW.restype = wintypes.BOOL
    shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BROWSEINFOW)]
    shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR]
    shell32.SHGetPathFromIDListW.restype = wintypes.BOOL
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

    _tls = threading.local()


def _ensure_com() -> None:
    if getattr(_tls, "ready", False):
        return
    try:
        ole32.CoInitializeEx(None, 0x2)
    except Exception:
        pass
    _tls.ready = True


def _owner() -> int:
    try:
        return int(user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def message_box(kind: str = "info", title: str = "提示", message: str = "") -> dict:
    flags = MB_OK
    kind = (kind or "info").lower()
    icon = {
        "info": MB_ICONINFORMATION,
        "warning": MB_ICONWARNING,
        "error": MB_ICONERROR,
        "question": MB_ICONQUESTION,
    }.get(kind, MB_ICONINFORMATION)
    try:
        # Keep confirmations unowned: an owned message box is modal to whichever
        # window happened to be foreground (often the browser), so the user
        # cannot click the page while it is waiting for input.
        user32.MessageBoxW(0, str(message or ""), str(title or "提示"), flags | icon)
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    return {"success": True}


def confirm(title: str = "请确认", message: str = "") -> bool:
    try:
        # Unowned (not modal to the foreground browser). Login handlers should
        # prefer a polling wait loop anyway; this also makes generic dialogs safe.
        r = user32.MessageBoxW(0, str(message or ""), str(title or "请确认"), MB_YESNO | MB_ICONQUESTION)
        return int(r) == IDYES
    except Exception:
        return False


def _build_filter(filters) -> tuple[str, str]:
    """filters: [{name, extensions:[..]}] → (Win32 filter string, 默认扩展名)"""
    if not isinstance(filters, list) or not filters:
        return "所有文件 (*.*)\0*.*\0\0", ""
    parts = []
    default_ext = ""
    for item in filters:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "文件")
        exts = item.get("extensions") or []
        if isinstance(exts, str):
            exts = [exts]
        exts = [str(e).strip().lstrip("*.") for e in exts if str(e).strip().lstrip("*.")]
        if not exts:
            continue
        if not default_ext:
            default_ext = exts[0]
        patterns = ";".join("*." + e for e in exts)
        parts.append(f"{name} ({patterns})\0{patterns}\0")
    if not parts:
        return "所有文件 (*.*)\0*.*\0\0", ""
    parts.append("所有文件 (*.*)\0*.*\0")
    return "".join(parts) + "\0", default_ext


def _parse_multi(buf: str) -> list[str]:
    if not buf:
        return []
    if "\0" not in buf:
        return [buf]
    chunks = [c for c in buf.split("\0") if c]
    if not chunks:
        return []
    if len(chunks) == 1:
        return chunks
    base = chunks[0]
    return [os.path.join(base, name) for name in chunks[1:]]


def _open_dialog(mode: str, title: str, filters, default_path: str) -> list[str]:
    _ensure_com()
    filter_str, default_ext = _build_filter(filters)
    filter_buf = ctypes.create_unicode_buffer(filter_str, len(filter_str) + 1)
    buf = ctypes.create_unicode_buffer(_FILE_BUFFER_CHARS)
    if default_path:
        buf.value = str(default_path)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.hwndOwner = _owner()
    ofn.lpstrFilter = ctypes.cast(filter_buf, wintypes.LPCWSTR)
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = _FILE_BUFFER_CHARS
    ofn.lpstrTitle = str(title or "请选择")
    flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_HIDEREADONLY
    if mode == "openFiles":
        flags |= OFN_ALLOWMULTISELECT
    ofn.Flags = flags
    if default_ext:
        ofn.lpstrDefExt = default_ext
    if not comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
        return []
    return _parse_multi(buf.value)


def _save_dialog(title: str, filters, default_path: str) -> str:
    _ensure_com()
    filter_str, default_ext = _build_filter(filters)
    filter_buf = ctypes.create_unicode_buffer(filter_str, len(filter_str) + 1)
    buf = ctypes.create_unicode_buffer(_FILE_BUFFER_CHARS)
    if default_path:
        buf.value = str(default_path)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.hwndOwner = _owner()
    ofn.lpstrFilter = ctypes.cast(filter_buf, wintypes.LPCWSTR)
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = _FILE_BUFFER_CHARS
    ofn.lpstrTitle = str(title or "保存")
    ofn.Flags = OFN_EXPLORER | OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_HIDEREADONLY
    if default_ext:
        ofn.lpstrDefExt = default_ext
    if not comdlg32.GetSaveFileNameW(ctypes.byref(ofn)):
        return ""
    return buf.value


def _folder_dialog(title: str, default_path: str = "") -> str:
    _ensure_com()
    display = ctypes.create_unicode_buffer(MAX_PATH)
    bi = BROWSEINFOW()
    bi.hwndOwner = _owner()
    bi.pszDisplayName = ctypes.cast(display, wintypes.LPWSTR)
    bi.lpszTitle = str(title or "请选择文件夹")
    bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_USENEWUI
    pidl = shell32.SHBrowseForFolderW(ctypes.byref(bi))
    if not pidl:
        return ""
    try:
        path_buf = ctypes.create_unicode_buffer(MAX_PATH * 4)
        if shell32.SHGetPathFromIDListW(pidl, path_buf):
            return path_buf.value
        return ""
    finally:
        ole32.CoTaskMemFree(pidl)


def _mac_select_path(mode: str, title: str, default_path: str = "") -> list[str]:
    """macOS 原生选择器（AppleScript）。Windows 走原 Win32 对话框不变。"""
    t = escape_applescript_string(title or "请选择")
    m = str(mode or "openFile")
    if m in ("openFolder", "openDirectory"):
        script = f'POSIX path of (choose folder with prompt "{t}")'
    elif m == "saveFile":
        script = f'POSIX path of (choose file name with prompt "{t}")'
    elif m in ("openMultiFile", "openFiles"):
        script = (
            f'set fs to (choose file with prompt "{t}" with multiple selections allowed)\n'
            'set out to ""\n'
            'repeat with f in fs\n'
            '  set out to out & (POSIX path of f) & "\\n"\n'
            'end repeat\n'
            'return out'
        )
    else:
        script = f'POSIX path of (choose file with prompt "{t}")'
    rc, out, _ = run_osascript(script, timeout=300)
    if rc != 0 or not out:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def select_path(mode: str = "openFile", title: str = "请选择", filters=None, default_path: str = "") -> dict:
    mode = str(mode or "openFile")
    if IS_MACOS:
        try:
            paths = _mac_select_path(mode, title, default_path)
            return {"canceled": len(paths) == 0, "paths": paths}
        except Exception as exc:
            raise RuntimeError(f"对话框失败: {exc}")
    try:
        if mode == "openFolder":
            path = _folder_dialog(title, default_path)
            return {"canceled": not bool(path), "paths": [path] if path else []}
        if mode == "saveFile":
            path = _save_dialog(title, filters, default_path)
            return {"canceled": not bool(path), "paths": [path] if path else []}
        paths = _open_dialog(mode, title, filters, default_path)
        return {"canceled": len(paths) == 0, "paths": paths}
    except Exception as exc:
        raise RuntimeError(f"对话框失败: {exc}")


def open_file(default_name: str = "") -> dict:
    if IS_MACOS:
        paths = _mac_select_path("openFile", "打开流程", default_name)
        return {"canceled": len(paths) == 0, "filePaths": paths}
    paths = _open_dialog(
        "openFile",
        "打开流程",
        [{"name": "RPA Flow Files", "extensions": ["rpa", "json"]}],
        default_name,
    )
    return {"canceled": len(paths) == 0, "filePaths": paths}


def save_file(default_name: str = "workflow.json") -> dict:
    if IS_MACOS:
        paths = _mac_select_path("saveFile", "保存流程", default_name)
        return {"canceled": not bool(paths), "filePath": paths[0] if paths else ""}
    path = _save_dialog(
        "保存流程",
        [{"name": "RPA Flow Files", "extensions": ["rpa", "json"]}],
        default_name or "workflow.json",
    )
    return {"canceled": not bool(path), "filePath": path or ""}


if not IS_WINDOWS:
    def message_box(kind: str = "info", title: str = "提示", message: str = "") -> dict:  # type: ignore[misc]
        if IS_MACOS:
            t = escape_applescript_string(title or "提示")
            m = escape_applescript_string(message or "")
            icon = "stop" if kind == "error" else ("caution" if kind == "warning" else "note")
            rc, _, _ = run_osascript(f'display dialog "{m}" with title "{t}" buttons {{"确定"}} default button "确定" with icon {icon}', timeout=120)
            return {"shown": rc == 0}
        return {"shown": False}

    def confirm(title: str = "请确认", message: str = "") -> bool:  # type: ignore[misc]
        if IS_MACOS:
            t = escape_applescript_string(title or "请确认")
            m = escape_applescript_string(message or "")
            rc, out, _ = run_osascript(f'display dialog "{m}" with title "{t}" buttons {{"取消", "确定"}} default button "确定" with icon caution', timeout=120)
            return rc == 0 and "确定" in out
        return False


