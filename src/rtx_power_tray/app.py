from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .controller import ControllerError, DeviceStatus, RtxController
from .dashboard import Dashboard
from .history import history_path
from .recorder import Recorder
from .startup import ensure_startup_default, is_startup_enabled, promote_tray_icon, set_startup_enabled


class MainWindow(QWidget):
    _completed = Signal(bool, object, str)

    def __init__(self, controller: RtxController) -> None:
        super().__init__()
        ensure_startup_default()
        self.controller = controller
        self.diagnostics = Dashboard(Recorder(history_path()))
        self.current_status: DeviceStatus | None = None
        self._refreshing = False
        self._switching = False
        self._discard_refresh = False
        self._apply_power = True
        self._completed.connect(self._on_completed, Qt.ConnectionType.QueuedConnection)
        self.setWindowTitle("RTX Power Tray")
        self.setMinimumWidth(400)

        self.summary_label = QLabel("Проверяю состояние RTX…")
        self.summary_label.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.details_label = QLabel()
        self.details_label.setTextFormat(Qt.TextFormat.PlainText)
        self.details_label.setWordWrap(True)
        self.message_label = QLabel()
        self.message_label.setTextFormat(Qt.TextFormat.PlainText)
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet("color: #dc6a32; font-weight: 600;")
        self.message_label.hide()
        self.disable_button = QPushButton("Отключить RTX")
        self.enable_button = QPushButton("Включить RTX")
        self.refresh_button = QPushButton("Обновить")
        self.autostart_button = QPushButton("Запускать с Windows")
        self.autostart_button.setCheckable(True)
        self.diagnostics_button = QPushButton("Диагностика")
        self.diagnostics_button.clicked.connect(self.diagnostics.open_live)

        controls = QHBoxLayout()
        controls.addWidget(self.disable_button)
        controls.addWidget(self.enable_button)
        controls.addWidget(self.refresh_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.details_label)
        layout.addWidget(self.message_label)
        layout.addLayout(controls)
        extras = QHBoxLayout()
        extras.addWidget(self.diagnostics_button)
        extras.addWidget(self.autostart_button)
        layout.addLayout(extras)

        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(self._status_icon(QColor("#6b7280")))
        self.tray.setToolTip("RTX Power Tray")
        self.tray.setContextMenu(self._create_tray_menu())
        self.tray.activated.connect(self._handle_tray_activation)
        self.tray.show()
        promote_tray_icon()
        QTimer.singleShot(1500, promote_tray_icon)

        self.disable_button.clicked.connect(lambda: self._run_action(False))
        self.enable_button.clicked.connect(lambda: self._run_action(True))
        self.refresh_button.clicked.connect(lambda: self._set_message(""))
        self.refresh_button.clicked.connect(self.refresh_status)
        self.autostart_button.toggled.connect(self._set_autostart)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(15000)
        self.refresh_timer.timeout.connect(self.refresh_status)
        self.refresh_timer.start()
        self.tray_status_action.setText(self.summary_label.text())
        self._update_controls()
        self._sync_autostart()
        QTimer.singleShot(0, self.refresh_status)

    def _create_tray_menu(self) -> QMenu:
        menu = QMenu(self)
        self.tray_status_action = QAction(self)
        self.tray_status_action.setEnabled(False)
        self.tray_disable_action = QAction("Отключить RTX", self)
        self.tray_enable_action = QAction("Включить RTX", self)
        self.tray_autostart_action = QAction("Запускать с Windows", self)
        self.tray_autostart_action.setCheckable(True)
        self.tray_diagnostics_action = QAction("Диагностика", self)
        self.tray_diagnostics_action.triggered.connect(self.diagnostics.open_live)
        self.mark_action = QAction("Отметить просадку", self)
        self.mark_action.triggered.connect(self.diagnostics.mark)
        show_action = QAction("Показать окно", self)
        quit_action = QAction("Выход", self)

        self.tray_disable_action.triggered.connect(lambda: self._run_action(False))
        self.tray_enable_action.triggered.connect(lambda: self._run_action(True))
        self.tray_autostart_action.toggled.connect(self._set_autostart)
        show_action.triggered.connect(self.show_window)
        quit_action.triggered.connect(QApplication.quit)

        menu.addAction(self.tray_status_action)
        menu.addSeparator()
        menu.addAction(self.tray_disable_action)
        menu.addAction(self.tray_enable_action)
        menu.addSeparator()
        menu.addAction(self.tray_diagnostics_action)
        menu.addAction(self.mark_action)
        menu.addSeparator()
        menu.addAction(self.tray_autostart_action)
        menu.addAction(show_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        return menu

    def _submit(self, task: Callable[[], DeviceStatus], *, switch: bool) -> None:
        def run() -> None:
            try:
                result = task()
            except Exception as error:
                # A failed worker must always release both sets of controls.
                self._completed.emit(switch, None, str(error) or type(error).__name__)
            else:
                self._completed.emit(switch, result, "")

        QThreadPool.globalInstance().start(run)

    @Slot()
    def refresh_status(self) -> None:
        if self._switching or self._refreshing:
            return
        details = self.isVisible() and not self.isMinimized()
        self._refreshing = True
        self._submit(lambda: self.controller.status(details=details), switch=False)

    def _run_action(self, enabled: bool) -> None:
        if self._switching:
            return
        self._switching = True
        self._discard_refresh = self._refreshing
        self._update_controls()
        self._set_message("")
        progress = "Включаю RTX…" if enabled else "Отключаю RTX…"
        self.summary_label.setText(progress)
        self.tray_status_action.setText(progress)
        self.tray.setToolTip(progress)
        self._submit(self.controller.enable if enabled else self.controller.disable, switch=True)

    @Slot(bool, object, str)
    def _on_completed(self, switch: bool, status: DeviceStatus | None, error: str) -> None:
        if switch:
            self._switching = False
        else:
            self._refreshing = False
            if self._discard_refresh:
                self._discard_refresh = False
                self.refresh_status()
                return

        if status is None:
            if switch:
                self._set_message(error)
                if self.current_status:
                    self._render_status(self.current_status)
                else:
                    self._show_error(error)
                self.show_window()
            else:
                self.current_status = None
                self._show_error(error)
        else:
            self.current_status = status
            self._render_status(status)
            if status.is_enabled and (self._apply_power or switch):
                QThreadPool.globalInstance().start(self._try_power_limit)
            self._apply_power = False
            if switch and self.isVisible():
                self.refresh_status()
        self._update_controls()

    def _try_power_limit(self) -> None:
        try:
            self.controller.ensure_power_limit()
        except (ControllerError, OSError):
            # Optional power tuning must never block or undo a device switch.
            pass

    def _render_status(self, status: DeviceStatus) -> None:
        if status.is_enabled and status.telemetry:
            summary = (
                f"RTX активна · {status.telemetry.pstate} · "
                f"{status.telemetry.power_w:.1f} Вт · {status.telemetry.temperature_c:.0f} °C"
            )
            color = QColor("#d97706")
        elif status.is_enabled:
            summary = "RTX активна"
            color = QColor("#2563eb")
        else:
            summary = "RTX отключена"
            color = QColor("#6b7280")

        details = [f"Драйвер: {status.driver_version or 'не найден'} ({status.driver_inf or '—'})"]
        if status.is_enabled:
            models = str(len(status.loaded_models)) if status.loaded_models is not None else "нет данных"
            details.append(f"Ollama · загружено моделей: {models}")
        if status.telemetry:
            details.append(
                f"GPU: {status.telemetry.utilization_percent:.0f}% · "
                f"VRAM {status.telemetry.memory_mib:.0f} MiB"
            )
        current = status.power_limits.current_w if status.power_limits else None
        maximum = status.power_limits.max_w if status.power_limits else None
        current_text = f"{current:.0f}" if current is not None else "—"
        maximum_text = f"{maximum:.0f}" if maximum is not None else "—"
        details.append(
            f"TGP: {current_text} / {maximum_text} Вт · цель {status.target_power_w} Вт"
        )
        if status.display_active:
            details.append("RTX обслуживает активный дисплей")

        self.summary_label.setText(summary)
        self.details_label.setText("\n".join(details))
        self.tray_status_action.setText(summary)
        self.tray.setIcon(self._status_icon(color))
        self.tray.setToolTip(summary)

    def _update_controls(self) -> None:
        active = self.current_status is not None and self.current_status.is_enabled
        for control in (self.disable_button, self.tray_disable_action):
            control.setEnabled(not self._switching and active)
        for control in (self.enable_button, self.tray_enable_action):
            control.setEnabled(not self._switching and not active)
        self.refresh_button.setEnabled(not self._switching)

    def _sync_autostart(self) -> None:
        autostart = is_startup_enabled()
        for action in (self.autostart_button, self.tray_autostart_action):
            action.blockSignals(True)
            action.setChecked(autostart)
            action.blockSignals(False)

    def _set_message(self, message: str) -> None:
        self.message_label.setText(message)
        self.message_label.setVisible(bool(message))

    def _set_autostart(self, enabled: bool) -> None:
        try:
            set_startup_enabled(enabled)
        except OSError as error:
            self._set_message(f"Не удалось изменить автозапуск: {error}")
            self.show_window()
        self._sync_autostart()

    def _handle_tray_activation(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in {
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        }:
            self.show_window()

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.refresh_status()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_timer.setInterval(5000)

    def closeEvent(self, event) -> None:
        event.ignore()
        self.hide()
        self.refresh_timer.setInterval(15000)

    def _show_error(self, message: str) -> None:
        self.summary_label.setText("Не удалось получить статус RTX")
        self.details_label.setText(message)
        icon = self._status_icon(QColor("#b91c1c"))
        self.tray.setIcon(icon)
        self.tray_status_action.setText(self.summary_label.text())
        self.tray.setToolTip(message[:120])

    @staticmethod
    def _status_icon(color: QColor) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(4, 4, 24, 24)
        painter.end()
        return QIcon(pixmap)
