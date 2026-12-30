#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""End-to-end local verification of the desktop agent.

Uses a real Tk target window + a loopback mock local VLM/ASR server (127.0.0.1)
to verify: fast local route (no model/screenshot), real vision route → real
system click on the button, default confirmation (n/y), cancellation via mouse
takeover, emergency hotkey, local voice adapter (WAV → loopback ASR), cloud
endpoint refusal, invalid-plan rejection, and audit-log hygiene.

No cloud model or external network is used. Run with the project venv:
  <repo>\\src-python\\.venv\\Scripts\\python.exe <repo>\\desktop-agent\\tests\\e2e_local.py
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = ROOT.parent
for p in (str(ROOT), str(REPO / "src-python")):
    if p not in sys.path:
        sys.path.insert(0, p)

import actions  # noqa: E402
import config  # noqa: E402
from mock_local_vlm import MockServer  # noqa: E402

try:
    from rpa_backend import windows as backend_windows  # type: ignore
except Exception as exc:  # pragma: no cover
    print("cannot import rpa_backend.windows:", exc)
    raise

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PY = sys.executable
TMP_ROOT = Path(os.environ.get("DESKTOP_AGENT_DATA") or (Path(tempfile.gettempdir()) / "dictascript-e2e"))
TMP_ROOT.mkdir(parents=True, exist_ok=True)
TMP = TMP_ROOT / f"e2e-{time.strftime('%Y%m%d-%H%M%S')}"
TMP.mkdir(parents=True, exist_ok=True)
DATA = TMP / "data"
CFG = TMP / "agent-config.json"
CFG_CLOUD = TMP / "agent-config-cloud.json"
INFO = TMP / "target-info.json"
CLICKED = TMP / "clicked.txt"
RETRY_CLICKED = TMP / "clicked-retry.txt"
RETRY_ATTEMPTS = TMP / "clicked-retry-attempts.txt"
STOPFILE = TMP / "stop-target.txt"

fails: list[str] = []
notes: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def run_agent(instruction: str, extra: list[str] | None = None, *, input_text: str | None = None,
              timeout: int = 80, config_path: Path | None = None) -> tuple[int, dict, str]:
    cmd = [PY, str(ROOT / "agent.py"), instruction, "--config", str(config_path or CFG), "--json", *(extra or [])]
    p = subprocess.run(cmd, input=input_text, text=True, capture_output=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=CREATE_NO_WINDOW, cwd=str(ROOT))
    data: dict = {}
    for line in reversed((p.stdout or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
                break
            except Exception:
                pass
    return p.returncode, data, (p.stderr or "")


def run_agent_bg(instruction: str, extra: list[str] | None = None) -> subprocess.Popen:
    cmd = [PY, str(ROOT / "agent.py"), instruction, "--config", str(CFG), "--json", *(extra or [])]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                            creationflags=CREATE_NO_WINDOW, cwd=str(ROOT))


def parse_bg(p: subprocess.Popen, timeout: int = 60) -> tuple[int, dict, str]:
    out, err = p.communicate(timeout=timeout)
    data: dict = {}
    for line in reversed((out or "").strip().splitlines()):
        if line.strip().startswith("{"):
            try:
                data = json.loads(line.strip()); break
            except Exception:
                pass
    return p.returncode, data, (err or "")


def activate_target() -> None:
    ws = backend_windows.find_windows(title_contains="DesktopAgent E2E Target")
    if not ws:
        raise RuntimeError("target window disappeared before activation")
    h = int(ws[0]["hwnd"])
    # Windows' foreground lock can silently refuse SetForegroundWindow (e.g. the
    # user just switched to another app). Verify it really became foreground
    # before sending clicks, otherwise a click could land on the user's window.
    for _ in range(6):
        backend_windows.activate(h)
        time.sleep(0.2)
        if backend_windows.get_window_info(h).get("active"):
            time.sleep(0.15)
            return
        time.sleep(0.15)
    raise RuntimeError("could not bring the E2E target window to the foreground (user switched away?)")


def clicked_count() -> int:
    try:
        return int(CLICKED.read_text(encoding="utf-8").strip() or "0")
    except Exception:
        return 0


def read_int(p: Path) -> int:
    try:
        return int(p.read_text(encoding="utf-8").strip() or "0")
    except Exception:
        return 0


def click_center_plan(info: dict, say: str = "点击【点我】按钮") -> dict:
    sw, sh = info["screen"]
    cx, cy = info["button_center"]
    nx = int(round(cx / max(1, sw - 1) * 1000))
    ny = int(round(cy / max(1, sh - 1) * 1000))
    return {"say": say, "actions": [{"action": "click", "x": nx, "y": ny, "button": "left", "clicks": 1}]}


def retry_center_plan(info: dict) -> dict:
    sw, sh = info["screen"]
    cx, cy = info["retry_button_center"]
    nx = int(round(cx / max(1, sw - 1) * 1000))
    ny = int(round(cy / max(1, sh - 1) * 1000))
    return {"say": "点击【需重试】按钮（首次点击被忽略，应自动重试）", "actions": [{"action": "click", "x": nx, "y": ny, "button": "left", "clicks": 1}]}


def hold_hotkey(tokens: list[str], hold_s: float = 0.35) -> None:
    """Hold a hotkey via keybd_event so the agent's GetAsyncKeyState polling sees it."""
    vks = [actions._vk_for(t) for t in tokens]
    user32 = ctypes.windll.user32
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    time.sleep(hold_s)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 2, 0)


def main() -> int:
    srv = MockServer(port=0).start()
    target_proc = None
    cursor_orig = actions.cursor_pos()
    try:
        # ---------- configs ----------
        base_cfg = config.default_config()
        base_cfg["model"] = {"route": "local", "provider": "openai_compatible", "base_url": srv.url + "/v1", "model": "mock-vlm", "timeout_sec": 20, "api_key": ""}
        base_cfg["voice"] = {"enabled": True, "route": "local", "base_url": srv.url, "model": "mock-whisper", "timeout_sec": 10}
        base_cfg["confirm_vision"] = True
        base_cfg["auto_execute_fast"] = True
        base_cfg["data_dir"] = str(DATA)
        config.save_config(base_cfg, CFG)
        cloud_cfg = config.default_config()
        cloud_cfg["model"] = {"route": "local", "provider": "openai_compatible", "base_url": "https://api.openai.com/v1", "model": "gpt-4o", "timeout_sec": 10}
        cloud_cfg["data_dir"] = str(DATA)
        config.save_config(cloud_cfg, CFG_CLOUD)

        # ---------- real target window ----------
        t_out = open(TMP / "target-stdout.log", "w", encoding="utf-8")
        t_err = open(TMP / "target-stderr.log", "w", encoding="utf-8")
        target_proc = subprocess.Popen([PY, str(HERE / "target_window.py"), str(INFO), str(CLICKED), "--stop-file", str(STOPFILE)],
                                       stdout=t_out, stderr=t_err, creationflags=CREATE_NO_WINDOW)
        for _ in range(100):
            if INFO.is_file() and INFO.stat().st_size > 10:
                break
            time.sleep(0.1)
        if not INFO.is_file():
            raise RuntimeError("target window did not write info file (see target-stderr.log)")
        info = json.loads(INFO.read_text(encoding="utf-8"))
        print("TARGET", json.dumps(info, ensure_ascii=False))
        # Tk (DPI-unaware child process) reports logical 1536x864 here; the DPI-aware agent sees physical 1920x1080.
        # Normalized 0..1000 coordinates are scale-invariant — that is exactly why we use them.
        aw, ah = actions.screen_size()
        dpi_scale = aw / float(info["screen"][0])
        print(f"DPI: target logical {info['screen']} → agent physical {[aw, ah]} (scale {dpi_scale:.3f})")
        check(abs(dpi_scale - ah / float(info["screen"][1])) < 0.02, "coordinate spaces share the same aspect ratio / DPI scale")
        activate_target()

        # ---------- 1) fast local route (no model, no screenshot) ----------
        rc, res, err = run_agent("向下滚动 3 格", ["--dry-run"])
        check(rc == 0 and res.get("route") == "fast" and res.get("dry_run") is True, "fast: scroll dry-run route=fast")
        check(res.get("actions") == [{"action": "scroll", "direction": "down", "amount": 3}], "fast: scroll action normalized")
        check(len(srv.vision_calls) == 0, "fast: no vision/model request")
        check(res.get("executed") == 0, "fast dry-run: no action executed")

        rc, res, err = run_agent("打开字符映射表", ["--auto-confirm"])
        check(rc == 0 and res.get("route") == "fast" and res.get("executed") == 1, "fast: open charmap executed (no model)")
        check(len(srv.vision_calls) == 0, "fast open: no vision/model request")
        oex = (res.get("execution") or {}).get("results") or []
        check(bool(oex) and oex[0].get("ok") and bool(oex[0].get("window")), f"fast open: waits for window to appear (tolerance) — {oex[0].get('detail') if oex else ''}")
        time.sleep(0.4)
        cm = backend_windows.find_windows(process_name_filter="charmap.exe")
        check(bool(cm), "fast open: charmap.exe window exists")
        for w in cm:
            try:
                backend_windows.close_window(int(w["hwnd"]))
            except Exception:
                pass
        time.sleep(0.6)

        # ---------- 2) vision route → real click on the Tk button (auto-confirm) ----------
        activate_target()
        plan = click_center_plan(info)
        srv.set_plan(plan)
        baseline = clicked_count()
        vc_before = len(srv.vision_calls)
        rc, res, err = run_agent("点击测试窗口里的【点我】按钮", ["--auto-confirm"])
        check(rc == 0 and res.get("ok") is True and res.get("route") == "vision", "vision: route=vision and ok")
        check(res.get("executed") == 1 and clicked_count() == baseline + 1, f"vision: real click landed (clicked {baseline}→{clicked_count()})")
        exr = (res.get("execution") or {}).get("results") or []
        rx0, ry0, rw, rh = [v * dpi_scale for v in info["button_rect"]]
        hit = bool(exr) and (rx0 <= exr[0].get("screen_x", -1) <= rx0 + rw) and (ry0 <= exr[0].get("screen_y", -1) <= ry0 + rh)
        check(hit, f"vision: normalized coords mapped to physical button rect [{rx0:.0f},{ry0:.0f},{rw:.0f},{rh:.0f}] (got {exr[0].get('screen_x') if exr else None},{exr[0].get('screen_y') if exr else None})")
        check(bool(exr) and exr[0].get("verified") is True and int(exr[0].get("attempts") or 0) >= 1, f"tolerance: click verified by target-area change in {exr[0].get('attempts') if exr else None} attempt(s) ({exr[0].get('verify_effect') if exr else None})")
        calls = srv.vision_calls[vc_before:]
        check(len(calls) == 1, "vision: exactly one local model request")
        check(bool(calls) and calls[0].get("remote") == "127.0.0.1" and calls[0].get("jpeg_magic") and calls[0].get("image_bytes", 0) > 1000,
              "vision: screenshot (JPEG) was sent only to loopback mock")
        check(bool(calls) and calls[0].get("prompt_has_instruction"), "vision: prompt included the user instruction")
        model = res.get("model") or {}
        check(str(model.get("endpoint", "")).startswith("http://127.0.0.1:"), "vision: endpoint is loopback")
        shots = list((DATA / "screenshots").glob("*.jpg")) if (DATA / "screenshots").exists() else []
        check(len(shots) == 0, "privacy: screenshots not persisted by default")

        # ---------- 2b) click-verify / retry tolerance (ShadowBot 稳健点击出现版 analog) ----------
        activate_target()
        srv.set_plan(retry_center_plan(info))
        main_before = clicked_count()
        rc, res, err = run_agent("点击【需重试（首次点击无效）】按钮", ["--auto-confirm"])
        rexr = (res.get("execution") or {}).get("results") or []
        r0 = rexr[0] if rexr else {}
        check(rc == 0 and res.get("ok") is True and res.get("route") == "vision", "tolerance retry: plan ok via vision")
        check(r0.get("verified") is True and int(r0.get("attempts") or 0) >= 2, f"tolerance retry: first click had no screen change → retried; verified on attempt {r0.get('attempts')} ({r0.get('verify_effect')})")
        check(read_int(RETRY_ATTEMPTS) == 2 and read_int(RETRY_CLICKED) == 1, f"tolerance retry: target received 2 real clicks, effect count 1 (attempts={read_int(RETRY_ATTEMPTS)}, effect={read_int(RETRY_CLICKED)})")
        check(clicked_count() == main_before, "tolerance retry: main button counter untouched")
        time.sleep(0.4)

        # ---------- 3) default confirmation: reject, then approve ----------
        activate_target()
        srv.set_plan(click_center_plan(info))
        b1 = clicked_count()
        rc, res, err = run_agent("点击测试窗口里的【点我】按钮", input_text="n\n")
        check(rc == 0 and res.get("cancelled") is True and res.get("stop_reason") == "user_rejected" and clicked_count() == b1,
              "confirm: answering n cancels without clicking")
        rc, res, err = run_agent("点击测试窗口里的【点我】按钮", input_text="y\n")
        check(rc == 0 and res.get("ok") is True and res.get("executed") == 1 and clicked_count() == b1 + 1,
              "confirm: answering y executes the click")
        check("待确认动作" in err, "confirm: human prompt shown on stderr")

        # ---------- 4) mouse takeover cancels while model is thinking ----------
        activate_target()
        srv.set_plan(click_center_plan(info))
        srv.set_delay(3000)
        b2 = clicked_count()
        vc_before = len(srv.vision_calls)
        p = run_agent_bg("点击测试窗口里的【点我】按钮", ["--auto-confirm"])
        for _ in range(150):  # wait until the model request is actually in flight (agent armed takeover before calling)
            if len(srv.vision_calls) > vc_before:
                break
            time.sleep(0.05)
        time.sleep(0.35)
        ox, oy = actions.cursor_pos()
        moved = False
        for dx, dy in ((150, 80), (120, 60), (200, 100)):
            # Move via mouse_event/SetCursorPos from the DPI-aware agent test process; verify it really moved.
            ctypes.windll.user32.SetCursorPos(int(ox + dx), int(oy + dy))
            time.sleep(0.12)
            nx, ny = actions.cursor_pos()
            if abs(nx - ox) > 12 or abs(ny - oy) > 12:
                moved = True
                break
        rc, res, err = parse_bg(p, timeout=30)
        ctypes.windll.user32.SetCursorPos(ox, oy)
        check(moved, "takeover: test could move the pointer >12px during model wait")
        check(rc == 0 and res.get("cancelled") is True and res.get("stop_reason") == "takeover" and clicked_count() == b2,
              f"takeover: moving mouse during model wait cancels (stop_reason={res.get('stop_reason')}, clicked {b2}→{clicked_count()})")
        time.sleep(3.2)  # let mock handler finish
        srv.set_delay(0)

        # ---------- 5) global emergency hotkey Ctrl+Alt+Q ----------
        activate_target()
        srv.set_plan(click_center_plan(info))
        srv.set_delay(3000)
        b3 = clicked_count()
        vc_before = len(srv.vision_calls)
        p = run_agent_bg("点击测试窗口里的【点我】按钮", ["--auto-confirm"])
        for _ in range(150):
            if len(srv.vision_calls) > vc_before:
                break
            time.sleep(0.05)
        time.sleep(0.35)
        hold_hotkey(["ctrl", "alt", "q"], 0.35)
        rc, res, err = parse_bg(p, timeout=30)
        got_reason = res.get("stop_reason")
        check(rc == 0 and res.get("cancelled") is True and got_reason in ("hotkey", "takeover") and clicked_count() == b3,
              f"stop: Ctrl+Alt+Q emergency stop cancels (stop_reason={got_reason}, clicked {b3}→{clicked_count()})")
        if got_reason != "hotkey":
            notes.append(f"hotkey test observed stop_reason={got_reason} (cursor takeover may have triggered first)")
        time.sleep(3.2)
        srv.set_delay(0)

        # ---------- 6) local voice WAV → loopback ASR ----------
        wav_path = TMP / "voice.wav"
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)
            wf.writeframes(b"\x00\x00" * 1600)
        srv.state.transcript = "向下滚动 3 格"
        asr_before = len(srv.asr_calls)
        rc, res, err = run_agent("", ["--wav", str(wav_path), "--dry-run"])
        check(rc == 0 and res.get("route") == "fast" and (res.get("actions") or [{}])[0].get("action") == "scroll",
              "voice: local WAV → loopback mock ASR → fast scroll plan")
        check(len(srv.asr_calls) == asr_before + 1 and srv.asr_calls[-1].get("remote") == "127.0.0.1", "voice: ASR request went only to loopback")
        check("本地语音识别" in err, "voice: local transcription transcript shown on stderr")

        # ---------- 7) cloud endpoint is refused before any network call ----------
        vc_before = len(srv.vision_calls)
        rc, res, err = run_agent("点击测试窗口里的【点我】按钮", ["--auto-confirm"], config_path=CFG_CLOUD)
        check((res.get("ok") is False) and res.get("error_code") == "E_LOCAL_ONLY", f"local-only: cloud endpoint rejected (code={res.get('error_code')})")
        check(len(srv.vision_calls) == vc_before, "local-only: no request sent to mock or cloud")
        check("已拒绝非本机" in (res.get("error") or ""), "local-only: clear refusal message")

        # ---------- 8) invalid model plan refused ----------
        activate_target()
        srv.set_plan({"say": "bad", "actions": [{"action": "click", "x": 1500, "y": 20}]})
        b4 = clicked_count()
        rc, res, err = run_agent("点击测试窗口里的【点我】按钮", ["--auto-confirm"])
        check(rc == 1 and res.get("ok") is False and res.get("error_code") == "E_PLAN_INVALID" and clicked_count() == b4,
              "safety: out-of-range model plan rejected, no click executed")
        check("安全校验" in (res.get("error") or ""), "safety: rejection reason shown")

        # ---------- audit log checks ----------
        audit_path = DATA / "audit.jsonl"
        audit_text = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
        lines = [json.loads(x) for x in audit_text.splitlines() if x.strip()]
        phases = {}
        for x in lines:
            phases[x.get("phase")] = phases.get(x.get("phase"), 0) + 1
        print("AUDIT_PHASES", phases)
        check(len(lines) > 10 and any(x.get("phase") == "result" for x in lines), "audit: local audit log written")
        check("data:image" not in audit_text and "base64," not in audit_text, "audit/privacy: no screenshot base64 in audit log")
        check(any(x.get("screenshot_retained") is False for x in lines if x.get("phase") in ("plan", "plan_rejected")), "audit: screenshot retention=false recorded")
        check(any(x.get("route") == "vision" and x.get("model_called", True) is not False for x in lines), "audit: vision route recorded")
        check(not any((x.get("actions") or [{}]) and any("text" in a for a in x.get("actions") or []) for x in lines if x.get("phase") in ("plan", "result", "decision")),
              "audit: typed text redacted from action records")

        # ---------- summary ----------
        out = {"ok": not fails, "fails": fails, "notes": notes, "phases": phases,
               "vision_calls": len(srv.vision_calls), "asr_calls": len(srv.asr_calls),
               "clicked_final": clicked_count(), "tmp": str(TMP), "audit_lines": len(lines)}
        (TMP / "e2e-result.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print("E2E_RESULT", "PASS" if not fails else f"FAIL {fails}")
        print("E2E_TMP", TMP)
        return 0 if not fails else 1
    finally:
        try:
            STOPFILE.write_text("stop", encoding="utf-8")
        except Exception:
            pass
        if target_proc:
            try:
                target_proc.wait(timeout=4)
            except Exception:
                try:
                    target_proc.terminate()
                except Exception:
                    pass
        try:
            ctypes.windll.user32.SetCursorPos(cursor_orig[0], cursor_orig[1])
        except Exception:
            pass
        # clean lingering charmap started by the fast-route test
        try:
            for w in backend_windows.find_windows(process_name_filter="charmap.exe"):
                backend_windows.close_window(int(w["hwnd"]))
        except Exception:
            pass
        try:
            srv.stop()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
