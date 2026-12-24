#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Real Tk test window for desktop-agent end-to-end click / retry verification.

Usage: python target_window.py <info.json> <clicked.txt> [--stop-file path]

Window contains:
  * 「点我」 — real click immediately increments clicked.txt (and label text changes)
  * 「需重试」 — the FIRST real click is deliberately ignored (no visual change);
    the SECOND click takes effect. Used to verify the click-verify/retry tolerance
    (click -> wait for target-area change -> retry up to 5, like ShadowBot 稳健点击出现版).
No cloud, no network.
"""
from __future__ import annotations

import json
import os
import sys
import time
import tkinter as tk
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: target_window.py <info.json> <clicked.txt> [--stop-file path]")
        return 2
    info_path = Path(sys.argv[1])
    clicked_path = Path(sys.argv[2])
    retry_clicked_path = clicked_path.with_name(clicked_path.stem + "-retry.txt")
    retry_attempts_path = clicked_path.with_name(clicked_path.stem + "-retry-attempts.txt")
    stop_file = ""
    if "--stop-file" in sys.argv:
        i = sys.argv.index("--stop-file")
        if i + 1 < len(sys.argv):
            stop_file = sys.argv[i + 1]
    state = {"n": 0, "retry_attempts": 0, "retry_n": 0}
    root = tk.Tk()
    root.title("DesktopAgent E2E Target")
    root.geometry("440x390+470+170")
    root.configure(bg="#f4f7fb")
    root.attributes("-topmost", True)
    body_bg = "#f4f7fb"

    def on_click():
        state["n"] += 1
        clicked_path.write_text(str(state["n"]), encoding="utf-8")
        counter.configure(text=f"已点击 {state['n']} 次")

    def on_retry_click():
        state["retry_attempts"] += 1
        retry_attempts_path.write_text(str(state["retry_attempts"]), encoding="utf-8")
        if state["retry_attempts"] == 2:
            state["retry_n"] += 1
            retry_clicked_path.write_text(str(state["retry_n"]), encoding="utf-8")
            retry_counter.configure(text=f"重试按钮已生效 {state['retry_n']} 次")

    tk.Label(root, text="本地桌面助手 E2E 测试窗口", bg=body_bg, fg="#1f2937", font=("Microsoft YaHei UI", 10)).pack(pady=(10, 2))
    btn = tk.Button(root, text="点我", font=("Microsoft YaHei UI", 15, "bold"), width=12, height=2,
                    bg="#2563eb", fg="white", activebackground="#1d4ed8", relief="flat", bd=0,
                    highlightthickness=0, takefocus=0, cursor="hand2", command=on_click)
    btn.pack(pady=(8, 6))
    counter = tk.Label(root, text="已点击 0 次", bg=body_bg, fg="#374151", font=("Microsoft YaHei UI", 10))
    counter.pack()
    tk.Label(root, text="只有真实的系统点击落在这个按钮上，计数才会增加。", bg=body_bg, fg="#6b7280", font=("Microsoft YaHei UI", 9)).pack(pady=(4, 6))
    tk.Frame(root, height=1, bg="#d8dee6").pack(fill="x", padx=40, pady=(0, 6))
    retry_btn = tk.Button(root, text="需重试（首次点击无效）", font=("Microsoft YaHei UI", 11, "bold"), width=24, height=2,
                          bg="#7c3aed", fg="white", activebackground="#6d28d9", relief="flat", bd=0,
                          highlightthickness=0, takefocus=0, cursor="hand2", command=on_retry_click)
    retry_btn.pack(pady=(2, 4))
    retry_counter = tk.Label(root, text="重试按钮已生效 0 次", bg=body_bg, fg="#374151", font=("Microsoft YaHei UI", 10))
    retry_counter.pack()
    tk.Label(root, text="首次点击被故意忽略（界面不变）→ 稳健点击应自动重试，第二次才生效。", bg=body_bg, fg="#6b7280", font=("Microsoft YaHei UI", 8)).pack(pady=(2, 4))

    stop_state = {"stop": False}

    def check_stop():
        if stop_file and Path(stop_file).exists():
            root.destroy()
            return
        root.after(150, check_stop)

    root.update_idletasks()
    root.update()
    bx = btn.winfo_rootx() + btn.winfo_width() // 2
    by = btn.winfo_rooty() + btn.winfo_height() // 2
    rx = retry_btn.winfo_rootx() + retry_btn.winfo_width() // 2
    ry = retry_btn.winfo_rooty() + retry_btn.winfo_height() // 2
    info = {
        "button_center": [int(bx), int(by)],
        "button_rect": [int(btn.winfo_rootx()), int(btn.winfo_rooty()), int(btn.winfo_width()), int(btn.winfo_height())],
        "retry_button_center": [int(rx), int(ry)],
        "retry_button_rect": [int(retry_btn.winfo_rootx()), int(retry_btn.winfo_rooty()), int(retry_btn.winfo_width()), int(retry_btn.winfo_height())],
        "screen": [int(root.winfo_screenwidth()), int(root.winfo_screenheight())],
        "title": root.title(),
        "pid": os.getpid(),
        "written_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    root.after(150, check_stop)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
