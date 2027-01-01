"""
folder_lock.py - Khóa an toàn folder khi app đang chạy
Ngăn chặn chỉnh sửa ảnh / .txt từ bên ngoài trong quá trình xử lý.
"""
import os
import stat
from pathlib import Path
from libs.file_formats import SUPPORTED_FORMATS

class FolderSafetyLock:
    def __init__(self):
        self._original_modes: dict[str, int] = {}
        self._locked = False

    @property
    def is_locked(self) -> bool:
        return self._locked

    def lock(self, folder: str, recursive: bool = True) -> int:
        """Đặt read-only cho các file ảnh và caption. Trả về số file đã khóa."""
        if self._locked:
            return 0

        folder_path = Path(folder)
        if not folder_path.is_dir():
            return 0

        count = 0
        for path in self._iter_target_files(folder_path, recursive):
            try:
                mode = path.stat().st_mode
                self._original_modes[str(path)] = mode
                # Bỏ quyền write
                path.chmod(mode & \~stat.S_IWUSR & \~stat.S_IWGRP & \~stat.S_IWOTH)
                count += 1
            except OSError:
                continue

        self._locked = True
        return count

    def unlock(self) -> int:
        """Khôi phục quyền gốc. Trả về số file đã mở khóa."""
        count = 0
        for path_str, original_mode in list(self._original_modes.items()):
            try:
                Path(path_str).chmod(original_mode)
                count += 1
            except OSError:
                pass
        self._original_modes.clear()
        self._locked = False
        return count

    def _iter_target_files(self, folder: Path, recursive: bool):
        pattern = "**/*" if recursive else "*"
        for path in folder.glob(pattern):
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix in SUPPORTED_FORMATS or suffix in {".txt", ".cap"}:
                yield path