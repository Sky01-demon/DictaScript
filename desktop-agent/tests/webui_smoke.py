#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""In-process functional smoke test for the WebView2 floating bar.

Drives the real WebView2 page (through window.evaluate_js and its local
window.__agentTest hooks) against a loopback mock VLM + a real Tk target window:

  * page <-> Python bridge handshake (ready) and the whitelisted JS API
  * settings view opens/closes and survives the dynamic resize round trip
  * fast command sent from the UI executes without any model call
  * vision plan shows the confirmation panel; approve -> real click lands
  * reject -> no click; audit records both decisions
  * no screenshot base64 in audit / no screenshot persisted

Run with the project venv:
  <repo>\\src-python\\.venv\\Scripts\\python.exe <repo>\\desktop-agent\\tests\\webui_smoke.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = ROOT.parent
for p in (str(ROOT), str(REPO / "src-python")):
    if p not in sys.path:
        sys.path.insert(0, p)

import config  # noqa: E402
from mock_local_vlm import MockServer  # noqa: E402
from rpa_backend import windows as backend_windows  # type: ignore  # noqa: E402
from webui import run_web_ui  # noqa: E402

TMP = Path(tempfile.gettempdir()) / f"dictascript-webui-smoke-{time.strftime('%Y%m%d-%H%M%S')}"
TMP.mkdir(parents=True, exist_ok=True)
DATA = TMP / "data"
CFG = TMP / "webui-config.json"
INFO = TMP / "target-info.json"
CLICKED = TMP / "clicked.txt"
STOPFILE = TMP / "stop.txt"
fails: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("PASS " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def clicked() -> int:
    try:
        return int(CLICKED.read_text(encoding="utf-8").strip() or "0")
    except Exception:
        return 0


def js_state(window) -> dict:
    """Read the page's local test state (JSON string round-trip avoids pywebview quirks)."""
    try:
        raw = window.evaluate_js("JSON.stringify(window.__agentTest.state())")
        if isinstance(raw, str) and raw:
            return json.loads(raw)
        if isinstance(raw, dict):
            return raw
    except Exception:
        pass
    return {}


def wait_state(window, predicate, timeout: float = 25.0) -> dict:
    end = time.time() + timeout
    last: dict = {}
    while time.time() < end:
        st = js_state(window)
        if st:
            last = st
            try:
                if predicate(st):
                    return st
            except Exception:
                pass
        time.sleep(0.15)
    return last


def main() -> int:
    srv = MockServer(port=0).start()
    target = None
    controller_done = threading.Event()
    try:
        cfg0 = config.default_config()
        cfg0["model"] = {"route": "local", "provider": "openai_compatible", "base_url": srv.url + "/v1",
                         "model": "mock-vlm", "timeout_sec": 20}
        cfg0["confirm_vision"] = True
        cfg0["auto_execute_fast"] = True
        cfg0["data_dir"] = str(DATA)
        # Voice smoke: use the loopback mock ASR (no real cloud call in the unit-style smoke).
        cfg0["voice"].update({"enabled": True, "route": "local", "base_url": srv.url,
                              "model": "mock-whisper", "timeout_sec": 10, "max_record_seconds": 20})
        config.save_config(cfg0, CFG)

        target = subprocess.Popen(
            [sys.executable, str(HERE / "target_window.py"), str(INFO), str(CLICKED), "--stop-file", str(STOPFILE)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for _ in range(100):
            if INFO.is_file() and INFO.stat().st_size > 10:
                break
            time.sleep(0.1)
        info = json.loads(INFO.read_text(encoding="utf-8"))

        sw, sh = info["screen"]
        cx, cy = info["button_center"]
        nx = int(round(cx / max(1, sw - 1) * 1000))
        ny = int(round(cy / max(1, sh - 1) * 1000))
        plan = {"say": "点击【点我】按钮", "actions": [{"action": "click", "x": nx, "y": ny,
                                                       "button": "left", "clicks": 1}]}

        def controller(api, window) -> None:
            try:
                end = time.time() + 45
                ready_st: dict = {}
                while time.time() < end:
                    st = js_state(window)
                    # readySent flips true just before the ready() API returns and S is applied,
                    # so also wait for the first state snapshot (model non-null).
                    if st.get("ready") and st.get("model"):
                        ready_st = st
                        break
                    time.sleep(0.25)
                check(bool(ready_st.get("ready")), "webui: page loaded and ready handshake succeeded")
                if not ready_st.get("ready"):
                    return
                model_st = ready_st.get("model") or {}
                check(model_st.get("route") == "local",
                      f"webui: state model route is local ({model_st.get('route')})")
                check(model_st.get("model") == "mock-vlm",
                      "webui: state shows the configured model")
                check(ready_st.get("phase") == "idle", f"webui: initial phase idle ({ready_st.get('phase')})")
                check(ready_st.get("voice_enabled") is True, "webui: voice input is enabled")
                check(ready_st.get("voice_route") == "local", f"webui: voice route is local in this smoke ({ready_st.get('voice_route')})")

                # local API whitelist: dir() excludes the window/agent internals
                exposed = set(dir(api))
                check("window" not in exposed and "agent" not in exposed and "cfg" not in exposed,
                      "webui: JS API whitelist hides window/agent/cfg internals")
                check({"submit", "confirm", "stop", "get_state", "ready", "resize_height"} <= exposed,
                      "webui: intended JS API methods are exposed")

                # settings view round trip (also triggers scheduleResize -> resize_height)
                window.evaluate_js("window.__agentTest.openSettings(); true")
                st = wait_state(window, lambda s: s.get("settingsOpen") is True, 5)
                check(st.get("settingsOpen") is True, "webui: settings view opens")
                # network mode toggle from the settings page: intranet blocks cloud / uses local routes
                window.evaluate_js("document.getElementById('netIntranet').click(); true")
                st = wait_state(window, lambda s: s.get("network_mode") == "intranet", 6)
                check(st.get("network_mode") == "intranet", "webui: settings page switches to intranet mode")
                window.evaluate_js("document.getElementById('netInternet').click(); true")
                st = wait_state(window, lambda s: s.get("network_mode") == "internet", 6)
                check(st.get("network_mode") == "internet", "webui: settings page switches back to internet mode")
                window.evaluate_js("window.__agentTest.closeSettings(); true")
                st = wait_state(window, lambda s: s.get("settingsOpen") is False, 5)
                check(st.get("settingsOpen") is False, "webui: settings view closes")

                # fast command from the page -> auto execute, no model call
                vc0 = len(srv.vision_calls)
                window.evaluate_js("window.__agentTest.submit('等待 1 秒'); true")
                st = wait_state(window, lambda s: s.get("phase") == "done" and not s.get("busy"), 15)
                check(st.get("phase") == "done" and "已完成" in (st.get("status") or ""),
                      f"webui fast: completed ({str(st.get('status'))[:70]!r})")
                check(len(srv.vision_calls) == vc0, "webui fast: no vision/model call")

                # voice input from the real mic button: start -> record -> stop -> mock ASR -> instruction
                srv.state.transcript = "等待 1 秒"
                vc1, ac0 = len(srv.vision_calls), len(srv.asr_calls)
                window.evaluate_js("document.getElementById('micBtn').click(); true")
                st = wait_state(window, lambda s: s.get("voice_recording") is True, 6)
                check(st.get("voice_recording") is True, "webui voice: mic click starts recording")
                time.sleep(0.8)
                window.evaluate_js("document.getElementById('micBtn').click(); true")
                st = wait_state(window, lambda s: (not s.get("voice_recording")) and (not s.get("voice_busy"))
                                 and s.get("phase") == "done", 25)
                check(st.get("phase") == "done" and "已完成" in (st.get("status") or ""),
                      f"webui voice: recording → mock ASR → instruction executed ({str(st.get('status'))[:70]!r})")
                check(st.get("voice_transcript") == "等待 1 秒",
                      f"webui voice: transcript shown in state ({st.get('voice_transcript')!r})")
                check(len(srv.asr_calls) == ac0 + 1, "webui voice: exactly one ASR request to loopback mock")
                check(len(srv.vision_calls) == vc1, "webui voice: fast transcript did not call the vision model")

                # vision plan -> confirmation panel in the page -> approve -> real click
                ws = backend_windows.find_windows(title_contains="DesktopAgent E2E Target")
                if ws:
                    backend_windows.activate(int(ws[0]["hwnd"]))
                    time.sleep(0.35)
                srv.set_plan(plan)
                b0 = clicked()
                window.evaluate_js("window.__agentTest.submit('点击测试窗口里的【点我】按钮'); true")
                st = wait_state(window, lambda s: s.get("phase") == "confirm" and s.get("plan") is True, 25)
                check(st.get("phase") == "confirm" and st.get("plan") is True,
                      f"webui confirm: vision plan asks for confirmation ({st.get('phase')})")
                check("<" not in str(st.get("status") or ""), "webui confirm: status is plain text")
                window.evaluate_js("window.__agentTest.approve(); true")
                st = wait_state(window, lambda s: s.get("phase") == "done" and not s.get("busy"), 25)
                check(st.get("phase") == "done" and clicked() == b0 + 1,
                      f"webui confirm: approve executes the real click ({b0}→{clicked()})")
                check("已完成" in (st.get("status") or ""), f"webui confirm: status updated ({str(st.get('status'))[:70]!r})")

                # reject path -> no click
                srv.set_plan(plan)
                b1 = clicked()
                window.evaluate_js("window.__agentTest.submit('点击测试窗口里的【点我】按钮'); true")
                st = wait_state(window, lambda s: s.get("phase") == "confirm" and s.get("plan") is True, 25)
                check(st.get("phase") == "confirm", f"webui confirm: second plan asks for confirmation ({st.get('phase')})")
                window.evaluate_js("window.__agentTest.reject(); true")
                st = wait_state(window, lambda s: s.get("phase") == "cancelled" and not s.get("busy"), 15)
                check(st.get("phase") == "cancelled" and clicked() == b1,
                      f"webui confirm: reject does not click (clicked={clicked()})")
                check("取消" in (st.get("status") or ""), f"webui confirm: cancelled status shown ({str(st.get('status'))[:70]!r})")

                audit_text = (DATA / "audit.jsonl").read_text(encoding="utf-8") if (DATA / "audit.jsonl").exists() else ""
                check("approved_by_user" in audit_text and "rejected_by_user" in audit_text,
                      "webui audit: approve/reject decisions recorded")
                check("data:image" not in audit_text and "base64," not in audit_text,
                      "webui audit: no screenshot base64 in audit log")
                shots = list((DATA / "screenshots").glob("*.jpg")) if (DATA / "screenshots").exists() else []
                check(len(shots) == 0, "webui privacy: screenshots not persisted by default")
            except Exception as exc:  # noqa: BLE001
                fails.append(f"controller exception: {type(exc).__name__}: {exc}")
                traceback.print_exc()
            finally:
                controller_done.set()
                try:
                    window.destroy()
                except Exception:
                    pass

        def on_start(api, window):
            threading.Thread(target=controller, args=(api, window), name="webui-smoke-controller", daemon=True).start()

        rc = run_web_ui(config.load_config(CFG), config_path=str(CFG), on_start=on_start)
        check(rc == 0, f"webui: run_web_ui returned 0 ({rc})")
        check(controller_done.is_set(), "webui: controller finished")

        result = {"ok": not fails, "fails": fails, "clicked": clicked(),
                  "vision_calls": len(srv.vision_calls), "tmp": str(TMP)}
        (TMP / "webui-smoke-result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print("WEBUI_SMOKE_RESULT", "PASS" if not fails else f"FAIL {fails}")
        print("WEBUI_SMOKE_TMP", TMP)
        return 0 if not fails else 1
    finally:
        try:
            STOPFILE.write_text("stop", encoding="utf-8")
        except Exception:
            pass
        if target:
            try:
                target.wait(timeout=3)
            except Exception:
                try:
                    target.terminate()
                except Exception:
                    pass
        try:
            srv.stop()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
