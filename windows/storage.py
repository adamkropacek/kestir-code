"""Local NTFS storage. Lock the same byte for desktop, tests and offline imports."""
import msvcrt
import os
from pathlib import Path
import stat

import win_provider


def safe_entry(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return True
    return not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT and (
        stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


def prepare(root):
    # The account's LocalAppData ACL is inherited by the new directory and its children.
    base = Path(os.environ["LOCALAPPDATA"])
    if root.is_relative_to(base):
        win_provider.secure_workspace(root, base)
    else:
        # Temporary databases for the test suite may live on a different local drive.
        root.mkdir(parents=True, exist_ok=True)
        if not win_provider.check_folder(root):
            raise PermissionError("Invalid local storage directory.")
    for name in ("instance.lock", "chat.sqlite3", "chat.sqlite3-journal", "chat.sqlite3-wal", "chat.sqlite3-shm"):
        if not safe_entry(root / name):
            raise PermissionError("Invalid local storage file.")


def lock(guard):
    guard.seek(0)
    try:
        msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        raise BlockingIOError("Another instance is running.") from exc
