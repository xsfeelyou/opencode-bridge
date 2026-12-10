import importlib.util
import os
import subprocess
import sys
from collections.abc import Iterable
from typing import Any

from core import constants as c
from core.logger import LoggerConfig, _safe_log_error, _safe_log_info, _safe_log_warning, configure_logging
from core.runtime_guard import acquire_single_instance_lock, release_single_instance_lock

START_DIR = os.path.dirname(os.path.abspath(__file__))
CHDIR_ERROR = None
try:
    os.chdir(START_DIR)
except OSError as error:
    CHDIR_ERROR = error

configure_logging(
    LoggerConfig(
        log_dir=os.path.join(START_DIR, c.DIRS["LOGS"], "supervisor"),
        root_dir=START_DIR,
    )
)

if CHDIR_ERROR is not None:
    _safe_log_warning(c.WARNING_CHDIR_FAILED.format(CHDIR_ERROR))


def is_venv_active() -> bool:
    if hasattr(sys, "real_prefix"):
        return True
    base_prefix = getattr(sys, "base_prefix", sys.prefix)
    return base_prefix != sys.prefix


def venv_python_candidates(venv_dir: str) -> Iterable[str]:
    bin_dir = "Scripts" if os.name == "nt" else "bin"
    names = ("python.exe", "python") if os.name == "nt" else ("python3", "python")
    return (os.path.join(venv_dir, bin_dir, name) for name in names)


def find_venv_python(venv_dir: str) -> str | None:
    for candidate in venv_python_candidates(venv_dir):
        if os.path.exists(candidate):
            return candidate
    return None


def upgrade_pip(python_executable: str | None) -> None:
    if not python_executable:
        return
    try:
        subprocess.run(
            [python_executable, "-m", "pip", "install", "--upgrade", "pip"],
            check=False,
            timeout=300,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as error:
        _safe_log_warning(c.MSG_PIP_UPGRADE_FAILED.format(error))


def create_virtual_environment(venv_dir: str) -> bool:
    _safe_log_info(c.MSG_VENV_CREATING)
    try:
        subprocess.run([sys.executable, "-m", "venv", venv_dir], check=True)
    except (OSError, subprocess.SubprocessError) as error:
        _safe_log_error(c.ERR_VENV_CREATE.format(error))
        return False
    _safe_log_info(c.MSG_VENV_CREATED)
    upgrade_pip(find_venv_python(venv_dir))
    return True


def select_python_executable(venv_dir: str) -> str | None:
    if is_venv_active():
        return sys.executable
    python_executable = find_venv_python(venv_dir)
    if python_executable:
        return python_executable
    if not create_virtual_environment(venv_dir):
        return None
    return find_venv_python(venv_dir)


def check_dependencies() -> bool:
    if importlib.util.find_spec("venv") is not None:
        return True
    _safe_log_error(c.ERR_VENV_MODULE_MISSING)
    return False


def run_entry(python_executable: str, entry_script: str, extra_args: list[str]) -> None:
    run_kwargs: dict[str, Any] = {}
    if os.name == "nt" and sys.stdout is None and sys.stderr is None:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if creationflags:
            run_kwargs["creationflags"] = creationflags
    subprocess.run([python_executable, entry_script, *extra_args], check=True, **run_kwargs)


def main() -> int:
    if sys.version_info < (3, 10):
        current = f"{sys.version_info.major}.{sys.version_info.minor}"
        _safe_log_error(c.ERR_PYTHON_VERSION.format("3.10", current))
        return 1
    if not check_dependencies():
        return 1
    lock_path = os.path.join(START_DIR, c.DIRS["DATA"], ".app.lock")
    if not acquire_single_instance_lock(lock_path):
        _safe_log_warning(c.INFO_SINGLE_INSTANCE)
        return 0
    os.environ[c.ENV_LOCAL_LOCK_HELD] = "1"
    os.environ[c.ENV_NO_PAUSE] = "1"
    try:
        venv_dir = os.path.join(START_DIR, ".venv")
        entry_script = os.path.join(START_DIR, "core", "opencode_bridge.py")
        python_executable = select_python_executable(venv_dir)
        if not python_executable:
            return 1
        try:
            run_entry(python_executable, entry_script, sys.argv[1:])
        except KeyboardInterrupt:
            return 0
        except subprocess.CalledProcessError as error:
            _safe_log_error(c.ERR_RUN_ENTRY.format(error))
            return error.returncode or 1
        except Exception as error:
            _safe_log_error(c.ERR_START_UNEXPECTED.format(error))
            return 1
    finally:
        release_single_instance_lock()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
