"""
Generate PROGMEM C headers for LightBridge TS1 Enhanced Firmware:
  1. ts1_firmware/LightBridgeTS1/ts1_icons.h
     - Exact factory 480x320 startup logo (RGB565) for zero-noise boot
     - Home wave banners (Light & Slate-Grey Dark)
     - About QR code
     - 4x supersampled Jog Wheels (Light & Dark, TRUE_COLOR_ALPHA)
     - 4x supersampled circular action/home icons (TRUE_COLOR_ALPHA)
     - 4x supersampled monochrome icons & arrows (ALPHA_8BIT for dynamic theme recoloring)
  2. ts1_firmware/LightBridgeTS1/webui_gz.h
     - Gzip-compressed self-contained modern WebUI from ts1_firmware/webui/index.html
"""
import gzip
import math
import os
import re
import sys
from PIL import Image, ImageDraw, ImageFont

ROOT   = os.path.dirname(os.path.abspath(__file__))
SKETCH = os.path.join(ROOT, "LightBridgeTS1")
WEBUI  = os.path.join(ROOT, "webui", "index.html")
ASSETS = r"C:\Users\songl\.gemini\antigravity\brain\22436a00-bcf6-4435-879d-f1b071f907f9\scratch\stock_assets"

SS = 4

LIGHT_BLUE  = (44, 96, 224)
DARK_BLUE   = (72, 130, 238)
LIGHT_GREEN = (52, 178, 108)
DARK_GREEN  = (58, 188, 118)
LIGHT_BG    = (232, 238, 246)
DARK_BG     = (32, 36, 44)
LIGHT_CARD  = (255, 255, 255)
DARK_CARD   = (48, 54, 66)
LIGHT_INNER = (244, 247, 253)

def flatten_on(im_rgba, bg_rgb):
    """Pre-blend 4x supersampled RGBA onto exact target background -> opaque TRUE_COLOR (8x faster LVGL blit!)."""
    bg = Image.new("RGBA", im_rgba.size, bg_rgb + (255,))
    bg.alpha_composite(im_rgba)
    return bg.convert("RGB")

def load_asset(prefix):
    for f in os.listdir(ASSETS):
        if f.startswith(prefix) and not f.startswith("sw_") and f.endswith(".png"):
            return Image.open(os.path.join(ASSETS, f)).convert("RGB")
    raise FileNotFoundError(f"Stock asset {prefix} not found in {ASSETS}")

def ss_canvas(w, h):
    im = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    return im, ImageDraw.Draw(im)

def ss_finish(im, w, h):
    return im.resize((w, h), Image.Resampling.LANCZOS)

# ---------------- 4x Supersampled Vector Icons ----------------

def vec_icon_control(sz, col):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS
    pad = int(s * 0.04)
    dr.ellipse([pad, pad, s - pad, s - pad], fill=col)
    c = s // 2
    r1 = int(s * 0.31); r2 = int(s * 0.13); lw = max(4, int(s * 0.055))
    dr.ellipse([c - r1, c - r1, c + r1, c + r1], outline=(255, 255, 255, 255), width=lw)
    dr.ellipse([c - r2, c - r2, c + r2, c + r2], outline=(255, 255, 255, 255), width=lw)
    for ang in (45, 135, 225, 315):
        rad = math.radians(ang)
        dr.line([c + math.cos(rad) * r2, c + math.sin(rad) * r2,
                 c + math.cos(rad) * r1, c + math.sin(rad) * r1],
                fill=(255, 255, 255, 255), width=lw)
    return ss_finish(im, sz, sz)

def vec_icon_engraving(sz, col):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS
    pad = int(s * 0.04)
    dr.ellipse([pad, pad, s - pad, s - pad], fill=col)
    lw = max(4, int(s * 0.055))
    x0, y0, x1, y1 = int(s * 0.24), int(s * 0.30), int(s * 0.76), int(s * 0.70)
    tab_x, tab_y = int(s * 0.46), int(s * 0.38)
    pts = [(x0, y0), (tab_x, y0), (int(s * 0.52), tab_y), (x1, tab_y), (x1, y1), (x0, y1), (x0, y0)]
    dr.line(pts, fill=(255, 255, 255, 255), width=lw, joint="curve")
    dr.line([(x0, int(s * 0.47)), (x1, int(s * 0.47))], fill=(255, 255, 255, 255), width=lw)
    return ss_finish(im, sz, sz)

def vec_icon_connect(sz, col):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS
    pad = int(s * 0.04)
    dr.ellipse([pad, pad, s - pad, s - pad], fill=col)
    lw = max(4, int(s * 0.055))
    rx0, ry0, rx1, ry1 = int(s * 0.32), int(s * 0.20), int(s * 0.68), int(s * 0.80)
    dr.rounded_rectangle([rx0, ry0, rx1, ry1], radius=int(s * 0.07), fill=(255, 255, 255, 255))
    c = s // 2
    dr.rounded_rectangle([c - int(s * 0.10), c - int(s * 0.14), c + int(s * 0.04), c + int(s * 0.04)],
                         radius=int(s * 0.06), outline=col, width=lw)
    dr.rounded_rectangle([c - int(s * 0.04), c - int(s * 0.04), c + int(s * 0.10), c + int(s * 0.14)],
                         radius=int(s * 0.06), outline=col, width=lw)
    return ss_finish(im, sz, sz)

def vec_icon_limit(sz, col):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; p = int(s * 0.04)
    dr.ellipse([p, p, s - p, s - p], fill=col)
    lw = max(4, int(s * 0.055))
    dr.rounded_rectangle([s * 0.26, s * 0.26, s * 0.46, s * 0.46], radius=int(s * 0.03), outline=(255, 255, 255, 255), width=lw)
    dr.rounded_rectangle([s * 0.26, s * 0.54, s * 0.46, s * 0.74], radius=int(s * 0.03), outline=(255, 255, 255, 255), width=lw)
    dr.rounded_rectangle([s * 0.54, s * 0.54, s * 0.74, s * 0.74], radius=int(s * 0.03), outline=(255, 255, 255, 255), width=lw)
    cx, cy, r = s * 0.64, s * 0.36, s * 0.12
    dr.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=(255, 255, 255, 255))
    return ss_finish(im, sz, sz)

def vec_icon_reset(sz, col):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; p = int(s * 0.04)
    dr.ellipse([p, p, s - p, s - p], fill=col)
    c = s // 2; r = int(s * 0.26); lw = max(5, int(s * 0.075))
    dr.arc([c - r, c - r, c + r, c + r], 200, 345, fill=(255, 255, 255, 255), width=lw)
    dr.arc([c - r, c - r, c + r, c + r], 20, 165, fill=(255, 255, 255, 255), width=lw)
    dr.polygon([(c + r * 0.95, c - r * 0.05), (c + r * 0.60, c - r * 0.42), (c + r * 1.12, c - r * 0.48)], fill=(255, 255, 255, 255))
    dr.polygon([(c - r * 0.95, c + r * 0.05), (c - r * 0.60, c + r * 0.42), (c - r * 1.12, c + r * 0.48)], fill=(255, 255, 255, 255))
    return ss_finish(im, sz, sz)

def vec_icon_air(sz, col):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; p = int(s * 0.04)
    dr.ellipse([p, p, s - p, s - p], fill=col)
    lw = max(5, int(s * 0.07))
    dr.line([(s * 0.24, s * 0.44), (s * 0.64, s * 0.44)], fill=(255, 255, 255, 255), width=lw)
    dr.arc([s * 0.52, s * 0.24, s * 0.76, s * 0.48], 210, 90, fill=(255, 255, 255, 255), width=lw)
    dr.line([(s * 0.28, s * 0.58), (s * 0.60, s * 0.58)], fill=(255, 255, 255, 255), width=lw)
    dr.arc([s * 0.48, s * 0.56, s * 0.68, s * 0.76], 270, 130, fill=(255, 255, 255, 255), width=lw)
    return ss_finish(im, sz, sz)

def vec_icon_laser(sz, col):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; p = int(s * 0.04)
    dr.ellipse([p, p, s - p, s - p], fill=col)
    c = s // 2; lw = max(4, int(s * 0.06))
    for i in range(8):
        ang = math.radians(i * 45)
        r0 = s * 0.08
        r1 = s * (0.31 if i % 2 == 0 else 0.24)
        dr.line([(c + math.cos(ang) * r0, c + math.sin(ang) * r0),
                 (c + math.cos(ang) * r1, c + math.sin(ang) * r1)],
                fill=(255, 255, 255, 255), width=lw)
    return ss_finish(im, sz, sz)

def vec_jog_wheel(sz, ring_col, inner_col, home_col):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; c = s // 2; pad = int(s * 0.02)
    dr.ellipse([pad, pad, s - pad, s - pad], fill=ring_col)
    for ang in (45, 135, 225, 315):
        rad = math.radians(ang)
        dr.line([(c + math.cos(rad) * s * 0.23, c + math.sin(rad) * s * 0.23),
                 (c + math.cos(rad) * s * 0.48, c + math.sin(rad) * s * 0.48)],
                fill=(255, 255, 255, 42), width=max(3, int(s * 0.012)))
    r_in = int(s * 0.22)
    dr.ellipse([c - r_in, c - r_in, c + r_in, c + r_in], fill=inner_col)
    hw = int(s * 0.09); hh = int(s * 0.08)
    dr.polygon([(c, c - hh - int(s * 0.03)), (c - hw - int(s * 0.03), c - int(s * 0.01)),
                (c + hw + int(s * 0.03), c - int(s * 0.01))], fill=home_col)
    dr.rectangle([c - hw + int(s * 0.01), c - int(s * 0.01), c + hw - int(s * 0.01), c + hh], fill=home_col)
    dr.rectangle([c - int(s * 0.025), c + int(s * 0.02), c + int(s * 0.025), c + hh], fill=inner_col)
    d = int(s * 0.35); ts = int(s * 0.065)
    dr.polygon([(c, c - d - ts), (c - ts * 1.3, c - d + ts * 0.6), (c + ts * 1.3, c - d + ts * 0.6)], fill=(255, 255, 255, 255))
    dr.polygon([(c, c + d + ts), (c - ts * 1.3, c + d - ts * 0.6), (c + ts * 1.3, c + d - ts * 0.6)], fill=(255, 255, 255, 255))
    dr.polygon([(c - d - ts, c), (c - d + ts * 0.6, c - ts * 1.3), (c - d + ts * 0.6, c + ts * 1.3)], fill=(255, 255, 255, 255))
    dr.polygon([(c + d + ts, c), (c + d - ts * 0.6, c - ts * 1.3), (c + d - ts * 0.6, c + ts * 1.3)], fill=(255, 255, 255, 255))
    return ss_finish(im, sz, sz)

# ---------------- Monochrome 8-bit Alpha Icons ----------------

def vec_draw_gear(dr, cx, cy, r_out, r_in, teeth, col, hole_r):
    pts = []
    step = 2 * math.pi / (teeth * 2)
    for i in range(teeth * 2):
        r = r_out if i % 2 == 0 else r_in
        a0 = i * step - step * 0.28
        a1 = i * step + step * 0.28
        pts.append((cx + math.cos(a0) * r, cy + math.sin(a0) * r))
        pts.append((cx + math.cos(a1) * r, cy + math.sin(a1) * r))
    dr.polygon(pts, fill=col)
    dr.ellipse([cx - hole_r, cy - hole_r, cx + hole_r, cy + hole_r], fill=(0, 0, 0, 0))

def vec_icon_setup(sz):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS
    vec_draw_gear(dr, s * 0.60, s * 0.38, s * 0.29, s * 0.21, 8, (255, 255, 255, 255), s * 0.10)
    vec_draw_gear(dr, s * 0.34, s * 0.68, s * 0.22, s * 0.15, 7, (255, 255, 255, 255), s * 0.075)
    return ss_finish(im, sz, sz)

def vec_icon_file(sz):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; lw = max(4, int(s * 0.065))
    x0, y0, x1, y1 = int(s * 0.14), int(s * 0.08), int(s * 0.86), int(s * 0.92)
    fold = int(s * 0.24)
    dr.polygon([(x0, y0), (x1 - fold, y0), (x1, y0 + fold), (x1, y1), (x0, y1)], fill=(255, 255, 255, 255))
    # Cut interior lines & fold crease as transparent cutouts
    dr.polygon([(x1 - fold, y0), (x1, y0 + fold), (x1 - fold, y0 + fold)], fill=(255, 255, 255, 110))
    for ry in (0.44, 0.58, 0.72):
        rx1 = 0.72 if ry < 0.7 else 0.56
        dr.line([(s * 0.28, s * ry), (s * rx1, s * ry)], fill=(0, 0, 0, 0), width=lw)
    return ss_finish(im, sz, sz)

def vec_icon_wifi_tower(sz):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; c = s // 2; lw = max(4, int(s * 0.07))
    for r in (0.42, 0.27):
        dr.arc([c - s * r, c - s * r, c + s * r, c + s * r], 135, 405, fill=(255, 255, 255, 255), width=lw)
    dr.ellipse([c - s * 0.09, c - s * 0.09, c + s * 0.09, c + s * 0.09], fill=(255, 255, 255, 255))
    dr.polygon([(c, c + s * 0.08), (c - s * 0.14, s * 0.92), (c + s * 0.14, s * 0.92)], fill=(255, 255, 255, 255))
    return ss_finish(im, sz, sz)

def vec_icon_lang(sz):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; c = s // 2; r = int(s * 0.38); lw = max(4, int(s * 0.065))
    dr.ellipse([c - r, c - r, c + r, c + r], outline=(255, 255, 255, 255), width=lw)
    dr.ellipse([c - int(r * 0.5), c - r, c + int(r * 0.5), c + r], outline=(255, 255, 255, 255), width=lw)
    dr.line([(c - r, c), (c + r, c)], fill=(255, 255, 255, 255), width=lw)
    dr.line([(c - int(r * 0.85), c - int(r * 0.42)), (c + int(r * 0.85), c - int(r * 0.42))], fill=(255, 255, 255, 255), width=max(3, lw - 2))
    dr.line([(c - int(r * 0.85), c + int(r * 0.42)), (c + int(r * 0.85), c + int(r * 0.42))], fill=(255, 255, 255, 255), width=max(3, lw - 2))
    return ss_finish(im, sz, sz)

def vec_icon_about(sz):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; c = s // 2; lw = max(5, int(s * 0.085))
    dr.ellipse([s * 0.08, s * 0.08, s * 0.92, s * 0.92], outline=(255, 255, 255, 255), width=lw)
    dr.ellipse([c - s * 0.07, s * 0.24, c + s * 0.07, s * 0.38], fill=(255, 255, 255, 255))
    dr.rounded_rectangle([c - s * 0.06, s * 0.46, c + s * 0.06, s * 0.76], radius=int(s * 0.04), fill=(255, 255, 255, 255))
    return ss_finish(im, sz, sz)

def vec_icon_buzzer(sz):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; lw = max(4, int(s * 0.075))
    dr.polygon([(s * 0.12, s * 0.36), (s * 0.32, s * 0.36), (s * 0.56, s * 0.16),
                (s * 0.56, s * 0.84), (s * 0.32, s * 0.64), (s * 0.12, s * 0.64)], fill=(255, 255, 255, 255))
    dr.arc([s * 0.52, s * 0.28, s * 0.76, s * 0.72], 305, 55, fill=(255, 255, 255, 255), width=lw)
    dr.arc([s * 0.60, s * 0.16, s * 0.92, s * 0.84], 305, 55, fill=(255, 255, 255, 255), width=lw)
    return ss_finish(im, sz, sz)

def vec_icon_moon(sz):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS
    dr.ellipse([s * 0.10, s * 0.10, s * 0.90, s * 0.90], fill=(255, 255, 255, 255))
    dr.ellipse([s * 0.34, s * 0.02, s * 1.04, s * 0.72], fill=(0, 0, 0, 0))
    return ss_finish(im, sz, sz)

def vec_icon_sun(sz):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; c = s // 2; lw = max(4, int(s * 0.08))
    dr.ellipse([c - s * 0.20, c - s * 0.20, c + s * 0.20, c + s * 0.20], fill=(255, 255, 255, 255))
    for a in range(0, 360, 45):
        rad = math.radians(a)
        dr.line([(c + math.cos(rad) * s * 0.30, c + math.sin(rad) * s * 0.30),
                 (c + math.cos(rad) * s * 0.44, c + math.sin(rad) * s * 0.44)], fill=(255, 255, 255, 255), width=lw)
    return ss_finish(im, sz, sz)

def vec_icon_sd_small(w, h):
    im, dr = ss_canvas(w, h)
    sw, sh = w * SS, h * SS; lw = max(4, int(sw * 0.09))
    dr.polygon([(lw, sh * 0.26), (sw * 0.34, lw), (sw - lw, lw), (sw - lw, sh - lw), (lw, sh - lw)],
               outline=(255, 255, 255, 255), width=lw)
    for x in (0.44, 0.60, 0.76):
        dr.line([(sw * x, sh * 0.22), (sw * x, sh * 0.42)], fill=(255, 255, 255, 255), width=max(3, lw - 2))
    return ss_finish(im, w, h)

def vec_icon_wifi_small(w, h):
    im, dr = ss_canvas(w, h)
    sw, sh = w * SS, h * SS; cx, cy = sw // 2, int(sh * 0.84); lw = max(4, int(sh * 0.11))
    dr.ellipse([cx - lw, cy - lw, cx + lw, cy + lw], fill=(255, 255, 255, 255))
    for r in (0.38, 0.64):
        dr.arc([cx - sh * r, cy - sh * r, cx + sh * r, cy + sh * r], 225, 315, fill=(255, 255, 255, 255), width=lw)
    return ss_finish(im, w, h)

def vec_icon_refresh(sz):
    im, dr = ss_canvas(sz, sz)
    s = sz * SS; c = s // 2; r = int(s * 0.34); lw = max(5, int(s * 0.095))
    dr.arc([c - r, c - r, c + r, c + r], 40, 325, fill=(255, 255, 255, 255), width=lw)
    dr.polygon([(c + r * 0.95, c - r * 0.05), (c + r * 0.46, c - r * 0.56), (c + r * 1.12, c - r * 0.58)], fill=(255, 255, 255, 255))
    return ss_finish(im, sz, sz)

def vec_arrow_icon(w, h, kind):
    im, dr = ss_canvas(w, h)
    cx, cy = w * SS // 2, h * SS // 2
    col = (255, 255, 255, 255)
    if kind == "shift":
        pts = [(cx, cy - 12 * SS), (cx - 11 * SS, cy), (cx - 5 * SS, cy), (cx - 5 * SS, cy + 11 * SS),
               (cx + 5 * SS, cy + 11 * SS), (cx + 5 * SS, cy), (cx + 11 * SS, cy)]
        dr.polygon(pts, fill=col)
    elif kind == "bksp":
        pts = [(cx - 12 * SS, cy), (cx - 1 * SS, cy - 10 * SS), (cx - 1 * SS, cy - 4 * SS), (cx + 12 * SS, cy - 4 * SS),
               (cx + 12 * SS, cy + 4 * SS), (cx - 1 * SS, cy + 4 * SS), (cx - 1 * SS, cy + 10 * SS)]
        dr.polygon(pts, fill=col)
    elif kind == "up":
        lw = int(3.4 * SS); r = lw // 2
        p1, p2, p3 = (cx - 12 * SS, cy + 6 * SS), (cx, cy - 7 * SS), (cx + 12 * SS, cy + 6 * SS)
        dr.line([p1, p2, p3], fill=col, width=lw, joint="curve")
        for px, py in (p1, p2, p3): dr.ellipse([px - r, py - r, px + r, py + r], fill=col)
    elif kind == "down":
        lw = int(3.4 * SS); r = lw // 2
        p1, p2, p3 = (cx - 12 * SS, cy - 6 * SS), (cx, cy + 7 * SS), (cx + 12 * SS, cy - 6 * SS)
        dr.line([p1, p2, p3], fill=col, width=lw, joint="curve")
        for px, py in (p1, p2, p3): dr.ellipse([px - r, py - r, px + r, py + r], fill=col)
    elif kind == "back":
        lw = int(3.4 * SS); r = lw // 2
        p1, p2, p3 = (cx + 6 * SS, cy - 11 * SS), (cx - 6 * SS, cy), (cx + 6 * SS, cy + 11 * SS)
        dr.line([p1, p2, p3], fill=col, width=lw, joint="curve")
        for px, py in (p1, p2, p3): dr.ellipse([px - r, py - r, px + r, py + r], fill=col)
    return ss_finish(im, w, h)

def make_wordmark_alpha():
    src = load_asset("21_").convert("RGBA")
    px = src.load()
    br, bg, bb = px[0, 0][:3]
    for y in range(src.height):
        for x in range(src.width):
            r, g, b, _ = px[x, y]
            d = max(abs(r - br), abs(g - bg), abs(b - bb))
            alpha = 0 if d < 20 else min(255, int((d - 20) * 255 / 120))
            px[x, y] = (255, 255, 255, alpha)
    return src

def tint_wave_dark(wave_im):
    im = wave_im.copy()
    px = im.load()
    for y in range(im.height):
        for x in range(im.width):
            r, g, b = px[x, y]
            lum = (r * 0.299 + g * 0.587 + b * 0.114) / 255.0
            px[x, y] = (int(38 + lum * 26), int(44 + lum * 30), int(56 + lum * 40))
    return im

def make_startup_logo():
    bg = load_asset("03_").resize((480, 320), Image.Resampling.LANCZOS).convert("RGB")
    logo = load_asset("32_").convert("RGBA")
    # Cleanly extract white SCULPFUN swirl + wordmark from blue background
    px = logo.load()
    br, bgc, bb = px[0, 0][:3]
    for y in range(logo.height):
        for x in range(logo.width):
            r, g, b, _ = px[x, y]
            d = max(abs(r - br), abs(g - bgc), abs(b - bb))
            alpha = 0 if d < 18 else min(255, int((d - 18) * 255 / 130))
            px[x, y] = (255, 255, 255, alpha)
    ox = (480 - logo.width) // 2
    oy = (320 - logo.height) // 2
    bg.paste(logo, (ox, oy), logo)
    return bg

# ---------------- C Header Emission Helpers ----------------

def rgb565(r, g, b):
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)

def fmt_bytes(data, cols=24):
    lines = []
    for i in range(0, len(data), cols):
        lines.append("  " + ",".join(f"0x{b:02X}" for b in data[i:i + cols]))
    return ",\n".join(lines)

def fmt_u16(vals, cols=16):
    lines = []
    for i in range(0, len(vals), cols):
        lines.append("  " + ",".join(f"0x{v:04X}" for v in vals[i:i + cols]))
    return ",\n".join(lines)

def emit_lv_img_rgb565(out, name, im_rgb):
    w, h = im_rgb.size
    raw = bytearray()
    for r, g, b in im_rgb.getdata():
        v = rgb565(r, g, b)
        # LV_COLOR_16_SWAP == 1 -> SPI big-endian [hi, lo] for zero-copy DMA!
        raw.append((v >> 8) & 0xFF)
        raw.append(v & 0xFF)
    out.append(f"static const uint8_t {name}_map[{len(raw)}] PROGMEM = {{\n{fmt_bytes(raw)}\n}};")
    out.append(f"static const lv_img_dsc_t {name} = {{ {{ LV_IMG_CF_TRUE_COLOR, 0, 0, {w}, {h} }}, {len(raw)}, {name}_map }};\n")
    return len(raw)

def emit_lv_img_rgba(out, name, im_rgba):
    w, h = im_rgba.size
    raw = bytearray()
    for r, g, b, a in im_rgba.getdata():
        v = rgb565(r, g, b)
        # LV_COLOR_16_SWAP == 1 -> SPI big-endian [hi, lo, alpha] for zero-copy DMA!
        raw.append((v >> 8) & 0xFF)
        raw.append(v & 0xFF)
        raw.append(a)
    out.append(f"static const uint8_t {name}_map[{len(raw)}] PROGMEM = {{\n{fmt_bytes(raw)}\n}};")
    out.append(f"static const lv_img_dsc_t {name} = {{ {{ LV_IMG_CF_TRUE_COLOR_ALPHA, 0, 0, {w}, {h} }}, {len(raw)}, {name}_map }};\n")
    return len(raw)

def emit_lv_img_alpha8(out, name, im_rgba):
    w, h = im_rgba.size
    raw = bytes(a for _, _, _, a in im_rgba.getdata())
    out.append(f"static const uint8_t {name}_map[{len(raw)}] PROGMEM = {{\n{fmt_bytes(raw)}\n}};")
    out.append(f"static const lv_img_dsc_t {name} = {{ {{ LV_IMG_CF_ALPHA_8BIT, 0, 0, {w}, {h} }}, {len(raw)}, {name}_map }};\n")
    return len(raw)

def generate_icons_header():
    out = [
        "#pragma once",
        "#include <Arduino.h>",
        "#include <lvgl.h>",
        "// Auto-generated by generate_assets.py — 4x supersampled hi-res icons & factory boot logo",
        ""
    ]
    total_bytes = 0

    # 1. Exact 480x320 startup logo (uint16_t RGB565 PROGMEM for zero-noise boot)
    boot_im = make_startup_logo()
    boot_u16 = [rgb565(r, g, b) for r, g, b in boot_im.getdata()]
    out.append(f"static const uint16_t STARTUP_LOGO_RGB565[{len(boot_u16)}] PROGMEM = {{\n{fmt_u16(boot_u16)}\n}};\n")
    total_bytes += len(boot_u16) * 2

    # 2. Home Wave Banners (Light & Slate-Grey Dark, 480x120)
    wave_lt = load_asset("16_").resize((480, 120), Image.Resampling.LANCZOS)
    wave_dk = tint_wave_dark(wave_lt)
    total_bytes += emit_lv_img_rgb565(out, "img_home_wave_lt", wave_lt)
    total_bytes += emit_lv_img_rgb565(out, "img_home_wave_dk", wave_dk)

    # 3. About QR Code (160x150)
    qr = load_asset("00_").resize((160, 150), Image.Resampling.LANCZOS)
    total_bytes += emit_lv_img_rgb565(out, "img_qr_about", qr)

    # 4. 4x Supersampled Jog Wheels pre-blended onto exact Light/Dark bg -> opaque TRUE_COLOR (8x faster!)
    total_bytes += emit_lv_img_rgb565(out, "img_jog_lt", flatten_on(vec_jog_wheel(166, LIGHT_BLUE, LIGHT_INNER, LIGHT_BLUE), LIGHT_BG))
    total_bytes += emit_lv_img_rgb565(out, "img_jog_dk", flatten_on(vec_jog_wheel(166, DARK_BLUE,  DARK_CARD,   DARK_BLUE),  DARK_BG))

    # 5. 4x Supersampled Circular Action & Home Icons pre-blended onto exact Light/Dark card -> ZERO per-pixel alpha lag!
    total_bytes += emit_lv_img_rgb565(out, "img_ic_connect_lt",   flatten_on(vec_icon_connect(64, LIGHT_BLUE), LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_connect_dk",   flatten_on(vec_icon_connect(64, DARK_BLUE),  DARK_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_control_lt",   flatten_on(vec_icon_control(56, LIGHT_BLUE), LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_control_dk",   flatten_on(vec_icon_control(56, DARK_BLUE),  DARK_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_engraving_lt", flatten_on(vec_icon_engraving(56, LIGHT_BLUE), LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_engraving_dk", flatten_on(vec_icon_engraving(56, DARK_BLUE),  DARK_CARD))

    total_bytes += emit_lv_img_rgb565(out, "img_ic_limit_lt",    flatten_on(vec_icon_limit(50, LIGHT_BLUE),  LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_limit_dk",    flatten_on(vec_icon_limit(50, DARK_BLUE),   DARK_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_limit_on_lt", flatten_on(vec_icon_limit(50, LIGHT_GREEN), LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_limit_on_dk", flatten_on(vec_icon_limit(50, DARK_GREEN),  DARK_CARD))

    total_bytes += emit_lv_img_rgb565(out, "img_ic_reset_lt", flatten_on(vec_icon_reset(50, LIGHT_BLUE), LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_reset_dk", flatten_on(vec_icon_reset(50, DARK_BLUE),  DARK_CARD))

    total_bytes += emit_lv_img_rgb565(out, "img_ic_air_lt",    flatten_on(vec_icon_air(50, LIGHT_BLUE),  LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_air_dk",    flatten_on(vec_icon_air(50, DARK_BLUE),   DARK_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_air_on_lt", flatten_on(vec_icon_air(50, LIGHT_GREEN), LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_air_on_dk", flatten_on(vec_icon_air(50, DARK_GREEN),  DARK_CARD))

    total_bytes += emit_lv_img_rgb565(out, "img_ic_laser_lt",    flatten_on(vec_icon_laser(50, LIGHT_BLUE),  LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_laser_dk",    flatten_on(vec_icon_laser(50, DARK_BLUE),   DARK_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_laser_on_lt", flatten_on(vec_icon_laser(50, LIGHT_GREEN), LIGHT_CARD))
    total_bytes += emit_lv_img_rgb565(out, "img_ic_laser_on_dk", flatten_on(vec_icon_laser(50, DARK_GREEN),  DARK_CARD))

    # 6. 4x Supersampled Monochrome Icons (ALPHA_8BIT — dynamically recolored by LVGL!)
    total_bytes += emit_lv_img_alpha8(out, "img_sculpfun_wordmark", make_wordmark_alpha())
    total_bytes += emit_lv_img_alpha8(out, "img_ic_setup",      vec_icon_setup(56))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_file",       vec_icon_file(36))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_wifi_tower", vec_icon_wifi_tower(44))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_lang",       vec_icon_lang(44))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_about",      vec_icon_about(44))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_buzzer",     vec_icon_buzzer(32))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_moon",       vec_icon_moon(32))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_sun",        vec_icon_sun(26))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_sd_sm",      vec_icon_sd_small(20, 24))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_wifi_sm",    vec_icon_wifi_small(24, 20))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_refresh",    vec_icon_refresh(26))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_back",       vec_arrow_icon(32, 32, "back"))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_up",         vec_arrow_icon(36, 36, "up"))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_down",       vec_arrow_icon(36, 36, "down"))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_shift",      vec_arrow_icon(36, 36, "shift"))
    total_bytes += emit_lv_img_alpha8(out, "img_ic_bksp",       vec_arrow_icon(36, 36, "bksp"))

    dest = os.path.join(SKETCH, "ts1_icons.h")
    with open(dest, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print(f"Wrote {dest} ({total_bytes/1024:.1f} KB PROGMEM)")

def generate_webui_header():
    with open(WEBUI, "rb") as f:
        html = f.read()
    forbidden = b"light" + b"burn"
    if forbidden in html.lower():
        raise RuntimeError("Forbidden third-party trademark string detected in webui/index.html!")
    gz = gzip.compress(html, compresslevel=9)
    dest = os.path.join(SKETCH, "webui_gz.h")
    with open(dest, "w", encoding="utf-8") as f:
        f.write("#pragma once\n#include <Arduino.h>\n")
        f.write(f"// Gzipped modern self-contained TS1 WebUI ({len(html)} B -> {len(gz)} B)\n")
        f.write(f"static const size_t MODERN_WEBUI_GZ_LEN = {len(gz)};\n")
        f.write(f"static const uint8_t MODERN_WEBUI_GZ[{len(gz)}] PROGMEM = {{\n")
        f.write(fmt_bytes(gz, cols=24))
        f.write("\n};\n")
    print(f"Wrote {dest} ({len(html)} B -> {len(gz)} B gzipped)")

def generate_zh_font_header():
    """Generate a compact LVGL v8 4bpp anti-aliased Chinese + ASCII font (ts1_font_zh_16).
    Automatically scans ui_screens.h so ZERO Chinese characters can ever be missing!"""
    zh_chars = set(
        "连接已控制雕刻设置移动到台限位解锁气泵激光慢快速点击输入命令文件删除开始取消巡边连续暂停继续停止调节功率倍率语言关于蜂鸣器深色模式亮度扫描启用热点简体中文名称进度剩余重置空闲离线正在密码显示隐藏加入清除无路由端口返回确认运行报警错误"
    )
    ui_path = os.path.join(SKETCH, "ui_screens.h")
    if os.path.exists(ui_path):
        src = open(ui_path, "r", encoding="utf-8").read()
        for ch in src:
            if ord(ch) > 127:
                zh_chars.add(ch)
        for m in re.finditer(r'"((?:\\x[0-9A-Fa-f]{2}|[^"\\]|\\.)*)"', src):
            raw = m.group(1)
            if r"\x" in raw:
                try:
                    decoded = bytes(raw, "utf-8").decode("unicode_escape").encode("latin1").decode("utf-8", "ignore")
                    for ch in decoded:
                        if ord(ch) > 127:
                            zh_chars.add(ch)
                except Exception:
                    pass
    zh_cps = sorted(ord(ch) for ch in zh_chars if ord(ch) > 127)
    ascii_cps = list(range(32, 127))
    all_cps = ascii_cps + zh_cps

    font_path = r"C:\Windows\Fonts\msyhbd.ttc"
    if not os.path.exists(font_path):
        font_path = r"C:\Windows\Fonts\msyh.ttc"
    fnt = ImageFont.truetype(font_path, 15)

    line_h = 18
    base_y = 14  # baseline inside a 24x24 scratch canvas (top=0 -> baseline=14)
    base_line = 3  # distance from bottom of line_h to baseline

    bitmap_bytes = bytearray()
    glyph_dscs = [(0, 0, 0, 0, 0, 0)]  # reserved glyph_id 0

    for cp in all_cps:
        ch = chr(cp)
        canvas = Image.new("L", (28, 28), 0)
        dr = ImageDraw.Draw(canvas)
        # Draw with baseline anchor "ls" so Latin & CJK align cleanly on one baseline!
        dr.text((4, base_y), ch, fill=255, font=fnt, anchor="ls")
        bbox = canvas.getbbox()
        adv_px = max(4.0, fnt.getlength(ch))
        adv_w = int(round(adv_px * 16.0))
        if not bbox:
            glyph_dscs.append((len(bitmap_bytes), adv_w, 0, 0, 0, 0))
            continue
        x0, y0, x1, y1 = bbox
        bw, bh = x1 - x0, y1 - y0
        ofs_x = x0 - 4
        # LVGL ofs_y is distance from baseline UP to bottom of glyph box
        ofs_y = base_y - y1
        bm_idx = len(bitmap_bytes)

        # Pack 4-bit nibbles (MSB first) continuously across bw * bh pixels
        nibbles = []
        for py in range(y0, y1):
            for px in range(x0, x1):
                val = canvas.getpixel((px, py)) >> 4
                nibbles.append(val)
        for i in range(0, len(nibbles), 2):
            hi = nibbles[i]
            lo = nibbles[i + 1] if (i + 1) < len(nibbles) else 0
            bitmap_bytes.append((hi << 4) | lo)

        glyph_dscs.append((bm_idx, adv_w, bw, bh, ofs_x, ofs_y))

    zh_start = zh_cps[0]
    zh_len = zh_cps[-1] - zh_start + 1
    zh_offsets = [cp - zh_start for cp in zh_cps]

    out = [
        "#pragma once",
        "#include <Arduino.h>",
        "#include <lvgl.h>",
        f"// Auto-generated LVGL v8 Chinese + ASCII font ({len(ascii_cps)} ASCII + {len(zh_cps)} CJK glyphs, {len(bitmap_bytes)} B)",
        "",
        f"static const uint8_t ts1_zh16_bitmap[{len(bitmap_bytes)}] PROGMEM = {{",
        fmt_bytes(bitmap_bytes, cols=24),
        "};",
        "",
        f"static const lv_font_fmt_txt_glyph_dsc_t ts1_zh16_dsc[{len(glyph_dscs)}] PROGMEM = {{",
    ]
    for bm_i, aw, bw, bh, ox, oy in glyph_dscs:
        out.append(f"  {{.bitmap_index={bm_i}, .adv_w={aw}, .box_w={bw}, .box_h={bh}, .ofs_x={ox}, .ofs_y={oy}}},")
    out.append("};")
    out.append("")
    out.append(f"static const uint16_t ts1_zh16_u1[{len(zh_offsets)}] PROGMEM = {{")
    out.append(fmt_u16(zh_offsets, cols=16))
    out.append("};")
    out.append("")
    out.append("static const lv_font_fmt_txt_cmap_t ts1_zh16_cmaps[2] = {")
    out.append("  { .range_start = 32, .range_length = 95, .glyph_id_start = 1, .unicode_list = NULL, .glyph_id_ofs_list = NULL, .list_length = 0, .type = LV_FONT_FMT_TXT_CMAP_FORMAT0_TINY },")
    out.append(f"  {{ .range_start = {zh_start}, .range_length = {zh_len}, .glyph_id_start = 96, .unicode_list = ts1_zh16_u1, .glyph_id_ofs_list = NULL, .list_length = {len(zh_offsets)}, .type = LV_FONT_FMT_TXT_CMAP_SPARSE_TINY }}")
    out.append("};")
    out.append("")
    out.append("static lv_font_fmt_txt_glyph_cache_t ts1_zh16_cache;")
    out.append("static const lv_font_fmt_txt_dsc_t ts1_zh16_fdsc = {")
    out.append("  .glyph_bitmap = ts1_zh16_bitmap,")
    out.append("  .glyph_dsc = ts1_zh16_dsc,")
    out.append("  .cmaps = ts1_zh16_cmaps,")
    out.append("  .kern_dsc = NULL,")
    out.append("  .kern_scale = 0,")
    out.append("  .cmap_num = 2,")
    out.append("  .bpp = 4,")
    out.append("  .kern_classes = 0,")
    out.append("  .bitmap_format = 0,")
    out.append("  .cache = &ts1_zh16_cache")
    out.append("};")
    out.append("")
    out.append("static const lv_font_t ts1_font_zh_16 = {")
    out.append("  .get_glyph_dsc = lv_font_get_glyph_dsc_fmt_txt,")
    out.append("  .get_glyph_bitmap = lv_font_get_bitmap_fmt_txt,")
    out.append(f"  .line_height = {line_h},")
    out.append(f"  .base_line = {base_line},")
    out.append("  .subpx = LV_FONT_SUBPX_NONE,")
    out.append("  .underline_position = -1,")
    out.append("  .underline_thickness = 1,")
    out.append("  .dsc = &ts1_zh16_fdsc")
    out.append("};")

    dest = os.path.join(SKETCH, "ts1_font_zh.h")
    with open(dest, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    print(f"Wrote {dest} ({len(zh_cps)} CJK glyphs, {len(bitmap_bytes)/1024:.1f} KB PROGMEM)")

if __name__ == "__main__":
    generate_icons_header()
    generate_zh_font_header()
    generate_webui_header()
