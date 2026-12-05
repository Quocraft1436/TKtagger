"""
handle_export_zip.py - Xuất ảnh (encode lại theo định dạng chọn) + file .txt tag vào một file ZIP.

API:
    run_export_zip(main_window) -> str | None
        Trả về đường dẫn file .zip đã tạo, hoặc None nếu huỷ / lỗi.
"""

import os
import zipfile

from PIL import Image, ImageOps
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    QProgressDialog,
)

from libs.i18n import tr

# Tên hiển thị -> (định dạng Pillow, đuôi file)
EXPORT_FORMATS = {
    "PNG": ("PNG", ".png"),
    "JPG": ("JPEG", ".jpg"),
    "JPEG": ("JPEG", ".jpeg"),
    "WEBP": ("WEBP", ".webp"),
    "GIF": ("GIF", ".gif"),
    "BMP": ("BMP", ".bmp"),
}


def _flatten_alpha(im: Image.Image) -> Image.Image:
    """Ghép ảnh có alpha lên nền trắng -> RGB (cho JPEG/BMP)."""
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return im.convert("RGB")


def _prepare_image(im: Image.Image, pil_format: str) -> Image.Image:
    im = ImageOps.exif_transpose(im)  # giữ đúng chiều xoay EXIF
    if pil_format in ("JPEG", "BMP"):
        return _flatten_alpha(im)
    if pil_format == "GIF":
        return im if im.mode in ("P", "L", "RGB", "RGBA") else im.convert("RGBA")
    # PNG / WEBP
    return im if im.mode in ("P", "L", "RGB", "RGBA", "LA") else im.convert("RGBA")


def _encode_image(path: str, pil_format: str) -> bytes:
    import io

    with Image.open(path) as im:
        im.seek(0)  # ảnh động -> lấy frame đầu
        im = _prepare_image(im, pil_format)
        buf = io.BytesIO()
        kwargs = {}
        if pil_format == "JPEG":
            kwargs = {"quality": 95, "subsampling": 0}
        elif pil_format == "WEBP":
            kwargs = {"quality": 95}
        im.save(buf, format=pil_format, **kwargs)
        return buf.getvalue()


def _unique_stem(stem: str, used: set) -> str:
    """Tránh trùng tên trong zip (vd a.png và a.jpg cùng thành a)."""
    name, i = stem, 1
    while name.lower() in used:
        i += 1
        name = f"{stem}_{i}"
    used.add(name.lower())
    return name


def run_export_zip(main) -> str | None:
    images = list(getattr(main, "images", []) or [])
    if not images:
        QMessageBox.information(
            main,
            tr("export_zip_title"),
            tr("export_zip_no_images"),
        )
        return None

    # Nếu có chọn ảnh thì chỉ xuất ảnh đã chọn, không thì xuất cả folder
    selected = sorted(getattr(main, "_selected_images", set()) or [])
    if selected:
        images = [images[i] for i in selected if 0 <= i < len(images)]

    # 1) Chọn định dạng
    fmt_name, ok = QInputDialog.getItem(
        main,
        tr("export_zip_title"),
        tr("export_zip_choose_format"),
        list(EXPORT_FORMATS.keys()),
        0,
        False,
    )
    if not ok:
        return None
    pil_format, ext = EXPORT_FORMATS[fmt_name]

    # 2) Chọn nơi lưu
    folder = main.current_folder or main.root_folder or ""
    default_name = (os.path.basename(os.path.normpath(folder)) or "export") + ".zip"
    default_dir = os.path.dirname(os.path.normpath(folder)) if folder else ""
    zip_path, _ = QFileDialog.getSaveFileName(
        main,
        tr("export_zip_save_as"),
        os.path.join(default_dir, default_name),
        "ZIP (*.zip)",
    )
    if not zip_path:
        return None
    if not zip_path.lower().endswith(".zip"):
        zip_path += ".zip"

    # 3) Tạo zip (có progress, cho phép huỷ)
    progress = QProgressDialog(
        tr("export_zip_progress"),
        tr("export_zip_cancel"),
        0,
        len(images),
        main,
    )
    progress.setWindowModality(Qt.WindowModal)
    progress.setMinimumDuration(0)

    errors: list[str] = []
    used: set = set()
    cancelled = False
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for n, img in enumerate(images):
                progress.setValue(n)
                QApplication.processEvents()
                if progress.wasCanceled():
                    cancelled = True
                    break

                src = img["path"]
                stem = _unique_stem(os.path.splitext(os.path.basename(src))[0], used)
                try:
                    data = _encode_image(src, pil_format)
                except Exception as exc:
                    errors.append(f"{os.path.basename(src)}: {exc}")
                    used.discard(stem.lower())
                    continue

                zf.writestr(stem + ext, data)
                # Tag lấy từ bộ nhớ -> không cần Save trước, luôn là bản mới nhất
                zf.writestr(stem + ".txt", ", ".join(img.get("tags", [])))
        progress.setValue(len(images))
    except Exception as exc:
        progress.close()
        QMessageBox.critical(
            main,
            tr("export_zip_title"),
            f"{exc}",
        )
        _remove_quietly(zip_path)
        return None

    if cancelled:
        _remove_quietly(zip_path)
        return None

    if errors:
        QMessageBox.warning(
            main,
            tr("export_zip_title"),
            tr("export_zip_some_failed", count=len(errors))
            + "\n"
            + "\n".join(errors[:10]),
        )
    return zip_path


def _remove_quietly(path: str):
    try:
        os.remove(path)
    except OSError:
        pass
