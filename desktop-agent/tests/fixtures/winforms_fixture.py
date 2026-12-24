# -*- coding: utf-8 -*-
"""Controlled WinForms fixture for real UIA record→replay tests (not a product module).

Only writes to the --out file and --ready file the test gives it (temp dir).
Never touches user documents. Buttons/labels have stable AutomationIds (Control.Name).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import clr

clr.AddReference("System.Windows.Forms")
clr.AddReference("System.Drawing")
from System import DateTime  # noqa: E402
from System.Drawing import Point, Size  # noqa: E402
from System.Windows.Forms import (  # noqa: E402
    Application, Button, Form, FormStartPosition, Label, ScrollBars, TextBox,
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--x", type=int, default=160)
    ap.add_argument("--y", type=int, default=140)
    ap.add_argument("--title", default="Lead-Voice-Fixture")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ready", required=True)
    ap.add_argument("--mode", default="normal",
                    choices=["normal", "hide-target", "rename-target", "shift-siblings", "swap-target"])
    ap.add_argument("--no-focus", action="store_true")
    args = ap.parse_args()

    out_path = Path(args.out)
    ready_path = Path(args.ready)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ready_path.parent.mkdir(parents=True, exist_ok=True)
    state = {"count": 0}

    Application.EnableVisualStyles()
    form = Form()
    form.Text = args.title
    form.StartPosition = FormStartPosition.Manual
    form.Location = Point(args.x, args.y)
    form.Size = Size(720, 420)
    form.Name = "LeadVoiceFixtureForm"

    lbl = Label()
    lbl.Name = "lblHint"
    lbl.Text = "在内容框输入文本后点保存"
    lbl.SetBounds(20, 15, 620, 24)
    form.Controls.Add(lbl)

    top = 48

    content = TextBox()
    content.Name = "txtContent"
    content.Multiline = True
    content.AcceptsReturn = True
    content.ScrollBars = ScrollBars.Vertical
    content.Text = ""
    content.SetBounds(20, top, 660, 120)
    form.Controls.Add(content)

    if args.mode == "shift-siblings":
        # Inserted AFTER content so txtContent keeps its accessible name, but every
        # following sibling (txtShadow/btnSave/status) gets index+1.
        dummy = TextBox()
        dummy.Name = "txtDummy"
        dummy.Text = "DO-NOT-TOUCH"
        dummy.SetBounds(20, 42, 500, 24)
        form.Controls.Add(dummy)

    shadow = TextBox()
    shadow.Name = "txtShadow"
    shadow.Multiline = True
    shadow.Text = "SHADOW-SENTINEL"
    shadow.SetBounds(20, top + 130, 660, 70)
    form.Controls.Add(shadow)

    btn = Button()
    btn.Name = "btnSave"
    btn.Text = "保存并记录"
    btn.SetBounds(20, top + 215, 160, 34)

    def on_save(sender, _ev):
        state["count"] += 1
        rec = {"count": state["count"], "content": content.Text, "at": str(DateTime.Now)}
        with open(out_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        status.Name = "lblStatus"
        status.Text = f"已记录 {state['count']} 次"
        status.AccessibleName = f"已记录 {state['count']} 次"

    status = Label()
    status.Name = "lblStatus"
    status.Text = "尚未记录"
    status.SetBounds(200, top + 223, 400, 24)
    btn.Click += on_save
    form.Controls.Add(btn)
    form.Controls.Add(status)

    if args.mode == "hide-target":
        btn.Visible = False
    elif args.mode == "rename-target":
        btn.Text = "已改名按钮"
    elif args.mode == "swap-target":
        # A different, same-control-type sibling now occupies the recorded position.
        # SAFETY: a replay must fail (strict anchor lost), never invoke this one.
        btn.Name = "btnClear"
        btn.Text = "清空内容"

    def on_shown(_sender, _ev):
        try:
            ready = {"hwnd": int(form.Handle.ToInt64()), "title": form.Text, "mode": args.mode, "pid": int(form.HandleProcessId) if False else None}
        except Exception:
            ready = {"hwnd": 0, "title": form.Text, "mode": args.mode}
        ready_path.write_text(json.dumps(ready, ensure_ascii=False), encoding="utf-8")
        if not args.no_focus:
            try:
                form.Activate()
                content.Focus()
            except Exception:
                pass

    form.Shown += on_shown
    Application.Run(form)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover
        print(f"fixture error: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
