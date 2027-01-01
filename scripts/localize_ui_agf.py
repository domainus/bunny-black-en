#!/usr/bin/env python3
"""Localize all Japanese UI .agf graphics across chip.vfs and etc.vfs for Bunny Black (v1.11).

Preserves exact (w, h) dimensions, original 116-byte AGF header, multi-state button
layouts, gems, gold borders, parchment textures, and translucency alphas.

Public API:
    generate_localized_agfs(game_dir: Path, out_dir: Path | None = None) -> dict[str, bytes]

CLI:
    python3 scripts/localize_ui_agf.py --out-dir work/ui_agf_out --qa-dir work/ui_agf_qa
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aoi_codec


# ---------------------------------------------------------------------------
# 1. Font Management & Crisp Bitmap Fallback
# ---------------------------------------------------------------------------

FONT_CANDIDATES: dict[str, list[str]] = {
    "sans_bold": [
        "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf",
    ],
    "sans_cond": [
        "/usr/share/fonts/google-noto/NotoSans-CondensedBold.ttf",
        "/usr/share/fonts/dejavu-sans-fonts/DejaVuSansCondensed-Bold.ttf",
        "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
    ],
    "sans_xcond": [
        "/usr/share/fonts/google-noto/NotoSans-ExtraCondensedBold.ttf",
        "/usr/share/fonts/google-noto/NotoSans-CondensedBold.ttf",
        "/usr/share/fonts/dejavu-sans-fonts/DejaVuSansCondensed-Bold.ttf",
    ],
    "sans_semi": [
        "/usr/share/fonts/google-noto/NotoSans-SemiBold.ttf",
        "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
    ],
    "serif_bold": [
        "/usr/share/fonts/google-noto/NotoSerif-Bold.ttf",
        "/usr/share/fonts/dejavu-serif-fonts/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
    ],
    "serif_cond": [
        "/usr/share/fonts/google-noto/NotoSerif-CondensedBold.ttf",
        "/usr/share/fonts/google-noto/NotoSerif-Bold.ttf",
        "/usr/share/fonts/google-noto/NotoSans-CondensedBold.ttf",
    ],
}

_FONT_PATH_CACHE: dict[str, str] = {}
_FONT_OBJ_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def _resolve_font_path(family: str) -> str:
    if family not in _FONT_PATH_CACHE:
        for p in FONT_CANDIDATES[family]:
            if Path(p).is_file():
                _FONT_PATH_CACHE[family] = p
                break
        else:
            raise FileNotFoundError(f"No TTF font found for family {family!r}: {FONT_CANDIDATES[family]}")
    return _FONT_PATH_CACHE[family]


def get_font(family: str, size: int) -> ImageFont.FreeTypeFont:
    key = (family, size)
    if key not in _FONT_OBJ_CACHE:
        _FONT_OBJ_CACHE[key] = ImageFont.truetype(_resolve_font_path(family), size)
    return _FONT_OBJ_CACHE[key]


_MEASURE_IMG = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
_MEASURE_DRAW = ImageDraw.Draw(_MEASURE_IMG)


def fit_font(
    text: str,
    max_w: int,
    max_h: int,
    family: str = "sans_bold",
    max_size: int = 24,
    min_size: int = 8,
    stroke_w: int = 0,
    allow_condense: bool = True,
) -> ImageFont.FreeTypeFont:
    """Pick largest font that fits inside (max_w, max_h) without clipping."""
    families = [family]
    if allow_condense:
        if family == "sans_bold":
            families = ["sans_bold", "sans_cond", "sans_xcond"]
        elif family == "sans_semi":
            families = ["sans_semi", "sans_cond", "sans_xcond"]
        elif family == "sans_cond":
            families = ["sans_cond", "sans_xcond"]
        elif family == "serif_bold":
            families = ["serif_bold", "serif_cond", "sans_cond"]

    # Try preferred family down to a comfortable size before condensing
    for idx, fam in enumerate(families):
        floor = max(min_size, int(max_size * 0.72)) if idx < len(families) - 1 else min_size
        for sz in range(max_size, floor - 1, -1):
            f = get_font(fam, sz)
            bb = _MEASURE_DRAW.textbbox((0, 0), text, font=f, stroke_width=stroke_w)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            if tw <= max_w and th <= max_h:
                return f
    return get_font(families[-1], min_size)


# Crisp 4x5 pixel bitmap uppercase glyphs for 16x14 status badges (stt_b00..b07)
_PIX4X5: dict[str, list[str]] = {
    "A": [".##.", "#..#", "####", "#..#", "#..#"],
    "B": ["###.", "#..#", "###.", "#..#", "###."],
    "C": [".###", "#...", "#...", "#...", ".###"],
    "D": ["###.", "#..#", "#..#", "#..#", "###."],
    "E": ["####", "#...", "###.", "#...", "####"],
    "F": ["####", "#...", "###.", "#...", "#..."],
    "K": ["#..#", "#.#.", "##..", "#.#.", "#..#"],
    "L": ["#...", "#...", "#...", "#...", "####"],
    "N": ["#..#", "##.#", "#.##", "#..#", "#..#"],
    "P": ["###.", "#..#", "###.", "#...", "#..."],
    "R": ["###.", "#..#", "###.", "#.#.", "#..#"],
    "S": [".###", "#...", ".##.", "...#", "###."],
    "T": ["####", ".#..", ".#..", ".#..", ".#.."],
    "W": ["#..#", "#..#", "#.##", "####", "#..#"],
    "Z": ["####", "..#.", ".#..", "#...", "####"],
}

# Even tighter 3x5 glyphs when 3 letters must fit in 14px (3*3 + 2*1 = 11px -> 13px with shadow!)
_PIX3X5: dict[str, list[str]] = {
    "B": ["##.", "#.#", "##.", "#.#", "##."],
    "C": [".##", "#..", "#..", "#..", ".##"],
    "D": ["##.", "#.#", "#.#", "#.#", "##."],
    "E": ["###", "#..", "##.", "#..", "###"],
    "F": ["###", "#..", "##.", "#..", "#.."],
    "K": ["#.#", "#.#", "##.", "#.#", "#.#"],
    "L": ["#..", "#..", "#..", "#..", "###"],
    "N": ["###", "#.#", "#.#", "#.#", "#.#"],
    "P": ["###", "#.#", "###", "#..", "#.."],
    "R": ["##.", "#.#", "##.", "#.#", "#.#"],
    "S": [".##", "#..", ".#.", "..#", "##."],
    "T": ["###", ".#.", ".#.", ".#.", ".#."],
    "W": ["#.#", "#.#", "###", "###", "#.#"],
    "Z": ["###", "..#", ".#.", "#..", "###"],
    "A": [".#.", "#.#", "###", "#.#", "#.#"],
}


def draw_pixel_badge_text(img: Image.Image, text: str, y_top: int = 4) -> None:
    """Draw razor-sharp 3x5 white pixel text with 1px dark shadow onto a tiny badge."""
    W, H = img.size
    gw = 3
    gap = 2
    total_w = len(text) * gw + (len(text) - 1) * gap
    if total_w > W - 2:
        gap = 1
        total_w = len(text) * gw + (len(text) - 1) * gap
    x0 = (W - total_w) // 2
    px = img.load()
    # Dark outline/shadow pass
    for ci, ch in enumerate(text):
        rows = _PIX3X5[ch]
        bx = x0 + ci * (gw + gap)
        for ry, row in enumerate(rows):
            for rx, bit in enumerate(row):
                if bit == "#":
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            if dx == 0 and dy == 0:
                                continue
                            nx, ny = bx + rx + dx, y_top + ry + dy
                            if 0 <= nx < W and 0 <= ny < H:
                                r, g, b, a = px[nx, ny]
                                px[nx, ny] = (r // 4, g // 4, b // 4, a)
    # Crisp white foreground pass
    for ci, ch in enumerate(text):
        rows = _PIX3X5[ch]
        bx = x0 + ci * (gw + gap)
        for ry, row in enumerate(rows):
            for rx, bit in enumerate(row):
                if bit == "#":
                    nx, ny = bx + rx, y_top + ry
                    if 0 <= nx < W and 0 <= ny < H:
                        px[nx, ny] = (255, 255, 255, 255)


# ---------------------------------------------------------------------------
# 2. Core Rendering & Alpha-Safe Compositing Primitives
# ---------------------------------------------------------------------------

def agf_to_rgba(raw: bytes) -> tuple[bytes, Image.Image]:
    hdr, w, h, bgra = aoi_codec.decode_agf(raw)
    img = Image.frombytes("RGBA", (w, h), bgra, "raw", "BGRA")
    return hdr, img


def rgba_to_agf(hdr: bytes, img: Image.Image) -> bytes:
    bgra = img.tobytes("raw", "BGRA")
    return aoi_codec.encode_agf(hdr, bgra)


def draw_text_overlay(
    img: Image.Image,
    box: tuple[int, int, int, int],
    text: str,
    fill: tuple[int, int, int, int] = (255, 255, 255, 255),
    outline: tuple[int, int, int, int] | None = (0, 0, 0, 255),
    stroke_w: int = 2,
    align: str = "center",
    family: str = "sans_bold",
    max_size: int = 22,
    min_size: int = 8,
    glow: tuple[tuple[int, int, int, int], float] | None = None,
    shadow: tuple[int, int, tuple[int, int, int, int]] | None = None,
    pad_x: int = 2,
    pad_y: int = 1,
    valign: str = "center",
    allow_condense: bool = True,
) -> None:
    """Alpha-composite crisp outlined/glowing auto-fit text inside `box` (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = box
    bw = max(4, (x1 - x0) - 2 * pad_x)
    bh = max(4, (y1 - y0) - 2 * pad_y)
    sw = stroke_w if outline is not None else 0
    font = fit_font(
        text, bw, bh, family=family, max_size=max_size, min_size=min_size,
        stroke_w=sw, allow_condense=allow_condense,
    )
    bb = _MEASURE_DRAW.textbbox((0, 0), text, font=font, stroke_width=sw)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]

    if align == "left":
        tx = x0 + pad_x - bb[0]
    elif align == "right":
        tx = x1 - pad_x - tw - bb[0]
    else:
        tx = x0 + ((x1 - x0) - tw) // 2 - bb[0]

    if valign == "top":
        ty = y0 + pad_y - bb[1]
    elif valign == "bottom":
        ty = y1 - pad_y - th - bb[1]
    else:
        ty = y0 + ((y1 - y0) - th) // 2 - bb[1]

    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))

    if glow is not None:
        g_col, g_rad = glow
        gl = Image.new("RGBA", img.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(gl)
        gd.text((tx, ty), text, font=font, fill=g_col, stroke_width=max(2, sw + 1), stroke_fill=g_col)
        gl = gl.filter(ImageFilter.GaussianBlur(radius=g_rad))
        overlay.alpha_composite(gl)

    od = ImageDraw.Draw(overlay)
    if shadow is not None:
        sdx, sdy, scol = shadow
        od.text((tx + sdx, ty + sdy), text, font=font, fill=scol)

    if outline is not None and sw > 0:
        od.text((tx, ty), text, font=font, fill=fill, stroke_width=sw, stroke_fill=outline)
    else:
        od.text((tx, ty), text, font=font, fill=fill)

    img.alpha_composite(overlay)


def draw_multiline_overlay(
    img: Image.Image,
    box: tuple[int, int, int, int],
    lines: list[str],
    fill: tuple[int, int, int, int] = (255, 255, 255, 255),
    outline: tuple[int, int, int, int] | None = (0, 0, 0, 255),
    stroke_w: int = 2,
    align: str = "center",
    family: str = "sans_bold",
    max_size: int = 16,
    min_size: int = 8,
    line_gap: int = 2,
    glow: tuple[tuple[int, int, int, int], float] | None = None,
) -> None:
    x0, y0, x1, y1 = box
    n = len(lines)
    if n == 1:
        draw_text_overlay(img, box, lines[0], fill=fill, outline=outline, stroke_w=stroke_w,
                          align=align, family=family, max_size=max_size, min_size=min_size, glow=glow)
        return
    bw = max(4, (x1 - x0) - 4)
    bh = max(4, ((y1 - y0) - line_gap * (n - 1) - 2) // n)
    sw = stroke_w if outline is not None else 0
    # Use a uniform font size that fits the widest line
    widest = max(lines, key=len)
    font = fit_font(widest, bw, bh, family=family, max_size=max_size, min_size=min_size, stroke_w=sw)
    # Also verify every line fits bw
    while font.size > min_size:
        ok = True
        for ln in lines:
            bb = _MEASURE_DRAW.textbbox((0, 0), ln, font=font, stroke_width=sw)
            if (bb[2] - bb[0]) > bw or (bb[3] - bb[1]) > bh:
                ok = False
                break
        if ok:
            break
        font = get_font("sans_cond", font.size - 1)

    bbs = [_MEASURE_DRAW.textbbox((0, 0), ln, font=font, stroke_width=sw) for ln in lines]
    hs = [bb[3] - bb[1] for bb in bbs]
    total_h = sum(hs) + line_gap * (n - 1)
    cy = y0 + ((y1 - y0) - total_h) // 2

    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    if glow is not None:
        g_col, g_rad = glow
        gl = Image.new("RGBA", img.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(gl)
        ty_cur = cy
        for ln, bb, lh in zip(lines, bbs, hs):
            tw = bb[2] - bb[0]
            tx = (x0 + 2 - bb[0]) if align == "left" else (x0 + ((x1 - x0) - tw) // 2 - bb[0])
            gd.text((tx, ty_cur - bb[1]), ln, font=font, fill=g_col, stroke_width=max(2, sw + 1), stroke_fill=g_col)
            ty_cur += lh + line_gap
        overlay.alpha_composite(gl.filter(ImageFilter.GaussianBlur(radius=g_rad)))

    od = ImageDraw.Draw(overlay)
    ty_cur = cy
    for ln, bb, lh in zip(lines, bbs, hs):
        tw = bb[2] - bb[0]
        tx = (x0 + 2 - bb[0]) if align == "left" else (x0 + ((x1 - x0) - tw) // 2 - bb[0])
        if outline is not None and sw > 0:
            od.text((tx, ty_cur - bb[1]), ln, font=font, fill=fill, stroke_width=sw, stroke_fill=outline)
        else:
            od.text((tx, ty_cur - bb[1]), ln, font=font, fill=fill)
        ty_cur += lh + line_gap

    img.alpha_composite(overlay)


# ---------------------------------------------------------------------------
# 3. Smart Background Wiping Primitives (Exact Gradient / Texture Preservation)
# ---------------------------------------------------------------------------

def _col_roughness(px, x: int, y0: int, y1: int) -> int:
    total = 0
    prev = px[x, y0]
    for y in range(y0 + 1, y1):
        cur = px[x, y]
        total += abs(cur[0] - prev[0]) + abs(cur[1] - prev[1]) + abs(cur[2] - prev[2]) + abs(cur[3] - prev[3])
        prev = cur
    return total


def _row_roughness(px, y: int, x0: int, x1: int) -> int:
    total = 0
    prev = px[x0, y]
    for x in range(x0 + 1, x1):
        cur = px[x, y]
        total += abs(cur[0] - prev[0]) + abs(cur[1] - prev[1]) + abs(cur[2] - prev[2]) + abs(cur[3] - prev[3])
        prev = cur
    return total


def wipe_vertical_gradient(
    img: Image.Image,
    box: tuple[int, int, int, int],
    sample_x: int | None = None,
    ref_img: Image.Image | None = None,
    ref_box_y0: int | None = None,
) -> tuple[int, int, int, int]:
    """Wipe `box` (x0, y0, x1, y1) with a clean vertical gradient column.
    Returns the average middle-row RGBA of the sampled gradient (useful for glow color).
    """
    x0, y0, x1, y1 = box
    src = ref_img if ref_img is not None else img
    spx = src.load()
    dpx = img.load()
    sy0 = ref_box_y0 if ref_box_y0 is not None else y0
    sy1 = sy0 + (y1 - y0)

    if sample_x is not None:
        best_x = sample_x
    else:
        # Pick the column in [x0, x1) with the smallest vertical roughness (guaranteed text-free!)
        best_x = min(range(x0, x1), key=lambda x: _col_roughness(spx, x, sy0, sy1))

    # Copy column best_x across [x0, x1)
    for dy in range(y1 - y0):
        c = spx[best_x, sy0 + dy]
        y = y0 + dy
        for x in range(x0, x1):
            dpx[x, y] = c
    return spx[best_x, sy0 + (y1 - y0) // 2]


def wipe_horizontal_gradient(
    img: Image.Image,
    box: tuple[int, int, int, int],
    sample_y: int | None = None,
    ref_img: Image.Image | None = None,
) -> tuple[int, int, int, int]:
    """Wipe `box` (x0, y0, x1, y1) by repeating the cleanest horizontal row vertically."""
    x0, y0, x1, y1 = box
    src = ref_img if ref_img is not None else img
    spx = src.load()
    dpx = img.load()
    if sample_y is not None:
        best_y = sample_y
    else:
        cand = list(range(y0, min(y1, y0 + 5))) + list(range(max(y0, y1 - 5), y1))
        best_y = min(cand, key=lambda y: _row_roughness(spx, y, x0, x1))

    row = [spx[x, best_y] for x in range(x0, x1)]
    for y in range(y0, y1):
        for i, c in enumerate(row):
            dpx[x0 + i, y] = c
    return row[len(row) // 2]


def wipe_bevel_bilinear(img: Image.Image, box: tuple[int, int, int, int]) -> None:
    """Smoothly reconstruct a faceted gem/bevel interior from its 4 clean outer edges."""
    x0, y0, x1, y1 = box
    px = img.load()
    w = x1 - x0
    h = y1 - y0
    if w <= 2 or h <= 2:
        return
    # Sample top, bottom, left, right clean edge strips just outside the wiped box
    top = [px[x, y0] for x in range(x0, x1)]
    bot = [px[x, y1 - 1] for x in range(x0, x1)]
    left = [px[x0, y] for y in range(y0, y1)]
    right = [px[x1 - 1, y] for y in range(y0, y1)]

    # Coons patch bilinear interpolation preserves BOTH vertical & diagonal gem shading!
    tl, tr = top[0], top[-1]
    bl, br = bot[0], bot[-1]
    for dy in range(1, h - 1):
        v = dy / (h - 1)
        lv = left[dy]
        rv = right[dy]
        for dx in range(1, w - 1):
            u = dx / (w - 1)
            tv = top[dx]
            bv = bot[dx]
            rgba = []
            for c in range(4):
                # Coons patch: linear_x + linear_y - bilinear_corners
                lx = lv[c] * (1 - u) + rv[c] * u
                ly = tv[c] * (1 - v) + bv[c] * v
                bi = (
                    tl[c] * (1 - u) * (1 - v)
                    + tr[c] * u * (1 - v)
                    + bl[c] * (1 - u) * v
                    + br[c] * u * v
                )
                val = int(round(lx + ly - bi))
                rgba.append(max(0, min(255, val)))
            px[x0 + dx, y0 + dy] = tuple(rgba)


def wipe_parchment_patch(
    img: Image.Image,
    dst_box: tuple[int, int, int, int],
    src_box: tuple[int, int, int, int],
) -> None:
    """Copy clean textured parchment from `src_box` into `dst_box` (tiling if needed)."""
    dx0, dy0, dx1, dy1 = dst_box
    sx0, sy0, sx1, sy1 = src_box
    sw, sh = sx1 - sx0, sy1 - sy0
    px = img.load()
    # Read source patch first in case src and dst overlap
    patch = [[px[sx0 + x, sy0 + y] for x in range(sw)] for y in range(sh)]
    for y in range(dy0, dy1):
        row = patch[(y - dy0) % sh]
        for x in range(dx0, dx1):
            px[x, y] = row[(x - dx0) % sw]


def erase_dark_text_preserve_art(
    img: Image.Image,
    box: tuple[int, int, int, int],
    dark_thresh: int = 185,
    dilate: int = 1,
) -> None:
    """Erase dark text pixels inside `box` while preserving pale background artwork/flourishes."""
    x0, y0, x1, y1 = box
    px = img.load()
    w, h = x1 - x0, y1 - y0
    mask = [[False] * w for _ in range(h)]
    for dy in range(h):
        for dx in range(w):
            r, g, b, a = px[x0 + dx, y0 + dy]
            if a > 128 and (r + g + b) // 3 < dark_thresh:
                mask[dy][dx] = True

    # Dilate mask by `dilate` px to catch anti-aliased fringes
    for _ in range(dilate):
        nxt = [row[:] for row in mask]
        for dy in range(h):
            for dx in range(w):
                if mask[dy][dx]:
                    for oy in (-1, 0, 1):
                        for ox in (-1, 0, 1):
                            ny, nx = dy + oy, dx + ox
                            if 0 <= ny < h and 0 <= nx < w:
                                nxt[ny][nx] = True
        mask = nxt

    # Fill masked pixels by blending nearest unmasked left/right/top/bottom clean pixels
    orig = [[px[x0 + dx, y0 + dy] for dx in range(w)] for dy in range(h)]
    for dy in range(h):
        for dx in range(w):
            if not mask[dy][dx]:
                continue
            samples: list[tuple[float, tuple[int, int, int, int]]] = []
            # Search up/down/left/right
            for step_x, step_y in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                cx, cy = dx + step_x, dy + step_y
                dist = 1
                while 0 <= cx < w and 0 <= cy < h and dist < 24:
                    if not mask[cy][cx]:
                        samples.append((1.0 / dist, orig[cy][cx]))
                        break
                    cx += step_x
                    cy += step_y
                    dist += 1
            if samples:
                wsum = sum(wt for wt, _ in samples)
                rgba = tuple(
                    int(round(sum(wt * col[c] for wt, col in samples) / wsum))
                    for c in range(4)
                )
                px[x0 + dx, y0 + dy] = rgba


def dominant_accent_color(img: Image.Image, box: tuple[int, int, int, int] | None = None) -> tuple[int, int, int]:
    """Sample the dominant saturated/non-white non-black color from a sprite or region."""
    px = img.load()
    x0, y0, x1, y1 = box if box else (0, 0, img.size[0], img.size[1])
    cols = []
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b, a = px[x, y]
            if a > 180:
                if r > 230 and g > 230 and b > 230:
                    continue
                if r < 25 and g < 25 and b < 25:
                    continue
                cols.append((r, g, b))
    if not cols:
        return (120, 120, 120)
    cols.sort(key=lambda c: (max(c) - min(c)) * 2 + sum(c), reverse=True)
    return cols[len(cols) // 6]


def _hover_glow_for_bg(bg_rgba: tuple[int, int, int, int]) -> tuple[tuple[int, int, int, int], float]:
    """Derive a natural bright outline/glow color for a colored hover button state."""
    r, g, b, _ = bg_rgba
    # Darken slightly for crisp contrast or glow with saturated hue
    return ((max(0, r // 3), max(0, g // 3), max(0, b // 3), 230), 1.2)


# ---------------------------------------------------------------------------
# 4. Button Family Localizers
# ---------------------------------------------------------------------------

def localize_stacked_button(
    img: Image.Image,
    text: str | list[str],
    n_states: int,
    x_wipe: tuple[int, int],
    x_text: tuple[int, int] | None = None,
    y_margin: int = 6,
    align: str = "center",
    family: str = "sans_bold",
    max_size: int = 20,
    state_styles: list[str] | None = None,
    ref_img: Image.Image | None = None,
    sample_x: int | None = None,
    hgrad_ref_img: Image.Image | None = None,
    hgrad_sample_y: int | None = None,
) -> Image.Image:
    """Localize a vertically stacked multi-state button (2-state or 3-state).

    `state_styles` entries:
      - "idle":     white/off-white text + crisp black outline
      - "active":   pure white text + dark/tinted outline + subtle glow
      - "disabled": dim grey text + dark outline
      - "blank":    wipe only, draw no text (e.g. log_a02 state 2)
      - "hgrad":    horizontal-gradient wipe (e.g. exs_b* state 2 red fade) + white text w/ black outline
      - "dark_on_light": dark brown/black text on light/flat background
    """
    out = img.copy()
    W, H = out.size
    sh = H // n_states
    wx0, wx1 = x_wipe
    tx0, tx1 = x_text if x_text is not None else (wx0 + 2, wx1 - 2)
    if state_styles is None:
        if n_states == 2:
            state_styles = ["idle", "active"]
        else:
            state_styles = ["idle", "active", "disabled"]

    lines = text if isinstance(text, list) else [text]

    for k in range(n_states):
        style = state_styles[k]
        sy0 = k * sh + y_margin
        sy1 = (k + 1) * sh - y_margin

        if style == "hgrad":
            bg_c = wipe_horizontal_gradient(
                out, (wx0, sy0, wx1, sy1),
                sample_y=hgrad_sample_y, ref_img=hgrad_ref_img,
            )
        else:
            ref_y0 = None
            if ref_img is not None:
                ref_sh = ref_img.size[1] // n_states
                ref_y0 = k * ref_sh + max(6, (ref_sh - (sy1 - sy0)) // 2)
            bg_c = wipe_vertical_gradient(
                out, (wx0, sy0, wx1, sy1),
                sample_x=sample_x, ref_img=ref_img, ref_box_y0=ref_y0,
            )

        if style == "blank":
            continue

        tbox = (tx0, sy0, tx1, sy1)
        if style == "idle":
            draw_multiline_overlay(
                out, tbox, lines,
                fill=(242, 242, 242, 255), outline=(10, 10, 10, 255),
                stroke_w=2, align=align, family=family, max_size=max_size,
            )
        elif style == "active":
            r, g, b, _ = bg_c
            # Pick a dark rich outline tinted to the hover hue so white text pops cleanly!
            out_col = (max(0, r // 4), max(0, g // 4), max(0, b // 4), 245)
            glow_col = (min(255, r + 40), min(255, g + 40), min(255, b + 40), 180)
            draw_multiline_overlay(
                out, tbox, lines,
                fill=(255, 255, 255, 255), outline=out_col,
                stroke_w=2, align=align, family=family, max_size=max_size,
                glow=(glow_col, 1.5),
            )
        elif style == "hgrad":
            draw_multiline_overlay(
                out, tbox, lines,
                fill=(255, 255, 255, 255), outline=(25, 0, 0, 255),
                stroke_w=2, align=align, family=family, max_size=max_size,
            )
        elif style == "disabled":
            draw_multiline_overlay(
                out, tbox, lines,
                fill=(130, 130, 130, 255), outline=(18, 18, 18, 255),
                stroke_w=2, align=align, family=family, max_size=max_size,
            )
        elif style == "dark_on_light":
            draw_multiline_overlay(
                out, tbox, lines,
                fill=(28, 20, 14, 255), outline=None,
                stroke_w=0, align=align, family=family, max_size=max_size,
            )

    return out


def localize_2x2_bevel_button(
    img: Image.Image,
    text: str,
    inset_x: int = 8,
    inset_y: int = 5,
    max_size: int = 20,
    family: str = "sans_bold",
    dim_top_left: bool = True,
) -> Image.Image:
    """Localize a 2x2 grid of 4 bevel-gem button states (e.g. kyc_a01..a03, shp_e01..e02, shp_j10..j15)."""
    out = img.copy()
    W, H = out.size
    cw, ch = W // 2, H // 2
    for row in range(2):
        for col in range(2):
            bx0, by0 = col * cw, row * ch
            bx1, by1 = bx0 + cw, by0 + ch
            wipe_box = (bx0 + inset_x, by0 + inset_y, bx1 - inset_x, by1 - inset_y)
            wipe_bevel_bilinear(out, wipe_box)
            # Determine brightness: top-left (0,0) is usually dimmed/unselected
            is_dim = dim_top_left and row == 0 and col == 0
            fill = (210, 215, 210, 255) if is_dim else (255, 255, 255, 255)
            stroke_w = 1 if ch <= 32 else 2
            tbox = (bx0 + inset_x - 2, by0 + 2, bx1 - inset_x + 2, by1 - 2)
            draw_text_overlay(
                out, tbox, text,
                fill=fill, outline=(18, 18, 18, 240), stroke_w=stroke_w,
                align="center", family=family, max_size=max_size, min_size=9,
            )
    return out


def localize_gold_header(
    img: Image.Image,
    text: str,
    wipe_box: tuple[int, int, int, int],
    sample_x: int,
    text_box: tuple[int, int, int, int] | None = None,
    align: str = "left",
    max_size: int = 20,
    family: str = "sans_bold",
    ref_img: Image.Image | None = None,
) -> Image.Image:
    """Localize a classic Bunny Black gold header banner with dark-brown text."""
    out = img.copy()
    wipe_vertical_gradient(
        out, wipe_box, sample_x=sample_x,
        ref_img=ref_img, ref_box_y0=wipe_box[1] if ref_img is not None else None,
    )
    tbox = text_box if text_box is not None else wipe_box
    draw_text_overlay(
        out, tbox, text,
        fill=(62, 32, 16, 255), outline=(255, 232, 150, 120), stroke_w=1,
        align=align, family=family, max_size=max_size, min_size=11,
        pad_x=6, pad_y=2,
    )
    return out


def localize_green_header_bar(
    img: Image.Image,
    cells: list[tuple[int, int, str | None]],
    dim_text: bool = False,
    blank_cell_ref: Image.Image | None = None,
) -> Image.Image:
    """Localize a multi-column green faceted gem header bar (height 25px)."""
    out = img.copy()
    W, H = out.size
    for cx0, cx1, label in cells:
        if label is None:
            continue
        cw = cx1 - cx0
        if cw < 45 and blank_cell_ref is not None:
            # Replace narrow cell cleanly with resized blank emerald cell from emp_d01
            clean_cell = blank_cell_ref.resize((cw, H), Image.Resampling.LANCZOS)
            out.paste(clean_cell, (cx0, 0))
        else:
            inset_x = 5 if cw >= 45 else 2
            wipe_bevel_bilinear(out, (cx0 + inset_x, 4, cx1 - inset_x, H - 4))
        fill = (205, 212, 208, 255) if dim_text else (255, 255, 255, 255)
        draw_text_overlay(
            out, (cx0 + 2, 2, cx1 - 2, H - 2), label,
            fill=fill, outline=(12, 32, 18, 245), stroke_w=1,
            align="center", family="sans_bold", max_size=14, min_size=9,
            pad_x=1, pad_y=1,
        )
    return out


def localize_vertical_back_button(
    img: Image.Image,
    y_ranges: list[tuple[int, int]],
    x_inset: int = 8,
    glow_colors: list[tuple[int, int, int]] | None = None,
) -> Image.Image:
    """Localize vertical 2-state 'BACK' tabs (`log_a01`, `exc_a02`)."""
    out = img.copy()
    W, _ = out.size
    letters = ["B", "A", "C", "K"]
    for idx, (y0, y1) in enumerate(y_ranges):
        wipe_horizontal_gradient(out, (x_inset, y0, W - x_inset, y1))
        # Stack B A C K nicely centered in [y0, y1]
        span_h = y1 - y0
        lh = min(24, span_h // 5)
        block_h = lh * 4 + 3 * 2
        cur_y = y0 + (span_h - block_h) // 2
        is_active = idx == 1
        glow = None
        outline = (10, 10, 10, 255)
        if is_active and glow_colors:
            gc = glow_colors[idx]
            outline = (gc[0] // 2, gc[1] // 2, gc[2] // 2, 255)
            glow = ((gc[0], gc[1], gc[2], 210), 2.0)
        for ch in letters:
            draw_text_overlay(
                out, (x_inset, cur_y, W - x_inset, cur_y + lh), ch,
                fill=(255, 255, 255, 255), outline=outline, stroke_w=2,
                align="center", family="sans_bold", max_size=20, min_size=12,
                glow=glow,
            )
            cur_y += lh + 2
    return out


# ---------------------------------------------------------------------------
# 5. Special Screen / Parchment / Stamp / Battle Popup Builders
# ---------------------------------------------------------------------------

def localize_mai_a00(img: Image.Image) -> Image.Image:
    """Main Hub top-right HUD (220x85): Money / Merit / Skill Pts / Rank."""
    out = img.copy()
    px = out.load()
    # Uniform translucent black (0, 0, 0, 128) in x=74..165, preserving white lines at y=19,38,57,76
    rows = [
        (1, 18, "Money"),
        (20, 37, "Merit"),
        (39, 56, "Skill Pts"),
        (58, 75, "Rank"),
    ]
    for y0, y1, label in rows:
        for y in range(y0, y1 + 1):
            for x in range(74, 165):
                px[x, y] = (0, 0, 0, 128)
        draw_text_overlay(
            out, (76, y0, 152, y1 + 1), label,
            fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), stroke_w=2,
            align="left", family="sans_bold", max_size=14, min_size=10, pad_x=2, pad_y=0,
        )
    return out


def _localize_status_panel_region(img: Image.Image, x_off: int = 0) -> None:
    """Localize the 164x294 Status panel (used identically in `shp_g01` and `mai_b00` at x_off=256)."""
    # Rows have brown separator lines at y = 44, 68, 92, 116, 140, 164, 188, 212, 236, 260
    labels = [
        "Level", "EXP", "HP", "P.ATK", "M.ATK",
        "P.DEF", "M.DEF", "Elem", "Speed", "Status",
    ]
    # Clean parchment strip at right side of each row (x_off+84 .. x_off+154)
    for r, label in enumerate(labels):
        y_line = 44 + r * 24
        y0, y1 = y_line - 20, y_line - 1
        wipe_parchment_patch(img, (x_off + 7, y0, x_off + 82, y1), (x_off + 84, y0, x_off + 154, y1))
        draw_text_overlay(
            img, (x_off + 8, y_line - 17, x_off + 64, y_line - 1), label,
            fill=(102, 54, 34, 255), outline=None, stroke_w=0,
            align="left", family="sans_semi", max_size=13, min_size=9, pad_x=1, pad_y=0,
        )


def localize_mai_b00(img: Image.Image) -> Image.Image:
    out = img.copy()
    _localize_status_panel_region(out, x_off=256)
    return out


def localize_shp_g01(img: Image.Image) -> Image.Image:
    out = img.copy()
    _localize_status_panel_region(out, x_off=0)
    return out


def localize_emp_a00(img: Image.Image) -> Image.Image:
    """Character info parchment (212x402)."""
    out = img.copy()
    # Lines at 22, 40, 58, ..., 238, and 371
    rows = [
        (22, "Name"), (40, "Rank"), (58, "Race"), (76, "Level"), (94, "EXP"),
        (112, "HP"), (130, "P.ATK"), (148, "M.ATK"), (166, "P.DEF"), (184, "M.DEF"),
        (202, "Elem"), (220, "Speed"), (238, "Abilities"), (371, "Status"),
    ]
    for y_line, label in rows:
        y0, y1 = y_line - 16, y_line - 1
        # Copy clean parchment from right half of the same row (x=82..195)
        wipe_parchment_patch(out, (5, y0, 80, y1), (86, y0, 196, y1))
        draw_text_overlay(
            out, (7, y_line - 15, 74, y_line - 1), label,
            fill=(96, 52, 30, 255), outline=None, stroke_w=0,
            align="left", family="sans_semi", max_size=12, min_size=9, pad_x=1, pad_y=0,
        )
    return out


def localize_mission_parchment(img: Image.Image, has_footer: bool, y_shift: int = 0) -> Image.Image:
    """Localize `brs_a00`, `brs_b00`, `wrk_a00` mission sheets while preserving pale floral art."""
    out = img.copy()
    items = [
        ((24, 90 + y_shift, 120, 111 + y_shift), "Location"),
        ((24, 130 + y_shift, 120, 151 + y_shift), "Objective"),
        ((24, 166 + y_shift, 120, 188 + y_shift), "Details"),
    ]
    if has_footer:
        items.extend([
            ((234, 452 + y_shift, 336, 472 + y_shift), "Reward"),
            ((234, 490 + y_shift, 336, 511 + y_shift), "Est. Merit"),
        ])
    for box, label in items:
        erase_dark_text_preserve_art(out, box, dark_thresh=180, dilate=1)
        draw_text_overlay(
            out, box, label,
            fill=(45, 22, 14, 255), outline=None, stroke_w=0,
            align="left", family="serif_bold", max_size=15, min_size=11, pad_x=4, pad_y=1,
        )
    return out


def localize_trap_prompt_parchment(img: Image.Image) -> Image.Image:
    """Localize `brs_c00` and `tro_a00` (552x481) trap selection header prompt."""
    out = img.copy()
    # Lines are at 143..147 and 201..205; text is between y=155..195
    # Clean parchment strip right below the lower double-line at y=215..255
    wipe_parchment_patch(out, (20, 152, 532, 198), (20, 215, 532, 261))
    draw_text_overlay(
        out, (24, 154, 528, 196), "Select the trap set on this chest",
        fill=(32, 18, 12, 255), outline=(235, 220, 195, 160), stroke_w=1,
        align="center", family="serif_bold", max_size=22, min_size=14,
    )
    return out


def make_rubber_stamp(
    size: tuple[int, int],
    lines: list[str],
    color: tuple[int, int, int],
    angle: float,
    double_border: bool = True,
    white_bg: bool = False,
) -> Image.Image:
    """Create a crisp angled rubber stamp (`brs_b01`, `brs_b02`, `wrk_f00`, `wrk_f01`)."""
    W, H = size
    # Draw unrotated stamp onto a high-res inner canvas, then rotate smoothly
    rad = math.radians(abs(angle))
    if abs(angle) < 0.5:
        bw, bh = W - 6, H - 6
    else:
        # Compute largest rotated box that safely fits inside (W-8, H-8)
        # Try explicit balanced proportions
        bw = int(W * 0.84)
        bh = int(H * 0.44)
        while (bw * math.cos(rad) + bh * math.sin(rad) > W - 10) or (bw * math.sin(rad) + bh * math.cos(rad) > H - 10):
            bw = int(bw * 0.96)
            bh = int(bh * 0.96)

    scale = 2
    sw, sh = bw * scale, bh * scale
    stamp = Image.new("RGBA", (sw, sh), (255, 255, 255, 235) if white_bg else (0, 0, 0, 0))
    d = ImageDraw.Draw(stamp)
    col_a = (color[0], color[1], color[2], 242)
    b1 = max(4, min(10, sh // 18))
    d.rectangle((0, 0, sw - 1, sh - 1), outline=col_a, width=b1)
    if double_border:
        gap = b1 + max(4, sh // 24)
        b2 = max(2, b1 // 2)
        d.rectangle((gap, gap, sw - 1 - gap, sh - 1 - gap), outline=col_a, width=b2)
        pad = gap + b2 + 4
    else:
        pad = b1 + 4

    # Draw text centered inside stamp
    inner = (pad, pad, sw - pad, sh - pad)
    draw_multiline_overlay(
        stamp, inner, lines,
        fill=col_a, outline=None, stroke_w=0,
        align="center", family="sans_bold",
        max_size=max(16, (sh - 2 * pad) // max(1, len(lines))),
        min_size=12, line_gap=4,
    )

    if abs(angle) >= 0.5:
        stamp = stamp.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)

    # Downscale back by 2x with Lanczos for razor-sharp anti-aliasing
    fw, fh = max(1, stamp.size[0] // scale), max(1, stamp.size[1] // scale)
    stamp = stamp.resize((fw, fh), resample=Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    canvas.alpha_composite(stamp, ((W - fw) // 2, (H - fh) // 2))
    return canvas


def localize_dun_banner(img: Image.Image, text: str) -> Image.Image:
    """Localize 800x64 surprise attack banners (`dun_g00/g01/g10/g11`)."""
    out = img.copy()
    W, H = out.size
    # Row y=0 is clean translucent gradient across all 800px; repeat vertically!
    wipe_horizontal_gradient(out, (0, 0, W, H), sample_y=0)
    # Center text with subtle dark shadow/outline
    draw_text_overlay(
        out, (120, 12, W - 120, H - 12), text,
        fill=(255, 255, 255, 255), outline=(15, 15, 15, 220), stroke_w=2,
        align="center", family="sans_bold", max_size=26, min_size=16,
        shadow=(2, 2, (0, 0, 0, 140)),
    )
    return out


def localize_btl_f00(img: Image.Image) -> Image.Image:
    """Battle 'Orders' (指示) left green bevel tab (320x80, 2-state, left 94px button)."""
    out = img.copy()
    for k in range(2):
        y0 = k * 40
        wipe_bevel_bilinear(out, (10, y0 + 6, 86, y0 + 34))
        fill = (225, 232, 225, 255) if k == 0 else (255, 255, 255, 255)
        draw_text_overlay(
            out, (8, y0 + 4, 88, y0 + 36), "Orders",
            fill=fill, outline=(16, 36, 18, 240), stroke_w=2,
            align="center", family="sans_bold", max_size=18, min_size=11,
        )
    return out


def localize_btl_f01(img: Image.Image) -> Image.Image:
    """Battle 'Whisper' (囁く) 2-state speech bubble (168x180, each state 168x90)."""
    out = img.copy()
    px = out.load()
    W, H = out.size
    sh = H // 2
    for k in range(2):
        yc = k * sh + 37
        xc = 83
        # Sample clean interior off-white right above center (inside the oval)
        bg = px[xc, k * sh + 14]
        # Wipe inner ellipse (rx=52, ry=19) strictly inside the maroon/red border
        rx, ry = 52, 19
        for y in range(yc - ry, yc + ry + 1):
            for x in range(xc - rx, xc + rx + 1):
                if ((x - xc) / rx) ** 2 + ((y - yc) / ry) ** 2 <= 1.0:
                    px[x, y] = bg
        tbox = (xc - 50, yc - 18, xc + 50, yc + 18)
        if k == 0:
            draw_text_overlay(
                out, tbox, "Whisper",
                fill=(20, 12, 12, 255), outline=(255, 255, 255, 180), stroke_w=1,
                align="center", family="serif_bold", max_size=22, min_size=14,
            )
        else:
            draw_text_overlay(
                out, tbox, "Whisper",
                fill=(255, 255, 255, 255), outline=(230, 20, 30, 255), stroke_w=2,
                align="center", family="serif_bold", max_size=22, min_size=14,
                glow=((255, 30, 40, 220), 2.5),
            )
    return out


def localize_bte_status(img: Image.Image, text: str, mode: str) -> Image.Image:
    """Create crisp transparent floating combat status/effect text (`bte_a*`, `bte_b*`, `bte_c*`)."""
    W, H = img.size
    col = dominant_accent_color(img)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if mode == "dark":
        # bte_a00..a07: colored text with subtle dark rim
        fill = (min(255, col[0] + 20), min(255, col[1] + 20), min(255, col[2] + 20), 255)
        outline = (max(0, col[0] // 4), max(0, col[1] // 4), max(0, col[2] // 4), 240)
        draw_text_overlay(
            out, (0, 0, W, H), text,
            fill=fill, outline=outline, stroke_w=1,
            align="center", family="sans_xcond", max_size=13, min_size=8, pad_x=1, pad_y=0,
        )
    elif mode == "bright":
        # bte_b00..b07: bright white text with colored outline
        outline = (max(0, col[0] - 50), max(0, col[1] - 50), max(0, col[2] - 50), 255)
        draw_text_overlay(
            out, (0, 0, W, H), text,
            fill=(255, 255, 255, 255), outline=outline, stroke_w=1,
            align="center", family="sans_xcond", max_size=13, min_size=8, pad_x=1, pad_y=0,
        )
    else:
        # bte_c00..c15 (92x20): white text with saturated colored glow/outline
        # Darken pastel sampled colors slightly so outline is strong & readable on any battle bg
        r, g, b = col
        mx = max(r, g, b, 1)
        # Push saturation up for outline
        mn = min(r, g, b)
        if mx - mn > 15:
            out_r = max(0, min(255, int((r - mn * 0.5) * 1.15)))
            out_g = max(0, min(255, int((g - mn * 0.5) * 1.15)))
            out_b = max(0, min(255, int((b - mn * 0.5) * 1.15)))
        else:
            out_r, out_g, out_b = r // 2, g // 2, b // 2
        outline = (out_r, out_g, out_b, 255)
        draw_text_overlay(
            out, (1, 0, W - 1, H), text,
            fill=(255, 255, 255, 255), outline=outline, stroke_w=2,
            align="center", family="sans_bold", max_size=14, min_size=9, pad_x=2, pad_y=0,
        )
    return out


def localize_bte_arrow(size: tuple[int, int], text: str, direction: str) -> Image.Image:
    """Create crisp upward-blue (`bte_d*`) or downward-red (`bte_e*`) buff/debuff popup (100x30)."""
    W, H = size
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    if direction == "up":
        arrow_col = (0, 145, 255, 235)
        hi_col = (80, 195, 255, 245)
        outline_col = (0, 82, 185, 255)
        # Classic wide upward arrow polygon (matching original 100x30 silhouette)
        poly = [(W // 2, 1), (W - 14, 12), (W - 28, 12), (W - 28, H - 2), (28, H - 2), (28, 12), (14, 12)]
        d.polygon(poly, fill=arrow_col, outline=hi_col)
        tbox = (2, 7, W - 2, H - 1)
    else:
        arrow_col = (235, 16, 24, 235)
        hi_col = (255, 95, 95, 245)
        outline_col = (165, 0, 10, 255)
        poly = [(28, 2), (W - 28, 2), (W - 28, H - 13), (W - 14, H - 13), (W // 2, H - 2), (14, H - 13), (28, H - 13)]
        d.polygon(poly, fill=arrow_col, outline=hi_col)
        tbox = (2, 1, W - 2, H - 7)

    draw_text_overlay(
        out, tbox, text,
        fill=(255, 255, 255, 255), outline=outline_col, stroke_w=2,
        align="center", family="sans_bold", max_size=15, min_size=10, pad_x=2, pad_y=0,
    )
    return out


# ---------------------------------------------------------------------------
# 6. Options Screen (`opt_a00` + 16 Background-Matched Option Buttons)
# ---------------------------------------------------------------------------

def localize_opt_a00(img: Image.Image) -> Image.Image:
    """Localize the 800x600 Option screen background (`opt_a00.agf`)."""
    out = img.copy()

    # 1. Left column row labels (rows 0..10 at y = 45 + r*36, height 30)
    # Note: x=0..248 is warm cream parchment; clean parchment sample exists at row 0 x=140..248!
    row_labels = [
        "Display Mode",
        "Text Speed",
        "Draw Speed",
        "Window Opacity",
        "Popup Window",
        "Right-Click",
        "3D Brightness",
        "3D Scroll Speed",
        "Game Speed",
        "Auto-Save",
        "Post-Battle Party",
    ]
    # Grab a 100% spotless pure-parchment strip from row 2 (Draw Speed, y=119..145, x=145..205)
    # BEFORE modifying anything, keeping top/bottom row borders completely untouched.
    clean_parch = out.crop((145, 119, 205, 145))

    for r, label in enumerate(row_labels):
        y0 = 45 + r * 36
        # Tile spotless parchment across x=4..252 (wiping all JP labels including '設定' with zero smudges)
        for bx in range(4, 252, clean_parch.size[0]):
            w_copy = min(clean_parch.size[0], 252 - bx)
            out.paste(clean_parch.crop((0, 0, w_copy, 26)), (bx, y0 + 2))

        draw_text_overlay(
            out, (8, y0 + 1, 248, y0 + 29), label,
            fill=(255, 250, 245, 255), outline=(105, 36, 42, 255), stroke_w=2,
            align="left", family="sans_bold", max_size=20, min_size=13, pad_x=2, pad_y=1,
        )

    # 2. The 4 left/right scale indicators (`速⇔遅`, `薄⇔濃`, `暗⇔明`, `速⇔遅`) at x=262..338
    # Keep the central colorful `⇔` arrow (x=289..311) or redraw clean Fast ⇔ Slow on wiped patch!
    # Actually, clean background for x=252..354 on rows 1, 3, 6, 7 can be reconstructed cleanly
    # by erasing the high-saturation/white indicator text via vertical interpolation from top/bottom
    # 2px of that band (y0..y0+2 and y0+27..y0+29), then drawing crisp `Fast ⇔ Slow`!
    indicators = [
        (1, "Fast", "Slow"),
        (3, "Low", "High"),
        (6, "Dark", "Bright"),
        (7, "Fast", "Slow"),
    ]
    px = out.load()
    for r, left_txt, right_txt in indicators:
        y0 = 45 + r * 36
        # Smooth vertical blend from top clean row (y0+1) to bottom clean row (y0+28) over x=256..348
        # (preserving the guild-hall horizontal transition seamlessly!)
        for x in range(256, 348):
            c_top = px[x, y0 + 1]
            c_bot = px[x, y0 + 28]
            for y in range(y0 + 2, y0 + 28):
                t = (y - (y0 + 1)) / 27.0
                px[x, y] = tuple(int(round(c_top[c] * (1 - t) + c_bot[c] * t)) for c in range(4))

        draw_text_overlay(
            out, (252, y0 + 2, 293, y0 + 28), left_txt,
            fill=(255, 240, 240, 255), outline=(195, 35, 35, 255), stroke_w=2,
            align="right", family="sans_cond", max_size=14, min_size=10, pad_x=1,
        )
        # Draw crisp vector double-headed arrow (avoids missing Unicode glyph)
        ov_arr = Image.new("RGBA", out.size, (0, 0, 0, 0))
        ad = ImageDraw.Draw(ov_arr)
        cy_a = y0 + 15
        # Outline pass
        poly_out = [
            (293, cy_a), (299, cy_a - 6), (299, cy_a - 3), (305, cy_a - 3),
            (305, cy_a - 6), (311, cy_a), (305, cy_a + 6), (305, cy_a + 3),
            (299, cy_a + 3), (299, cy_a + 6),
        ]
        ad.polygon(poly_out, fill=(105, 35, 165, 255))
        poly_in = [
            (295, cy_a), (298, cy_a - 3), (298, cy_a - 1), (306, cy_a - 1),
            (306, cy_a - 3), (309, cy_a), (306, cy_a + 3), (306, cy_a + 1),
            (298, cy_a + 1), (298, cy_a + 3),
        ]
        ad.polygon(poly_in, fill=(255, 255, 255, 255))
        out.alpha_composite(ov_arr)
        draw_text_overlay(
            out, (311, y0 + 2, 354, y0 + 28), right_txt,
            fill=(240, 245, 255, 255), outline=(30, 70, 195, 255), stroke_w=2,
            align="left", family="sans_cond", max_size=14, min_size=10, pad_x=1,
        )

    # 3. Bottom 3 green volume boxes (y=444..556): BGM Volume / SE Volume / Voice Volume
    vol_boxes = [
        ((24, 450, 256, 480), (24, 495, 256, 525), "BGM Volume"),
        ((284, 450, 516, 480), (284, 495, 516, 525), "SE Volume"),
        ((544, 450, 776, 480), (544, 495, 776, 525), "Voice Volume"),
    ]
    for dst, src, label in vol_boxes:
        wipe_parchment_patch(out, dst, src)
        draw_text_overlay(
            out, dst, label,
            fill=(255, 255, 255, 255), outline=(10, 55, 8, 230), stroke_w=1,
            align="center", family="serif_bold", max_size=19, min_size=14,
        )

    return out


def localize_opt_button(
    orig_img: Image.Image,
    raw_opt_a00: Image.Image,
    origin_xy: tuple[int, int],
    text: str,
    n_states: int,
    state2_glow: tuple[int, int, int] | None = None,
) -> Image.Image:
    """Rebuild an option button using the EXACT clean guild-hall crop from `opt_a00`,
    matching soft pill glow for states 0/1/2, preserving original alpha mask (e.g. opt_n00 col 135).
    """
    W, H = orig_img.size
    sh = H // n_states
    ox, oy = origin_xy
    bg_patch = raw_opt_a00.crop((ox, oy, ox + W, oy + sh)).convert("RGBA")
    orig_px = orig_img.load()

    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Build soft horizontal pill alpha mask for each state's center glow
    def apply_glow(base: Image.Image, glow_rgb: tuple[int, int, int], strength: float) -> Image.Image:
        res = base.copy()
        rpx = res.load()
        cx, cy = W / 2.0, sh / 2.0
        rx, ry = W * 0.44, sh * 0.48
        gr, gg, gb = glow_rgb
        for y in range(sh):
            dy = (y - cy) / ry
            for x in range(W):
                dx = (x - cx) / rx
                d2 = dx * dx + dy * dy
                if d2 < 1.0:
                    w = ((1.0 - d2) ** 1.25) * strength
                    r0, g0, b0, a0 = rpx[x, y]
                    rpx[x, y] = (
                        int(round(r0 * (1 - w) + gr * w)),
                        int(round(g0 * (1 - w) + gg * w)),
                        int(round(b0 * (1 - w) + gb * w)),
                        a0,
                    )
        return res

    # State 0: soft warm/white highlight, State 1: bright mint-green hover glow, State 2: accent glow
    glows: list[tuple[tuple[int, int, int], float]] = [
        ((235, 232, 225), 0.48),
        ((100, 245, 165), 0.68),
    ]
    if n_states >= 3:
        glows.append((state2_glow or (245, 55, 55), 0.78))

    for k in range(n_states):
        g_rgb, g_str = glows[k]
        st = apply_glow(bg_patch, g_rgb, g_str)
        # Render crisp white outlined text
        draw_text_overlay(
            st, (4, 1, W - 4, sh - 1), text,
            fill=(255, 255, 255, 255),
            outline=(20, 15, 15, 245) if k == 0 else (15, 35, 20, 230) if k == 1 else (35, 12, 12, 240),
            stroke_w=2, align="center", family="sans_bold", max_size=19, min_size=11,
        )
        # Preserve exact original alpha channel per pixel (critical for opt_n00..n02!)
        spx = st.load()
        opx = out.load()
        y_off = k * sh
        for y in range(sh):
            for x in range(W):
                r, g, b, _ = spx[x, y]
                oa = orig_px[x, y_off + y][3]
                opx[x, y_off + y] = (r, g, b, oa)
    return out


# ---------------------------------------------------------------------------
# 7. Special etc.vfs Graphics (Parchments, Diamonds, Badges, Skill Sheets)
# ---------------------------------------------------------------------------

def _draw_diamond_header(
    img: Image.Image,
    cx: int,
    cy: int,
    text: str,
    max_w: int,
    radius: int = 12,
    max_size: int = 16,
) -> None:
    """Draw SoftHouseChara's maroon diamond emblem behind crisp white-with-maroon-outline label."""
    ov = Image.new("RGBA", img.size, (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    diamond = [(cx, cy - radius), (cx + radius, cy), (cx, cy + radius), (cx - radius, cy)]
    od.polygon(diamond, fill=(118, 46, 52, 255))
    img.alpha_composite(ov)
    draw_text_overlay(
        img, (cx - max_w // 2, cy - radius, cx + max_w // 2, cy + radius), text,
        fill=(255, 255, 255, 255), outline=(108, 42, 48, 255), stroke_w=2,
        align="center", family="sans_bold", max_size=max_size, min_size=10,
    )


def localize_emp_l02(img: Image.Image) -> Image.Image:
    """Hire/Buy quantity parchment (420x90): Price / Qty / Total."""
    out = img.copy()
    # Clean parchment on right half (x=270..405)
    for y0, y1, cy, lbl in [(5, 30, 18, "Price"), (33, 55, 44, "Qty"), (58, 80, 69, "Total")]:
        wipe_parchment_patch(out, (8, y0, 100, y1), (280, y0, 380, y1))
        _draw_diamond_header(out, 50, cy, lbl, max_w=88, radius=11, max_size=16)
    return out


def localize_shp_f00(img: Image.Image) -> Image.Image:
    """Shop buy dialog parchment (428x136): Price / Qty / Total + Send To."""
    out = img.copy()
    # Clean parchment on left (x=14..145)
    for y0, y1, cy, lbl in [(5, 28, 17, "Price"), (31, 53, 42, "Qty"), (56, 78, 67, "Total")]:
        wipe_parchment_patch(out, (162, y0, 250, y1), (20, y0, 120, y1))
        _draw_diamond_header(out, 204, cy, lbl, max_w=92, radius=11, max_size=16)
    # Bottom-left gold section header `収納先` -> `Send To` (x=6..148, y=85..100)
    wipe_vertical_gradient(out, (44, 86, 110, 101), sample_x=18)
    draw_text_overlay(
        out, (10, 84, 146, 101), "Send To",
        fill=(65, 32, 16, 255), outline=None, stroke_w=0,
        align="center", family="sans_bold", max_size=13, min_size=10,
    )
    return out


def localize_shp_f05(img: Image.Image) -> Image.Image:
    """Item detail parchment (428x144): Uses (使用回数)."""
    out = img.copy()
    wipe_parchment_patch(out, (268, 8, 372, 36), (30, 8, 150, 36))
    _draw_diamond_header(out, 318, 22, "Uses", max_w=100, radius=12, max_size=17)
    return out


def localize_shp_k04(img: Image.Image) -> Image.Image:
    """Sell/Maint cost parchment (428x136): Cost (金額)."""
    out = img.copy()
    wipe_parchment_patch(out, (162, 5, 250, 28), (20, 5, 120, 28))
    _draw_diamond_header(out, 204, 17, "Cost", max_w=92, radius=11, max_size=16)
    return out


def localize_nsw_a00(img: Image.Image) -> Image.Image:
    """Number input parchment (432x165): Funds (所持金額)."""
    out = img.copy()
    # Clean parchment on right of top bar (x=220..410, y=8..45; brown line is at y=48..51)
    wipe_parchment_patch(out, (16, 8, 162, 45), (220, 8, 380, 45))
    _draw_diamond_header(out, 78, 26, "Funds", max_w=120, radius=12, max_size=18)
    return out


def localize_black_stat_box(img: Image.Image, text: str, wipe_x1: int = 128) -> Image.Image:
    """Localize `emp_h01` (`Rank Cap /`) and `emp_n01` (`Carry-Over /`) preserving right `/`."""
    out = img.copy()
    px = out.load()
    W, H = out.size
    bg = px[W - 14, H // 2]
    for y in range(4, H - 4):
        for x in range(4, wipe_x1):
            px[x, y] = bg
    draw_text_overlay(
        out, (6, 3, wipe_x1, H - 3), text,
        fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), stroke_w=1,
        align="left", family="sans_bold", max_size=15, min_size=11, pad_x=2,
    )
    return out


def localize_kyc_b00(img: Image.Image) -> Image.Image:
    """Localize `kyc_b00` (180x59): Auto-Move / Mouse Cursor."""
    out = img.copy()
    px = out.load()
    W, H = out.size
    bg = (0, 0, 0, 179)
    for y in range(4, H - 4):
        for x in range(4, W - 4):
            px[x, y] = bg
    draw_multiline_overlay(
        out, (6, 5, W - 6, H - 5), ["Auto-Move", "Mouse Cursor"],
        fill=(255, 255, 255, 255), outline=(0, 0, 0, 255), stroke_w=1,
        align="center", family="sans_bold", max_size=16, min_size=11, line_gap=3,
    )
    return out


def localize_kyc_a00(img: Image.Image) -> Image.Image:
    """Localize `kyc_a00` (540x540): Key Config header & Up/Down/Left/Right/Confirm/Cancel rows."""
    out = img.copy()
    # 1. Gold top header (x=8..330, y=5..36)
    wipe_vertical_gradient(out, (8, 5, 240, 35), sample_x=280)
    draw_text_overlay(
        out, (12, 4, 320, 36), "Key Config",
        fill=(62, 32, 16, 255), outline=(255, 232, 150, 120), stroke_w=1,
        align="left", family="sans_bold", max_size=22, min_size=14,
    )
    # 2. Parchment rows (skip rows 4 & 5 which are already L & R)
    labels = {0: "Up", 1: "Down", 2: "Left", 3: "Right", 6: "Confirm", 7: "Cancel"}
    for r, lbl in labels.items():
        y0 = 98 + r * 55
        y1 = y0 + 48
        # Copy clean parchment from x=220..420 of the exact same row
        wipe_parchment_patch(out, (12, y0, 195, y1), (220, y0, 420, y1))
        draw_text_overlay(
            out, (14, y0 + 2, 170, y1 - 2), lbl,
            fill=(255, 255, 255, 255), outline=(112, 42, 48, 255), stroke_w=3,
            align="center", family="sans_bold", max_size=26, min_size=16,
        )
    return out


def localize_stt_badge(img: Image.Image, code: str) -> Image.Image:
    """Localize 16x14 status icon badge (`stt_b00`..`b07`) using crisp 3x5 pixel letters."""
    out = img.copy()
    px = out.load()
    W, H = out.size
    # Sample clean background fill from border/corners (avoiding white kanji strokes!)
    edge_cols = []
    for x in range(W):
        edge_cols.append(px[x, 0])
        edge_cols.append(px[x, H - 1])
    for y in range(H):
        edge_cols.append(px[0, y])
        edge_cols.append(px[W - 1, y])
    # Take median non-white edge color
    non_white = [c for c in edge_cols if c[3] > 200 and not (c[0] > 210 and c[1] > 210 and c[2] > 210)]
    if non_white:
        bg = tuple(sorted(c[i] for c in non_white)[len(non_white) // 2] for i in range(4))
    else:
        bg = px[0, 0]
    # Fill interior cleanly with dark 1px border for badge polish
    border = (max(0, bg[0] // 2), max(0, bg[1] // 2), max(0, bg[2] // 2), 255)
    for y in range(H):
        for x in range(W):
            if x == 0 or y == 0 or x == W - 1 or y == H - 1:
                px[x, y] = border
            else:
                px[x, y] = (bg[0], bg[1], bg[2], 255)
    draw_pixel_badge_text(out, code, y_top=4)
    return out


def localize_emp_m_badge(img: Image.Image, code: str) -> Image.Image:
    """Localize 28x20 transparent status label (`emp_m00`..`m07`)."""
    W, H = img.size
    col = dominant_accent_color(img)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # Strengthen outline hue for readability on parchment/dark lists
    r, g, b = col
    outline = (max(0, r - 45), max(0, g - 45), max(0, b - 45), 255)
    draw_text_overlay(
        out, (0, 0, W, H), code,
        fill=(255, 255, 255, 255), outline=outline, stroke_w=2,
        align="center", family="sans_cond", max_size=12, min_size=9, pad_x=0, pad_y=0,
    )
    return out


def localize_shp_h_equip_badge(size: tuple[int, int], slot_char: str) -> Image.Image:
    """Localize 20x30 equipped slot badge (`shp_h01`..`h07`): maroon diamond + 'E' + slot letter."""
    W, H = size
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    # Match original maroon diamond shape centered around (10, 15)
    poly = [(10, 1), (19, 15), (10, 29), (1, 15)]
    d.polygon(poly, fill=(116, 46, 52, 245))
    draw_text_overlay(
        out, (0, 2, 13, 16), "E",
        fill=(255, 255, 255, 255), outline=(92, 32, 38, 255), stroke_w=1,
        align="center", family="sans_bold", max_size=12, min_size=9, pad_x=0, pad_y=0,
    )
    draw_text_overlay(
        out, (6, 13, 20, 28), slot_char,
        fill=(255, 240, 190, 255), outline=(92, 32, 38, 255), stroke_w=1,
        align="center", family="sans_bold", max_size=13, min_size=9, pad_x=0, pad_y=0,
    )
    return out


def localize_shp_j04(size: tuple[int, int]) -> Image.Image:
    """Localize 76x60 2-row location badge (`shp_j04`): Bag (top) / Storage (bottom)."""
    W, H = size
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw_text_overlay(
        out, (2, 2, W - 2, 28), "Bag",
        fill=(255, 255, 255, 255), outline=(145, 32, 32, 255), stroke_w=2,
        align="center", family="sans_bold", max_size=16, min_size=11,
    )
    draw_text_overlay(
        out, (2, 32, W - 2, 58), "Storage",
        fill=(255, 255, 255, 255), outline=(22, 108, 52, 255), stroke_w=2,
        align="center", family="sans_bold", max_size=15, min_size=11,
    )
    return out


def localize_shp_l_stat(img: Image.Image, text: str) -> Image.Image:
    """Localize 100x17 stat header (`shp_l00`..`l03`) preserving the bottom red underline."""
    out = img.copy()
    px = out.load()
    W, H = out.size
    # Clear y=0..14 transparent, keep y=15..16 red underline intact
    for y in range(0, 15):
        for x in range(W):
            px[x, y] = (0, 0, 0, 0)
    draw_text_overlay(
        out, (1, 0, W - 1, 15), text,
        fill=(255, 255, 255, 255), outline=(92, 28, 34, 255), stroke_w=1,
        align="left", family="sans_bold", max_size=12, min_size=9, pad_x=2, pad_y=0,
    )
    return out


def localize_skl_a08(img: Image.Image) -> Image.Image:
    """Localize 432x50 `skl_a08` ('Required Skill Pts')."""
    out = img.copy()
    wipe_parchment_patch(out, (8, 8, 220, 42), (235, 8, 420, 42))
    draw_text_overlay(
        out, (10, 10, 230, 40), "Required Skill Pts",
        fill=(255, 255, 255, 255), outline=(108, 42, 48, 255), stroke_w=2,
        align="left", family="sans_bold", max_size=19, min_size=13, pad_x=4,
    )
    return out


def localize_skl_a14(size: tuple[int, int]) -> Image.Image:
    """Localize 96x510 `skl_a14` (17 stacked 96x30 skill category badges)."""
    W, H = size
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    active_badges = [
        ("Slash Atk", (225, 32, 38)),
        ("Strike Atk", (235, 102, 30)),
        ("Ranged Atk", (52, 175, 68)),
        ("Special Atk", (142, 40, 145)),
        ("Item Effect", (0, 165, 230)),
        ("Attack Magic", (225, 28, 36)),
        ("Defense Magic", (238, 145, 24)),
        ("Heal Magic", (0, 162, 78)),
        ("Support Magic", (10, 114, 192)),
    ]
    passive_badges = [
        "Resist", "Study", "Command", "Ambush",
        "Retreat", "Disarm", "Appraise", "Bargain",
    ]
    for i, (lbl, col) in enumerate(active_badges):
        y0 = i * 30
        # Sleek colored pill-banner matching original active-skill crest feel
        d.rounded_rectangle((2, y0 + 5, W - 3, y0 + 25), radius=10, fill=(col[0], col[1], col[2], 235))
        draw_text_overlay(
            out, (3, y0 + 4, W - 3, y0 + 26), lbl,
            fill=(255, 255, 255, 255), outline=(col[0] // 2, col[1] // 2, col[2] // 2, 255),
            stroke_w=1, align="center", family="sans_cond", max_size=14, min_size=10, pad_x=2,
        )
    maroon = (117, 54, 60, 245)
    for j, lbl in enumerate(passive_badges):
        y0 = (9 + j) * 30
        d.ellipse((2, y0 + 5, W - 3, y0 + 25), fill=maroon)
        draw_text_overlay(
            out, (6, y0 + 4, W - 6, y0 + 26), lbl,
            fill=(255, 255, 255, 255), outline=(72, 24, 28, 255),
            stroke_w=1, align="center", family="sans_bold", max_size=14, min_size=10, pad_x=2,
        )
    return out


def localize_skl_a15(size: tuple[int, int]) -> Image.Image:
    """Localize 140x46 `skl_a15` (top: Passive, bottom: Town / Dungeon / Battle)."""
    W, H = size
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    maroon = (108, 38, 44, 255)
    draw_text_overlay(
        out, (10, 0, W - 10, 22), "Passive",
        fill=(255, 255, 255, 255), outline=maroon, stroke_w=2,
        align="center", family="sans_bold", max_size=16, min_size=11,
    )
    # Match original x-centers (~12, ~59, ~110) so game's O/X marks align cleanly
    for bx0, bx1, lbl in [(0, 32, "Town"), (34, 86, "Dungeon"), (88, 138, "Battle")]:
        draw_text_overlay(
            out, (bx0, 24, bx1, 45), lbl,
            fill=(255, 255, 255, 255), outline=maroon, stroke_w=2,
            align="center", family="sans_xcond", max_size=13, min_size=9, pad_x=0, pad_y=0,
        )
    return out


def localize_skl_b00(img: Image.Image) -> Image.Image:
    """Localize 432x420 `skl_b00` skill detail sheet parchment."""
    out = img.copy()
    # Copy clean parchment from right half / empty rows (y=264..281 x=20..200)
    clean_strip = (20, 263, 200, 281)
    fields: list[tuple[tuple[int, int, int, int], str]] = [
        ((10, 14, 90, 33), "Type"),
        ((10, 44, 100, 63), "Skill Name"),
        # Keep `LV` at x=14..32 untouched! Replace only `最大LV` at x=106..165
        ((106, 72, 170, 90), "Max LV"),
        ((216, 72, 290, 90), "Uses"),
        ((10, 96, 110, 114), "Action"),
        ((10, 120, 80, 138), "Elem"),
        ((216, 120, 290, 138), "Range"),
        ((10, 141, 95, 160), "Equip Req"),
        ((216, 144, 290, 162), "Power"),
        ((216, 168, 295, 186), "Accuracy"),
        ((10, 192, 95, 210), "Position"),
        ((216, 192, 290, 210), "Hits"),
        ((10, 216, 95, 234), "Usable In"),
        ((216, 216, 295, 234), "Extra Eff."),
        ((10, 240, 95, 258), "Target"),
    ]
    for box, label in fields:
        wipe_parchment_patch(out, box, clean_strip)
        draw_text_overlay(
            out, box, label,
            fill=(96, 52, 30, 255), outline=None, stroke_w=0,
            align="left", family="sans_semi", max_size=12, min_size=9, pad_x=2, pad_y=0,
        )
    # Description box (`説明` at 10, 312, 50, 336) has lighter paper background!
    wipe_parchment_patch(out, (10, 312, 110, 336), (150, 312, 280, 336))
    draw_text_overlay(
        out, (12, 312, 120, 334), "Description",
        fill=(96, 52, 30, 255), outline=None, stroke_w=0,
        align="left", family="sans_semi", max_size=13, min_size=10, pad_x=1, pad_y=0,
    )
    return out


def localize_skl_pill(img: Image.Image, text: str) -> Image.Image:
    """Localize 68x20 status/effect pill badge (`skl_b01`..`b11`)."""
    out = img.copy()
    # Wipe flat pill interior x=9..59, y=3..17 sampling cleanly inside x=13..55
    spx = out.load()
    best_x = min(range(13, 55), key=lambda x: _col_roughness(spx, x, 3, 17))
    wipe_vertical_gradient(out, (9, 3, 59, 17), sample_x=best_x)
    draw_text_overlay(
        out, (6, 2, 62, 18), text,
        fill=(255, 255, 255, 255), outline=(15, 15, 15, 235), stroke_w=1,
        align="center", family="sans_bold", max_size=12, min_size=8, pad_x=1, pad_y=0,
    )
    return out


# ---------------------------------------------------------------------------
# 8. Master Localization Registry & Generator
# ---------------------------------------------------------------------------

def generate_localized_agfs(
    game_dir: Path = aoi_codec.DEFAULT_GAME_DIR,
    out_dir: Path | None = None,
) -> dict[str, bytes]:
    """Generate all localized UI .agf graphics across chip.vfs and etc.vfs.

    Returns dict mapping lowercase filename (e.g. 'mai_f01.agf') -> encoded AGF bytes.
    If `out_dir` is given, writes all generated .agf files there as well.
    """
    chip_entries = {e.name.lower(): e for e in aoi_codec.read_vfs(game_dir / "chip.vfs")}
    etc_entries = {e.name.lower(): e for e in aoi_codec.read_vfs(game_dir / "etc.vfs")}

    results: dict[str, bytes] = {}

    def load(vfs: dict[str, aoi_codec.VfsEntry], name: str) -> tuple[bytes, Image.Image]:
        return agf_to_rgba(vfs[name].data)

    def save(name: str, hdr: bytes, img: Image.Image) -> None:
        raw = rgba_to_agf(hdr, img)
        results[name] = raw

    # =======================================================================
    # PART A: chip.vfs
    # =======================================================================

    # --- A1. Main Hub (mai_*) ---
    hdr, im = load(chip_entries, "mai_a00.agf")
    save("mai_a00.agf", hdr, localize_mai_a00(im))

    hdr, im = load(chip_entries, "mai_b00.agf")
    save("mai_b00.agf", hdr, localize_mai_b00(im))

    _, mai_f99_blank = load(chip_entries, "mai_f99.agf")

    # Hub ribbons (width 200, 152, 240; 2-state, left-aligned text, right diamond gem)
    mai_ribbons: list[tuple[str, str, int, int, bool]] = [
        # (filename, English label, wipe_x1, text_x1, use_f99_ref)
        ("mai_f01.agf", "Sleep", 160, 156, True),
        ("mai_f02.agf", "Learn Skills", 160, 156, True),
        ("mai_f03.agf", "Hire Allies", 160, 156, True),
        ("mai_f04.agf", "Missions", 160, 156, True),
        ("mai_f05.agf", "Buy", 112, 110, False),
        ("mai_f06.agf", "Sell", 112, 110, False),
        ("mai_f07.agf", "Item Storage", 112, 110, False),
        ("mai_f08.agf", "Go to Room", 198, 194, False),
        ("mai_f09.agf", "Rakia's Shop", 198, 194, False),
        ("mai_f10.agf", "Hall of Doors", 198, 194, False),
        ("mai_f12.agf", "Item Maint.", 112, 110, False),
        ("mai_f13.agf", "Skills & Items", 112, 110, False),
        ("mai_f30.agf", "To Surface", 160, 156, False),
        ("mai_f31.agf", "Punishment!", 160, 156, False),
        ("mai_f32.agf", "Summoned!", 160, 156, False),
        ("mai_f33.agf", "Tatsumaki's Call", 160, 156, False),
        ("mai_f50a.agf", "Demon Gate", 160, 156, False),
        ("mai_f51a.agf", "Dragon's Nest", 160, 156, False),
        ("mai_f52a.agf", "Cleanup", 160, 156, False),
        ("mai_f53a.agf", "Recon", 160, 156, False),
        ("mai_f54a.agf", "Patrol", 160, 156, False),
        ("mai_f55a.agf", "Defense", 160, 156, False),
        ("mai_f56a.agf", "Intercept", 160, 156, False),
        ("mai_f57a.agf", "Subjugation", 160, 156, False),
        ("mai_f58a.agf", "Defeat", 160, 156, False),
        ("mai_f59a.agf", "Annihilate", 160, 156, False),
        ("mai_f60a.agf", "Delivery", 160, 156, False),
        ("mai_f61a.agf", "Dispatch", 160, 156, False),
        ("mai_f62a.agf", "Retrieve", 160, 156, False),
        ("mai_f63a.agf", "Training", 160, 156, False),
        ("mai_f64a.agf", "Field Test", 160, 156, False),
        ("mai_f65a.agf", "Mapping", 160, 156, False),
        ("mai_f66a.agf", "Trap Test", 160, 156, False),
        ("mai_f67a.agf", "Blockade", 160, 156, False),
        ("mai_f68a.agf", "Puzzle", 160, 156, False),
        ("mai_f69a.agf", "Activate", 160, 156, False),
        ("mai_f70a.agf", "Skill Trial", 160, 156, False),
        ("mai_f71a.agf", "Intel Ops", 160, 156, False),
        ("mai_f98.agf", "Mana Release", 160, 156, True),
    ]
    # Also load mai_f05 as clean green reference for narrow 152x80 ribbons (mai_f12/f13 have wide JP text)
    _, mai_f05_ref = load(chip_entries, "mai_f05.agf")
    for fname, label, wx1, tx1, use_f99 in mai_ribbons:
        hdr, im = load(chip_entries, fname)
        ref = mai_f99_blank if use_f99 else (mai_f05_ref if fname in ("mai_f07.agf", "mai_f12.agf", "mai_f13.agf") else None)
        sx = 100 if use_f99 else (95 if ref is mai_f05_ref else None)
        loc = localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(6, wx1), x_text=(11, tx1), y_margin=6,
            align="left", max_size=20 if wx1 >= 150 else 17,
            ref_img=ref, sample_x=sx,
        )
        save(fname, hdr, loc)

    # mai_f20 (200x48, 2-state flat white/orange button)
    hdr, im = load(chip_entries, "mai_f20.agf")
    save("mai_f20.agf", hdr, localize_stacked_button(
        im, "Buy / Sell", n_states=2,
        x_wipe=(4, 196), x_text=(8, 192), y_margin=3,
        align="center", max_size=15, state_styles=["dark_on_light", "dark_on_light"],
        sample_x=12,
    ))

    # Small double-gem hub buttons (92x70, 2-state: state height 35)
    for fname, label in [
        ("mai_h01.agf", "Equip"), ("mai_h02.agf", "Buy"), ("mai_h03.agf", "Sell"),
        ("mai_h04.agf", "Unlock"), ("mai_h05.agf", "Appraise"),
        ("mai_i01.agf", "Party"), ("mai_i02.agf", "Hire"), ("mai_i03.agf", "Fire"),
    ]:
        hdr, im = load(chip_entries, fname)
        # Note: left gem ends at x=21, right gem begins at x=70; wipe 22..70 cleanly!
        loc = localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(22, 70), x_text=(19, 73), y_margin=6,
            align="center", max_size=15,
            ref_img=mai_f99_blank, sample_x=100,
        )
        save(fname, hdr, loc)

    # --- A2. Dungeon HUD (dun_*) ---
    for fname, label in [
        ("dun_b00.agf", "Clean"), ("dun_b01.agf", "Explore"), ("dun_b02.agf", "Search"),
        ("dun_b03.agf", "Open"), ("dun_b04.agf", "Push"), ("dun_b05.agf", "Switch"),
        ("dun_b06.agf", "Return"), ("dun_b07.agf", "Ascend"), ("dun_b08.agf", "Descend"),
        ("dun_c10.agf", "Rest"),
    ]:
        hdr, im = load(chip_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(31, 121), x_text=(29, 123), y_margin=6,
            align="center", max_size=18,
        ))

    hdr, im = load(chip_entries, "dun_f00.agf")
    save("dun_f00.agf", hdr, localize_gold_header(
        im, "Select a destination",
        wipe_box=(10, 6, 465, 34), sample_x=420,
        text_box=(12, 4, 465, 36), align="left", max_size=21,
    ))

    hdr, im = load(chip_entries, "dun_f02.agf")
    save("dun_f02.agf", hdr, localize_stacked_button(
        im, "Cancel", n_states=2,
        x_wipe=(34, 166), x_text=(34, 166), y_margin=6,
        align="center", max_size=20,
    ))

    for fname, label in [
        ("dun_g00.agf", "Side Attack!!"),
        ("dun_g01.agf", "Back Attack!!"),
        ("dun_g10.agf", "Enemy Side Attack!!"),
        ("dun_g11.agf", "Enemy Back Attack!!"),
    ]:
        hdr, im = load(chip_entries, fname)
        save(fname, hdr, localize_dun_banner(im, label))

    # --- A3. Battle UI (btl_*, bte_*) ---
    hdr, im = load(chip_entries, "btl_f00.agf")
    save("btl_f00.agf", hdr, localize_btl_f00(im))

    hdr, im = load(chip_entries, "btl_f01.agf")
    save("btl_f01.agf", hdr, localize_btl_f01(im))

    for fname, label in [
        ("btl_f05.agf", "Skills"),
        ("btl_f06.agf", "Items"),
        ("btl_f07.agf", "Defend"),
        ("btl_f08.agf", "Flee"),
    ]:
        hdr, im = load(chip_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(35, 185), x_text=(40, 180), y_margin=6,
            align="left", max_size=20,
        ))

    bte_status_names = ["Poison", "Petrify", "Paralyze", "Confuse", "Blind", "Fear", "Weaken", "Frenzy"]
    for i, label in enumerate(bte_status_names):
        hdr, im = load(chip_entries, f"bte_a{i:02d}.agf")
        save(f"bte_a{i:02d}.agf", hdr, localize_bte_status(im, label, "dark"))
        hdr, im = load(chip_entries, f"bte_b{i:02d}.agf")
        save(f"bte_b{i:02d}.agf", hdr, localize_bte_status(im, label, "bright"))

    bte_c_labels = [
        "Barrier", "Ward", "Stunned", "Guard",
        "Elem: None", "Elem: Light", "Elem: Dark", "Elem: Fire",
        "Elem: Water", "Elem: Earth", "Elem: Wind", "Elem: Bolt",
        "Cover", "Shield", "Follow-Up", "HP",
    ]
    for i, label in enumerate(bte_c_labels):
        hdr, im = load(chip_entries, f"bte_c{i:02d}.agf")
        save(f"bte_c{i:02d}.agf", hdr, localize_bte_status(im, label, "wide"))

    bte_stat_labels = [
        "Phys Acts", "Magic Acts", "EXP", "Level", "Auto-Heal",
        "P.ATK", "M.ATK", "P.DEF", "M.DEF", "Speed", "Evasion",
    ]
    for i, label in enumerate(bte_stat_labels):
        hdr, im = load(chip_entries, f"bte_d{i:02d}.agf")
        save(f"bte_d{i:02d}.agf", hdr, localize_bte_arrow(im.size, label, "up"))
        hdr, im = load(chip_entries, f"bte_e{i:02d}.agf")
        save(f"bte_e{i:02d}.agf", hdr, localize_bte_arrow(im.size, label, "down"))

    # --- A4. Rest / Mission Results / Traps (brs_*) ---
    hdr, im = load(chip_entries, "brs_a00.agf")
    save("brs_a00.agf", hdr, localize_mission_parchment(im, has_footer=False, y_shift=0))

    for fname, label in [
        ("brs_a01.agf", "Formation"),
        ("brs_a02.agf", "Skills / Items"),
        ("brs_a03.agf", "End Rest"),
    ]:
        hdr, im = load(chip_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(40, 176), x_text=(38, 178), y_margin=7,
            align="center", max_size=22,
        ))

    hdr, im = load(chip_entries, "brs_b00.agf")
    save("brs_b00.agf", hdr, localize_mission_parchment(im, has_footer=True, y_shift=1))

    hdr, im = load(chip_entries, "brs_b01.agf")
    save("brs_b01.agf", hdr, make_rubber_stamp(im.size, ["MISSION", "COMPLETE"], (228, 28, 36), angle=15.0))

    hdr, im = load(chip_entries, "brs_b02.agf")
    save("brs_b02.agf", hdr, make_rubber_stamp(im.size, ["MISSION", "FAILED"], (146, 38, 148), angle=-15.0))

    hdr, im = load(chip_entries, "brs_c00.agf")
    save("brs_c00.agf", hdr, localize_trap_prompt_parchment(im))

    for fname, label in [
        ("brs_c01.agf", "Explosion"), ("brs_c02.agf", "Warp"), ("brs_c03.agf", "Flame"),
        ("brs_c04.agf", "Shock"), ("brs_c05.agf", "Acid"), ("brs_c06.agf", "Alarm"),
        ("brs_c07.agf", "Dark"), ("brs_c08.agf", "Mist"), ("brs_c09.agf", "No Trap"),
    ]:
        hdr, im = load(chip_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(32, 140), x_text=(30, 142), y_margin=6,
            align="center", max_size=19,
        ))

    for fname, label in [("brs_d00.agf", "Throw Open"), ("brs_d01.agf", "Give Up")]:
        hdr, im = load(chip_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(34, 318), x_text=(34, 318), y_margin=6,
            align="center", max_size=21,
        ))

    # --- A5. Missions (wrk_*) ---
    hdr, im = load(chip_entries, "wrk_a00.agf")
    save("wrk_a00.agf", hdr, localize_mission_parchment(im, has_footer=True, y_shift=0))

    for fname, label in [("wrk_b00.agf", "Accept"), ("wrk_b01.agf", "Abandon"), ("wrk_c03.agf", "Back")]:
        hdr, im = load(chip_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(34, 194), x_text=(34, 194), y_margin=6,
            align="center", max_size=20,
        ))

    hdr, im = load(chip_entries, "wrk_f00.agf")
    save("wrk_f00.agf", hdr, make_rubber_stamp(im.size, ["IN PROGRESS"], (228, 28, 36), angle=0.0, double_border=True))

    hdr, im = load(chip_entries, "wrk_f01.agf")
    save("wrk_f01.agf", hdr, make_rubber_stamp(
        im.size, ["ACTIVE"], (228, 28, 36), angle=12.0, double_border=False, white_bg=True,
    ))

    # --- A6. Options (opt_*) ---
    opt_a00_hdr, opt_a00_raw = load(chip_entries, "opt_a00.agf")
    save("opt_a00.agf", opt_a00_hdr, localize_opt_a00(opt_a00_raw))

    opt_btn_specs: list[tuple[str, tuple[int, int], str, int, tuple[int, int, int] | None]] = [
        ("opt_a01.agf", (60, 565), "Back to Game", 2, None),
        ("opt_a02.agf", (307, 565), "To Title", 2, None),
        ("opt_a03.agf", (554, 565), "Exit Game", 2, None),
        ("opt_c00.agf", (364, 117), "Fast", 3, (235, 45, 45)),
        ("opt_c01.agf", (572, 117), "Pretty", 3, (40, 170, 245)),
        ("opt_h00.agf", (364, 189), "Fast", 3, (240, 40, 40)),
        ("opt_h01.agf", (468, 189), "Normal", 3, (175, 220, 40)),
        ("opt_h02.agf", (572, 189), "Slow", 3, (45, 215, 195)),
        ("opt_h03.agf", (676, 189), "Off", 3, (75, 70, 240)),
        ("opt_i00.agf", (364, 225), "Fast-Fwd", 3, (235, 40, 45)),
        ("opt_i01.agf", (572, 225), "Hide UI", 3, (40, 175, 250)),
        ("opt_n00.agf", (364, 333), "Normal", 3, (240, 45, 45)),
        ("opt_n01.agf", (459, 333), "Fast", 3, (50, 225, 105)),
        ("opt_n02.agf", (607, 333), "Max", 3, (95, 75, 250)),
        ("opt_p00.agf", (364, 405), "Reset", 3, (235, 45, 45)),
        ("opt_p01.agf", (572, 405), "Keep", 3, (40, 175, 250)),
    ]
    for fname, oxy, label, nst, s2col in opt_btn_specs:
        hdr, im = load(chip_entries, fname)
        save(fname, hdr, localize_opt_button(im, opt_a00_raw, oxy, label, nst, s2col))

    hdr, im = load(chip_entries, "opt_q00.agf")
    save("opt_q00.agf", hdr, localize_stacked_button(
        im, "Key Config", n_states=2,
        x_wipe=(12, 240), x_text=(14, 238), y_margin=6,
        align="center", max_size=19,
    ))

    # --- A7. Save/Load & Backlog (sav_*, log_*) ---
    hdr, im = load(chip_entries, "sav_a05.agf")
    save("sav_a05.agf", hdr, localize_stacked_button(
        im, "Back", n_states=2,
        x_wipe=(10, 118), x_text=(10, 122), y_margin=9,
        align="center", max_size=24,
    ))

    hdr, im = load(chip_entries, "log_a01.agf")
    save("log_a01.agf", hdr, localize_vertical_back_button(
        im, y_ranges=[(60, 178), (248, 366)], x_inset=8,
        glow_colors=[(0, 0, 0), (235, 220, 20)],
    ))

    hdr, im = load(chip_entries, "log_a02.agf")
    save("log_a02.agf", hdr, localize_stacked_button(
        im, "Play", n_states=3,
        x_wipe=(6, 98), x_text=(8, 98), y_margin=4,
        align="center", max_size=16, state_styles=["idle", "active", "blank"],
    ))

    # =======================================================================
    # PART B: etc.vfs
    # =======================================================================

    # --- B1. Traps (tro_*) ---
    hdr, im = load(etc_entries, "tro_a00.agf")
    save("tro_a00.agf", hdr, localize_trap_prompt_parchment(im))

    for fname, label in [("tro_a01.agf", "Throw Open"), ("tro_a02.agf", "Give Up")]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(34, 318), x_text=(34, 318), y_margin=6,
            align="center", max_size=21,
        ))

    for fname, label in [
        ("tro_b00.agf", "Explosion"), ("tro_b01.agf", "Shock"), ("tro_b02.agf", "Flame"),
        ("tro_b03.agf", "Dark"), ("tro_b04.agf", "Mist"), ("tro_b05.agf", "Acid"),
        ("tro_b06.agf", "Alarm"), ("tro_b07.agf", "Warp"), ("tro_b08.agf", "No Trap"),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(32, 140), x_text=(30, 142), y_margin=6,
            align="center", max_size=19,
        ))

    # --- B2. Key Config (kyc_*) ---
    hdr, im = load(etc_entries, "kyc_a00.agf")
    save("kyc_a00.agf", hdr, localize_kyc_a00(im))

    for fname, label in [
        ("kyc_a01.agf", "Bind All"),
        ("kyc_a02.agf", "Type A"),
        ("kyc_a03.agf", "Type B"),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_2x2_bevel_button(im, label, inset_x=12, inset_y=8, max_size=22))

    hdr, im = load(etc_entries, "kyc_a05.agf")
    save("kyc_a05.agf", hdr, localize_stacked_button(
        im, "Done", n_states=2,
        x_wipe=(32, 140), x_text=(32, 140), y_margin=6,
        align="center", max_size=20,
    ))

    hdr, im = load(etc_entries, "kyc_b00.agf")
    save("kyc_b00.agf", hdr, localize_kyc_b00(im))

    # --- B3. Number Input (nsw_a00) ---
    hdr, im = load(etc_entries, "nsw_a00.agf")
    save("nsw_a00.agf", hdr, localize_nsw_a00(im))

    # --- B4. Status Icons (stt_b00..b07) ---
    short_codes = ["PSN", "PET", "PAR", "CNF", "BLD", "FER", "WKN", "FRZ"]
    for i, code in enumerate(short_codes):
        hdr, im = load(etc_entries, f"stt_b{i:02d}.agf")
        save(f"stt_b{i:02d}.agf", hdr, localize_stt_badge(im, code))

    # --- B5. Party / Hire (emp_*) ---
    # Shared spotless references from etc.vfs
    _, gold_hdr_ref = load(etc_entries, "shp_a00.agf")
    _, emp_d01_raw = load(etc_entries, "emp_d01.agf")
    blank_green_cell = emp_d01_raw.crop((3, 0, 29, 25))

    hdr, im = load(etc_entries, "emp_a00.agf")
    save("emp_a00.agf", hdr, localize_emp_a00(im))

    for fname, label in [("emp_c00.agf", "Hire"), ("emp_c01.agf", "List"), ("emp_c02.agf", "Party")]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=3,
            x_wipe=(31, 101), x_text=(29, 103), y_margin=6,
            align="center", max_size=18, state_styles=["idle", "active", "active"],
        ))

    hdr, im = load(etc_entries, "emp_c03.agf")
    save("emp_c03.agf", hdr, localize_stacked_button(
        im, "Back", n_states=2,
        x_wipe=(31, 101), x_text=(29, 103), y_margin=6,
        align="center", max_size=18,
    ))

    hdr, im = load(etc_entries, "emp_d00.agf")
    save("emp_d00.agf", hdr, localize_gold_header(
        im, "Current Party", wipe_box=(6, 6, 159, 34), sample_x=20,
        text_box=(8, 4, 166, 36), align="left", max_size=20, ref_img=gold_hdr_ref,
    ))

    hdr, im = load(etc_entries, "emp_d01.agf")
    save("emp_d01.agf", hdr, localize_green_header_bar(im, [
        (3, 29, None), (36, 198, "Name"), (205, 331, "Race"), (338, 373, "Lv"), (379, 412, "Rk"),
    ], blank_cell_ref=blank_green_cell))

    hdr, im = load(etc_entries, "emp_h01.agf")
    save("emp_h01.agf", hdr, localize_black_stat_box(im, "Rank Cap", wipe_x1=128))

    hdr, im = load(etc_entries, "emp_i00.agf")
    save("emp_i00.agf", hdr, localize_gold_header(
        im, "Hire List", wipe_box=(6, 6, 156, 34), sample_x=20,
        text_box=(8, 4, 165, 36), align="left", max_size=20, ref_img=gold_hdr_ref,
    ))

    hdr, im = load(etc_entries, "emp_i01.agf")
    save("emp_i01.agf", hdr, localize_green_header_bar(im, [
        (3, 164, "Name"), (171, 295, "Race"), (302, 379, "Cost"), (386, 415, "Rk"),
    ], blank_cell_ref=blank_green_cell))

    hdr, im = load(etc_entries, "emp_l02.agf")
    save("emp_l02.agf", hdr, localize_emp_l02(im))

    for fname, label in [("emp_l05.agf", "Hire"), ("emp_l06.agf", "Back"), ("emp_n02.agf", "Done")]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(31, 121), x_text=(29, 123), y_margin=6,
            align="center", max_size=18,
        ))

    for fname, label in [("emp_l07.agf", "Rename"), ("emp_l08.agf", "Fire")]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=3,
            x_wipe=(33, 167), x_text=(31, 169), y_margin=6,
            align="center", max_size=19, state_styles=["idle", "active", "disabled"],
        ))

    hdr, im = load(etc_entries, "emp_l09.agf")
    save("emp_l09.agf", hdr, localize_stacked_button(
        im, "Back", n_states=2,
        x_wipe=(33, 167), x_text=(31, 169), y_margin=6,
        align="center", max_size=19,
    ))

    for i, code in enumerate(short_codes):
        hdr, im = load(etc_entries, f"emp_m{i:02d}.agf")
        save(f"emp_m{i:02d}.agf", hdr, localize_emp_m_badge(im, code))

    hdr, im = load(etc_entries, "emp_n00.agf")
    emp_n00_img = localize_gold_header(
        im, "Carry-Over", wipe_box=(6, 6, 160, 34), sample_x=20,
        text_box=(8, 4, 165, 36), align="left", max_size=20, ref_img=gold_hdr_ref,
    )
    # Clear final 4px dash tip of 'ー' inside upper-right gold bevel (before diagonal)
    wipe_vertical_gradient(emp_n00_img, (159, 10, 167, 25), sample_x=20, ref_img=gold_hdr_ref, ref_box_y0=10)
    save("emp_n00.agf", hdr, emp_n00_img)

    hdr, im = load(etc_entries, "emp_n01.agf")
    save("emp_n01.agf", hdr, localize_black_stat_box(im, "Carry-Over", wipe_x1=128))

    # --- B6. Shop / Storage / Maintenance (shp_*) ---
    for fname, label, wx1 in [
        ("shp_a00.agf", "Storage", 159),
        ("shp_d00.agf", "Shop", 159),
        ("shp_j00.agf", "Sell", 159),
        ("shp_j09.agf", "Item Maintenance", 277),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_gold_header(
            im, label, wipe_box=(6, 6, wx1, 34), sample_x=20,
            text_box=(8, 4, wx1 + 4, 36), align="left", max_size=20, ref_img=gold_hdr_ref,
        ))

    for fname, label in [
        ("shp_a06.agf", "Back"), ("shp_d07.agf", "Back"),
        ("shp_k07.agf", "Repair"), ("shp_k08.agf", "Uncurse"),
        ("shp_k09.agf", "Appraise"), ("shp_k10.agf", "Unlock"),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(33, 127), x_text=(31, 129), y_margin=6,
            align="center", max_size=19,
        ))

    hdr, im = load(etc_entries, "shp_a07.agf")
    save("shp_a07.agf", hdr, localize_green_header_bar(
        im, [(3, 32, "Type"), (39, 331, "Name")], blank_cell_ref=blank_green_cell,
    ))

    hdr, im = load(etc_entries, "shp_d01.agf")
    save("shp_d01.agf", hdr, localize_green_header_bar(im, [
        (3, 30, "Type"), (37, 221, "Name"), (228, 312, "Price"), (319, 346, "Own"),
    ], blank_cell_ref=blank_green_cell))

    for fname, label in [("shp_e01.agf", "Bag"), ("shp_e02.agf", "Box")]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_2x2_bevel_button(im, label, inset_x=15, inset_y=5, max_size=15, dim_top_left=False))

    hdr, im = load(etc_entries, "shp_f00.agf")
    save("shp_f00.agf", hdr, localize_shp_f00(im))

    for fname, label, wx0, wx1 in [
        ("shp_f01.agf", "Buy", 31, 109),
        ("shp_f02.agf", "Back", 30, 90),
        ("shp_k05.agf", "Sell", 31, 109),
        ("shp_k06.agf", "Back", 30, 90),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(wx0, wx1), x_text=(wx0 - 2, wx1 + 2), y_margin=6,
            align="center", max_size=18,
        ))

    hdr, im = load(etc_entries, "shp_f05.agf")
    save("shp_f05.agf", hdr, localize_shp_f05(im))

    hdr, im = load(etc_entries, "shp_g01.agf")
    save("shp_g01.agf", hdr, localize_shp_g01(im))

    for i, ch in enumerate(["W", "S", "H", "B", "A", "F", "O"], start=1):
        hdr, im = load(etc_entries, f"shp_h{i:02d}.agf")
        save(f"shp_h{i:02d}.agf", hdr, localize_shp_h_equip_badge(im.size, ch))

    for fname, label in [
        ("shp_i00.agf", "Equip"), ("shp_i01.agf", "Unequip"), ("shp_i02.agf", "Use"),
        ("shp_i03.agf", "To Storage"), ("shp_i04.agf", "To Bag"), ("shp_i05.agf", "Appraise"),
        ("shp_i06.agf", "Unlock"), ("shp_i07.agf", "Back"), ("shp_i08.agf", "Discard"),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=3,
            x_wipe=(32, 128), x_text=(30, 130), y_margin=6,
            align="center", max_size=18, state_styles=["idle", "active", "disabled"],
        ))

    hdr, im = load(etc_entries, "shp_j02.agf")
    save("shp_j02.agf", hdr, localize_green_header_bar(im, [
        (3, 56, "All"), (63, 116, "Wpn"), (123, 176, "Arm"),
        (183, 236, "Item"), (243, 296, "Key"), (303, 356, "Misc"),
        (363, 464, None),
    ], dim_text=True))

    hdr, im = load(etc_entries, "shp_j03.agf")
    save("shp_j03.agf", hdr, localize_green_header_bar(im, [
        (3, 74, "Loc"), (81, 108, "Eq"), (115, 142, "Type"), (149, 342, "Name"), (349, 439, "Price"),
    ], blank_cell_ref=blank_green_cell))

    hdr, im = load(etc_entries, "shp_j04.agf")
    save("shp_j04.agf", hdr, localize_shp_j04(im.size))

    for fname, label in [
        ("shp_j10.agf", "All"), ("shp_j11.agf", "Wpn"), ("shp_j12.agf", "Arm"),
        ("shp_j13.agf", "Item"), ("shp_j14.agf", "Key"), ("shp_j15.agf", "Misc"),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_2x2_bevel_button(im, label, inset_x=7, inset_y=4, max_size=14))

    hdr, im = load(etc_entries, "shp_k04.agf")
    save("shp_k04.agf", hdr, localize_shp_k04(im))

    for fname, label in [
        ("shp_l00.agf", "Phys ATK"), ("shp_l01.agf", "Phys DEF"),
        ("shp_l02.agf", "Magic ATK"), ("shp_l03.agf", "Magic DEF"),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_shp_l_stat(im, label))

    # --- B7. Skills (skl_*) ---
    hdr, im = load(etc_entries, "skl_a00.agf")
    save("skl_a00.agf", hdr, localize_gold_header(
        im, "Learn Skills", wipe_box=(6, 6, 159, 34), sample_x=20,
        text_box=(8, 4, 165, 36), align="left", max_size=20, ref_img=gold_hdr_ref,
    ))

    hdr, im = load(etc_entries, "skl_a01.agf")
    save("skl_a01.agf", hdr, localize_stacked_button(
        im, "Back", n_states=2,
        x_wipe=(31, 125), x_text=(30, 126), y_margin=6,
        align="center", max_size=19,
    ))

    hdr, im = load(etc_entries, "skl_a02.agf")
    save("skl_a02.agf", hdr, localize_green_header_bar(im, [
        (3, 95, "Type"), (102, 266, "Skill Name"), (273, 300, "LV"), (307, 344, "SP"),
    ], blank_cell_ref=blank_green_cell))

    hdr, im = load(etc_entries, "skl_a08.agf")
    save("skl_a08.agf", hdr, localize_skl_a08(im))

    for fname, label, wx0, wx1 in [
        ("skl_a09.agf", "Learn", 34, 218),
        ("skl_a10.agf", "Level Up", 34, 218),
        ("skl_a11.agf", "Cancel", 32, 140),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(wx0, wx1), x_text=(wx0, wx1), y_margin=6,
            align="center", max_size=20,
        ))

    hdr, im = load(etc_entries, "skl_a14.agf")
    save("skl_a14.agf", hdr, localize_skl_a14(im.size))

    hdr, im = load(etc_entries, "skl_a15.agf")
    save("skl_a15.agf", hdr, localize_skl_a15(im.size))

    hdr, im = load(etc_entries, "skl_b00.agf")
    save("skl_b00.agf", hdr, localize_skl_b00(im))

    skl_pill_labels = [
        "Fatal", "Crit", "Back", "Poison", "Petrify", "Paralyze",
        "Confuse", "Blind", "Fear", "Weaken", "Frenzy",
    ]
    for i, label in enumerate(skl_pill_labels, start=1):
        hdr, im = load(etc_entries, f"skl_b{i:02d}.agf")
        save(f"skl_b{i:02d}.agf", hdr, localize_skl_pill(im, label))

    hdr, im = load(etc_entries, "skl_c00.agf")
    save("skl_c00.agf", hdr, localize_gold_header(
        im, "Skills / Items", wipe_box=(6, 6, 266, 34), sample_x=20,
        text_box=(8, 4, 266, 36), align="left", max_size=20, ref_img=gold_hdr_ref,
    ))

    hdr, im = load(etc_entries, "skl_c01.agf")
    save("skl_c01.agf", hdr, localize_green_header_bar(im, [(3, 264, "Action"), (271, 344, "Uses")]))

    hdr, im = load(etc_entries, "skl_c02.agf")
    save("skl_c02.agf", hdr, localize_stacked_button(
        im, "Use", n_states=3,
        x_wipe=(34, 218), x_text=(34, 218), y_margin=6,
        align="center", max_size=20, state_styles=["idle", "active", "disabled"],
    ))

    # --- B8. Extra Gallery (exm_*, exc_*, exe_*, exo_*, exs_*) ---
    hdr, im = load(etc_entries, "exm_a01.agf")
    save("exm_a01.agf", hdr, localize_stacked_button(
        im, "Back", n_states=2,
        x_wipe=(32, 140), x_text=(32, 140), y_margin=6,
        align="center", max_size=20,
    ))

    for fname, label in [
        ("exm_b00.agf", "Music"),
        ("exm_b01.agf", "CG Gallery"),
        ("exm_b02.agf", "Scene Replay"),
        ("exm_b03.agf", "Extras"),
        ("exm_b04.agf", "Quiz"),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(8, 194), x_text=(14, 192), y_margin=7,
            align="left", max_size=24,
        ))

    hdr, im = load(etc_entries, "exm_b05.agf")
    save("exm_b05.agf", hdr, localize_stacked_button(
        im, "Game Hints", n_states=2,
        x_wipe=(38, 178), x_text=(36, 180), y_margin=7,
        align="center", max_size=22,
    ))

    # Fullscreen Extra backgrounds (800x600) — wipe ONLY the top-left gold banner text!
    for fname, label in [
        ("exc_a00.agf", "CG Gallery"),
        ("exe_a00.agf", "Scene Replay"),
        ("exo_a00.agf", "Extras"),
        ("exs_a00.agf", "Music"),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_gold_header(
            im, label, wipe_box=(10, 12, 340, 42), sample_x=310,
            text_box=(16, 10, 340, 44), align="left", max_size=24,
        ))

    hdr, im = load(etc_entries, "exc_a02.agf")
    save("exc_a02.agf", hdr, localize_vertical_back_button(
        im, y_ranges=[(48, 144), (239, 335)], x_inset=7,
        glow_colors=[(0, 0, 0), (30, 235, 160)],
    ))

    for fname, label, wx0, wx1 in [
        ("exe_a02.agf", "Play Scene", 34, 166),
        ("exe_a03.agf", "Back", 32, 140),
        ("exo_a02.agf", "Play Extra", 34, 166),
        ("exo_a03.agf", "Back", 32, 140),
        ("exs_a05.agf", "Back", 32, 140),
    ]:
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=2,
            x_wipe=(wx0, wx1), x_text=(wx0 - 2, wx1 + 2), y_margin=6,
            align="center", max_size=20,
        ))

    # All 36 Music BGM Track Buttons (`exs_b00`..`exs_b35`)
    bgm_tracks_narrow: list[str | list[str]] = [
        "Bunny Black",
        "My Home",
        "Gyungyuscar",
        "The Gate",
        "The Forest",
        "The Throne",
        "Castle Town",
        "Demon Lord",
        "Princess",
        "Captive",
        "Tension",
        "Relaxing",
        "Curse",
        "Labyrinth / Cave",
        "Labyrinth / Calamity",
        "Labyrinth / Shrine",
        "Labyrinth / Storm",
        "Labyrinth / Palace",
        "Labyrinth / Flame",
        "Labyrinth / Ice",
        "Labyrinth / Forest",
        "Battle / Intruder",
        "Battle / Monster",
        "Battle / Boss",
        "Safe Return",
        ["H-Scene /", "Soft Roll"],
        ["H-Scene /", "Soft Touch"],
        ["H-Scene /", "Wild Back"],
        ["H-Scene /", "Wild Rock"],
        ["H-Scene /", "Wild Chain"],
        ["H-Scene /", "Wild Hunt"],
        "Hot Springs",
    ]
    _, exs_narrow_ref = load(etc_entries, "exs_b04.agf")
    for i, label in enumerate(bgm_tracks_narrow):
        fname = f"exs_b{i:02d}.agf"
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=3,
            x_wipe=(34, 186), x_text=(37, 184), y_margin=5,
            align="left", max_size=16 if isinstance(label, str) else 13,
            state_styles=["idle", "active", "hgrad"],
            ref_img=exs_narrow_ref, sample_x=150,
            hgrad_ref_img=exs_narrow_ref, hgrad_sample_y=96,
        ))

    _, exs_wide_ref = load(etc_entries, "exs_b32.agf")
    bgm_tracks_wide = [
        "Paradise Alley",
        "Paradise Alley (Karaoke Ver.)",
        "Paradise Alley (Short Ver.)",
        "Paradise Alley (Short Karaoke Ver.)",
    ]
    for j, label in enumerate(bgm_tracks_wide):
        fname = f"exs_b{32 + j:02d}.agf"
        hdr, im = load(etc_entries, fname)
        save(fname, hdr, localize_stacked_button(
            im, label, n_states=3,
            x_wipe=(32, 581), x_text=(36, 578), y_margin=5,
            align="left", max_size=17,
            state_styles=["idle", "active", "hgrad"],
            ref_img=exs_wide_ref, sample_x=500,
            hgrad_ref_img=exs_wide_ref, hgrad_sample_y=85,
        ))

    # Write output files if requested
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        for fname, raw in sorted(results.items()):
            (out_dir / fname).write_bytes(raw)

    return results


# ---------------------------------------------------------------------------
# 9. Verification & QA Contact Sheet Renderer
# ---------------------------------------------------------------------------

def verify_roundtrip(
    results: dict[str, bytes],
    game_dir: Path = aoi_codec.DEFAULT_GAME_DIR,
) -> None:
    """Verify 100% lossless decode_agf round-trip, exact (w, h), and exact 116-byte header."""
    orig_map: dict[str, bytes] = {}
    for vfs_name in ("chip.vfs", "etc.vfs"):
        for e in aoi_codec.read_vfs(game_dir / vfs_name):
            orig_map[e.name.lower()] = e.data

    for fname, raw in sorted(results.items()):
        assert fname in orig_map, f"Generated unknown file {fname}"
        ohdr, ow, oh, _ = aoi_codec.decode_agf(orig_map[fname])
        nhdr, nw, nh, nbgra = aoi_codec.decode_agf(raw)
        assert len(nhdr) == 116 and len(ohdr) == 116, f"Header len mismatch in {fname}"
        assert (nw, nh) == (ow, oh), f"Dimension mismatch in {fname}: {(nw, nh)} != {(ow, oh)}"
        # Exact header preservation except file-size field at offset 8..12
        assert nhdr[:8] == ohdr[:8] and nhdr[12:] == ohdr[12:], f"Header bytes mutated in {fname}"
        # Re-encode & re-decode pixel-exact check
        re_raw = aoi_codec.encode_agf(nhdr, nbgra)
        _, rw, rh, rbgra = aoi_codec.decode_agf(re_raw)
        assert (rw, rh) == (nw, nh) and rbgra == nbgra, f"Round-trip pixel mismatch in {fname}"


def _render_sheet(
    items: list[tuple[str, Image.Image]],
    out_path: Path,
    cols: int = 4,
    thumb_max: tuple[int, int] = (320, 260),
) -> None:
    if not items:
        return
    pad = 14
    lbl_h = 18
    cell_w = max(min(im.size[0], thumb_max[0]) for _, im in items) + 12
    cell_w = max(cell_w, 180)
    rows_n = math.ceil(len(items) / cols)

    # Compute per-row height so tall sheets stay compact
    row_heights: list[int] = []
    scaled: list[tuple[str, Image.Image]] = []
    for name, im in items:
        w, h = im.size
        s = min(1.0, thumb_max[0] / w, thumb_max[1] / h)
        if s < 1.0:
            im = im.resize((max(1, int(w * s)), max(1, int(h * s))), Image.Resampling.LANCZOS)
        scaled.append((f"{name} ({w}x{h})", im))

    for r in range(rows_n):
        row_items = scaled[r * cols : (r + 1) * cols]
        rh = max(im.size[1] for _, im in row_items) + lbl_h + pad
        row_heights.append(rh)

    sheet_w = cols * (cell_w + pad) + pad
    sheet_h = sum(row_heights) + pad
    canvas = Image.new("RGBA", (sheet_w, sheet_h), (24, 24, 34, 255))
    draw = ImageDraw.Draw(canvas)
    f_lbl = get_font("sans_semi", 11)

    y_cur = pad
    for r in range(rows_n):
        row_items = scaled[r * cols : (r + 1) * cols]
        for c, (cap, im) in enumerate(row_items):
            x_cur = pad + c * (cell_w + pad)
            draw.text((x_cur, y_cur), cap, font=f_lbl, fill=(215, 195, 130, 255))
            # Subtle checkerboard box behind sprite to make alpha/edges obvious
            bw, bh = im.size
            bx, by = x_cur, y_cur + lbl_h
            draw.rectangle((bx - 1, by - 1, bx + bw, by + bh), fill=(38, 40, 54, 255), outline=(65, 68, 86, 255))
            canvas.alpha_composite(im, (bx, by))
        y_cur += row_heights[r]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_path)


def render_qa_sheets(results: dict[str, bytes], qa_dir: Path) -> list[Path]:
    """Render grouped visual QA contact sheets into `qa_dir`."""
    decoded: dict[str, Image.Image] = {}
    for fname, raw in sorted(results.items()):
        _, im = agf_to_rgba(raw)
        decoded[fname] = im

    groups: list[tuple[str, Iterable[str], int, tuple[int, int]]] = [
        ("qa_chip_mai.png", [k for k in decoded if k.startswith("mai_")], 4, (280, 240)),
        ("qa_chip_dun_btl.png", [k for k in decoded if k.startswith(("dun_", "btl_", "sav_", "log_"))], 4, (320, 220)),
        ("qa_chip_bte.png", [k for k in decoded if k.startswith("bte_")], 6, (160, 80)),
        ("qa_chip_brs_wrk.png", [k for k in decoded if k.startswith(("brs_", "wrk_"))], 4, (320, 260)),
        ("qa_chip_opt.png", [k for k in decoded if k.startswith("opt_")], 4, (400, 300)),
        ("qa_etc_emp.png", [k for k in decoded if k.startswith("emp_")], 4, (320, 240)),
        ("qa_etc_shp.png", [k for k in decoded if k.startswith("shp_")], 4, (320, 220)),
        ("qa_etc_skl.png", [k for k in decoded if k.startswith("skl_")], 4, (320, 260)),
        ("qa_etc_tro_kyc_nsw_stt.png", [k for k in decoded if k.startswith(("tro_", "kyc_", "nsw_", "stt_"))], 4, (320, 240)),
        ("qa_etc_extra_bgm.png", [k for k in decoded if k.startswith(("exm_", "exc_", "exe_", "exo_", "exs_"))], 4, (340, 220)),
    ]

    paths: list[Path] = []
    for sheet_name, keys, cols, tmax in groups:
        key_list = sorted(keys)
        if not key_list:
            continue
        p = qa_dir / sheet_name
        _render_sheet([(k, decoded[k]) for k in key_list], p, cols=cols, thumb_max=tmax)
        paths.append(p)
    return paths


def main() -> None:
    ap = argparse.ArgumentParser(description="Localize Bunny Black v1.11 UI .agf graphics.")
    ap.add_argument("--game-dir", type=Path, default=aoi_codec.DEFAULT_GAME_DIR)
    ap.add_argument("--out-dir", type=Path, default=Path("work/ui_agf_out"))
    ap.add_argument("--qa-dir", type=Path, default=Path("work/ui_agf_qa"))
    args = ap.parse_args()

    results = generate_localized_agfs(args.game_dir, args.out_dir)
    verify_roundtrip(results, args.game_dir)
    qa_paths = render_qa_sheets(results, args.qa_dir)

    total_bytes = sum(len(b) for b in results.values())
    chip_cnt = sum(1 for k in results if k.startswith(("mai_", "dun_", "btl_", "bte_", "brs_", "wrk_", "opt_", "sav_", "log_")))
    etc_cnt = len(results) - chip_cnt
    print(f"[PASS] Localized {len(results)} UI .agf files (chip.vfs: {chip_cnt}, etc.vfs: {etc_cnt})")
    print(f"[PASS] Total encoded size: {total_bytes:,} bytes ({total_bytes / (1024 * 1024):.2f} MiB)")
    print(f"[PASS] 100% lossless decode_agf() round-trip verified on all {len(results)} files")
    print(f"[PASS] Generated {len(qa_paths)} QA contact sheets in {args.qa_dir}:")
    for p in qa_paths:
        print(f"  - {p}")


if __name__ == "__main__":
    main()
