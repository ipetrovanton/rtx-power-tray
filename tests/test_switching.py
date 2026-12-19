from __future__ import annotations

import subprocess
from unittest.mock import Mock

import pytest

from rtx_power_tray import controller
from rtx_power_tray.controller import ControllerError, RtxController, SafetyError


@pytest.fixture
def gpu(monkeypatch):
    # Fake only the device boundary. No test may change hardware or request elevation.
    state = Mock()
    state.device_problem.return_value = 22
    state.driver_info.return_value = ("32.0.15.9647", "oem67.inf")
    state.nvidia_display_active.return_value = False
    state.set_device_enabled.return_value = 0
    for name in ("device_problem", "driver_info", "nvidia_display_active", "set_device_enabled"):
        monkeypatch.setattr(controller.windows, name, getattr(state, name))
    monkeypatch.setattr(controller, "get_power_limit_watts", lambda: 100)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"Unexpected subprocess {a[0][0]}"))
    return state


def test_disabled_gpu_never_launches_commands_or_reports_an_active_display(gpu):
    status = RtxController().status()
    assert status.is_disabled
    assert status.display_active is False
    assert status.driver_version == "32.0.15.9647"
    assert status.telemetry is None
    assert not gpu.set_device_enabled.called


def test_hidden_refresh_only_checks_pnp(gpu):
    gpu.device_problem.return_value = 0
    status = RtxController().status(details=False)
    assert status.is_enabled and status.telemetry is None
    assert not gpu.set_device_enabled.called


def test_enable_only_uses_the_known_device_and_waits_for_it_to_start(gpu, monkeypatch):
    gpu.device_problem.side_effect = [22, 22, 0]
    monkeypatch.setattr(controller.time, "sleep", lambda duration: None)
    result = RtxController().enable()
    assert result.is_enabled
    gpu.set_device_enabled.assert_called_once_with(
        r"PCI\VEN_10DE&DEV_249C&SUBSYS_22E417AA&REV_A1\4&33F38E31&0&0008", True
    )


def test_already_enabled_does_not_prompt(gpu):
    gpu.device_problem.return_value = 0
    assert RtxController().enable().is_enabled
    assert not gpu.set_device_enabled.called


def test_cancelled_elevation_does_not_poll_or_retry(gpu):
    error = OSError("cancelled")
    error.winerror = 1223
    gpu.set_device_enabled.side_effect = error
    with pytest.raises(ControllerError, match="отмен"):
        RtxController().enable()
    assert gpu.set_device_enabled.call_count == 1
    assert gpu.device_problem.call_count == 1


@pytest.mark.parametrize("code, message", [(3010, "перезагруз"), (5, "5")])
def test_pnputil_failure_is_reported_immediately(gpu, code, message):
    gpu.set_device_enabled.return_value = code
    with pytest.raises(ControllerError, match=message):
        RtxController().enable()
    assert gpu.device_problem.call_count == 1


def test_non_disabled_error_is_not_presented_as_a_successful_disable(gpu, monkeypatch):
    gpu.device_problem.side_effect = [0, 43]
    monkeypatch.setattr(RtxController, "loaded_models", lambda self: ())
    with pytest.raises(ControllerError, match="43"):
        RtxController().disable()


@pytest.mark.parametrize("display, models", [(True, ()), (None, ()), (False, ("model",)), (False, None)])
def test_disable_fails_closed_if_display_or_model_check_is_unsafe(gpu, monkeypatch, display, models):
    gpu.device_problem.return_value = 0
    gpu.nvidia_display_active.return_value = display
    monkeypatch.setattr(RtxController, "loaded_models", lambda self: models)
    with pytest.raises(SafetyError):
        RtxController().disable()
    assert not gpu.set_device_enabled.called


def test_disable_accepts_only_code_22(gpu, monkeypatch):
    gpu.device_problem.side_effect = [0, 22]
    monkeypatch.setattr(RtxController, "loaded_models", lambda self: ())
    assert RtxController().disable().is_disabled
    gpu.set_device_enabled.assert_called_once_with(controller.GPU_INSTANCE_ID, False)


@pytest.mark.parametrize("sample", ["P8, N/A, 49, 0, 1", "partial", "  \n", "P8, NaN, 49, 1, 0"])
def test_invalid_telemetry_does_not_break_status(gpu, monkeypatch, sample):
    gpu.device_problem.return_value = 0
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, sample, ""))
    status = RtxController().status()
    assert status.is_enabled
    assert status.telemetry is None


@pytest.mark.parametrize("failure", [FileNotFoundError(), subprocess.TimeoutExpired("poll", 3)])
def test_unavailable_tools_do_not_hide_pnp_status(gpu, monkeypatch, failure):
    gpu.device_problem.return_value = 0

    def broken(*args, **kwargs):
        raise failure

    monkeypatch.setattr(subprocess, "run", broken)
    status = RtxController().status()
    assert status.is_enabled
    assert status.loaded_models is None
    assert status.power_limits is None
    assert status.telemetry is None


def test_driver_does_not_start_before_deadline(gpu, monkeypatch):
    clock = iter([0.0, 31.0, 32.0])
    monkeypatch.setattr(controller.time, "monotonic", lambda: next(clock))
    with pytest.raises(ControllerError, match="30"):
        RtxController().enable()
    assert gpu.set_device_enabled.call_count == 1


def test_power_target_never_touches_disabled_device_or_elevates(gpu, monkeypatch):
    monkeypatch.setattr(controller, "ensure_power_limit_default", lambda: 100)
    RtxController().ensure_power_limit()
    assert not gpu.set_device_enabled.called


def test_power_target_only_runs_nvidia_smi_on_an_enabled_device(gpu, monkeypatch):
    gpu.device_problem.return_value = 0
    monkeypatch.setattr(controller, "ensure_power_limit_default", lambda: 100)
    commands = []

    def invoke(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "Current Power Limit : 80.00 W", "")

    monkeypatch.setattr(subprocess, "run", invoke)
    RtxController().ensure_power_limit()
    assert commands == [["nvidia-smi", "-q", "-d", "POWER"], ["nvidia-smi", "-pl", "100"]]
    assert not gpu.set_device_enabled.called
