from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

CUSTOM_LAPTOP_ICON = Path(__file__).resolve().parent / "icon_laptop.png"

# Exact pastel halo stops matching Android AvatarHaloView.kt
HALO_STOPS = [
    (125, 211, 252),  # #7DD3FC ice blue
    (196, 181, 253),  # #C4B5FD soft lavender
    (249, 168, 212),  # #F9A8D4 pastel pink
    (254, 243, 199),  # #FEF3C7 cream glow
    (56, 189, 248),   # #38BDF8 bright cyan
    (125, 211, 252),  # wrap smoothly back to ice blue
]


def _lerp_halo_color(t: float) -> tuple[int, int, int]:
    t = t % 1.0
    n = len(HALO_STOPS) - 1
    scaled = t * n
    idx = min(int(scaled), n - 1)
    frac = scaled - idx
    r1, g1, b1 = HALO_STOPS[idx]
    r2, g2, b2 = HALO_STOPS[idx + 1]
    return (
        int(r1 + (r2 - r1) * frac),
        int(g1 + (g2 - g1) * frac),
        int(b1 + (b2 - b1) * frac),
    )


def create_halo_ring_image(size: int = 64, bg_rgb: tuple[int, int, int] = (11, 18, 32)) -> Image.Image:
    """Create a silky anti-aliased SweepGradient halo ring with soft outer glow matching Android."""
    hi = size * 3
    cx = cy = hi / 2.0
    ring_w = hi * 0.058
    glow_w = hi * 0.115
    ring_r = hi / 2.0 - ring_w * 1.35

    ring = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    draw = ImageDraw.Draw(ring)
    glow = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)

    steps = 180
    seg_deg = 360.0 / steps
    pad_ring = cx - ring_r - ring_w / 2.0
    bbox_ring = [pad_ring, pad_ring, hi - pad_ring, hi - pad_ring]
    pad_glow = cx - ring_r - glow_w / 2.0
    bbox_glow = [pad_glow, pad_glow, hi - pad_glow, hi - pad_glow]

    for i in range(steps):
        col = _lerp_halo_color(i / steps)
        start = i * seg_deg
        draw.arc(bbox_ring, start=start, end=start + seg_deg + 1.2, fill=(*col, 255), width=max(2, int(ring_w)))
        gdraw.arc(bbox_glow, start=start, end=start + seg_deg + 1.2, fill=(*col, 105), width=max(3, int(glow_w)))

    glow = glow.filter(ImageFilter.GaussianBlur(radius=hi * 0.028))
    combined = Image.new("RGBA", (hi, hi), (*bg_rgb, 255))
    combined.alpha_composite(glow)
    combined.alpha_composite(ring)
    return combined.resize((size, size), Image.Resampling.LANCZOS)


def create_pill_image(
    text: str,
    bg_hex: str,
    border_hex: str,
    text_hex: str,
    font_size: int = 12,
    pad_x: int = 10,
    pad_y: int = 4,
) -> Image.Image:
    """Create a crisp rounded pill badge matching Android XML drawables."""
    from PIL import ImageFont

    hi = 3
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", font_size * hi)
    except Exception:
        font = ImageFont.load_default()

    dummy = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    d = ImageDraw.Draw(dummy)
    bbox = d.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    w = tw + pad_x * 2 * hi
    h = th + pad_y * 2 * hi + 2 * hi

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    radius = int(h * 0.42)
    draw.rounded_rectangle(
        [1, 1, w - 2, h - 2],
        radius=radius,
        fill=bg_hex,
        outline=border_hex,
        width=hi,
    )
    tx = (w - tw) / 2 - bbox[0]
    ty = (h - th) / 2 - bbox[1]
    draw.text((tx, ty), text, font=font, fill=text_hex)
    return img.resize((max(1, w // hi), max(1, h // hi)), Image.Resampling.LANCZOS)


def create_tray_image(size: int = 64) -> Image.Image:
    """Load the custom laptop portrait icon if present; otherwise draw fallback icon."""
    if CUSTOM_LAPTOP_ICON.exists():
        try:
            with Image.open(CUSTOM_LAPTOP_ICON) as img:
                return img.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except Exception:
            pass

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = max(2, size // 16)
    draw.rounded_rectangle([pad, pad, size - pad, size - pad], radius=size // 4, fill=(14, 116, 224, 255))
    return img


def create_circular_avatar(size: int = 56) -> Image.Image:
    base = create_tray_image(size * 2)
    mask = Image.new("L", (size * 2, size * 2), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size * 2 - 1, size * 2 - 1], fill=255)
    out = base.convert("RGBA")
    out.putalpha(mask)
    return out.resize((size, size), Image.Resampling.LANCZOS)


def save_ico(target: Path) -> Path:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    img = create_tray_image(256)
    img.save(target, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return target
