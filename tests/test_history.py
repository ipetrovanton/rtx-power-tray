from __future__ import annotations

import csv
from dataclasses import replace

from rtx_power_tray.diagnostics import Event, Point, RETENTION
from rtx_power_tray.history import History


def test_load_restores_real_types_and_time_bounds(tmp_path):
    db = tmp_path / "history.sqlite"
    now = 200000.0
    p = Point(now, mhz=2001.5, ac=False, battery=47.9, thermal=False, power=True)
    with History(db) as h:
        for age in (RETENTION + 5, 1801, 0):
            h.add(replace(p, at=now - age), [Event(now - age, "mark")])
        h.trim(now)
    with History(db) as h:
        assert h.points(now - 1800, now) == [p]
        assert h.points(0, now)[-1].ac is False
        assert h.points(0, now)[-1].thermal is False
        assert h.points(0, now)[-1].power is True
        assert len(h.points(0, now)) == 2
        assert h.events(0, now) == [Event(now - 1801, "mark"), Event(now, "mark")]


def test_duplicate_windows_events_do_not_accumulate_across_restarts(tmp_path):
    db = tmp_path / "history.sqlite"
    source = [Event(199.789, "unplug"), Event(200.13, "plug")]
    for sec in (201, 202):
        with History(db) as h:
            h.add(Point(sec), source)
    with History(db) as h:
        assert h.events(100, 300) == source


def test_export_keeps_subsecond_events_and_samples_without_inventing_data(tmp_path):
    file = tmp_path / "journal.csv"
    with History(tmp_path / "history.sqlite") as h:
        h.add(Point(201, mhz=2900, ac=True, zone_c=62.05),
              [Event(130, "firmware", 71), Event(200.311, "unplug"), Event(200.8, "plug")])
        h.export(file, 100, 202)
    with file.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    assert len(rows) == 4
    assert "71" in rows[0]["Событие"] and not rows[0]["CPU, МГц"]
    assert rows[1]["Время"].endswith(".311") and "батарею" in rows[1]["Событие"]
    assert "восстановлено" in rows[2]["Событие"]
    assert rows[-1]["Температура THM0, °C"] == "62,05" and not rows[-1]["CPU Package, °C"]
    assert rows[-1]["Питание"] == "Сеть"
    assert rows[-1]["CPU, МГц"] == "2900"
