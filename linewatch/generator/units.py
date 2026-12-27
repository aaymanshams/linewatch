"""Clean production data: one line, one day at a time. Faults are added afterwards."""

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from linewatch.generator.world import (
    MAX_ATTEMPTS,
    MEASUREMENTS,
    STATION_TYPES,
    Line,
    approved_build,
    approved_limits,
    local_time,
)

SHIFT_START, SHIFT_CHANGE, LAST_START = 6 * 60, 14 * 60, 21 * 60  # minutes after midnight
SERIAL_LETTER = {"CHN": "C", "BNH": "N", "BRN": "B"}  # not the first letter: two start with B
BENIGN_NOTES = ["reseated cable", "cleaned probe", "label reprinted", "fixture changed, ok"]


@dataclass
class Event:
    event_id: str
    unit_id: int
    serial: str
    station_id: str
    attempt: int
    event_time: datetime
    received_at: datetime
    result: str
    measured_value: float | None = None
    unit_of_measure: str | None = None
    lower_limit: float | None = None
    upper_limit: float | None = None
    software_build: str | None = None
    notes: str | None = None

    @property
    def station_type(self) -> str:
        return self.station_id.split(":")[1]


@dataclass
class Unit:
    unit_id: int
    serial: str
    model: str
    line_id: str
    assembled_at: datetime
    build_date: date
    shift: int
    credential_kind: str
    credential: str
    events: list[Event] = field(default_factory=list)

    @property
    def packed(self) -> bool:
        return self.events[-1].station_type == "packing"

    def at(self, station_type: str) -> list[Event]:
        return [e for e in self.events if e.station_type == station_type]


@dataclass
class LineDay:
    """Everything one line made in one day. Faults change this object in place."""

    line: Line
    day: date
    units: list[Unit]
    log_lines: list[tuple[str, datetime, str, str, str]] = field(default_factory=list)

    def log(self, station_type: str, at: datetime, level: str, component: str, text: str) -> None:
        self.log_lines.append((station_type, at, level, component, text))


def make_serial(line: Line, day: date, sequence: int) -> str:
    """Factory letter, line, 2-digit year, day of year, sequence. Example: C22632000417."""
    return f"{SERIAL_LETTER[line.factory_id]}{line.line_no}{day:%y%j}{sequence:05d}"


def make_credential(kind: str, unit_id: int) -> str:
    if kind == "wifi_cert":
        return f"WC-{unit_id * 7919 % 10**9:09d}"
    # 02 marks a locally administered address, so these can never match real hardware.
    return "02:4B:" + ":".join(f"{unit_id >> shift & 0xFF:02X}" for shift in (24, 16, 8, 0))


def measure(rng: random.Random, station_type: str, attempt: int) -> float:
    m = MEASUREMENTS[station_type]
    mean = m.mean
    if attempt > 1:
        # A unit that failed once is a weaker unit, so its retest sits nearer the limit.
        nearest = m.upper if station_type == "final_test" else m.lower
        mean = nearest + (0.7 if nearest == m.lower else -0.7) * m.spread
    return round(rng.gauss(mean, m.spread), m.decimals)


def make_unit(
    rng: random.Random, line: Line, day: date, unit_id: int, sequence: int, start: float
) -> Unit:
    kind = "wifi_cert" if line.model == "Slate 11" else "mac"
    unit = Unit(
        unit_id=unit_id,
        serial=make_serial(line, day, sequence),
        model=line.model,
        line_id=line.line_id,
        assembled_at=local_time(line, day, start),
        build_date=day,
        shift=1 if start < SHIFT_CHANGE else 2,
        credential_kind=kind,
        credential=make_credential(kind, unit_id),
    )
    clock = unit.assembled_at
    for step, station_type in enumerate(STATION_TYPES, start=1):
        for attempt in range(1, MAX_ATTEMPTS + 1):
            clock += timedelta(seconds=rng.uniform(180, 420))
            event = Event(
                event_id=f"{unit_id}-{step}-{attempt}",
                unit_id=unit_id,
                serial=unit.serial,
                station_id=line.station(station_type),
                attempt=attempt,
                event_time=clock,
                received_at=clock + timedelta(seconds=rng.uniform(0.5, 5)),
                result="pass",
            )
            if station_type in MEASUREMENTS:
                lower, upper = approved_limits(station_type, day)
                event.measured_value = measure(rng, station_type, attempt)
                event.unit_of_measure = MEASUREMENTS[station_type].unit
                event.lower_limit, event.upper_limit = lower, upper
                event.result = "pass" if lower <= event.measured_value <= upper else "fail"
            elif station_type == "provisioning":
                event.software_build = approved_build(line.model, day)
            if rng.random() < 0.005:
                event.notes = rng.choice(BENIGN_NOTES)
            unit.events.append(event)
            if event.result == "pass":
                break
        else:
            return unit  # failed every attempt: scrapped, so no later stations
    return unit


def make_line_day(
    rng: random.Random,
    line: Line,
    day: date,
    count: int,
    first_unit_id: int,
    stop: tuple[float, float] | None = None,
) -> LineDay:
    """Clean data for one line and day. `stop` is a planned maintenance window in minutes."""
    starts = sorted(rng.uniform(SHIFT_START, LAST_START) for _ in range(count))
    if stop:
        starts = [s for s in starts if not stop[0] <= s < stop[1]]
    units = [
        make_unit(rng, line, day, first_unit_id + n, n + 1, start) for n, start in enumerate(starts)
    ]
    return LineDay(line, day, units)
