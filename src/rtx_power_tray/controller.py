from __future__ import annotations

import csv
import math
import subprocess
import time
from dataclasses import dataclass

from . import windows
from .power_limit import (
    PowerLimits,
    build_nvidia_smi_command,
    limits_meet_target,
    nvidia_smi_apply_succeeded,
    parse_nvidia_smi_power_query,
)
from .settings import DEFAULT_POWER_LIMIT_W, ensure_power_limit_default, get_power_limit_watts

GPU_INSTANCE_ID = r"PCI\VEN_10DE&DEV_249C&SUBSYS_22E417AA&REV_A1\4&33F38E31&0&0008"
CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW
QUERY_TIMEOUT_S = 3
SWITCH_TIMEOUT_S = 30


class ControllerError(RuntimeError):
    pass


class SafetyError(ControllerError):
    pass


@dataclass(frozen=True)
class Telemetry:
    pstate: str
    power_w: float
    temperature_c: float
    utilization_percent: float
    memory_mib: float


@dataclass(frozen=True)
class DeviceStatus:
    status: str
    problem: str
    driver_version: str | None
    driver_inf: str | None
    display_active: bool | None
    telemetry: Telemetry | None
    loaded_models: tuple[str, ...] | None
    power_limits: PowerLimits | None = None
    target_power_w: int = DEFAULT_POWER_LIMIT_W

    @property
    def is_enabled(self) -> bool:
        return self.status == "OK"

    @property
    def is_disabled(self) -> bool:
        return self.problem == "CM_PROB_DISABLED"


def _query(command: list[str]) -> str | None:
    try:
        result = subprocess.run(
            command, capture_output=True, creationflags=CREATE_NO_WINDOW, text=True,
            encoding="utf-8", errors="replace", check=False, timeout=QUERY_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


class RtxController:
    @staticmethod
    def _problem() -> int:
        try:
            return windows.device_problem(GPU_INSTANCE_ID)
        except OSError as error:
            raise ControllerError(str(error)) from error

    def status(self, *, details: bool = True) -> DeviceStatus:
        return self._snapshot(self._problem(), details)

    def _snapshot(self, problem: int, details: bool) -> DeviceStatus:
        if problem == windows.NOT_STARTED:
            raise ControllerError("Драйвер RTX ещё не запущен.")
        if problem not in (0, windows.CM_PROB_DISABLED):
            raise ControllerError(f"Ошибка устройства RTX в Windows (код {problem}).")
        enabled = problem == 0
        query = enabled and details
        version, inf = windows.driver_info(GPU_INSTANCE_ID)
        try:
            target = get_power_limit_watts()
        except OSError:
            target = DEFAULT_POWER_LIMIT_W
        return DeviceStatus(
            status="OK" if enabled else "Error",
            problem="CM_PROB_NONE" if enabled else "CM_PROB_DISABLED",
            driver_version=version,
            driver_inf=inf,
            display_active=windows.nvidia_display_active() if query else (None if enabled else False),
            telemetry=self._telemetry() if query else None,
            loaded_models=self.loaded_models() if query else None,
            power_limits=self.power_limits() if query else None,
            target_power_w=target,
        )

    def loaded_models(self) -> tuple[str, ...] | None:
        output = _query(["ollama", "ps"])
        if not output or not output.startswith("NAME"):
            return None
        return tuple(line.strip() for line in output.splitlines()[1:] if line.strip())

    def disable(self) -> DeviceStatus:
        status = self.status(details=False)
        if status.is_disabled:
            return status
        models = self.loaded_models()
        if models is None:
            raise SafetyError("Не удалось проверить загруженные модели Ollama. Отключение отменено.")
        if models:
            raise SafetyError("Ollama удерживает загруженную модель.")
        display = windows.nvidia_display_active()
        if display is None:
            raise SafetyError("Не удалось проверить подключённые дисплеи. Отключение отменено.")
        if display:
            raise SafetyError("RTX обслуживает активный дисплей.")
        return self._switch(False)

    def enable(self) -> DeviceStatus:
        status = self.status(details=False)
        return status if status.is_enabled else self._switch(True)

    def _switch(self, enabled: bool) -> DeviceStatus:
        try:
            result = windows.set_device_enabled(GPU_INSTANCE_ID, enabled)
        except OSError as error:
            if getattr(error, "winerror", None) == 1223:
                raise ControllerError("Запрос прав администратора отменён. Можно повторить действие.") from error
            raise ControllerError(f"Не удалось переключить RTX. {error}") from error
        if result == 3010:
            raise ControllerError("Для завершения операции требуется перезагрузка Windows.")
        if result:
            raise ControllerError(f"PnPUtil не смог переключить RTX (код {result}).")

        expected = 0 if enabled else windows.CM_PROB_DISABLED
        deadline = time.monotonic() + SWITCH_TIMEOUT_S
        while True:
            problem = self._problem()
            if problem == expected or problem not in (0, windows.CM_PROB_DISABLED, windows.NOT_STARTED):
                return self._snapshot(problem, details=False)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ControllerError(f"Состояние RTX не изменилось за {SWITCH_TIMEOUT_S} секунд.")
            time.sleep(min(0.25, remaining))

    def power_limits(self) -> PowerLimits | None:
        output = _query(["nvidia-smi", "-q", "-d", "POWER"])
        if not output:
            return None
        limits = parse_nvidia_smi_power_query(output)
        if limits.current_w is None and limits.max_w is None:
            return None
        return limits

    def ensure_power_limit(self) -> bool:
        """Best effort only. Never request elevation or modify firmware for TGP."""
        if self._problem() != 0:
            return False
        target = ensure_power_limit_default()
        limits = self.power_limits()
        if limits and limits_meet_target(limits, target):
            return True
        output = _query(build_nvidia_smi_command(target))
        return output is not None and nvidia_smi_apply_succeeded(output, "")

    def _telemetry(self) -> Telemetry | None:
        output = _query([
            "nvidia-smi",
            "--query-gpu=pstate,power.draw,temperature.gpu,utilization.gpu,memory.used",
            "--format=csv,noheader,nounits",
        ])
        if not output:
            return None
        try:
            row = next(csv.reader([output.splitlines()[0]], skipinitialspace=True))
            pstate, power, temperature, utilization, memory = row
            values = tuple(map(float, (power, temperature, utilization, memory)))
        except (ValueError, csv.Error, StopIteration):
            return None
        if not all(map(math.isfinite, values)):
            return None
        return Telemetry(pstate, *values)
