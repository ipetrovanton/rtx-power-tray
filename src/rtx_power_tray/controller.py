from __future__ import annotations

import base64
import csv
import json
import subprocess
import time
from dataclasses import dataclass

GPU_INSTANCE_ID = r"PCI\VEN_10DE&DEV_249C&SUBSYS_22E417AA&REV_A1\4&33F38E31&0&0008"
GPU_NAME = "NVIDIA GeForce RTX 3080 Laptop GPU"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
QUERY_TIMEOUT_S = 10
ELEVATED_TIMEOUT_S = 60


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
    display_active: bool
    telemetry: Telemetry | None
    loaded_models: tuple[str, ...]

    @property
    def is_enabled(self) -> bool:
        return self.status == "OK"


class RtxController:
    def status(self) -> DeviceStatus:
        data = self._powershell_json(
            f"""
$device = Get-PnpDevice -InstanceId '{GPU_INSTANCE_ID}'
$driver = Get-CimInstance Win32_PnPSignedDriver | Where-Object {{ $_.DeviceName -eq '{GPU_NAME}' }} | Select-Object -First 1
$adapter = Get-CimInstance Win32_VideoController | Where-Object {{ $_.Name -eq '{GPU_NAME}' }} | Select-Object -First 1
[pscustomobject]@{{
    status = $device.Status
    problem = [string]$device.Problem
    driverVersion = if ($driver) {{ $driver.DriverVersion }} else {{ $null }}
    driverInf = if ($driver) {{ $driver.InfName }} else {{ $null }}
    displayActive = $null -ne $adapter.CurrentHorizontalResolution
}} | ConvertTo-Json -Compress
"""
        )
        return DeviceStatus(
            status=data["status"],
            problem=data["problem"],
            driver_version=data.get("driverVersion"),
            driver_inf=data.get("driverInf"),
            display_active=bool(data["displayActive"]),
            telemetry=self._telemetry(),
            loaded_models=self.loaded_models(),
        )

    def loaded_models(self) -> tuple[str, ...]:
        try:
            result = subprocess.run(
                ["ollama", "ps"],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=QUERY_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            return ()
        if result.returncode:
            return ()
        lines = [line.strip() for line in result.stdout.splitlines()[1:] if line.strip()]
        return tuple(lines)

    def disable(self) -> DeviceStatus:
        status = self.status()
        if status.display_active:
            raise SafetyError("RTX обслуживает активный дисплей.")
        if status.loaded_models:
            raise SafetyError("Ollama удерживает загруженную модель.")
        if not status.is_enabled:
            return status
        self._elevated_powershell(
            f"Disable-PnpDevice -InstanceId '{GPU_INSTANCE_ID}' -Confirm:$false"
        )
        return self._wait_for_status("Error")

    def enable(self) -> DeviceStatus:
        status = self.status()
        if status.is_enabled:
            return status
        self._elevated_powershell(
            f"Enable-PnpDevice -InstanceId '{GPU_INSTANCE_ID}' -Confirm:$false"
        )
        return self._wait_for_status("OK")

    def _wait_for_status(self, expected_status: str) -> DeviceStatus:
        for _ in range(15):
            status = self.status()
            if status.status == expected_status:
                return status
            time.sleep(2)
        raise ControllerError(f"RTX не перешла в состояние {expected_status} за 30 секунд.")

    def _powershell_json(self, script: str) -> dict[str, object]:
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=QUERY_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as error:
            raise ControllerError(f"Таймаут PowerShell: {error}") from error
        if result.returncode:
            raise ControllerError(result.stderr.strip() or "Не удалось прочитать статус RTX.")
        return json.loads(result.stdout)

    def _elevated_powershell(self, script: str) -> None:
        encoded_script = base64.b64encode(
            f"$ErrorActionPreference = 'Stop'; {script}".encode("utf-16le")
        ).decode("ascii")
        command = (
            "$process = Start-Process -FilePath powershell.exe -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
            f"-ArgumentList '-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand {encoded_script}'; "
            "exit $process.ExitCode"
        )
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=ELEVATED_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as error:
            raise ControllerError(f"Таймаут PowerShell с повышением прав: {error}") from error
        if result.returncode:
            raise ControllerError(result.stderr.strip() or "Операция RTX отменена или завершилась с ошибкой.")

    def _telemetry(self) -> Telemetry | None:
        try:
            result = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=pstate,power.draw,temperature.gpu,utilization.gpu,memory.used",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                creationflags=CREATE_NO_WINDOW,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=QUERY_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            return None
        if result.returncode or not result.stdout.strip():
            return None
        row = next(csv.reader([result.stdout.splitlines()[0]], skipinitialspace=True))
        return Telemetry(
            pstate=row[0],
            power_w=float(row[1]),
            temperature_c=float(row[2]),
            utilization_percent=float(row[3]),
            memory_mib=float(row[4]),
        )
