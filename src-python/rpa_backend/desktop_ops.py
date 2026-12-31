"""兼容旧「鼠标键盘 / 窗口 / 截图」组件的桌面命令（这里用 SendInput / ctypes）。"""
from __future__ import annotations

import base64
import io
import os
import time

from . import windows as win
from .common import InputRejected, hotkey as send_hotkey
from .common import mouse_button_pressed, mouse_click, mouse_down, mouse_move, mouse_move_to, mouse_up
from .common import mouse_wheel, press_vk, type_text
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
    "volumemute": 0xAD,
    "volumedown": 0xAE,
    "volumeup": 0xAF,
    "nexttrack": 0xB0,
    "prevtrack": 0xB1,
    "playpause": 0xB3,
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
                from .platform_utils import IS_WINDOWS
                if not IS_WINDOWS:
                    return None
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


def _drag_should_stop(should_stop) -> bool:
    try:
        return bool(should_stop and should_stop())
    except Exception:
        return True


def _drag_sleep(ms: float, should_stop) -> bool:
    """Stop-aware sleep; returns True if a stop was requested."""
    deadline = time.monotonic() + max(0.0, float(ms)) / 1000.0
    while True:
        if _drag_should_stop(should_stop):
            return True
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(0.01, left))


def _release_drag_button(button: str, should_stop) -> tuple[bool, bool, str]:
    """Never let a stop request interrupt cleanup. An accepted UP alone is not proof."""
    errors = []
    up_sent = False
    stopped = False
    for attempt in range(4):  # initial UP + at most three retries
        if attempt:
            time.sleep(0.04)
            stopped = _drag_should_stop(should_stop) or stopped
        if not up_sent:
            try:
                mouse_up(button)
                up_sent = True
            except Exception as exc:  # noqa: BLE001 - an UP failure must not skip cleanup
                errors.append(f"mouse_up 抬键注入失败: {exc}")
        try:
            # The async state can lag the insertion of the UP into the input queue.
            if up_sent:
                time.sleep(0.01)
            held = mouse_button_pressed(button)
        except Exception as exc:  # noqa: BLE001
            # If UP was accepted, retry just the read rather than sending a stray UP.
            errors.append(f"GetAsyncKeyState 核验失败: {exc}")
            continue
        if held:
            errors.append(f"{button} 物理键仍按住")
            up_sent = False
        elif up_sent:
            if errors:
                errors.append("重试后已确认抬键")
            return True, stopped, "; ".join(dict.fromkeys(errors))
    return False, stopped, "抬键未确认；" + "; ".join(dict.fromkeys(errors))


def drag(
    x1: float,
    y1: float,
    x2: float | None = None,
    y2: float | None = None,
    button: str = "left",
    duration_ms: int = 500,
    hold_ms: int = 80,
    points=None,
    release_hold_ms: int = 40,
    should_stop=None,
    before_press=None,
) -> dict:
    """Physical-pixel held-button drag/polyline with verified mouse-up in finally.

    The button is pressed only after hovering at the start, held for hold_ms, then
    moved through smooth interpolated points while polling should_stop(). Once
    DOWN is accepted, every exit attempts UP for that same button, retrying only
    on failure. Recovery does not turn a failed gesture into clean success.
    """
    btn = str(button or "left").lower()
    try:
        x1, y1 = int(round(float(x1))), int(round(float(y1)))
    except Exception:
        return {"success": False, "from": [0, 0], "to": [0, 0], "moved_steps": 0,
                "stopped": False, "down_sent": False, "released": True, "error": "drag 起点坐标无效"}
    path: list[list[int]] = [[x1, y1]]
    try:
        if btn not in ("left", "right", "middle"):
            raise ValueError("不支持的鼠标按钮")
        if points is not None:
            if not isinstance(points, (list, tuple)) or len(points) > 400:
                raise ValueError("最多支持 400 个坐标点")
            for p in points:
                if (not isinstance(p, (list, tuple)) or len(p) != 2
                        or any(type(v) not in (int, float) for v in p)):
                    raise ValueError("point must be [x,y]")
                path.append([int(round(float(p[0]))), int(round(float(p[1])))])
        elif x2 is not None and y2 is not None:
            path.append([int(round(float(x2))), int(round(float(y2)))])
        if len(path) < 2:
            return {"success": False, "from": [x1, y1], "to": [x1, y1], "moved_steps": 0,
                    "stopped": False, "down_sent": False, "released": True, "error": "drag 缺少终点或 points 路径"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "from": [x1, y1], "to": [x1, y1], "moved_steps": 0,
                "stopped": False, "down_sent": False, "released": True, "error": f"drag 路径无效: {exc}"}
    try:
        requested_duration_ms = int(duration_ms)
        duration_ms = max(50, min(15000, requested_duration_ms))
        hold_ms = max(0, min(1000, int(hold_ms)))
        release_hold_ms = max(0, min(1000, int(release_hold_ms)))
    except Exception:
        duration_ms, hold_ms, release_hold_ms = 500, 80, 40
        requested_duration_ms = duration_ms

    segments = len(path) - 1
    # Never shortcut a corner. Reduce interpolation first, then extend the
    # schedule when even the original waypoints would exceed 100 moves/s.
    duration_ms = max(duration_ms, 10 * segments)
    step_budget = duration_ms // 10
    desired = max(2, round(duration_ms / (segments * 20)))
    steps_per_seg = min(desired, 140, step_budget // segments)
    total_steps = steps_per_seg * segments

    moved = 0
    stopped = False
    ok = False
    error = ""
    down_sent: bool | None = False
    released = False
    cur = [x1, y1]
    try:
        stopped = _drag_should_stop(should_stop)
        if not stopped:
            mouse_move_to(x1, y1)
            stopped = _drag_sleep(35, should_stop)
        if not stopped and before_press is not None:
            # Hover may have opened another window over the original canvas.
            # Validate at the last possible moment, before taking button ownership.
            before_press(x1, y1)
            stopped = _drag_should_stop(should_stop)
        if not stopped:
            # None means delivery is uncertain. Only a definitive rejection can
            # safely skip cleanup once an attempt has started.
            down_sent = None
            try:
                mouse_down(btn)
            except InputRejected:
                down_sent = False
                raise
            down_sent = True
            if _drag_sleep(hold_ms, should_stop):
                stopped = True
        if not stopped:
            reached_end = True
            move_begin = time.perf_counter()
            global_step = 0
            for si in range(segments):
                if stopped:
                    break
                ax, ay = path[si]
                bx, by = path[si + 1]
                for step in range(1, steps_per_seg + 1):
                    if _drag_should_stop(should_stop):
                        stopped = True
                        reached_end = False
                        break
                    t = step / float(steps_per_seg)
                    nx = int(round(ax + (bx - ax) * t))
                    ny = int(round(ay + (by - ay) * t))
                    mouse_move_to(nx, ny)
                    cur = [nx, ny]
                    moved += 1
                    global_step += 1
                    # Absolute monotonic schedule: on Windows time.sleep can overshoot
                    # ~2x under coarse timer granularity, so sleep only the remaining
                    # time until this interpolated point's target instant.  If the
                    # machine falls behind, continue emitting points without adding
                    # extra cumulative delay.
                    target_t = move_begin + (duration_ms / 1000.0) * (global_step / float(total_steps))
                    delay = target_t - time.perf_counter()
                    if delay > 0:
                        if _drag_sleep(delay * 1000.0, should_stop):
                            stopped = True
                            reached_end = False
                            break
                    elif _drag_should_stop(should_stop):
                        stopped = True
                        reached_end = False
                        break
                if stopped:
                    break
            if not stopped:
                if _drag_sleep(release_hold_ms, should_stop):
                    stopped = True
                else:
                    ok = reached_end and moved > 0
    except Exception as exc:  # noqa: BLE001 - finally below must still raise the button
        error = f"{type(exc).__name__}: {exc}"
        if down_sent is None:
            error = "鼠标按下未确认；" + error
        ok = False
    finally:
        if down_sent is not False:
            released, stop_during_release, release_error = _release_drag_button(btn, should_stop)
            stopped = stopped or stop_during_release
            if release_error:
                error = (error + "; " if error else "") + release_error
        elif stopped:
            # Clean cancellation before DOWN: there is no button to release.
            released = True
    if stopped:
        ok = False
    return {
        "success": bool(ok and released and not stopped and not error),
        "from": [x1, y1],
        "to": cur,
        "moved_steps": int(moved),
        "requested_duration_ms": requested_duration_ms,
        "effective_duration_ms": duration_ms,
        "duration_extended": duration_ms > requested_duration_ms,
        "stopped": bool(stopped),
        "down_sent": down_sent,
        "released": bool(released),
        "error": error,
    }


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
    for title in ("DictaScript", "Free-RPA Next", "Free-RPA"):
        hits = win.find_windows(title_contains=title, process_name_filter="")
        for h in hits:
            if (h.get("processName") or "").lower() in (
                "dictascript.exe", "dictascript", "free-rpa-next.exe",
                "free-rpa-next-debug.exe", "free-rpa-next",
            ):
                return h
    return None


def _is_work_window(window: dict) -> bool:
    """Extra exclusions for implicit targeting, including tool windows with APPWINDOW."""
    if not str(window.get("title") or "").strip() or window.get("visible") is False:
        return False
    if str(window.get("processName") or "").lower() in {"shellexperiencehost.exe", "sihost.exe"}:
        return False
    if str(window.get("className") or "").lower() in {"tooltips_class32", "notifyiconoverflowwindow", "toastwnd"}:
        return False
    # WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT
    excluded = 0x00000008 | 0x00000080 | 0x08000000 | 0x00000020
    read_style = getattr(win.user32, "GetWindowLongW", None)
    style = read_style(int(window["hwnd"]), win.GWL_EXSTYLE) if read_style else window.get("exStyle", 0)
    return not (style & excluded)


def _mac_window_transform(title: str, dx: int, dy: int, dw: int, dh: int,
                          width: int | None, height: int | None) -> dict:
    """macOS：用 AXUIElement 移动/缩放非自身窗口（对标 Win32 SetWindowPos 版本）。"""
    from . import macos_ax
    own_pid = os.getpid()
    try:
        wins = win.list_windows(visible_only=True, title_only=True)
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"枚举窗口失败: {exc}"}
    wins = [w for w in wins
            if int(w.get("pid") or 0) != own_pid and int(w.get("hwnd") or 0) > 0]
    if title:
        want = title.lower()
        hits = [w for w in wins if want in str(w.get("title") or "").lower()]
    else:
        hits = [w for w in wins if str(w.get("title") or "").strip()]
        active = [w for w in hits if w.get("active")]
        if active:
            hits = active + [w for w in hits if not w.get("active")]
    if not hits:
        if title:
            return {"success": False, "error": f"未找到标题包含「{title}」的非自身窗口"}
        return {"success": False, "error": "没有找到可操作的非自身普通窗口"}
    target = hits[0]
    hwnd = int(target["hwnd"])
    before = dict(target.get("bounds") or {})
    nw = int(width) if width is not None else int(before.get("width", 0)) + int(dw)
    nh = int(height) if height is not None else int(before.get("height", 0)) + int(dh)
    nx = int(before.get("x", 0)) + int(dx)
    ny = int(before.get("y", 0)) + int(dy)
    try:
        res = macos_ax.ax_move_resize_window(hwnd, nx, ny, nw, nh)
        after = dict(res.get("bounds") or {})
        placed = bool(res.get("success")) and abs(int(after.get("x", 0)) - nx) <= 12             and abs(int(after.get("y", 0)) - ny) <= 12             and abs(int(after.get("width", 0)) - nw) <= 12             and abs(int(after.get("height", 0)) - nh) <= 12
        detail = (f"窗口「{str(target.get('title') or '')[:48]}」"
                  f"移到 ({int(after.get('x', 0))},{int(after.get('y', 0))}) "
                  f"尺寸 {int(after.get('width', 0))}×{int(after.get('height', 0))}")
        return {"success": placed, "ok": placed, "hwnd": hwnd,
                "title": str(target.get("title") or "")[:120],
                "before": before, "after": after, "detail": detail,
                "error": "" if placed else "AXUIElement 未达到目标位置/尺寸"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "hwnd": hwnd, "title": str(target.get("title") or "")[:120],
                "error": f"window_transform 失败: {type(exc).__name__}: {exc}"}


def window_transform(
    title: str = "",
    dx: int = 0,
    dy: int = 0,
    dw: int = 0,
    dh: int = 0,
    width: int | None = None,
    height: int | None = None,
) -> dict:
    """Move/resize a non-self normal window via Win32 SetWindowPos.

    Without a title, prefer the eligible foreground HWND over topmost widgets.
    When the mic brings DictaScript itself to the foreground, fall back to the
    first non-self normal window in Z order.
    """
    try:
        dx, dy, dw, dh = int(dx or 0), int(dy or 0), int(dw or 0), int(dh or 0)
        width = None if width is None else int(width)
        height = None if height is None else int(height)
    except Exception:
        return {"success": False, "error": "窗口变换参数必须是整数"}
    if not any((dx, dy, dw, dh, width is not None, height is not None)):
        return {"success": False, "error": "window_transform 至少需要一个有效变换参数"}
    title = str(title or "").strip()
    from .platform_utils import IS_MACOS
    if IS_MACOS:
        return _mac_window_transform(title, dx, dy, dw, dh, width, height)
    own_pid = os.getpid()
    own_processes = {"free-rpa-next.exe", "free-rpa-next-debug.exe", "dictascript.exe",
                     "dictascript 语音助手.exe", "dictascript-voice-cli.exe",
                     "free-rpa-voice-assistant.exe", "free-rpa-voice-cli.exe"}
    try:
        wins = win.list_windows(visible_only=True, title_only=True, include_tool_windows=False,
                                min_width=80, min_height=50)
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"枚举窗口失败: {exc}"}
    wins = [w for w in wins
            if int(w.get("pid") or 0) != own_pid and int(w.get("hwnd") or 0) > 0
            and int(w.get("pid") or 0) > 0
            and str(w.get("processName") or "").lower() not in own_processes]
    if title:
        want = title.lower()
        hits = [w for w in wins if want in str(w.get("title") or "").lower()]
    else:
        try:
            fg = int(win.user32.GetForegroundWindow() or 0)
            # Stable sort keeps the rest in Z order when the mic owns focus.
            wins.sort(key=lambda w: int(w["hwnd"]) != fg)
            hits = [w for w in wins if _is_work_window(w)]
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "error": f"核验工作窗口失败: {exc}"}
    if not hits:
        if title:
            return {"success": False, "error": f"未找到标题包含「{title}」的非自身窗口"}
        return {"success": False, "error": "没有找到可操作的非自身普通窗口"}
    target = hits[0]
    hwnd = int(target["hwnd"])
    try:
        if bool(win.user32.IsZoomed(hwnd)) or bool(win.user32.IsIconic(hwnd)):
            win.user32.ShowWindow(hwnd, win.SW_RESTORE)
            time.sleep(0.08)
        before = win._rect(hwnd)
        nw = int(width) if width is not None else int(before["width"]) + dw
        nh = int(height) if height is not None else int(before["height"]) + dh
        nw = max(80, min(12000, nw))
        nh = max(50, min(12000, nh))
        nx = int(before["x"]) + dx
        ny = int(before["y"]) + dy
        flags = 0x0010 | 0x0004  # SWP_NOACTIVATE | SWP_NOZORDER
        ok = bool(win.user32.SetWindowPos(hwnd, None, nx, ny, nw, nh, flags))
        time.sleep(0.08)
        after = win._rect(hwnd)
        placed = (ok and abs(int(after["x"]) - nx) <= 10 and abs(int(after["y"]) - ny) <= 10
                  and abs(int(after["width"]) - nw) <= 10 and abs(int(after["height"]) - nh) <= 10)
        detail = (f"窗口「{str(target.get('title') or '')[:48]}」"
                  f"移到 ({int(after['x'])},{int(after['y'])}) "
                  f"尺寸 {int(after['width'])}×{int(after['height'])}")
        return {"success": bool(placed), "ok": bool(placed), "hwnd": hwnd,
                "title": str(target.get("title") or "")[:120],
                "before": before, "after": after, "detail": detail,
                "error": "" if placed else "SetWindowPos 未达到目标位置/尺寸"}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "hwnd": hwnd, "title": str(target.get("title") or "")[:120],
                "error": f"window_transform 失败: {type(exc).__name__}: {exc}"}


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
        res = None
        if act == "activate":
            res = win.activate(hwnd)
        elif act == "minimize":
            res = win.minimize(hwnd)
        elif act == "maximize":
            res = win.maximize(hwnd)
        elif act == "restore":
            res = win.restore(hwnd)
        elif act == "close":
            res = win.close_window(hwnd)
        else:
            return {"success": False, "error": f"不支持的窗口操作: {act}"}
        if isinstance(res, dict):
            if res.get("success") is False:
                return {"success": False, "error": str(res.get("error") or f"{act} 操作未成功"), "target": target_name, "hwnd": hwnd}
            if act == "close" and res.get("closed") is False:
                return {"success": False, "error": "窗口未关闭（可能有未保存更改提示），请确认后再重试", "target": target_name, "hwnd": hwnd}
        return {"success": True, "target": target_name, "hwnd": hwnd}
    except Exception as exc:
        return {"success": False, "error": f"窗口操作失败: {exc}"}


def screenshot() -> dict:
    """全屏截图，返回 dataUrl（与旧版 desktop:screenshot 返回结构一致）。"""
    from .platform_utils import IS_MACOS
    if IS_MACOS:
        import struct
        import subprocess
        import tempfile
        tmp_path = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix="dictascript_shot_", suffix=".png")
            os.close(fd)
            proc = subprocess.run(["screencapture", "-x", tmp_path], capture_output=True, timeout=10)
            if proc.returncode == 0 and os.path.isfile(tmp_path):
                with open(tmp_path, "rb") as f:
                    raw = f.read()
                width, height = 0, 0
                if len(raw) >= 24 and raw[:8] == b"\x89PNG\r\n\x1a\n":
                    width, height = struct.unpack(">II", raw[16:24])
                data = base64.b64encode(raw).decode("ascii")
                out = {"success": True, "dataUrl": "data:image/png;base64," + data,
                       "width": width, "height": height}
                # 逻辑尺寸：OCR/模板匹配返回的是图片像素坐标，点击用的是逻辑坐标，
                # 前端按 logical/pixel 的比例换算（Retina 屏通常差 2 倍）。
                try:
                    from . import sysops as _sysops
                    logical = _sysops.screen_size_logical()
                    if logical:
                        out["logicalWidth"], out["logicalHeight"] = logical
                except Exception:
                    pass
                return out
        except Exception:
            pass
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(all_screens=True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        data = base64.b64encode(buf.getvalue()).decode("ascii")
        return {"success": True, "dataUrl": "data:image/png;base64," + data, "width": img.width, "height": img.height}
    except Exception as exc:
        return {"success": False, "error": str(exc)}
