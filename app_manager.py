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
from core import updater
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
from core.updater import UpdateCheck, UpdateResult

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


def _print_versions(state: UpdateCheck, write: Callable[[str], None]) -> None:
    write(c.APP_MANAGER_VERSION.format(state.current_version))
    if state.latest_version:
        write(c.APP_MANAGER_LATEST_VERSION.format(state.latest_version))
    else:
        write(c.APP_MANAGER_LATEST_VERSION_UNKNOWN)


def _render_main_menu(
    status: AppStatus,
    update_state: UpdateCheck,
    message: str,
    write: Callable[[str], None],
) -> None:
    _clear_screen()
    _print_message(message, write)
    write(c.APP_MANAGER_TITLE)
    write("")
    _print_versions(update_state, write)
    write("")
    _print_status(status, write)
    write("")
    write(c.APP_MANAGER_MENU_ENABLE_AUTOSTART)
    write(c.APP_MANAGER_MENU_DISABLE_AUTOSTART)
    write(c.APP_MANAGER_MENU_STATUS)
    write(c.APP_MANAGER_MENU_INSTALL_UPDATE if update_state.update_available else c.APP_MANAGER_MENU_CHECK_UPDATES)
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


def _confirm(read: Callable[[str], str], write: Callable[[str], None], prompt: str) -> bool:
    try:
        answer = read(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt, OSError, RuntimeError):
        write("")
        return False
    return answer in ("y", "yes")


def _update_message(state: UpdateCheck, announce: bool) -> str:
    if state.error:
        return c.APP_MANAGER_UPDATE_CHECK_FAILED.format(state.error)
    if not announce:
        return ""
    if state.update_available and state.latest_version:
        return c.APP_MANAGER_UPDATE_AVAILABLE.format(state.current_version, state.latest_version)
    return c.APP_MANAGER_UPDATE_NOT_AVAILABLE


def _refresh_update_state(
    base_dir: str,
    check: Callable[[str], UpdateCheck],
) -> UpdateCheck:
    try:
        return check(base_dir)
    except Exception as error:
        return UpdateCheck(current_version=updater.read_local_version(base_dir), error=str(error))


def _install_update(
    base_dir: str,
    state: UpdateCheck,
    read: Callable[[str], str],
    write: Callable[[str], None],
    install: Callable[[str], UpdateResult],
) -> tuple[str, UpdateCheck]:
    latest = state.latest_version or state.current_version
    if not _confirm(read, write, c.APP_MANAGER_UPDATE_CONFIRM.format(state.current_version, latest)):
        return c.APP_MANAGER_UPDATE_CANCELLED, state
    write(c.APP_MANAGER_UPDATE_INSTALLING)
    try:
        result = install(base_dir)
    except Exception as exc:
        result = UpdateResult(updated=False, error=str(exc))
    if not result.updated:
        failure = result.error or c.APP_MANAGER_UPDATE_UNKNOWN_ERROR
        _safe_log_error(c.ERROR_UPDATE_INSTALL, failure)
        return c.APP_MANAGER_UPDATE_INSTALL_FAILED.format(failure), state
    _safe_log_info(c.INFO_UPDATE_INSTALLED)
    current = updater.read_local_version(base_dir)
    updated_state = UpdateCheck(current_version=current, latest_version=current)
    message = c.APP_MANAGER_UPDATE_INSTALLED_FORCED if result.forced else c.APP_MANAGER_UPDATE_INSTALLED
    if not _confirm(read, write, c.APP_MANAGER_UPDATE_RESTART_PROMPT):
        return f"{message}\n{c.APP_MANAGER_UPDATE_RESTART_SKIPPED}", updated_state
    restart_message, _ = _restart_application(base_dir)
    return f"{message}\n{restart_message}", updated_state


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
    check_fn: Callable[[str], UpdateCheck] | None = None,
    install_fn: Callable[[str], UpdateResult] | None = None,
) -> int:
    read = input_fn or input
    write = output_fn or print
    check = check_fn or updater.check_for_updates
    install = install_fn or updater.install_update
    _clear_screen()
    write(c.APP_MANAGER_CHECKING_UPDATES)
    update_state = _refresh_update_state(base_dir, check)
    message = _update_message(update_state, announce=False)
    while True:
        status = get_app_status(base_dir)
        _render_main_menu(status, update_state, message, write)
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
        elif choice == "4":
            if update_state.update_available:
                message, update_state = _install_update(base_dir, update_state, read, write, install)
            else:
                update_state = _refresh_update_state(base_dir, check)
                message = _update_message(update_state, announce=True)
        elif choice:
            message = c.APP_MANAGER_UNKNOWN_OPTION.format(choice)


def _check_updates_command(base_dir: str) -> bool:
    state = updater.check_for_updates(base_dir)
    _print_versions(state, print)
    if state.error:
        print(c.APP_MANAGER_UPDATE_CHECK_FAILED.format(state.error))
        return False
    if state.update_available and state.latest_version:
        print(c.APP_MANAGER_UPDATE_AVAILABLE.format(state.current_version, state.latest_version))
    else:
        print(c.APP_MANAGER_UPDATE_NOT_AVAILABLE)
    return True


def _update_command(base_dir: str) -> bool:
    state = updater.check_for_updates(base_dir)
    if state.error:
        print(c.APP_MANAGER_UPDATE_CHECK_FAILED.format(state.error))
        return False
    if not state.update_available:
        _print_versions(state, print)
        print(c.APP_MANAGER_UPDATE_NOT_AVAILABLE)
        return True
    result = updater.install_update(base_dir)
    if not result.updated:
        print(c.APP_MANAGER_UPDATE_INSTALL_FAILED.format(result.error or c.APP_MANAGER_UPDATE_UNKNOWN_ERROR))
        return False
    current = updater.read_local_version(base_dir)
    print(c.APP_MANAGER_UPDATE_INSTALLED_FORCED if result.forced else c.APP_MANAGER_UPDATE_INSTALLED)
    print(c.APP_MANAGER_VERSION.format(current))
    return True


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
    if command == "--check-updates":
        return _check_updates_command(base_dir)
    if command == "--update":
        return _update_command(base_dir)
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
