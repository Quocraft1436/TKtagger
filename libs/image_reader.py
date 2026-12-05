"""Decode images with a Pillow fallback for formats missing from Qt plugins."""
from PIL import Image, ImageOps
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QImageReader


def read_image(path, width=None):
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if width is not None and size.isValid():
        reader.setScaledSize(size.scaled(QSize(width, width), Qt.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        try:
            with Image.open(path) as source:
                decoded = ImageOps.exif_transpose(source)
                if width is not None:
                    decoded.thumbnail((width, width), Image.Resampling.LANCZOS)
                rgba = decoded.convert('RGBA')
                # Copy so the QImage owns its buffer after Pillow objects are freed.
                image = QImage(
                    rgba.tobytes(), rgba.width, rgba.height,
                    rgba.width * 4, QImage.Format_RGBA8888,
                ).copy()
        except (OSError, ValueError, SyntaxError):
            return QImage()
    if width is not None and (image.width() > width or image.height() > width):
        image = image.scaled(width, width, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return image
