#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""In-process functional smoke test for the Tk bar (real Tk + mock loopback VLM + real Tk target).

Covers: fast command via UI entry → auto execute; vision plan → confirmation panel →
approve via UI method → real click lands; screenshot of the bar for visual inspection.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import tkinter as tk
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
from ui import DesktopAgentUI  # noqa: E402

try:
    from PIL import ImageGrab
except Exception:
    ImageGrab = None
from rpa_backend import windows as backend_windows  # type: ignore  # noqa: E402

TMP = Path(tempfile.gettempdir()) / f"dictascript-ui-smoke-{time.strftime('%Y%m%d-%H%M%S')}"
TMP.mkdir(parents=True, exist_ok=True)
DATA = TMP / "data"
CFG = TMP / "ui-config.json"
INFO = TMP / "target-info.json"
CLICKED = TMP / "clicked.txt"
STOPFILE = TMP / "stop.txt"
fails: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


def clicked() -> int:
    try:
        return int(CLICKED.read_text(encoding="utf-8").strip() or "0")
    except Exception:
        return 0


def main() -> int:
    srv = MockServer(port=0).start()
    target = None
    ui = None
    try:
        cfg0 = config.default_config()
        cfg0["model"] = {"route": "local", "provider": "openai_compatible", "base_url": srv.url + "/v1", "model": "mock-vlm", "timeout_sec": 20}
        cfg0["confirm_vision"] = True
        cfg0["auto_execute_fast"] = True
        cfg0["data_dir"] = str(DATA)
        config.save_config(cfg0, CFG)
        cfg = config.load_config(CFG)

        target = subprocess.Popen([sys.executable, str(HERE / "target_window.py"), str(INFO), str(CLICKED), "--stop-file", str(STOPFILE)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for _ in range(100):
            if INFO.is_file() and INFO.stat().st_size > 10:
                break
            time.sleep(0.1)
        info = json.loads(INFO.read_text(encoding="utf-8"))

        root = tk.Tk()
        ui = DesktopAgentUI(root, cfg)

        def pump(seconds: float, until=None) -> bool:
            end = time.time() + seconds
            while time.time() < end:
                try:
                    root.update()
                except tk.TclError:
                    return until() if until else True
                if until and until():
                    return True
                time.sleep(0.03)
            return bool(until and until())

        pump(0.8)
        if ImageGrab:
            try:
                ImageGrab.grab().save(str(TMP / "ui-idle.png"))
            except Exception:
                pass
        check(bool(root.winfo_exists()), "ui: Tk bar created")
        check(ui.agent is not None, "ui: agent wired")

        # ---- fast command through the entry (auto executes, no model) ----
        vc0 = len(srv.vision_calls)
        ui.entry.insert(0, "向下滚动 3 格")
        ui._send()
        ok = pump(10, lambda: (not ui.busy) and ("滚动" in ui.result_var.get() or "失败" in ui.status_var.get() or "错误" in ui.result_var.get()))
        check(ok and "滚动" in ui.result_var.get(), f"ui fast: status/result updated ({ui.result_var.get()[:80]!r})")
        check(len(srv.vision_calls) == vc0, "ui fast: no vision/model call")

        # ---- vision through UI → confirm panel → approve → real click ----
        ws = backend_windows.find_windows(title_contains="DesktopAgent E2E Target")
        if ws:
            backend_windows.activate(int(ws[0]["hwnd"]))
            time.sleep(0.35)
        sw, sh = info["screen"]
        cx, cy = info["button_center"]
        nx = int(round(cx / max(1, sw - 1) * 1000))
        ny = int(round(cy / max(1, sh - 1) * 1000))
        srv.set_plan({"say": "点击【点我】按钮", "actions": [{"action": "click", "x": nx, "y": ny, "clicks": 1}]})
        b0 = clicked()
        ui.entry.insert(0, "点击测试窗口里的【点我】按钮")
        ui._send()
        got_confirm = pump(15, lambda: ui.pending_confirm is not None)
        check(got_confirm, "ui confirm: vision plan asks for confirmation")
        if got_confirm:
            pump(0.3)
            if ImageGrab:
                try:
                    ImageGrab.grab().save(str(TMP / "ui-confirm.png"))
                except Exception:
                    pass
            check("待确认" in ui.confirm_title.cget("text"), f"ui confirm: title shows prompt ({ui.confirm_title.cget('text')[:60]!r})")
            check("鼠标单击" in ui.confirm_plan.cget("text") or "点击" in ui.confirm_plan.cget("text"), "ui confirm: action description shown")
            check("Enter" in ui.confirm_plan.cget("text") and "Esc" in ui.confirm_plan.cget("text"), "ui confirm: Enter/Esc hint shown")
            ui._approve()
            done = pump(15, lambda: not ui.busy and clicked() > b0)
            check(done and clicked() == b0 + 1, f"ui confirm: approve executed real click ({b0}→{clicked()})")
            check("已完成" in ui.status_var.get() or "✅" in ui.status_var.get() or "点击" in ui.result_var.get(), f"ui result: status updated ({ui.status_var.get()[:80]!r})")
            pump(0.6)
            if ImageGrab:
                try:
                    ImageGrab.grab().save(str(TMP / "ui-done.png"))
                except Exception:
                    pass
        else:
            print("UI_STATUS", ui.status_var.get())
            print("UI_RESULT", ui.result_var.get())

        # ---- reject path: vision plan + reject via UI ----
        if got_confirm:
            b1 = clicked()
            srv.set_plan({"say": "点击【点我】按钮", "actions": [{"action": "click", "x": nx, "y": ny, "clicks": 1}]})
            ui.entry.insert(0, "点击测试窗口里的【点我】按钮")
            ui._send()
            got2 = pump(15, lambda: ui.pending_confirm is not None)
            check(got2, "ui confirm: second plan asks for confirmation")
            if got2:
                ui._reject()
                pump(5, lambda: not ui.busy)
                check(clicked() == b1, "ui confirm: reject does not click")
                check("取消" in ui.status_var.get() or "取消" in ui.result_var.get(), "ui confirm: rejected status shown")

        # audit sanity
        audit_text = (DATA / "audit.jsonl").read_text(encoding="utf-8") if (DATA / "audit.jsonl").exists() else ""
        check("data:image" not in audit_text and "base64," not in audit_text, "ui audit: no base64 in audit log")
        check("approved_by_user" in audit_text and "rejected_by_user" in audit_text, "ui audit: decision records present")
        (TMP / "ui-smoke-result.json").write_text(json.dumps({"ok": not fails, "fails": fails, "clicked": clicked(), "vision_calls": len(srv.vision_calls), "tmp": str(TMP)}, ensure_ascii=False, indent=2), encoding="utf-8")
        print("UI_SMOKE_RESULT", "PASS" if not fails else f"FAIL {fails}")
        print("UI_SMOKE_TMP", TMP)
        return 0 if not fails else 1
    finally:
        try:
            if ui is not None:
                ui._on_close()
        except Exception:
            pass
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
