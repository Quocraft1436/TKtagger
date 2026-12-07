"""Folder snapshots completed before any persistent dataset mutation.

Snapshots contain only caption/tag text and metadata files (never images),
compressed into a single ZIP per snapshot.
"""
from datetime import datetime, timezone
import json
import hashlib
import os
from pathlib import Path
import uuid
import zipfile

BACKUP_DIR = '.tktagger-backups'

# Text/metadata always worth keeping; the configured caption extension is added by callers.
DEFAULT_BACKUP_EXTENSIONS = ('.txt', '.cap', '.caption', '.tags', '.json', '.toml')


def _normalize_extensions(extensions):
    exts = set(DEFAULT_BACKUP_EXTENSIONS)
    for ext in extensions or ():
        ext = str(ext).strip().lower()
        if ext:
            exts.add(ext if ext.startswith('.') else '.' + ext)
    return frozenset(exts)


def _iter_files(source, extensions, recursive):
    """Yield regular files with a wanted extension; skip symlinks and BACKUP_DIR."""
    for dirpath, dirs, files in os.walk(source, followlinks=False):
        dirs[:] = ([d for d in dirs if d != BACKUP_DIR and not (Path(dirpath) / d).is_symlink()]
                   if recursive else [])
        for fname in sorted(files):
            path = Path(dirpath) / fname
            if not path.is_symlink() and path.suffix.lower() in extensions:
                yield path


def _sha256(path, chunk=1 << 20):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def _latest_snapshot_hashes(root):
    """Return (path, files-hash-dict) of the newest complete snapshot, or (None, None)."""
    for candidate in sorted(root.glob('*.zip'), reverse=True):
        try:
            with zipfile.ZipFile(candidate) as zf:
                return candidate, json.loads(zf.read('manifest.json'))['files']
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            continue
    return None, None


def backup_folder(folder, action='change', extensions=None, recursive=False):
    """Compress the folder's caption/tag/metadata files into a .zip snapshot.

    Images and other binaries are never copied. Only files directly inside
    ``folder`` are saved unless ``recursive`` is true. ``extensions`` adds to
    DEFAULT_BACKUP_EXTENSIONS (pass the configured caption extension).
    If the text files are identical to the newest snapshot, that snapshot is
    returned instead of writing a duplicate.

    On failure raises before the caller may mutate data; the unfinished
    ``.zip.partial`` is removed and is never usable for restore.
    """
    source = Path(folder).resolve(strict=True)
    if not source.is_dir():
        raise NotADirectoryError(source)
    exts = _normalize_extensions(extensions)
    root = source.parent / BACKUP_DIR
    if root.is_symlink():
        raise ValueError('Backup directory must not be a symlink')
    root.mkdir(exist_ok=True)
    root = root / (source.name + "_" + hashlib.sha256(str(source).encode()).hexdigest()[:12])
    if root.is_symlink():
        raise ValueError("Backup namespace must not be a symlink")
    root.mkdir(exist_ok=True)

    paths = list(_iter_files(source, exts, recursive))
    files = {p.relative_to(source).as_posix(): _sha256(p) for p in paths}

    previous, previous_files = _latest_snapshot_hashes(root)
    if previous is not None and previous_files == files:
        return previous

    name = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ') + '_' + uuid.uuid4().hex[:8]
    partial = root / (name + '.zip.partial')
    complete = root / (name + '.zip')
    try:
        with zipfile.ZipFile(partial, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for path in paths:
                zf.write(path, arcname='data/' + path.relative_to(source).as_posix())
            zf.writestr('manifest.json', json.dumps({
                'source': str(source), 'action': action, 'created_utc': name,
                'excluded_directory': BACKUP_DIR, 'recursive': recursive,
                'extensions': sorted(exts), 'files': files,
            }, indent=2, ensure_ascii=False))
        partial.rename(complete)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return complete


def backup_api_folder(folder, recursive=False, extensions=None):
    """The external API has no backup-directory exclusion option."""
    if not folder:
        raise ValueError('API target folder is required for backup')
    source = Path(folder).resolve(strict=True)
    if recursive:
        for _, dirs, _ in os.walk(source):
            if BACKUP_DIR in dirs:
                raise ValueError(
                    'Recursive API tagging would include existing backup archives. '
                    'Use local tagging or disable recursive API tagging.')
    return backup_folder(source, 'tagger_api', extensions=extensions, recursive=recursive)
