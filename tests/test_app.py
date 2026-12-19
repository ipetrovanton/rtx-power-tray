from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from rtx_power_tray import app, main
from rtx_power_tray.controller import ControllerError, DeviceStatus, SafetyError

OFF = DeviceStatus("Error", "CM_PROB_DISABLED", "1.2", "oem.inf", False, None, ())
ON = DeviceStatus("OK", "CM_PROB_NONE", "1.2", "oem.inf", False, None, ())


def until(condition, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QApplication.processEvents()
        if condition():
            return
        time.sleep(0.005)
    pytest.fail("Timed out waiting for UI result")


class FakeController:
    def __init__(self):
        self.state = OFF
        self.poll_count = 0
        self.switch_count = 0
        self.power_count = 0
        self.poll_error = None
        self.enable_error = None
        self.block_poll = threading.Event()
        self.block_action = threading.Event()
        self.block_poll.set()
        self.block_action.set()

    def status(self, *, details=True):
        self.poll_count += 1
        saved = self.state
        self.block_poll.wait(0.6)
        if self.poll_error:
            raise self.poll_error
        return saved

    def enable(self):
        self.switch_count += 1
        self.block_action.wait(0.6)
        if self.enable_error:
            raise self.enable_error
        self.state = ON
        return ON

    def disable(self):
        raise SafetyError("RTX обслуживает активный дисплей.")

    def ensure_power_limit(self):
        self.power_count += 1
        return True


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ui(monkeypatch, qt_app):
    for name in ("promote_tray_icon", "ensure_startup_default", "is_startup_enabled"):
        monkeypatch.setattr(app, name, lambda: False)
    notices = []
    # Intercept the OS boundary so tests never display real tray notifications.
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *args: notices.append(args))
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: notices.append(args))
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda *args: None)
    controller = FakeController()
    window = app.MainWindow(controller)
    window.refresh_timer.stop()
    yield window, controller, notices
    controller.block_poll.set()
    controller.block_action.set()
    assert QThreadPool.globalInstance().waitForDone(3000)
    qt_app.processEvents()
    window.hide()
    window.deleteLater()
    qt_app.processEvents()


def test_slow_poll_does_not_block_event_loop_or_build_a_queue(ui):
    window, controller, _ = ui
    controller.block_poll.clear()
    heartbeat = []
    start = time.monotonic()
    QTimer.singleShot(10, lambda: heartbeat.append(time.monotonic() - start))
    until(lambda: heartbeat and controller.poll_count == 1)
    assert heartbeat[0] < 0.35
    for _ in range(10):
        window.refresh_status()
    controller.block_poll.set()
    until(lambda: window.current_status == OFF)
    assert controller.poll_count == 1
    assert controller.power_count == 0


def test_background_errors_are_quiet_and_recover(ui):
    window, controller, notices = ui
    controller.poll_error = ControllerError("Ошибка чтения")
    until(lambda: "Ошибка чтения" in window.details_label.text())
    assert not window.isVisible()
    assert not notices
    assert window.enable_button.isEnabled() and window.tray_enable_action.isEnabled()
    assert not window.disable_button.isEnabled()
    controller.poll_error = None
    window.refresh_status()
    until(lambda: window.current_status == OFF)
    assert window.tray_enable_action.isEnabled()
    assert not notices


def test_slow_uac_does_not_freeze_or_allow_duplicate_clicks(ui):
    window, controller, notices = ui
    until(lambda: window.current_status == OFF)
    controller.block_action.clear()
    start = time.monotonic()
    window.tray_enable_action.trigger()
    assert time.monotonic() - start < 0.35
    until(lambda: controller.switch_count == 1)
    for control in (window.enable_button, window.disable_button, window.tray_enable_action,
                    window.tray_disable_action, window.refresh_button):
        assert not control.isEnabled()
    window.enable_button.click()
    window.tray_enable_action.trigger()
    window.refresh_status()
    controller.block_action.set()
    until(lambda: window.current_status == ON and controller.power_count == 1)
    assert controller.switch_count == 1
    assert window.disable_button.isEnabled() and window.tray_disable_action.isEnabled()
    assert not window.enable_button.isEnabled()
    assert not notices


@pytest.mark.parametrize("error", [ControllerError("Запрос отменён"), OSError("Сбой переключения")])
def test_action_error_restores_controls_and_stays_readable(ui, error):
    window, controller, notices = ui
    until(lambda: window.current_status == OFF)
    controller.enable_error = error
    window.enable_button.click()
    until(lambda: window.isVisible() and window.enable_button.isEnabled())
    assert window.tray_enable_action.isEnabled()
    assert str(error) in window.message_label.text()
    assert not notices
    controller.enable_error = None
    window.enable_button.click()
    until(lambda: window.current_status == ON)
    assert not window.message_label.text()


def test_late_poll_cannot_revert_a_successful_switch(ui):
    window, controller, _ = ui
    until(lambda: window.current_status == OFF)
    controller.block_poll.clear()
    window.refresh_status()
    until(lambda: controller.poll_count == 2)
    window.enable_button.click()
    until(lambda: window.current_status == ON, timeout=0.35)
    controller.block_poll.set()
    until(lambda: controller.power_count == 1)
    assert QThreadPool.globalInstance().waitForDone(2000)
    QApplication.processEvents()
    assert window.current_status == ON and window.tray_disable_action.isEnabled()


def test_disable_safety_error_is_inline_and_does_not_change_status(ui):
    window, controller, notices = ui
    controller.state = ON
    until(lambda: window.current_status == ON)
    window.tray_disable_action.trigger()
    until(lambda: window.isVisible() and window.disable_button.isEnabled())
    assert "активный дисплей" in window.message_label.text()
    assert window.current_status == ON and not notices


@pytest.fixture
def instance_server(ui, monkeypatch):
    window, _, _ = ui
    monkeypatch.setattr(main, "SERVER_NAME", "rtx-test-" + uuid.uuid4().hex)
    server = main.create_instance_server(window)
    server.setMaxPendingConnections(2)
    try:
        yield server
    finally:
        server.close()


def test_repeated_launches_do_not_fill_the_single_instance_queue(ui, instance_server):
    window, _, _ = ui
    # QLocalSocket's blocking waits can hold the GIL. Match the real two-process launch.
    client = """
import sys
from PySide6.QtCore import QCoreApplication
from rtx_power_tray import main
app = QCoreApplication([])
main.SERVER_NAME = sys.argv[1]
sys.exit(0 if main.notify_existing_instance() else 1)
"""
    for _ in range(instance_server.maxPendingConnections() + 2):
        window.hide()
        with subprocess.Popen([sys.executable, "-c", client, main.SERVER_NAME],
                              cwd=Path(main.__file__).parents[1],
                              creationflags=subprocess.CREATE_NO_WINDOW) as request:
            until(window.isVisible, timeout=5)
            assert request.wait(timeout=2) == 0
    assert not instance_server.hasPendingConnections()


def test_passive_pipe_probe_does_not_pop_up_the_window(ui, instance_server):
    window, _, _ = ui
    connected = []
    instance_server.newConnection.connect(lambda: connected.append(True))
    probe = QLocalSocket()
    probe.connectToServer(main.SERVER_NAME)
    assert probe.waitForConnected(500)
    until(lambda: connected)
    probe.disconnectFromServer()
    QApplication.processEvents()
    assert not window.isVisible()


def test_duplicate_minimized_launch_stays_in_tray(ui, instance_server):
    window, _, _ = ui
    connected = []
    instance_server.newConnection.connect(lambda: connected.append(True))
    assert main.notify_existing_instance(show=False)
    until(lambda: connected)
    QApplication.processEvents()
    assert not window.isVisible()


def test_diagnostics_from_tray_does_not_open_gpu_window(ui):
    window, controller, notices = ui
    until(lambda: window.current_status == OFF)
    window.tray_diagnostics_action.trigger()
    until(window.diagnostics.isVisible)
    try:
        assert not window.isVisible()
        assert not notices and controller.switch_count == 0
    finally:
        window.diagnostics.close()
    window.diagnostics_button.click()
    until(window.diagnostics.isVisible)
    window.diagnostics.close()
