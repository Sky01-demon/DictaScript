"""On-disk recording session for compiling voice/instruction runs into reusable scripts.

A session lives in ``<data_dir>/scripts/session.json`` so it even survives separate
CLI invocations (agent.py --record-start -> several runs -> --record-stop).  Only
successfully executed steps are recorded.  Raw recordings contain typed defaults
and instruction text and therefore stay LOCAL (never included in audit.jsonl).
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any

import scriptgen
from safety_gate import action_signature  # noqa: F401  (kept for callers/tests)


# One process-wide lock serializes every read-modify-write of a recording
# session (append/start/stop/discard).  Tests and CLI may call append_run from
# many threads directly; webui's background work uses the same functions.
_REC_LOCK = threading.RLock()
_STATUS_CACHE: dict[str, dict[str, Any]] = {}
_ANCHOR_COND = threading.Condition(_REC_LOCK)
_PENDING_ANCHORS = 0
_PENDING_ANCHOR_JOBS: dict[str, dict[int, Any]] = {}
_PENDING_TEXT: dict[str, dict[int, str]] = {}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def scripts_dir(paths: dict[str, Any]) -> Path:
    d = paths.get("scripts") if isinstance(paths, dict) else None
    if d is None:
        d = Path(paths["root"]) / "scripts"  # type: ignore[arg-type]
    p = Path(d)
    p.mkdir(parents=True, exist_ok=True)
    return p


def session_path(paths: dict[str, Any]) -> Path:
    return scripts_dir(paths) / "session.json"


def _new_id() -> str:
    return "script-" + time.strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha256(str(time.time_ns()).encode()).hexdigest()[:4]


def read_session(paths: dict[str, Any]) -> dict[str, Any] | None:
    with _REC_LOCK:
        return _read_session_nolock(paths)


def _read_session_nolock(paths: dict[str, Any]) -> dict[str, Any] | None:
    p = session_path(paths)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("steps"), list):
            return data
    except Exception:
        return None
    return None


def _write_session(paths: dict[str, Any], data: dict[str, Any]) -> None:
    data["updatedAt"] = _now()
    p = session_path(paths)
    # Unique temp name: even an accidental unprotected writer can never share
    # a fixed session.tmp name (Windows PermissionError / lost writes).
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    _STATUS_CACHE[_cache_key(paths)] = summarize(data)


def _cache_key(paths: dict[str, Any]) -> str:
    d = paths.get("scripts") if isinstance(paths, dict) else None
    if d is None:
        d = Path(paths["root"]) / "scripts"
    return str(d)


def cached_status(paths: dict[str, Any]) -> dict[str, Any]:
    """In-memory status cache for 150ms UI polling (zero session.json disk reads)."""
    key = _cache_key(paths)
    with _REC_LOCK:
        hit = _STATUS_CACHE.get(key)
        if hit is not None:
            return dict(hit)
    st = status(paths)  # one-time cold read (or external CLI change) -> cached
    with _REC_LOCK:
        _STATUS_CACHE[key] = dict(st)
    return st


def invalidate_cache(paths: dict[str, Any]) -> None:
    with _REC_LOCK:
        _STATUS_CACHE.pop(_cache_key(paths), None)


def has_session(paths: dict[str, Any]) -> bool:
    with _REC_LOCK:
        return session_path(paths).is_file()


def start_session(paths: dict[str, Any], name: str = "") -> dict[str, Any]:
    with _REC_LOCK:
        existing = read_session(paths)
        if existing:
            return {"ok": False, "error": "已有进行中的录制会话；请先 --record-stop 或 --record-discard",
                    "session": summarize(existing)}
        sid = _new_id()
        data = {
            "schema": "free-rpa.voice-recording/1", "id": sid,
            "name": (name or "").strip() or ("语音脚本 " + time.strftime("%m-%d %H:%M")),
            "createdAt": _now(), "updatedAt": _now(), "instructions": [], "steps": [],
            "failures": [], "runs": 0,
        }
        scripts_dir(paths).mkdir(parents=True, exist_ok=True)
        _write_session(paths, data)
        return {"ok": True, "session": summarize(data)}


def discard_session(paths: dict[str, Any]) -> dict[str, Any]:
    with _REC_LOCK:
        p = session_path(paths)
        if p.is_file():
            p.unlink()
            _STATUS_CACHE[_cache_key(paths)] = {"active": False}
            return {"ok": True, "discarded": True}
        _STATUS_CACHE[_cache_key(paths)] = {"active": False}
        return {"ok": True, "discarded": False}


def summarize(data: dict[str, Any] | None) -> dict[str, Any]:
    if not data:
        return {"active": False}
    return {"active": True, "id": data.get("id"), "name": data.get("name"),
            "steps": len(data.get("steps") or []), "runs": data.get("runs", 0),
            "createdAt": data.get("createdAt"), "updatedAt": data.get("updatedAt")}


def status(paths: dict[str, Any]) -> dict[str, Any]:
    with _REC_LOCK:
        return summarize(read_session(paths))


def _anchor_from_action(a: dict[str, Any]) -> dict[str, Any] | None:
    el = a.get("element")
    if not isinstance(el, dict):
        return None
    label = str(a.get("target_label") or "")
    ct = label.split("「", 1)[0] if "「" in label else "元素"
    nm = label.split("「", 1)[1].rstrip("」") if "「" in label else ""
    return {"descriptor": el, "info": {"controlType": ct, "name": nm,
                                       "isPassword": bool(a.get("sensitive"))}}


def _normalize_anchor(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    desc = raw.get("descriptor")
    info_src = raw.get("info") if isinstance(raw.get("info"), dict) else {}
    if not isinstance(desc, dict) and isinstance(raw.get("window"), dict) and isinstance(raw.get("path"), list):
        # Some UIA backends (and test stubs) return the descriptor itself with
        # window/path/info at top level instead of {"descriptor": ..., "info": ...}.
        desc = {"window": raw.get("window"), "path": raw.get("path")}
        if isinstance(raw.get("strict"), bool):
            desc["strict"] = raw["strict"]
    if not isinstance(desc, dict) or not isinstance(desc.get("path"), list) or not desc.get("window"):
        return None
    info = info_src
    keep = {k: info.get(k) for k in ("controlType", "name", "automationId", "className", "patterns", "isPassword", "enabled")}
    return {"descriptor": desc, "info": keep}


def _build_steps(actions: list[dict[str, Any]], exec_res: dict[str, Any],
                 anchors: dict[int, Any], start_index: int,
                 pending_text_out: dict[int, str] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    steps: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    w, h = (exec_res.get("screen") or [0, 0])[:2]
    for r in exec_res.get("results") or []:
        i = int(r.get("index", 0))
        a = r.get("action") or (actions[i] if i < len(actions) else {})
        name = str(a.get("action") or "")
        if not r.get("ok"):
            failures.append({"step": start_index + len(steps), "action": name, "detail": str(r.get("detail") or "")[:200]})
            continue
        if name in ("ask", "done"):
            continue
        if (name in ('app_launch', 'page_export','product_batch','wechat_session','wechat_window','wechat_entry',
                     'browser_tab_close','browser_scroll_end','browser_review') or r.get('independent')
                or (name == 'window_close' and a.get('title') == '微信')):
            # Live foreground identity and per-turn consent cannot be replayed.
            failures.append({'step':start_index+len(steps), 'action':name,
                             'detail':'此动作依赖当次窗口身份或单次确认，不能自动录制。'})
            continue
        n = start_index + len(steps)
        s: dict[str, Any] = {"step": n, "index": n, "action": name, "ok": True}
        if name in ("press", "settext"):
            anchor = _anchor_from_action(a)
            s["anchor"] = anchor
            s["target_label"] = str(a.get("target_label") or "")
            if name == "settext":
                raw_text = str(a.get("text") or "")
                sens = bool(a.get("sensitive")) or bool((((anchor or {}).get("info") or {})).get("isPassword"))
                if anchor is None and not bool(a.get("sensitive")):
                    # Anchor unknown: never write unverified text to disk. The
                    # plaintext stays in memory only and is restored after a
                    # background anchor confirms this is NOT a password box.
                    s["sensitive"] = True
                    s["text"] = ""
                    if pending_text_out is not None:
                        pending_text_out[int(s["step"])] = raw_text
                else:
                    s["sensitive"] = sens
                    s["text"] = "" if sens else raw_text
        elif name == "type":
            raw_text = str(a.get("text") or "")
            aw = _normalize_anchor(anchors.get(i))
            sens = bool(a.get("sensitive")) or bool((((aw or {}).get("info") or {})).get("isPassword"))
            if aw is None and not bool(a.get("sensitive")):
                s["sensitive"] = True
                s["text"] = ""
                if pending_text_out is not None:
                    pending_text_out[int(s["step"])] = raw_text
            else:
                s["text"] = "" if sens else raw_text
                if sens:
                    s["sensitive"] = True
            if aw:
                s["anchor"] = aw
        elif name == "click":
            anchor = _normalize_anchor(anchors.get(i))
            if anchor:
                s["anchor"] = anchor
            s["x"] = a.get("x"); s["y"] = a.get("y")
            s["button"] = str(a.get("button") or "left")
            s["clicks"] = int(a.get("clicks") or 1)
            s["screen"] = [w, h]
            if r.get("screen_x") is not None and r.get("screen_y") is not None:
                s["px"] = int(r["screen_x"]); s["py"] = int(r["screen_y"])
            elif w and h and a.get("x") is not None:
                s["px"] = int(round(float(a["x"]) / 1000.0 * max(0, w - 1)))
                s["py"] = int(round(float(a["y"]) / 1000.0 * max(0, h - 1)))
        elif name == "move":
            s["px"] = r.get("screen_x"); s["py"] = r.get("screen_y")
            s["x"] = a.get("x"); s["y"] = a.get("y")
        elif name == "drag":
            s["x"] = a.get("x"); s["y"] = a.get("y")
            s["x2"] = a.get("x2"); s["y2"] = a.get("y2")
            s["button"] = str(a.get("button") or "left")
            s["duration"] = int(a.get("duration") or a.get("duration_ms") or 500)
            s["hold_ms"] = int(a.get("hold_ms") if a.get("hold_ms") is not None else 80)
            s["screen"] = [w, h]
            if r.get("screen_x") is not None and r.get("screen_y") is not None:
                s["px"] = int(r["screen_x"]); s["py"] = int(r["screen_y"])
            elif w and h and a.get("x") is not None:
                s["px"] = int(round(float(a["x"]) / 1000.0 * max(0, w - 1)))
                s["py"] = int(round(float(a["y"]) / 1000.0 * max(0, h - 1)))
            if r.get("to_screen_x") is not None and r.get("to_screen_y") is not None:
                s["to_px"] = int(r["to_screen_x"]); s["to_py"] = int(r["to_screen_y"])
            elif w and h and a.get("x2") is not None:
                s["to_px"] = int(round(float(a["x2"]) / 1000.0 * max(0, w - 1)))
                s["to_py"] = int(round(float(a["y2"]) / 1000.0 * max(0, h - 1)))
            if isinstance(a.get("points"), list) and a["points"]:
                if w and h:
                    s["points_px"] = [
                        [int(round(float(p[0]) / 1000.0 * max(0, w - 1))),
                         int(round(float(p[1]) / 1000.0 * max(0, h - 1)))]
                        for p in a["points"]
                    ]
                else:
                    s["points"] = a["points"]
            anchor = _normalize_anchor(anchors.get(i))
            if anchor:
                s["anchor"] = anchor
        elif name in ("hotkey", "key"):
            s["keys"] = str(a.get("keys") or "")
        elif name == "wait":
            s["ms"] = int(a.get("ms") or 0)
        elif name == "scroll":
            s["direction"] = str(a.get("direction") or "down")
            s["amount"] = int(a.get("amount") or 3)
            if a.get("x") is not None and w and h:
                s["px"] = int(round(float(a["x"]) / 1000.0 * max(0, w - 1)))
                s["py"] = int(round(float(a["y"]) / 1000.0 * max(0, h - 1)))
        elif name == "draw":
            # r23 RE/SD: screen annotation is pure display, replayable and
            # zero-model. Preserve its declarative parameters (no anchors).
            for _k in ("kind", "x", "y", "size", "color", "width", "text",
                       "points", "duration_ms", "smooth"):
                if _k in a:
                    s[_k] = a[_k]
        elif name == "open":
            s["app"] = str(a.get("app") or "")
            from actions import OPEN_APPS
            s["exe"] = OPEN_APPS.get(s["app"], s["app"])
            if isinstance(r.get("window"), dict):
                s["window"] = r["window"]
        else:
            # unknown / non-replayable action: keep a marker so the compiler reports it honestly
            s["raw_action"] = name
        steps.append(s)
    return steps, failures


def append_run(paths: dict[str, Any], *, instruction: str, route: str, run_id: str,
               actions: list[dict[str, Any]], exec_res: dict[str, Any],
               anchors: dict[int, Any] | None = None) -> dict[str, Any] | None:
    """Append successfully executed steps of a run to the active recording session (if any)."""
    with _REC_LOCK:
        sess = read_session(paths)
        if not sess:
            return None
        start_step = len(sess.get("steps") or [])
        pending_text: dict[int, str] = {}
        steps, failures = _build_steps(actions, exec_res, anchors or {}, start_step, pending_text)
        sess["steps"] = list(sess.get("steps") or []) + steps
        sess["failures"] = list(sess.get("failures") or []) + failures
        sess["instructions"] = list(sess.get("instructions") or []) + [{
            "text": instruction, "route": route, "run_id": run_id, "at": _now(),
            "recorded_steps": len(steps),
        }]
        sess["runs"] = int(sess.get("runs") or 0) + 1
        _write_session(paths, sess)
        if pending_text:
            _PENDING_TEXT.setdefault(str(sess["id"]), {}).update(pending_text)
        return {"id": sess["id"], "recorded_steps": len(steps), "total_steps": len(sess["steps"]),
                "failures": len(failures), "first_step": start_step}


def _step_is_sensitive(step: dict[str, Any]) -> bool:
    if step.get("sensitive"):
        return True
    return bool(((step.get("anchor") or {}).get("info") or {}).get("isPassword"))


def redact_session(sess: dict[str, Any] | None) -> dict[str, Any] | None:
    """Defensive copy: no sensitive typed value can survive to disks/artifacts."""
    if not isinstance(sess, dict):
        return sess
    out = deepcopy(sess)
    for s in out.get("steps") or []:
        if isinstance(s, dict) and s.get("action") in ("type", "settext") and _step_is_sensitive(s):
            s["text"] = ""
    return out


def begin_anchor_job() -> None:
    global _PENDING_ANCHORS
    with _ANCHOR_COND:
        _PENDING_ANCHORS += 1


def end_anchor_job() -> None:
    global _PENDING_ANCHORS
    with _ANCHOR_COND:
        _PENDING_ANCHORS = max(0, _PENDING_ANCHORS - 1)
        _ANCHOR_COND.notify_all()


def wait_anchor_jobs(timeout: float = 1.5) -> bool:
    """Give best-effort async UIA anchor capture a bounded grace before snapshot."""
    deadline = time.time() + max(0.0, float(timeout))
    with _ANCHOR_COND:
        while _PENDING_ANCHORS > 0 and time.time() < deadline:
            _ANCHOR_COND.wait(max(0.01, deadline - time.time()))
        return _PENDING_ANCHORS == 0


def update_step_anchor(paths: dict[str, Any], session_id: str, step_no: int,
                       raw_anchor: Any) -> bool:
    """Best-effort async anchor enrichment for an already-recorded executed step."""
    aw = _normalize_anchor(raw_anchor)
    if not aw:
        return False
    with _REC_LOCK:
        sess = read_session(paths)
        if not sess or str(sess.get("id") or "") != str(session_id):
            return False
        steps = sess.get("steps") or []
        if step_no < 0 or step_no >= len(steps):
            return False
        s = steps[step_no]
        if not isinstance(s, dict) or s.get("anchor"):
            return False
        if s.get("action") in ("type", "settext") and (aw.get("info") or {}).get("isPassword"):
            s["sensitive"] = True
            s["text"] = ""
        s["anchor"] = aw
        _write_session(paths, sess)
        return True


def register_anchor_future(session_id: str, step_no: int, future: Any) -> None:
    """Tie an in-flight anchor capture to its recording session snapshot."""
    with _REC_LOCK:
        _PENDING_ANCHOR_JOBS.setdefault(str(session_id), {})[int(step_no)] = future


def _merge_pending_anchors(session_id: str, sess: dict[str, Any], timeout: float = 3.0) -> None:
    """Wait (bounded, outside the session lock) for this session's anchor futures and merge."""
    sid = str(session_id)
    with _REC_LOCK:
        jobs = dict(_PENDING_ANCHOR_JOBS.pop(sid, {}) or {})
        pending = dict(_PENDING_TEXT.pop(sid, {}) or {})
    deadline = time.time() + max(0.0, float(timeout))
    steps = sess.get("steps") or []
    for step_no, fut in jobs.items():
        try:
            rem = max(0.0, deadline - time.time())
            val = fut.result(timeout=rem) if hasattr(fut, "result") else fut()
        except Exception:
            val = None
        if val is None:
            continue
        aw = _normalize_anchor(val)
        if not aw:
            continue
        try:
            sn = int(step_no)
        except Exception:
            continue
        if sn < 0 or sn >= len(steps) or not isinstance(steps[sn], dict):
            continue
        s = steps[sn]
        s["anchor"] = aw
        if s.get("action") in ("type", "settext"):
            info = aw.get("info") or {}
            if "isPassword" in info and not bool(info.get("isPassword")):
                s["sensitive"] = False
                if sn in pending:
                    s["text"] = pending[sn]
            else:
                # Fail-safe: unknown password status never restores plaintext.
                s["sensitive"] = True
                s["text"] = ""


def take_session(paths: dict[str, Any]) -> dict[str, Any] | None:
    """Atomically detach the active session (future appends go to no old session)."""
    with _REC_LOCK:
        sess = read_session(paths)
        if not sess:
            _STATUS_CACHE[_cache_key(paths)] = {"active": False}
            return None
        try:
            session_path(paths).unlink()
        except FileNotFoundError:
            pass
        _STATUS_CACHE[_cache_key(paths)] = {"active": False}
        return redact_session(sess)


def finish_session(paths: dict[str, Any], *, backend_hint: str = "") -> dict[str, Any]:
    sess = take_session(paths)
    if not sess:
        return {"ok": False, "error": "没有进行中的录制会话"}
    return finish_taken(paths, sess, backend_hint=backend_hint)


def finish_taken(paths: dict[str, Any], sess: dict[str, Any], *, backend_hint: str = "") -> dict[str, Any]:
    """Compile an already-detached session snapshot (no active-session lock held)."""
    sess = redact_session(sess) or sess
    sid = str(sess.get("id") or _new_id())
    _merge_pending_anchors(sid, sess, timeout=3.0)
    sess = redact_session(sess) or sess
    outdir = scripts_dir(paths) / sid
    try:
        out = scriptgen.compile_recording(sess, outdir, backend_hint=backend_hint,
                                          title=str(sess.get("name") or ""))
    except Exception as exc:  # CompileError or unexpected compilation failure
        # Stopping must always leave the active-recording slot, even when no
        # script could be produced (e.g. 0 steps).  Otherwise the UI stays in
        # "录制中" forever and every further click repeats the same error.
        err = str(exc) if isinstance(exc, scriptgen.CompileError) else f"{type(exc).__name__}: {exc}"
        archived = ""
        try:
            failed_dir = scripts_dir(paths) / "failed"
            failed_dir.mkdir(parents=True, exist_ok=True)
            failed_path = failed_dir / f"{sid}.json"
            failed = dict(sess)
            failed["failedAt"] = _now()
            failed["error"] = err[:500]
            failed_path.write_text(json.dumps(failed, ensure_ascii=False, indent=2), encoding="utf-8")
            archived = str(failed_path)
        except Exception:
            archived = ""
        return {"ok": False, "error": err + "（本次录制未生成脚本，已结束录制；可重新点击录制脚本）",
                "id": sid, "dir": str(outdir), "failed_archive": archived, "recording_ended": True}
    # index for UI / CLI list
    try:
        with open(scripts_dir(paths) / "index.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": sid, "name": sess.get("name"), "compiledAt": _now(),
                                "dir": str(outdir), "steps": out.get("counts", {}).get("py_steps", 0),
                                "parameters": [p["name"] for p in out.get("parameters", [])],
                                "fragile": len(out.get("fragile", []))}, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return out
