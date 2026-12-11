from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

from core import constants as c

_VERSION_PATTERN = re.compile(r"^APP_VERSION\s*=\s*[\"']([^\"']+)[\"']", re.MULTILINE)
_NUMBER_PATTERN = re.compile(r"\d+")


@dataclass(frozen=True)
class UpdateCheck:
    current_version: str
    latest_version: str | None = None
    update_available: bool = False
    error: str | None = None


@dataclass(frozen=True)
class UpdateResult:
    updated: bool
    forced: bool = False
    error: str | None = None


def version_key(version: str) -> tuple[int, ...]:
    numbers = _NUMBER_PATTERN.findall(version or "")
    if not numbers:
        return (0,)
    key = tuple(int(part) for part in numbers)
    while len(key) > 1 and key[-1] == 0:
        key = key[:-1]
    return key


def compare_versions(left: str, right: str) -> int:
    left_key = version_key(left)
    right_key = version_key(right)
    if left_key < right_key:
        return -1
    if left_key > right_key:
        return 1
    return 0


def read_local_version(base_dir: str) -> str:
    path = os.path.join(base_dir, *c.UPDATE_VERSION_FILE.split("/"))
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return c.APP_VERSION
    version = _read_version_text(text)
    return version or c.APP_VERSION


def check_for_updates(base_dir: str, timeout: float = c.UPDATE_GIT_CHECK_TIMEOUT_SECONDS) -> UpdateCheck:
    current = read_local_version(base_dir)
    repo_dir, error = _repo_root(base_dir, timeout)
    if repo_dir is None:
        return UpdateCheck(current_version=current, error=error)
    branch = _current_branch(repo_dir, timeout)
    if branch is None:
        return UpdateCheck(current_version=current, error=c.ERROR_UPDATE_DETACHED_HEAD)
    latest, error = _remote_version(repo_dir, branch, timeout)
    if latest is None:
        return UpdateCheck(current_version=current, error=error)
    available = compare_versions(latest, current) > 0 or _commits_behind(repo_dir, branch, timeout) > 0
    return UpdateCheck(current_version=current, latest_version=latest, update_available=available)


def install_update(base_dir: str, timeout: float = c.UPDATE_GIT_INSTALL_TIMEOUT_SECONDS) -> UpdateResult:
    repo_dir, error = _repo_root(base_dir, timeout)
    if repo_dir is None:
        return UpdateResult(updated=False, error=error)
    branch = _current_branch(repo_dir, timeout)
    if branch is None:
        return UpdateResult(updated=False, error=c.ERROR_UPDATE_DETACHED_HEAD)
    error = _fetch(repo_dir, timeout)
    if error:
        return UpdateResult(updated=False, error=error)
    pull = _run_git(["pull", "--ff-only", "origin", branch], repo_dir, timeout)
    if pull is None:
        return UpdateResult(updated=False, error=c.ERROR_UPDATE_GIT_MISSING)
    if pull.returncode == 0:
        return UpdateResult(updated=True)
    _stash_local_changes(repo_dir, timeout)
    reset = _run_git(["reset", "--hard", f"origin/{branch}"], repo_dir, timeout)
    if reset is None:
        return UpdateResult(updated=False, error=c.ERROR_UPDATE_GIT_MISSING)
    if reset.returncode != 0:
        return UpdateResult(updated=False, error=c.ERROR_UPDATE_RESET.format(_git_error(reset)))
    return UpdateResult(updated=True, forced=True)


def _read_version_text(text: str) -> str | None:
    match = _VERSION_PATTERN.search(text)
    if not match:
        return None
    version = match.group(1).strip()
    return version or None


def _repo_root(base_dir: str, timeout: float) -> tuple[str | None, str | None]:
    result = _run_git(["rev-parse", "--show-toplevel"], base_dir, timeout)
    if result is None:
        return None, c.ERROR_UPDATE_GIT_MISSING
    if result.returncode != 0:
        return None, c.ERROR_UPDATE_NOT_REPOSITORY
    root = result.stdout.strip()
    if not root:
        return None, c.ERROR_UPDATE_NOT_REPOSITORY
    return root, None


def _current_branch(repo_dir: str, timeout: float) -> str | None:
    result = _run_git(["symbolic-ref", "--quiet", "--short", "HEAD"], repo_dir, timeout)
    if result is None or result.returncode != 0:
        return None
    branch = result.stdout.strip()
    return branch or None


def _fetch(repo_dir: str, timeout: float) -> str | None:
    result = _run_git(["fetch", "--prune", "origin"], repo_dir, timeout)
    if result is None:
        return c.ERROR_UPDATE_GIT_MISSING
    if result.returncode != 0:
        return c.ERROR_UPDATE_FETCH.format(_git_error(result))
    return None


def _remote_version(repo_dir: str, branch: str, timeout: float) -> tuple[str | None, str | None]:
    error = _fetch(repo_dir, timeout)
    if error:
        return None, error
    result = _run_git(["show", f"origin/{branch}:{c.UPDATE_VERSION_FILE}"], repo_dir, timeout)
    if result is None:
        return None, c.ERROR_UPDATE_GIT_MISSING
    if result.returncode != 0:
        return None, c.ERROR_UPDATE_VERSION_READ
    version = _read_version_text(result.stdout)
    if version is None:
        return None, c.ERROR_UPDATE_VERSION_READ
    return version, None


def _commits_behind(repo_dir: str, branch: str, timeout: float) -> int:
    result = _run_git(["rev-list", "--count", f"HEAD..origin/{branch}"], repo_dir, timeout)
    if result is None or result.returncode != 0:
        return 0
    try:
        return max(int(result.stdout.strip()), 0)
    except ValueError:
        return 0


def _stash_local_changes(repo_dir: str, timeout: float) -> None:
    status = _run_git(["status", "--porcelain"], repo_dir, timeout)
    if status is None or status.returncode != 0 or not status.stdout.strip():
        return
    _run_git(["stash", "push", "--include-untracked", "--message", c.UPDATE_STASH_MESSAGE], repo_dir, timeout)


def _git_error(result: subprocess.CompletedProcess[str]) -> str:
    lines = [line.strip() for line in (result.stderr or "").splitlines() if line.strip()]
    if not lines:
        return c.ERROR_UPDATE_GIT_EXIT.format(result.returncode)
    for line in lines:
        if line.lower().startswith(("fatal:", "error:")):
            return line
    return lines[0]


def _git_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GIT_PAGER"] = "cat"
    environment["GIT_EDITOR"] = "true"
    environment["PAGER"] = "cat"
    return environment


def _run_git(args: list[str], repo_dir: str, timeout: float) -> subprocess.CompletedProcess[str] | None:
    git = shutil.which("git")
    if not git:
        return None
    command = [git, "-C", repo_dir, *args]
    extra: dict[str, Any] = {}
    if os.name == "nt":
        extra["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            env=_git_environment(),
            **extra,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            args=command,
            returncode=124,
            stdout="",
            stderr=c.ERROR_UPDATE_GIT_TIMEOUT.format(timeout),
        )
    except OSError:
        return None
