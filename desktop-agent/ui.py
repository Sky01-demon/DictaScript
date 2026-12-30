"""Small always-on-top Tk bar for the local-only desktop agent.

Safety UX: vision plans are shown for confirmation by default (Enter = execute,
Esc = cancel/stop). The bar hides itself before screenshot capture and before
executing actions so it never covers the target it is about to click.
"""
from __future__ import annotations

import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import tkinter as tk  # noqa: E402
from tkinter import filedialog  # noqa: E402

from actions import _hotkey_down  # noqa: E402
from app_icon import VOICE_NAME, set_app_identity  # noqa: E402
from agent import DesktopAgent, RunHooks  # noqa: E402
from config import LocalOnlyViolation  # noqa: E402
from model_client import VoiceUnavailable, transcribe_wav  # noqa: E402

BG = "#151a21"
BG2 = "#1f2732"
FG = "#e8eef5"
MUTED = "#93a4b8"
ACCENT = "#5264bd"
WARN = "#d29922"
ERR = "#f85149"
FONT = ("Microsoft YaHei UI", 10)
FONT_SMALL = ("Microsoft YaHei UI", 9)
FONT_MONO = ("Consolas", 9)


class UiBridge:
    """Thread-safe calls from the agent worker thread into Tk's main thread."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.q: queue.Queue = queue.Queue()

    def call(self, fn: Callable, *args, **kwargs) -> Any:
        if threading.current_thread() is threading.main_thread():
            return fn(*args, **kwargs)
        ev = threading.Event()
        box: dict[str, Any] = {}
        self.q.put(("call", fn, args, kwargs, ev, box))
        if not ev.wait(timeout=20):
            raise TimeoutError("UI thread did not respond")
        if "exc" in box:
            raise box["exc"]
        return box.get("result")

    def post(self, fn: Callable, *args, **kwargs) -> None:
        self.q.put(("post", fn, args, kwargs, None, None))

    def pump(self) -> None:
        while True:
            try:
                kind, fn, args, kwargs, ev, box = self.q.get_nowait()
            except queue.Empty:
                break
            try:
                res = fn(*args, **kwargs)
                if box is not None:
                    box["result"] = res
            except Exception as exc:  # noqa: BLE001
                if box is not None:
                    box["exc"] = exc
            finally:
                if ev is not None:
                    ev.set()


class DesktopAgentUI:
    def __init__(self, root: tk.Tk, cfg: dict[str, Any]):
        self.root = root
        self.cfg = cfg
        self.bridge = UiBridge(root)
        self.agent: DesktopAgent | None = None
        self.busy = False
        self.voice_busy = False
        self.pending_confirm: dict[str, Any] | None = None
        self.confirm_event = threading.Event()
        self.confirm_decision = False
        self._hotkey_was_down = False
        self._build()
        self.agent = DesktopAgent(cfg, hooks=self._hooks())
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Return>", self._on_return)
        self.root.bind("<Escape>", self._on_escape)
        self.root.after(40, self._pump_loop)
        self.root.after(120, self._poll_hotkey)
        self.entry.focus_set()

    # ---- layout ------------------------------------------------------------
    def _build(self) -> None:
        r = self.root
        r.title(VOICE_NAME)
        r.configure(bg=BG)
        r.resizable(False, False)
        try:
            r.attributes("-topmost", True)
        except Exception:
            pass
        self._sw, self._sh = r.winfo_screenwidth(), r.winfo_screenheight()
        self._width = 880
        self._layout(214)

        head = tk.Frame(r, bg=BG)
        head.pack(fill="x", padx=14, pady=(10, 2))
        tk.Label(head, text=VOICE_NAME, bg=BG, fg=FG, font=("Microsoft YaHei UI", 12, "bold")).pack(side="left")
        tk.Label(head, text="  仅本机：截图/指令不出此电脑 · 模型只连 127.0.0.1 · 默认确认", bg=BG, fg=MUTED, font=FONT_SMALL).pack(side="left")

        row = tk.Frame(r, bg=BG)
        row.pack(fill="x", padx=14, pady=(6, 2))
        self.entry = tk.Entry(row, bg="#0d1117", fg=FG, insertbackground=FG, relief="flat", font=FONT,
                              highlightthickness=1, highlightbackground="#334155", highlightcolor="#9db4ff")
        self.entry.pack(side="left", fill="x", expand=True, ipady=7)
        tk.Button(row, text="发送", command=self._send, bg=ACCENT, fg="white", activebackground="#697bd0", relief="flat",
                  font=FONT, padx=14, cursor="hand2").pack(side="left", padx=(8, 0))
        tk.Button(row, text="语音 WAV", command=self._voice_clicked, bg=BG2, fg=FG, activebackground="#2b3644", relief="flat",
                  font=FONT, padx=10, cursor="hand2").pack(side="left", padx=(6, 0))
        tk.Button(row, text="停止 Esc", command=self._stop, bg="#5a2b2b", fg=FG, activebackground="#7a3838", relief="flat",
                  font=FONT, padx=10, cursor="hand2").pack(side="left", padx=(6, 0))

        self.status_var = tk.StringVar(value="就绪。输入指令，或说“打开计算器 / 向下滚动 3 格 / 点击…”。")
        self.status_label = tk.Label(r, textvariable=self.status_var, bg=BG, fg=MUTED, font=FONT_SMALL, anchor="w", justify="left")
        self.status_label.pack(fill="x", padx=14, pady=(4, 2))

        # confirm panel (hidden until a vision/fast plan needs explicit approval)
        self.confirm_frame = tk.Frame(r, bg=BG2, highlightthickness=1, highlightbackground="#3a4a5c")
        self.confirm_title = tk.Label(self.confirm_frame, text="", bg=BG2, fg=FG, font=FONT, anchor="w", justify="left", wraplength=830)
        self.confirm_title.pack(fill="x", padx=10, pady=(7, 2))
        self.confirm_plan = tk.Label(self.confirm_frame, text="", bg=BG2, fg="#cfe1f3", font=FONT_SMALL, anchor="w", justify="left", wraplength=830)
        self.confirm_plan.pack(fill="x", padx=10, pady=(0, 3))
        btns = tk.Frame(self.confirm_frame, bg=BG2)
        btns.pack(fill="x", padx=10, pady=(0, 7))
        tk.Button(btns, text="执行 (Enter)", command=self._approve, bg=ACCENT, fg="white", activebackground="#697bd0",
                  relief="flat", font=FONT, padx=14, cursor="hand2").pack(side="left")
        tk.Button(btns, text="取消 (Esc)", command=self._reject, bg="#39424f", fg=FG, activebackground="#4c5868",
                  relief="flat", font=FONT, padx=14, cursor="hand2").pack(side="left", padx=(8, 0))
        tk.Label(btns, text="  预览 ≠ 已执行；确认后才会操作电脑", bg=BG2, fg=WARN, font=FONT_SMALL).pack(side="left", padx=(8, 0))

        self.result_var = tk.StringVar(value="")
        self.result_label = tk.Label(r, textvariable=self.result_var, bg=BG, fg="#ced6ff", font=FONT_SMALL, anchor="w", justify="left", wraplength=840)
        self.result_label.pack(fill="x", padx=14, pady=(2, 8))

    def _layout(self, height: int) -> None:
        x = max(0, (self._sw - self._width) // 2)
        y = max(0, self._sh - height - 70)
        self.root.geometry(f"{self._width}x{height}+{x}+{y}")

    # ---- thread bridge / loops --------------------------------------------
    def _pump_loop(self) -> None:
        self.bridge.pump()
        self.root.after(40, self._pump_loop)

    def _poll_hotkey(self) -> None:
        try:
            down = _hotkey_down(str(self.cfg.get("stop_hotkey") or "ctrl+alt+q"))
            if down and not self._hotkey_was_down and (self.busy or self.pending_confirm is not None):
                self._stop()
            self._hotkey_was_down = down
        except Exception:
            pass
        self.root.after(120, self._poll_hotkey)

    # ---- hooks -------------------------------------------------------------
    def _hooks(self) -> RunHooks:
        b = self.bridge
        return RunHooks(
            status=lambda text, kind="info": b.post(self._set_status, text, kind),
            before_capture=lambda: b.call(self._hide_bar),
            after_capture=lambda: b.call(self._show_bar),
            before_execute=lambda: b.call(self._hide_bar),
            after_execute=lambda: b.call(self._show_bar),
            confirm=self._ask_confirm,
            plan=lambda payload: b.post(self._set_plan_preview, payload),
        )

    def _ask_confirm(self, payload: dict[str, Any]) -> bool:
        try:
            self.bridge.call(self._show_confirm, payload)
        except Exception as exc:  # noqa: BLE001
            import traceback
            sys.stderr.write(f"[ui] confirm panel error: {type(exc).__name__}: {exc}\n{traceback.format_exc()[-1200:]}\n")
            sys.stderr.flush()
            return False
        self.confirm_event.wait(timeout=900)
        return bool(self.confirm_decision)

    # ---- UI state helpers (main thread) -----------------------------------
    def _set_status(self, text: str, kind: str = "info") -> None:
        self.status_var.set(text)
        color = {"error": ERR, "cancelled": WARN, "waiting": WARN, "ok": "#b7aeff", "executing": "#8cc8ff", "thinking": "#8cc8ff"}.get(kind, MUTED)
        self.status_label.configure(fg=color)

    def _set_plan_preview(self, payload: dict[str, Any]) -> None:
        # optional informational line; confirmation is shown separately
        pass

    def _hide_bar(self) -> None:
        try:
            self.root.withdraw()
        except Exception:
            pass

    def _show_bar(self) -> None:
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
        except Exception:
            pass

    def _show_confirm(self, payload: dict[str, Any]) -> None:
        self.pending_confirm = payload
        self.confirm_event.clear()
        self.confirm_decision = False
        say = payload.get("say") or "本机模型建议执行以下动作："
        self.confirm_title.configure(text=f"待确认：{say}")
        descs = payload.get("descriptions") or []
        lines = "\n".join(f"  {i + 1}. {d}" for i, d in enumerate(descs)) or "  （没有可执行动作）"
        model = payload.get("model") or {}
        if not isinstance(model, dict):
            model = {}
        route = payload.get("route")
        footer = "\n\n预览（尚未执行）。按 Enter/点「执行」批准；Esc/点「取消」拒绝。"
        if route == "vision":
            footer += f"\n模型：{model.get('provider')} / {model.get('model')}（仅本机）；截图在内存中处理，未上传。"
        elif route == "fast":
            footer += "\n本地快捷指令（未调用模型/未截图）。"
        self.confirm_plan.configure(text=lines + footer)
        self.confirm_frame.pack(fill="x", padx=14, pady=(4, 2))
        self._layout(360)
        self._show_bar()
        try:
            self.root.focus_force()
        except Exception:
            pass

    def _hide_confirm(self) -> None:
        try:
            self.confirm_frame.pack_forget()
        except Exception:
            pass
        self.pending_confirm = None
        self._layout(214)

    def _approve(self) -> None:
        if self.pending_confirm is None:
            return
        self.confirm_decision = True
        self._hide_confirm()
        self._set_status("已确认，开始执行…（Ctrl+Alt+Q / Esc 可急停）", "executing")
        self.confirm_event.set()

    def _reject(self) -> None:
        if self.pending_confirm is None:
            return
        self.confirm_decision = False
        self._hide_confirm()
        self._set_status("已取消（未执行动作）", "cancelled")
        self.confirm_event.set()

    # ---- actions -----------------------------------------------------------
    def _on_return(self, _evt=None):
        if self.pending_confirm is not None:
            self._approve()
            return "break"
        if not self.busy and not self.voice_busy:
            self._send()
        return "break"

    def _on_escape(self, _evt=None):
        if self.pending_confirm is not None:
            self._reject()
        elif self.busy or self.voice_busy:
            self._stop()
        return "break"

    def _stop(self) -> None:
        if self.pending_confirm is not None:
            self._reject()
        try:
            if self.agent:
                self.agent.stop.request_stop("user_stop")
        except Exception:
            pass
        if self.busy:
            self._set_status("正在停止…（若模型仍在返回，其结果会被丢弃）", "cancelled")

    def _send(self) -> None:
        text = self.entry.get().strip()
        if not text or self.busy or self.voice_busy:
            return
        self.entry.delete(0, "end")
        self.result_var.set("")
        self._start_run(text)

    def _start_run(self, text: str) -> None:
        if self.busy or self.agent is None:
            return
        self.busy = True
        self.confirm_event.clear()
        self.confirm_decision = False
        self._hide_confirm()
        self._set_status("正在识别指令…", "thinking")
        th = threading.Thread(target=self._worker_run, args=(text,), name="agent-run", daemon=True)
        th.start()

    def _worker_run(self, text: str) -> None:
        try:
            res = self.agent.run(text, auto_confirm=False, dry_run=False)  # type: ignore[union-attr]
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error_code": "E_UI", "error": f"界面执行异常：{type(exc).__name__}: {str(exc)[:160]}"}
        self.bridge.post(self._on_done, res)

    def _on_done(self, res: dict[str, Any]) -> None:
        self.busy = False
        self.pending_confirm = None
        try:
            self.confirm_frame.pack_forget()
        except Exception:
            pass
        self._layout(214)
        if res.get("error"):
            self._set_status(f"❌ {res.get('error')}", "error")
            self.result_var.set("")
        elif res.get("cancelled"):
            self._set_status(f"⏹ {res.get('say') or '已取消'}（{res.get('stop_reason') or 'stop'}）", "cancelled")
        elif res.get("route") == "stop":
            self._set_status("⏹ 已停止", "cancelled")
        else:
            ex = res.get("execution") or {}
            if res.get("dry_run"):
                self._set_status("预演完成（未执行）", "info")
            elif ex.get("cancelled"):
                self._set_status(f"⏹ 已停止（{ex.get('stop_reason') or 'stop'}）；已执行 {res.get('executed', 0)}/{len(res.get('actions') or [])}", "cancelled")
            else:
                ok = "✅" if res.get("ok") else "⚠️"
                self._set_status(f"{ok} 已完成：{res.get('executed', 0)} 个动作；run_id={res.get('run_id')}；审计：{res.get('audit_file')}", "ok" if res.get("ok") else "error")
        descs = res.get("descriptions") or []
        extra = ("\n" + "\n".join(f"  {i + 1}. {d}" for i, d in enumerate(descs))) if descs and not res.get("error") else ""
        self.result_var.set((res.get("say") or "") + extra)
        try:
            self.entry.focus_set()
        except Exception:
            pass

    # ---- local voice WAV (loopback ASR) -----------------------------------
    def _voice_clicked(self) -> None:
        if self.busy or self.voice_busy:
            return
        path = filedialog.askopenfilename(title="选择本地 WAV 语音文件（仅本机识别）", filetypes=[("WAV 语音", "*.wav"), ("所有文件", "*.*")])
        if not path:
            return
        self.voice_busy = True
        self._set_status("正在本机识别语音（不会上传到云端）…", "thinking")
        threading.Thread(target=self._voice_worker, args=(path,), name="voice-asr", daemon=True).start()

    def _voice_worker(self, path: str) -> None:
        try:
            tr = transcribe_wav(self.cfg, path)
            self.bridge.post(self._voice_ok, tr)
        except Exception as exc:  # noqa: BLE001
            self.bridge.post(self._voice_err, str(exc))

    def _voice_ok(self, tr: dict[str, Any]) -> None:
        self.voice_busy = False
        text = tr.get("text") or ""
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self._set_status(f"本地语音识别完成（{tr.get('elapsed_ms')} ms，{tr.get('endpoint')}）", "info")
        self._send()

    def _voice_err(self, err: str) -> None:
        self.voice_busy = False
        self._set_status(f"本地语音不可用：{err}"[:300], "error")

    def _on_close(self) -> None:
        try:
            if self.agent:
                self.agent.stop.request_stop("window_closed")
        except Exception:
            pass
        self.confirm_event.set()
        try:
            self.root.destroy()
        except Exception:
            pass


def run_ui(cfg: dict[str, Any]) -> int:
    set_app_identity()
    root = tk.Tk()
    DesktopAgentUI(root, cfg)
    root.mainloop()
    return 0
