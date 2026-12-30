from __future__ import annotations

import ctypes
import io
import queue
import threading
import time
from pathlib import Path
from typing import Callable

from PIL import Image, ImageGrab, ImageOps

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


def copy_text_to_clipboard(text: str, retries: int = 5, delay_s: float = 0.1) -> bool:
    """Write Unicode text into Windows clipboard as CF_UNICODETEXT."""
    if win32clipboard is None:
        return False

    for attempt in range(retries):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception:
            if attempt < retries - 1:
                time.sleep(delay_s)
    return False


def get_clipboard_sequence_number() -> int:
    try:
        return int(ctypes.windll.user32.GetClipboardSequenceNumber())
    except Exception:
        return 0


def read_image_from_clipboard() -> bytes | None:
    """Read an image (or copied image file) from the Windows clipboard as PNG bytes."""
    try:
        grabbed = ImageGrab.grabclipboard()
    except Exception:
        return None
    if grabbed is None:
        return None

    if isinstance(grabbed, Image.Image):
        buf = io.BytesIO()
        grabbed.save(buf, format="PNG")
        return buf.getvalue()

    if isinstance(grabbed, list) and grabbed:
        first = Path(str(grabbed[0]))
        if first.is_file() and first.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
            try:
                raw = first.read_bytes()
                with Image.open(io.BytesIO(raw)) as img:
                    img.verify()
                return raw
            except Exception:
                return None
    return None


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
