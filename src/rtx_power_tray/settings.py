from __future__ import annotations

import winreg

from .startup import APPLICATION_KEY

POWER_LIMIT_VALUE = "PowerLimitWatts"
DEFAULT_POWER_LIMIT_W = 100
MIN_POWER_LIMIT_W = 1
MAX_POWER_LIMIT_W = 100


def get_power_limit_watts() -> int:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPLICATION_KEY) as key:
            value, value_type = winreg.QueryValueEx(key, POWER_LIMIT_VALUE)
    except FileNotFoundError:
        return DEFAULT_POWER_LIMIT_W
    if value_type != winreg.REG_DWORD:
        return DEFAULT_POWER_LIMIT_W
    return _clamp_power_limit(int(value))


def set_power_limit_watts(watts: int) -> int:
    clamped = _clamp_power_limit(watts)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APPLICATION_KEY) as key:
        winreg.SetValueEx(key, POWER_LIMIT_VALUE, 0, winreg.REG_DWORD, clamped)
    return clamped


def ensure_power_limit_default() -> int:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPLICATION_KEY) as key:
            winreg.QueryValueEx(key, POWER_LIMIT_VALUE)
    except FileNotFoundError:
        return set_power_limit_watts(DEFAULT_POWER_LIMIT_W)
    return get_power_limit_watts()


def _clamp_power_limit(watts: int) -> int:
    return max(MIN_POWER_LIMIT_W, min(MAX_POWER_LIMIT_W, watts))
