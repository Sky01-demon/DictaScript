"""公共工具：DPI 感知、键鼠注入、剪贴板、控件类型归一化。"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from typing import Optional

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# 64 位下必须给 Win32 函数声明参数/返回类型：默认 c_int 会把 HGLOBAL 指针截断，
# 导致 GlobalAlloc / SetClipboardData 失败（剪贴板写入静默返回 False）。
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wintypes.BOOL
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wintypes.BOOL

ULONG_PTR = ctypes.c_size_t


def ensure_dpi_aware() -> None:
    """让本进程按物理像素工作（UIA 的 bounds 与鼠标坐标才一致）。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


ensure_dpi_aware()


# ---------- SendInput / 键鼠模拟 ----------
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000


def _send_inputs(items: list[INPUT]) -> None:
    if not items:
        return
    arr = (INPUT * len(items))(*items)
    size = ctypes.sizeof(INPUT)
    sent = user32.SendInput(len(items), arr, size)
    if sent != len(items):
        # 输入被拒（如目标窗口提权）时由调用方通过结果判定，这里不抛错以免打断流程
        pass


def _vk_input(vk: int, up: bool = False) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki.wVk = vk
    inp.u.ki.wScan = 0
    inp.u.ki.dwFlags = KEYEVENTF_KEYUP if up else 0
    inp.u.ki.time = 0
    inp.u.ki.dwExtraInfo = 0
    return inp


def press_vk(vk: int, hold_ms: int = 15) -> None:
    _send_inputs([_vk_input(vk), _vk_input(vk, up=True)])
    if hold_ms > 0:
        time.sleep(hold_ms / 1000.0)


def hotkey(vks: list[int]) -> None:
    """按顺序组合按键，例如 [VK_CONTROL, ord('A')]。"""
    downs = [_vk_input(v) for v in vks]
    ups = [_vk_input(v, up=True) for v in reversed(vks)]
    _send_inputs(downs)
    time.sleep(0.02)
    _send_inputs(ups)
    time.sleep(0.02)


def type_text(text: str, interval_ms: int = 0) -> None:
    """用 Unicode 注入逐字输入（中文/emoji 都可靠，不依赖剪贴板与输入法）。"""
    units = text.encode("utf-16-le")
    inputs: list[INPUT] = []
    for i in range(0, len(units), 2):
        code = int.from_bytes(units[i : i + 2], "little")
        down = INPUT()
        down.type = INPUT_KEYBOARD
        down.u.ki.wVk = 0
        down.u.ki.wScan = code
        down.u.ki.dwFlags = KEYEVENTF_UNICODE
        down.u.ki.time = 0
        down.u.ki.dwExtraInfo = 0
        up = INPUT()
        up.type = INPUT_KEYBOARD
        up.u.ki.wVk = 0
        up.u.ki.wScan = code
        up.u.ki.dwFlags = KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        up.u.ki.time = 0
        up.u.ki.dwExtraInfo = 0
        inputs.extend([down, up])
    _send_inputs(inputs)
    if interval_ms > 0:
        time.sleep(len(text) * interval_ms / 1000.0)


def mouse_move(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.01)


def mouse_click(x: int, y: int, button: str = "left", click_count: int = 1, interval_ms: int = 60) -> None:
    """在屏幕物理坐标点击（先移动光标，再按次数按下/抬起）。"""
    button = (button or "left").lower()
    down_flag, up_flag = {
        "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }.get(button, (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP))
    mouse_move(x, y)
    time.sleep(0.03)
    for i in range(max(1, int(click_count))):
        _send_inputs(
            [
                INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, down_flag, 0, 0))),
                INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, up_flag, 0, 0))),
            ]
        )
        if i + 1 < click_count:
            time.sleep(interval_ms / 1000.0)


def mouse_wheel(delta: int, horizontal: bool = False) -> None:
    flag = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
    _send_inputs([INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, ctypes.c_uint32(delta).value, flag, 0, 0)))])


# ---------- 剪贴板 ----------
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def set_clipboard_text(text: str) -> bool:
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ptr, ctypes.addressof(data), size)
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        return True
    finally:
        user32.CloseClipboard()


def get_clipboard_text() -> str:
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


# ---------- 通用小工具 ----------
def control_type_short(name: str) -> str:
    """uiautomation 的 'ButtonControl' → 'Button'，便于跨层匹配与前端展示。"""
    s = str(name or "")
    return s[:-7] if s.endswith("Control") and len(s) > 7 else s


def rect_dict(left: float, top: float, right: float, bottom: float) -> dict:
    return {
        "x": int(round(left)),
        "y": int(round(top)),
        "width": max(0, int(round(right - left))),
        "height": max(0, int(round(bottom - top))),
    }


def rect_center(bounds: Optional[dict]) -> tuple[int, int]:
    if not bounds or not bounds.get("width") or not bounds.get("height"):
        return (0, 0)
    return (
        int(round(bounds["x"] + bounds["width"] / 2)),
        int(round(bounds["y"] + bounds["height"] / 2)),
    )
