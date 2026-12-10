from __future__ import annotations

import ctypes
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, TextIO

from .autostart import is_autostart_enabled
from .constants import (
    DIRS,
    ENV_AUTOSTART_SUPERVISED,
    ENV_LOCAL_LOCK_HELD,
    ENV_NO_PAUSE,
    ERROR_APP_MANAGER_LOG,
    ERROR_APP_MANAGER_START,
    ERROR_APP_MANAGER_STOP,
    ERROR_APP_MANAGER_STOP_UNKNOWN,
)
from .fs_security import secure_dir, secure_file
from .logger import _safe_log_error, _safe_log_warning
from .runtime_guard import acquire_single_instance_lock, release_single_instance_lock

START_SCRIPT_NAME = "start.py"
MAIN_SCRIPT_NAME = "opencode_bridge.py"
MAIN_SCRIPT_RELATIVE = os.path.join("core", MAIN_SCRIPT_NAME)
MANAGER_LOG_DIR = "manager"
MANAGER_LOG_NAME = "application.log"
START_CONFIRM_SECONDS = 5.0
STOP_TIMEOUT_SECONDS = 30.0
PROCESS_SCAN_TIMEOUT_SECONDS = 30.0
FORCE_STOP_TIMEOUT_SECONDS = 5.0
_SYNCHRONIZE = 0x00100000
_WAIT_TIMEOUT = 0x00000102
_ERROR_ACCESS_DENIED = 5
_WINDOWS_PROCESS_SCRIPT = (
    "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
    "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine } | "
    "ForEach-Object { '{0}|{1}|{2}|{3}' -f $_.ProcessId, $_.ParentProcessId, $_.ExecutablePath, $_.CommandLine }"
)
_STARTED_PROCESSES: dict[int, subprocess.Popen] = {}


class StartOutcome(Enum):
    STARTED = "started"
    ALREADY_RUNNING = "already_running"
    FAILED = "failed"


class StopOutcome(Enum):
    STOPPED = "stopped"
    NOT_RUNNING = "not_running"
    FAILED = "failed"


@dataclass(frozen=True)
class AppProcess:
    pid: int
    parent_pid: int


@dataclass(frozen=True)
class AppStatus:
    running: bool
    pids: tuple[int, ...]
    autostart: bool


def app_lock_path(base_dir: str) -> str:
    return os.path.join(os.path.abspath(base_dir), DIRS["DATA"], ".app.lock")


def is_app_running(base_dir: str) -> bool:
    lock_path = app_lock_path(base_dir)
    if not os.path.exists(lock_path):
        return False
    if acquire_single_instance_lock(lock_path):
        release_single_instance_lock()
        return False
    return True


def get_app_status(base_dir: str) -> AppStatus:
    root = os.path.abspath(base_dir)
    processes = list_app_processes(root)
    running = is_app_running(root) or bool(processes)
    pids = tuple(sorted(process.pid for process in processes))
    return AppStatus(running=running, pids=pids, autostart=is_autostart_enabled())


def list_app_processes(base_dir: str) -> list[AppProcess]:
    root = os.path.abspath(base_dir)
    if os.name == "nt":
        return _list_windows_processes(root)
    if os.path.exists("/proc/self/cmdline"):
        return _list_proc_processes(root)
    return _list_ps_processes(root)


def start_app(base_dir: str, wait_seconds: float = START_CONFIRM_SECONDS) -> StartOutcome:
    root = os.path.abspath(base_dir)
    _prune_started_processes()
    if is_app_running(root):
        return StartOutcome.ALREADY_RUNNING
    entry_script = os.path.join(root, START_SCRIPT_NAME)
    if not os.path.exists(entry_script):
        _safe_log_error(ERROR_APP_MANAGER_START, entry_script)
        return StartOutcome.FAILED
    log_handle = _open_manager_log(root)
    environment = os.environ.copy()
    environment.pop(ENV_LOCAL_LOCK_HELD, None)
    environment.pop(ENV_NO_PAUSE, None)
    environment[ENV_AUTOSTART_SUPERVISED] = "1"
    kwargs: dict[str, Any] = {
        "cwd": root,
        "env": environment,
        "stdin": subprocess.DEVNULL,
        "stdout": log_handle if log_handle is not None else subprocess.DEVNULL,
        "stderr": subprocess.STDOUT if log_handle is not None else subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    else:
        kwargs["start_new_session"] = True
    try:
        process = subprocess.Popen([sys.executable, entry_script], **kwargs)
    except OSError as e:
        _safe_log_error(ERROR_APP_MANAGER_START, e)
        return StartOutcome.FAILED
    finally:
        if log_handle is not None:
            try:
                log_handle.close()
            except OSError:
                pass
    _STARTED_PROCESSES[process.pid] = process
    deadline = time.monotonic() + max(wait_seconds, 0.0)
    while time.monotonic() < deadline:
        if is_app_running(root):
            return StartOutcome.STARTED
        if process.poll() is not None:
            return StartOutcome.FAILED
        time.sleep(0.1)
    return StartOutcome.STARTED if process.poll() is None else StartOutcome.FAILED


def stop_app(base_dir: str, timeout: float = STOP_TIMEOUT_SECONDS) -> StopOutcome:
    root = os.path.abspath(base_dir)
    _prune_started_processes()
    processes = list_app_processes(root)
    if not processes:
        if is_app_running(root):
            _safe_log_error(ERROR_APP_MANAGER_STOP_UNKNOWN)
            return StopOutcome.FAILED
        return StopOutcome.NOT_RUNNING
    pids = {process.pid for process in processes}
    ok = _stop_windows(processes) if os.name == "nt" else _stop_posix(processes, timeout)
    _reap_started_processes(pids)
    if not ok and _any_pid_alive(pids):
        _safe_log_error(ERROR_APP_MANAGER_STOP, _format_pids(pids))
        return StopOutcome.FAILED
    if _wait_until_stopped(root, timeout):
        return StopOutcome.STOPPED
    _safe_log_error(ERROR_APP_MANAGER_STOP, _format_pids(pids))
    return StopOutcome.FAILED


def restart_app(
    base_dir: str,
    stop_timeout: float = STOP_TIMEOUT_SECONDS,
    start_wait: float = START_CONFIRM_SECONDS,
) -> StartOutcome:
    outcome = stop_app(base_dir, timeout=stop_timeout)
    if outcome is StopOutcome.FAILED:
        return StartOutcome.FAILED
    return start_app(base_dir, wait_seconds=start_wait)


def _format_pids(pids: set[int]) -> str:
    return ", ".join(str(pid) for pid in sorted(pids))


def _normalized_path(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _real_path(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _path_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


def _normalize_command_line(command_line: str) -> str:
    normalized = os.path.normcase(command_line)
    if os.sep != "/":
        normalized = normalized.replace("/", os.sep)
    return normalized


def _open_manager_log(base_dir: str) -> TextIO | None:
    log_dir = os.path.join(base_dir, DIRS["LOGS"], MANAGER_LOG_DIR)
    log_path = os.path.join(log_dir, MANAGER_LOG_NAME)
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
    file_descriptor = -1
    try:
        os.makedirs(log_dir, exist_ok=True)
        secure_dir(log_dir)
        file_descriptor = os.open(log_path, flags, 0o600)
        handle = os.fdopen(file_descriptor, "a", encoding="utf-8")
    except OSError as e:
        if file_descriptor >= 0:
            try:
                os.close(file_descriptor)
            except OSError:
                pass
        _safe_log_warning(ERROR_APP_MANAGER_LOG, e)
        return None
    secure_file(log_path)
    return handle


def _prune_started_processes() -> None:
    for pid, process in list(_STARTED_PROCESSES.items()):
        if process.poll() is not None:
            _STARTED_PROCESSES.pop(pid, None)


def _reap_started_processes(pids: set[int]) -> None:
    for pid in list(pids):
        process = _STARTED_PROCESSES.get(pid)
        if process is None:
            continue
        try:
            process.wait(timeout=1.0)
        except (subprocess.TimeoutExpired, OSError):
            pass
        if process.poll() is not None:
            _STARTED_PROCESSES.pop(pid, None)


def _list_windows_processes(root: str) -> list[AppProcess]:
    executable = shutil.which("powershell") or shutil.which("pwsh")
    if executable is None:
        return []
    try:
        completed = subprocess.run(
            [executable, "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_PROCESS_SCRIPT],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROCESS_SCAN_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if completed.returncode != 0:
        return []
    return _parse_windows_processes(completed.stdout, root)


def _parse_windows_processes(output: str, root: str) -> list[AppProcess]:
    root_norm = _normalized_path(root)
    processes: list[AppProcess] = []
    for line in output.splitlines():
        parts = line.split("|", 3)
        if len(parts) != 4:
            continue
        pid_text, parent_text, executable, command_line = parts
        pid_text = pid_text.strip()
        parent_text = parent_text.strip()
        if not pid_text.isdigit() or not parent_text.isdigit():
            continue
        pid = int(pid_text)
        if pid == os.getpid():
            continue
        if not _windows_process_matches(root_norm, executable.strip(), command_line):
            continue
        processes.append(AppProcess(pid=pid, parent_pid=int(parent_text)))
    return processes


def _windows_process_matches(root_norm: str, executable: str, command_line: str) -> bool:
    command_norm = _normalize_command_line(command_line)
    start_norm = _normalized_path(os.path.join(root_norm, START_SCRIPT_NAME))
    main_norm = _normalized_path(os.path.join(root_norm, MAIN_SCRIPT_RELATIVE))
    executable_norm = _normalized_path(executable) if executable else ""
    inside_root = bool(executable_norm) and _path_within(executable_norm, root_norm)
    if executable_norm and not _is_python_executable(executable_norm) and not inside_root:
        return False
    if start_norm in command_norm or main_norm in command_norm:
        return True
    if not executable_norm:
        return False
    return inside_root and (START_SCRIPT_NAME in command_norm or MAIN_SCRIPT_NAME in command_norm)


def _is_python_executable(path: str) -> bool:
    return "python" in os.path.basename(path).lower()


def _list_proc_processes(root: str) -> list[AppProcess]:
    root_real = _real_path(root)
    start_norm = _normalized_path(os.path.join(root, START_SCRIPT_NAME))
    main_norm = _normalized_path(os.path.join(root, MAIN_SCRIPT_RELATIVE))
    try:
        entries = list(os.scandir("/proc"))
    except OSError:
        return []
    processes: list[AppProcess] = []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        proc_dir = entry.path
        args = _read_proc_args(proc_dir)
        if not args:
            continue
        executable = _read_link(os.path.join(proc_dir, "exe"))
        cwd = _read_link(os.path.join(proc_dir, "cwd"))
        if not _proc_args_match(root_real, start_norm, main_norm, args, executable, cwd):
            continue
        processes.append(AppProcess(pid=pid, parent_pid=_read_proc_ppid(proc_dir)))
    return processes


def _read_proc_args(proc_dir: str) -> list[str]:
    try:
        with open(os.path.join(proc_dir, "cmdline"), "rb") as handle:
            raw = handle.read()
    except OSError:
        return []
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]


def _read_proc_ppid(proc_dir: str) -> int:
    try:
        with open(os.path.join(proc_dir, "status"), encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.startswith("PPid:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return 0
    return 0


def _read_link(path: str) -> str | None:
    try:
        return os.readlink(path)
    except OSError:
        return None


def _proc_args_match(
    root_real: str,
    start_norm: str,
    main_norm: str,
    args: list[str],
    executable: str | None,
    cwd: str | None,
) -> bool:
    executable_real = _real_path(executable) if executable is not None else ""
    inside_root = bool(executable_real) and _path_within(executable_real, root_real)
    if executable_real and not _is_python_executable(executable_real) and not inside_root:
        return False
    for arg in args:
        if not os.path.isabs(arg):
            continue
        token = _normalized_path(arg)
        if token in (start_norm, main_norm):
            return True
    if inside_root and any(os.path.basename(arg) in (START_SCRIPT_NAME, MAIN_SCRIPT_NAME) for arg in args):
        return True
    if cwd is not None and _real_path(cwd) == root_real:
        for arg in args[1:]:
            token = _normalized_path(os.path.join(cwd, arg))
            if token in (start_norm, main_norm):
                return True
    return False


def _list_ps_processes(root: str) -> list[AppProcess]:
    start_norm = _normalized_path(os.path.join(root, START_SCRIPT_NAME))
    main_norm = _normalized_path(os.path.join(root, MAIN_SCRIPT_RELATIVE))
    try:
        completed = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,command="],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=PROCESS_SCAN_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if completed.returncode != 0:
        return []
    processes: list[AppProcess] = []
    for line in completed.stdout.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) != 3:
            continue
        pid_text, parent_text, command_line = parts
        if not pid_text.isdigit() or not parent_text.isdigit():
            continue
        pid = int(pid_text)
        if pid == os.getpid():
            continue
        command_norm = _normalize_command_line(command_line)
        if start_norm in command_norm:
            prefix = command_norm.split(start_norm, 1)[0]
        elif main_norm in command_norm:
            prefix = command_norm.split(main_norm, 1)[0]
        else:
            continue
        if "python" not in prefix:
            continue
        processes.append(AppProcess(pid=pid, parent_pid=int(parent_text)))
    return processes


def _stop_windows(processes: list[AppProcess]) -> bool:
    pids = {process.pid for process in processes}
    roots = [process.pid for process in processes if process.parent_pid not in pids]
    ordered = roots + [process.pid for process in processes if process.pid not in roots]
    for pid in ordered:
        _taskkill(pid)
    return _wait_pids_gone(pids, FORCE_STOP_TIMEOUT_SECONDS)


def _taskkill(pid: int) -> None:
    executable = shutil.which("taskkill")
    if executable is None:
        system_root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or "C:\\Windows"
        candidate = os.path.join(system_root, "System32", "taskkill.exe")
        executable = candidate if os.path.exists(candidate) else None
    if executable is None:
        _send_sigterm(pid)
        return
    try:
        subprocess.run(
            [executable, "/PID", str(pid), "/T", "/F"],
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        _send_sigterm(pid)


def _stop_posix(processes: list[AppProcess], timeout: float) -> bool:
    pids = {process.pid for process in processes}
    roots = [process.pid for process in processes if process.parent_pid not in pids]
    others = [process.pid for process in processes if process.parent_pid in pids]
    for pid in roots + others:
        _send_sigterm(pid)
    if _wait_pids_gone(pids, timeout):
        return True
    for pid in pids:
        if _pid_alive(pid):
            try:
                os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
            except OSError:
                pass
    return _wait_pids_gone(pids, FORCE_STOP_TIMEOUT_SECONDS)


def _send_sigterm(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def _wait_pids_gone(pids: set[int], timeout: float) -> bool:
    deadline = time.monotonic() + max(timeout, 0.0)
    while True:
        if not _any_pid_alive(pids):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)


def _any_pid_alive(pids: set[int]) -> bool:
    return any(_pid_alive(pid) for pid in pids)


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        return _windows_pid_alive(pid)
    if sys.platform.startswith("linux"):
        return _linux_pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return _reapable_pid_alive(pid)


def _reapable_pid_alive(pid: int) -> bool:
    try:
        reaped, _ = os.waitpid(pid, getattr(os, "WNOHANG", 0))
    except ChildProcessError:
        return True
    except OSError:
        return True
    return reaped == 0


def _linux_pid_alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as handle:
            data = handle.read()
    except OSError:
        return False
    _, separator, rest = data.rpartition(")")
    if not separator:
        return True
    state = rest.strip().split()
    if not state:
        return True
    return state[0] != "Z"


def _windows_pid_alive(pid: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(_SYNCHRONIZE, False, pid)
        if not handle:
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        try:
            return kernel32.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def _wait_until_stopped(root: str, timeout: float) -> bool:
    deadline = time.monotonic() + max(timeout, 0.0)
    while True:
        if not is_app_running(root):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)
