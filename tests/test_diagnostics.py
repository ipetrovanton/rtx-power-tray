from __future__ import annotations

from dataclasses import replace

import pytest

from rtx_power_tray.diagnostics import Detector, Point, Event, nearest, status_text


def point(t, **kw):
    return replace(Point(t, mhz=3200, load=30, limit=79, flags=2, ac=True), **kw)


def kinds(detector, *samples):
    return [event.code for sample in samples for event in detector.feed(sample)]


def test_steady_limit_and_idle_clocks_are_not_throttling():
    d = Detector()
    assert not kinds(d, *(point(t, load=3, mhz=800, zone_c=90) for t in range(60)))
    assert not kinds(d, point(60), point(61, limit=None), point(62, flags=3))
    assert "троттлинг" not in status_text(point(62)).lower()


def test_drop_under_load_keeps_the_first_sample_and_does_not_repeat():
    d = Detector()
    for t in range(12):
        assert not d.feed(point(t))
    assert not d.feed(point(12, mhz=1800))
    assert d.feed(point(13, mhz=1700)) == [Event(12, "slow")]
    assert not kinds(d, *(point(t, mhz=900) for t in range(14, 90)))
    assert not kinds(d, point(90), point(91), point(92))
    assert kinds(d, point(93, mhz=700)) == ["slow"]


def test_limit_reduction_is_a_change_not_an_alleged_temperature_reading():
    d = Detector()
    assert kinds(d, point(0), point(1, limit=69), point(2, limit=50)) == ["limit"]
    assert not kinds(d, point(45, limit=50), point(46, limit=50))


def test_passive_cooling_and_cpu_power_flags_are_distinct():
    d = Detector()
    assert kinds(d, point(0, passive=60), point(1, passive=55)) == ["zone_limit"]
    assert kinds(d, point(2, thermal=True, power=True)) == ["thermal", "power"]
    assert not kinds(d, point(3, thermal=True, power=True))
    assert "CPU" in status_text(point(4, thermal=True))
    assert "мощност" in status_text(point(5, power=True))
    assert "THM0" in status_text(point(6, passive=80))


def test_after_resume_no_false_delta():
    d = Detector()
    assert not kinds(d, point(0), point(600, limit=55), point(601, limit=55))


def test_power_unknown_does_not_generate_fake_switches():
    d = Detector()
    assert kinds(d, point(0), point(1, ac=None), point(2, ac=False), point(3, ac=False),
                 point(4, ac=True)) == ["unplug", "plug"]


def test_native_events_do_not_get_duplicated_by_polling():
    d = Detector()
    assert d.feed(point(0)) == []
    assert d.feed(point(1, ac=False), native_power=True) == []
    assert d.feed(point(2, ac=True), native_power=True) == []


def test_nearest_sample_never_invents_data_during_a_gap():
    data = [point(1), point(3), point(100)]
    assert nearest(data, 2.8) == data[1]
    assert nearest(data, 60) is None
    assert nearest([], 123) is None


def test_notices_sustained_battery_drain_on_ac_only_once():
    d = Detector()
    samples = [point(t, battery=70 - 0.02 * t) for t in range(240)]
    assert kinds(d, *samples) == ["drain"]
    assert not kinds(d, *(point(t, ac=False, battery=70 - 0.02*t) for t in range(360, 500)))


def test_short_dip_or_change_of_source_does_not_count_as_ac_drain():
    d = Detector()
    assert not kinds(d, *(point(t, battery=69.8 if t > 30 else 70) for t in range(150)))
    assert kinds(d, point(150, battery=68.5, ac=False), point(151, battery=68.5)) == ["unplug", "plug"]


@pytest.mark.parametrize("sensor,expected", [("zone_c","zone_hot"),("cpu_c","cpu_hot")])
def test_sustained_heat_is_a_separate_event_and_short_spikes_do_not_count(sensor, expected):
    d = Detector()
    assert not kinds(d, *(point(t, **{sensor: 94}) for t in range(7)))
    assert not kinds(d, point(7, **{sensor: 70}))
    events = [e for t in range(8, 90) for e in d.feed(point(t, **{sensor: 92}))]
    assert events == [Event(8, expected)]
    assert "90" in events[0].label
    assert "огранич" not in events[0].label.lower()


def test_following_temperature_fallback_is_not_mixed_with_package_reading():
    d = Detector()
    assert not kinds(d, *(point(t, cpu_c=95) for t in range(6)))
    assert not kinds(d, *(point(t, zone_c=95) for t in range(6, 12)))
