#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Loopback-only mock local VLM + ASR server for desktop-agent tests.

Binds 127.0.0.1 only. Implements:
  POST /v1/chat/completions        (OpenAI-compatible vision)
  POST /api/chat                   (Ollama vision)
  POST /v1/audio/transcriptions    (local whisper endpoint)
  GET  /health

The mock does NOT understand images; it returns the configured plan. It exists
to verify the full local pipeline (screenshot in memory → loopback HTTP →
validated plan → confirm/stop → real mouse click) without a real local VLM.
"""
from __future__ import annotations

import argparse
import base64
import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DEFAULT_PLAN = {"say": "点击【点我】按钮", "actions": [{"action": "click", "x": 640, "y": 432, "clicks": 1}]}


class MockState:
    def __init__(self, plan: dict[str, Any] | None = None, *, delay_ms: int = 0, transcript: str = "向下滚动 3 格"):
        self.lock = threading.Lock()
        self.plan: dict[str, Any] = plan or DEFAULT_PLAN
        self.delay_ms = delay_ms
        self.transcript = transcript
        self.vision_calls: list[dict[str, Any]] = []
        self.asr_calls: list[dict[str, Any]] = []
        self.fail_vision = False


def make_handler(state: MockState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # silence default stderr spam
            return

        def _json(self, code: int, obj: Any) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                # Client cancelled while the (delayed) mock VLM was still "thinking" — expected in takeover/stop tests.
                pass

        def _read(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        def do_GET(self):  # noqa: N802
            if self.path == "/health":
                return self._json(200, {"ok": True, "service": "mock-local-vlm", "loopback_only": True})
            return self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            raw = self._read()
            path = self.path.split("?")[0]
            if path == "/v1/chat/completions":
                return self._vision_openai(raw)
            if path == "/api/chat":
                return self._vision_ollama(raw)
            if path == "/v1/audio/transcriptions":
                return self._asr(raw)
            return self._json(404, {"error": "not found"})

        def _vision_common(self, raw: bytes, kind: str) -> tuple[dict[str, Any], int] | None:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                self._json(400, {"error": "bad json"})
                return None
            img_len = 0
            has_jpeg_magic = False
            prompt_text = ""
            if kind == "openai":
                msgs = payload.get("messages") or []
                for m in msgs:
                    c = m.get("content")
                    if isinstance(c, list):
                        for part in c:
                            if isinstance(part, dict):
                                if part.get("type") == "text":
                                    prompt_text += str(part.get("text") or "")
                                elif part.get("type") == "image_url":
                                    url = str((part.get("image_url") or {}).get("url") or "")
                                    if url.startswith("data:image/jpeg;base64,"):
                                        data = base64.b64decode(url.split(",", 1)[1])
                                        img_len = len(data)
                                        has_jpeg_magic = data[:2] == b"\xff\xd8"
                    elif isinstance(c, str):
                        prompt_text += c
            else:
                for m in payload.get("messages") or []:
                    if isinstance(m.get("content"), str):
                        prompt_text += m["content"]
                    for im in (m.get("images") or []):
                        try:
                            data = base64.b64decode(im)
                            img_len = len(data)
                            has_jpeg_magic = data[:2] == b"\xff\xd8"
                        except Exception:
                            pass
            with state.lock:
                delay = state.delay_ms
                fail = state.fail_vision
                plan = state.plan
                state.vision_calls.append({
                    "ts": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "path": self.path,
                    "model": payload.get("model"), "image_bytes": img_len, "jpeg_magic": has_jpeg_magic,
                    "prompt_chars": len(prompt_text), "prompt_has_instruction": ("用户指令" in prompt_text or "instruction" in prompt_text.lower()),
                    "remote": self.client_address[0],
                })
            if delay > 0:
                time.sleep(delay / 1000.0)
            if fail:
                self._json(500, {"error": "mock model failure"})
                return None
            return plan, img_len

        def _vision_openai(self, raw: bytes) -> None:
            common = self._vision_common(raw, "openai")
            if common is None:
                return
            plan, _ = common
            text = json.dumps(plan, ensure_ascii=False)
            self._json(200, {
                "id": "chatcmpl-mock", "object": "chat.completion", "model": "mock-vlm",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            })

        def _vision_ollama(self, raw: bytes) -> None:
            common = self._vision_common(raw, "ollama")
            if common is None:
                return
            plan, _ = common
            text = json.dumps(plan, ensure_ascii=False)
            self._json(200, {"model": "mock-vlm", "message": {"role": "assistant", "content": text}, "done": True})

        def _asr(self, raw: bytes) -> None:
            with state.lock:
                state.asr_calls.append({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "bytes": len(raw), "remote": self.client_address[0], "path": self.path})
                text = state.transcript
            self._json(200, {"text": text})

    return Handler


class MockServer:
    def __init__(self, plan: dict[str, Any] | None = None, *, delay_ms: int = 0, transcript: str = "向下滚动 3 格", port: int = 0):
        self.state = MockState(plan, delay_ms=delay_ms, transcript=transcript)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", int(port)), make_handler(self.state))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread: threading.Thread | None = None

    def start(self) -> "MockServer":
        self._thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass

    # convenience
    @property
    def vision_calls(self):
        return self.state.vision_calls

    @property
    def asr_calls(self):
        return self.state.asr_calls

    def set_plan(self, plan: dict[str, Any]) -> None:
        with self.state.lock:
            self.state.plan = plan

    def set_delay(self, ms: int) -> None:
        with self.state.lock:
            self.state.delay_ms = ms

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def main() -> int:
    ap = argparse.ArgumentParser(description="Mock loopback local VLM/ASR server (127.0.0.1 only)")
    ap.add_argument("--port", type=int, default=18435)
    ap.add_argument("--plan-file", default="", help="JSON plan file; default click center-ish")
    ap.add_argument("--delay-ms", type=int, default=0)
    ap.add_argument("--transcript", default="向下滚动 3 格")
    args = ap.parse_args()
    plan = DEFAULT_PLAN
    if args.plan_file:
        plan = json.loads(Path(args.plan_file).read_text(encoding="utf-8"))
    srv = MockServer(plan, delay_ms=args.delay_ms, transcript=args.transcript, port=args.port)
    srv.start()
    print(f"mock local VLM/ASR listening on {srv.url} (127.0.0.1 only)", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
