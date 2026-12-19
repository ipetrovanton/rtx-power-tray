"""Read-only telemetry. All handles belong to the sampler thread."""
from __future__ import annotations

import ctypes as ct
import math
import struct
import time
from ctypes import wintypes as wt
from datetime import datetime
from xml.etree import ElementTree

from .diagnostics import RETENTION, Event, Point

kernel = ct.WinDLL("kernel32", use_last_error=True)
powrprof = ct.WinDLL("powrprof")
pdh = ct.WinDLL("pdh")
evt = ct.WinDLL("wevtapi", use_last_error=True)
HANDLE = wt.HANDLE
kernel.CloseHandle.argtypes = [HANDLE]
kernel.CreateEventW.restype = HANDLE
kernel.WaitForSingleObject.argtypes = [HANDLE, wt.DWORD]
kernel.OpenFileMappingW.restype = HANDLE
kernel.MapViewOfFile.restype = ct.c_void_p
kernel.MapViewOfFile.argtypes = [HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, ct.c_size_t]
kernel.UnmapViewOfFile.argtypes = [ct.c_void_p]

class _Power(ct.Structure):
    _fields_ = [("ac", wt.BYTE), ("flags", wt.BYTE), ("battery", wt.BYTE), ("saver", wt.BYTE),
                ("remaining", wt.DWORD), ("full", wt.DWORD)]


class _Value(ct.Structure):
    _fields_ = [("status", wt.DWORD), ("number", ct.c_double)]


def zone_temperature(raw: float | None) -> float | None:
    if raw is not None and 2300 <= raw <= 4100:
        return raw / 10 - 273.15
    return None


def parse_battery(raw: bytes) -> tuple[bool, float | None, float | None]:
    online, present, full, current, rate = struct.unpack_from("<BB6xIIi", raw)
    if not present or not (0 <= current <= full and 0 < full < 0xffffffff):
        return bool(online), None, None
    watts = round(rate / 1000, 2) if rate != -1 and abs(rate) < 1000000 else None
    return bool(online), round(100 * current / full, 2), watts


def read_power() -> tuple[bool | None, float | None, float | None]:
    s = _Power()
    available = kernel.GetSystemPowerStatus(ct.byref(s))
    ac = bool(s.ac) if available and s.ac in (0, 1) else None
    battery = float(s.battery) if available and 0 <= s.battery <= 100 else None
    # SYSTEM_BATTERY_STATE gives finer resolution than BatteryLifePercent.
    raw = ct.create_string_buffer(32)
    if not powrprof.CallNtPowerInformation(5, None, 0, raw, len(raw)):
        online, precise, watts = parse_battery(raw.raw)
        return ac if ac is not None else online, precise if precise is not None else battery, watts
    return ac, battery, None


class Counters:
    CPU = r"\Processor Information(_Total)"
    ZONE = r"\Thermal Zone Information(\_TZ.THM0)"

    def __init__(self):
        self.query = HANDLE()
        self.handles = {}
        if pdh.PdhOpenQueryW(None, 0, ct.byref(self.query)):
            return
        for key, path in {
            "mhz": self.CPU + r"\Actual Frequency",
            "load": self.CPU + r"\% Processor Time",
            "limit": self.CPU + r"\% Performance Limit",
            "flags": self.CPU + r"\Performance Limit Flags",
            "zone": self.ZONE + r"\High Precision Temperature",
            "passive": self.ZONE + r"\% Passive Limit",
            "reasons": self.ZONE + r"\Throttle Reasons",
        }.items():
            handle = HANDLE()
            if not pdh.PdhAddEnglishCounterW(self.query, path, 0, ct.byref(handle)):
                self.handles[key] = handle

    def sample(self) -> Point:
        values = {}
        if self.query and not pdh.PdhCollectQueryData(self.query):
            for key, handle in self.handles.items():
                v = _Value()
                # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100. The first rate needs two samples.
                rc = pdh.PdhGetFormattedCounterValue(handle, 0x8200, None, ct.byref(v))
                if not rc and v.status in (0, 1) and math.isfinite(v.number):
                    values[key] = int(v.number) if key in ("flags", "reasons") else round(v.number, 2)
        values["zone_c"] = zone_temperature(values.pop("zone", None))
        if "load" in values:
            values["load"] = max(0, min(100, values["load"]))
        ac, battery, battery_w = read_power()
        now = time.time()
        cpu_c, thermal, power = read_hwinfo(now)
        return Point(now, ac=ac, battery=battery, battery_w=battery_w, cpu_c=cpu_c,
                     thermal=thermal, power=power, **values)

    def close(self):
        if self.query:
            pdh.PdhCloseQuery(self.query)
            self.query = None


# Packed HWiNFO shared-memory v2 header. Never create a section or write to it.
_HEADER = struct.Struct("<IIIqIIIIII")
_EMPTY = None, None, None


def _layout(header, now):
    if len(header) < _HEADER.size:
        return None
    sig, version, _, updated, so, ss, ns, ro, rs, nr = _HEADER.unpack_from(header)
    if sig not in (0x48576953, 0x53695748) or version != 2 or abs(now - updated) > 20:
        return None
    if not (_HEADER.size <= so and 264 <= ss and so + ss * ns <= ro
            and 316 <= rs and ro + rs * nr <= 8 * 1024 * 1024):
        return None
    return so, ss, ns, ro, rs, nr


def parse_hwinfo(data: bytes, now: float):
    layout = _layout(data, now)
    if not layout:
        return _EMPTY
    so, ss, ns, ro, rs, nr = layout
    if len(data) < ro + rs * nr:
        return _EMPTY

    def label(offset):
        return data[offset:offset + 128].split(b"\0", 1)[0].lower()

    cpus = {i for i in range(ns) if label(so + i * ss + 8).startswith(b"cpu")}
    temps, thermal, power = [], [], []
    for i in range(nr):
        pos = ro + i * rs
        kind, group = struct.unpack_from("<II", data, pos)
        if group not in cpus:
            continue
        name = label(pos + 12)
        value, = struct.unpack_from("<d", data, pos + 284)
        if kind == 1 and name == b"cpu package" and -20 <= value <= 125:
            temps.append(value)
        elif value in (0, 1):
            if b"thermal throttling" in name:
                thermal.append(bool(value))
            if b"power limit exceeded" in name:
                power.append(bool(value))
    return (max(temps, default=None), any(thermal) if thermal else None, any(power) if power else None)


def read_hwinfo(now: float):
    mapping = kernel.OpenFileMappingW(4, False, r"Global\HWiNFO_SENS_SM2")
    if not mapping:
        return _EMPTY

    def read(count):
        view = kernel.MapViewOfFile(mapping, 4, 0, 0, count)
        if not view:
            return b""
        try:
            return ct.string_at(view, count)
        finally:
            kernel.UnmapViewOfFile(view)

    try:
        layout = _layout(read(_HEADER.size), now)
        if not layout:
            return _EMPTY
        _, _, _, offset, stride, count = layout
        return parse_hwinfo(read(offset + stride * count), now)
    finally:
        kernel.CloseHandle(mapping)


def parse_event(xml: str) -> Event | None:
    node = ElementTree.fromstring(xml)
    event_id = node.findtext("{*}System/{*}EventID")
    dt = node.find("{*}System/{*}TimeCreated")
    if dt is None or not dt.get("SystemTime"):
        return None
    stamp = datetime.fromisoformat(dt.get("SystemTime")).timestamp()
    values = {d.get("Name"): d.text for d in node.findall("{*}EventData/{*}Data")}
    if event_id == "105":
        state = (values.get("AcOnline") or "").lower()
        if state in ("true", "false", "0", "1"):
            return Event(stamp, "plug" if state in ("true", "1") else "unplug")
    if event_id == "37":
        duration = values.get("CapDurationInSeconds")
        return Event(stamp, "firmware", int(duration) if duration else None)
    return None


evt.EvtSubscribe.restype = HANDLE
evt.EvtSubscribe.argtypes = [HANDLE, HANDLE, wt.LPCWSTR, wt.LPCWSTR, HANDLE, ct.c_void_p,
                             ct.c_void_p, wt.DWORD]
evt.EvtClose.argtypes = [HANDLE]
evt.EvtNext.argtypes = [HANDLE, wt.DWORD, ct.POINTER(HANDLE), wt.DWORD, wt.DWORD, wt.PDWORD]
evt.EvtRender.argtypes = [HANDLE, HANDLE, wt.DWORD, wt.DWORD, ct.c_void_p, wt.PDWORD, wt.PDWORD]


class WindowsEvents:
    """One pull subscription, so even AC transitions shorter than a sample survive."""
    FILTER = (
        f"*[System[TimeCreated[timediff(@SystemTime) <= {RETENTION * 1000}] and "
        "((Provider[@Name='Microsoft-Windows-Kernel-Power'] and EventID=105) or "
        "(Provider[@Name='Microsoft-Windows-Kernel-Processor-Power'] and EventID=37))]]"
    )

    def __init__(self):
        self.signal = kernel.CreateEventW(None, False, False, None)
        self.handle = None
        self.last_firmware = 0
        self.backlog = True
        if self.signal:
            self.handle = evt.EvtSubscribe(None, self.signal, "System", self.FILTER, None, None, None, 2)
        self.buffer = ct.create_unicode_buffer(8192)

    def read(self) -> list[Event]:
        if not self.handle:
            return []
        if not self.backlog and kernel.WaitForSingleObject(self.signal, 0) != 0:
            return []
        self.backlog = True
        result = []
        block = (HANDLE * 32)()
        size, used, count = wt.DWORD(), wt.DWORD(), wt.DWORD()
        # Limit backlog work per tick. EvtNext with a zero timeout never waits.
        for _ in range(16):
            if not self.handle:
                break
            if not evt.EvtNext(self.handle, len(block), block, 0, 0, ct.byref(size)):
                self.backlog = False
                if ct.get_last_error() not in (259, 1460, 4317):  # drained / idle subscription
                    self.close()
                break
            for h in block[:size.value]:
                try:
                    if not evt.EvtRender(None, h, 1, ct.sizeof(self.buffer), self.buffer,
                                         ct.byref(used), ct.byref(count)):
                        continue
                    entry = parse_event(self.buffer.value)
                    if entry and entry.code == "firmware":
                        if abs(entry.at - self.last_firmware) < 2:
                            continue  # Event 37 is typically emitted once per logical CPU.
                        self.last_firmware = entry.at
                    if entry:
                        result.append(entry)
                except (ValueError, ElementTree.ParseError):
                    continue
                finally:
                    evt.EvtClose(h)
        return result

    def close(self):
        if self.handle:
            evt.EvtClose(self.handle)
            self.handle = None
        if self.signal:
            kernel.CloseHandle(HANDLE(self.signal))
            self.signal = None
