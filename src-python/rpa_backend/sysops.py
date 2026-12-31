"""系统交互：系统信息、命令行执行、剪贴板（兼容旧 Electron IPC 的 system:* 通道）。"""
from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import socket
import subprocess
import tempfile
import time
from .common import get_clipboard_text, set_clipboard_text
from .platform_utils import (
    IS_MACOS,
    IS_WINDOWS,
    escape_applescript_string,
    get_app_data_dir,
    open_path_in_os,
    run_osascript,
    subprocess_win_kwargs,
)

if IS_WINDOWS:
    from ctypes import wintypes

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]


def _total_memory_gb() -> float:
    if IS_WINDOWS:
        try:
            st = MemoryStatusEx()
            st.dwLength = ctypes.sizeof(MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return round(st.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            pass
        return 0.0
    if IS_MACOS:
        try:
            proc = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                return round(int(proc.stdout.strip()) / (1024 ** 3), 1)
        except Exception:
            pass
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and page_size > 0:
            return round((pages * page_size) / (1024 ** 3), 1)
    except Exception:
        pass
    return 0.0


def _local_ip() -> str:
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = info[4][0]
            if addr and not addr.startswith("127."):
                return addr
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


def system_info() -> dict:
    return {
        "username": os.environ.get("USERNAME") or os.environ.get("USER") or "",
        "hostname": socket.gethostname(),
        "platform": "Windows" if os.name == "nt" else platform.system(),
        "release": platform.release(),
        "ip": _local_ip(),
        "cpus": os.cpu_count() or 0,
        "totalMemoryGb": _total_memory_gb(),
        "tempDir": tempfile.gettempdir(),
    }


def _decode(raw: bytes | None) -> str:
    if not raw:
        return ""
    for enc in ("utf-8", "gb18030", "mbcs"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def run_command(command: str, work_dir: str = "", timeout_sec: int = 30) -> dict:
    cmd = str(command or "")
    if not cmd.strip():
        return {"stdout": "", "stderr": "命令为空", "exitCode": -1}
    cwd = work_dir if work_dir and os.path.isdir(work_dir) else None
    timeout = max(1, int(float(timeout_sec or 30)))
    started = time.time()
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=cwd,
            timeout=timeout,
            capture_output=True,
            **subprocess_win_kwargs(),
        )
        return {
            "stdout": _decode(proc.stdout),
            "stderr": _decode(proc.stderr),
            "exitCode": int(proc.returncode if proc.returncode is not None else -1),
            "elapsedMs": int((time.time() - started) * 1000),
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "stdout": _decode(exc.stdout),
            "stderr": f"命令执行超时（{timeout} 秒）",
            "exitCode": 1,
            "elapsedMs": int((time.time() - started) * 1000),
        }
    except Exception as exc:
        return {"stdout": "", "stderr": str(exc), "exitCode": 1, "elapsedMs": int((time.time() - started) * 1000)}


def clipboard_read() -> str:
    return get_clipboard_text()


def clipboard_write(text: str) -> dict:
    try:
        ok = set_clipboard_text("" if text is None else str(text))
        return {"success": bool(ok)} if ok else {"success": False, "error": "写入剪贴板失败"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


def cursor_pos() -> tuple[int, int]:
    if IS_WINDOWS:
        pt = wintypes.POINT()
        try:
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                return int(pt.x), int(pt.y)
        except Exception:
            pass
        return 0, 0
    if IS_MACOS:
        try:
            class _CGPoint(ctypes.Structure):
                _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            cg.CGEventCreate.argtypes = [ctypes.c_void_p]
            cg.CGEventCreate.restype = ctypes.c_void_p
            cg.CGEventGetLocation.argtypes = [ctypes.c_void_p]
            cg.CGEventGetLocation.restype = _CGPoint
            cg.CFRelease.argtypes = [ctypes.c_void_p]
            cg.CFRelease.restype = None
            evt = cg.CGEventCreate(None)
            if evt:
                try:
                    pt = cg.CGEventGetLocation(evt)
                    return int(round(pt.x)), int(round(pt.y))
                finally:
                    cg.CFRelease(evt)
        except Exception:
            pass
    return 0, 0


def screen_size_logical() -> tuple[int, int] | None:
    """主屏的逻辑尺寸（点击坐标所在坐标系）。截图/OCR 给的是像素，Retina 差 2 倍。"""
    if IS_MACOS:
        try:
            import Quartz
            b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
            w, h = int(round(b.size.width)), int(round(b.size.height))
            if w > 0 and h > 0:
                return w, h
        except Exception:
            pass
    if IS_WINDOWS:
        try:
            w = ctypes.windll.user32.GetSystemMetrics(0)
            h = ctypes.windll.user32.GetSystemMetrics(1)
            if w > 0 and h > 0:
                return int(w), int(h)
        except Exception:
            pass
    return None


# ---------------- 系统通知 ----------------
def _ps_exe() -> str:
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    exe = os.path.join(sysroot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return exe if os.path.isfile(exe) else (shutil.which("powershell") or "powershell")


def _xml_escape(s: str) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))


def notify(title: str = "DictaScript", message: str = "") -> bool:
    """系统通知：Windows 使用 WinRT Toast，macOS 使用 osascript 通知中心。失败返回 False。"""
    if IS_MACOS:
        t = escape_applescript_string(title or "DictaScript")
        b = escape_applescript_string(message or "")
        rc, _, _ = run_osascript(f'display notification "{b}" with title "{t}"', timeout=8)
        return rc == 0
    if not IS_WINDOWS:
        return False
    t = _xml_escape(title or "DictaScript")
    b = _xml_escape(message or "")
    xml = f'<toast><visual><binding template="ToastText02"><text id="1">{t}</text><text id="2">{b}</text></binding></visual></toast>'
    xml_lit = "'" + xml.replace("'", "''") + "'"
    for app_id in ("DictaScript", r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"):
        app_lit = "'" + app_id.replace("'", "''") + "'"
        script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null; "
            "$xml = [Windows.Data.Xml.Dom.XmlDocument]::new(); "
            f"$xml.LoadXml({xml_lit}); "
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier({app_lit}).Show($toast)"
        )
        try:
            proc = subprocess.run(
                [_ps_exe(), "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0:
                return True
        except Exception:
            continue
    return False


# ---------------- 失败自动截图（排障留证） ----------------
def error_screenshot_dir() -> str:
    return os.path.join(get_app_data_dir(), "error-screenshots")


def capture_error_screenshot(node_label: str = "") -> str | None:
    """截全屏存档；文件名带时间戳与节点标签；失败返回 None（排障动作不能掩盖原始错误）。"""
    d = error_screenshot_dir()
    os.makedirs(d, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    safe = re.sub(r'[\\/:*?"<>|\s]+', "_", str(node_label or "节点"))[:40]
    path = os.path.join(d, f"err_{stamp}_{safe}.png")
    if IS_MACOS:
        try:
            proc = subprocess.run(["screencapture", "-x", path], capture_output=True, timeout=10)
            if proc.returncode == 0 and os.path.isfile(path):
                return path
        except Exception:
            pass
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab()
        img.save(path)
        return path
    except Exception:
        return None


def open_error_screenshots() -> dict:
    try:
        d = error_screenshot_dir()
        os.makedirs(d, exist_ok=True)
        open_path_in_os(d)
        return {"success": True}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": str(exc)}
