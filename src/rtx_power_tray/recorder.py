"""Sampler with a single database writer and independent read-only exports."""
from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, SimpleQueue

from PySide6.QtCore import QObject, QThreadPool, Signal

from .diagnostics import GRAPH_SECONDS, RETENTION, Detector, Event, Point
from .history import History
from .sensors import Counters, WindowsEvents


@dataclass
class Batch:
    points: list[Point]
    events: list[Event]
    initial: bool
    warning: str = ""


class Recorder(QObject):
    batch = Signal(object)
    exported = Signal(str)
    failed = Signal(str)

    def __init__(self, path: Path):
        super().__init__()
        self.path = path
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="RTX diagnostics", daemon=True)
        self._commands = SimpleQueue()

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def mark(self):
        self._commands.put(Event(time.time(), "mark"))

    def export(self, file: Path):
        self._commands.put(file)

    def _export(self, file: Path, end: float, memory: History | None = None):
        try:
            if memory:
                memory.export(file, end - RETENTION, end)
            else:
                with History(self.path, readonly=True) as db:
                    db.export(file, end - RETENTION, end)
            self.exported.emit(f"CSV сохранён · {file.name}")
        except (OSError, sqlite3.Error) as error:
            self.exported.emit(f"Ошибка экспорта · {error}")

    def _run(self):
        # The tray remains usable even when a counter provider or drive fails.
        try:
            with ExitStack() as stack:
                counters = Counters()
                stack.callback(counters.close)
                source = WindowsEvents()
                stack.callback(source.close)
                detector = Detector()
                memory = False
                try:
                    db = stack.enter_context(History(self.path))
                    db.trim(time.time())
                except (OSError, sqlite3.Error):
                    db = stack.enter_context(History(None))
                    memory = True

                deadline = time.monotonic()
                maintenance = deadline + 300
                initial = True
                while not self._stop.is_set():
                    notifications = source.read()
                    p = counters.sample()
                    notifications.extend(detector.feed(p, native_power=bool(source.handle)))
                    files = []
                    while True:
                        try:
                            command = self._commands.get_nowait()
                        except Empty:
                            break
                        if isinstance(command, Event):
                            notifications.append(command)
                        else:
                            files.append(command)
                    now = max(p.at, time.time())
                    try:
                        db.add(p, notifications)
                        if initial or files:
                            db.db.commit()
                        if time.monotonic() >= maintenance:
                            db.trim(now)
                            maintenance = time.monotonic() + 300
                    except (OSError, sqlite3.Error):
                        db = stack.enter_context(History(None))
                        memory = True
                        db.add(p, notifications)
                    warnings = []
                    if memory:
                        warnings.append("Журнал доступен только в памяти до выхода")
                    if not source.handle:
                        warnings.append("Журнал Windows недоступен · питание по замерам")
                    if initial:
                        points = db.points(now - GRAPH_SECONDS, now)
                        notifications = db.events(now - RETENTION, now)
                    else:
                        points = [p]
                    self.batch.emit(Batch(points, notifications, initial, " · ".join(warnings)))
                    initial = False
                    for file in files:
                        if memory:
                            self._export(file, now, db)
                        else:
                            QThreadPool.globalInstance().start(
                                lambda f=file, t=now: self._export(f, t)
                            )
                    deadline += 1.0
                    if deadline < time.monotonic():
                        deadline = time.monotonic() + 1.0
                    self._stop.wait(max(0, deadline - time.monotonic()))
        except Exception as error:
            if not self._stop.is_set():
                self.failed.emit(f"Сбор данных остановлен · {error}")
