"""Dataset discovery shared by the GUI process and isolated WD14 worker."""
import os
from pathlib import Path
from libs.file_formats import SUPPORTED_FORMATS


def _collect_images(config: dict) -> list[Path]:
    """
    Return sorted list of image paths to process.

    include_subfolders=False  → only config["target_folder"]
    include_subfolders=True   → all subdirs under config["root_folder"]
    """
    include_sub   = config.get("include_subfolders", False)
    target_folder = Path(config.get("target_folder", ""))
    root_folder   = Path(config.get("root_folder", target_folder))

    if include_sub:
        base = root_folder if root_folder.is_dir() else target_folder
        paths: list[Path] = []
        for dirpath, _dirs, files in os.walk(base):
            from libs.backup_manager import BACKUP_DIR
            _dirs[:] = [d for d in _dirs if d != BACKUP_DIR]
            for f in sorted(files):
                p = Path(dirpath) / f
                if p.suffix.lower() in SUPPORTED_FORMATS:
                    paths.append(p)
        return paths
    else:
        folder = target_folder if target_folder.is_dir() else root_folder
        return sorted(
            p for p in folder.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_FORMATS
        )


