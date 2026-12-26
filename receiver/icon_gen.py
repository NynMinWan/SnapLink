from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw


def create_tray_image(size: int = 64) -> Image.Image:
    """Draw a clean rounded cyan-blue icon representing phone-to-laptop SnapLink."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(2, size // 16)
    radius = size // 4
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(14, 116, 224, 255),
    )

    # Screenshot frame corners
    m = size // 4
    s = size // 5
    w = max(3, size // 14)
    white = (255, 255, 255, 255)
    # Top-left
    draw.line([(m, m + s // 2), (m, m), (m + s // 2, m)], fill=white, width=w)
    # Top-right
    draw.line([(size - m - s // 2, m), (size - m, m), (size - m, m + s // 2)], fill=white, width=w)
    # Bottom-left
    draw.line([(m, size - m - s // 2), (m, size - m), (m + s // 2, size - m)], fill=white, width=w)
    # Bottom-right
    draw.line(
        [(size - m - s // 2, size - m), (size - m, size - m), (size - m, size - m - s // 2)],
        fill=white,
        width=w,
    )

    # Up-right arrow center dot/bolt indicating instant transfer
    cx, cy = size // 2, size // 2
    d = max(5, size // 8)
    draw.line([(cx - d, cy + d), (cx + d, cy - d)], fill=(125, 232, 255, 255), width=w)
    draw.line([(cx, cy - d), (cx + d, cy - d), (cx + d, cy)], fill=(125, 232, 255, 255), width=w)

    return img


def save_ico(target: Path) -> Path:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    img = create_tray_image(256)
    img.save(target, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128)])
    return target
