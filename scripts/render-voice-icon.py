"""Render DictaScript's desktop and taskbar icon. Uses the same palette and
five-bar motif as the mini control; no font, browser or network dependency.

Run with src-python/.venv/Scripts/python.exe -B scripts/render-voice-icon.py
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1] / 'desktop-agent'
SIZES = (16, 20, 24, 28, 32, 36, 40, 48, 56, 60, 64, 72, 80, 96, 128, 160, 192, 256)


def gradient(t, stops):
    offsets, colors = zip(*stops)
    rgb = np.array([list(bytes.fromhex(c)) for c in colors])
    return np.stack([np.interp(t, offsets, channel) for channel in rgb.T], axis=-1)


def render(side: int) -> Image.Image:
    # Work in units of one diameter, evaluating the curves at pixel centres.
    # Supersample each size separately instead of scaling the 256px raster.
    scale = 12 if side <= 48 else 4
    n = side * scale
    u = (np.arange(n, dtype=np.float32) + .5) / n
    x, y = np.meshgrid(u, u)
    r = np.hypot(x - .5, y - .5)
    radius = .5 - (0 if side <= 24 else .012)
    body = gradient(np.hypot(x - .37, y - .05), [
        (0, '3b526e'), (.34, '1c304c'), (.66, '101d38'), (1, '070d27')])
    # Two overlapping swells with a thin illuminated crest. Keep a broad
    # band of colour at 16px so the shape survives Explorer's small view.
    crest = .715 + .072 * np.cos(2 * np.pi * (x - .345)) - .09 * (x - .5)
    crest -= .18 * np.maximum(0, 1 - x / .22) ** 2
    wave = gradient(x, [(0, '4ffbe2'), (.25, '40d7ff'), (.59, '6389ff'),
                        (.82, '9476ff'), (1, 'd5a5ff')])
    depth = y - crest
    body = np.where((depth > -.065)[..., None], body + 29 * np.clip((depth[..., None] + .065) / .065, 0, 1), body)
    body = np.where((depth >= 0)[..., None], wave, body)
    lower = crest + (.152 if side <= 24 else .112) + .036 * np.cos(5.6 * x)
    bed = gradient(x + .6 * (y - .75), [(0, '1175ab'), (.5, '2a4494'), (.91, '483487'), (1.1, '9955da')])
    body = np.where((y > lower)[..., None], bed, body)
    if side >= 32:
        body = np.where(((depth > 0) & (depth < .012))[..., None], .37 * wave + .63 * 255, body)
    rim = gradient(x + .22 * y, [(0, '67f3ea'), (.38, '80b7fa'), (.73, '7385cb'), (1.2, 'b99cff')])
    rim_width = max(.012, .65 / side)
    body = np.where((r > radius - rim_width)[..., None], rim, body)
    img = Image.fromarray(np.clip(body, 0, 255).astype('uint8'))
    img.putalpha(Image.fromarray(np.where(r <= radius, 255, 0).astype('uint8')))

    # Optical sizing: five non-touching strokes with a full-pixel gap even
    # at 16px. Round the bars themselves rather than scaling a round-ended
    # rectangle vertically, which would flatten the caps of shorter bars.
    pen = ImageDraw.Draw(img)
    if side <= 24:
        width = 1 if side == 16 else 2
        step = 2 if side == 16 else 3
    else:
        width, step = side * .069, side * .116
    for idx, height in enumerate((.165, .306, .427, .265, .155)):
        cx = side * .5 + (idx - 2) * step
        x0 = cx - width / 2
        if side <= 24:
            x0 = int(x0 + .5)
        cy = side * .444
        half = max(width / 2, height * side / 2)
        box = (round(x0 * scale), round((cy - half) * scale),
               round((x0 + width) * scale) - 1, round((cy + half) * scale) - 1)
        pen.rounded_rectangle(box, radius=round(width * scale / 2), fill='#f1fbff')
    return img.resize((side, side), Image.Resampling.LANCZOS)


def main():
    frames = [render(side) for side in SIZES]
    for folder in ('assets', 'web'):
        frames[-1].save(ROOT / folder / 'voice-assistant.png')
    ico = ROOT / 'assets' / 'voice-assistant.ico'
    frames[-1].save(ico, sizes=[frame.size for frame in frames], append_images=frames[:-1])
    with Image.open(ico) as pack:
        assert pack.ico.sizes() == {im.size for im in frames}
        for im in frames:
            assert pack.ico.getimage(im.size).tobytes() == im.tobytes(), im.size
    print(f'{len(frames)} sizes verified: {ico}')


if __name__ == '__main__':
    main()
