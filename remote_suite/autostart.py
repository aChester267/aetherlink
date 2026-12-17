from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path
from typing import Tuple

from remote_suite import APP_NAME

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _get_launch_command(minimized: bool = True) -> list[str]:
    """Return command tokens to launch this application cleanly."""
    if getattr(sys, "frozen", False):
        cmd = [str(Path(sys.executable).resolve())]
    else:
        main_script = Path(__file__).resolve().parent.parent / "main.py"
        cmd = [str(Path(sys.executable).resolve()), str(main_script)]
    if minimized:
        cmd.append("--minimized")
    return cmd


def _linux_desktop_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "autostart" / f"{APP_NAME.lower()}.desktop"


def is_autostart_enabled() -> bool:
    if sys.platform.startswith("win"):
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ
            ) as key:
                winreg.QueryValueEx(key, APP_NAME)
                return True
        except OSError:
            return False
    return _linux_desktop_path().exists()


def set_autostart(enabled: bool, minimized: bool = True) -> Tuple[bool, str]:
    """Register or remove OS autostart entry for Windows or Ubuntu Linux."""
    if sys.platform.startswith("win"):
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                RUN_KEY_PATH,
                0,
                winreg.KEY_SET_VALUE | winreg.KEY_READ,
            ) as key:
                if enabled:
                    tokens = _get_launch_command(minimized=minimized)
                    cmd_str = " ".join(f'"{t}"' if " " in t or "\\" in t else t for t in tokens)
                    winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, cmd_str)
                    return True, "Автозапуск включён в реестре Windows."
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
                return True, "Автозапуск отключён."
        except OSError as exc:
            return False, f"Ошибка настройки автозапуска Windows: {exc}"

    desktop_file = _linux_desktop_path()
    try:
        if enabled:
            desktop_file.parent.mkdir(parents=True, exist_ok=True)
            tokens = _get_launch_command(minimized=minimized)
            exec_line = " ".join(shlex.quote(t) for t in tokens)
            content = (
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Version=1.0\n"
                f"Name={APP_NAME}\n"
                "Comment=Remote desktop and administration utility\n"
                f"Exec={exec_line}\n"
                "Terminal=false\n"
                "X-GNOME-Autostart-enabled=true\n"
            )
            desktop_file.write_text(content, encoding="utf-8")
            os.chmod(desktop_file, 0o644)
            return True, f"Автозапуск включён ({desktop_file})."
        if desktop_file.exists():
            desktop_file.unlink()
        return True, "Автозапуск отключён."
    except OSError as exc:
        return False, f"Ошибка настройки автозапуска Linux: {exc}"
