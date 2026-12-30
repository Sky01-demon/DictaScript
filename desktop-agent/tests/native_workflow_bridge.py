# -*- coding: utf-8 -*-
"""JSON-lines bridge: scripts/run-native-workflow.mjs → real rpa_backend (UIA/desktop).

This is test/CLI infrastructure so a generated native workflow can be executed
headlessly with the real WorkflowEngine + real Windows UIA. No model involved.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src-python") not in sys.path:
    sys.path.insert(0, str(ROOT / "src-python"))

try:
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def _dispatch(method: str, p: dict):
    from rpa_backend import uia, desktop_ops, procops, windows
    if method == "uia.wait":
        return uia.wait_element(p.get("element"), timeout_sec=float(p.get("timeoutSec", 5)),
                                interval_ms=int(p.get("intervalMs", 250)), state=p.get("state", "exists"))
    if method == "uia.setValue":
        return uia.set_value(p.get("element"), str(p.get("text", "")), mode=p.get("mode", "auto"),
                             clear=bool(p.get("clear", True)), activate=bool(p.get("activate", True)))
    if method == "uia.click":
        return uia.click(p.get("element"), button=p.get("button", "left"),
                         click_count=int(p.get("clickCount", 1)), mode=p.get("mode", "auto"),
                         activate=bool(p.get("activate", True)))
    if method == "uia.getText":
        return uia.get_text(p.get("element"), mode=p.get("mode", "auto"), max_length=int(p.get("maxLength", 20000)))
    if method == "uia.exists":
        return uia.inspect_existing(p.get("element"), state=p.get("state", "exists"))
    if method == "uia.getAttribute":
        return uia.get_attribute(p.get("element"))
    if method == "uia.pattern":
        return uia.pattern_action(p.get("element"), action=p.get("action", "invoke"), activate=bool(p.get("activate", True)))
    if method == "uia.focus":
        return uia.focus(p.get("element"), activate=bool(p.get("activate", True)))
    if method == "uia.tree":
        return uia.tree(int(p.get("hwnd", 0)), max_depth=int(p.get("maxDepth", 4)), max_children=int(p.get("maxChildren", 40)),
                        max_nodes=int(p.get("maxNodes", 600)), with_patterns=bool(p.get("withPatterns", False)))
    if method == "uia.focused":
        return uia.focused()
    if method == "desktop.keys":
        return desktop_ops.keys(str(p.get("text", "")))
    if method == "desktop.hotkey":
        return desktop_ops.hotkey(str(p.get("keys", "")))
    if method == "desktop.click":
        return desktop_ops.click(float(p.get("x", 0) or 0), float(p.get("y", 0) or 0),
                                 button=p.get("button", "left"), click_type=p.get("clickType", "click"),
                                 click_count=int(p.get("clickCount", 1) or 1), duration=int(p.get("duration", 0) or 0))
    if method == "desktop.drag":
        # Same wire arguments as Tauri desktopDrag. Keep holdMs=0 and the full release receipt.
        return desktop_ops.drag(p["x1"], p["y1"], p["x2"], p["y2"], button=p.get("button", "left"),
                                duration_ms=p.get("durationMs", 500), hold_ms=p.get("holdMs", 80),
                                points=p.get("points"))
    if method == "desktop.scroll":
        return desktop_ops.scroll(float(p.get("x", 0) or 0), float(p.get("y", 0) or 0),
                                  direction=p.get("direction", "down"), amount=int(p.get("amount", 3) or 3))
    if method == "process.start":
        return procops.start(str(p.get("filePath", "")), args=str(p.get("args", "") or ""),
                             work_dir=str(p.get("workDir", "") or ""), wait_for_exit=bool(p.get("waitForExit", False)),
                             window_style=str(p.get("windowStyle", "normal") or "normal"))
    if method == "window.active":
        return windows.active_window()
    if method == "window.list":
        return windows.list_windows()
    if method == "window.info":
        return windows.get_window_info(int(p.get("hwnd", 0)))
    if method == "window.activate":
        return windows.activate(int(p.get("hwnd", int(p.get("hwnd", 0)))))
    raise NotImplementedError(f"bridge method not implemented: {method}")


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req_id = None
        try:
            req = json.loads(line)
            req_id = req.get("id")
            data = _dispatch(str(req.get("method")), req.get("params") or {})
            out = {"id": req_id, "ok": True, "result": data}
        except Exception as exc:  # noqa: BLE001
            out = {"id": req_id, "ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
