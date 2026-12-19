from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .chart import AMBER, BLUE, GREEN, MUTED, PURPLE, RED, Timeline, clock, event_color, metric
from .diagnostics import GRAPH_SECONDS, RETENTION, Event, Point, nearest, status_text
from .history import History
from .recorder import Batch, Recorder

STYLE = """
QWidget {font-family: "Segoe UI"; font-size: 13px; color: #edf4ff;}
QWidget#dashboard {background: #0d1521;}
QFrame#panel {background: #151f30; border: 1px solid #27364b; border-radius: 12px;}
QLabel {background: transparent; border: none;}
QLabel#heading {font-size: 22px; font-weight: 650;}
QLabel#section {font-size: 15px; font-weight: 600;}
QLabel#muted {color: #a1b3c8; font-size: 12px;}
QPushButton {background: #21314a; border: 1px solid #324763; border-radius: 7px;
             font-size: 13px; padding: 6px 12px; font-weight: 500;}
QPushButton:hover {background: #2a4262;}
QPushButton:pressed {background: #324f70;}
QPushButton:checked, QPushButton#mark {background: #85c4ff; border-color: #85c4ff; color: #0b2038;}
QPushButton#mark:hover {background: #abd7ff;}
QPushButton:disabled {color: #8191a7;}
QTableWidget {background: #151f30; border: none; outline: none; selection-background-color: #263c58;}
QTableWidget::item {padding: 4px; border-bottom: 1px solid #243247;}
QHeaderView::section {background: #151f30; color: #94a9c4; font-size: 12px; padding: 5px 4px;
                      border: none; border-bottom: 1px solid #32445e;}
QScrollBar:vertical {border: none; background: #151f30; width: 10px;}
QScrollBar::handle:vertical {background: #40536e; min-height: 22px; border-radius: 5px;}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height: 0;}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {background: #151f30;}
QToolTip {background: #203046; border: 1px solid #4a617f; color: #ffffff; padding: 5px;}
"""


def label(text: str, style="muted"):
    widget = QLabel(text)
    widget.setObjectName(style)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


class Meter(QFrame):
    def __init__(self, title: str, color: str, tip: str):
        super().__init__()
        self.setObjectName("panel")
        self.setToolTip(tip)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(2)
        self.title = label(title)
        self.value = label("—", "value")
        self.value.setStyleSheet(f"font-size: 23px; color: {color}; font-weight: 600;")
        layout.addWidget(self.title)
        layout.addWidget(self.value)


class Dashboard(QWidget):
    _archive = Signal(float, object, str)

    def __init__(self, recorder: Recorder):
        super().__init__()
        self.recorder = recorder
        self.setWindowTitle("RTX Power Tray · Диагностика")
        self.setObjectName("dashboard")
        self.setStyleSheet(STYLE)
        self.resize(914, 746)
        self.setMinimumSize(766, 626)
        self.points: list[Point] = []
        self.events: list[Event] = []
        self.warning = ""
        self.span = GRAPH_SECONDS
        self._dirty = True
        self._focus = None
        self._pinned_points = []
        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._status)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 12)
        root.setSpacing(11)
        header = QHBoxLayout()
        header.addWidget(label("Производительность", "heading"))
        self.updated = label("Идёт сбор данных")
        header.addWidget(self.updated)
        header.addStretch()
        self.supply = label("Питание · —", "power")
        self.supply.setToolTip("Показания батареи Windows. Плюс означает заряд, минус — разряд.")
        header.addWidget(self.supply)
        root.addLayout(header)

        meters = QHBoxLayout()
        self.freq = Meter("Частота CPU", BLUE, "Фактическая частота процессора по измерениям Windows.")
        self.load = Meter("Загрузка CPU", GREEN, "Средняя загрузка всех логических процессоров.")
        self.temp = Meter("Температура THM0", AMBER,
                          "CPU Package доступна при работающих датчиках HWiNFO64 с включённой "
                          "поддержкой общей памяти. THM0 — отдельная системная термозона.")
        self.limit = Meter("Лимит Windows", PURPLE,
                           "Гарантированный уровень производительности в процентах от номинальной. "
                           "Постоянное значение ниже 100% само по себе не доказывает троттлинг.")
        for m in (self.freq, self.load, self.temp, self.limit):
            meters.addWidget(m, 1)
        root.addLayout(meters)
        self.notice = label("")
        self.notice.setWordWrap(True)
        root.addWidget(self.notice)

        box = QFrame()
        box.setObjectName("panel")
        graph = QVBoxLayout(box)
        graph.setContentsMargins(14, 9, 14, 6)
        graph.setSpacing(4)
        tools = QHBoxLayout()
        self.chart_title = label("Последние 30 минут", "section")
        tools.addWidget(self.chart_title)
        tools.addStretch()
        self.period_buttons = {}
        for seconds in (60, 300, GRAPH_SECONDS):
            button = QPushButton(f"{seconds // 60} мин")
            button.setCheckable(True)
            button.setChecked(seconds == self.span)
            button.clicked.connect(lambda checked, s=seconds: self.live(s))
            self.period_buttons[seconds] = button
            tools.addWidget(button)
        graph.addLayout(tools)
        self.chart = Timeline()
        graph.addWidget(self.chart, 1)
        root.addWidget(box, 3)

        actions = QHBoxLayout()
        actions.addWidget(label("События за сутки", "section"))
        self.summary = label("")
        actions.addWidget(self.summary)
        actions.addStretch()
        self.mark_button = QPushButton("Отметить просадку")
        self.mark_button.setObjectName("mark")
        self.mark_button.setToolTip("Сохранить текущее время в журнале для сравнения с замерами.")
        self.mark_button.clicked.connect(self.mark)
        actions.addWidget(self.mark_button)
        self.export_button = QPushButton("Сохранить CSV")
        self.export_button.setToolTip("Все замеры и события за последние 24 часа.")
        self.export_button.clicked.connect(self._export)
        actions.addWidget(self.export_button)
        root.addLayout(actions)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Время", "Событие", "Ближайший замер"])
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 135)
        self.table.setColumnWidth(2, 235)
        self.table.setMinimumHeight(92)
        self.table.cellClicked.connect(self.show_event)
        self.table.cellActivated.connect(self.show_event)
        root.addWidget(self.table, 2)
        self.footer = label("Выберите событие для просмотра двух минут вокруг него. Замеры остаются на ноутбуке.")
        root.addWidget(self.footer)
        recorder.batch.connect(self.receive)
        recorder.exported.connect(self._exported)
        recorder.failed.connect(self._failed)
        self._archive.connect(self._loaded)

    def open_live(self):
        self.live(self.span)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event):
        super().showEvent(event)
        self._refresh()

    @Slot(object)
    def receive(self, frame: Batch):
        if frame.initial:
            self.points.clear()
            self.events.clear()
        self.warning = frame.warning
        self.points.extend(frame.points)
        if not self.points:
            return
        now = self.points[-1].at
        while self.points and self.points[0].at < now - GRAPH_SECONDS:
            self.points.pop(0)
        if frame.initial or frame.events:
            self.events.extend(frame.events)
            self.events.sort(key=lambda e: e.at)
            self._dirty = True
        while self.events and self.events[0].at < now - RETENTION:
            self.events.pop(0)
            self._dirty = True
        if self._focus and self._focus - 60 <= now <= self._focus + 60:
            self._pinned_points.extend(frame.points)
        if self.isVisible() and not self.isMinimized():
            self._refresh()

    def _refresh(self):
        if not self.points:
            return
        p = self.points[-1]
        self.freq.value.setText(metric(p.mhz / 1000 if p.mhz is not None else None, " ГГц", 2))
        self.load.value.setText(metric(p.load, "%"))
        self.temp.title.setText("CPU Package" if p.cpu_c is not None else "Температура THM0")
        self.temp.value.setText(metric(p.cpu_c if p.cpu_c is not None else p.zone_c, " °C"))
        self.limit.value.setText(metric(p.limit, "%"))
        self.updated.setText("  ·  " + clock(p.at))
        source = "Сеть" if p.ac else "Батарея" if p.ac is False else "Питание неизвестно"
        supply = [source, metric(p.battery, "%")]
        if p.battery_w:
            supply.append(("+" if p.battery_w > 0 else "") + metric(p.battery_w, " Вт", 1))
        self.supply.setText("   ·   ".join(supply))
        color = GREEN if p.ac else AMBER
        self.supply.setStyleSheet(f"color: {color}; font-size: 14px; font-weight: 600;")
        if not self._note_timer.isActive():
            self._status()
        if self._focus is None:
            self.chart.set_data(self.points, self.events, p.at, self.span)
        else:
            self.chart.set_data(self._pinned_points, self.events, self._focus + 60, 120, self._focus)
        if self._dirty:
            self._rows()

    def _status(self):
        if self.points:
            p = self.points[-1]
            note = self.warning or status_text(p)
            self.notice.setText(note)
            warn = self.warning or p.thermal or p.power or (p.passive is not None and p.passive < 100)
            self.notice.setStyleSheet(f"color: {AMBER if warn else MUTED};")

    def _flash(self, message):
        self.notice.setText(message)
        self.notice.setStyleSheet(f"color: {BLUE};")
        self._note_timer.start(5000)

    @Slot(str)
    def _failed(self, message):
        self.warning = message
        self._note_timer.stop()
        self.notice.setText(message)
        self.mark_button.setEnabled(False)
        self.export_button.setEnabled(False)
        self.updated.setText("Сбор приостановлен")

    def _rows(self):
        self._dirty = False
        losses = sum(e.code == "unplug" for e in self.events)
        self.summary.setText(f"  ·  переходов на батарею: {losses}")
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(min(len(self.events), 300))
        for row, e in enumerate(reversed(self.events[-300:])):
            dt = datetime.fromtimestamp(e.at)
            stamp = dt.strftime("%d.%m   %H:%M:%S")
            match = nearest(self.points, e.at)
            detail = "Открыть период"
            if match:
                detail = "   ·   ".join((metric(match.mhz, " МГц"), metric(match.load, "%"),
                                        metric(match.battery, "% заряда")))
            for i, value in enumerate((stamp, e.label, detail)):
                item = QTableWidgetItem(value)
                item.setForeground(QColor((MUTED, event_color(e.code), MUTED)[i]))
                item.setToolTip(f"{dt.strftime('%d.%m.%Y %H:%M:%S.%f')[:-3]}  ·  {e.label}")
                item.setData(Qt.ItemDataRole.UserRole, e.at)
                self.table.setItem(row, i, item)
            if self._focus == e.at:
                self.table.selectRow(row)
        self.table.setUpdatesEnabled(True)
        if not self.events:
            self.footer.setText("За сутки событий не было. Для ручной записи нажмите «Отметить просадку».")
        elif not self._focus:
            count = "Последние 300 событий. " if len(self.events) > 300 else ""
            self.footer.setText(count + "Выберите событие, чтобы посмотреть минуту до и после. Все данные хранятся локально.")

    def live(self, seconds):
        self._focus = None
        self._pinned_points = []
        self.span = seconds
        self.table.clearSelection()
        self._dirty = True
        self.chart_title.setText("Последняя минута" if seconds == 60 else f"Последние {seconds // 60} минут")
        for s, button in self.period_buttons.items():
            button.setChecked(s == seconds)
        self._refresh()

    @Slot(int, int)
    def show_event(self, row, _column):
        item = self.table.item(row, 0)
        if not item:
            return
        t = item.data(Qt.ItemDataRole.UserRole)
        self._focus = t
        self.chart_title.setText("Событие " + clock(t) + "   ·   ± 1 мин")
        self.footer.setText("Для возврата к текущим показаниям выберите 1, 5 или 30 минут.")
        for button in self.period_buttons.values():
            button.setChecked(False)
        self._pinned_points = [p for p in self.points if abs(p.at - t) <= 60]
        self._refresh()
        if self.points and t - 60 < self.points[0].at and self.recorder.path.is_file():
            path = self.recorder.path

            def fetch():
                try:
                    with History(path, readonly=True) as db:
                        points = db.points(t-60, t+60)
                    self._archive.emit(t, points, "")
                except (OSError, sqlite3.Error) as error:
                    self._archive.emit(t, [], str(error))
            QThreadPool.globalInstance().start(fetch)

    @Slot(float, object, str)
    def _loaded(self, t, points, error):
        if self._focus != t:
            return
        if error:
            self._flash("Ошибка чтения архива · " + error)
            return
        self._pinned_points = sorted(set(points + self._pinned_points), key=lambda p: p.at)
        self._refresh()

    @Slot()
    def mark(self):
        self.recorder.mark()
        self._flash("Метка добавлена · " + clock(time.time()))

    @Slot()
    def _export(self):
        name = datetime.now().strftime("RTX-%Y-%m-%d-%H%M%S.csv")
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить замеры за сутки", name, "CSV (*.csv)")
        if path:
            self.export_button.setEnabled(False)
            self._flash("Сохраняю замеры…")
            self.recorder.export(Path(path))

    @Slot(str)
    def _exported(self, message):
        self.export_button.setEnabled(True)
        self._flash(message)
