"""桌面操作录制：全局记录鼠标点击、滚轮、键盘输入，并附带当时的窗口上下文。

返回两类数据：
- events：原始事件（时间戳、键/坐标、窗口），便于回放或二次分析；
- steps：归并后的操作步骤（点击 / 滚动 / 连续文本 / 快捷键 / 单键），便于映射成 RPA 流程。
"""
from __future__ import annotations

import threading
import time
from typing import Any
import ctypes
import os
import sys

# pynput is LGPLv3 and intentionally NOT compiled into runtime.exe. Release
# bundles ship its unmodified source under runtime/vendor/pynput (with the
# licence) and load it from there, so users can inspect/replace that library
# without rebuilding the executable. Source checkouts resolve the normal venv.
try:
    from pynput import keyboard, mouse
except ModuleNotFoundError:
    _here = os.path.dirname(os.path.abspath(__file__))
    _candidates = [
        os.environ.get("RPA_PYNPUT_VENDOR", ""),
        os.path.join(os.path.dirname(os.path.abspath(sys.executable)), "vendor"),
        os.path.join(os.path.dirname(os.path.dirname(_here)), "vendor"),
    ]
    for _candidate in _candidates:
        if _candidate and os.path.isfile(os.path.join(_candidate, "pynput", "__init__.py")):
            sys.path.insert(0, _candidate)
            break
    from pynput import keyboard, mouse

from . import windows as win


# macOS：pynput 在键盘监听线程启动时会调用 TIS/TSM 读取当前键盘输入源
# （keycode_context -> TISCopyCurrentKeyboardInputSource / TISGetInputSourceProperty）。
# 进程一旦初始化过 AppKit（Tk 窗口、Tauri/Cocoa 主循环等），这些 API 只能在主线程调用，
# 在监听线程上调用会触发 HIToolbox 的 dispatch_assert_queue 检查并以 SIGTRAP 终止整个进程
# （表现为「Python 意外退出」）。
#
# 处理方式：键盘布局只在主线程读取并缓存；导入本模块时（通常在主线程）先预读一次。
# 非主线程调用 keycode_context 时只返回缓存，绝不调用 TIS，也不等待主线程
# （等待会让监听线程迟迟装不上事件监听，导致录制期间丢按键）。
# 监听线程保存的 context 在 pynput 中并未参与按键解析（按键字符来自
# CGEventKeyboardGetUnicodeString），所以缓存缺失时返回空布局也不影响录制。
_MAC_KEYCODE_CACHE: dict[str, Any] = {"context": None}


def _install_macos_keycode_context_guard() -> None:
    if sys.platform != "darwin":
        return
    try:
        from pynput._util import darwin as pynput_darwin
        from pynput.keyboard import _darwin as pynput_keyboard_darwin
    except Exception:  # noqa: BLE001
        return
    original = getattr(pynput_darwin, "keycode_context", None)
    if original is None or getattr(original, "_dictascript_main_thread_guard", False):
        return

    import contextlib

    def _read_on_main_thread():
        with original() as context:
            keyboard_type, layout_data = context
            snapshot = (keyboard_type, bytes(layout_data) if layout_data is not None else None)
        _MAC_KEYCODE_CACHE["context"] = snapshot
        return snapshot

    @contextlib.contextmanager
    def keycode_context():
        if threading.current_thread() is threading.main_thread():
            try:
                snapshot = _read_on_main_thread()
            except Exception:  # noqa: BLE001
                snapshot = _MAC_KEYCODE_CACHE["context"] or (0, None)
        else:
            snapshot = _MAC_KEYCODE_CACHE["context"] or (0, None)
        yield snapshot

    keycode_context._dictascript_main_thread_guard = True  # type: ignore[attr-defined]
    pynput_darwin.keycode_context = keycode_context
    if getattr(pynput_keyboard_darwin, "keycode_context", None) is original:
        pynput_keyboard_darwin.keycode_context = keycode_context

    if threading.current_thread() is threading.main_thread():
        try:
            _read_on_main_thread()
        except Exception:  # noqa: BLE001
            pass


_install_macos_keycode_context_guard()

_MAX_EVENTS = 5000
_TYPING_GAP_MS = 800


def _os_modifiers() -> set[str]:
    """用 GetAsyncKeyState 兜底读取当前修饰键状态。

    pynput 的修饰键回调是异步派发的，高负载时可能晚于组合键里的字母到达；
    如果只信回调维护的 _mods，就会把 Ctrl+C 记成「控制字符」而不是快捷键。
    事件到达瞬间直接问一次 OS 键状态，最可靠。
    """
    from .platform_utils import IS_WINDOWS
    out: set[str] = set()
    if not IS_WINDOWS:
        return out
    try:
        u = ctypes.windll.user32
        if u.GetAsyncKeyState(0x11) & 0x8000:
            out.add(_CTRL)
        if u.GetAsyncKeyState(0x10) & 0x8000:
            out.add(_SHIFT)
        if u.GetAsyncKeyState(0x12) & 0x8000:
            out.add(_ALT)
        if (u.GetAsyncKeyState(0x5B) & 0x8000) or (u.GetAsyncKeyState(0x5C) & 0x8000):
            out.add(_WIN)
    except Exception:
        pass
    return out

_SHIFT = "shift"
_CTRL = "ctrl"
_ALT = "alt"
_WIN = "win"

def _key_map(pairs):
    """Build a Key->label map, skipping keys the current OS pynput build lacks.

    Windows pynput exposes insert/print_screen; macOS builds often do not.
    Skipping missing attrs keeps module import working cross-platform.
    """
    out = {}
    for attr, label in pairs:
        key = getattr(keyboard.Key, attr, None)
        if key is not None:
            out[key] = label
    return out


_MODIFIER_KEYS = _key_map([
    ("shift", _SHIFT),
    ("shift_l", _SHIFT),
    ("shift_r", _SHIFT),
    ("ctrl", _CTRL),
    ("ctrl_l", _CTRL),
    ("ctrl_r", _CTRL),
    ("alt", _ALT),
    ("alt_l", _ALT),
    ("alt_r", _ALT),
    ("alt_gr", _ALT),
    ("cmd", _WIN),
    ("cmd_l", _WIN),
    ("cmd_r", _WIN),
])

_SPECIAL_KEYS = _key_map([
    ("space", "space"),
    ("enter", "enter"),
    ("tab", "tab"),
    ("backspace", "backspace"),
    ("delete", "delete"),
    ("esc", "esc"),
    ("up", "up"),
    ("down", "down"),
    ("left", "left"),
    ("right", "right"),
    ("home", "home"),
    ("end", "end"),
    ("page_up", "page_up"),
    ("page_down", "page_down"),
    ("insert", "insert"),
    ("print_screen", "print_screen"),
    ("caps_lock", "caps_lock"),
])


class Recorder:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[dict] = []
        self._steps: list[dict] = []
        self._recording = False
        self._started_at = 0.0
        self._mouse_listener = None
        self._keyboard_listener = None
        self._mods: set[str] = set()
        self._window_cache: tuple[float, dict | None] = (0.0, None)
        self._truncated = False
        self._include_mouse = True
        self._include_keyboard = True
        self._include_scroll = True

    # ---------- 状态 ----------
    def status(self) -> dict:
        with self._lock:
            return {
                "recording": self._recording,
                "eventCount": len(self._events),
                "stepCount": len(self._steps),
                "elapsedMs": int((time.time() - self._started_at) * 1000) if self._recording else 0,
                "truncated": self._truncated,
                "modifiers": sorted(self._mods),
            }

    def _window_context(self, fresh: bool = False) -> dict | None:
        now = time.time()
        if not fresh and now - self._window_cache[0] < 0.4 and self._window_cache[1] is not None:
            return self._window_cache[1]
        try:
            info = win.active_window()
            ctx = None
            if info:
                ctx = {
                    "hwnd": int(info["hwnd"]),
                    "title": info.get("title", ""),
                    "processName": info.get("processName", ""),
                    "className": info.get("className", ""),
                }
            self._window_cache = (now, ctx)
            return ctx
        except Exception:
            return None

    def _push(self, event: dict) -> None:
        with self._lock:
            if len(self._events) >= _MAX_EVENTS:
                self._truncated = True
                return
            self._events.append(event)

    # ---------- 启动 / 停止 ----------
    def start(self, include_mouse: bool = True, include_keyboard: bool = True, include_scroll: bool = True) -> dict:
        if self._recording:
            raise RuntimeError("已经在录制中")
        self._events = []
        self._steps = []
        self._mods = set()
        self._window_cache = (0.0, None)
        self._truncated = False
        self._include_mouse = bool(include_mouse)
        self._include_keyboard = bool(include_keyboard)
        self._include_scroll = bool(include_scroll)
        self._started_at = time.time()
        self._recording = True
        if self._include_mouse or self._include_scroll:
            self._mouse_listener = mouse.Listener(on_click=self._on_click, on_scroll=self._on_scroll)
            self._mouse_listener.start()
        if self._include_keyboard:
            self._keyboard_listener = keyboard.Listener(on_press=self._on_press, on_release=self._on_release)
            self._keyboard_listener.start()
        return self.status()

    def stop(self) -> dict:
        if not self._recording:
            return {"recording": False, "events": [], "steps": [], "eventCount": 0, "stepCount": 0, "elapsedMs": 0}
        self._recording = False
        for listener in (self._mouse_listener, self._keyboard_listener):
            try:
                if listener is not None:
                    listener.stop()
            except Exception:
                pass
        for listener in (self._mouse_listener, self._keyboard_listener):
            try:
                if listener is not None:
                    listener.join(timeout=1.0)
            except Exception:
                pass
        self._mouse_listener = None
        self._keyboard_listener = None
        elapsed = int((time.time() - self._started_at) * 1000)
        with self._lock:
            events = list(self._events)
            self._steps = build_steps(events)
            steps = list(self._steps)
            truncated = self._truncated
        return {
            "recording": False,
            "events": events,
            "steps": steps,
            "eventCount": len(events),
            "stepCount": len(steps),
            "elapsedMs": elapsed,
            "truncated": truncated,
        }

    def clear(self) -> dict:
        with self._lock:
            self._events = []
            self._steps = []
            self._truncated = False
        return self.status()

    # ---------- 事件回调 ----------
    def _ts(self) -> int:
        return int((time.time() - self._started_at) * 1000)

    def _on_click(self, x, y, button, pressed) -> None:
        if not self._recording or not self._include_mouse or not pressed:
            return
        btn = "left" if button == mouse.Button.left else "right" if button == mouse.Button.right else "middle"
        self._push(
            {
                "kind": "click",
                "ts": self._ts(),
                "x": int(x),
                "y": int(y),
                "button": btn,
                # 点击会切换前台窗口：必须实时取，不能吃 0.4 秒缓存（否则刚切窗口的第一次点击会被记到旧窗口）
                "window": self._window_context(fresh=True),
            }
        )

    def _on_scroll(self, x, y, dx, dy) -> None:
        if not self._recording or not self._include_scroll:
            return
        self._push(
            {
                "kind": "scroll",
                "ts": self._ts(),
                "x": int(x),
                "y": int(y),
                "dx": int(dx),
                "dy": int(dy),
                "window": self._window_context(fresh=True),
            }
        )

    def _on_press(self, key) -> None:
        if not self._recording or not self._include_keyboard:
            return
        if key in _MODIFIER_KEYS:
            self._mods.add(_MODIFIER_KEYS[key])
            return
        name = _SPECIAL_KEYS.get(key)
        char = getattr(key, "char", None)
        vk = getattr(key, "vk", None)
        if name is None and char is None:
            # 未知特殊键：用 pynput 名字
            name = str(key).replace("Key.", "")
        mods = sorted(set(self._mods) | _os_modifiers())
        # Ctrl/Alt/Win + 普通键：pynput 对控制组合键给出的 char 是不可打印控制字符（如 Ctrl+C → '\x03'），
        # 这种要按 vk 还原成字母记成快捷键，而不是丢掉。
        if mods and name is None and (char is None or ord(char) < 32):
            if isinstance(vk, int) and 32 < vk < 127:
                char = chr(vk).lower()
            else:
                char = None
        if char is not None:
            # 控制字符（Ctrl+A 等）不按可打印文本记
            if ord(char) < 32:
                char = None
                name = name or "ctrl_char"
        if char is not None and mods:
            self._push(
                {
                    "kind": "hotkey",
                    "ts": self._ts(),
                    "keys": "+".join(mods + [char.lower()]),
                    "window": self._window_context(),
                }
            )
        elif char is not None:
            self._push({"kind": "char", "ts": self._ts(), "char": char, "window": self._window_context()})
        else:
            self._push(
                {
                    "kind": "key",
                    "ts": self._ts(),
                    "key": name or "unknown",
                    "mods": mods,
                    "window": self._window_context(),
                }
            )

    def _on_release(self, key) -> None:
        if not self._recording:
            return
        if key in _MODIFIER_KEYS:
            self._mods.discard(_MODIFIER_KEYS[key])


def _short_window(window: dict | None) -> dict:
    if not window:
        return {}
    return {
        "hwnd": window.get("hwnd", 0),
        "title": window.get("title", ""),
        "processName": window.get("processName", ""),
    }


def build_steps(events: list[dict]) -> list[dict]:
    """把原始事件归并成操作步骤（连续文字合并为 text，点击/滚动/快捷键各自成步）。"""
    steps: list[dict] = []
    text_buf = ""
    text_start = 0
    last_ts = 0
    text_window: dict | None = None

    def flush_text():
        nonlocal text_buf, text_start, text_window
        if text_buf:
            steps.append(
                {
                    "kind": "text",
                    "ts": text_start,
                    "text": text_buf,
                    "window": _short_window(text_window),
                }
            )
            text_buf = ""
            text_start = 0
            text_window = None

    for ev in events:
        kind = ev.get("kind")
        ts = int(ev.get("ts", 0))
        if kind == "char":
            ch = ev.get("char", "")
            if not ch:
                continue
            if text_buf and (ts - last_ts > _TYPING_GAP_MS or _short_window(ev.get("window")) != _short_window(text_window)):
                flush_text()
            if not text_buf:
                text_start = ts
                text_window = ev.get("window")
                text_buf = ""
            text_buf += ch
            last_ts = ts
            continue
        flush_text()
        if kind == "click":
            steps.append(
                {
                    "kind": "click",
                    "ts": ts,
                    "x": ev.get("x", 0),
                    "y": ev.get("y", 0),
                    "button": ev.get("button", "left"),
                    "window": _short_window(ev.get("window")),
                }
            )
        elif kind == "scroll":
            steps.append(
                {
                    "kind": "scroll",
                    "ts": ts,
                    "x": ev.get("x", 0),
                    "y": ev.get("y", 0),
                    "direction": "down" if ev.get("dy", 0) > 0 else "up" if ev.get("dy", 0) < 0 else "right" if ev.get("dx", 0) > 0 else "left",
                    "amount": max(1, abs(int(ev.get("dy", 0) or ev.get("dx", 0))) // 120 or 1),
                    "window": _short_window(ev.get("window")),
                }
            )
        elif kind == "hotkey":
            steps.append({"kind": "hotkey", "ts": ts, "keys": ev.get("keys", ""), "window": _short_window(ev.get("window"))})
        elif kind == "key":
            steps.append(
                {
                    "kind": "key",
                    "ts": ts,
                    "key": ev.get("key", ""),
                    "mods": ev.get("mods", []),
                    "window": _short_window(ev.get("window")),
                }
            )
    flush_text()
    return steps


recorder = Recorder()
