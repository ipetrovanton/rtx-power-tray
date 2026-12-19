"""One local rolling day of measurements. No process names or other user data."""
from __future__ import annotations

import csv
import os
import sqlite3
import tempfile
from dataclasses import fields
from datetime import datetime
from pathlib import Path

from .diagnostics import RETENTION, Event, Point, nearest


def history_path() -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "RTX Power Tray" / "diagnostics.sqlite3"


def _number(value):
    return "" if value is None else f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def _yes_no(value):
    return "" if value is None else ("Да" if value else "Нет")


def _stamp(at):
    return datetime.fromtimestamp(at).isoformat(sep=" ", timespec="milliseconds")


def _row(at, event, p):
    row = [_stamp(at), event.label if event else ""]
    if p is None:
        return row + [""] * 14
    supply = "" if p.ac is None else ("Сеть" if p.ac else "Батарея")
    return row + [_stamp(p.at), supply, _number(p.battery), _number(p.battery_w),
                  _number(p.mhz), _number(p.load), _number(p.cpu_c), _number(p.zone_c),
                  _number(p.limit), _number(p.flags), _number(p.passive), _number(p.reasons),
                  _yes_no(p.thermal), _yes_no(p.power)]


_COLUMNS = ", ".join('"' + f.name + '"' for f in fields(Point))
_INSERT = ", ".join("?" for _ in fields(Point))


class History:
    def __init__(self, path: Path | None, *, readonly=False):
        if readonly:
            self.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
            return
        if path:
            path.parent.mkdir(exist_ok=True, parents=True)
        self.db = sqlite3.connect(path or ":memory:", timeout=1)
        try:
            self.db.executescript(f"""
                PRAGMA journal_mode=WAL;
                PRAGMA synchronous=NORMAL;
                CREATE TABLE IF NOT EXISTS points ({_COLUMNS}, PRIMARY KEY(at)) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS events (
                    at REAL, code TEXT, seconds REAL, PRIMARY KEY(at, code)
                ) WITHOUT ROWID;
            """)
        except sqlite3.Error:
            self.db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            self.db.commit() if exc is None else self.db.rollback()
        finally:
            self.db.close()

    def add(self, point: Point, events: list[Event]) -> None:
        self.db.execute(f"INSERT OR REPLACE INTO points ({_COLUMNS}) VALUES ({_INSERT})",
                        tuple(getattr(point, f.name) for f in fields(Point)))
        if events:
            self.db.executemany("INSERT OR IGNORE INTO events VALUES (?, ?, ?)",
                                [(e.at, e.code, e.seconds) for e in events])
        if events or self.db.total_changes % 10 == 0:
            self.db.commit()

    def trim(self, now: float):
        for table in ("points", "events"):
            self.db.execute(f"DELETE FROM {table} WHERE at < ?", (now - RETENTION,))
        self.db.commit()

    def points(self, start: float, end: float) -> list[Point]:
        rows = self.db.execute(f"SELECT {_COLUMNS} FROM points WHERE at BETWEEN ? AND ? ORDER BY at",
                               (start, end))
        result = []
        for row in rows:
            values = dict(zip((f.name for f in fields(Point)), row))
            for flag in ("ac", "thermal", "power"):
                if values[flag] is not None:
                    values[flag] = bool(values[flag])
            result.append(Point(**values))
        return result

    def events(self, start: float, end: float) -> list[Event]:
        rows = self.db.execute("SELECT at, code, seconds FROM events WHERE at BETWEEN ? AND ? ORDER BY at",
                               (start, end))
        return [Event(*row) for row in rows]

    def export(self, file: Path, start: float, end: float) -> None:
        self.db.commit()
        events = iter(self.events(start, end))
        event = next(events, None)
        temp = tempfile.NamedTemporaryFile(mode="w", dir=file.parent, delete=False, newline="",
                                           encoding="utf-8-sig", suffix=".tmp")
        try:
            with temp:
                writer = csv.writer(temp, delimiter=";")
                writer.writerow(["Время", "Событие", "Время замера", "Питание", "Заряд, %",
                                 "Батарея, Вт", "CPU, МГц", "Загрузка, %", "CPU Package, °C",
                                 "Температура THM0, °C", "Лимит CPU, %", "Флаги лимита",
                                 "Пассивный лимит, %", "Причины THM0", "Термолимит CPU",
                                 "Лимит мощности CPU"])
                # Stream one hour at a time, including neighbouring samples for event context.
                left = start
                while left <= end:
                    right = left + 3600
                    data = self.points(max(start, left - 2), min(end, right + 2))
                    for p in data:
                        if left <= p.at < right:
                            while event and event.at <= p.at:
                                writer.writerow(_row(event.at, event, nearest(data, event.at)))
                                event = next(events, None)
                            writer.writerow(_row(p.at, None, p))
                    while event and event.at < right:
                        writer.writerow(_row(event.at, event, nearest(data, event.at)))
                        event = next(events, None)
                    left = right
            os.replace(temp.name, file)
        finally:
            Path(temp.name).unlink(missing_ok=True)
