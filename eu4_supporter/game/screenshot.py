"""PNG of the game window -> JPEG image block small enough for the model."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_EDGE = 1568        # the model's useful resolution; bigger only costs tokens
JPEG_QUALITY = 80


class ScreenshotError(RuntimeError):
    pass


@dataclass(frozen=True)
class Jpeg:
    data: bytes
    width: int
    height: int
    source_width: int
    source_height: int

    def image_block(self) -> dict[str, Any]:
        return {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(self.data).decode()},
        }


def png_to_jpeg(path: Path | str, max_edge: int = MAX_EDGE, quality: int = JPEG_QUALITY) -> Jpeg:
    """Scales the picture down (never up) to `max_edge` on its long side and encodes it as JPEG.
    QImage needs no QApplication, so this runs in any worker thread."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QImage

    image = QImage(str(path))
    if image.isNull():
        raise ScreenshotError(f"cannot read the screenshot {str(path)!r}")
    width, height = image.width(), image.height()
    if max(width, height) > max_edge:
        image = image.scaled(
            max_edge, max_edge, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
        )
    if image.hasAlphaChannel():
        image = image.convertToFormat(QImage.Format.Format_RGB32)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    try:
        if not image.save(buffer, "JPEG", quality):
            raise ScreenshotError("cannot encode the screenshot as JPEG")
    finally:
        buffer.close()
    return Jpeg(bytes(data.data()), image.width(), image.height(), width, height)
