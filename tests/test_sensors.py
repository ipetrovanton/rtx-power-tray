import struct

import pytest

from rtx_power_tray import sensors


def xml(eid, data):
    return f"""<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event">
        <System><EventID>{eid}</EventID><TimeCreated SystemTime="2026-12-19T12:00:15.4585557Z"/></System>
        <EventData>{data}</EventData></Event>"""


def test_power_record_uses_timestamp_and_state_not_localized_message():
    off = sensors.parse_event(xml(105, "<Data Name='AcOnline'>false</Data>"))
    on = sensors.parse_event(xml(105, "<Data Name='AcOnline'>true</Data>"))
    assert off.code == "unplug" and on.code == "plug"
    assert off.at == pytest.approx(1797681615.458555, abs=0.00001)
    assert sensors.parse_event(xml(105, "")) is None
    assert sensors.parse_event(xml(105, "<Data Name='AcOnline'>unknown</Data>")) is None


def test_firmware_event():
    event = sensors.parse_event(xml(37, "<Data Name='CapDurationInSeconds'>71</Data>"))
    assert event.code == "firmware"
    assert event.seconds == 71
    assert sensors.parse_event(xml(999, "")) is None


def test_system_zone_is_not_cpu_temperature():
    assert sensors.zone_temperature(3352) == pytest.approx(62.05)
    for raw in (0, None, 99999):
        assert sensors.zone_temperature(raw) is None


def sensor_block():
    # HWiNFO SM2 uses packed structures. Include a different GPU sensor and min/max
    # fields to ensure only the current CPU values can affect the indicators.
    groups = [b"GPU [#0]: NVIDIA", b"CPU [#0]: Intel Core i9: DTS"]
    readings = [
        (0, b"GPU Temperature", 70), (1, b"CPU Package", 78.5),
        (1, b"Core Thermal Throttling", 0), (1, b"Package/Ring Thermal Throttling", 1),
        (1, b"Core Power Limit Exceeded", 0),
    ]
    raw = bytearray(struct.pack("<IIIqIIIIII", 0x48576953, 2, 1, 1000, 44, 264,
                                 len(groups), 44 + 264 * len(groups), 316, len(readings)))
    for i, name in enumerate(groups):
        raw += struct.pack("<II128s128s", i, 0, name, b"")
    for i, (group, name, value) in enumerate(readings):
        raw += struct.pack("<III128s128s16sdddd", 1 if i < 2 else 7, group, i, name, b"",
                           b"", value, 0, 100, 50)
    return raw


def test_package_temperature_and_thermal_flags_come_from_cpu_only():
    assert sensors.parse_hwinfo(sensor_block(), 1001) == (78.5, True, False)


def test_absent_stale_or_incomplete_hwinfo_is_unknown():
    empty = (None, None, None)
    raw = sensor_block()
    assert sensors.parse_hwinfo(raw, 1050) == empty
    assert sensors.parse_hwinfo(raw[:40], 1001) == empty
    assert sensors.parse_hwinfo(raw[:-40], 1001) == empty
    struct.pack_into("<I", raw, 40, 0xffffffff)
    assert sensors.parse_hwinfo(raw, 1001) == empty


def test_event_subscription_survives_idle_ticks_without_polling_the_log():
    stream = sensors.WindowsEvents()
    try:
        assert stream.handle
        stream.read()
        for _ in range(5):
            stream.read()
        assert stream.handle
    finally:
        stream.close()
    assert not stream.handle and not stream.signal


@pytest.mark.parametrize(("rate", "want"), [(87508, 87.51), (-28400, -28.4), (-1, None)])
def test_battery_reading_preserves_signed_rate_and_fractional_charge(rate, want):
    raw = struct.pack("<8BIIiIII", 1, 1, 1, 0, 0, 0, 0, 1, 83090, 40350, rate, 0, 0, 0)
    assert sensors.parse_battery(raw) == (True, 48.56, want)


def test_early_thermal_warning_has_a_distinct_source():
    import mmap
    import uuid
    from unittest.mock import patch

    raw = sensor_block()
    name = "Local\\rtx-test-" + uuid.uuid4().hex
    original = sensors.kernel.OpenFileMappingW

    def redirect(access, inherit, key):
        assert key == r"Global\HWiNFO_SENS_SM2"
        assert access == 4
        return original(access, inherit, name)

    with mmap.mmap(-1, len(raw), tagname=name) as mapped:
        mapped.write(raw)
        with patch.object(sensors.kernel, "OpenFileMappingW", redirect):
            assert sensors.read_hwinfo(1003) == (78.5, True, False)
            assert sensors.read_hwinfo(1500) == (None, None, None)
