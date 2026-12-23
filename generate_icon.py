"""Generate original multi-resolution LightBridge app icon (assets/lightbridge.ico & .png).

Original geometric emblem: dark industrial rounded badge with a precision laser nozzle,
glowing vermilion focusing beam + focal spark, and twin Wi-Fi signal arcs.
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter


def render_icon(size: int = 512) -> Image.Image:
    # Supersample 2x for crisp anti-aliasing
    s = size * 2
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 1. Dark graphite rounded-square badge with subtle metallic border
    pad = int(s * 0.055)
    radius = int(s * 0.22)
    draw.rounded_rectangle(
        [pad, pad, s - pad, s - pad],
        radius=radius,
        fill=(24, 28, 35, 255),
        outline=(62, 70, 84, 255),
        width=max(2, int(s * 0.022)),
    )

    # Inner subtle top highlight ring
    inner_pad = pad + int(s * 0.024)
    draw.rounded_rectangle(
        [inner_pad, inner_pad, s - inner_pad, s - inner_pad],
        radius=max(4, radius - int(s * 0.02)),
        outline=(44, 50, 62, 200),
        width=max(1, int(s * 0.008)),
    )

    cx = s // 2

    # Create rounded-square clip mask so ambient glow never bleeds outside the badge
    badge_mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(badge_mask).rounded_rectangle(
        [pad, pad, s - pad, s - pad], radius=radius, fill=255
    )

    # 2. Soft vermilion/orange ambient glow around focal point (clipped cleanly inside badge)
    focal_y = int(s * 0.75)
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gr = int(s * 0.22)
    gdraw.ellipse(
        [cx - gr, focal_y - gr, cx + gr, focal_y + gr],
        fill=(232, 89, 12, 135),
    )
    bw = int(s * 0.05)
    gdraw.rectangle([cx - bw, int(s * 0.34), cx + bw, focal_y], fill=(232, 89, 12, 115))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=int(s * 0.05)))
    # Clip glow alpha to badge mask
    clipped_alpha = Image.composite(glow.split()[3], Image.new("L", (s, s), 0), badge_mask)
    glow.putalpha(clipped_alpha)
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)

    # 3. Twin symmetrical Wi-Fi signal arcs with smooth rounded end-caps
    arc_cy = int(s * 0.54)
    for idx, (r_frac, alpha) in enumerate([(0.23, 230), (0.34, 165)]):
        r = int(s * r_frac)
        bbox = [cx - r, arc_cy - r, cx + r, arc_cy + r]
        w = max(3, int(s * 0.036))
        color = (241, 245, 249, alpha) if idx == 0 else (186, 198, 214, alpha)
        for start_deg, end_deg in [(144, 216), (-36, 36)]:
            draw.arc(bbox, start=start_deg, end=end_deg, fill=color, width=w)
            cap_r = w / 2.0
            mid_r = r - cap_r
            for deg in (start_deg, end_deg):
                rad = math.radians(deg)
                px = cx + math.cos(rad) * mid_r
                py = arc_cy + math.sin(rad) * mid_r
                draw.ellipse([px - cap_r, py - cap_r, px + cap_r, py + cap_r], fill=color)

    # 4. Precision metallic laser nozzle at top-center
    noz_top = int(s * 0.14)
    noz_mid = int(s * 0.29)
    noz_tip = int(s * 0.38)
    w_top = int(s * 0.14)
    w_tip = int(s * 0.055)
    draw.rounded_rectangle(
        [cx - w_top, noz_top, cx + w_top, noz_mid],
        radius=int(s * 0.025),
        fill=(206, 212, 222, 255),
    )
    draw.polygon(
        [
            (cx - w_top, noz_mid - int(s * 0.01)),
            (cx + w_top, noz_mid - int(s * 0.01)),
            (cx + w_tip, noz_tip),
            (cx - w_tip, noz_tip),
        ],
        fill=(152, 162, 178, 255),
    )
    # Small accent stripe on nozzle housing
    draw.rectangle(
        [cx - w_top + int(s * 0.02), noz_top + int(s * 0.045), cx + w_top - int(s * 0.02), noz_top + int(s * 0.075)],
        fill=(217, 72, 15, 255),
    )

    # 5. Workpiece surface bar near bottom
    bar_y = focal_y + int(s * 0.025)
    bar_h = max(3, int(s * 0.036))
    bar_margin = int(s * 0.18)
    draw.rounded_rectangle(
        [bar_margin, bar_y, s - bar_margin, bar_y + bar_h],
        radius=bar_h // 2,
        fill=(116, 126, 142, 255),
    )

    # 6. Focused laser beam (outer vermilion + hot white-gold core)
    beam_outer = max(3, int(s * 0.032))
    beam_core = max(2, int(s * 0.014))
    draw.rectangle([cx - beam_outer, noz_tip, cx + beam_outer, focal_y], fill=(232, 89, 12, 255))
    draw.rectangle([cx - beam_core, noz_tip, cx + beam_core, focal_y], fill=(255, 243, 214, 255))

    # 7. Crisp 4-point star spark at focal impact point
    spark_r = int(s * 0.10)
    spark_in = int(s * 0.028)
    pts = []
    for i in range(8):
        ang = math.radians(i * 45)
        rad = spark_r if i % 2 == 0 else spark_in
        pts.append((cx + math.cos(ang) * rad, focal_y + math.sin(ang) * rad))
    draw.polygon(pts, fill=(255, 176, 59, 255))
    core_r = int(s * 0.036)
    draw.ellipse([cx - core_r, focal_y - core_r, cx + core_r, focal_y + core_r], fill=(255, 252, 240, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    assets_dir = Path(__file__).resolve().parent / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    master = render_icon(512)
    png_path = assets_dir / "lightbridge.png"
    master.resize((256, 256), Image.Resampling.LANCZOS).save(png_path, format="PNG")

    ico_path = assets_dir / "lightbridge.ico"
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(ico_path, format="ICO", sizes=ico_sizes)
    print(f"Generated {png_path} and {ico_path}")


if __name__ == "__main__":
    main()
