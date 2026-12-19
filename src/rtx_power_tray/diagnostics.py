"""Local samples and conservative indicators for the ThinkPad. Times are Unix seconds."""
from __future__ import annotations

from bisect import bisect_left
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

GRAPH_SECONDS = 30 * 60
RETENTION = 24 * 60 * 60


@dataclass(frozen=True, slots=True)
class Point:
    at: float
    mhz: float | None = None
    load: float | None = None
    limit: float | None = None
    flags: int | None = None
    zone_c: float | None = None
    passive: float | None = None
    reasons: int | None = None
    ac: bool | None = None
    battery: float | None = None
    cpu_c: float | None = None
    thermal: bool | None = None
    power: bool | None = None
    battery_w: float | None = None


LABELS = {
    "unplug": "Переход на батарею",
    "plug": "Питание от сети восстановлено",
    "slow": "Частота CPU упала под нагрузкой",
    "limit": "Снизился лимит производительности CPU",
    "zone_limit": "Пассивное ограничение зоны THM0",
    "thermal": "Температурное ограничение CPU",
    "power": "Достигнут лимит мощности CPU",
    "firmware": "Прошивка ограничивала CPU",
    "mark": "Просадка отмечена вручную",
    "drain": "Батарея разряжается при питании от сети",
    "cpu_hot": "CPU Package выше 90 °C не менее 10 с",
    "zone_hot": "Зона THM0 выше 90 °C не менее 10 с",
}


@dataclass(frozen=True, slots=True)
class Event:
    at: float
    code: str
    seconds: float | None = None

    @property
    def label(self) -> str:
        suffix = f" · {self.seconds:g} с" if self.seconds is not None else ""
        return LABELS.get(self.code, self.code) + suffix


def nearest(points: Sequence[Point], at: float, tolerance: float = 2.0) -> Point | None:
    i = bisect_left(points, at, key=lambda p: p.at)
    match = min(points[max(0, i - 1):i + 1], key=lambda p: abs(p.at - at), default=None)
    return match if match and abs(match.at - at) <= tolerance else None


def status_text(p: Point) -> str:
    active = []
    if p.thermal:
        active.append("CPU ограничен по температуре")
    if p.power:
        active.append("CPU достиг лимита мощности")
    if p.passive is not None and p.passive < 100:
        active.append(f"THM0 · пассивный лимит {p.passive:.0f}%")
    if active:
        return "   /   ".join(active)
    if p.cpu_c is None:
        return "THM0 — датчик системы. Для температуры CPU включите Shared Memory Support в HWiNFO."
    if p.thermal is None or p.power is None:
        return "HWiNFO передаёт температуру CPU, но часть данных об ограничениях недоступна"
    return "Сейчас нет сигналов ограничения CPU по температуре или мощности"


class Detector:
    """Flag changes, not the permanently low guaranteed limit or idle CPU clocks."""

    def __init__(self) -> None:
        self.recent: deque[Point] = deque(maxlen=45)
        self.active: set[str] = set()
        self.last: dict[str, float] = {}
        self.ac: bool | None = None
        self.low_since: float | None = None
        self.charge: deque[tuple[float, float]] = deque(maxlen=150)
        self.hot_since: dict[str, float] = {}

    def feed(self, p: Point, *, native_power: bool = False) -> list[Event]:
        events: list[Event] = []
        if self.recent and not 0 < p.at - self.recent[-1].at <= 4:
            self.recent.clear()
            self.low_since = None
            self.active.clear()
            self.ac = None
            self.last.clear()
            self.charge.clear()
            self.hot_since.clear()
        while self.recent and p.at - self.recent[0].at > 30:
            self.recent.popleft()

        if p.ac is not None:
            if not native_power and self.ac is not None and self.ac != p.ac:
                events.append(Event(p.at, "plug" if p.ac else "unplug"))
            self.ac = p.ac

        def edge(code: str, condition: bool, at: float) -> None:
            if not condition:
                self.active.discard(code)
            elif code not in self.active:
                self.active.add(code)
                # Suppress rapid oscillation. Power-source changes are always recorded above.
                if at - self.last.get(code, -100) >= 20:
                    events.append(Event(at, code))
                    self.last[code] = at

        edge("zone_limit", p.passive is not None and p.passive < 100, p.at)
        edge("thermal", bool(p.thermal), p.at)
        edge("power", bool(p.power), p.at)
        # This is a marker for sustained heat, not a hardware throttling threshold.
        for code, value in (("cpu_hot", p.cpu_c),
                            ("zone_hot", p.zone_c if p.cpu_c is None else None)):
            if value is not None and value > 90:
                self.hot_since.setdefault(code, p.at)
            else:
                self.hot_since.pop(code, None)
            since = self.hot_since.get(code, p.at)
            edge(code, p.at - since >= 10, since)
        if not p.ac or p.battery is None:
            self.charge.clear()
        else:
            self.charge.append((p.at, p.battery))
            while self.charge and p.at - self.charge[0][0] > 120:
                self.charge.popleft()
        draining = bool(self.charge and p.at - self.charge[0][0] >= 45
                        and self.charge[0][1] - self.charge[-1][1] >= 1.0)
        edge("drain", draining, p.at)
        peak = max((x.limit for x in self.recent if x.limit is not None), default=0)
        edge("limit", p.limit is not None and peak - p.limit >= 10, p.at)

        # A single low clock while idle is normal. Require load and persistence, except
        # for a severe sub-GHz stall. Compare only against earlier busy samples.
        clocks = [x.mhz for x in self.recent if x.mhz and (x.load or 0) >= 10]
        threshold = max(1600, 0.60 * median(clocks)) if len(clocks) >= 5 else 1600
        low = p.mhz is not None and 0 < p.mhz < threshold and (p.load or 0) >= 10
        if low and self.low_since is None:
            self.low_since = p.at
        elif not low:
            self.low_since = None
        start = self.low_since if self.low_since is not None else p.at
        edge("slow", low and (start < p.at or (p.mhz or 0) < 1000), start)
        self.recent.append(p)
        return events
