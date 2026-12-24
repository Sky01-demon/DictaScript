"""兼容旧「鼠标键盘 / 窗口 / 截图」组件的桌面命令（Electron 版是 PowerShell 脚本，这里用 SendInput / ctypes）。"""
from __future__ import annotations

import base64
import io
import time

from . import windows as win
from .common import hotkey as send_hotkey
from .common import mouse_click, mouse_move, mouse_wheel, press_vk, type_text
from .sysops import cursor_pos

_VK = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "space": 0x20,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "insert": 0x2D,
    "printscreen": 0x2C,
}
for _i in range(1, 13):
    _VK[f"f{_i}"] = 0x6F + _i

_VK_ALIASES = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "shift": "shift",
    "alt": "alt",
    "option": "alt",
    "win": "win",
    "windows": "win",
    "cmd": "win",
    "super": "win",
    "enter": "enter",
    "return": "enter",
    "esc": "esc",
    "escape": "esc",
    "del": "delete",
    "delete": "delete",
    "backspace": "backspace",
    "tab": "tab",
    "space": "space",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "pagedown": "pagedown",
    "insert": "insert",
    "printscreen": "printscreen",
    "f1": "f1",
    "f2": "f2",
    "f3": "f3",
    "f4": "f4",
    "f5": "f5",
    "f6": "f6",
    "f7": "f7",
    "f8": "f8",
    "f9": "f9",
    "f10": "f10",
    "f11": "f11",
    "f12": "f12",
}


def _vk_of(token: str) -> int | None:
    raw = str(token or "").strip()
    if not raw:
        return None
    low = raw.lower()
    canon = _VK_ALIASES.get(low, low)
    if canon in _VK:
        return _VK[canon]
    if len(raw) == 1:
        ch = raw.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch)
        if ch in "!@#$%^&*()_+-=[]{};:'\",.<>/?\\|`~":
            # 符号键用 VkKeyScanW 映射（含 Shift 状态时仍取基础键）
            try:
                import ctypes

                scan = ctypes.windll.user32.VkKeyScanW(ord(raw))
                if scan != -1:
                    return scan & 0xFF
            except Exception:
                pass
    return None


def _smooth_move(x: int, y: int, duration_ms: int) -> None:
    duration = max(0, int(duration_ms or 0))
    if duration <= 0:
        mouse_move(x, y)
        return
    sx, sy = cursor_pos()
    steps = max(2, min(60, duration // 16))
    for i in range(1, steps + 1):
        t = i / steps
        mouse_move(int(round(sx + (x - sx) * t)), int(round(sy + (y - sy) * t)))
        time.sleep(duration / 1000.0 / steps)


def click(
    x: float = 0,
    y: float = 0,
    button: str = "left",
    click_type: str = "click",
    click_count: int = 1,
    duration: int = 0,
) -> dict:
    tx, ty = int(round(x or 0)), int(round(y or 0))
    btn = str(button or "left").lower()
    ct = str(click_type or "click").lower()
    if ct == "move" or btn == "none":
        _smooth_move(tx, ty, duration)
        return {"success": True, "x": tx, "y": ty, "moved": True}
    _smooth_move(tx, ty, duration)
    count = max(1, int(click_count or 1))
    if ct == "dblclick":
        count = max(2, count)
    mouse_click(tx, ty, button=btn, click_count=count)
    return {"success": True, "x": tx, "y": ty}


def keys(text: str) -> dict:
    type_text(str(text or ""))
    return {"success": True}


def hotkey(keys_text: str) -> dict:
    tokens = [t for t in str(keys_text or "").replace(" ", "").split("+") if t]
    if not tokens:
        return {"success": False, "error": "无法识别的快捷键: " + str(keys_text or "")}
    vks: list[int] = []
    for tok in tokens:
        vk = _vk_of(tok)
        if vk is None:
            return {"success": False, "error": "无法识别的快捷键: " + str(keys_text or "")}
        vks.append(vk)
    # 单键（enter/tab/esc 等）：直接按一次，保留 keydown/keyup 间隔
    if len(vks) == 1:
        press_vk(vks[0])
    else:
        send_hotkey(vks)
    return {"success": True}


def scroll(x: float = 0, y: float = 0, direction: str = "down", amount: int = 3) -> dict:
    tx, ty = int(round(x or 0)), int(round(y or 0))
    if tx or ty:
        mouse_move(tx, ty)
        time.sleep(0.03)
    d = str(direction or "down").lower()
    n = max(1, int(amount or 3))
    if d == "up":
        mouse_wheel(120 * n)
    elif d == "down":
        mouse_wheel(-120 * n)
    elif d == "right":
        mouse_wheel(120 * n, horizontal=True)
    elif d == "left":
        mouse_wheel(-120 * n, horizontal=True)
    else:
        mouse_wheel(-120 * n)
    return {"success": True}


def _own_window():
    for title in ("Free-RPA Next", "Free-RPA"):
        hits = win.find_windows(title_contains=title, process_name_filter="")
        for h in hits:
            if (h.get("processName") or "").lower() in ("free-rpa-next.exe", "free-rpa-next-debug.exe", "free-rpa-next"):
                return h
    return None


def window_action(action: str = "maximize", title: str = "") -> dict:
    act = str(action or "maximize").lower()
    title = str(title or "").strip()
    if title:
        hits = win.find_windows(title_contains=title)
        if not hits:
            return {"success": False, "error": f"未找到标题包含「{title}」的窗口"}
        target = hits[0]
        target_name = title
    else:
        target = _own_window() or win.active_window()
        if not target:
            return {"success": False, "error": "找不到本应用窗口"}
        target_name = "本应用窗口"
    hwnd = int(target["hwnd"])
    try:
        if act == "activate":
            win.activate(hwnd)
        elif act == "minimize":
            win.minimize(hwnd)
        elif act == "maximize":
            win.maximize(hwnd)
        elif act == "restore":
            win.restore(hwnd)
        elif act == "close":
            win.close_window(hwnd)
        else:
            return {"success": False, "error": f"不支持的窗口操作: {act}"}
        return {"success": True, "target": target_name, "hwnd": hwnd}
    except Exception as exc:
        return {"success": False, "error": f"窗口操作失败: {exc}"}


def screenshot() -> dict:
    """全屏截图，返回 dataUrl（与旧 Electron desktop:screenshot 返回结构一致）。"""
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(all_screens=True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        data = base64.b64encode(buf.getvalue()).decode("ascii")
        return {"success": True, "dataUrl": "data:image/png;base64," + data, "width": img.width, "height": img.height}
    except Exception as exc:
        return {"success": False, "error": str(exc)}
