"""Session locks for folders whose captions are editable in the window."""
import os
from threading import RLock
from PySide6.QtCore import QLockFile
from libs.i18n import tr


class FolderLocks:
    NAME = ".tktagger.pid"

    def __init__(self, enabled):
        self.enabled = enabled
        self._held = {}
        self._mutex = RLock()

    @staticmethod
    def _key(folder):
        return os.path.normcase(os.path.realpath(folder))

    def acquire(self, folders):
        """Acquire the whole group or roll back just the new locks."""
        with self._mutex:
            self._acquire(folders)

    def _acquire(self, folders):
        previous = set(self._held)
        try:
            for folder in folders:
                key = self._key(folder)
                path = os.path.join(key, self.NAME)
                if key in self._held:
                    if os.path.samestat(os.stat(path), self._held[key][1]):
                        continue
                    raise OSError(tr("folder_lock_error", folder=folder))
                # Even an opted-out editor must respect another editor's lock.
                if not self.enabled and not os.path.lexists(path):
                    continue
                lock = QLockFile(path)
                lock.setStaleLockTime(0)  # A live editing session has no time limit.
                if not lock.tryLock(0):
                    raise OSError(tr("folder_lock_error", folder=folder))
                if self.enabled:
                    self._held[key] = lock, os.stat(path)
                else:
                    lock.unlock()
        except OSError:
            self.retain(previous)
            raise

    def retain(self, folders=()):
        with self._mutex:
            keep = {self._key(folder) for folder in folders}
            for key in set(self._held) - keep:
                lock, _ = self._held.pop(key)
                lock.unlock()
