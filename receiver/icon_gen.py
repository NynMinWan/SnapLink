from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

CUSTOM_LAPTOP_ICON = Path(__file__).resolve().parent / "icon_laptop.png"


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
    radius = size // 4
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(14, 116, 224, 255),
    )

    m = size // 4
    s = size // 5
    w = max(3, size // 14)
    white = (255, 255, 255, 255)
    draw.line([(m, m + s // 2), (m, m), (m + s // 2, m)], fill=white, width=w)
    draw.line([(size - m - s // 2, m), (size - m, m), (size - m, m + s // 2)], fill=white, width=w)
    draw.line([(m, size - m - s // 2), (m, size - m), (m + s // 2, size - m)], fill=white, width=w)
    draw.line(
        [(size - m - s // 2, size - m), (size - m, size - m), (size - m, size - m - s // 2)],
        fill=white,
        width=w,
    )

    cx, cy = size // 2, size // 2
    d = max(5, size // 8)
    draw.line([(cx - d, cy + d), (cx + d, cy - d)], fill=(125, 232, 255, 255), width=w)
    draw.line([(cx, cy - d), (cx + d, cy - d), (cx + d, cy)], fill=(125, 232, 255, 255), width=w)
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
