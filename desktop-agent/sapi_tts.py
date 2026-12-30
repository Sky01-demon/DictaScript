# -*- coding: utf-8 -*-
"""Optional local SAPI speech feedback (r23) — dedicated serial daemon thread.

Callers only enqueue text; the SAPI COM object is created and used exclusively
inside one daemon thread. The desktop UI pauses microphone re-listening while
a speech job is outstanding to prevent the assistant from hearing itself.
"""
from __future__ import annotations

import queue
import threading
from typing import Callable

_QUEUE: "queue.Queue[tuple[str, Callable[[], None] | None]]" = queue.Queue()
_THREAD: threading.Thread | None = None
_LOCK = threading.Lock()
_STATE = {"last_error": "", "spoken": 0, "last_text_len": 0}


def _thread_main() -> None:
    voice = None
    try:
        import pythoncom  # type: ignore
        pythoncom.CoInitialize()
    except Exception:
        pass
    try:
        import win32com.client  # type: ignore
        voice = win32com.client.Dispatch("SAPI.SpVoice")
    except Exception as exc:  # noqa: BLE001
        _STATE["last_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        voice = None
    while True:
        text, done = _QUEUE.get()
        try:
            if voice is not None and text:
                try:
                    voice.Speak(text, 0)  # synchronous inside this dedicated thread
                    _STATE["spoken"] += 1
                    _STATE["last_text_len"] = len(text)
                except Exception as exc:  # noqa: BLE001
                    _STATE["last_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        finally:
            if done is not None:
                try:
                    done()
                except Exception:
                    pass
            _QUEUE.task_done()


def _ensure() -> None:
    global _THREAD
    with _LOCK:
        if _THREAD is None or not _THREAD.is_alive():
            _THREAD = threading.Thread(target=_thread_main, name="dictascript-sapi-tts", daemon=True)
            _THREAD.start()


def speak(text: str, on_done: Callable[[], None] | None = None) -> bool:
    s = " ".join(str(text or "").split())[:300]
    if not s:
        if on_done:
            try:
                on_done()
            except Exception:
                pass
        return False
    try:
        _ensure()
        _QUEUE.put((s, on_done))
        return True
    except Exception as exc:  # noqa: BLE001
        _STATE["last_error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
        if on_done:
            try:
                on_done()
            except Exception:
                pass
        return False


def pending() -> int:
    return int(_QUEUE.unfinished_tasks)


def status() -> dict:
    return {"thread_alive": bool(_THREAD and _THREAD.is_alive()), "pending": pending(),
            "spoken": _STATE["spoken"], "last_error": _STATE["last_error"]}
