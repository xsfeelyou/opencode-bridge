from __future__ import annotations

import importlib
import os
import sys
from typing import BinaryIO

from .constants import ERROR_SINGLE_INSTANCE_LOCK
from .logger import _safe_log_error

_lock_handle: BinaryIO | None = None
_lock_path: str | None = None


def _try_lock(handle: BinaryIO) -> bool:
    if sys.platform == "win32":
        import msvcrt

        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    fcntl = importlib.import_module("fcntl")

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _lock_file_matches(handle: BinaryIO, path: str) -> bool:
    try:
        handle_stat = os.fstat(handle.fileno())
        path_stat = os.stat(path, follow_symlinks=False)
    except OSError:
        return False
    return (handle_stat.st_dev, handle_stat.st_ino) == (path_stat.st_dev, path_stat.st_ino)


def acquire_single_instance_lock(path: str) -> bool:
    global _lock_handle
    global _lock_path
    if _lock_handle is not None:
        if _lock_path == path and _lock_file_matches(_lock_handle, path):
            return True
        try:
            _lock_handle.close()
        except OSError:
            pass
        _lock_handle = None
        _lock_path = None
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
            if os.name != "nt":
                os.chmod(parent, 0o700)
    except OSError as e:
        _safe_log_error(ERROR_SINGLE_INSTANCE_LOCK.format(e))
        return False
    try:
        flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags, 0o600)
        handle = os.fdopen(fd, "a+b")
    except OSError as e:
        _safe_log_error(ERROR_SINGLE_INSTANCE_LOCK.format(e))
        return False
    if not _try_lock(handle):
        try:
            handle.close()
        except OSError:
            pass
        return False
    _lock_handle = handle
    _lock_path = path
    return True


def release_single_instance_lock() -> None:
    global _lock_handle
    global _lock_path
    handle = _lock_handle
    _lock_handle = None
    _lock_path = None
    if handle is not None:
        try:
            handle.close()
        except OSError:
            pass
