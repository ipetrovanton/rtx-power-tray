from __future__ import annotations

import sys
import winreg
from pathlib import Path

APPLICATION_KEY = r"Software\RTX Power Tray"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "RTX Power Tray"
CONFIGURED_VALUE = "StartupConfigured"


def application_command() -> str:
    executable = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return f'"{executable}" --minimized'
    module_root = Path(__file__).resolve().parents[2]
    return f'"{executable}" "{module_root / "run.py"}" --minimized'


def is_startup_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE_NAME)
    except FileNotFoundError:
        return False
    return value == application_command()


def ensure_startup_default() -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APPLICATION_KEY) as key:
        try:
            winreg.QueryValueEx(key, CONFIGURED_VALUE)
        except FileNotFoundError:
            set_startup_enabled(True)


def promote_tray_icon() -> None:
    executable = str(Path(sys.executable).resolve()).lower()
    notify_root = r"Control Panel\NotifyIconSettings"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, notify_root) as root:
            count = winreg.QueryInfoKey(root)[0]
            for index in range(count):
                name = winreg.EnumKey(root, index)
                with winreg.OpenKey(root, name, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
                    try:
                        path, _ = winreg.QueryValueEx(key, "ExecutablePath")
                    except FileNotFoundError:
                        continue
                    if str(path).lower() == executable or "rtxpowertray" in str(path).lower():
                        winreg.SetValueEx(key, "IsPromoted", 0, winreg.REG_DWORD, 1)
    except OSError:
        pass


def set_startup_enabled(enabled: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APPLICATION_KEY) as key:
        winreg.SetValueEx(key, CONFIGURED_VALUE, 0, winreg.REG_DWORD, 1)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, application_command())
            return
        try:
            winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass
