from __future__ import annotations

import getpass
import os
import stat
import subprocess

from .logger import _safe_log_warning

_USERS_SID = "*S-1-5-32-545"
_AUTHENTICATED_USERS_SID = "*S-1-5-11"
_EVERYONE_SID = "*S-1-1-0"
_WARNING_SECURE_FAILED = "Failed to secure permissions for {0}: {1}"


def _warn(path: str, detail: object) -> None:
    _safe_log_warning(_WARNING_SECURE_FAILED.format(path, detail))


def _current_user() -> str | None:
    try:
        user = getpass.getuser()
    except (KeyError, OSError, ValueError):
        user = None
    if not user:
        try:
            user = os.environ.get("USERNAME")
        except (KeyError, OSError, ValueError):
            return None
    return user or None


def _icacls() -> str:
    for key in ("SYSTEMROOT", "SystemRoot", "WINDIR"):
        try:
            root = os.environ.get(key)
        except (KeyError, OSError, ValueError):
            continue
        if not root:
            continue
        candidate = os.path.join(root, "System32", "icacls.exe")
        try:
            if os.path.exists(candidate):
                return candidate
        except (OSError, ValueError):
            continue
    fallback = os.path.join("C:\\Windows", "System32", "icacls.exe")
    try:
        if os.path.exists(fallback):
            return fallback
    except (OSError, ValueError):
        pass
    return "icacls"


def _apply_windows_acl(path: str, grant: str) -> bool:
    user = _current_user()
    if not user:
        return False
    try:
        proc = subprocess.run(
            [
                _icacls(),
                path,
                "/inheritance:r",
                "/remove:g",
                _USERS_SID,
                _AUTHENTICATED_USERS_SID,
                _EVERYONE_SID,
                "/grant:r",
                f"{user}:{grant}",
            ],
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return getattr(proc, "returncode", 0) == 0


def secure_dir(path: str) -> bool:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError as e:
        _warn(path, e)
        return False
    if stat.S_ISLNK(info.st_mode):
        _warn(path, "path is a symlink")
        return False
    if not stat.S_ISDIR(info.st_mode):
        _warn(path, "path is not a directory")
        return False
    if os.name != "nt":
        try:
            os.chmod(path, 0o700)
        except OSError as e:
            _warn(path, e)
            return False
        return True
    if not _apply_windows_acl(path, "(OI)(CI)F"):
        _warn(path, "acl update failed")
        return False
    return True


def secure_file(path: str) -> bool:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError as e:
        _warn(path, e)
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    if not stat.S_ISREG(info.st_mode):
        _warn(path, "path is not a regular file")
        return False
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError as e:
            _warn(path, e)
            return False
        return True
    if not _apply_windows_acl(path, "F"):
        _warn(path, "acl update failed")
        return False
    return True
