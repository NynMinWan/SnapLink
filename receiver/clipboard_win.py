from __future__ import annotations

import io
import queue
import threading
import time
from typing import Callable

from PIL import Image, ImageOps

try:
    import win32clipboard  # type: ignore
except ImportError:
    win32clipboard = None


def image_bytes_to_dib_and_png(image_bytes: bytes) -> tuple[bytes, bytes]:
    """Convert raw image bytes to (CF_DIB bytes, PNG bytes) with EXIF orientation applied."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            png_buf = io.BytesIO()
            rgba.save(png_buf, format="PNG")
            png_bytes = png_buf.getvalue()

            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            rgb = bg
        else:
            rgb = img.convert("RGB")
            png_buf = io.BytesIO()
            rgb.save(png_buf, format="PNG")
            png_bytes = png_buf.getvalue()

        bmp_buf = io.BytesIO()
        rgb.save(bmp_buf, format="BMP")
        dib_bytes = bmp_buf.getvalue()[14:]  # Strip 14-byte BITMAPFILEHEADER
        return dib_bytes, png_bytes


def copy_image_to_clipboard(image_bytes: bytes, retries: int = 5, delay_s: float = 0.1) -> bool:
    """Write image bytes into Windows clipboard as CF_DIB + PNG format."""
    if win32clipboard is None:
        return False

    dib_bytes, png_bytes = image_bytes_to_dib_and_png(image_bytes)
    png_format = win32clipboard.RegisterClipboardFormat("PNG")

    for attempt in range(retries):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_DIB, dib_bytes)
                win32clipboard.SetClipboardData(png_format, png_bytes)
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception:
            if attempt < retries - 1:
                time.sleep(delay_s)
    return False


class ClipboardWorker:
    """Serializes clipboard updates on a dedicated background thread."""

    def __init__(self, copy_fn: Callable[[bytes], bool] = copy_image_to_clipboard):
        self._copy_fn = copy_fn
        self._queue: queue.Queue[bytes | None] = queue.Queue()
        self._thread = threading.Thread(target=self._run, daemon=True, name="SnapLinkClipboard")
        self._started = False

    def start(self) -> None:
        if not self._started:
            self._started = True
            self._thread.start()

    def submit(self, image_bytes: bytes) -> None:
        self.start()
        self._queue.put(image_bytes)

    def stop(self) -> None:
        if self._started:
            self._queue.put(None)

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            try:
                self._copy_fn(item)
            except Exception:
                pass
