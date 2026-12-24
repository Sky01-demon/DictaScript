#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Real voice end-to-end smoke (cloud ASR + real microphone + real calculator).

Uses the real WebView2 UI, the real default microphone (TTS plays through the
speakers so the mic hears it) and the real configured cloud ASR route:

    click mic → record from microphone → stop → qwen-audio-3.0-asr-flash →
    transcript "打开计算器。" → fast route → real calculator window appears

Writes evidence JSON under the system temp directory (`dictascript-voice-real/voice-real-<timestamp>`).
Run with the project venv (needs speakers + microphone). Set RPA_VOICE_TTS_WAV
to the pre-generated test WAV, or place it at
`<temp>/dictascript-voice-real/voice-open-calc.wav`:
  python desktop-agent/tests/voice_real_e2e.py
"""
from __future__ import annotations

import json
import os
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
from rpa_backend import windows as backend_windows  # type: ignore  # noqa: E402
from webui import run_web_ui  # noqa: E402

TMP_ROOT = Path(tempfile.gettempdir()) / "dictascript-voice-real"
TMP = TMP_ROOT / f"voice-real-{time.strftime('%Y%m%d-%H%M%S')}"
TMP.mkdir(parents=True, exist_ok=True)
TTS = Path(os.environ.get("RPA_VOICE_TTS_WAV") or (TMP_ROOT / "voice-open-calc.wav"))   # SpeechSynthesizer "Microsoft Huihui Desktop": 打开计算器
fails: list[str] = []
fired = threading.Event()


def check(cond: bool, msg: str) -> None:
    print(("PASS " if cond else "FAIL ") + msg, flush=True)
    if not cond:
        fails.append(msg)


def js_state(window) -> dict:
    try:
        raw = window.evaluate_js("JSON.stringify(window.__agentTest.state())")
        if isinstance(raw, str) and raw:
            return json.loads(raw)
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
    import winsound

    cfg = config.load_config()
    check(bool((cfg.get("voice") or {}).get("enabled")), "config: voice.enabled is true")
    check(str((cfg.get("voice") or {}).get("route") or "cloud") == "cloud",
          f"config: voice.route == cloud ({((cfg.get('voice') or {}).get('route'))})")
    cfg["data_dir"] = str(TMP / "data")   # evidence audit goes here; leave the user's real audit alone

    def controller(api, window) -> None:
        try:
            st = wait_state(window, lambda s: bool(s.get("ready")) and bool(s.get("model")), 45)
            check(bool(st.get("ready")), "webui: ready")
            check(st.get("voice_enabled") is True, "webui: voice button enabled")
            check(st.get("voice_route") == "cloud", f"webui: voice route cloud ({st.get('voice_route')})")
            check(st.get("voice_model") == "qwen-audio-3.0-asr-flash",
                  f"webui: voice model qwen-audio-3.0-asr-flash ({st.get('voice_model')})")

            tts_started_at = time.strftime("%Y-%m-%d %H:%M:%S")
            # 1) click the real microphone button: start recording
            window.evaluate_js("document.getElementById('micBtn').click(); true")
            st = wait_state(window, lambda s: s.get("voice_recording") is True, 6)
            check(st.get("voice_recording") is True, "voice: mic button started recording")
            time.sleep(0.25)
            # 2) play the TTS sentence through the speakers; the real mic records it
            winsound.PlaySound(str(TTS), winsound.SND_FILENAME | winsound.SND_ASYNC)
            time.sleep(3.2)
            # 3) click the mic again to stop -> cloud ASR -> instruction execution
            window.evaluate_js("document.getElementById('micBtn').click(); true")
            st = wait_state(window, lambda s: (not s.get("voice_recording")) and (not s.get("voice_busy"))
                                            and s.get("phase") == "done", 45)
            tr = str(st.get("voice_transcript") or "")
            check(bool(tr), f"voice: transcript returned ({tr!r})")
            check("打开计算器" in tr, f"voice: transcript contains 打开计算器 ({tr!r})")
            check(st.get("phase") == "done" and "已完成" in (st.get("status") or ""),
                  f"voice: transcript routed and executed ({str(st.get('status'))[:80]!r})")

            res = st.get("result") or {}
            check(res.get("route") == "fast", f"voice: routed via fast (route={res.get('route')})")
            check(int(res.get("executed") or 0) == 1, f"voice: executed 1 action (executed={res.get('executed')})")
            # real calculator window should exist now
            wins = [w for w in backend_windows.list_windows(visible_only=True, include_tool_windows=True)
                    if "计算器" in (w.get("title") or "") or (w.get("processName") or "").lower() in
                    ("calculatorapp.exe", "calculator.exe", "applicationframehost.exe")]
            check(bool(wins), f"voice: real calculator window exists ({[(w.get('title'), w.get('processName')) for w in wins][:3]})")
            if wins:
                try:
                    backend_windows.close_window(int(wins[0]["hwnd"]))
                except Exception:
                    pass

            audit_path = TMP / "data" / "audit.jsonl"
            audit_text = audit_path.read_text(encoding="utf-8") if audit_path.exists() else ""
            check('"phase": "voice"' in audit_text or '"phase":"voice"' in audit_text,
                  "voice: audit log has a voice entry")
            check("data:audio" not in audit_text and "base64," not in audit_text,
                  "voice: audit log has no audio base64")
            (TMP / "voice-real-result.json").write_text(json.dumps({
                "ok": not fails, "fails": fails, "transcript": tr, "status": st.get("status"),
                "route": res.get("route"), "executed": res.get("executed"),
                "tts": str(TTS), "tts_started_at": tts_started_at,
                "window_titles": [w.get("title") for w in wins[:3]],
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            fails.append(f"controller exception: {type(exc).__name__}: {exc}")
            traceback.print_exc()
        finally:
            fired.set()
            try:
                window.destroy()
            except Exception:
                pass

    def on_start(api, window):
        threading.Thread(target=controller, args=(api, window), name="voice-real-e2e", daemon=True).start()

    rc = run_web_ui(cfg, config_path=cfg.get("config_path"), on_start=on_start)
    check(rc == 0, f"voice: run_web_ui returned 0 ({rc})")
    check(fired.is_set(), "voice: controller finished")
    print("VOICE_REAL_RESULT", "PASS" if not fails else f"FAIL {fails}")
    print("VOICE_REAL_TMP", TMP)
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
