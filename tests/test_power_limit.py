from rtx_power_tray.power_limit import (
    build_nvidia_smi_command,
    limits_meet_target,
    nvidia_smi_apply_succeeded,
    parse_lenovo_bios_settings,
    parse_nvidia_smi_power_query,
)
from rtx_power_tray.settings import DEFAULT_POWER_LIMIT_W, _clamp_power_limit


def test_parse_nvidia_smi_power_query_reads_first_gpu_block() -> None:
    text = """
    GPU Power Readings
        Average Power Draw                             : 79.89 W
        Current Power Limit                            : 80.00 W
        Requested Power Limit                          : N/A
        Default Power Limit                            : 80.00 W
        Min Power Limit                                : 1.00 W
        Max Power Limit                                : 100.00 W
    Module Power Readings
        Current Power Limit                            : N/A
        Max Power Limit                                : N/A
    """
    limits = parse_nvidia_smi_power_query(text)
    assert limits.current_w == 80.0
    assert limits.default_w == 80.0
    assert limits.min_w == 1.0
    assert limits.max_w == 100.0


def test_limits_meet_target() -> None:
    limits = parse_nvidia_smi_power_query("Current Power Limit : 100.00 W")
    assert limits_meet_target(limits, 100) is True
    assert limits_meet_target(limits, 80) is True
    assert limits_meet_target(parse_nvidia_smi_power_query("Current Power Limit : 80.00 W"), 100) is False


def test_nvidia_smi_apply_detects_unsupported_scope() -> None:
    stdout = "Changing power management limit is not supported in current scope for GPU: 00000000:01:00.0.\nAll done.\n"
    assert nvidia_smi_apply_succeeded(stdout, "") is False
    assert nvidia_smi_apply_succeeded("All done.\n", "") is True


def test_lenovo_bios_parser() -> None:
    settings = parse_lenovo_bios_settings(
        "AdaptiveThermalManagementAC,MaximizePerformance\nAdaptiveThermalManagementBattery,Balanced\n"
    )
    assert settings["AdaptiveThermalManagementAC"] == "MaximizePerformance"


def test_default_target_is_100w() -> None:
    assert DEFAULT_POWER_LIMIT_W == 100
    assert _clamp_power_limit(250) == 100
    assert _clamp_power_limit(0) == 1


def test_nvidia_smi_command() -> None:
    assert build_nvidia_smi_command(100) == ["nvidia-smi", "-pl", "100"]
