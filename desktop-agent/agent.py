#!/usr/bin/env python
"""Free-RPA 桌面助手（Skydive / Opensky 参考的 MVP）。

Two routes:
  * fast   — deterministic commands (scroll / open allowlisted app / type / key / hotkey / wait):
             NO screenshot, NO model call.
  * vision — capture the primary screen → the selected VLM route → validated plan →
             (by default) explicit confirmation → actions through Free-RPA desktop_ops / procops.

Model route (corrected 2026-12-17 after user feedback):
  * cloud (default) — use the existing Free-RPA OpenAI-compatible AI config. Only a
    user-triggered vision instruction sends the current screenshot; no background
    capture/upload. Key stays in ai-config.json and is never logged.
  * local (optional) — loopback-only local VLM (Ollama / OpenAI-compatible).
  * Voice input (WAV / microphone) follows voice.route: sensevoice (default,
    local high-accuracy SenseVoiceSmall via sherpa-onnx), sapi (legacy fallback),
    cloud (DashScope/OpenAI-compatible gateway) or local loopback ASR.
    Screenshots/audio are in-memory or deleted after use; audit logs record
    hashes/metadata, never image/audio base64. See README.md.
"""
from __future__ import annotations

import argparse
from concurrent.futures import Future
import hashlib
import io
import json
import os
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from actions import (  # noqa: E402
    ActionPlanError, StopController, describe_action, execute_actions, parse_plan_text,
    redact_actions_for_audit, screen_size,
)
from config import (  # noqa: E402
    ConfigError, LocalOnlyViolation, ensure_data_dirs, ensure_local_endpoint, is_loopback_url,
    load_config, public_config, save_config,
)
from model_client import ModelResponseError, ModelUnavailable, VoiceUnavailable, ask_vision, transcribe_wav  # noqa: E402
from router import is_stop_command, route_fast  # noqa: E402
import safety_gate  # noqa: E402
import script_recorder  # noqa: E402


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _new_run_id(prefix: str = "AGT") -> str:
    return f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}-{hashlib.sha256(str(time.time_ns()).encode()).hexdigest()[:6]}"


@dataclass
class RunHooks:
    """Optional hooks used by the Tk bar (all called from the worker thread except the confirm event wait)."""
    status: Callable[[str, str], None] | None = None
    before_capture: Callable[[], None] | None = None
    after_capture: Callable[[], None] | None = None
    before_execute: Callable[[], None] | None = None
    after_execute: Callable[[], None] | None = None
    confirm: Callable[[dict[str, Any]], bool] | None = None
    plan: Callable[[dict[str, Any]], None] | None = None


class _RunStop:
    """Per-run cancellation view.

    A run is cancelled when: its own token was set by a stop request, a newer
    run superseded it (epoch mismatch), or the shared stop controller reports a
    hotkey/user stop. A later run's ``self.stop.reset()`` can never clear an
    earlier run's token — this is the epoch/counter rule from OpenSky.
    """

    def __init__(self, agent: "DesktopAgent", token: dict[str, Any]):
        self.agent = agent
        self.token = token

    @property
    def reason(self) -> str:
        return str(self.token.get("reason") or self.agent.stop.reason or "stopped")

    def _mark(self, reason: str) -> None:
        if not self.token["cancel"].is_set():
            self.token["reason"] = reason or "stopped"
        self.token["cancel"].set()

    def check(self, *, watch_takeover: bool = False) -> bool:
        if self.token["cancel"].is_set():
            return True
        if self.token.get("epoch") != self.agent._epoch:
            self._mark("superseded")
            return True
        if self.agent.stop.check(watch_takeover=watch_takeover):
            self._mark(self.agent.stop.reason or "stopped")
            return True
        return False

    def should_stop(self) -> bool:
        return self.check(watch_takeover=False)

    def request_stop(self, reason: str = "user_stop") -> None:
        self._mark(reason)

    def arm_takeover(self) -> None:
        self.agent.stop.arm_takeover()

    def disarm_takeover(self) -> None:
        self.agent.stop.disarm_takeover()

    def reset(self) -> None:
        # A per-run controller never resets itself; resetting is exclusively
        # the start-of-a-new-run operation on DesktopAgent.stop.
        return None


class DesktopAgent:
    def __init__(self, cfg: dict[str, Any], hooks: RunHooks | None = None):
        self.cfg = cfg
        self.hooks = hooks or RunHooks()
        self.paths = ensure_data_dirs(cfg)
        self.stop = StopController(cfg)
        self.last_run_id = ""
        # Last few user/assistant turns for webui follow-ups ("确认/继续/发给它").
        # Only used for vision prompt context; never written to audit logs.
        self._recent_context = ""
        self._runs_lock = threading.Lock()
        self._epoch = 0
        self._active_runs: list[dict[str, Any]] = []
        self.stop.add_listener(self._on_stop_request)
        # 跨批次防循环：只保存 (时间戳, 批次签名) — 签名是哈希，不含输入原文。
        self._batch_history: list[tuple[float, str]] = []

    def _on_stop_request(self, reason: str) -> None:
        with self._runs_lock:
            for tok in self._active_runs:
                if not tok["cancel"].is_set():
                    tok["reason"] = reason or "stopped"
                tok["cancel"].set()

    def _begin_run(self) -> dict[str, Any]:
        # Only the start of a new run resets the shared stop controller. Stop
        # requests received while a run is waiting for confirmation therefore
        # survive until execution.
        self.stop.reset()
        with self._runs_lock:
            self._epoch += 1
            tok = {"epoch": self._epoch, "cancel": threading.Event(), "reason": ""}
            self._active_runs.append(tok)
            if len(self._active_runs) > 32:
                self._active_runs = self._active_runs[-32:]
            return tok

    # ---- local audit -------------------------------------------------------
    def _audit(self, entry: dict[str, Any]) -> None:
        try:
            rec = {"ts": _now_iso(), "app": "free-rpa-desktop-agent", **entry}
            with open(self.paths["audit"], "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _status(self, text: str, kind: str = "info") -> None:
        if self.hooks.status:
            try:
                self.hooks.status(text, kind)
            except Exception:
                pass

    # ---- local screenshot (primary display) --------------------------------
    def capture_screen(self, run_id: str) -> dict[str, Any]:
        from PIL import ImageGrab
        img = ImageGrab.grab()  # primary display; coordinates match ImageGrab / SendInput physical pixels
        width, height = img.size
        sc = self.cfg.get("screenshot") or {}
        max_edge = int(sc.get("max_edge") or 1280)
        quality = int(sc.get("jpeg_quality") or 82)
        out = img.convert("RGB")
        long_edge = max(out.size)
        if long_edge > max_edge:
            ratio = max_edge / float(long_edge)
            out = out.resize((max(1, int(out.width * ratio)), max(1, int(out.height * ratio))))
        buf = io.BytesIO()
        out.save(buf, format="JPEG", quality=quality, optimize=True)
        jpeg = buf.getvalue()
        sha = hashlib.sha256(jpeg).hexdigest()
        retained_path = ""
        if sc.get("retain"):
            sdir = self.paths["screenshots"]
            sdir.mkdir(parents=True, exist_ok=True)
            p = sdir / f"{run_id}.jpg"
            p.write_bytes(jpeg)
            retained_path = str(p)
            try:
                files = sorted(sdir.glob("*.jpg"), key=lambda x: x.stat().st_mtime, reverse=True)
                for old in files[max(1, int(sc.get("retain_max") or 20)):]:
                    old.unlink(missing_ok=True)
            except Exception:
                pass
        return {
            "jpeg": jpeg, "jpeg_bytes": len(jpeg), "sha256": sha,
            "model_width": out.width, "model_height": out.height,
            "screen_width": width, "screen_height": height,
            "retained_path": retained_path,
        }

    # ---- confirmation ------------------------------------------------------
    def _ask_confirm(self, plan: dict[str, Any], meta: dict[str, Any] | None = None) -> bool:
        payload = {**plan, "model_meta": meta or {}}
        if self.hooks.confirm:
            try:
                return bool(self.hooks.confirm(payload))
            except Exception:
                return False
        return False

    # ---- main entry --------------------------------------------------------
    # ---- reusable-script recording (delegates to script_recorder) ----------
    def record_start(self, name: str = "") -> dict[str, Any]:
        return script_recorder.start_session(self.paths, name)

    def record_stop(self) -> dict[str, Any]:
        return script_recorder.finish_session(self.paths, backend_hint=str(HERE.parent / "src-python"))

    def record_status(self) -> dict[str, Any]:
        return script_recorder.status(self.paths)

    def record_discard(self) -> dict[str, Any]:
        return script_recorder.discard_session(self.paths)

    def run_task(self, goal: str, *, on_update=None, **kwargs: Any) -> dict[str, Any]:
        """Decompose a high-level goal and execute one verified step at a time."""
        from task_runner import TaskRunner
        return TaskRunner(self, on_update=on_update).run(goal, **kwargs)

    def run(self, instruction: str, *, auto_confirm: bool = False, dry_run: bool = False,
            allow_high_risk: bool = False, task_step: bool = False) -> dict[str, Any]:
        instruction = str(instruction or "").strip()
        run_id = _new_run_id()
        self.last_run_id = run_id
        t_start = time.time()
        model_cfg = self.cfg.get("model") or {}
        model_route = str(model_cfg.get("route") or "cloud").lower()
        policy = (
            "cloud vision via existing Free-RPA AI config; screenshot sent only for user-triggered "
            "vision instructions; no background capture; screenshots in-memory unless retain=true"
            if model_route == "cloud" else
            "loopback-only local VLM; screenshots in-memory unless retain=true"
        )
        base = {
            "run_id": run_id, "instruction": instruction, "local_only": bool(self.cfg.get("local_only")),
            "model_route": model_route, "policy": policy,
        }
        self._audit({**base, "phase": "start", "model": {k: model_cfg.get(k) for k in ("route", "provider", "base_url", "model")}})

        if not instruction:
            return {"ok": False, "run_id": run_id, "error_code": "E_EMPTY", "error": "指令为空"}
        if is_stop_command(instruction):
            self._audit({**base, "phase": "result", "route": "stop", "cancelled": True, "stop_reason": "stop_command", "say": "已停止（未执行任何操作）"})
            return {"ok": True, "run_id": run_id, "route": "stop", "cancelled": True, "stop_reason": "stop_command", "say": "已停止（未执行任何操作）", "actions": []}

        # Epoch token for this run. Only this start-of-run path resets the shared
        # stop controller; stop requests during confirm/model wait are preserved.
        run_token = self._begin_run()
        my_epoch = int(run_token["epoch"])
        run_stop = _RunStop(self, run_token)

        # ---- route ----------------------------------------------------------
        fast = route_fast(instruction, self.cfg)
        uia_fast = None
        uia_snap_pre: dict[str, Any] | None = None
        uia_ambiguous: dict[str, Any] | None = None
        if not fast:
            local_name = ""
            try:
                import uia_snapshot
                # 语音浮条（本进程窗口）获得前台时，必须先隐藏浮条再抓 UIA，
                # 否则抓到的是浮条自己的按钮编号，截图却是目标软件（P1：wb-r12）。
                # 先为“点击 X”本地候选抓一次；匹配不上走视觉时复用这张快照。
                local_name = str(uia_snapshot.parse_local_click_text(instruction) or "")
                if local_name:
                    snapshot_error = False
                    try:
                        if self.hooks.before_capture:
                            self.hooks.before_capture()
                            time.sleep(0.16)
                        try:
                            uia_snap_pre = uia_snapshot.capture()
                        finally:
                            if self.hooks.after_capture:
                                self.hooks.after_capture()
                    except Exception as exc:  # noqa: BLE001
                        snapshot_error = True
                        uia_snap_pre = None
                        self._audit({**base, "phase": "local_uia_skip", "reason": "snapshot_exception",
                                     "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
                    if uia_snap_pre is None:
                        if not snapshot_error:
                            self._audit({**base, "phase": "local_uia_skip", "reason": "snapshot_unavailable"})
                    else:
                        diag: dict[str, Any] = {}
                        uia_fast = uia_snapshot.try_local_click(
                            instruction, self.cfg, snapshot=uia_snap_pre, diag=diag)
                        if not uia_fast:
                            reason = str(diag.get("reason") or "unknown")
                            mcount = int(diag.get("count") or 0)
                            skip = {**base, "phase": "local_uia_skip", "reason": reason, "match_count": mcount}
                            if diag.get("error"):
                                skip["error"] = str(diag["error"])[:240]
                            self._audit(skip)
                            if reason == "ambiguous":
                                uia_ambiguous = {"reason": reason, "count": mcount, "name": local_name}
            except Exception as exc:  # noqa: BLE001
                uia_fast = None
                self._audit({**base, "phase": "local_uia_skip", "reason": "exception",
                             "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
        if uia_ambiguous:
            acount = int(uia_ambiguous.get("count") or 2)
            aname = str(uia_ambiguous.get("name") or "")
            err = f"界面上有 {acount} 个同名按钮「{aname}」，无法确定点哪一个。请补充位置或换个说法（已停止，未交给视觉模型猜测，也未执行任何点击）。"
            self._status(err, "error")
            self._audit({**base, "phase": "error", "route": "uia", "error_code": "E_UIA_AMBIGUOUS",
                         "error": err, "match_count": acount, "reason": "ambiguous"})
            return {"ok": False, "run_id": run_id, "route": "uia", "error_code": "E_UIA_AMBIGUOUS",
                    "error": err, "say": "", "actions": [], "cancelled": False, "executed": 0,
                    "audit_file": str(self.paths["audit"])}
        route = "fast" if fast else ("uia" if uia_fast else "vision")
        say = ""
        actions: list[dict[str, Any]] = []
        model_info: dict[str, Any] = {}
        self._status("正在识别指令…" if route == "vision" else ("本地 UIA 元素点击" if route == "uia" else "本地快捷指令"), "info")

        if fast:
            say = fast.get("say", "")
            actions = fast.get("actions") or []
            self._audit({**base, "phase": "plan", "route": "fast", "say": say, "actions": redact_actions_for_audit(actions), "model_called": False, "screenshot_taken": False})
        elif uia_fast:
            say = uia_fast.get("say", "")
            actions = uia_fast.get("actions") or []
            self._audit({**base, "phase": "plan", "route": "uia", "say": say,
                         "actions": redact_actions_for_audit(actions), "model_called": False, "screenshot_taken": False})
        else:
            # Local VLM route: capture primary display, send only to loopback endpoint.
            # UIA 控件摘要（只含 Name/ControlType/AutomationId/patterns；不读值、密码框只标类型）
            # 让模型优先回答 press/settext #编号，而不是凭空猜坐标。
            allow_uia = bool(self.cfg.get("uia_snapshot", True))
            uia_snap = uia_snap_pre if allow_uia else None
            uia_text = ""
            try:
                if self.hooks.before_capture:
                    self.hooks.before_capture()
                    time.sleep(0.16)
                try:
                    # 浮条已隐藏：UIA 摘要与截图必须来自同一个目标窗口时段。
                    if uia_snap is None and allow_uia:
                        try:
                            import uia_snapshot
                            uia_snap = uia_snapshot.capture()
                        except Exception:
                            uia_snap = None
                    shot = self.capture_screen(run_id)
                finally:
                    if self.hooks.after_capture:
                        self.hooks.after_capture()
            except Exception as exc:  # noqa: BLE001
                err = f"本地截图失败：{type(exc).__name__}: {str(exc)[:160]}"
                self._status(err, "error")
                self._audit({**base, "phase": "error", "route": "vision", "error_code": "E_SCREENSHOT", "error": err})
                return {"ok": False, "run_id": run_id, "route": "vision", "error_code": "E_SCREENSHOT", "error": err}
            if uia_snap and uia_snap.get("elements"):
                try:
                    import uia_snapshot
                    uia_text = uia_snapshot.prompt_text(uia_snap)
                except Exception:
                    uia_text = ""
            model_meta: dict[str, Any] = {
                "route": model_route,
                "provider": model_cfg.get("provider") if model_route == "local" else "openai_compatible",
                "model": model_cfg.get("model") if model_route == "local" else "",
                "base_url": model_cfg.get("base_url") if model_route == "local" else "",
                "screenshot_sha256": shot["sha256"], "screenshot_bytes": shot["jpeg_bytes"],
                "screen": [shot["screen_width"], shot["screen_height"]],
                "model_image": [shot["model_width"], shot["model_height"]],
                "screenshot_retained": bool(shot["retained_path"]), "screenshot_path": shot["retained_path"],
                "uia_elements": len((uia_snap or {}).get("elements") or []),
            }
            model_info = model_meta
            self._status(
                "正在云端视觉模型思考…（仅本次截图发送给已配置模型；移动鼠标接管或 Ctrl+Alt+Q 可急停）"
                if model_route == "cloud" else
                "正在本机视觉模型思考…（截图仅在本机回环；Ctrl+Alt+Q 可急停）",
                "thinking",
            )
            result_box: dict[str, Any] = {}

            def _call() -> None:
                try:
                    result_box["resp"] = ask_vision(self.cfg, instruction, shot["jpeg"], shot["screen_width"],
                                                    shot["screen_height"], uia_text=uia_text,
                                                    history_text=getattr(self, "_recent_context", ""))
                except Exception as exc:  # noqa: BLE001
                    result_box["error"] = exc

            run_stop.arm_takeover()
            th = threading.Thread(target=_call, name="vision-model-call", daemon=True)
            th.start()
            cancelled = False
            while th.is_alive():
                if run_stop.check(watch_takeover=True):
                    cancelled = True
                    break
                time.sleep(0.03)
            run_stop.disarm_takeover()
            if not cancelled and run_token["cancel"].is_set():
                cancelled = True
            if cancelled:
                reason = run_stop.reason
                note = {"takeover": "检测到你在模型思考期间接管了鼠标，已取消本次操作（未执行任何动作）。",
                        "hotkey": "检测到急停热键，已取消本次操作（未执行任何动作）。"}.get(reason, "已停止本次操作（未执行任何动作）。")
                self._status(note, "cancelled")
                self._audit({**base, "phase": "result", "route": "vision", "cancelled": True, "stop_reason": reason, "say": note, "actions": [], **model_meta})
                return {"ok": True, "run_id": run_id, "route": "vision", "cancelled": True, "stop_reason": reason, "say": note, "actions": [], "model": model_meta, "audit_file": str(self.paths["audit"])}
            resp = result_box.get("resp")
            if resp is None:
                exc = result_box.get("error")
                if isinstance(exc, LocalOnlyViolation):
                    err, code = str(exc), "E_LOCAL_ONLY"
                elif isinstance(exc, ModelUnavailable):
                    err, code = str(exc), "E_MODEL_UNAVAILABLE"
                elif isinstance(exc, ModelResponseError):
                    err, code = str(exc), "E_MODEL_RESPONSE"
                else:
                    err, code = f"视觉模型调用失败：{type(exc).__name__ if exc else 'unknown'}: {str(exc or '')[:160]}", "E_MODEL"
                self._status(err, "error")
                self._audit({**base, "phase": "error", "route": "vision", "error_code": code, "error": err, **model_meta})
                return {"ok": False, "run_id": run_id, "route": "vision", "error_code": code, "error": err, "model": model_meta, "audit_file": str(self.paths["audit"])}
            model_meta.update({
                "endpoint": resp.endpoint, "provider": resp.provider, "model": resp.model, "route": resp.route,
                "elapsed_ms": resp.elapsed_ms, "prompt_chars": resp.prompt_chars,
            })
            model_info = model_meta
            try:
                say, actions = parse_plan_text(resp.raw_text, self.cfg, snapshot=uia_snap)
            except ActionPlanError as exc:
                err = f"模型计划未通过安全校验，已拒绝执行：{str(exc)[:300]}"
                self._status(err, "error")
                self._audit({**base, "phase": "plan_rejected", "route": "vision", "error_code": "E_PLAN_INVALID", "error": err, "raw_text_len": len(resp.raw_text), "actions": [], **model_meta})
                return {"ok": False, "run_id": run_id, "route": "vision", "error_code": "E_PLAN_INVALID", "error": err, "model": model_meta, "audit_file": str(self.paths["audit"])}
            self._audit({**base, "phase": "plan", "route": "vision", "say": say, "actions": redact_actions_for_audit(actions), "raw_text_len": len(resp.raw_text), **model_meta})

        # 坐标 click：确认之前先用只读 UIA at_point 探测落点控件，把控件名交给
        # safety_gate（WorkBuddy SG-2：否则模型用裸坐标点「删除/支付」可绕过控件名底线）。
        if any(a.get("action") == "click" and not a.get("target_label") for a in actions):
            try:
                from rpa_backend import uia as _uia_probe
                from actions import norm_to_px as _norm_to_px, screen_size as _ss
                w0, h0 = _ss()
                for a in actions:
                    if a.get("action") == "click" and not a.get("target_label"):
                        px0, py0 = _norm_to_px(a["x"], a["y"], (w0, h0))
                        try:
                            r0 = _uia_probe.at_point(px0, py0)
                            info0 = (r0 or {}).get("info") or {}
                            nm0 = str(info0.get("name") or "")[:60]
                            a["target_label"] = f"{info0.get('controlType') or '控件'}「{nm0}」"
                            if info0.get("isPassword"):
                                a["target_is_password"] = True
                        except Exception:
                            a["target_label"] = ""
            except Exception:
                pass

        plan_public = [describe_action(a) for a in actions]
        meta_public = {"route": route, "model_route": model_info.get("route") or ("local-uia" if route == "uia" else model_route),
                       "model": {k: model_info.get(k) for k in ("provider", "model", "elapsed_ms")} if model_info else {},
                       "screen": list(screen_size())}

        if self.hooks.plan:
            try:
                self.hooks.plan({"say": say, "actions": actions, "descriptions": plan_public, **meta_public})
            except Exception:
                pass

        # no executable actions (ask / done / empty)
        if not actions or all(a["action"] in ("ask", "done") for a in actions):
            self._status(say or "完成", "info")
            self._audit({**base, "phase": "result", "route": route, "say": say, "actions": redact_actions_for_audit(actions), "executed": 0, "dry_run": dry_run})
            return {"ok": True, "run_id": run_id, "route": route, "say": say, "actions": actions, "descriptions": plan_public,
                    "dry_run": dry_run, "executed": 0, "cancelled": False, "model": model_info, "audit_file": str(self.paths["audit"])}

        # ---- safety gate (high-risk confirmation + loop guards) --------------
        gate = safety_gate.assess(instruction, actions, self.cfg)
        self._audit({**base, "phase": "gate", **gate.as_dict()})
        batch_sig = ""
        if not dry_run:
            self._batch_history = safety_gate.prune_history(self._batch_history)
            batch_sig = safety_gate.batch_signature(actions)
            # Long-task steps have their own step/retry/timeout/loop guard in
            # TaskRunner.  Distinct subgoals may legitimately scroll/press the
            # same key several times in a row; the per-session cross-batch
            # repeat blocker would false-positive on page 3.  In-batch
            # gate.blocked (same batch immediate repeat) stays active.
            repeated, repeat_msg = (False, "")
            if not task_step:
                repeated, repeat_msg = safety_gate.session_repeat_blocked(self._batch_history, batch_sig, self.cfg)
            if gate.blocked or repeated:
                msg = gate.block_reason if gate.blocked else repeat_msg
                code = "E_REPEAT_LOOP"
                self._status(f"⛔ {msg}", "error")
                self._audit({**base, "phase": "blocked", "error_code": code, "error": msg,
                             "actions": redact_actions_for_audit(actions), **gate.as_dict()})
                return {"ok": False, "run_id": run_id, "route": route, "error_code": code, "error": msg,
                        "say": msg, "actions": actions, "descriptions": plan_public, "dry_run": False,
                        "executed": 0, "cancelled": False, "gate": gate.as_dict(), "model": model_info,
                        "audit_file": str(self.paths["audit"])}

        def _stopped_response(reason: str):
            note = {
                "takeover": "检测到你在模型思考期间接管了鼠标，已取消本次操作（未执行任何动作）。",
                "hotkey": "检测到急停热键，已取消本次操作（未执行任何动作）。",
                "superseded": "已有更新的指令接管，本次操作已取消（未执行任何动作）。",
            }.get(reason, "已停止本次操作（未执行任何动作）。")
            self._status(note, "cancelled")
            self._audit({**base, "phase": "result", "route": route, "cancelled": True, "stop_reason": reason,
                         "say": note, "actions": redact_actions_for_audit(actions), "executed": 0, **gate.as_dict()})
            return {"ok": True, "run_id": run_id, "route": route, "cancelled": True, "stop_reason": reason,
                    "say": note, "actions": actions, "descriptions": plan_public, "dry_run": False,
                    "executed": 0, "gate": gate.as_dict(), "model": model_info,
                    "audit_file": str(self.paths["audit"])}

        # 任何在 gate 之前/期间到达的停止（或更新指令使得 epoch 失效）都在确认前生效。
        if run_stop.check(watch_takeover=False):
            return _stopped_response(run_stop.reason)

        # ---- confirmation ---------------------------------------------------
        ordinary_confirm = (
            (route == "vision" and bool(self.cfg.get("confirm_vision", True)))
            or (route in ("fast", "uia") and not bool(self.cfg.get("auto_execute_fast", True)))
        )
        need_confirm = ((not auto_confirm) and ordinary_confirm) or gate.requires_confirmation
        # auto_confirm 只跳过“普通视觉确认”，绝不跳过高风险确认；自动测试要显式传 allow_high_risk=True。
        if auto_confirm and allow_high_risk:
            need_confirm = False
        permanent_used = False
        if (need_confirm and gate.requires_confirmation
                and safety_gate.permanent_grant_allows(self.cfg, gate.categories)):
            # Independent explicit user opt-in; never changes auto_confirm semantics.
            need_confirm = False
            permanent_used = True
        if dry_run:
            self._audit({**base, "phase": "decision", "route": route, "decision": "dry_run", "actions": redact_actions_for_audit(actions)})
            self._audit({**base, "phase": "result", "route": route, "say": say, "actions": redact_actions_for_audit(actions), "executed": 0, "dry_run": True})
            self._status("预演（dry-run）：未执行动作", "info")
            return {"ok": True, "run_id": run_id, "route": route, "say": say, "actions": actions, "descriptions": plan_public,
                    "dry_run": True, "executed": 0, "cancelled": False, "gate": gate.as_dict(), "model": model_info, "audit_file": str(self.paths["audit"])}
        if need_confirm and not self.hooks.confirm:
            # CLI/无界面：没有确认渠道就必须拒绝，不能当作已批准。
            msg = "高风险动作需要明确确认，但当前没有确认渠道：已拒绝执行（未执行任何动作）" if gate.requires_confirmation else "需要确认但当前没有确认渠道：已拒绝执行（未执行任何动作）"
            self._status(msg, "cancelled")
            self._audit({**base, "phase": "decision", "route": route, "decision": "rejected_no_confirm_channel",
                         "actions": redact_actions_for_audit(actions), **gate.as_dict()})
            return {"ok": False, "run_id": run_id, "route": route, "say": msg, "error_code": "E_CONFIRM_REQUIRED",
                    "error": msg, "actions": actions, "dry_run": False, "executed": 0, "cancelled": True,
                    "stop_reason": "no_confirm_channel", "gate": gate.as_dict(), "model": model_info,
                    "audit_file": str(self.paths["audit"])}
        if need_confirm:
            self._status("等待确认…（Enter 执行 / Esc 取消）", "waiting")
            approved = self._ask_confirm({"say": say, "actions": actions, "descriptions": plan_public,
                                          "gate": gate.as_dict(), **meta_public}, model_info)
            if not approved:
                self._status("已取消（未执行任何动作）", "cancelled")
                self._audit({**base, "phase": "decision", "route": route, "decision": "rejected_by_user", "actions": redact_actions_for_audit(actions), **gate.as_dict()})
                self._audit({**base, "phase": "result", "route": route, "cancelled": True, "stop_reason": "user_rejected", "say": "已取消（未执行任何动作）", "actions": redact_actions_for_audit(actions), "executed": 0, **gate.as_dict()})
                return {"ok": True, "run_id": run_id, "route": route, "say": "已取消（未执行任何动作）", "actions": actions, "dry_run": False, "executed": 0, "cancelled": True, "stop_reason": "user_rejected", "gate": gate.as_dict(), "model": model_info, "audit_file": str(self.paths["audit"])}
            grant_now = safety_gate.permanent_grant_allows(self.cfg, gate.categories)
            if grant_now:
                permanent_used = True
            self._audit({**base, "phase": "decision", "route": route,
                         "decision": "approved_by_permanent_grant" if grant_now else "approved_by_user",
                         "actions": redact_actions_for_audit(actions), **gate.as_dict()})
        else:
            _decision = ("approved_by_permanent_grant" if permanent_used
                         else ("auto_confirm" if auto_confirm else "auto_execute_fast"))
            self._audit({**base, "phase": "decision", "route": route, "decision": _decision,
                         "actions": redact_actions_for_audit(actions)})

        # 确认期间收到急停也绝不能被清除：这里在 execute_actions 之前再按 epoch/令牌复核。
        if run_stop.check(watch_takeover=False):
            return _stopped_response(run_stop.reason)

        # Revocation is immediate: if a grant covered this batch when it was
        # planned/confirmed but has since been revoked, do not use stale cache.
        if permanent_used and not safety_gate.permanent_grant_allows(self.cfg, gate.categories):
            _msg = "永久授权已撤销，本次未执行；请重新下达指令并重新确认。"
            self._status(_msg, "cancelled")
            self._audit({**base, "phase": "result", "route": route, "cancelled": True,
                         "stop_reason": "permanent_grant_revoked", "say": _msg,
                         "actions": redact_actions_for_audit(actions), "executed": 0, **gate.as_dict()})
            return {"ok": True, "run_id": run_id, "route": route, "cancelled": True,
                    "stop_reason": "permanent_grant_revoked", "say": _msg, "actions": actions,
                    "descriptions": plan_public, "dry_run": False, "executed": 0,
                    "gate": gate.as_dict(), "model": model_info,
                    "audit_file": str(self.paths["audit"])}

        # ---- execute --------------------------------------------------------
        recording_active = script_recorder.has_session(self.paths)
        anchors: dict[int, Any] = {}
        anchor_futures: dict[int, Future] = {}

        def _anchor_fetch(i: int, a: dict[str, Any]) -> Any:
            """Best-effort UIA anchor (slow cross-process call; never on action path)."""
            try:
                from rpa_backend import uia as _uia
                name = str(a.get("action") or "")
                if name == "type":
                    return _uia.focused()
                elif name == "click":
                    from actions import norm_to_px, screen_size as _screen_size
                    w0, h0 = _screen_size()
                    px0, py0 = norm_to_px(a["x"], a["y"], (w0, h0))
                    return _uia.at_point(px0, py0)
            except Exception:
                return None
            return None

        def _capture_anchor(i: int, a: dict[str, Any]) -> None:
            """Start async anchor capture; the click/type itself must not wait for UIA."""
            if not recording_active or str(a.get("action") or "") not in ("type", "click"):
                return
            fut: Future = Future()
            anchor_futures[i] = fut
            def _run(idx: int = i, act: dict[str, Any] = a) -> None:
                try:
                    val = _anchor_fetch(idx, act)
                except Exception:
                    val = None
                try:
                    fut.set_result(val)
                except Exception:
                    pass
            th = threading.Thread(target=_run, name="record-anchor", daemon=True)
            th.start()

        try:
            if self.hooks.before_execute:
                self.hooks.before_execute()
                time.sleep(0.14)
            self._status("正在执行…（Ctrl+Alt+Q 可急停）", "executing")
            exec_res = execute_actions(actions, run_stop, tolerance=self.cfg.get("tolerance") or {},
                                       on_before_action=_capture_anchor)
        finally:
            if self.hooks.after_execute:
                try:
                    self.hooks.after_execute()
                except Exception:
                    pass
        # audit results (redact typed text; keep screen coords for local traceability)
        audit_results = []
        for r in exec_res.get("results", []):
            rr = {k: v for k, v in r.items() if k != "action"}
            rr["action"] = redact_actions_for_audit([r.get("action") or {}])[0]
            audit_results.append(rr)
        ok = not exec_res.get("cancelled") and all(r.get("ok") for r in exec_res.get("results", []))
        stop_reason = exec_res.get("stop_reason", "")
        if not dry_run and not task_step and exec_res.get("attempted", 0) > 0 and batch_sig:
            self._batch_history.append((time.time(), batch_sig))
        unresolved_anchor_ids: set[int] = set()
        if recording_active:
            for _i, _fut in anchor_futures.items():
                if not _fut.done():
                    unresolved_anchor_ids.add(_i)
                else:
                    try:
                        anchors[_i] = _fut.result(timeout=0)
                    except Exception:
                        anchors[_i] = None
        rec_info = None
        if recording_active:
            try:
                rec_info = script_recorder.append_run(
                    self.paths, instruction=instruction, route=route, run_id=run_id,
                    actions=actions, exec_res=exec_res, anchors=anchors)
            except Exception as exc:  # noqa: BLE001
                self.warnings_for_record = f"录制追加失败：{type(exc).__name__}: {str(exc)[:120]}"
                rec_info = {"error": self.warnings_for_record}
            if rec_info and rec_info.get("id") and unresolved_anchor_ids:
                step_no = int(rec_info.get("first_step") or 0)
                for r in exec_res.get("results") or []:
                    i = int(r.get("index", 0))
                    a = r.get("action") or (actions[i] if i < len(actions) else {})
                    if not r.get("ok"):
                        continue
                    if str(a.get("action") or "") in ("ask", "done"):
                        continue
                    if i in unresolved_anchor_ids and i in anchor_futures:
                        # Bind the future to the immutable session id.  The
                        # compile thread merges it into the in-memory snapshot
                        # BEFORE compiling (session.json may already be detached).
                        script_recorder.register_anchor_future(str(rec_info["id"]), step_no,
                                                               anchor_futures[i])
                    step_no += 1
        self._audit({**base, "phase": "result", "route": route, "say": say, "actions": redact_actions_for_audit(actions),
                     "results": audit_results, "executed": exec_res.get("executed"), "attempted": exec_res.get("attempted"),
                     "cancelled": bool(exec_res.get("cancelled")), "stop_reason": stop_reason, "ok": ok,
                     "elapsed_ms": int((time.time() - t_start) * 1000)})
        if exec_res.get("cancelled"):
            self._status(f"已停止（{stop_reason or 'stop'}），执行了 {exec_res.get('executed', 0)}/{len(actions)} 个动作", "cancelled")
        elif ok:
            self._status(f"已完成 {len(actions)} 个动作", "ok")
        else:
            self._status("部分动作执行失败，详见输出/审计日志", "error")
        out = {
            "ok": ok, "run_id": run_id, "route": route, "say": say, "actions": actions,
            "descriptions": plan_public, "dry_run": False, "executed": exec_res.get("executed", 0),
            "cancelled": bool(exec_res.get("cancelled")), "stop_reason": stop_reason,
            "execution": exec_res, "model": model_info, "audit_file": str(self.paths["audit"]),
        }
        if rec_info is not None:
            out["script_recording"] = rec_info
        return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _print_result_human(res: dict[str, Any]) -> None:
    if res.get("error"):
        print(f"❌ {res.get('error')}")
        return
    if res.get("cancelled"):
        print(f"⏹ {res.get('say') or '已取消'}（原因：{res.get('stop_reason') or 'stop'}）")
        return
    if res.get("route") == "stop":
        print("⏹ 已停止")
        return
    route = res.get("route")
    model_route = (res.get("model") or {}).get("route") or ""
    if route == "fast":
        print("路线：本地快捷指令（无模型 / 无截图）")
    elif route == "uia":
        print("路线：本地 UIA 元素点击（无模型 / 无截图；元素名前核对）")
    else:
        print(f"路线：视觉模型（{'云端 · 已配置模型；仅本次截图' if model_route == 'cloud' else '仅本地 loopback'}）")
    if res.get("say"):
        print(f"说明：{res['say']}")
    for i, d in enumerate(res.get("descriptions") or []):
        print(f"  {i + 1}. {d}")
    if res.get("dry_run"):
        print("预演模式（dry-run）：未执行任何动作")
        return
    ex = res.get("execution") or {}
    for r in ex.get("results", []):
        mark = "✅" if r.get("ok") else "❌"
        print(f"  {mark} 动作 {r.get('index', 0) + 1}：{r.get('detail', '')}")
    print(f"执行：{res.get('executed', 0)} 个成功；run_id={res.get('run_id')}；审计日志：{res.get('audit_file')}")


_DIAG_FILE = None


def _install_diagnostics(cfg: dict[str, Any]) -> None:
    """Persist unhandled/native crash traces for the windowed exe (stderr is invisible there)."""
    global _DIAG_FILE
    if _DIAG_FILE is not None:
        return
    try:
        base = Path(cfg.get("data_dir") or ".")
        base.mkdir(parents=True, exist_ok=True)
        f = open(base / "voice-diagnostics.log", "a", encoding="utf-8", buffering=1)
        _DIAG_FILE = f
        f.write(f"\n=== start {time.strftime('%Y-%m-%d %H:%M:%S')} pid={os.getpid()} exe={sys.executable} ===\n")
        try:
            import faulthandler
            faulthandler.enable(file=f, all_threads=True)
        except Exception:
            pass

        def _excepthook(exc_type, exc, tb):
            try:
                f.write("UNHANDLED: " + "".join(traceback.format_exception(exc_type, exc, tb)))
                f.flush()
            except Exception:
                pass
            try:
                sys.__excepthook__(exc_type, exc, tb)
            except Exception:
                pass

        def _thread_hook(args):
            try:
                f.write("UNHANDLED THREAD " + str(getattr(args, "thread", "")) + ": " +
                        "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
                f.flush()
            except Exception:
                pass

        sys.excepthook = _excepthook
        try:
            threading.excepthook = _thread_hook
        except Exception:
            pass
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    # Windows 默认控制台代码页常是 cp936；--json 的调用方按 UTF-8 读，
    # 含 emoji 时 cp936 还会直接 UnicodeEncodeError。统一强制 UTF-8 输出。
    for _stream in (sys.stdout, sys.stderr):
        if _stream is not None and hasattr(_stream, "reconfigure"):
            try:
                _stream.reconfigure(encoding="utf-8", errors="backslashreplace")
            except Exception:
                pass
    ap = argparse.ArgumentParser(description="Free-RPA 桌面助手（默认使用 Free-RPA 现有云端 AI 配置；可选仅本地视觉模型）")
    ap.add_argument("instruction", nargs="?", default="", help="文字指令；省略则打开浮窗")
    ap.add_argument("--config", default="", help="配置文件路径（默认 %%APPDATA%%\\free-rpa\\desktop-agent.json）")
    ap.add_argument("--auto-confirm", action="store_true", help="跳过确认（仅测试/明确自动执行时使用；默认视觉动作需确认）")
    ap.add_argument("--allow-high-risk", action="store_true", help="仅自动化测试：与 --auto-confirm 一起显式放行高风险动作（发送/删除/支付/保存/凭据等）")
    ap.add_argument("--dry-run", action="store_true", help="识别/校验计划但不执行动作")
    ap.add_argument("--wav", default="", help="WAV 语音文件 → 按 voice.route 识别（默认本机高精度 AI SenseVoice；可选 sapi/cloud/local）")
    ap.add_argument("--ui", action="store_true", help="打开常驻浮窗（默认 WebView2 现代界面）")
    ap.add_argument("--legacy-ui", action="store_true", help="使用旧的 Tk 浮窗（备用）")
    ap.add_argument("--json", action="store_true", help="仅输出 UTF-8 JSON 结果（供测试/脚本）")
    ap.add_argument("--write-config", action="store_true", help="写入/覆盖默认配置（无密钥；默认模型路线 cloud=使用 Free-RPA 现有 AI 配置）")
    ap.add_argument("--show-config", action="store_true", help="显示当前配置（api_key 打码）")
    ap.add_argument("--record-start", action="store_true", help="开始录制可复用脚本（后续每条已执行指令都会追加）")
    ap.add_argument("--record-name", default="", help="录制脚本名称（配合 --record-start）")
    ap.add_argument("--record-stop", action="store_true", help="结束录制并编译 workflow.json + replay.py")
    ap.add_argument("--record-discard", action="store_true", help="丢弃当前录制会话")
    ap.add_argument("--record-status", action="store_true", help="查看当前录制会话")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config or None)
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.write_config:
        p = save_config(cfg, args.config or None)
        print(f"已写入本地配置：{p}")
        return 0
    if args.show_config:
        print(json.dumps(public_config(cfg), ensure_ascii=False, indent=2))
        return 0

    _install_diagnostics(cfg)

    if args.record_start or args.record_stop or args.record_discard or args.record_status:
        branch_agent = DesktopAgent(cfg)
        if args.record_start:
            rr = branch_agent.record_start(args.record_name)
        elif args.record_stop:
            rr = branch_agent.record_stop()
        elif args.record_discard:
            rr = branch_agent.record_discard()
        else:
            rr = branch_agent.record_status()
        if args.json:
            print(json.dumps(rr, ensure_ascii=False))
        elif args.record_stop and rr.get("ok"):
            print("✅ 已生成可复用脚本：" + str(rr.get("id")))
            print("  workflow: " + str((rr.get("artifacts") or {}).get("workflow")))
            print("  replay:   " + str((rr.get("artifacts") or {}).get("replay")))
            print("  参数: " + ", ".join(p.get("name", "") for p in rr.get("parameters") or []))
            for w in rr.get("warnings") or []:
                print("  ⚠️ " + w)
            for f in rr.get("fragile") or []:
                print(f"  ⚠️ fragile step {f.get('step')}: {f.get('kind')} — {f.get('reason')}")
        elif args.record_stop:
            print("❌ 编译失败：" + str(rr.get("error")))
        else:
            print(json.dumps(rr, ensure_ascii=False, indent=2))
        return 0 if rr.get("ok", True) else 1

    if args.ui or (not args.instruction and not args.wav):
        if args.legacy_ui:
            from ui import run_ui
            return run_ui(cfg)
        from webui import run_web_ui
        return run_web_ui(cfg, config_path=cfg.get("config_path"))

    instruction = args.instruction
    if args.wav:
        try:
            tr = transcribe_wav(cfg, args.wav)
        except (LocalOnlyViolation, VoiceUnavailable, ModelUnavailable) as exc:
            err = str(exc)
            if args.json:
                print(json.dumps({"ok": False, "error_code": "E_VOICE", "error": err}, ensure_ascii=False))
            else:
                print(f"❌ {err}")
            return 1
        instruction = tr["text"]
        vlabel = {"cloud": "云端语音识别", "sapi": "本机离线 SAPI 语音识别",
                  "sensevoice": "本机高精度 AI 语音识别（SenseVoice）"}.get(str(tr.get("route")), "本地语音识别")
        print(f"🎤 {vlabel}（{tr['elapsed_ms']} ms，{tr['endpoint']}）：{instruction}", file=sys.stderr, flush=True)

    hooks = RunHooks()
    if not args.json:
        hooks.status = lambda text, kind="info": print(f"[{kind}] {text}", file=sys.stderr, flush=True)

    def _cli_confirm(payload: dict[str, Any]) -> bool:
        print("\n⚠️ 待确认动作（模型建议，尚未执行）：", file=sys.stderr)
        if payload.get("say"):
            print(f"  说明：{payload['say']}", file=sys.stderr)
        for i, d in enumerate(payload.get("descriptions") or []):
            print(f"  {i + 1}. {d}", file=sys.stderr)
        print("执行这些动作？[y/N] ", end="", file=sys.stderr, flush=True)
        try:
            ans = sys.stdin.readline().strip().lower()
        except Exception:
            ans = ""
        return ans in ("y", "yes", "是", "执行", "确认", "1")

    if not args.dry_run and not args.allow_high_risk:
        hooks.confirm = _cli_confirm
    agent = DesktopAgent(cfg, hooks=hooks)
    res = agent.run(instruction, auto_confirm=args.auto_confirm, dry_run=args.dry_run, allow_high_risk=args.allow_high_risk)
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        _print_result_human(res)
        if res.get("script_recording"):
            print("● 录制中：" + json.dumps(res["script_recording"], ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
