"""Per-pixel edge of the circular WebView2 companion on Windows.

The opaque WebView keeps rendering and receiving input in the centre. Its
binary window region ends *under* the solid part of this thin, click-through
layer. Only the desktop compositor knows the background behind the outer edge.
"""
from __future__ import annotations

import ctypes as C
import math
from ctypes import wintypes as W
from functools import lru_cache


@lru_cache(maxsize=8)
def edge_bgra(side: int) -> bytes:
    """Top-down, premultiplied BGRA. Sample boundary pixels, not the whole disc."""
    if not 36 <= side <= 256:
        raise ValueError('Unexpected companion size')
    data = bytearray(4 * side * side)
    radius = side / 2
    # Grid centred on the actual physical pixel. The small inset lets the
    # entire antialiased contour fit inside the original window bounds.
    offsets = [(i + .5) / 16 - .5 for i in range(16)]
    limit = (radius - .25) ** 2
    coverage = {}
    for y in range(side):
        dy = y + .5 - radius
        for x in range(side):
            dx = x + .5 - radius
            depth = radius - math.hypot(dx, dy)
            if depth <= -.5 or depth >= 2.75:
                continue
            if depth < 1:
                # Mirror one octant. Only coverage is symmetric, not the light.
                key = tuple(sorted((abs(dx), abs(dy))))
                if key not in coverage:
                    xs = [(dx + i)**2 for i in offsets]
                    ys = [limit - (dy + j)**2 for j in offsets]
                    hits = sum(a <= b for a in xs for b in ys)
                    coverage[key] = round(255 * hits / 256)
                alpha = coverage[key]
            else:
                # The innermost 1px fades onto the live WebView. All pixels
                # excluded by the inset GDI clip underneath are covered first.
                alpha = round(255 * min(1., 2.75 - depth))
            if not alpha:
                continue
            # A single continuous bevel, no extra halo or hard SVG arc.
            light = .55 - .3 * dx / radius - .15 * dy / radius
            strength = light * min(1., max(0., 2.15 - depth))
            rgb = (22 + 134 * strength, 28 + 143 * strength, 58 + 194 * strength)
            at = 4 * (side * y + x)
            data[at:at+4] = bytes([*(round(v * alpha / 255) for v in reversed(rgb)), alpha])
    return bytes(data)


class _BitmapHeader(C.Structure):
    _fields_ = [('size', W.DWORD), ('width', W.LONG), ('height', W.LONG),
                ('planes', W.WORD), ('bpp', W.WORD), ('compression', W.DWORD),
                ('image_size', W.DWORD), ('xppm', W.LONG), ('yppm', W.LONG),
                ('used', W.DWORD), ('important', W.DWORD)]


class _Blend(C.Structure):
    _fields_ = [('op', C.c_ubyte), ('flags', C.c_ubyte),
                ('opacity', C.c_ubyte), ('format', C.c_ubyte)]


# Keep these prototypes private: pywebview supplies its own ctypes structures.
_u = C.WinDLL('user32', use_last_error=True)
_g = C.WinDLL('gdi32', use_last_error=True)


def _bind(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = result, args
    return fn


_create = _bind(_u, 'CreateWindowExW', W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p)
_destroy = _bind(_u, 'DestroyWindow', W.BOOL, W.HWND)
_visible = _bind(_u, 'IsWindowVisible', W.BOOL, W.HWND)
_iconic = _bind(_u, 'IsIconic', W.BOOL, W.HWND)
_rect = _bind(_u, 'GetWindowRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
_position = _bind(_u, 'SetWindowPos', W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT)
_update = _bind(_u, 'UpdateLayeredWindow', W.BOOL, W.HWND, W.HDC, C.POINTER(W.POINT),
                C.POINTER(W.SIZE), W.HDC, C.POINTER(W.POINT), W.DWORD, C.POINTER(_Blend), W.DWORD)
_make_dc = _bind(_g, 'CreateCompatibleDC', W.HDC, W.HDC)
_delete_dc = _bind(_g, 'DeleteDC', W.BOOL, W.HDC)
_make_bmp = _bind(_g, 'CreateDIBSection', W.HBITMAP, W.HDC, C.POINTER(_BitmapHeader),
                  W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)
_select = _bind(_g, 'SelectObject', W.HGDIOBJ, W.HDC, W.HGDIOBJ)
_delete = _bind(_g, 'DeleteObject', W.BOOL, W.HGDIOBJ)


def _check(value):
    if not value:
        raise C.WinError(C.get_last_error())
    return value


def _upload(hwnd, x, y, side, pixels, *, height=None):
    """The compositor copies the DIB; no bitmap or DC survives the upload."""
    height = side if height is None else height
    if not (0 < side <= 4096 and 0 < height <= 4096) or len(pixels) != side * height * 4:
        raise ValueError('Invalid layered bitmap')
    header = _BitmapHeader(C.sizeof(_BitmapHeader), side, -height, 1, 32)
    bits = C.c_void_p()
    dc = _check(_make_dc(None))
    bmp = old = None
    try:
        bmp = _check(_make_bmp(dc, C.byref(header), 0, C.byref(bits), None, 0))
        C.memmove(_check(bits.value), pixels, len(pixels))
        old = _check(_select(dc, bmp))
        _check(_update(hwnd, None, W.POINT(x, y), W.SIZE(side, height), dc, W.POINT(0, 0),
                       0, _Blend(0, 0, 255, 1), 2))  # AC_SRC_ALPHA / ULW_ALPHA
    finally:
        if old:
            _select(dc, old)
        if bmp:
            _delete(bmp)
        _delete_dc(dc)


class MiniEdge:
    """An owned, non-activating window on the existing WinForms UI thread."""

    # WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
    STYLE = 0x00080000 | 0x20 | 0x80 | 0x08000000

    def __init__(self, form, log):
        self.form = form
        self.log = log
        self.hwnd = self.owner = self.side = 0
        self._handler = self._follow

    def _on_ui(self, fn):
        if self.form.InvokeRequired:
            from System import Action
            self.form.Invoke(Action(fn))
        else:
            fn()

    def attach(self, owner, side):
        pixels = edge_bgra(side)

        def install():
            if self.form.IsDisposed or int(self.form.Handle.ToInt64()) != owner:
                raise RuntimeError('Voice window changed')
            rc = W.RECT()
            _check(_rect(owner, rc))
            # STATIC has no CS_DROPSHADOW, no focus target and no taskbar icon.
            child = _check(_create(self.STYLE, 'STATIC', '', 0x80000000, rc.left, rc.top,
                                   side, side, owner, None, None, None))  # WS_POPUP
            try:
                _upload(child, rc.left, rc.top, side, pixels)
                self.owner, self.hwnd, self.side = owner, child, side
                self.form.Move += self._handler
                self.form.Resize += self._handler
                self.form.VisibleChanged += self._handler
                self._position()
            except Exception:
                self._detach(child)
                raise

        self._on_ui(install)

    def _position(self):
        rc = W.RECT()
        if not self.hwnd or not _rect(self.owner, rc):
            return
        show = (_visible(self.owner) and not _iconic(self.owner) and
                rc.right - rc.left == rc.bottom - rc.top == self.side)
        # A topmost owner keeps this popup above it. Move without activating,
        # resizing, rerasterizing or reordering any other windows.
        flags = 0x0001 | 0x0004 | 0x0010 | (0x0040 if show else 0x0080)
        _check(_position(self.hwnd, None, rc.left, rc.top, 0, 0, flags))

    def _follow(self, *_):
        # Called synchronously during SetWindowPos. Never acquire the worker's
        # geometry lock from here, or a cross-thread move could deadlock.
        try:
            self._position()
        except OSError as exc:
            self.log(f'Miniature edge move failed: {exc}')

    def _detach(self, child):
        self.hwnd = self.owner = self.side = 0
        try:
            self.form.Move -= self._handler
            self.form.Resize -= self._handler
            self.form.VisibleChanged -= self._handler
        finally:
            _destroy(child)

    def close(self):
        if not self.hwnd:
            return
        if self.form.IsDisposed or not self.form.IsHandleCreated:
            # Destroying an owner destroys its owned windows as well.
            self.hwnd = self.owner = self.side = 0
            return
        self._on_ui(lambda: self._detach(self.hwnd))
