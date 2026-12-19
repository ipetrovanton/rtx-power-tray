import os
import time
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from rtx_power_tray.dashboard import Dashboard
from rtx_power_tray.diagnostics import Event, Point
from rtx_power_tray.history import History
from rtx_power_tray.recorder import Batch, Recorder


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def panel(qt, tmp_path):
    win = Dashboard(Recorder(tmp_path / "monitor.db"))
    yield win
    win.close()
    win.deleteLater()
    qt.processEvents()


def test_no_popups_and_only_last_30_minutes_are_shown_live(panel, qt):
    now = time.time()
    old = Point(now-2000)
    start = Point(now-1799, mhz=3100, load=23, ac=True)
    current = replace(start, at=now, battery=52, zone_c=72.05, limit=79)
    panel.receive(Batch([old, start, current], [Event(now-1600, "unplug")], True))
    assert not panel.isVisible()
    assert panel.points == [start, current]
    panel.open_live()
    qt.processEvents()
    assert panel.chart.span == 1800
    assert panel.chart.points == [start, current]
    assert "THM0" in panel.temp.title.text()
    assert "72" in panel.temp.value.text()
    assert "3,10" in panel.freq.value.text()
    assert "Сеть" in panel.supply.text() and "52" in panel.supply.text()
    assert panel.table.rowCount() == 1
    assert not panel.grab().isNull()


def test_temperature_falls_back_without_passing_off_thm0_as_cpu(panel, qt):
    panel.open_live()
    now = time.time()
    p = Point(now, cpu_c=85, zone_c=70.2, thermal=True)
    panel.receive(Batch([p], [Event(now, "thermal")], True))
    assert "Package" in panel.temp.title.text() and "85" in panel.temp.value.text()
    panel.receive(Batch([Point(now+1, zone_c=65)], [], False))
    assert "THM0" in panel.temp.title.text()
    assert "65" in panel.temp.value.text()
    assert panel.table.rowCount() == 1
    panel.receive(Batch([Point(now+2)], [], False, "Ошибка датчика"))
    assert "—" in panel.temp.value.text()
    assert "Ошибка датчика" in panel.notice.text()


def test_pinned_event_and_back_to_live(panel, qt):
    now = time.time()
    panel.open_live()
    panel.receive(Batch([Point(now, mhz=3200)], [Event(now, "mark")], True))
    panel.show_event(0, 0)
    assert panel.chart.focus == now
    panel.receive(Batch([Point(now+1)], [], False))
    assert panel.chart.focus == now
    panel.period_buttons[60].click()
    assert panel.chart.focus is None and panel.chart.span == 60
    panel.period_buttons[1800].click()
    assert panel.chart.span == 1800
    assert not panel.grab().isNull()


def test_event_before_recording_does_not_get_current_readings(panel, qt):
    now = time.time()
    with History(panel.recorder.path) as db:
        db.add(Point(now, mhz=3200), [Event(now-4000, "plug")])
    panel.open_live()
    panel.receive(Batch([Point(now, mhz=3200)], [Event(now-4000, "plug")], True))
    panel.show_event(0, 0)
    until = time.monotonic()+2
    while time.monotonic()<until:
        qt.processEvents()
        if not panel.chart.points and panel.chart.focus == now-4000:
            break
        time.sleep(.01)
    assert panel.chart.focus == now-4000
    assert panel.chart.points == []


def test_render_segments_do_not_bridge_sleep_or_change_of_temperature_source(panel):
    chart = panel.chart
    points = [Point(1, mhz=2800, zone_c=74), Point(2, mhz=2700, zone_c=75),
              Point(3, mhz=2800, cpu_c=80), Point(15, mhz=3000, cpu_c=74)]
    assert [len(s) for s in chart.segments(points, "mhz")] == [3, 1]
    assert [len(s) for s in chart.segments(points, "temp")] == [2, 1, 1]
