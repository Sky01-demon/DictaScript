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
        from .platform_utils import get_app_data_dir
        optional_dir = os.path.join(get_app_data_dir(), "python-modules")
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


def _image_size(raw: bytes) -> tuple[int, int]:
    """读出图像的像素宽高（用于把 OCR 的归一化坐标换算成像素）。"""
    try:
        from Foundation import NSData
        from AppKit import NSBitmapImageRep
        data = NSData.dataWithBytes_length_(raw, len(raw))
        rep = NSBitmapImageRep.imageRepWithData_(data)
        if rep is not None:
            w, h = int(rep.pixelsWide()), int(rep.pixelsHigh())
            if w > 0 and h > 0:
                return w, h
    except Exception:
        pass
    return 0, 0


def _macos_vision_ocr(raw: bytes, language: str = "chi_sim+eng") -> dict[str, Any]:
    """macOS 原生 Vision OCR（零额外依赖，走系统 /System/Library/Frameworks/Vision.framework）。"""
    import objc
    from Foundation import NSData

    objc.loadBundle("Vision", globals(), bundle_path="/System/Library/Frameworks/Vision.framework")
    request_cls = objc.lookUpClass("VNRecognizeTextRequest")
    handler_cls = objc.lookUpClass("VNImageRequestHandler")

    data = NSData.dataWithBytes_length_(raw, len(raw))
    req = request_cls.alloc().init()
    # 0 = accurate, 1 = fast
    req.setRecognitionLevel_(0)
    langs = [x for x in ("zh-Hans", "zh-Hant", "en-US") if True]
    try:
        req.setRecognitionLanguages_(langs)
    except Exception:
        pass
    handler = handler_cls.alloc().initWithData_options_(data, None)
    handler.performRequests_error_([req], None)
    observations = req.results() or []
    lines: list[str] = []
    items: list[dict[str, Any]] = []
    # 读出图像像素尺寸，把 Vision 的归一化坐标换算成像素坐标
    img_w, img_h = _image_size(raw)
    for obs in observations:
        try:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            txt = str(cands[0].string())
            lines.append(txt)
            try:
                bb = obs.boundingBox()
                nx, ny = float(bb.origin.x), float(bb.origin.y)
                nw, nh = float(bb.size.width), float(bb.size.height)
            except Exception:
                nx = ny = nw = nh = 0.0
            # Vision 原点在左下角、归一化到 0-1；这里转成左上角原点的像素坐标
            px = nx * img_w
            py = (1.0 - (ny + nh)) * img_h
            pw = nw * img_w
            ph = nh * img_h
            items.append({
                "text": txt,
                "x": int(round(px + pw / 2.0)), "y": int(round(py + ph / 2.0)),
                "left": int(round(px)), "top": int(round(py)),
                "width": int(round(pw)), "height": int(round(ph)),
            })
        except Exception:
            continue
    text = "\n".join(lines).strip()
    return {"ok": bool(text), "text": text, "confidence": 0, "engine": "macos-vision",
            "lines": len(lines), "items": items}


def ocr_image(image_base64: str, language: str = "chi_sim+eng") -> dict[str, Any]:
    """Run OCR on an image data URL / base64 image bytes.

    Windows: ddddocr (optional add-on, original behaviour).
    macOS: native Vision framework via objc (no extra install needed).
    """
    started = time.time()
    try:
        raw = _bytes_from_data(image_base64)
        if not raw:
            return {"ok": False, "text": "", "confidence": 0, "error": "图片为空"}
        if sys.platform == "darwin":
            try:
                res = _macos_vision_ocr(raw, language)
                res["elapsedMs"] = int((time.time() - started) * 1000)
                return res
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "text": "", "confidence": 0, "engine": "macos-vision",
                        "error": f"Vision OCR 失败：{type(exc).__name__}: {str(exc)[:300]}"}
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
    if sys.platform == "darwin":
        try:
            import objc  # noqa: F401
            return True
        except Exception:
            return False
    try:
        with _LOCK:
            _engine()
        return True
    except Exception:
        return False
