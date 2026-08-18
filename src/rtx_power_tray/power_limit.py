from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NVIDIA_SMI_TIMEOUT_S = 10

LENOVO_AC_THERMAL_ITEM = "AdaptiveThermalManagementAC"
LENOVO_MAX_PERFORMANCE = "MaximizePerformance"


@dataclass(frozen=True)
class PowerLimits:
    current_w: float | None
    default_w: float | None
    max_w: float | None
    min_w: float | None = None


def limits_meet_target(limits: PowerLimits, watts: float) -> bool:
    if limits.current_w is None:
        return False
    return limits.current_w + 0.5 >= watts


def parse_nvidia_smi_power_query(text: str) -> PowerLimits:
    values: dict[str, float] = {}
    mapping = {
        "current power limit": "current_w",
        "default power limit": "default_w",
        "max power limit": "max_w",
        "min power limit": "min_w",
    }
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if ":" not in line:
            continue
        label, value = line.split(":", 1)
        key = mapping.get(label.strip().lower())
        if key is None:
            continue
        parsed = _parse_watt_value(value)
        if parsed is not None and key not in values:
            values[key] = parsed
    return PowerLimits(
        current_w=values.get("current_w"),
        default_w=values.get("default_w"),
        max_w=values.get("max_w"),
        min_w=values.get("min_w"),
    )


def parse_lenovo_bios_settings(text: str) -> dict[str, str]:
    settings: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if "," not in line:
            continue
        item, value = line.split(",", 1)
        settings[item.strip()] = value.strip()
    return settings


def nvidia_smi_apply_succeeded(stdout: str, stderr: str) -> bool:
    combined = f"{stdout}\n{stderr}".lower()
    if "not supported" in combined or "error" in combined or "failed" in combined:
        return False
    return "all done" in combined or "power limit" in combined or not combined.strip()


def build_nvidia_smi_command(watts: int) -> list[str]:
    return ["nvidia-smi", "-pl", str(watts)]


def build_lenovo_max_performance_script() -> str:
    return (
        "$ErrorActionPreference = 'Stop'; "
        "$set = Get-WmiObject -Namespace root\\wmi -Class Lenovo_SetBiosSetting; "
        f"$result = $set.SetBiosSetting('{LENOVO_AC_THERMAL_ITEM},{LENOVO_MAX_PERFORMANCE}'); "
        "if (-not $result.return) { throw 'Lenovo SetBiosSetting rejected MaximizePerformance.' }; "
        "$save = Get-WmiObject -Namespace root\\wmi -Class Lenovo_SaveBiosSettings; "
        "$saved = $save.SaveBiosSettings(); "
        "if (-not $saved.return) { throw 'Lenovo SaveBiosSettings failed.' }"
    )


def _parse_watt_value(value: str) -> float | None:
    cleaned = value.strip()
    if not cleaned or cleaned.upper() == "N/A":
        return None
    match = re.search(r"[-+]?\d+(?:\.\d+)?", cleaned)
    if not match:
        return None
    return float(match.group(0))
