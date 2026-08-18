from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from .controller import ControllerError, DeviceStatus, RtxController, SafetyError
from .startup import ensure_startup_default, is_startup_enabled, promote_tray_icon, set_startup_enabled


class MainWindow(QWidget):
    def __init__(self, controller: RtxController) -> None:
        super().__init__()
        ensure_startup_default()
        self.controller = controller
        self.current_status: DeviceStatus | None = None
        self.setWindowTitle("RTX Power Tray")
        self.setMinimumWidth(360)

        self.summary_label = QLabel()
        self.summary_label.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.details_label = QLabel()
        self.details_label.setWordWrap(True)
        self.disable_button = QPushButton("Отключить RTX")
        self.enable_button = QPushButton("Включить RTX")
        self.refresh_button = QPushButton("Обновить")
        self.autostart_button = QPushButton("Запускать с Windows")
        self.autostart_button.setCheckable(True)

        controls = QHBoxLayout()
        controls.addWidget(self.disable_button)
        controls.addWidget(self.enable_button)
        controls.addWidget(self.refresh_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.details_label)
        layout.addLayout(controls)
        layout.addWidget(self.autostart_button)

        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(self._status_icon(QColor("#6b7280")))
        self.tray.setToolTip("RTX Power Tray")
        self.tray.setContextMenu(self._create_tray_menu())
        self.tray.activated.connect(self._handle_tray_activation)
        self.tray.show()
        promote_tray_icon()
        QTimer.singleShot(1500, promote_tray_icon)

        self.disable_button.clicked.connect(lambda: self._run_action(self.controller.disable))
        self.enable_button.clicked.connect(lambda: self._run_action(self.controller.enable))
        self.refresh_button.clicked.connect(self.refresh_status)
        self.autostart_button.toggled.connect(self._set_autostart)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(5000)
        self.refresh_timer.timeout.connect(self.refresh_status)
        self.refresh_timer.start()
        QTimer.singleShot(0, self._finish_startup)

    def _create_tray_menu(self) -> QMenu:
        menu = QMenu(self)
        self.tray_status_action = QAction(self)
        self.tray_status_action.setEnabled(False)
        self.tray_disable_action = QAction("Отключить RTX", self)
        self.tray_enable_action = QAction("Включить RTX", self)
        self.tray_autostart_action = QAction("Запускать с Windows", self)
        self.tray_autostart_action.setCheckable(True)
        show_action = QAction("Показать окно", self)
        quit_action = QAction("Выход", self)

        self.tray_disable_action.triggered.connect(lambda: self._run_action(self.controller.disable))
        self.tray_enable_action.triggered.connect(lambda: self._run_action(self.controller.enable))
        self.tray_autostart_action.toggled.connect(self._set_autostart)
        show_action.triggered.connect(self.show_window)
        quit_action.triggered.connect(QApplication.quit)

        menu.addAction(self.tray_status_action)
        menu.addSeparator()
        menu.addAction(self.tray_disable_action)
        menu.addAction(self.tray_enable_action)
        menu.addSeparator()
        menu.addAction(self.tray_autostart_action)
        menu.addAction(show_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        return menu

    def _finish_startup(self) -> None:
        try:
            self.controller.ensure_power_limit()
        except ControllerError:
            pass
        self.refresh_status()

    def refresh_status(self) -> None:
        try:
            status = self.controller.status()
        except ControllerError as error:
            self._show_error(str(error))
            return
        self.current_status = status
        self._render_status(status)

    def _render_status(self, status: DeviceStatus) -> None:
        if status.is_enabled and status.telemetry:
            summary = (
                f"RTX активна · {status.telemetry.pstate} · "
                f"{status.telemetry.power_w:.1f} Вт · {status.telemetry.temperature_c:.0f} °C"
            )
            color = QColor("#d97706")
        elif status.is_enabled:
            summary = "RTX активна · телеметрия недоступна"
            color = QColor("#2563eb")
        else:
            summary = "RTX отключена"
            color = QColor("#6b7280")

        details = [
            f"Драйвер: {status.driver_version or 'не найден'} ({status.driver_inf or '—'})",
            f"Ollama: {len(status.loaded_models)} загруженных моделей",
        ]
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
        self.disable_button.setEnabled(status.is_enabled)
        self.tray_disable_action.setEnabled(status.is_enabled)
        self.enable_button.setEnabled(not status.is_enabled)
        self.tray_enable_action.setEnabled(not status.is_enabled)

        autostart = is_startup_enabled()
        for action in (self.autostart_button, self.tray_autostart_action):
            action.blockSignals(True)
            action.setChecked(autostart)
            action.blockSignals(False)

    def _run_action(self, action: Callable[[], DeviceStatus]) -> None:
        self.disable_button.setEnabled(False)
        self.enable_button.setEnabled(False)
        try:
            status = action()
        except SafetyError as error:
            QMessageBox.warning(self, "Операция отменена", str(error))
        except ControllerError as error:
            self._show_error(str(error))
        else:
            title = "RTX включена" if status.is_enabled else "RTX отключена"
            self.tray.showMessage(title, "Статус устройства обновлён.", QSystemTrayIcon.MessageIcon.Information, 3000)
        self.refresh_status()

    def _set_autostart(self, enabled: bool) -> None:
        try:
            set_startup_enabled(enabled)
        except OSError as error:
            self._show_error(f"Не удалось изменить автозапуск: {error}")
            self.refresh_status()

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

    def closeEvent(self, event) -> None:
        event.ignore()
        self.hide()

    def _show_error(self, message: str) -> None:
        self.summary_label.setText("Не удалось получить статус RTX")
        self.details_label.setText(message)
        icon = self._status_icon(QColor("#b91c1c"))
        self.tray.setIcon(icon)
        self.tray.setToolTip(message)
        self.tray.show()
        self.tray.showMessage("RTX Power Tray", message, QSystemTrayIcon.MessageIcon.Warning, 5000)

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
