# -*- coding: utf-8 -*-
"""Voice-assistant window/taskbar icon helper (Windows, pure ctypes; no LGPL tray lib)."""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

VOICE_NAME = 'DictaScript 语音助手'
CLI_STEM = 'DictaScript-Voice-CLI'
VOICE_APP_ID = 'DictaScript.VoiceAssistant'
_HICONS: list[int] = []


def set_app_identity() -> bool:
    """Set this GUI's taskbar identity before the first native window exists."""
    if sys.platform != 'win32':
        return False
    try:
        assign = ctypes.WinDLL('shell32').SetCurrentProcessExplicitAppUserModelID
        assign.argtypes = [wintypes.LPCWSTR]
        assign.restype = ctypes.c_long
        return assign(VOICE_APP_ID) == 0
    except (AttributeError, OSError):
        return False


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def icon_png_path() -> Path:
    return _base_dir() / "assets" / "voice-assistant.png"


def icon_ico_path() -> Path:
    return _base_dir() / "assets" / "voice-assistant.ico"


def apply_window_icon(hwnd: int) -> bool:
    """Set WM_SETICON big/small on a top-level window (taskbar/Alt+Tab icon)."""
    if not hwnd:
        return False
    ico = icon_ico_path()
    if not ico.is_file():
        return False
    try:
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        LR_DEFAULTSIZE = 0x0040
        WM_SETICON = 0x0080
        ICON_SMALL, ICON_BIG = 0, 1
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u32.LoadImageW.restype = wintypes.HANDLE
        big = u32.LoadImageW(None, str(ico), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        small = u32.LoadImageW(None, str(ico), IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if big:
            _HICONS.append(int(big))
            u32.SendMessageW(wintypes.HWND(hwnd), WM_SETICON, ICON_BIG, big)
        if small:
            _HICONS.append(int(small))
            u32.SendMessageW(wintypes.HWND(hwnd), WM_SETICON, ICON_SMALL, small)
        return bool(big or small)
    except Exception:
        return False
