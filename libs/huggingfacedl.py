"""
libs/huggingfacedl.py - Module quản lý tải model từ Hugging Face Hub.
Hỗ trợ HF Token, cập nhật phần trăm tiến trình (Progress Bar), Tạm dừng, Tiếp tục và Hủy.
"""

from pathlib import Path

from PySide6.QtCore import QThread, Signal
from tqdm.auto import tqdm

from libs.i18n import tr


class DownloadCancelledException(Exception):
    """Ngoại lệ khi người dùng tạm dừng hoặc hủy quá trình tải."""

    pass


class HFDownloaderWorker(QThread):
    """
    Luồng nền tải model từ Hugging Face Repo ID.
    Hỗ trợ Hugging Face Token, phát Signal phần trăm tiến trình và ngắt luồng an toàn.
    """

    progress_updated = Signal(int, str)
    finished_download = Signal(bool, str)

    def __init__(
        self,
        repo_id: str,
        target_dir: Path,
        token: str = None,
        force_download: bool = False,
        parent=None,
    ):
        super().__init__(parent)
        self.repo_id = repo_id
        self.target_dir = target_dir
        self.token = token.strip() if token else None
        self.force_download = force_download

        self._is_cancelled = False
        self._is_paused = False

    def cancel(self):
        """Yêu cầu hủy quá trình tải."""
        self._is_cancelled = True

    def pause(self):
        """Yêu cầu tạm dừng quá trình tải."""
        self._is_paused = True
        self._is_cancelled = True

    def run(self):
        try:
            self.target_dir.mkdir(parents=True, exist_ok=True)
            model_folder_name = self.repo_id.rstrip("/").split("/")[-1]
            local_dir = self.target_dir / model_folder_name

            worker_self = self

            class CustomTqdm(tqdm):
                def update(self, n=1):
                    if worker_self._is_cancelled or worker_self._is_paused:
                        raise DownloadCancelledException(
                            "Download interrupted by user."
                        )
                    res = super().update(n)
                    if self.total and self.total > 0:
                        percent = int((self.n / self.total) * 100)
                        desc = self.desc or worker_self.repo_id
                        worker_self.progress_updated.emit(
                            percent, f"[{percent}%] {desc}"
                        )
                    return res

            from huggingface_hub import snapshot_download

            kwargs = {
                "repo_id": self.repo_id,
                "local_dir": str(local_dir),
                "force_download": self.force_download,
                "tqdm_class": CustomTqdm,
            }
            if self.token:
                kwargs["token"] = self.token

            snapshot_download(**kwargs)

            if self._is_cancelled or self._is_paused:
                status_str = (
                    tr("settings_status_paused")
                    if self._is_paused
                    else tr("settings_status_cancelled")
                )
                self.finished_download.emit(False, status_str)
            else:
                self.progress_updated.emit(100, "100%")
                self.finished_download.emit(True, f"{self.repo_id} -> {local_dir}")

        except DownloadCancelledException:
            status_str = (
                tr("settings_status_paused")
                if self._is_paused
                else tr("settings_status_cancelled")
            )
            self.finished_download.emit(False, status_str)
        except Exception as exc:
            self.finished_download.emit(False, str(exc))
