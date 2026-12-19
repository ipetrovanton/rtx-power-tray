from __future__ import annotations

import subprocess

import pytest

from rtx_power_tray.controller import DeviceStatus, RtxController, Telemetry


from rtx_power_tray.startup import promote_tray_icon


def test_promote_tray_icon_is_safe_without_notify_settings() -> None:
    promote_tray_icon()


def test_device_status_is_enabled_only_for_ok() -> None:
    enabled = DeviceStatus("OK", "CM_PROB_NONE", None, None, False, None, ())
    disabled = DeviceStatus("Error", "CM_PROB_DISABLED", None, None, False, None, ())

    assert enabled.is_enabled is True
    assert disabled.is_enabled is False


def test_telemetry_parses_nvidia_smi_output(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def run(*args, **kwargs):
        captured.update(kwargs)
        return subprocess.CompletedProcess(args, 0, "P0, 27.5, 49, 0, 0\n", "")

    monkeypatch.setattr(subprocess, "run", run)

    assert RtxController()._telemetry() == Telemetry("P0", 27.5, 49.0, 0.0, 0.0)
    assert captured["creationflags"] == subprocess.CREATE_NO_WINDOW


@pytest.mark.parametrize("enabled, verb", [(True, "/enable-device"), (False, "/disable-device")])
def test_elevation_only_targets_the_given_instance_and_hides_the_console(monkeypatch, enabled, verb):
    from rtx_power_tray import windows

    def launch(info):
        assert info.lpFile.lower().endswith(r"\system32\pnputil.exe")
        assert info.lpParameters == verb + r' "PCI\VEN_10DE&DEV_249C\dev"'
        assert info.lpVerb == "runas"
        assert info.nShow == 0
        return 5

    monkeypatch.setattr(windows, "_run_elevated", launch)
    assert windows.set_device_enabled(r"PCI\VEN_10DE&DEV_249C\dev", enabled) == 5


def test_telemetry_is_none_when_rtx_is_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(*args, **kwargs):
        return subprocess.CompletedProcess(args, 1, "", "driver unavailable")

    monkeypatch.setattr(subprocess, "run", run)

    assert RtxController()._telemetry() is None


def test_loaded_models_skips_ollama_header(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(*args, **kwargs):
        return subprocess.CompletedProcess(
            args,
            0,
            "NAME ID SIZE PROCESSOR CONTEXT UNTIL\nqwen3 123 5GB 100% GPU 4096 5 minutes\n",
            "",
        )

    monkeypatch.setattr(subprocess, "run", run)

    assert RtxController().loaded_models() == ("qwen3 123 5GB 100% GPU 4096 5 minutes",)
