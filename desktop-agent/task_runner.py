# -*- coding: utf-8 -*-
"""r21 long-task runner: explicit step list + per-step perceive/plan/gate/execute/verify.

One step = one normal DesktopAgent.run() call on the current screenshot.  The
next step is planned only after the previous one has really executed, so no
long blind coordinate chain is ever queued.  Plans and progress are persisted
to ``<data_dir>/tasks/<task_id>.json`` and mirrored to the local audit stream.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import model_client

TASK_SCHEMA = "free-rpa.long-task/1"
DEFAULT_MAX_STEPS = 12
DEFAULT_MAX_RETRIES = 2
DEFAULT_MAX_SECONDS = 600.0
HARD_MAX_STEPS = 20


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


class TaskRunner:
    def __init__(self, agent: Any, on_update: Callable[[dict[str, Any]], None] | None = None):
        self.agent = agent
        self.cfg = agent.cfg
        self.paths = agent.paths
        self.on_update = on_update
        self.cancelled = False
        self.stop_reason = ""
        self._lock = threading.RLock()
        self._listener = self._on_stop
        try:
            agent.stop.add_listener(self._listener)
        except Exception:
            pass

    def _on_stop(self, reason: str) -> None:
        with self._lock:
            self.cancelled = True
            self.stop_reason = str(reason or "stopped")

    def _dir(self) -> Path:
        d = Path(self.paths.get("root") or Path(self.paths.get("audit") or ".").parent) / "tasks"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _save(self, task: dict[str, Any]) -> str:
        p = self._dir() / (str(task.get("id") or "task") + ".json")
        task["file"] = str(p)
        last: Exception | None = None
        for attempt in range(5):
            tmp = p.with_name(
                f"{p.stem}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.{uuid.uuid4().hex[:4]}.json.tmp"
            )
            try:
                tmp.write_text(json.dumps(task, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(p)
                last = None
                break
            except Exception as exc:  # noqa: BLE001
                last = exc
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
                if attempt < 4:
                    time.sleep(0.04 * (attempt + 1))
        if last is not None:
            # Progress file persistence is best-effort; it must never kill a user's task.
            task["persist_warning"] = f"{type(last).__name__}: {str(last)[:160]}"
            try:
                self._audit(task, phase="task_save_warning", error=task["persist_warning"])
            except Exception:
                pass
        try:
            if self.on_update:
                self.on_update(json.loads(json.dumps(task, ensure_ascii=False)))
        except Exception:
            pass
        return str(p)

    def _skip_remaining(self, task: dict[str, Any], after_index: int, detail: str) -> None:
        for later in task["steps"][after_index + 1:]:
            if later.get("status") in ("pending", "running"):
                later["status"] = "skipped"
                later["detail"] = detail

    def _audit(self, task: dict[str, Any], **entry: Any) -> None:
        try:
            self.agent._audit({"task_id": task.get("id"), "goal": task.get("goal"), **entry})
        except Exception:
            pass

    def _check_stop(self, task: dict[str, Any], status: str = "cancelled") -> bool:
        with self._lock:
            if self.cancelled:
                task["status"] = status
                task["reason"] = self.stop_reason or task.get("reason") or "stopped"
                task["finishedAt"] = _now()
                self._audit(task, phase="task_done", status=status,
                            executed=int(task.get("executed") or 0),
                            stop_reason=task["reason"])
                self._save(task)
                return True
        return False

    def _cfg_limit(self, key: str, default: Any) -> Any:
        try:
            t = self.cfg.get("task") if isinstance(self.cfg.get("task"), dict) else {}
            v = t.get(key)
            return default if v is None else v
        except Exception:
            return default

    def run(self, goal: str, *, max_steps: int | None = None,
            max_retries: int | None = None) -> dict[str, Any]:
        goal = str(goal or "").strip()
        if not goal:
            return {"ok": False, "route": "task", "error_code": "E_EMPTY", "error": "长任务目标为空"}
        with self._lock:
            self.cancelled = False
            self.stop_reason = ""
        try:
            max_steps = int(max_steps if max_steps is not None
                            else self._cfg_limit("max_steps", DEFAULT_MAX_STEPS))
            max_retries = int(max_retries if max_retries is not None
                              else self._cfg_limit("max_retries", DEFAULT_MAX_RETRIES))
        except Exception:
            max_steps, max_retries = DEFAULT_MAX_STEPS, DEFAULT_MAX_RETRIES
        max_steps = max(1, min(HARD_MAX_STEPS, max_steps))
        max_retries = max(0, min(5, max_retries))
        try:
            max_seconds = float(self._cfg_limit("max_seconds", DEFAULT_MAX_SECONDS))
        except Exception:
            max_seconds = DEFAULT_MAX_SECONDS
        tid = "TASK-" + time.strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha1(
            (goal + str(time.time_ns())).encode("utf-8")).hexdigest()[:4]
        task: dict[str, Any] = {
            "schema": TASK_SCHEMA, "id": tid, "goal": goal, "status": "planning",
            "createdAt": _now(), "startedAt": time.time(),
            "max_steps": max_steps, "max_retries": max_retries, "max_seconds": max_seconds,
            "steps": [], "current": -1, "executed": 0, "error": "",
        }
        self._save(task)
        try:
            plan = model_client.plan_task_steps(self.cfg, goal, max_steps)
            raw_steps = list(plan.get("steps") or [])[:max_steps]
        except Exception as exc:  # noqa: BLE001
            msg = f"任务拆解失败：{type(exc).__name__}: {str(exc)[:260]}"
            task["status"] = "failed"
            task["error"] = msg
            task["finishedAt"] = _now()
            self._audit(task, phase="task_plan", status="failed", error=msg)
            self._save(task)
            return {"ok": False, "route": "task", "task_id": tid, "error_code": "E_TASK_PLAN",
                    "error": msg, "say": msg, "actions": [], "executed": 0,
                    "cancelled": False, "task": task, "task_file": task.get("file")}
        if not raw_steps:
            msg = "模型没有给出可执行的子步骤"
            task["status"] = "failed"; task["error"] = msg; task["finishedAt"] = _now()
            self._audit(task, phase="task_plan", status="failed", error=msg)
            self._save(task)
            return {"ok": False, "route": "task", "task_id": tid, "error_code": "E_TASK_PLAN",
                    "error": msg, "say": msg, "actions": [], "executed": 0,
                    "cancelled": False, "task": task, "task_file": task.get("file")}
        for i, st in enumerate(raw_steps):
            task["steps"].append({"index": i, "title": str(st.get("title") or ""),
                                  "success": str(st.get("success") or ""), "status": "pending",
                                  "attempts": 0, "executed": 0, "detail": "", "verified": False})
        task["status"] = "running"
        self._save(task)
        self._audit(task, phase="task_plan", status="planned",
                    steps=[{"index": s["index"], "title": s["title"], "success": s["success"]}
                           for s in task["steps"]])
        deadline = time.monotonic() + max_seconds
        try:
            return self._run_loop(task, goal, max_retries, deadline)
        except Exception as exc:  # noqa: BLE001
            task["status"] = "failed"
            task["error"] = f"长任务执行异常：{type(exc).__name__}: {str(exc)[:260]}"
            task["finishedAt"] = _now()
            for s in task.get("steps") or []:
                if s.get("status") == "running":
                    s["status"] = "failed"; s["detail"] = ("任务异常中止：" + str(exc)[:140])
                elif s.get("status") == "pending":
                    s["status"] = "skipped"; s["detail"] = "任务异常中止，未执行"
            self._audit(task, phase="task_step", status="failed", error=task["error"])
            self._audit(task, phase="task_done", status="failed", executed=int(task.get("executed") or 0),
                        error=task["error"])
            try:
                self._save(task)
            except Exception:
                pass
            return self._return(task, cancelled=False)

    def _run_loop(self, task: dict[str, Any], goal: str, max_retries: int, deadline: float) -> dict[str, Any]:
        all_ok = True
        last_sig = ""
        repeat_sig = 0
        for i, step in enumerate(task["steps"]):
            if time.monotonic() > deadline:
                step["status"] = "skipped"; step["detail"] = "超过总运行时间上限"
                task["status"] = "failed"; task["reason"] = "timeout"; task["error"] = "超过总运行时间上限"
                all_ok = False
                self._audit(task, phase="task_step", step=i, status="skipped", reason="timeout")
                self._skip_remaining(task, i, "任务已超时，未执行")
                break
            if self._check_stop(task):
                self._skip_remaining(task, i - 1, "任务已取消，未执行")
                self._save(task)
                return self._return(task, cancelled=True)
            step["status"] = "running"; task["current"] = i; task["executed"] = int(task.get("executed") or 0)
            self._save(task)
            self._audit(task, phase="task_step", step=i, status="running", title=step["title"],
                        success=step["success"])
            step_ok = False
            last_detail = ""
            for attempt in range(max_retries + 1):
                if self._check_stop(task):
                    self._skip_remaining(task, i - 1, "任务已取消，未执行")
                    self._save(task)
                    return self._return(task, cancelled=True)
                step["attempts"] = attempt + 1
                retry_note = "" if attempt == 0 else "上一次未验证通过，请换一种可行做法，只完成当前这一小步。"
                instr = (
                    f"【长任务 {i + 1}/{len(task['steps'])}】总目标：{goal}\n"
                    f"当前子步骤：{step['title']}\n完成标志：{step['success'] or step['title']}\n"
                    f"{retry_note}只做当前子步骤，不要提前执行后续步骤；完成后立即停止操作。"
                )
                try:
                    res = self.agent.run(instr, auto_confirm=False, dry_run=False, task_step=True)
                except Exception as exc:  # noqa: BLE001
                    res = {"ok": False, "error_code": "E_TASK_STEP", "error": f"{type(exc).__name__}: {exc}"}
                if res.get("cancelled") or self.cancelled:
                    step["status"] = "cancelled"
                    step["detail"] = str(res.get("say") or res.get("stop_reason") or res.get("error") or "stopped")[:200]
                    task["status"] = "cancelled"; task["reason"] = str(res.get("stop_reason") or self.stop_reason or "stopped")
                    task["finishedAt"] = _now()
                    self._audit(task, phase="task_step", step=i, status="cancelled",
                                executed=int(res.get("executed") or 0), stop_reason=task["reason"])
                    self._audit(task, phase="task_done", status="cancelled",
                                executed=int(task.get("executed") or 0), stop_reason=task["reason"])
                    self._skip_remaining(task, i, "任务已取消，未执行")
                    self._save(task)
                    return self._return(task, cancelled=True)
                ex = int(res.get("executed") or 0)
                step["executed"] = int(step.get("executed") or 0) + ex
                task["executed"] = int(task.get("executed") or 0) + ex
                last_detail = str(res.get("say") or res.get("error") or "")[:240]
                step["detail"] = last_detail
                # Verification = actual execution receipts (executed > 0 and ok), NOT the model's claim.
                _exec_rows = (res.get("execution") or {}).get("results") or []
                _real_ok = any(
                    bool(r.get("ok")) and str((r.get("action") or {}).get("action") or "") not in ("ask", "done")
                    for r in _exec_rows
                )
                if bool(res.get("ok")) and ex > 0 and _real_ok:
                    step_ok = True
                    step["verified"] = True
                    break
                # no-progress guard: repeated identical action batches
                sig = hashlib.sha1(json.dumps(res.get("actions") or [], ensure_ascii=False,
                                              sort_keys=True).encode("utf-8")).hexdigest()
                if sig and sig == last_sig:
                    repeat_sig += 1
                elif sig:
                    last_sig, repeat_sig = sig, 1
                self._audit(task, phase="task_step", step=i, status="retry",
                            attempt=attempt + 1, executed=ex, detail=last_detail)
                if repeat_sig >= 2:
                    step["detail"] = (last_detail + "（相同动作重复，已停止重试）")[:300]
                    break
                if attempt >= max_retries:
                    break
                time.sleep(0.15)
            if step_ok:
                step["status"] = "done"
                self._audit(task, phase="task_step", step=i, status="done", executed=step.get("executed"),
                            attempts=step.get("attempts"), verified=True)
                self._save(task)
                continue
            step["status"] = "failed"
            if not step.get("detail"):
                step["detail"] = "未执行任何动作或未通过执行验证"
            task["status"] = "failed"; task["error"] = f"第 {i + 1} 步未完成：{step['detail']}"
            self._audit(task, phase="task_step", step=i, status="failed", detail=step["detail"],
                        attempts=step.get("attempts"), verified=False)
            all_ok = False
            # Mark remaining steps explicitly, never leave them ambiguous.
            for later in task["steps"][i + 1:]:
                later["status"] = "skipped"
                later["detail"] = "前一步未完成，任务已停止"
            break
        if all_ok and all(s.get("status") == "done" for s in task["steps"]):
            task["status"] = "done"; task["error"] = ""
            task["finishedAt"] = _now()
            task["say"] = f"长任务完成：{len(task['steps'])} 步；共执行 {task.get('executed', 0)} 个动作"
        elif task.get("status") == "running":
            task["status"] = "failed"
            task["finishedAt"] = _now()
        self._audit(task, phase="task_done", status=task.get("status"),
                    executed=int(task.get("executed") or 0), error=task.get("error") or "")
        self._save(task)
        return self._return(task, cancelled=False)

    def _return(self, task: dict[str, Any], *, cancelled: bool) -> dict[str, Any]:
        ok = task.get("status") == "done"
        say = str(task.get("say") or (("长任务已停止：" + str(task.get("reason") or "已取消"))
                                      if cancelled else
                                      (task.get("error") or f"长任务{task.get('status')}")))[:500]
        return {"ok": ok, "route": "task", "task_id": task.get("id"), "task": task,
                "task_file": task.get("file"), "say": say, "actions": [],
                "executed": int(task.get("executed") or 0), "cancelled": bool(cancelled),
                "stop_reason": str(task.get("reason") or "") if cancelled else "",
                "error": "" if ok else ("" if cancelled else str(task.get("error") or say))[:400],
                "error_code": "" if ok or cancelled else "E_TASK_FAILED",
                "audit_file": str(self.agent.paths.get("audit") or "")}
