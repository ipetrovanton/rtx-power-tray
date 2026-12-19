import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from rtx_power_tray.diagnostics import Event
from rtx_power_tray.history import History
from rtx_power_tray.recorder import Recorder


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


def wait_for(qt, ok, seconds=6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qt.processEvents()
        if ok():
            return
        time.sleep(.01)
    pytest.fail("No response from recorder")


def test_recorder_tracks_and_exports_without_subprocesses(qt, monkeypatch, tmp_path):
    import subprocess

    def forbidden(*args, **kwargs):
        raise AssertionError("Sampler launched a command")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    path = tmp_path / "record.db"
    out = tmp_path / "records.csv"
    rec = Recorder(path)
    frames, reports = [], []
    rec.batch.connect(frames.append)
    rec.exported.connect(reports.append)
    rec.start()
    try:
        wait_for(qt, lambda: len(frames) >= 2)
        assert frames[0].initial and not frames[1].initial
        assert frames[-1].points[-1].mhz is not None
        assert frames[-1].points[-1].load is not None
        assert not frames[-1].warning
        rec.mark()
        rec.export(out)
        wait_for(qt, lambda: reports)
        assert "отмечена" in out.read_text(encoding="utf-8-sig")
        assert any(e.code == "mark" for f in frames for e in f.events)
    finally:
        rec.stop()
    with History(path) as saved:
        assert len(saved.points(0, time.time())) >= 3
        assert len([e for e in saved.events(0, time.time()) if e.code == "mark"]) == 1


def test_read_only_location_keeps_live_graph(qt, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("intact")
    rec = Recorder(blocked / "foo.db")
    frames = []
    rec.batch.connect(frames.append)
    rec.start()
    try:
        wait_for(qt, lambda: len(frames) >= 2)
        assert frames[-1].points and "памяти" in frames[-1].warning
        assert blocked.read_text() == "intact"
    finally:
        rec.stop()


def test_restores_journal_on_relaunch(qt, tmp_path):
    path = tmp_path / "history.sqlite"
    mark = Event(time.time() - 10, "mark")
    from rtx_power_tray.diagnostics import Point

    with History(path) as db:
        db.add(Point(mark.at, mhz=1000), [mark])
    rec = Recorder(path)
    frames = []
    rec.batch.connect(frames.append)
    rec.start()
    try:
        wait_for(qt, lambda: frames)
        assert mark in frames[0].events
        assert frames[0].points[0].mhz == 1000
    finally:
        rec.stop()
