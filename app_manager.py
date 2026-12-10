from __future__ import annotations

import logging
import os
import sys
from collections.abc import Callable

_ROOT = os.path.dirname(os.path.abspath(__file__))
try:
    os.chdir(_ROOT)
except OSError:
    pass
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from core import constants as c
from core.autostart import sync_autostart
from core.logger import (
    LoggerConfig,
    _safe_log_error,
    _safe_log_info,
    _stream_supports_ansi,
    configure_logging,
)
from core.process_manager import (
    AppStatus,
    StartOutcome,
    StopOutcome,
    get_app_status,
    restart_app,
    start_app,
    stop_app,
)

configure_logging(
    LoggerConfig(
        log_dir=os.path.join(_ROOT, c.DIRS["LOGS"], "manager"),
        console_level=logging.WARNING,
    )
)

CLEAR_SCREEN_SEQUENCE = "\033[2J\033[H"


def _report(write: Callable[[str], None], template: str, *args: object) -> None:
    write(template.format(*args) if args else template)


def _clear_screen() -> None:
    try:
        stream = sys.stdout
        if stream is None or not _stream_supports_ansi(stream):
            return
        stream.write(CLEAR_SCREEN_SEQUENCE)
        stream.flush()
    except (AttributeError, OSError, ValueError):
        return


def _print_status(status: AppStatus, write: Callable[[str], None]) -> None:
    if status.running:
        if status.pids:
            _report(write, c.APP_MANAGER_STATUS_RUNNING, ", ".join(str(pid) for pid in status.pids))
        else:
            write(c.APP_MANAGER_STATUS_RUNNING_NO_PID)
    else:
        write(c.APP_MANAGER_STATUS_STOPPED)
    write(c.APP_MANAGER_AUTOSTART_ENABLED if status.autostart else c.APP_MANAGER_AUTOSTART_DISABLED)


def _print_message(message: str, write: Callable[[str], None]) -> None:
    if not message:
        return
    write(message)
    write("")


def _render_main_menu(status: AppStatus, message: str, write: Callable[[str], None]) -> None:
    _clear_screen()
    _print_message(message, write)
    write(c.APP_MANAGER_TITLE)
    write("")
    _print_status(status, write)
    write("")
    write(c.APP_MANAGER_MENU_ENABLE_AUTOSTART)
    write(c.APP_MANAGER_MENU_DISABLE_AUTOSTART)
    write(c.APP_MANAGER_MENU_STATUS)
    write("")
    write(c.APP_MANAGER_MENU_EXIT)
    write("")


def _render_status_menu(status: AppStatus, message: str, write: Callable[[str], None]) -> None:
    _clear_screen()
    _print_message(message, write)
    write(c.APP_MANAGER_STATUS_TITLE)
    write("")
    _print_status(status, write)
    write("")
    write(c.APP_MANAGER_MENU_STOP if status.running else c.APP_MANAGER_MENU_START)
    write(c.APP_MANAGER_MENU_RESTART)
    write("")
    write(c.APP_MANAGER_MENU_BACK)
    write("")


def _enable_autostart(base_dir: str) -> tuple[str, bool]:
    if sync_autostart(True, base_dir=base_dir):
        _safe_log_info(c.INFO_AUTOSTART_ENABLE_DONE)
        return c.INFO_AUTOSTART_ENABLE_DONE, True
    _safe_log_error(c.ERROR_AUTOSTART_ENABLE)
    return c.ERROR_AUTOSTART_ENABLE, False


def _disable_autostart(base_dir: str) -> tuple[str, bool]:
    if sync_autostart(False, base_dir=base_dir):
        _safe_log_info(c.INFO_AUTOSTART_DISABLE_DONE)
        return c.INFO_AUTOSTART_DISABLE_DONE, True
    _safe_log_error(c.ERROR_AUTOSTART_DISABLE)
    return c.ERROR_AUTOSTART_DISABLE, False


def _start_application(base_dir: str) -> tuple[str, bool]:
    outcome = start_app(base_dir)
    if outcome is StartOutcome.STARTED:
        _safe_log_info(c.APP_MANAGER_STARTED)
        return c.APP_MANAGER_STARTED, True
    if outcome is StartOutcome.ALREADY_RUNNING:
        return c.APP_MANAGER_ALREADY_RUNNING, True
    _safe_log_error(c.APP_MANAGER_START_FAILED)
    return c.APP_MANAGER_START_FAILED, False


def _stop_application(base_dir: str) -> tuple[str, bool]:
    outcome = stop_app(base_dir)
    if outcome is StopOutcome.STOPPED:
        _safe_log_info(c.APP_MANAGER_STOPPED)
        return c.APP_MANAGER_STOPPED, True
    if outcome is StopOutcome.NOT_RUNNING:
        return c.APP_MANAGER_NOT_RUNNING, True
    _safe_log_error(c.APP_MANAGER_STOP_FAILED)
    return c.APP_MANAGER_STOP_FAILED, False


def _restart_application(base_dir: str) -> tuple[str, bool]:
    outcome = restart_app(base_dir)
    if outcome is StartOutcome.FAILED:
        _safe_log_error(c.APP_MANAGER_RESTART_FAILED)
        return c.APP_MANAGER_RESTART_FAILED, False
    _safe_log_info(c.APP_MANAGER_RESTARTED)
    return c.APP_MANAGER_RESTARTED, True


def _read_choice(read: Callable[[str], str], write: Callable[[str], None]) -> str | None:
    try:
        return read(c.APP_MANAGER_PROMPT).strip()
    except (EOFError, KeyboardInterrupt, OSError, RuntimeError):
        write("")
        write(c.APP_MANAGER_EXITING)
        return None


def _status_menu(base_dir: str, read: Callable[[str], str], write: Callable[[str], None]) -> bool:
    message = ""
    while True:
        status = get_app_status(base_dir)
        _render_status_menu(status, message, write)
        message = ""
        choice = _read_choice(read, write)
        if choice is None:
            return False
        if choice == "0":
            return True
        if choice == "1":
            if status.running:
                message, _ = _stop_application(base_dir)
            else:
                message, _ = _start_application(base_dir)
        elif choice == "2":
            message, _ = _restart_application(base_dir)
        elif choice:
            message = c.APP_MANAGER_UNKNOWN_OPTION.format(choice)


def run_interactive(
    base_dir: str,
    input_fn: Callable[[str], str] | None = None,
    output_fn: Callable[[str], None] | None = None,
) -> int:
    read = input_fn or input
    write = output_fn or print
    message = ""
    while True:
        status = get_app_status(base_dir)
        _render_main_menu(status, message, write)
        message = ""
        choice = _read_choice(read, write)
        if choice is None:
            return 0
        if choice == "0":
            write(c.APP_MANAGER_EXITING)
            return 0
        if choice == "1":
            message, _ = _enable_autostart(base_dir)
        elif choice == "2":
            message, _ = _disable_autostart(base_dir)
        elif choice == "3":
            if not _status_menu(base_dir, read, write):
                return 0
        elif choice:
            message = c.APP_MANAGER_UNKNOWN_OPTION.format(choice)


def _run_command(command: str, base_dir: str) -> bool | None:
    if command in ("--help", "-h"):
        print(c.APP_MANAGER_USAGE)
        return True
    if command == "--enable-autostart":
        message, ok = _enable_autostart(base_dir)
        print(message)
        return ok
    if command == "--disable-autostart":
        message, ok = _disable_autostart(base_dir)
        print(message)
        return ok
    if command == "--status":
        _print_status(get_app_status(base_dir), print)
        return True
    if command == "--start":
        message, ok = _start_application(base_dir)
        print(message)
        return ok
    if command == "--stop":
        message, ok = _stop_application(base_dir)
        print(message)
        return ok
    if command == "--restart":
        message, ok = _restart_application(base_dir)
        print(message)
        return ok
    return None


def run_cli(argv: list[str], base_dir: str) -> int:
    commands = [arg for arg in argv if arg != "--no-pause"]
    if not commands:
        return run_interactive(base_dir)
    exit_code = 0
    for command in commands:
        result = _run_command(command, base_dir)
        if result is None:
            print(c.APP_MANAGER_USAGE)
            return 2
        if not result:
            exit_code = 1
    return exit_code


def main() -> int:
    return run_cli(sys.argv[1:], _ROOT)


if __name__ == "__main__":
    sys.exit(main())
