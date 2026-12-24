"""Action schema validation, normalized-coordinate mapping and safe execution.

The local vision model is NOT trusted: every proposed batch is validated here
(action allowlist, normalized coordinates 0..1000, max actions per batch,
blocked hotkeys, app allowlist) before anything touches the desktop.
Execution goes through Free-RPA's existing backend primitives
(`rpa_backend.desktop_ops`, `procops`) — no new privileged helper is introduced.
"""
from __future__ import annotations

import copy
import ctypes
import hashlib
import json
import re
import time
import urllib.parse
from typing import Any, Callable

from config import ensure_data_dirs  # noqa: F401  (used by callers; kept for convenience)

ALLOWED_ACTIONS = {"click", "move", "scroll", "type", "key", "hotkey", "open", "open_url", "wait", "ask", "done",
                   # UIA 元素动作（Freefall 的 press #N / type #N 思路）：target 只能引用
                   # 服务端本轮生成的 UIA 快照编号，模型不能自带任意描述符。
                   "press", "settext"}
ALLOWED_BUTTONS = {"left", "right", "middle"}
ALLOWED_DIRECTIONS = {"up", "down", "left", "right"}
SINGLE_KEYS = {
    "enter", "return", "esc", "escape", "tab", "backspace", "delete", "del", "space",
    "up", "down", "left", "right", "home", "end", "pageup", "pagedown",
} | {f"f{i}" for i in range(1, 13)} | set("abcdefghijklmnopqrstuvwxyz0123456789")
MODIFIERS = {"ctrl", "control", "shift", "alt", "option", "win", "windows", "cmd", "super"}
OPEN_APPS = {
    "calc": "calc.exe",
    "notepad": "notepad.exe",
    "charmap": "charmap.exe",
    "explorer": "explorer.exe",
    "mspaint": "mspaint.exe",
}
# 打开后轮询窗口出现所用的进程名（每个应用可多个候选；参考影刀「等待元素」的有界等待）
OPEN_APP_PROCESS = {
    "calc": ["CalculatorApp.exe", "calc.exe", "ApplicationFrameHost.exe"],
    "notepad": ["notepad.exe"],
    "charmap": ["charmap.exe"],
    "explorer": ["explorer.exe"],
    "mspaint": ["mspaint.exe"],
}
DEFAULT_BLOCKED_HOTKEYS = {"win+r", "win+l", "win+x", "ctrl+alt+delete", "alt+f4", "ctrl+shift+esc", "win+s", "win+q"}


class ActionPlanError(ValueError):
    def __init__(self, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.errors = errors or [message]


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _num(v: Any, name: str, lo: float, hi: float, *, integer: bool = False, errors: list[str] | None = None) -> float:
    if not _is_num(v):
        msg = f"{name} 必须是数字（当前 {v!r}）"
        if errors is not None:
            errors.append(msg)
            return lo
        raise ActionPlanError(msg)
    if integer and float(v) != int(v):
        msg = f"{name} 必须是整数（当前 {v!r}）"
        if errors is not None:
            errors.append(msg)
            return lo
        raise ActionPlanError(msg)
    if v < lo or v > hi:
        msg = f"{name} 超出范围 {lo}..{hi}（当前 {v!r}）"
        if errors is not None:
            errors.append(msg)
            return lo
        raise ActionPlanError(msg)
    return int(v) if integer else float(v)


def _norm_keys(raw: Any) -> str:
    return re.sub(r"\s+", "", str(raw or "").strip().lower())


def normalize_hotkey(raw: Any) -> str:
    """Normalize and validate a hotkey string; raises ActionPlanError."""
    text = _norm_keys(raw).replace("control", "ctrl").replace("windows", "win").replace("cmd", "win").replace("super", "win").replace("option", "alt").replace("return", "enter").replace("escape", "esc").replace("del", "delete")
    parts = [p for p in text.split("+") if p]
    if not parts:
        raise ActionPlanError("hotkey 不能为空")
    if len(parts) > 4:
        raise ActionPlanError("hotkey 最多 4 个键")
    mods: list[str] = []
    key = ""
    for i, p in enumerate(parts):
        if p in MODIFIERS:
            canon = "ctrl" if p == "control" else p
            if canon not in mods:
                mods.append(canon)
            if i == len(parts) - 1 and len(parts) > 1:
                raise ActionPlanError("hotkey 最后一项必须是普通按键，不能只有修饰键")
        else:
            if i != len(parts) - 1:
                raise ActionPlanError("hotkey 的普通按键只能放在最后")
            if p not in SINGLE_KEYS:
                raise ActionPlanError(f"hotkey 按键不受支持：{p!r}")
            key = p
    if not key:
        raise ActionPlanError("hotkey 缺少普通按键")
    canon = "+".join([*mods, key])
    blocked = set(DEFAULT_BLOCKED_HOTKEYS)
    for k in MODIFIERS | {"win"}:
        pass
    # normalize common blocked combos with ctrl/alt etc.
    blocked |= {b.replace("control", "ctrl") for b in blocked}
    if canon in blocked or f"ctrl+{canon}" in blocked:
        raise ActionPlanError(f"hotkey 被安全策略禁止：{canon}")
    if len(mods) == 0:
        # single key is allowed via key; accept canonical single key for hotkey too
        if key not in SINGLE_KEYS:
            raise ActionPlanError(f"不支持的按键：{key!r}")
    return canon


def validate_action(raw: Any, cfg: dict[str, Any] | None = None,
                    snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or {}
    safety = cfg.get("safety") or {}
    allowed_actions = set(safety.get("allowed_actions") or ALLOWED_ACTIONS)
    allowed_apps = set(safety.get("allowed_open_apps") or OPEN_APPS.keys())
    blocked = set(DEFAULT_BLOCKED_HOTKEYS) | {str(x).lower() for x in (safety.get("blocked_hotkeys") or [])}
    if not isinstance(raw, dict):
        raise ActionPlanError("每个动作必须是 JSON 对象")
    name = str(raw.get("action") or "").strip().lower()
    if name not in allowed_actions:
        raise ActionPlanError(f"不支持的动作：{name!r}（允许：{', '.join(sorted(allowed_actions))}）")
    a: dict[str, Any] = {"action": name}
    if name in ("click", "move"):
        for k in ("x", "y"):
            if k not in raw:
                raise ActionPlanError(f"{name} 缺少坐标 {k}")
        a["x"] = _num(raw.get("x"), "x", 0, 1000)
        a["y"] = _num(raw.get("y"), "y", 0, 1000)
        if name == "click":
            button = str(raw.get("button") or "left").strip().lower()
            if button not in ALLOWED_BUTTONS:
                raise ActionPlanError(f"不支持的鼠标按钮：{button!r}")
            clicks = _num(raw.get("clicks", 1), "clicks", 1, 3, integer=True)
            a["button"] = button
            a["clicks"] = int(clicks)
            if "duration" in raw and raw.get("duration") is not None:
                a["duration"] = _num(raw["duration"], "duration", 0, 1000, integer=True)
            if "verify" in raw:
                if not isinstance(raw["verify"], bool):
                    raise ActionPlanError("verify 必须是 true 或 false")
                a["verify"] = raw["verify"]
        else:
            if "duration" in raw and raw.get("duration") is not None:
                a["duration"] = _num(raw["duration"], "duration", 0, 1000, integer=True)
    elif name == "scroll":
        direction = str(raw.get("direction") or "down").strip().lower()
        if direction not in ALLOWED_DIRECTIONS:
            raise ActionPlanError(f"不支持的滚动方向：{direction!r}")
        a["direction"] = direction
        a["amount"] = int(_num(raw.get("amount", 3), "amount", 1, 10, integer=True))
        has_x = raw.get("x") is not None
        has_y = raw.get("y") is not None
        if has_x != has_y:
            raise ActionPlanError("scroll 的 x/y 必须同时提供或同时省略")
        if has_x:
            a["x"] = _num(raw["x"], "x", 0, 1000)
            a["y"] = _num(raw["y"], "y", 0, 1000)
    elif name == "type":
        text = raw.get("text")
        if not isinstance(text, str) or not text:
            raise ActionPlanError("type 需要非空 text")
        if len(text) > 2000:
            raise ActionPlanError("type 文本过长（最多 2000 字符）")
        a["text"] = text
    elif name in ("press", "settext"):
        # target 必须引用本轮服务端抓取的 UIA 快照编号；描述符由服务端填回，
        # 模型/文本指令无法伪造任意 selector。
        snap = snapshot if isinstance(snapshot, dict) else {}
        elements = snap.get("elements") if isinstance(snap.get("elements"), list) else []
        tgt = raw.get("target", raw.get("ref"))
        if isinstance(tgt, str):
            tgt = tgt.strip().lstrip("#")
        try:
            n = int(tgt)
        except Exception:
            raise ActionPlanError(f"{name} 需要快照编号 target（整数）")
        if n < 1 or n > len(elements):
            raise ActionPlanError(f"{name} 的 target={tgt!r} 不在本轮 UIA 快照范围 1..{len(elements)} 内")
        el = elements[n - 1] or {}
        desc = el.get("descriptor")
        if not isinstance(desc, dict) or not desc.get("window") or not isinstance(desc.get("path"), list):
            raise ActionPlanError(f"{name} 的 target={n} 没有可用的元素描述符")
        a["target"] = n
        a["element"] = copy.deepcopy(desc)
        # #N 动作永远走严格逐层唯一匹配；不信任调用方传的 snapshot 是否带 strict。
        a["element"]["strict"] = True
        a["target_label"] = f"{el.get('controlType') or '元素'}「{str(el.get('name') or '')[:60]}」"
        if el.get("isPassword") and name == "settext":
            a["sensitive"] = True
        if name == "settext":
            text = raw.get("text")
            if not isinstance(text, str) or not text:
                raise ActionPlanError("settext 需要非空 text")
            if len(text) > 2000:
                raise ActionPlanError("settext 文本过长（最多 2000 字符）")
            a["text"] = text
    elif name == "key":
        k = _norm_keys(raw.get("keys"))
        k = {"return": "enter", "escape": "esc", "del": "delete"}.get(k, k)
        if k not in SINGLE_KEYS:
            raise ActionPlanError(f"不支持的按键：{k!r}")
        a["keys"] = k
    elif name == "hotkey":
        canon = normalize_hotkey(raw.get("keys"))
        if canon in blocked or f"ctrl+{canon}" in blocked:
            raise ActionPlanError(f"hotkey 被安全策略禁止：{canon}")
        # re-check against cfg-specific blocked list after normalization
        for b in blocked:
            if canon == b or canon.endswith("+" + b):
                raise ActionPlanError(f"hotkey 被安全策略禁止：{canon}")
        a["keys"] = canon
    elif name == "open":
        app = str(raw.get("app") or "").strip().lower()
        if app in OPEN_APPS:
            canon_app = app
        else:
            canon_app = next((k for k, v in OPEN_APPS.items() if v == app), "")
        if not canon_app or canon_app not in allowed_apps:
            raise ActionPlanError(f"open 只允许白名单程序：{', '.join(sorted(allowed_apps))}（当前 {raw.get('app')!r}）")
        a["app"] = canon_app
    elif name == "open_url":
        url = str(raw.get("url") or "").strip()
        if not url or len(url) > 2048 or any(ch.isspace() for ch in url):
            raise ActionPlanError("open_url 需要合法的 http(s) 网址")
        try:
            pu = urllib.parse.urlparse(url)
        except Exception:
            raise ActionPlanError("open_url 网址格式不合法")
        if pu.scheme.lower() not in ("http", "https") or not pu.hostname:
            raise ActionPlanError("open_url 只允许 http/https 网址")
        if pu.username or pu.password:
            raise ActionPlanError("open_url 拒绝携带用户名/密码的网址")
        a["url"] = url
    elif name == "wait":
        a["ms"] = int(_num(raw.get("ms", 500), "ms", 100, 5000, integer=True))
    elif name == "ask":
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ActionPlanError("ask 需要非空 text")
        if len(text) > 500:
            raise ActionPlanError("ask 文本过长（最多 500 字符）")
        a["text"] = text.strip()
    elif name == "done":
        pass
    return a


def validate_plan(data: Any, cfg: dict[str, Any] | None = None,
                  snapshot: dict[str, Any] | None = None) -> tuple[str, list[dict[str, Any]]]:
    """Validate/normalize a parsed model plan. Returns (say, actions). Raises ActionPlanError."""
    cfg = cfg or {}
    max_actions = int(cfg.get("max_actions_per_batch") or 8)
    if isinstance(data, list):
        say, raw_actions = "", data
    elif isinstance(data, dict):
        if "actions" in data:
            raw_actions = data.get("actions")
            say = data.get("say") or ""
            if not isinstance(raw_actions, list):
                raise ActionPlanError("actions 必须是数组")
            if not isinstance(say, str):
                say = str(say)
        elif "action" in data:
            raw_actions, say = [data], ""
        else:
            raise ActionPlanError("计划 JSON 缺少 actions 数组")
    else:
        raise ActionPlanError("计划必须是 JSON 对象或动作数组")
    if len(raw_actions) > max_actions:
        raise ActionPlanError(f"动作数超过上限：{len(raw_actions)} > {max_actions}")
    actions: list[dict[str, Any]] = []
    errors: list[str] = []
    for i, ra in enumerate(raw_actions):
        try:
            actions.append(validate_action(ra, cfg, snapshot))
        except ActionPlanError as exc:
            errors.append(f"第 {i + 1} 个动作：{exc}")
    if errors:
        raise ActionPlanError("；".join(errors), errors)
    names = [a["action"] for a in actions]
    if "ask" in names and (len(actions) != 1 or len(names) > 1):
        raise ActionPlanError("ask 只能单独出现，不能和其他动作同批")
    if "done" in names and names[-1] != "done":
        raise ActionPlanError("done 只能作为最后一个动作")
    return say.strip()[:500], actions


def parse_plan_text(raw_text: str, cfg: dict[str, Any] | None = None,
                    snapshot: dict[str, Any] | None = None) -> tuple[str, list[dict[str, Any]]]:
    """Extract JSON from a local-model reply (tolerates code fences/prose) and validate it."""
    text = str(raw_text or "").strip()
    if not text:
        raise ActionPlanError("模型返回为空")
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    candidates = [text]
    # take the outermost {...} or [...]
    for op, cl in (("{", "}"), ("[", "]")):
        i, j = text.find(op), text.rfind(cl)
        if i != -1 and j > i:
            candidates.append(text[i:j + 1])
    last_err: Exception | None = None
    data: Any = None
    for cand in candidates:
        try:
            data = json.loads(cand)
            break
        except Exception as exc:  # noqa: PERF203
            last_err = exc
    if data is None:
        raise ActionPlanError(f"模型返回的不是合法 JSON（{type(last_err).__name__}）；已拒绝执行")
    # Some models return {"say": "...", "actions": "[]"} or nested plan
    if isinstance(data, dict) and isinstance(data.get("actions"), str):
        try:
            data["actions"] = json.loads(data["actions"])
        except Exception:
            pass
    return validate_plan(data, cfg, snapshot)


def describe_action(a: dict[str, Any]) -> str:
    """Human-readable one-line description for the confirmation bar / CLI."""
    name = a.get("action")
    if name == "click":
        btn = {"left": "左键", "right": "右键", "middle": "中键"}.get(a.get("button", "left"), a.get("button"))
        n = "双击" if int(a.get("clicks", 1)) >= 2 else "单击"
        return f"鼠标{n}（{btn}）屏幕约 ({a.get('x')}, {a.get('y')}) / 1000"
    if name == "move":
        return f"移动鼠标到屏幕约 ({a.get('x')}, {a.get('y')}) / 1000"
    if name == "scroll":
        d = {"up": "向上", "down": "向下", "left": "向左", "right": "向右"}.get(a.get("direction"), a.get("direction"))
        at = f"，位置约 ({a.get('x')}, {a.get('y')}) / 1000" if a.get("x") is not None else "（当前鼠标位置）"
        return f"鼠标{d}滚动 {a.get('amount')} 格{at}"
    if name == "type":
        t = str(a.get("text") or "")
        return "输入文字「" + (t if len(t) <= 60 else t[:57] + "…") + f"」（{len(t)} 字）"
    if name == "press":
        return f"点击界面控件 #{a.get('target')} {a.get('target_label') or ''}".strip()
    if name == "settext":
        t = str(a.get("text") or "")
        return f"向界面控件 #{a.get('target')} {a.get('target_label') or ''} 写入文字「" + (t if len(t) <= 60 else t[:57] + "…") + f"」（{len(t)} 字）"
    if name == "key":
        return f"按下按键 {a.get('keys')}"
    if name == "hotkey":
        return f"快捷键 {a.get('keys')}"
    if name == "open":
        return f"打开白名单程序 {a.get('app')}（{OPEN_APPS.get(a.get('app'), '')}）"
    if name == "open_url":
        return f"用默认浏览器打开网站 {a.get('url')}"
    if name == "wait":
        return f"等待 {a.get('ms')} ms"
    if name == "ask":
        return f"向你提问：{a.get('text')}（不执行操作）"
    if name == "done":
        return "完成"
    return str(name)


def redact_actions_for_audit(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Audit log never contains typed text (not even a short preview / hash prefix).

    审计只记长度；短密码的预览与可枚举的哈希前缀同样属于泄露。
    """
    out: list[dict[str, Any]] = []
    for a in actions or []:
        b = copy.deepcopy(a)
        if b.get("action") in ("type", "settext"):
            t = str(b.get("text") or "")
            b["text_len"] = len(t)
            b.pop("text", None)
        out.append(b)
    return out


# ---------------------------------------------------------------------------
# Screen coordinate mapping + stop/takeover controller
# ---------------------------------------------------------------------------
def screen_size() -> tuple[int, int]:
    """Primary screen size in physical pixels (same coordinate space as SendInput / ImageGrab primary)."""
    try:
        user32 = ctypes.windll.user32
        w, h = int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
        if w > 0 and h > 0:
            return w, h
    except Exception:
        pass
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab()
        return img.width, img.height
    except Exception:
        return 1536, 864


def norm_to_px(x: float, y: float, size: tuple[int, int] | None = None) -> tuple[int, int]:
    w, h = size or screen_size()
    px = int(round(float(x) / 1000.0 * max(0, w - 1)))
    py = int(round(float(y) / 1000.0 * max(0, h - 1)))
    return max(0, min(w - 1, px)), max(0, min(h - 1, py))


def px_to_norm(px: int, py: int, size: tuple[int, int] | None = None) -> tuple[int, int]:
    w, h = size or screen_size()
    nx = int(round(px / max(1, w - 1) * 1000))
    ny = int(round(py / max(1, h - 1) * 1000))
    return max(0, min(1000, nx)), max(0, min(1000, ny))


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def cursor_pos() -> tuple[int, int]:
    pt = _POINT()
    try:
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)
    except Exception:
        return 0, 0


def _vk_for(tok: str) -> int | None:
    tok = tok.lower()
    tbl = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "enter": 0x0D, "esc": 0x1B, "tab": 0x09,
           "space": 0x20, "backspace": 0x08, "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
           "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22}
    if tok in tbl:
        return tbl[tok]
    if len(tok) == 1 and (tok.isalnum()):
        return ord(tok.upper())
    if re.fullmatch(r"f([1-9]|1[0-2])", tok):
        return 0x6F + int(tok[1:])
    return None


def _hotkey_down(combo: str) -> bool:
    try:
        user32 = ctypes.windll.user32
        parts = [p for p in _norm_keys(combo).split("+") if p]
        if not parts:
            return False
        for p in parts:
            vk = _vk_for(p)
            if vk is None:
                return False
            if not (user32.GetAsyncKeyState(vk) & 0x8000):
                return False
        return True
    except Exception:
        return False


class StopController:
    """User stop (Esc / Stop button / global hotkey) + mouse-takeover cancellation."""

    def __init__(self, cfg: dict[str, Any] | None = None):
        cfg = cfg or {}
        self.stop_hotkey = str(cfg.get("stop_hotkey") or "ctrl+alt+q")
        self.takeover_pixels = int(cfg.get("takeover_pixels") or 12)
        self.event = __import__("threading").Event()
        self.reason = ""
        self._origin: tuple[int, int] | None = None
        self._listeners: list[Callable[[str], None]] = []
        # 双击 Esc 急停（1.2 秒内两次按下边沿）——只有轮询到的地方生效（模型等待/执行循环）。
        self.double_esc = bool(cfg.get("double_esc", True))
        self._esc_prev = False
        self._last_esc = 0.0

    def add_listener(self, fn: Callable[[str], None]) -> None:
        if fn not in self._listeners:
            self._listeners.append(fn)

    def reset(self) -> None:
        self.event.clear()
        self.reason = ""
        self._origin = None
        self._esc_prev = False
        self._last_esc = 0.0

    def arm_takeover(self) -> None:
        self._origin = cursor_pos()

    def disarm_takeover(self) -> None:
        self._origin = None

    def request_stop(self, reason: str = "user_stop") -> None:
        if not self.event.is_set():
            self.reason = reason
        self.event.set()
        # 每个在途 run 有独立取消令牌；停止请求必须立刻传播到它们（不能被下一次
        # run 的 reset 抹掉，OpenSky 的 epoch/counter 思路）。
        for fn in list(self._listeners):
            try:
                fn(reason)
            except Exception:
                pass

    def check(self, *, watch_takeover: bool = False) -> bool:
        if self.event.is_set():
            return True
        if _hotkey_down(self.stop_hotkey):
            self.request_stop("hotkey")
            return True
        if self.double_esc:
            try:
                down = bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)
            except Exception:
                down = False
            if down and not self._esc_prev:
                now = time.time()
                if now - self._last_esc <= 1.2:
                    self.request_stop("esc_double")
                    return True
                self._last_esc = now
            self._esc_prev = down
        if watch_takeover and self._origin is not None:
            cx, cy = cursor_pos()
            if abs(cx - self._origin[0]) > self.takeover_pixels or abs(cy - self._origin[1]) > self.takeover_pixels:
                self.request_stop("takeover")
                return True
        return False

    def should_stop(self) -> bool:
        return self.check(watch_takeover=False)


# ---------------------------------------------------------------------------
# Execution via Free-RPA backend primitives
# ---------------------------------------------------------------------------
def _sleep_stop(ms: int, controller: StopController | None) -> bool:
    """Sleep in small slices; returns False if stopped."""
    deadline = time.time() + max(0, ms) / 1000.0
    while time.time() < deadline:
        if controller and controller.should_stop():
            return False
        time.sleep(min(0.05, max(0.0, deadline - time.time())))
    return not (controller and controller.should_stop())


def _backend():
    import sys
    from pathlib import Path
    # 源码模式：desktop-agent/../src-python；Nuitka 独立 exe 模式：rpa_backend 已显式打进包，
    # 不要再用 __file__ 往上猜发布目录的上一级（那样必然找不到）。Nuitka 会定义 __compiled__。
    if "__compiled__" not in globals() and not getattr(sys, "frozen", False):
        root = Path(__file__).resolve().parent.parent / "src-python"
        if root.is_dir() and str(root) not in sys.path:
            sys.path.insert(0, str(root))
    from rpa_backend import desktop_ops, procops, windows  # type: ignore
    return desktop_ops, procops, windows


# ---------------------------------------------------------------------------
# 容错：操作前稳定等待、点击后验证（最多 5 次重试）、打开应用后等待窗口
# 参考影刀「稳健点击出现版 / 智能等待元素消失 / 等待元素」的有界重试与早退出；
# 桌面通用场景没有 DOM 元素，用「目标附近画面变化 或 前台窗口变化」作为验收信号。
# ---------------------------------------------------------------------------
def _verify_bbox(px: int, py: int, w: int, h: int, radius: int) -> tuple[int, int, int, int]:
    r = max(40, int(radius or 260))
    return max(0, px - r), max(0, py - r), min(w - 1, px + r), min(h - 1, py + r)


def _grab_gray_region(bbox: tuple[int, int, int, int]):
    from PIL import ImageGrab
    img = ImageGrab.grab().convert("L")
    return img.crop(bbox)


def _diff_ratio(a, b) -> float:
    """Fraction of pixels whose grayscale difference is > 24 (ignore tiny/cursor noise)."""
    try:
        from PIL import ImageChops
        if a is None or b is None or a.size != b.size:
            return 1.0
        hist = ImageChops.difference(a, b).histogram()
        changed = sum(hist[25:])
        total = max(1, a.width * a.height)
        return changed / float(total)
    except Exception:
        return 0.0


def _foreground_sig() -> tuple[str, str] | None:
    try:
        from rpa_backend import windows as _w  # type: ignore
        aw = _w.active_window()
        if aw:
            return str(aw.get("hwnd") or ""), str(aw.get("title") or "")
    except Exception:
        pass
    return None


def _wait_region_stable(bbox: tuple[int, int, int, int], tol: dict[str, Any], controller: StopController | None) -> bool:
    """Wait until the target neighbourhood stops changing (bounded). Returns False only when stopped."""
    timeout_ms = int(tol.get("pre_ready_timeout_ms", 0) or 0)
    stable_ms = int(tol.get("ready_stable_ms", 180) or 0)
    if timeout_ms <= 0:
        return True
    thresh = float(tol.get("min_screen_change_ratio", 0.0008))
    start = time.time()
    try:
        prev = _grab_gray_region(bbox)
    except Exception:
        return True
    stable_since = None
    while (time.time() - start) * 1000 < timeout_ms:
        if controller and controller.should_stop():
            return False
        time.sleep(0.06)
        try:
            cur = _grab_gray_region(bbox)
        except Exception:
            return True
        if _diff_ratio(prev, cur) <= thresh:
            if stable_since is None:
                stable_since = time.time()
            elif (time.time() - stable_since) * 1000 >= stable_ms:
                return True
        else:
            stable_since = None
        prev = cur
    return True  # bounded: proceed even if animation never fully settles


def _wait_click_effect(bbox: tuple[int, int, int, int], base, fg0, tol: dict[str, Any], controller: StopController | None) -> dict[str, Any]:
    """Poll for target-region pixel change OR foreground-window change after a click."""
    timeout_ms = int(tol.get("click_verify_timeout_ms", 1500) or 0)
    interval_ms = max(30, int(tol.get("click_verify_interval_ms", 140) or 140))
    thresh = float(tol.get("min_screen_change_ratio", 0.0008))
    start = time.time()
    last_ratio = 0.0
    while (time.time() - start) * 1000 < timeout_ms:
        if controller and controller.should_stop():
            return {"changed": False, "stopped": True}
        time.sleep(interval_ms / 1000.0)
        try:
            ratio = _diff_ratio(base, _grab_gray_region(bbox))
            last_ratio = max(last_ratio, ratio)
        except Exception:
            ratio = 0.0
        if ratio > thresh:
            return {"changed": True, "by": "region", "ratio": round(ratio, 5), "stopped": False}
        fg = _foreground_sig()
        if fg0 is not None and fg is not None and fg != fg0:
            return {"changed": True, "by": "foreground", "ratio": round(ratio, 5), "foreground_title": fg[1], "stopped": False}
    return {"changed": False, "by": "none", "ratio": round(last_ratio, 5), "stopped": False}


def _exec_click(desktop_ops, res: dict[str, Any], a: dict[str, Any], px: int, py: int,
                size: tuple[int, int], tol: dict[str, Any], controller: StopController | None) -> None:
    w, h = size
    clicks = int(a.get("clicks", 1))
    want_verify = bool(a.get("verify", tol.get("verify_clicks", False)))
    res["screen_x"], res["screen_y"] = px, py
    if not want_verify:
        r = desktop_ops.click(px, py, button=a.get("button", "left"),
                              click_type="dblclick" if clicks >= 2 else "click",
                              click_count=clicks, duration=int(a.get("duration", 0)))
        res["ok"] = bool((r or {}).get("success", True))
        res["detail"] = f"clicked ({px},{py}) {a.get('button', 'left')}x{clicks}"
        return
    bbox = _verify_bbox(px, py, w, h, int(tol.get("verify_radius_px", 260) or 260))
    # 参考「稳健点击出现版」：每次点击后等待验收信号；失败则重试，最多 N 次（默认 5）。
    if not _wait_region_stable(bbox, tol, controller):
        res["ok"] = False
        res["detail"] = "点击前等待界面稳定时被用户停止"
        res["_cancelled"] = True
        return
    fg0 = _foreground_sig()
    try:
        base = _grab_gray_region(bbox)
    except Exception:
        base = None
    max_attempts = max(1, min(10, int(tol.get("click_max_attempts", 5) or 5)))
    attempts = 0
    verified = False
    effect: dict[str, Any] = {}
    last_ok = False
    for attempt in range(1, max_attempts + 1):
        if controller and controller.should_stop():
            res["ok"] = False
            res["detail"] = "点击重试前被用户停止"
            res["_cancelled"] = True
            res["attempts"] = attempts
            return
        r = desktop_ops.click(px, py, button=a.get("button", "left"),
                              click_type="dblclick" if clicks >= 2 else "click",
                              click_count=clicks, duration=int(a.get("duration", 0)))
        attempts = attempt
        last_ok = bool((r or {}).get("success", True))
        if not last_ok:
            break
        if base is None:
            verified = True
            effect = {"changed": True, "by": "no_baseline", "ratio": 0.0}
            break
        effect = _wait_click_effect(bbox, base, fg0, tol, controller)
        if effect.get("stopped"):
            res["ok"] = False
            res["_cancelled"] = True
            res["detail"] = "点击后等待界面响应时被用户停止"
            res["attempts"] = attempts
            return
        if effect.get("changed"):
            verified = True
            break
        # 未变化：短暂间隔后重试（与影刀 For 1..5 → 点击 → 等目标出现≤5s → 成功则退出同构）
        if attempt < max_attempts and not _sleep_stop(120, controller):
            res["ok"] = False
            res["_cancelled"] = True
            res["detail"] = "点击重试间隔被用户停止"
            res["attempts"] = attempts
            return
    res["attempts"] = attempts
    res["verified"] = verified
    res["verify_effect"] = effect
    if verified:
        res["ok"] = True
        how = effect.get("by", "changed")
        res["detail"] = f"clicked ({px},{py}) {a.get('button', 'left')}x{clicks}; verified via {how} in {attempts} attempt(s)"
    else:
        res["ok"] = False
        res["_verify_failed"] = True
        timeout_s = float(tol.get("click_verify_timeout_ms", 1500) or 0) / 1000.0
        res["detail"] = f"clicked ({px},{py}) {a.get('button', 'left')}x{clicks}，但目标附近画面/前台窗口在 {timeout_s:.1f}s 内未变化（已尝试 {attempts} 次；未继续后续动作）"


def _window_for_app(windows_mod, app: str) -> dict[str, Any] | None:
    for pn in OPEN_APP_PROCESS.get(app, []):
        try:
            ws = windows_mod.find_windows(process_name_filter=pn)
        except Exception:
            ws = []
        if ws:
            return ws[0]
    return None


def _wait_window_for_app(windows_mod, app: str, tol: dict[str, Any], controller: StopController | None) -> tuple[dict[str, Any] | None, bool]:
    """Poll for the newly opened allowlisted app's window. Returns (window, stopped)."""
    timeout_ms = int(tol.get("open_window_timeout_ms", 6000) or 0)
    poll_ms = max(50, int(tol.get("open_window_poll_ms", 180) or 180))
    start = time.time()
    while True:
        if controller and controller.should_stop():
            return None, True
        w = _window_for_app(windows_mod, app)
        if w:
            return w, False
        if (time.time() - start) * 1000 >= timeout_ms:
            return None, False
        time.sleep(poll_ms / 1000.0)


def execute_actions(actions: list[dict[str, Any]], controller: StopController | None = None,
                    on_action: Callable[[int, dict[str, Any], dict[str, Any]], None] | None = None,
                    tolerance: dict[str, Any] | None = None,
                    on_before_action: Callable[[int, dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Execute validated actions sequentially; stops between/within actions. Returns execution summary.

    `tolerance` enables bounded reliability: pre-click stable wait + click verify with up to
    `click_max_attempts` retries (target-region pixel change OR foreground-window change),
    and bounded window-appearance wait after `open`. All loops are finite and stop-aware.
    """
    desktop_ops, procops, windows = _backend()
    tol = tolerance or {}
    w, h = screen_size()
    results: list[dict[str, Any]] = []
    cancelled = False
    stop_reason = ""
    verify_failed = False
    for i, a in enumerate(actions):
        if controller and controller.should_stop():
            cancelled = True
            stop_reason = controller.reason or "stopped"
            break
        if on_before_action:
            try:
                on_before_action(i, a)   # 录制用：动作执行前抓焦点/取点元素锚点
            except Exception:
                pass
        t0 = time.time()
        res: dict[str, Any] = {"index": i, "action": a, "ok": False, "detail": ""}
        try:
            name = a["action"]
            if name == "click":
                px, py = norm_to_px(a["x"], a["y"], (w, h))
                _exec_click(desktop_ops, res, a, px, py, (w, h), tol, controller)
                if res.pop("_cancelled", False):
                    cancelled = True
                    stop_reason = (controller.reason if controller else "stopped") or "stopped"
                if res.pop("_verify_failed", False):
                    verify_failed = True
            elif name == "move":
                px, py = norm_to_px(a["x"], a["y"], (w, h))
                r = desktop_ops.click(px, py, button="none", click_type="move", duration=int(a.get("duration", 0)))
                res["ok"] = bool((r or {}).get("success", True))
                res["screen_x"], res["screen_y"] = px, py
                res["detail"] = f"moved ({px},{py})"
            elif name == "scroll":
                if a.get("x") is not None:
                    px, py = norm_to_px(a["x"], a["y"], (w, h))
                else:
                    px, py = 0, 0
                r = desktop_ops.scroll(px, py, direction=a.get("direction", "down"), amount=int(a.get("amount", 3)))
                res["ok"] = bool((r or {}).get("success", True))
                res["detail"] = f"scroll {a.get('direction')} x{a.get('amount')}"
            elif name == "type":
                r = desktop_ops.keys(a["text"])
                res["ok"] = bool((r or {}).get("success", True))
                res["detail"] = f"typed {len(a['text'])} chars"
            elif name == "press":
                from rpa_backend import uia as _uia
                rr = _uia.click(a.get("element"), mode="auto", activate=True)
                res["ok"] = bool((rr or {}).get("ok"))
                res["method"] = (rr or {}).get("method", "")
                res["detail"] = f"UIA press #{a.get('target')} {a.get('target_label') or ''} via {res['method']}".strip()
            elif name == "settext":
                from rpa_backend import uia as _uia
                rr = _uia.set_value(a.get("element"), a["text"], mode="auto", clear=True, activate=True)
                res["ok"] = bool((rr or {}).get("ok"))
                res["method"] = (rr or {}).get("method", "")
                rb = (rr or {}).get("readback")
                res["readback_len"] = None if rb is None else len(str(rb))
                if not res["ok"]:
                    res["detail"] = "UIA 写入后回读不一致或写入未生效"
                else:
                    res["detail"] = f"UIA settext #{a.get('target')} ({len(a['text'])} chars) via {res['method']}"
                # 不把 readback 原文放进结果对象（会随结果写审计/返回给前端）。
            elif name in ("key", "hotkey"):
                r = desktop_ops.hotkey(a["keys"])
                res["ok"] = bool((r or {}).get("success", True))
                res["detail"] = f"key {a['keys']}" if res["ok"] else str((r or {}).get("error", "hotkey failed"))
            elif name == "open":
                exe = OPEN_APPS.get(a["app"], a["app"])
                r = procops.start(exe)
                res["ok"] = bool((r or {}).get("success", True))
                res["detail"] = f"start {exe}: " + str({k: v for k, v in (r or {}).items() if k in ("pid", "error")})[:100]
                if res["ok"]:
                    winfo, stopped = _wait_window_for_app(windows, a["app"], tol, controller)
                    if stopped:
                        res["ok"] = False
                        cancelled = True
                        stop_reason = (controller.reason if controller else "stopped") or "stopped"
                        res["detail"] = f"start {exe}；等待窗口出现时被用户停止"
                    elif winfo:
                        res["ok"] = True
                        res["window"] = {"hwnd": winfo.get("hwnd"), "title": winfo.get("title"), "process": winfo.get("processName")}
                        res["detail"] = f"start {exe}; window appeared: {winfo.get('title') or winfo.get('processName') or ''}"
                    else:
                        res["ok"] = False
                        timeout_s = int(tol.get("open_window_timeout_ms", 6000) or 0) / 1000.0
                        res["detail"] = f"start {exe}，但 {timeout_s:.1f}s 内未发现窗口（进程可能仍在启动，请人工确认）"
            elif name == "open_url":
                import webbrowser
                try:
                    opened = bool(webbrowser.open(a["url"], new=2, autoraise=True))
                except Exception as exc:  # noqa: BLE001
                    opened = False
                    res["detail"] = f"open website failed: {type(exc).__name__}: {str(exc)[:120]}"
                if opened:
                    res["detail"] = f"open website {a['url']} in default browser"
                res["ok"] = bool(opened)
            elif name == "wait":
                ok = _sleep_stop(int(a.get("ms", 500)), controller)
                res["ok"] = ok
                if not ok:
                    cancelled = True
                    stop_reason = (controller.reason if controller else "stopped") or "stopped"
            elif name == "ask":
                res["ok"] = True
                res["detail"] = f"asked: {a.get('text', '')[:120]}"
            elif name == "done":
                res["ok"] = True
                res["detail"] = "done"
            else:
                res["detail"] = f"unsupported action: {name}"
            res["ok"] = bool(res.get("ok"))
        except Exception as exc:  # noqa: BLE001
            res["ok"] = False
            res["detail"] = f"执行异常：{type(exc).__name__}: {str(exc)[:160]}"
        res["elapsed_ms"] = int((time.time() - t0) * 1000)
        results.append(res)
        if on_action:
            try:
                on_action(i, a, res)
            except Exception:
                pass
        if cancelled:
            break
        if verify_failed:
            break
    return {"results": results, "cancelled": cancelled, "stop_reason": stop_reason,
            "verify_failed": verify_failed,
            "executed": sum(1 for r in results if r.get("ok")), "attempted": len(results),
            "screen": [w, h]}
