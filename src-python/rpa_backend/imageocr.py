"""Local OCR via ddddocr for the image.ocr / image.findText components.

Only generic text recognition: no captcha auto-solving, no network uploads.
ddddocr is optional at build time; an unavailable model returns a structured error.
"""
from __future__ import annotations

import base64
import importlib
import io
import os
import sys
import threading
import time
from typing import Any

_ENGINE = None
_LOCK = threading.Lock()


def _engine():
    global _ENGINE
    if _ENGINE is None:
        # Optional add-on: do not bundle ddddocr/onnxruntime/opencv in the core
        # runtime. The user installs these into the shared optional-modules dir
        # with scripts/install_optional_ocr.ps1; load them via importlib so
        # Nuitka does not pick them up into the default runtime.
        appdata = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
        optional_dir = os.path.join(appdata, "free-rpa", "python-modules")
        if optional_dir not in sys.path:
            sys.path.insert(0, optional_dir)
        ddddocr = importlib.import_module("ddddocr")
        # show_ad=False: keep stdout/stderr clean for the JSON-RPC transport.
        _ENGINE = ddddocr.DdddOcr(show_ad=False)
    return _ENGINE


def _bytes_from_data(image_base64: str) -> bytes:
    s = str(image_base64 or "").strip()
    if s.startswith("data:") and "," in s:
        s = s.split(",", 1)[1]
    # Tauri readFile(base64) may have newlines; strip whitespace defensively.
    return base64.b64decode("".join(s.split()))


def ocr_image(image_base64: str, language: str = "chi_sim+eng") -> dict[str, Any]:
    """Run ddddocr classification on an image data URL / base64 image bytes."""
    started = time.time()
    try:
        raw = _bytes_from_data(image_base64)
        if not raw:
            return {"ok": False, "text": "", "confidence": 0, "error": "图片为空"}
        with _LOCK:
            engine = _engine()
            text = engine.classification(raw)
        return {
            "ok": True,
            "text": str(text or ""),
            "confidence": 0,  # ddddocr classification has no calibrated confidence
            "engine": "ddddocr",
            "elapsedMs": int((time.time() - started) * 1000),
        }
    except Exception as exc:  # noqa: BLE001
        msg = f"{type(exc).__name__}: {str(exc)[:300]}"
        if "ddddocr" in str(exc) or "onnxruntime" in str(exc):
            msg = "未安装可选 OCR 组件（ddddocr/onnxruntime）。请运行 scripts/install_optional_ocr.ps1 安装后重启 DictaScript。原始错误：" + msg
        return {
            "ok": False, "text": "", "confidence": 0, "engine": "ddddocr",
            "error": msg,
        }


def ocr_available() -> bool:
    try:
        with _LOCK:
            _engine()
        return True
    except Exception:
        return False
