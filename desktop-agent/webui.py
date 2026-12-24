#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Modern WebView2 floating bar for Free-RPA desktop agent.

Uses pywebview (Edge WebView2) with a local, self-contained HTML/CSS/JS UI.
The HTML/CSS/JS never calls the network directly; all model calls go through the
Python API in this module and the existing DesktopAgent / model_client.

Model route (corrected 2026-12-17): default is the existing Free-RPA cloud AI
config (the configured model accepts images). A loopback-only local route is
still available and selectable in the settings panel. A screenshot is captured
only when the user sends a vision instruction.
"""
from __future__ import annotations

import copy
import ctypes
import json
import os
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
_SRC_PYTHON = HERE.parent / "src-python"
if str(_SRC_PYTHON) not in sys.path:
    sys.path.insert(0, str(_SRC_PYTHON))

import config as config_mod  # noqa: E402
import model_client  # noqa: E402
import router  # noqa: E402
import script_recorder  # noqa: E402
import safety_gate  # noqa: E402
from agent import DesktopAgent, RunHooks  # noqa: E402
from config import ensure_data_dirs, save_config  # noqa: E402
from voice_input import MicRecorder  # noqa: E402

WEB_TITLE = "DictaScript 语音助手"
WEB_DIR = HERE / "web"
CSS_WIDTH_DEFAULT = 760
SCREEN_MARGIN_BOTTOM = 64
SCREEN_MARGIN_SIDE = 24

# Win32 constants / prototypes
user32 = ctypes.windll.user32
GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SW_SHOW = 5
SW_MINIMIZE = 6
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
WM_CLOSE = 0x0010
WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


try:
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.ReleaseCapture.argtypes = []
    user32.ReleaseCapture.restype = wintypes.BOOL
    user32.SendMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
except Exception:
    pass

try:
    dwmapi = ctypes.windll.dwmapi
    dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
except Exception:
    dwmapi = None


def _screen_size() -> tuple[int, int]:
    try:
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080


def _virtual_screen_rect() -> tuple[int, int, int, int]:
    """(left, top, width, height) across all monitors (negative coords allowed)."""
    try:
        # SM_XVIRTUALSCREEN=76, SM_YVIRTUALSCREEN=77, SM_CXVIRTUALSCREEN=78, SM_CYVIRTUALSCREEN=79
        return (int(user32.GetSystemMetrics(76)), int(user32.GetSystemMetrics(77)),
                int(user32.GetSystemMetrics(78)), int(user32.GetSystemMetrics(79)))
    except Exception:
        w, h = _screen_size()
        return 0, 0, w, h


def _left_button_down() -> bool:
    try:
        return bool(user32.GetAsyncKeyState(0x01) & 0x8000)
    except Exception:
        return True


def _cursor_pos() -> tuple[int, int] | None:
    try:
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def _apply_window_frame(hwnd: int) -> None:
    """Windows 11: round the frameless window itself and keep its frame dark.

    WebView2 is not really transparent on Windows (the WinForms host paints a
    light background behind the page), which showed up as an ugly white box
    around the dark glass panel.  We now fill the window dark and let DWM clip
    its corners, so there is no light border or margin at all.
    """
    if not hwnd or dwmapi is None:
        return
    try:
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        border = ctypes.c_uint(0x00261C12)  # COLORREF: subtle blue-black border
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), ctypes.sizeof(border))
    except Exception:
        pass


def _error_log(text: str) -> None:
    try:
        p = Path(os.environ.get("DESKTOP_AGENT_DATA") or config_mod.DEFAULT_DATA_DIR) / "webui-error.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n")
    except Exception:
        pass


class DesktopWebApi:
    """Methods exposed to JS as window.pywebview.api.* (all local; no direct network)."""

    # pywebview builds window.pywebview.api by recursively walking dir(js_api) and
    # dereferencing every public attribute that has a __module__.  Our public
    # attributes include the pywebview Window (and its .NET native object) plus the
    # whole DesktopAgent, which made that walk recurse forever and killed the app
    # right after "ready".  Whitelist exactly the bridge methods that JS may call.
    _JS_API_METHODS = (
        "js_log", "ready", "get_state", "submit", "confirm", "stop",
        "list_cloud_models", "set_cloud_model",
        "set_route", "set_network_mode", "set_voice_route", "pick_wav", "resize_height", "start_drag",
        "drag_start", "drag_move", "drag_end", "set_compact", "set_permanent_grant",
        "set_continuous", "set_mode",
        "hotkey_toggle_voice",
        "minimize", "close_window", "voice_start", "voice_stop", "voice_cancel",
        "script_record_start", "script_record_stop", "script_record_status", "script_record_discard",
    )

    def __dir__(self):
        return list(self._JS_API_METHODS)

    def __init__(self, cfg: dict[str, Any], config_path: str | None = None):
        self.cfg = cfg
        self.config_path = config_path or cfg.get("config_path") or None
        self.lock = threading.RLock()
        self.window = None
        self.hwnd: int | None = None
        self.dpr = 1.25
        self.css_width = CSS_WIDTH_DEFAULT
        self.css_height = 280
        self._last_h = 0
        self._last_w = 0
        self._run_started = 0.0
        self._user_dragged = False
        self._drag_state: tuple[int, int, int, int, int, int] | None = None
        self._drag_lock = threading.Lock()
        self._drag_gen = 0
        self.confirm_event = threading.Event()
        self.confirm_decision: bool | None = None
        self.worker: threading.Thread | None = None
        self._recorder: MicRecorder | None = None
        self._voice_path: Path | None = None
        self._voice_started = 0.0
        self._voice_stopping = False
        self._warmup_started = False
        self._script_compile_seq = 0
        self._current_plan: dict[str, Any] | None = None
        self._execution_hidden = False
        self._pre_hide_foreground = False
        self._capture_was_foreground = False
        self._continuous_epoch = 0
        self._continuous_rearm_pending = False
        self._continuous_idle_since = time.time()
        self.state: dict[str, Any] = {
            "busy": False,
            "phase": "idle",
            "status": "就绪 · 说一句话，或直接打字",
            "status_kind": "info",
            "plan": None,
            "result": None,
            "notice": None,
            "voice_recording": False,
            "voice_busy": False,
            "voice_transcript": "",
            "script_last": None,
            "compact": False,
            "script_generating": False,
            "continuous": False,
            "mode": "single",
            "task": None,
        }
        self.agent = DesktopAgent(cfg, hooks=RunHooks(
            status=self._hook_status,
            before_capture=self._hook_before_capture,
            after_capture=self._hook_after_capture,
            before_execute=self._hook_before_execute,
            after_execute=self._hook_after_execute,
            confirm=self._hook_confirm,
            plan=self._hook_plan,
        ))
        try:
            self.agent.stop.add_listener(self._on_stop_request)
        except Exception:
            pass

    # ------------------------------------------------------------------ window helpers
    def _resolve_hwnd(self) -> int | None:
        if self.hwnd:
            try:
                if user32.IsWindow(self.hwnd):
                    return self.hwnd
            except Exception:
                pass
        try:
            h = user32.FindWindowW(None, WEB_TITLE)
            if h:
                self.hwnd = int(h)
                return self.hwnd
        except Exception as exc:  # noqa: BLE001
            _error_log(f"FindWindowW failed: {exc}")
        if self.window is not None:
            try:
                # pywebview native object (platform dependent); best-effort fallback.
                native = getattr(self.window, "native", None)
                h = getattr(native, "Handle", None) or getattr(native, "handle", None)
                if h:
                    self.hwnd = int(h)
                    return self.hwnd
            except Exception:
                pass
        return None

    def _rect(self) -> tuple[int, int, int, int] | None:
        h = self._resolve_hwnd()
        if not h:
            return None
        r = RECT()
        if not user32.GetWindowRect(h, ctypes.byref(r)):
            return None
        return int(r.left), int(r.top), int(r.right - r.left), int(r.bottom - r.top)

    def _set_geometry(self, x: int, y: int, w: int, h: int, *, topmost: bool = True,
                      show: bool = False, refresh_frame: bool = True) -> None:
        hwnd = self._resolve_hwnd()
        if not hwnd:
            return
        flags = SWP_NOACTIVATE | (SWP_SHOWWINDOW if show else 0)
        try:
            user32.SetWindowPos(hwnd, HWND_TOPMOST if topmost else 0, int(x), int(y), max(200, int(w)), max(36, int(h)), flags)
            if refresh_frame:
                _apply_window_frame(hwnd)
        except Exception as exc:  # noqa: BLE001
            _error_log(f"SetWindowPos failed: {exc}")

    def _win_hide(self) -> None:
        h = self._resolve_hwnd()
        if h:
            try:
                user32.ShowWindow(h, SW_HIDE)
            except Exception:
                pass

    def _win_show(self, *, activate: bool = False) -> None:
        h = self._resolve_hwnd()
        if not h:
            return
        try:
            if activate:
                user32.ShowWindow(h, SW_SHOW)
                try:
                    user32.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
                except Exception:
                    pass
                try:
                    from rpa_backend import windows as _w  # type: ignore
                    _w.activate(int(h))
                except Exception:
                    pass
            else:
                user32.ShowWindow(h, SW_SHOWNOACTIVATE)
                user32.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        except Exception:
            pass

    def _apply_initial_geometry(self, meta: dict[str, Any]) -> None:
        try:
            self.dpr = max(1.0, float(meta.get("dpr") or 1.0))
        except Exception:
            self.dpr = 1.0
        try:
            self.css_height = max(36, min(900, int(meta.get("height") or 280)))
        except Exception:
            self.css_height = 280
        sw, sh = _screen_size()
        w = max(520, min(sw - 40, int(round(self.css_width * self.dpr))))
        h = max(40, min(sh - 40, int(round(self.css_height * self.dpr))))
        x = max(8, (sw - w) // 2)
        y = max(8, sh - h - SCREEN_MARGIN_BOTTOM)
        self._last_w, self._last_h = w, h
        self._set_geometry(x, y, w, h, topmost=True, show=True)
        self._win_show(activate=True)
        try:
            from app_icon import apply_window_icon
            apply_window_icon(int(self.hwnd or 0))
        except Exception:
            pass

    # ------------------------------------------------------------------ hooks
    def _hook_status(self, text: str, kind: str = "info") -> None:
        with self.lock:
            self.state["status"] = str(text)
            self.state["status_kind"] = kind
            if self.state.get("phase") not in ("confirm",):
                if kind == "thinking":
                    self.state["phase"] = "thinking"
                elif kind == "executing":
                    self.state["phase"] = "executing"

    def _hook_before_capture(self) -> None:
        try:
            self._capture_was_foreground = bool(self.hwnd and user32.GetForegroundWindow() == self.hwnd)
        except Exception:
            self._capture_was_foreground = False
        self._win_hide()

    def _hook_after_capture(self) -> None:
        self._win_show(activate=self._capture_was_foreground)

    def _hook_plan(self, payload: dict[str, Any]) -> None:
        self._current_plan = {
            "route": str(payload.get("route") or ""),
            "actions": list(payload.get("actions") or []),
        }

    def _should_hide_for_execute(self) -> bool:
        """Only hide for a vision coordinate action that could be blocked by the bar.

        Never hide in compact mode or long-task mode (stop button / no flicker),
        nor for local fast routes or UIA press/settext (non-coordinate actions).
        """
        with self.lock:
            compact = bool(self.state.get("compact"))
            mode = str(self.state.get("mode") or "single")
        if compact or mode == "task":
            return False
        plan = self._current_plan or {}
        route = str(plan.get("route") or "")
        if route in ("fast", "uia"):
            return False
        actions = plan.get("actions") or []
        for a in actions:
            n = str((a or {}).get("action") or "")
            if n in ("click", "move") or (n == "scroll" and (a or {}).get("x") is not None):
                return True
        return False

    def _hook_before_execute(self) -> None:
        self._execution_hidden = False
        if not self._should_hide_for_execute():
            return
        try:
            self._pre_hide_foreground = bool(self.hwnd and user32.GetForegroundWindow() == self.hwnd)
        except Exception:
            self._pre_hide_foreground = False
        self._execution_hidden = True
        self._win_hide()

    def _hook_after_execute(self) -> None:
        if self._execution_hidden:
            self._execution_hidden = False
            self._win_show(activate=self._pre_hide_foreground)

    def _hook_confirm(self, payload: dict[str, Any]) -> bool:
        model_route = str(payload.get("model_route") or (self.cfg.get("model") or {}).get("route") or "cloud")
        model = payload.get("model") or {}
        plan = {
            "say": str(payload.get("say") or ""),
            "descriptions": list(payload.get("descriptions") or []),
            "actions": list(payload.get("actions") or []),
            "model_route": model_route,
            "model_name": str(model.get("model") or self._model_info().get("model") or ""),
            "route": "vision",
            "gate": dict(payload.get("gate") or {}),
        }
        self.confirm_event.clear()
        self.confirm_decision = None
        with self.lock:
            self.state["plan"] = plan
            self.state["phase"] = "confirm"
            self.state["status"] = "等待你确认 · 尚未执行"
            self.state["status_kind"] = "waiting"
        self._win_show(activate=True)
        deadline = time.time() + 900.0
        while time.time() < deadline:
            if self.confirm_event.wait(0.15):
                break
            try:
                # 确认框等待期间也要响应 Ctrl+Alt+Q / 双击 Esc：否则急停要等确认之后才生效。
                if self.agent.stop.check():
                    with self.lock:
                        self.confirm_decision = False
                    self.confirm_event.set()
                    break
            except Exception:
                pass
            try:
                if self.window is not None and not user32.IsWindow(self._resolve_hwnd() or 0):
                    break
            except Exception:
                pass
        approved = bool(self.confirm_decision) if self.confirm_event.is_set() else False
        with self.lock:
            self.state["plan"] = None
            if approved:
                self.state["phase"] = "executing"
                self.state["status"] = "已确认 · 正在执行…"
                self.state["status_kind"] = "executing"
            else:
                self.state["phase"] = "cancelled"
                self.state["status"] = "已取消 · 没有执行任何动作"
                self.state["status_kind"] = "cancelled"
        return approved

    # ------------------------------------------------------------------ model/state
    def _model_info(self) -> dict[str, Any]:
        cfg = self.cfg
        mc = cfg.get("model") or {}
        route = str(mc.get("route") or "cloud")
        if route == "cloud":
            try:
                url, model, _key, timeout, path = model_client._cloud_target(cfg)
                host = urlparse(url).netloc
                return {"route": "cloud", "label": "云端", "model": model, "host": host,
                        "endpoint": url, "config_path": path, "ok": True, "note": "使用现有 AI 配置"}
            except Exception as exc:  # noqa: BLE001
                return {"route": "cloud", "label": "云端", "model": "未配置", "host": "", "ok": False,
                        "note": str(exc)[:240]}
        return {"route": "local", "label": "仅本地", "model": str(mc.get("model") or ""),
                "host": str(mc.get("base_url") or ""), "endpoint": str(mc.get("base_url") or ""),
                "ok": True, "note": "只连接本机 loopback 视觉模型"}

    def _routes_info(self) -> dict[str, Any]:
        """Both route options for the settings panel (selected = model.route)."""
        mc = self.cfg.get("model") or {}
        try:
            url, model, _key, _timeout, path = model_client._cloud_target(self.cfg)
            cloud: dict[str, Any] = {"route": "cloud", "label": "云端", "model": model,
                                     "host": urlparse(url).netloc, "endpoint": url,
                                     "config_path": path, "ok": True,
                                     "note": "使用现有 AI 配置"}
        except Exception as exc:  # noqa: BLE001
            cloud = {"route": "cloud", "label": "云端", "model": "未配置", "host": "", "ok": False,
                     "note": str(exc)[:240]}
        local = {"route": "local", "label": "仅本地", "model": str(mc.get("model") or ""),
                 "host": str(mc.get("base_url") or ""), "endpoint": str(mc.get("base_url") or ""),
                 "ok": True, "note": "只连接本机 loopback 视觉模型"}
        return {"cloud": cloud, "local": local}

    def list_cloud_models(self) -> dict[str, Any]:
        """返回当前云端 AI 配置的 GET /models 结果，给设置页下拉框使用。"""
        with self.lock:
            if self.state.get("busy") or self.state.get("voice_recording") or self.state.get("voice_busy"):
                return {"ok": False, "error": "请先等当前指令/录音结束再读取模型列表"}
            try:
                chat_url, current, key, _timeout, _path = model_client._cloud_target(self.cfg)
                from rpa_backend import ai as rpa_ai
                res = rpa_ai.list_models(base_url=chat_url, api_key=key)
                return {"ok": True, "models": res.get("models", []), "count": res.get("count", 0),
                        "current": current, "elapsedMs": res.get("elapsedMs", 0)}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)[:300]}

    def set_cloud_model(self, model: str) -> dict[str, Any]:
        """把下拉框选中的模型 ID 写回共享的 Free-RPA AI 配置（只写 model，不碰 Key）。"""
        model = str(model or "").strip()
        if not model:
            return {"ok": False, "error": "模型 ID 不能为空"}
        if len(model) > 240 or any(ord(ch) < 32 for ch in model):
            return {"ok": False, "error": "模型 ID 格式不合法"}
        with self.lock:
            if self.state.get("busy") or self.state.get("voice_recording") or self.state.get("voice_busy"):
                return {"ok": False, "error": "请先等当前指令/录音结束再切换模型"}
            try:
                _chat_url, old_model, _key, _timeout, cfg_file = model_client._cloud_target(self.cfg)
                p = Path(cfg_file)
                original_text = p.read_text(encoding="utf-8-sig")
                data = json.loads(p.read_text(encoding="utf-8-sig"))
                data["model"] = model
                tmp = p.with_name(p.name + ".desktop-agent.tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                os.replace(tmp, p)
                # 若 desktop-agent 配置里还有旧版 model_override，它会盖过刚选的共享配置模型。
                cloud = (self.cfg.get("model") or {}).get("cloud") or {}
                if cloud.get("model_override"):
                    cloud["model_override"] = model
                    try:
                        save_config(self.cfg, self.config_path)
                    except Exception:
                        p.write_text(original_text, encoding="utf-8")
                        raise
                    if model_client._cloud_target(self.cfg)[1] != model:
                        p.write_text(original_text, encoding="utf-8")
                        return {"ok": False, "error": "模型已写入，但 desktop-agent 覆盖项未生效；请检查配置"}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"保存云端模型失败：{exc}"[:300]}
            self.state["status"] = f"云端模型已切换为 {model}"
            self.state["status_kind"] = "info"
            self.state["notice"] = {"text": self.state["status"], "ts": time.time()}
        return {"ok": True, "previous": old_model, "current": model, "state": self.get_state(),
                "config_path": str(p)}

    def _result_summary(self, res: dict[str, Any]) -> dict[str, Any]:
        ex = res.get("execution") or {}
        rows = []
        for r in ex.get("results") or []:
            rows.append({
                "ok": bool(r.get("ok")),
                "detail": str(r.get("detail") or ""),
                "attempts": r.get("attempts"),
                "verified": r.get("verified"),
                "has_window": bool(r.get("window")),
            })
        actions = [d for d in (res.get("descriptions") or [])]
        model = res.get("model") or {}
        return {
            "ok": bool(res.get("ok")),
            "route": res.get("route") or "",
            "model_route": model.get("route") or self._model_info().get("route") or "cloud",
            "say": str(res.get("say") or ""),
            "executed": int(res.get("executed") or 0),
            "total": len(actions),
            "actions": actions,
            "checks": rows,
            "run_id": res.get("run_id") or "",
            "audit_file": res.get("audit_file") or str(self.agent.paths.get("audit") or ""),
            "error": res.get("error") or "",
            "error_code": res.get("error_code") or "",
            "cancelled": bool(res.get("cancelled")),
            "stop_reason": res.get("stop_reason") or "",
            "elapsed_ms": int((time.time() - self._run_started) * 1000) if self._run_started else 0,
        }

    def _public_state(self) -> dict[str, Any]:
        mi = self._model_info()
        with self.lock:
            st = {
                "busy": bool(self.state.get("busy")),
                "phase": self.state.get("phase"),
                "status": self.state.get("status"),
                "status_kind": self.state.get("status_kind"),
                "plan": json.loads(json.dumps(self.state.get("plan"), ensure_ascii=False)) if self.state.get("plan") else None,
                "result": json.loads(json.dumps(self.state.get("result"), ensure_ascii=False)) if self.state.get("result") else None,
                "notice": self.state.get("notice"),
                "voice_recording": bool(self.state.get("voice_recording")),
                "voice_busy": bool(self.state.get("voice_busy")),
                "voice_transcript": self.state.get("voice_transcript") or "",
                "script_recording": script_recorder.cached_status(self.agent.paths),
                "script_last": self.state.get("script_last"),
                "compact": bool(self.state.get("compact")),
                "script_generating": bool(self.state.get("script_generating")),
                "continuous": bool(self.state.get("continuous")),
                "mode": str(self.state.get("mode") or "single"),
                "task": json.loads(json.dumps(self.state.get("task"), ensure_ascii=False)) if self.state.get("task") else None,
            }
        tol = self.cfg.get("tolerance") or {}
        voice = self.cfg.get("voice") or {}
        vroute = config_mod.normalize_voice_route(voice.get("route"), "sensevoice")
        if vroute == "cloud":
            vmodel = str((voice.get("cloud") or {}).get("model") or "qwen-audio-3.0-asr-flash")
        elif vroute == "local":
            vmodel = str(voice.get("model") or "whisper-1")
        elif vroute == "sensevoice":
            vmodel = "SenseVoiceSmall int8 · 本机 AI 高精度"
        else:
            vmodel = "Windows SAPI 离线中文识别"
        rec = self._recorder
        try:
            mic_level = float(getattr(rec, "level", 0.0)) if rec is not None else 0.0
            vad_phase = str(getattr(rec, "vad_phase", "idle")) if rec is not None else (
                "recognizing" if self.state.get("voice_busy") else "idle")
        except Exception:
            mic_level, vad_phase = 0.0, "idle"
        return {
            **st,
            "model": mi,
            "routes": self._routes_info(),
            "local_model": str((self.cfg.get("model") or {}).get("model") or ""),
            "local_base_url": str((self.cfg.get("model") or {}).get("base_url") or ""),
            "voice_enabled": bool(voice.get("enabled")),
            "voice_route": vroute,
            "voice_model": vmodel,
            "voice_auto_stop": bool(voice.get("auto_stop", True)),
            "voice_silence_ms": int(voice.get("silence_ms") or 500),
            "mic_level": round(max(0.0, min(1.0, mic_level)), 3),
            "vad_phase": vad_phase,
            "network_mode": config_mod.network_mode(self.cfg),
            "permanent_grant": safety_gate.permanent_grant_state(self.cfg),
            "category_labels": dict(safety_gate.CATEGORY_LABELS),
            "tolerance": {k: tol.get(k) for k in ("verify_clicks", "click_max_attempts", "click_verify_timeout_ms", "open_window_timeout_ms")},
            "config_path": self.config_path or self.cfg.get("config_path") or "",
            "data_dir": str(self.cfg.get("data_dir") or ""),
            "ready": True,
        }

    # ------------------------------------------------------------------ JS API
    def js_log(self, msg: Any) -> dict[str, Any]:
        """Diagnostics from the page (errors only; no user data)."""
        try:
            _error_log("JS: " + str(msg)[:800])
        except Exception:
            pass
        return {"ok": True}

    def ready(self, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        meta = meta or {}
        _error_log(f"ready() called meta={ {k: meta.get(k) for k in ('dpr', 'width', 'height')} }")
        if not self._warmup_started:
            self._warmup_started = True
            if self._voice_route() == "sensevoice":
                def _warm():
                    try:
                        from sensevoice_asr import warmup
                        warmup(self.cfg)
                    except Exception:
                        pass
                threading.Thread(target=_warm, name="voice-model-warmup", daemon=True).start()
        if not self.hwnd:
            self.hwnd = self._resolve_hwnd()
        self._apply_initial_geometry(meta)
        _error_log(f"ready() geometry applied hwnd={self.hwnd} rect={self._rect()}")
        return self.get_state()

    def get_state(self) -> dict[str, Any]:
        return self._public_state()

    def submit(self, text: str) -> dict[str, Any]:
        text = str(text or "").strip()
        if not text:
            return {"ok": False, "error": "先输入一句指令"}
        with self.lock:
            if self.state.get("busy"):
                return {"ok": False, "error": "上一条指令还在执行，请稍候或先停止"}
            if self.state.get("voice_recording") or self.state.get("voice_busy"):
                return {"ok": False, "error": "正在录音/识别语音，请先等语音输入结束"}
            self.state.update({"busy": True, "phase": "thinking", "status": "正在理解指令…",
                               "status_kind": "thinking", "plan": None, "result": None, "notice": None})
            if self.state.get("mode") == "task":
                self.state["status"] = "正在拆解长任务（生成可见子步骤）…"
                self.state["task"] = None
            self._run_started = time.time()
        self.agent.last_run_id = ""
        self.worker = threading.Thread(target=self._run_worker, args=(text,), name="desktop-web-worker", daemon=True)
        self.worker.start()
        return {"ok": True}

    def _run_worker(self, text: str) -> None:
        res: dict[str, Any] = {}
        with self.lock:
            _epoch = self._continuous_epoch
            _mode = str(self.state.get("mode") or "single")
        try:
            if _mode == "task":
                res = self.agent.run_task(text, on_update=self._task_update)
            else:
                res = self.agent.run(text, auto_confirm=False, dry_run=False)
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error_code": "E_INTERNAL", "error": f"{type(exc).__name__}: {str(exc)[:240]}",
                   "route": "vision", "say": ""}
        try:
            # Short in-memory follow-up context for the vision model (never
            # written to audit): lets "确认/继续/发给他" refer to the last turn.
            say = str(res.get("say") or res.get("error") or "").replace("\n", " ")[:240]
            line = f"用户：{str(text)[:160]}\n助手：{say}"
            prev = str(getattr(self.agent, "_recent_context", "") or "")
            self.agent._recent_context = (prev + "\n" + line).strip()[-1800:]
        except Exception:
            pass
        with self.lock:
            self.state["busy"] = False
            if res.get("error_code") or res.get("error"):
                self.state["phase"] = "error"
                self.state["status"] = str(res.get("error") or "执行失败")
                self.state["status_kind"] = "error"
            elif res.get("cancelled") or res.get("route") == "stop":
                self.state["phase"] = "cancelled"
                self.state["status"] = str(res.get("say") or "已取消")
                self.state["status_kind"] = "cancelled"
            elif res.get("ok"):
                self.state["phase"] = "done"
                if res.get("route") == "fast":
                    self.state["status"] = f"已完成 {int(res.get('executed') or 0)} 个动作 · 本地快捷指令（未调用模型）"
                else:
                    self.state["status"] = f"已完成 {int(res.get('executed') or 0)} 个动作"
                self.state["status_kind"] = "ok"
            else:
                self.state["phase"] = "error"
                self.state["status"] = "部分动作未完成，详见结果与本地审计"
                self.state["status_kind"] = "error"
            self.state["plan"] = None
            self.state["result"] = self._result_summary(res)
            if res.get("route") == "task":
                if isinstance(res.get("task"), dict):
                    self.state["task"] = res["task"]
                if res.get("ok"):
                    self.state["phase"] = "done"
                    self.state["status"] = "✅ 长任务完成 · 每步均已执行验证"
                    self.state["status_kind"] = "ok"
                elif res.get("cancelled"):
                    self.state["phase"] = "cancelled"
                    self.state["status"] = str(res.get("say") or "长任务已停止")[:300]
                    self.state["status_kind"] = "cancelled"
                else:
                    self.state["phase"] = "error"
                    self.state["status"] = str(res.get("error") or res.get("say") or "长任务失败")[:300]
                    self.state["status_kind"] = "error"
        self._win_show(activate=False)
        # Only after busy=False/phase is settled (confirm included) may a new
        # listening cycle start; epoch invalidates any late earlier turn.
        try:
            self._schedule_continuous_relisten(_epoch)
        except Exception:
            pass

    def _task_update(self, task: dict[str, Any]) -> None:
        with self.lock:
            self.state["task"] = task

    def confirm(self, approved: bool, permanent: bool = False) -> dict[str, Any]:
        if approved and permanent:
            with self.lock:
                gate = ((self.state.get("plan") or {}).get("gate") or {})
                cats = [str(c) for c in (gate.get("categories") or []) if c and c != "input"]
                safe = [c for c in cats if c not in safety_gate.GRANT_EXCLUDED_BY_DEFAULT
                        and c in safety_gate.GRANTABLE_CATEGORIES]
                cur = list(safety_gate.permanent_grant_state(self.cfg)["categories"])
            if safe:
                r = self.set_permanent_grant(True, sorted(set(cur) | set(safe)))
                if not r.get("ok"):
                    return r
        with self.lock:
            if not self.state.get("busy") or self.state.get("phase") != "confirm":
                return {"ok": False, "error": "当前没有待确认的动作"}
            self.confirm_decision = bool(approved)
            self.state["plan"] = None
            if approved:
                self.state["phase"] = "executing"
                self.state["status"] = "已确认 · 正在执行…"
                self.state["status_kind"] = "executing"
            else:
                self.state["phase"] = "cancelled"
                self.state["status"] = "已取消 · 没有执行任何动作"
                self.state["status_kind"] = "cancelled"
            self.confirm_event.set()
        return {"ok": True}

    def stop(self) -> dict[str, Any]:
        with self.lock:
            busy = bool(self.state.get("busy"))
            phase = self.state.get("phase")
            recording = bool(self.state.get("voice_recording"))
            if self.state.get("continuous"):
                # Stopping (button / Esc / Ctrl+Alt+Q) also exits continuous mode;
                # a late worker from the old epoch must never reopen the mic.
                self._continuous_epoch += 1
                self.state["continuous"] = False
                if self.state.get("mode") == "continuous":
                    self.state["mode"] = "single"
        if recording:
            self.voice_cancel()
            return {"ok": True, "busy": False}
        if busy:
            try:
                self.agent.stop.request_stop("user_stop")
            except Exception:
                pass
            if phase == "confirm":
                self.confirm_decision = False
                self.confirm_event.set()
            with self.lock:
                if self.state.get("phase") in ("thinking", "executing"):
                    self.state["status"] = "正在停止…"
                    self.state["status_kind"] = "cancelled"
        return {"ok": True, "busy": busy}

    # ------------------------------------------------------ continuous dialogue
    def _on_stop_request(self, reason: str) -> None:
        """Any agent stop (hotkey/double-Esc/stop button) also exits continuous mode."""
        try:
            with self.lock:
                if self.state.get("continuous"):
                    self._continuous_epoch += 1
                    self.state["continuous"] = False
                    if self.state.get("mode") == "continuous":
                        self.state["mode"] = "single"
                    self.state["status"] = "已退出持续对话（已停止）"
                    self.state["status_kind"] = "cancelled"
        except Exception:
            pass

    def _continuous_idle_limit(self) -> float:
        try:
            return max(10.0, float((self.cfg.get("voice") or {}).get("continuous_idle_timeout_s") or 300.0))
        except Exception:
            return 300.0

    def _schedule_continuous_relisten(self, epoch: int) -> None:
        with self.lock:
            if epoch != self._continuous_epoch or not self.state.get("continuous"):
                return
            if self._continuous_rearm_pending:
                return
            if self.state.get("busy") or self.state.get("voice_recording") or self.state.get("voice_busy"):
                return
            if self.state.get("phase") == "confirm":
                return
            self._continuous_rearm_pending = True
        threading.Thread(target=self._continuous_rearm_worker, args=(epoch,),
                         name="desktop-web-continuous-rearm", daemon=True).start()

    def _continuous_rearm_worker(self, epoch: int) -> None:
        try:
            time.sleep(0.3)  # let the previous turn's tail audio / system sounds settle
            with self.lock:
                if epoch != self._continuous_epoch or not self.state.get("continuous"):
                    return
                if self.state.get("busy") or self.state.get("voice_recording") or self.state.get("voice_busy"):
                    return
                if self.state.get("phase") == "confirm":
                    return
                if time.time() - self._continuous_idle_since >= self._continuous_idle_limit():
                    self._continuous_epoch += 1
                    self.state["continuous"] = False
                    if self.state.get("mode") == "continuous":
                        self.state["mode"] = "single"
                    self.state["status"] = "持续对话已结束：长时间没有新指令（可再次开启）"
                    self.state["status_kind"] = "info"
                    return
            last_err = ""
            for attempt in range(3):
                if attempt > 0:
                    with self.lock:
                        if epoch != self._continuous_epoch or not self.state.get("continuous"):
                            return
                        self.state["status"] = "麦克风暂不可用，正在重试…（" + last_err[:80] + "）"
                        self.state["status_kind"] = "thinking"
                    time.sleep(0.35)
                r = self.voice_start()
                if r.get("ok"):
                    return
                last_err = str(r.get("error") or "打开麦克风失败")
                with self.lock:
                    if epoch != self._continuous_epoch or not self.state.get("continuous"):
                        return
                    if self.state.get("voice_recording"):
                        return
                    self.state["status"] = "麦克风暂不可用，正在重试…（" + last_err[:80] + "）"
                    self.state["status_kind"] = "thinking"
            with self.lock:
                if epoch == self._continuous_epoch and self.state.get("continuous"):
                    self._continuous_epoch += 1
                    self.state["continuous"] = False
                    if self.state.get("mode") == "continuous":
                        self.state["mode"] = "single"
                    self.state["status"] = "打开麦克风失败，已退出持续对话：" + last_err[:200]
                    self.state["status_kind"] = "error"
        finally:
            with self.lock:
                self._continuous_rearm_pending = False

    def set_continuous(self, enabled: bool = True) -> dict[str, Any]:
        """Explicit continuous-dialogue toggle; all late workers are epoch guarded."""
        enabled = bool(enabled)
        with self.lock:
            if enabled:
                if self.state.get("continuous"):
                    return {"ok": True, "state": self.get_state()}
                if self.state.get("busy") or self.state.get("voice_recording") or self.state.get("voice_busy"):
                    return {"ok": False, "error": "请先等当前指令/录音结束再开启持续对话"}
                if not bool((self.cfg.get("voice") or {}).get("enabled")):
                    return {"ok": False, "error": "语音输入已关闭（voice.enabled=false）"}
                self._continuous_epoch += 1
                epoch = self._continuous_epoch
                self._continuous_idle_since = time.time()
                self.state["continuous"] = True
                self.state["mode"] = "continuous"
                self.state["status"] = "持续对话已开启 · 正在聆听…（再点一次或说「退出对话」退出）"
                self.state["status_kind"] = "thinking"
            else:
                self._continuous_epoch += 1
                self.state["continuous"] = False
                if self.state.get("mode") == "continuous":
                    self.state["mode"] = "single"
                self.state["status"] = "已退出持续对话"
                self.state["status_kind"] = "info"
        if enabled:
            r = self.voice_start()
            if not r.get("ok"):
                with self.lock:
                    if epoch == self._continuous_epoch:
                        self._continuous_epoch += 1
                        self.state["continuous"] = False
                        if self.state.get("mode") == "continuous":
                            self.state["mode"] = "single"
                        self.state["status"] = str(r.get("error") or "开启持续对话失败")
                        self.state["status_kind"] = "error"
                return r
        else:
            # Stop a current recording/plan/action; epoch already prevents relisten.
            try:
                self.stop()
            except Exception:
                pass
            with self.lock:
                self.state["status"] = "已退出持续对话"
                self.state["status_kind"] = "info"
        return {"ok": True, "state": self.get_state()}

    def set_mode(self, mode: str = "single") -> dict[str, Any]:
        """Three explicit modes: single command (default) / continuous / long task."""
        mode = str(mode or "single").strip().lower()
        if mode in ("command", "manual", "normal"):
            mode = "single"
        if mode not in ("single", "continuous", "task"):
            return {"ok": False, "error": "未知模式（可用 single / continuous / task）"}
        with self.lock:
            cur = str(self.state.get("mode") or "single")
            busy = bool(self.state.get("busy") or self.state.get("voice_recording")
                        or self.state.get("voice_busy"))
        if mode == "continuous":
            if cur == "continuous":
                return self.set_continuous(False)
            if busy:
                return {"ok": False, "error": "请先等当前指令/录音结束再切换到持续对话"}
            if cur == "task":
                with self.lock:
                    self.state["mode"] = "single"
            return self.set_continuous(True)
        if cur == "continuous":
            self.set_continuous(False)
            with self.lock:
                busy = bool(self.state.get("busy") or self.state.get("voice_recording")
                            or self.state.get("voice_busy"))
        if mode == "task" and busy:
            return {"ok": False, "error": "请先等当前指令/录音结束再切换到长任务"}
        with self.lock:
            self.state["mode"] = mode
            self.state["status"] = ("单次指令模式 · 说一次做一次" if mode == "single" else
                                    "长任务模式 · 输入一个目标，先拆解成子步骤再逐步执行")
            self.state["status_kind"] = "info"
        return {"ok": True, "state": self.get_state()}

    def set_route(self, route: str) -> dict[str, Any]:
        route = str(route or "").strip().lower()
        if route not in ("cloud", "local"):
            return {"ok": False, "error": "未知的模型路线"}
        with self.lock:
            if self.state.get("busy"):
                return {"ok": False, "error": "请先等当前指令结束再切换模型"}
            if route == "cloud" and config_mod.network_mode(self.cfg) == "intranet":
                return {"ok": False, "error": "已开启内网模式：禁止云端模型；请切换到「仅本地」并配置本机/内网模型地址"}
            old = str((self.cfg.get("model") or {}).get("route") or "cloud")
            self.cfg.setdefault("model", {})["route"] = route
            self.cfg["local_only"] = (route == "local")
            if route == "cloud":
                try:
                    model_client._cloud_target(self.cfg)
                except Exception as exc:  # noqa: BLE001
                    self.cfg["model"]["route"] = old
                    self.cfg["local_only"] = (old == "local")
                    return {"ok": False, "error": str(exc)[:300]}
            try:
                save_config(self.cfg, self.config_path)
                self.config_path = self.cfg.get("config_path") or self.config_path
            except Exception as exc:  # noqa: BLE001
                self.cfg["model"]["route"] = old
                self.cfg["local_only"] = (old == "local")
                return {"ok": False, "error": f"配置保存失败：{exc}"}
            self.state["status"] = "已切换为云端模型（视觉指令会发送当前截图）" if route == "cloud" else "已切换为仅本地模型（loopback）"
            self.state["status_kind"] = "info"
            self.state["notice"] = {"text": self.state["status"], "ts": time.time()}
        return {"ok": True, "state": self.get_state()}

    def set_network_mode(self, mode: str) -> dict[str, Any]:
        """Switch internet/intranet operating mode. Intranet: no cloud calls, only local/private endpoints."""
        mode = str(mode or "").strip().lower()
        mode = "intranet" if mode in ("intranet", "lan", "offline", "内网") else "internet"
        with self.lock:
            if (self.state.get("busy") or self.state.get("voice_busy")
                    or self.state.get("voice_recording")):
                return {"ok": False, "error": "请先等当前指令/录音结束再切换网络模式"}
            old_net = config_mod.network_mode(self.cfg)
            old_model = str((self.cfg.get("model") or {}).get("route") or "cloud")
            old_voice = str((self.cfg.get("voice") or {}).get("route") or "sensevoice")
            self.cfg.setdefault("network", {})["mode"] = mode
            if mode == "intranet":
                # In intranet mode only local/private endpoints are allowed; do not leave cloud routes active.
                self.cfg.setdefault("model", {})["route"] = "local"
                self.cfg.setdefault("voice", {})["route"] = "sensevoice"
                self.cfg["local_only"] = True
            try:
                save_config(self.cfg, self.config_path)
                self.config_path = self.cfg.get("config_path") or self.config_path
            except Exception as exc:  # noqa: BLE001
                self.cfg.setdefault("network", {})["mode"] = old_net
                self.cfg.setdefault("model", {})["route"] = old_model
                self.cfg.setdefault("voice", {})["route"] = old_voice
                self.cfg["local_only"] = (old_model == "local")
                return {"ok": False, "error": f"配置保存失败：{exc}"}
            self.state["status"] = (
                "已切换为内网模式：只允许本机/内网地址，云端视觉/语音已停用（语音保持本机高精度 AI 路线）"
                if mode == "intranet" else
                "已切换为互联网模式：可在设置里选择云端或仅本地模型路线与语音识别路线（内网地址需切回内网模式）"
            )
            self.state["status_kind"] = "info"
            self.state["notice"] = {"text": self.state["status"], "ts": time.time()}
        return {"ok": True, "state": self.get_state()}

    def set_permanent_grant(self, enabled: bool = False, categories: list[str] | None = None) -> dict[str, Any]:
        """Persist explicit permanent grants. Disk write succeeds before memory changes."""
        with self.lock:
            if ((self.state.get("busy") or self.state.get("voice_recording")
                 or self.state.get("voice_busy")) and self.state.get("phase") != "confirm"):
                return {"ok": False, "error": "请先等当前指令/录音结束再修改永久授权"}
            old = safety_gate.permanent_grant_state(self.cfg)
            if categories is None:
                cats = list(old["categories"])
            else:
                if not isinstance(categories, (list, tuple, set)):
                    return {"ok": False, "error": "categories 必须是列表"}
                cats = []
                for c in categories:
                    cc = str(c or "")
                    if cc and cc not in cats:
                        if cc not in safety_gate.GRANTABLE_CATEGORIES:
                            return {"ok": False, "error": f"未知的授权类别：{cc!r}"}
                        cats.append(cc)
                cats.sort()
            new_on = bool(enabled)
            trial = copy.deepcopy(self.cfg)
            ts = trial.setdefault("safety", {})
            ts["permanent_grant_enabled"] = new_on
            ts["permanent_grant_categories"] = list(cats)
            try:
                save_config(trial, self.config_path)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"永久授权保存失败：{exc}"}
            # Only after a successful write mutate the live config.
            safety = self.cfg.setdefault("safety", {})
            safety["permanent_grant_enabled"] = new_on
            safety["permanent_grant_categories"] = list(cats)
            self.state["status"] = ("永久授权已开启：命中的高风险类别不再弹确认（可随时撤销）"
                                    if new_on and cats else
                                    ("永久授权已关闭" if not new_on else "永久授权总开关已开，但未勾选任何类别"))
            self.state["status_kind"] = "info"
            self.state["notice"] = {"text": self.state["status"], "ts": time.time()}
        return {"ok": True, "state": self.get_state()}

    def set_voice_route(self, route: str) -> dict[str, Any]:
        """Switch microphone speech recognition: offline SAPI / cloud / loopback local."""
        route = config_mod.VOICE_ROUTE_ALIASES.get(str(route or "").strip().lower(), "")
        if route not in ("sensevoice", "sapi", "cloud", "local"):
            return {"ok": False, "error": "未知的语音识别路线（可用：sensevoice / sapi / cloud / local）"}
        with self.lock:
            if self.state.get("busy") or self.state.get("voice_recording") or self.state.get("voice_busy"):
                return {"ok": False, "error": "请先等当前指令/录音/识别结束再切换语音识别路线"}
            if route == "cloud" and config_mod.network_mode(self.cfg) == "intranet":
                return {"ok": False, "error": "已开启内网模式：禁止云端语音识别，请选择本机高精度 AI（SenseVoice）、本机离线 SAPI 或本地兼容 ASR"}
            vcfg = self.cfg.setdefault("voice", {})
            old = str(vcfg.get("route") or "sensevoice")
            vcfg["route"] = route
            self.cfg["voice_route_version"] = 3
            try:
                save_config(self.cfg, self.config_path)
                self.config_path = self.cfg.get("config_path") or self.config_path
            except Exception as exc:  # noqa: BLE001
                vcfg["route"] = old
                return {"ok": False, "error": f"语音路线保存失败：{exc}"}
            label = {
                "sensevoice": "本机高精度 AI（SenseVoiceSmall · 离线 · 免 Key/免配额）",
                "sapi": "Windows SAPI 离线兜底识别（兼容模式）",
                "cloud": "云端 DashScope / 兼容网关（录音会上传本次 WAV）",
                "local": "本地 OpenAI 兼容 ASR（仅 loopback/内网，需要本机服务）",
            }[route]
            self.state["status"] = "语音识别已切换为：" + label
            self.state["status_kind"] = "info"
            self.state["notice"] = {"text": self.state["status"], "ts": time.time()}
        return {"ok": True, "route": route, "state": self.get_state()}

    # ------------------------------------------------------------------ voice input
    def voice_start(self) -> dict[str, Any]:
        """Start microphone recording (16 kHz mono WAV with automatic silence endpoint)."""
        with self.lock:
            if self.state.get("voice_recording"):
                return {"ok": True}
            if self.state.get("busy"):
                return {"ok": False, "error": "上一条指令还在执行，请稍候或先停止"}
            if self.state.get("voice_busy"):
                return {"ok": False, "error": "正在识别上一段语音…"}
            voice = self.cfg.get("voice") or {}
            if not bool(voice.get("enabled")):
                return {"ok": False, "error": "语音输入已关闭（voice.enabled=false）"}
            try:
                self.agent.stop.reset()  # clear a stale stop flag from the previous turn
            except Exception:
                pass
            root = Path(self.cfg.get("data_dir") or self.agent.paths.get("root") or ".")
            wav_path = root / "voice" / ("voice-" + time.strftime("%Y%m%d-%H%M%S") + ".wav")
            auto_stop = bool(voice.get("auto_stop", True))
            silence_ms = int(voice.get("silence_ms") or 500)
            try:
                from sensevoice_asr import resolve_vad_model_path
                vad_path = str(resolve_vad_model_path(self.cfg))
            except Exception:
                vad_path = ""
            recorder = MicRecorder(
                16000, float(voice.get("max_record_seconds") or 20),
                auto_stop=auto_stop, silence_ms=silence_ms,
                min_speech_ms=int(voice.get("min_speech_ms") or 250),
                no_speech_timeout_s=float(voice.get("no_speech_timeout_s") or 10.0),
                vad_model_path=vad_path,
            )
            try:
                recorder.start(wav_path)
            except Exception as exc:  # noqa: BLE001
                _error_log(f"voice_start failed: {exc}")
                return {"ok": False, "error": str(exc)[:300]}
            self._recorder = recorder
            self._voice_stopping = False
            self._voice_path = wav_path
            self._voice_started = time.time()
            self.state.update({
                "voice_recording": True, "voice_busy": False, "voice_transcript": "",
                "phase": "recording",
                "status": ("正在听…说完停顿约 %.1f 秒会自动识别（也可点击麦克风立即结束）" % (silence_ms / 1000.0))
                if auto_stop else
                ("正在录音…再次点击麦克风结束（最长 %d 秒）" % int(float(voice.get("max_record_seconds") or 20))),
                "status_kind": "thinking", "notice": None,
            })
            if auto_stop:
                threading.Thread(target=self._voice_auto_watch, args=(recorder,),
                                 name="desktop-web-voice-auto", daemon=True).start()
            _error_log(f"voice_start ok auto_stop={auto_stop} silence_ms={silence_ms} vad={'set' if vad_path else 'fallback'}")
        return {"ok": True, "state": self.get_state()}

    def _voice_auto_watch(self, recorder: MicRecorder) -> None:
        """Wait for the recorder's silence endpoint, then run the normal stop/transcribe path."""
        while not recorder.auto_evt.wait(0.2):
            with self.lock:
                if self._recorder is not recorder or not self.state.get("voice_recording"):
                    return
            # Double insurance: if the recorder worker already ended (timeout /
            # error / early manual stop), never spin forever without an event.
            done_evt = getattr(recorder, "_done_evt", None)
            if done_evt is not None and done_evt.is_set():
                break
            # Ctrl+Alt+Q / double Esc during listening must cancel the recorder,
            # not merely be noticed after the next transcript.
            try:
                if self.agent.stop.check():
                    self.voice_cancel()
                    return
            except Exception:
                pass
        with self.lock:
            current = self._recorder is recorder and bool(self.state.get("voice_recording"))
        if not current:
            return
        try:
            self.voice_stop()
        except Exception as exc:  # noqa: BLE001
            _error_log(f"voice auto-stop failed: {type(exc).__name__}: {exc}")

    def voice_stop(self) -> dict[str, Any]:
        """Stop recording, transcribe asynchronously, then submit the transcript as an instruction."""
        with self.lock:
            recorder = self._recorder
            recording = bool(self.state.get("voice_recording"))
            if self._voice_stopping:
                return {"ok": True, "ignored": True}
            if not recording or recorder is None:
                return {"ok": False, "error": "当前没有在录音"}
            # Atomically claim the stop BEFORE releasing the lock / waiting for
            # recorder.stop().  Otherwise a double-click or auto-watch + click
            # race both enter with recording=True and transcribe/submit twice.
            self._voice_stopping = True
            self.state["voice_recording"] = False
            self.state["voice_busy"] = True
            self.state["phase"] = "thinking"
            self.state["status"] = "正在结束录音…"
            self.state["status_kind"] = "thinking"
        try:
            info = recorder.stop()
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)[:300]
            quiet_cancel = any(k in msg for k in ("没有听到说话声", "说话太短", "录音太短"))
            _error_log(f"voice_stop error quiet={quiet_cancel}: {msg[:180]}")
            with self.lock:
                self._voice_stopping = False
                self._recorder = None
                self.state["voice_recording"] = False
                self.state["voice_busy"] = False
                if quiet_cancel:
                    self.state["phase"] = "idle"
                    self.state["status"] = "没听到声音，已自动取消本次录音（没有发送指令）"
                    self.state["status_kind"] = "info"
                    self.state["result"] = None
                else:
                    self.state["phase"] = "error"
                    self.state["status"] = msg
                    self.state["status_kind"] = "error"
            if not quiet_cancel:
                with self.lock:
                    if self.state.get("continuous"):
                        self._continuous_epoch += 1
                        self.state["continuous"] = False
                        if self.state.get("mode") == "continuous":
                            self.state["mode"] = "single"
                        self.state["status"] = "录音异常，已退出持续对话：" + msg[:200]
                        self.state["status_kind"] = "error"
            if quiet_cancel:
                with self.lock:
                    _cont = bool(self.state.get("continuous"))
                    _epoch = self._continuous_epoch
                    if _cont:
                        self.state["status"] = "没听到声音，继续聆听中…（说「退出对话」或点停止可退出）"
                        self.state["status_kind"] = "info"
                if _cont:
                    self._schedule_continuous_relisten(_epoch)
                return {"ok": True, "cancelled": True, "info": msg, "state": self.get_state()}
            return {"ok": False, "error": msg, "state": self.get_state()}
        with self.lock:
            self._voice_stopping = False
            self._recorder = None
            self.state["voice_recording"] = False
            self.state["voice_busy"] = True
            self.state["phase"] = "thinking"
            self.state["status"] = "正在识别语音（%s）…" % {
                "cloud": "云端", "local": "本地", "sapi": "本机离线 SAPI",
                "sensevoice": "本机 AI 高精度",
            }.get(self._voice_route(), "本机 AI 高精度")
            self.state["status_kind"] = "thinking"
        threading.Thread(target=self._voice_worker, args=(info["path"], info["duration_sec"]),
                         name="desktop-web-voice", daemon=True).start()
        _error_log(f"voice_stop ok -> transcribe duration_s={info.get('duration_sec')} auto={info.get('auto_stop')}")
        return {"ok": True}

    def voice_cancel(self) -> dict[str, Any]:
        with self.lock:
            recorder = self._recorder
            self._recorder = None
            self.state["voice_recording"] = False
            self.state["phase"] = "idle"
            self.state["status"] = "已取消录音 · 未发送任何指令"
            self.state["status_kind"] = "info"
        if recorder is not None:
            try:
                recorder.cancel()
            except Exception:
                pass
        return {"ok": True}

    # ------------------------------------------------------------------ reusable scripts
    def script_record_start(self, name: str = "") -> dict[str, Any]:
        """开始录制：后续每条真正执行成功的指令都会追加为脚本步骤。"""
        with self.lock:
            if self.state.get("busy") or self.state.get("voice_busy") or self.state.get("voice_recording"):
                return {"ok": False, "error": "请先等当前指令/录音结束再开始录制脚本"}
            r = self.agent.record_start(str(name or ""))
            if r.get("ok"):
                sess = r.get("session") or {}
                self.state["status"] = "● 正在录制脚本：" + str(sess.get("name") or "")
                self.state["status_kind"] = "info"
                self.state["notice"] = {"text": self.state["status"], "ts": time.time()}
            return {"ok": bool(r.get("ok")), "error": r.get("error", ""), "state": self.get_state()}

    def script_record_stop(self) -> dict[str, Any]:
        """Detach the recording immediately, compile workflow/replay in background.

        Action execution / next voice command never waits for script generation.
        A generation token prevents an older compile from overwriting newer state.
        """
        sess = script_recorder.take_session(self.agent.paths)
        if not sess:
            return {"ok": False, "error": "没有进行中的录制会话", "state": self.get_state()}
        with self.lock:
            self._script_compile_seq += 1
            gen = self._script_compile_seq
            self.state["script_generating"] = True
            self.state["status"] = "录制已结束 · 正在后台生成脚本（可继续语音/输入，不影响操作）"
            self.state["status_kind"] = "thinking"
        paths = self.agent.paths

        def _compile() -> None:
            r: dict[str, Any]
            try:
                r = script_recorder.finish_taken(paths, sess, backend_hint=str(HERE.parent / "src-python"))
            except Exception as exc:  # noqa: BLE001
                r = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            with self.lock:
                if gen != self._script_compile_seq:
                    return
                self.state["script_generating"] = False
                if r.get("ok"):
                    counts = r.get("counts") or {}
                    self.state["script_last"] = {
                        "id": r.get("id"), "name": r.get("id"),
                        "steps": int(counts.get("py_steps") or 0), "dir": r.get("dir"),
                        "artifacts": r.get("artifacts"),
                        "parameters": [p.get("name") for p in (r.get("parameters") or [])],
                        "fragile": len(r.get("fragile") or []), "warnings": r.get("warnings") or [],
                    }
                    self.state["script_error"] = ""
                    self.state["status"] = "✅ 可复用脚本已在后台生成：workflow.json + replay.py（参数 %d 个）" % len(r.get("parameters") or [])
                    self.state["status_kind"] = "ok"
                else:
                    err = str(r.get("error") or "未知原因")
                    self.state["script_error"] = err
                    # Script compile is independent from executed actions: never mask
                    # an already-successful action as a failed action.
                    self.state["status"] = "脚本生成失败（之前已执行的动作不受影响）：" + err[:240]
                    self.state["status_kind"] = "error"

        threading.Thread(target=_compile, name="desktop-web-script-compile", daemon=True).start()
        return {"ok": True, "pending": True, "state": self.get_state()}

    def script_record_status(self) -> dict[str, Any]:
        return {"ok": True, "script": script_recorder.status(self.agent.paths), "state": self.get_state()}

    def script_record_discard(self) -> dict[str, Any]:
        r = self.agent.record_discard()
        with self.lock:
            self._script_compile_seq += 1  # invalidate any in-flight snapshot compile
            self.state["script_generating"] = False
            self.state["status"] = "已丢弃本次脚本录制（没有生成脚本）"
            self.state["status_kind"] = "info"
        return {"ok": bool(r.get("ok")), "state": self.get_state()}

    def hotkey_toggle_voice(self) -> dict[str, Any]:
        """Global-hotkey callback: Ctrl+Alt+V starts / stops microphone recording."""
        with self.lock:
            rec = bool(self.state.get("voice_recording"))
            busy = bool(self.state.get("busy") or self.state.get("voice_busy"))
        if rec:
            return self.voice_stop()
        if busy:
            return {"ok": False, "error": "正在处理上一条指令/语音，请稍候或按 Ctrl+Alt+Q 急停"}
        r = self.voice_start()
        if r.get("ok"):
            with self.lock:
                self.state["notice"] = {"text": "开始聆听：说完停顿自动识别执行，也可再按热键立即结束", "ts": time.time()}
        return r

    def _voice_route(self) -> str:
        return config_mod.normalize_voice_route((self.cfg.get("voice") or {}).get("route"), "sensevoice")

    def _voice_worker(self, wav_path: str, duration_sec: float) -> None:
        try:
            tr = model_client.transcribe_wav(self.cfg, wav_path)
            text = str(tr.get("text") or "").strip()
            if not text:
                raise model_client.VoiceUnavailable("语音识别结果为空")
            try:
                self.agent._audit({
                    "phase": "voice", "route": "voice", "voice_route": tr.get("route"),
                    "model": tr.get("model") or "", "elapsed_ms": tr.get("elapsed_ms"),
                    "duration_sec": duration_sec, "text_len": len(text), "ok": True,
                })
            except Exception:
                pass
            with self.lock:
                self.state["voice_busy"] = False
                self.state["voice_transcript"] = text
                _cont = bool(self.state.get("continuous"))
                _epoch = self._continuous_epoch
                if _cont:
                    self._continuous_idle_since = time.time()
            if _cont and router.is_continuous_exit_command(text):
                with self.lock:
                    if _epoch == self._continuous_epoch:
                        self._continuous_epoch += 1
                        self.state["continuous"] = False
                        if self.state.get("mode") == "continuous":
                            self.state["mode"] = "single"
                        self.state["phase"] = "idle"
                        self.state["status"] = "已退出持续对话 · 未发送任何指令"
                        self.state["status_kind"] = "info"
                return
            if _cont and router.is_stop_command(text):
                with self.lock:
                    if _epoch == self._continuous_epoch:
                        self.state["phase"] = "idle"
                        self.state["status"] = "收到停止口令 · 未执行任何动作，继续聆听中…"
                        self.state["status_kind"] = "info"
                self._schedule_continuous_relisten(_epoch)
                return
            res = self.submit(text)
            if not res.get("ok"):
                with self.lock:
                    self.state["phase"] = "error"
                    self.state["status"] = str(res.get("error") or "语音指令提交失败")
                    self.state["status_kind"] = "error"
                    if self.state.get("continuous"):
                        self._continuous_epoch += 1
                        self.state["continuous"] = False
                        if self.state.get("mode") == "continuous":
                            self.state["mode"] = "single"
                        self.state["status"] = "语音指令提交失败，已退出持续对话：" + str(res.get("error") or "")[:200]
        except Exception as exc:  # noqa: BLE001
            with self.lock:
                self.state["voice_busy"] = False
                self.state["phase"] = "error"
                self.state["status"] = str(exc)[:300]
                self.state["status_kind"] = "error"
                self.state["result"] = {"ok": False, "error": str(exc)[:300], "error_code": "E_VOICE",
                                        "route": "voice", "actions": [], "checks": []}
                if self.state.get("continuous"):
                    self._continuous_epoch += 1
                    self.state["continuous"] = False
                    if self.state.get("mode") == "continuous":
                        self.state["mode"] = "single"
                    self.state["status"] = "语音识别失败，已退出持续对话：" + str(exc)[:200]
            self._win_show(activate=False)
        finally:
            try:
                Path(wav_path).unlink()
            except Exception:
                pass

    def pick_wav(self) -> dict[str, Any]:
        if not self.window:
            return {"ok": False, "error": "窗口尚未就绪"}
        if not bool((self.cfg.get("voice") or {}).get("enabled")):
            return {"ok": False, "error": "语音输入已关闭（voice.enabled=false）；请启用后再选择 WAV 或使用麦克风。"}
        with self.lock:
            if self.state.get("busy"):
                return {"ok": False, "error": "当前正在执行，稍后再试"}
        try:
            import webview
            paths = self.window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False, file_types=("WAV 音频 (*.wav)",))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"无法打开文件选择框：{type(exc).__name__}: {str(exc)[:120]}"}
        if not paths:
            return {"ok": True, "cancelled": True}
        wav = str(paths[0])
        self.worker = threading.Thread(target=self._wav_worker, args=(wav,), name="desktop-web-wav", daemon=True)
        self.worker.start()
        return {"ok": True}

    def _wav_worker(self, wav: str) -> None:
        try:
            tr = model_client.transcribe_wav(self.cfg, wav)
            text = str(tr.get("text") or "").strip()
            if not text:
                raise model_client.VoiceUnavailable("语音识别结果为空")
            self.submit(text)
        except Exception as exc:  # noqa: BLE001
            with self.lock:
                self.state["phase"] = "error"
                self.state["status"] = str(exc)[:300]
                self.state["status_kind"] = "error"
                self.state["result"] = {"ok": False, "error": str(exc)[:300], "error_code": "E_VOICE", "route": "voice", "actions": [], "checks": []}
            self._win_show(activate=False)

    def resize_height(self, height: float, dpr: float | None = None,
                      anchor: str = "bottom") -> dict[str, Any]:
        """JS calls this after layout changes (CSS pixels).

        Default keeps the bottom edge (normal autosize); passing anchor="top"
        makes collapse/expand keep the top edge and the user-dragged x.
        """
        try:
            h_css = max(36, min(900, float(height)))
        except Exception:
            return {"ok": False}
        try:
            if dpr:
                self.dpr = max(1.0, float(dpr))
        except Exception:
            pass
        vx, vy, vw, vh = _virtual_screen_rect()
        h = max(40, int(round(h_css * self.dpr)))
        h = min(h, max(40, vh - 20))
        with self.lock:
            if not self.hwnd:
                self.hwnd = self._resolve_hwnd()
            r = self._rect()
            if not r:
                return {"ok": False}
            x, y, w, _old_h = r
            if abs(h - _old_h) <= 1 and abs(w - self._last_w) <= 1:
                return {"ok": True, "unchanged": True}
            # Keep the user's horizontal position (virtual screen coords may be negative).
            x = max(vx - w + 80, min(x, vx + vw - 80))
            if str(anchor or "bottom").lower() == "top":
                new_y = y
            else:
                bottom = y + _old_h
                new_y = bottom - h
            new_y = max(vy + 8, min(new_y, vy + vh - h - 8))
            self._set_geometry(x, new_y, w, h, topmost=True, show=False)
            self._last_h = h
            return {"ok": True, "h": h}
        return {"ok": False}

    def start_drag(self) -> dict[str, Any]:
        """Legacy api: kept for compatibility; JS now drags with pointer events."""
        return self.drag_start()

    def drag_start(self, gen: int | None = None) -> dict[str, Any]:
        """Record the real cursor + window rect for a pointer-drag gesture."""
        h = self._resolve_hwnd()
        r = self._rect() if h else None
        pt = _cursor_pos()
        if not h or not r or pt is None:
            return {"ok": False}
        with self._drag_lock:
            if gen is None:
                self._drag_gen += 1
            else:
                g = int(gen)
                if g <= self._drag_gen:
                    # A late start from an older gesture must never rewind the
                    # epoch or overwrite the newer gesture's anchor point.
                    return {"ok": False, "stale": True, "gen": self._drag_gen}
                self._drag_gen = g
            self._drag_state = (int(pt[0]), int(pt[1]), int(r[0]), int(r[1]),
                                int(r[2]), int(r[3]), time.time(), self._drag_gen)
        return {"ok": True, "gen": self._drag_gen}

    def drag_move(self, final: bool = False, gen: int | None = None) -> dict[str, Any]:
        """Move the window using the actual OS cursor (JS pointermove -> here).

        final=True is the one-shot pointerup flush: the physical button is
        already up by then, so only the normal button check is skipped.
        """
        now = time.time()
        with self._drag_lock:
            st = self._drag_state
            if st is None:
                return {"ok": False, "error": "not dragging"}
            if gen is not None and int(gen) != self._drag_gen:
                return {"ok": False, "stale": True}
            # Ghost-drag guards: real left button still down + max 4s since last move.
            if now - float(st[6]) > 4.0:
                self._drag_state = None
                return {"ok": False, "ended": True}
            # If the physical button was released before our queued regular
            # move arrives, apply that final cursor once and clear the state.
            # (Without this the queued move would clear state before the JS
            # pointerup flush, dropping the last flick segment.)
            released = (not final) and not _left_button_down()
        try:
            pt = _cursor_pos()
            if pt is None:
                return {"ok": False}
            x = st[2] + (int(pt[0]) - st[0])
            y = st[3] + (int(pt[1]) - st[1])
            vx, vy, vw, vh = _virtual_screen_rect()
            # Virtual-screen bounds allow negative coords on a left/top monitor,
            # while keeping at least an 80x32 drag handle visible.
            x = max(vx - st[4] + 80, min(x, vx + vw - 80))
            y = max(vy - st[5] + 32, min(y, vy + vh - 32))
            with self._drag_lock:
                if gen is not None and int(gen) != self._drag_gen:
                    return {"ok": False, "stale": True}
                if self._drag_state is None or self._drag_state[7] != st[7]:
                    return {"ok": False, "stale": True}
                self._drag_state = st[:6] + (time.time(), st[7])
                # Move while holding the drag lock so no newer drag_start can
                # interleave a stale SetWindowPos after its anchor was set.
                self._set_geometry(x, y, st[4], st[5], topmost=True, show=False, refresh_frame=False)
                self._user_dragged = True
                if released:
                    self._drag_state = None
                    return {"ok": False, "ended": True, "x": x, "y": y}
            return {"ok": True, "x": x, "y": y}
        except Exception as exc:  # noqa: BLE001
            _error_log(f"drag_move failed: {exc}")
            return {"ok": False}

    def drag_end(self, gen: int | None = None) -> dict[str, Any]:
        with self._drag_lock:
            if gen is not None and int(gen) != self._drag_gen:
                return {"ok": True, "stale": True}
            self._drag_state = None
        return {"ok": True}

    def set_compact(self, compact: bool = True) -> dict[str, Any]:
        with self.lock:
            self.state["compact"] = bool(compact)
        return {"ok": True, "compact": bool(compact), "state": self.get_state()}

    def minimize(self) -> dict[str, Any]:
        h = self._resolve_hwnd()
        if h:
            try:
                user32.ShowWindow(h, SW_MINIMIZE)
            except Exception:
                pass
        return {"ok": True}

    def close_window(self) -> dict[str, Any]:
        try:
            if self.state.get("busy"):
                self.agent.stop.request_stop("window_closed")
                self.confirm_decision = False
                self.confirm_event.set()
        except Exception:
            pass
        h = self._resolve_hwnd()
        if h:
            try:
                user32.PostMessageW(h, WM_CLOSE, 0, 0)
            except Exception:
                pass
        return {"ok": True}


def run_web_ui(cfg: dict[str, Any], config_path: str | None = None, *, on_start=None) -> int:
    """Launch the WebView2 floating bar. Returns process exit code.

    ``on_start(api, window)`` is an optional in-process test hook (not exposed to
    the page) called after the window is created and before ``webview.start``.
    """
    try:
        import webview
    except Exception as exc:  # noqa: BLE001
        _error_log(f"pywebview import failed: {exc}")
        try:
            from ui import run_ui  # legacy Tk fallback
            return run_ui(cfg)
        except Exception:
            raise
    index = WEB_DIR / "index.html"
    html = index.read_text(encoding="utf-8")
    ensure_data_dirs(cfg)
    api = DesktopWebApi(cfg, config_path=config_path or cfg.get("config_path"))
    sw, sh = _screen_size()
    init_w = max(520, min(sw - 40, int(round(CSS_WIDTH_DEFAULT * 1.25))))   # approx at 125% DPI; JS ready() refines
    init_h = 300
    init_x = max(8, (sw - init_w) // 2)
    init_y = max(8, sh - init_h - SCREEN_MARGIN_BOTTOM)
    try:
        window = webview.create_window(
            WEB_TITLE, html=html, js_api=api,
            width=CSS_WIDTH_DEFAULT, height=300,
            x=init_x, y=init_y,                      # visible immediately; JS ready() refines exact size/position
            frameless=True, transparent=False, on_top=True,
            resizable=False, easy_drag=False, text_select=True,
            min_size=(200, 40),             # allow the r21 one-line compact bar (default min was 100 CSS)
            focus=True, zoomable=False, confirm_close=False,
            background_color="#070912",
        )
    except Exception as exc:  # noqa: BLE001
        _error_log(f"create_window failed: {exc}")
        from ui import run_ui
        return run_ui(cfg)
    api.window = window
    if on_start is not None:
        try:
            on_start(api, window)
        except Exception as exc:  # noqa: BLE001
            _error_log(f"on_start failed: {type(exc).__name__}: {exc}")

    # 全局热键：默认 Ctrl+Alt+V 开始/结束麦克风录音（ctypes RegisterHotKey，不用 pynput）。
    # 测试钩子 on_start 存在时不注册，避免测试进程抢占用户真实全局热键。
    hotkey_thread = None
    if on_start is None:
        try:
            import hotkeys as _hotkeys
            hk_combo = str(((cfg.get("hotkeys") or {}).get("voice_toggle")) or "ctrl+alt+v")
            hotkey_thread = _hotkeys.start_global_hotkey(hk_combo, api.hotkey_toggle_voice)
            if hotkey_thread is not None and getattr(hotkey_thread, "error", ""):
                _error_log("global hotkey: " + hotkey_thread.error)
        except Exception as exc:  # noqa: BLE001
            _error_log(f"global hotkey setup failed: {type(exc).__name__}: {exc}")
    def _on_closed() -> None:
        try:
            _error_log(f"window closed event busy={bool(api.state.get('busy'))} recording={bool(api.state.get('voice_recording'))}")
            if api.state.get("busy"):
                api.agent.stop.request_stop("window_closed")
        except Exception:
            pass

    try:
        try:
            window.events.closed += _on_closed
        except Exception:
            pass
        _error_log("run_web_ui: webview.start entering")
        webview.start(gui="edgechromium", debug=False)
        _error_log("run_web_ui: webview.start returned normally")
    except Exception as exc:  # noqa: BLE001
        _error_log(f"webview.start failed: {type(exc).__name__}: {exc}")
        try:
            from ui import run_ui
            return run_ui(cfg)
        except Exception:
            return 1
    finally:
        try:
            if hotkey_thread is not None:
                hotkey_thread.stop()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="DictaScript 语音助手（现代 WebView2 浮窗）")
    ap.add_argument("--config", default="")
    args = ap.parse_args()
    _cfg = config_mod.load_config(args.config or None)
    raise SystemExit(run_web_ui(_cfg, config_path=args.config or _cfg.get("config_path")))
