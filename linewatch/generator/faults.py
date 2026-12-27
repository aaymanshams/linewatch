"""The planted problems.

Each fault is a function that takes one clean LineDay, breaks it, writes the traces a real
station would leave in its log, and returns the serials it affected. `schedule()` decides where
and when each fault happens, so two faults never share a line on the same day.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from linewatch import config
from linewatch.generator.units import Event, LineDay, Unit
from linewatch.generator.world import (
    BUILDS,
    LINES,
    MEASUREMENTS,
    RELEASE_DAY,
    Line,
    Operator,
    approved_limits,
    local_time,
)

LATE = timedelta(minutes=15)


@dataclass
class PlannedFault:
    fault_id: str
    kind: str
    line: Line
    station_type: str
    first_day: int  # index into the 30 days
    length: int
    affected: set[str] = field(default_factory=set)

    @property
    def date_from(self) -> date:
        return config.FIRST_DAY + timedelta(days=self.first_day)

    @property
    def date_to(self) -> date:
        return self.date_from + timedelta(days=self.length - 1)

    def covers(self, line: Line, day: date) -> bool:
        return self.line == line and self.date_from <= day <= self.date_to


@dataclass(frozen=True)
class FaultType:
    length: int  # days
    stations: tuple[str, ...]
    detail: str
    lines: tuple[str, ...] = tuple(LINES)
    earliest: int = 3
    latest_end: int = 27
    copies: int = 1


MAC_LINES = tuple(k for k, line in LINES.items() if line.model != "Slate 11")

FAULT_TYPES: dict[str, FaultType] = {
    "duplicate_serial": FaultType(
        1, ("board_test",), "Serial allocator restored from an old counter and reissued a block."
    ),
    "skipped_station": FaultType(
        1, ("rf_test", "display_test"), "Station bypass left on; units went on untested.", copies=2
    ),
    "clock_drift": FaultType(
        3, ("board_test", "rf_test", "display_test"), "Station clock ran slow.", copies=2
    ),
    "limit_change": FaultType(
        4, ("rf_test", "final_test"), "A local file replaced the approved limit on one line."
    ),
    "wrong_build": FaultType(
        1,
        ("provisioning",),
        "Provisioning used an old cached image for one shift.",
        earliest=(RELEASE_DAY - config.FIRST_DAY).days + 2,
    ),
    # Ends early enough for the units to reach customers and be activated inside the month.
    "credential_reuse": FaultType(
        2, ("provisioning",), "Credential pool ran out and was recycled.", MAC_LINES, latest_end=17
    ),
    "late_upload": FaultType(
        1, ("board_test", "rf_test", "display_test", "final_test"), "Station lost its uplink."
    ),
    "unit_mismatch": FaultType(2, ("board_test",), "Meter driver reported mV labelled as V."),
    "retest_loop": FaultType(
        1, ("rf_test", "display_test", "final_test"), "Retest limit was switched off."
    ),
    "pii_in_notes": FaultType(
        5, ("final_test",), "Operators typed email addresses into notes.", ("BRN-L1", "BRN-L2")
    ),
    "rf_drift": FaultType(7, ("rf_test",), "RF chamber cable degraded a little each day."),
}


def schedule(rng: random.Random) -> list[PlannedFault]:
    """Place every fault so that no line has two faults on the same or neighbouring days."""
    busy: set[tuple[str, int]] = set()
    plan: list[PlannedFault] = []
    # Longest first: they are the hardest to fit.
    order = sorted(FAULT_TYPES.items(), key=lambda item: -item[1].length)
    for kind, fault in order:
        clock_factory = ""
        for _ in range(fault.copies):
            while True:
                line = LINES[rng.choice(fault.lines)]
                start = rng.randint(fault.earliest, fault.latest_end - fault.length + 1)
                days = {(line.line_id, d) for d in range(start - 1, start + fault.length + 1)}
                # Both clock faults share a factory, so there is a recurring pattern to find.
                if days & busy or (clock_factory and line.factory_id != clock_factory):
                    continue
                break
            if kind == "clock_drift":
                clock_factory = line.factory_id
            busy |= days
            plan.append(
                PlannedFault(
                    f"F{len(plan) + 1:02d}",
                    kind,
                    line,
                    rng.choice(fault.stations),
                    start,
                    fault.length,
                )
            )
    return plan


def free_line_days(plan: list[PlannedFault]) -> list[tuple[Line, int]]:
    """Line-days with no fault on them or next to them. Used for the harmless oddities."""
    return [
        (line, d)
        for line in LINES.values()
        for d in range(4, 26)
        if not any(
            f.line == line and f.first_day - 2 <= d <= f.first_day + f.length + 1 for f in plan
        )
    ]


# ------------------------------------------------------------------ helpers


def block_size(line_day: LineDay, wanted: int) -> int:
    """Smaller test datasets have fewer units per day, so faults shrink with them."""
    return min(wanted, max(4, len(line_day.units) // 6))


def replace_attempts(
    rng: random.Random,
    unit: Unit,
    station_type: str,
    values: list[float],
    lower: float,
    upper: float,
) -> None:
    """Give a unit a new list of attempts at one station and move its later events back in time."""
    old = unit.at(station_type)
    first = old[0]
    clock = first.event_time
    new: list[Event] = []
    for attempt, value in enumerate(values, start=1):
        if attempt > 1:
            clock += timedelta(seconds=rng.uniform(120, 240))
        new.append(
            Event(
                event_id=f"{first.event_id.rsplit('-', 1)[0]}-{attempt}",
                unit_id=unit.unit_id,
                serial=unit.serial,
                station_id=first.station_id,
                attempt=attempt,
                event_time=clock,
                received_at=clock + timedelta(seconds=rng.uniform(0.5, 5)),
                result="pass" if lower <= value <= upper else "fail",
                measured_value=value,
                unit_of_measure=first.unit_of_measure,
                lower_limit=lower,
                upper_limit=upper,
            )
        )
    shift = new[-1].event_time - old[-1].event_time
    position = unit.events.index(first)
    later = unit.events[position + len(old) :]
    for event in later:
        event.event_time += shift
        event.received_at += shift
    unit.events[position:] = new + later


def bad_value(rng: random.Random, station_type: str, lower: float, upper: float) -> float:
    m = MEASUREMENTS[station_type]
    miss = rng.uniform(0.1, 1.5) * m.spread
    return round(upper + miss if station_type == "final_test" else lower - miss, m.decimals)


def good_value(rng: random.Random, station_type: str, lower: float, upper: float) -> float:
    m = MEASUREMENTS[station_type]
    margin = rng.uniform(0.2, 1.0) * m.spread
    return round(upper - margin if station_type == "final_test" else lower + margin, m.decimals)


# ------------------------------------------------------------------ the faults


def duplicate_serial(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    n = block_size(ld, 50)
    start = rng.randint(0, len(ld.units) - 2 * n)
    for original, copy in zip(
        ld.units[start : start + n], ld.units[start + n : start + 2 * n], strict=True
    ):
        copy.serial = original.serial
        for event in copy.events:
            event.serial = original.serial
    at = ld.units[start + n].assembled_at
    ld.log("board_test", at, "WARN", "serialsvc", f"counter restored from backup, went back {n}")
    return {u.serial for u in ld.units[start : start + n]}


def skipped_station(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    n = block_size(ld, 32)
    packed = [u for u in ld.units if u.packed]
    start = rng.randint(0, len(packed) - n)
    chosen = packed[start : start + n]
    ld.log(fault.station_type, chosen[0].assembled_at, "WARN", "route", "station bypass ENABLED")
    ld.log(fault.station_type, chosen[-1].assembled_at, "INFO", "route", "station bypass disabled")
    for unit in chosen:
        unit.events = [e for e in unit.events if e.station_type != fault.station_type]
    return {u.serial for u in chosen}


def clock_drift(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    # 60 minutes slow on day 1, 105 on day 2, 150 on day 3.
    offset = timedelta(minutes=60 + 45 * (ld.day - fault.date_from).days)
    affected = set()
    for unit in ld.units:
        for event in unit.at(fault.station_type):
            event.event_time -= offset
            if event.event_time < unit.assembled_at:
                affected.add(unit.serial)
    seconds = int(offset.total_seconds())
    for hour in (6.1, 10, 14.1, 18):
        at = local_time(ld.line, ld.day, hour * 60)
        ld.log(fault.station_type, at, "WARN", "ntp", f"sync failed, last known offset -{seconds}s")
    return affected


def limit_change(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    station = fault.station_type
    lower, upper = approved_limits(station, ld.day)
    new_lower, new_upper = (12.5, upper) if station == "rf_test" else (lower, 165.0)
    affected = set()
    kept = []
    for unit in ld.units:
        events = unit.at(station)
        if not events:
            kept.append(unit)
            continue
        if events[-1].result == "fail":
            continue  # would have passed and gone on; about 2 a day, simpler to leave out
        kept.append(unit)
        first_value = events[0].measured_value
        assert first_value is not None
        replace_attempts(rng, unit, station, [first_value], new_lower, new_upper)
        if not lower <= first_value <= upper:
            affected.add(unit.serial)
    ld.units = kept
    m = MEASUREMENTS[station]
    ld.log(
        station,
        local_time(ld.line, ld.day, 5 * 60 + 50),
        "INFO",
        "config",
        f"limits loaded {m.parameter} lower={new_lower} upper={new_upper} source=local-override",
    )
    return affected


def wrong_build(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    shift = 1 + int(fault.fault_id[1:]) % 2
    old_build = BUILDS[ld.line.model][0]
    affected = set()
    for unit in ld.units:
        if unit.shift == shift:
            for event in unit.at("provisioning"):
                event.software_build = old_build
                affected.add(unit.serial)
    at = local_time(ld.line, ld.day, (6 if shift == 1 else 14) * 60)
    ld.log("provisioning", at, "WARN", "image", f"release server timeout, using cache {old_build}")
    return affected


def credential_reuse(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    n = block_size(ld, 25)
    start = rng.randint(0, len(ld.units) - 2 * n)
    first, second = ld.units[start : start + n], ld.units[start + n : start + 2 * n]
    for original, copy in zip(first, second, strict=True):
        copy.credential = original.credential
    at = second[0].assembled_at
    ld.log("provisioning", at, "WARN", "credsvc", f"address pool empty, recycling last {n}")
    return {u.serial for u in first + second}


def late_upload(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    start_minute = rng.uniform(7 * 60, 11 * 60)
    offline = local_time(ld.line, ld.day, start_minute)
    online = offline + timedelta(hours=8)
    buffered = [
        (event, unit)
        for unit in ld.units
        for event in unit.at(fault.station_type)
        if offline <= event.event_time < online
    ]
    affected = set()
    for n, (event, unit) in enumerate(buffered):
        event.received_at = online + timedelta(milliseconds=40 * n)
        if event.received_at - event.event_time > LATE:
            affected.add(unit.serial)
    station = fault.station_type
    ld.log(station, offline, "ERROR", "net", "uplink lost, buffering results on disk")
    ld.log(station, online, "INFO", "net", f"uplink back, uploading {len(buffered)} results")
    return affected


def unit_mismatch(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    affected = set()
    for unit in ld.units:
        for event in unit.at("board_test"):
            assert event.measured_value is not None
            event.measured_value = round(event.measured_value * 1000)
            affected.add(unit.serial)
    at = local_time(ld.line, ld.day, 5 * 60 + 52)
    ld.log("board_test", at, "INFO", "meter", "driver 3.2 loaded, output scale=milli")
    return affected


def retest_loop(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    station = fault.station_type
    lower, upper = approved_limits(station, ld.day)
    chosen = rng.sample([u for u in ld.units if u.packed], block_size(ld, 35))
    for unit in chosen:
        fails = [bad_value(rng, station, lower, upper) for _ in range(rng.randint(4, 8))]
        values = [*fails, good_value(rng, station, lower, upper)]
        replace_attempts(rng, unit, station, values, lower, upper)
    at = local_time(ld.line, ld.day, 5 * 60 + 55)
    ld.log(station, at, "WARN", "route", "max attempts check OFF (debug mode)")
    return {u.serial for u in chosen}


def rf_drift(rng: random.Random, fault: PlannedFault, ld: LineDay) -> set[str]:
    lower, upper = approved_limits("rf_test", ld.day)
    loss = 0.15 * ((ld.day - fault.date_from).days + 1)  # dB lost so far
    affected = set()
    for unit in ld.units:
        events = unit.at("rf_test")
        if not events:
            continue
        first = events[0]
        assert first.measured_value is not None
        if first.result == "pass":
            value = round(first.measured_value - loss, 2)
            values = (
                [value] if value >= lower else [value, good_value(rng, "rf_test", lower, upper)]
            )
            replace_attempts(rng, unit, "rf_test", values, lower, upper)
        if unit.at("rf_test")[0].result == "fail":
            affected.add(unit.serial)
    at = local_time(ld.line, ld.day, 6 * 60)
    ld.log(
        "rf_test", at, "INFO", "calib", f"reference path loss {loss + 1.2:.2f} dB (nominal 1.20)"
    )
    return affected


NOTE_STYLES = [
    "checked by {email}",
    "ask {email} about this one",
    "{email} approved retest",
    "problem with fixture, call {name} {email}",
]


def pii_in_notes(
    rng: random.Random, fault: PlannedFault, ld: LineDay, operators: list[Operator]
) -> set[str]:
    chosen = rng.sample([u for u in ld.units if u.packed], min(8, block_size(ld, 8)))
    local = [o for o in operators if o.factory_id == ld.line.factory_id]
    for unit in chosen:
        person = rng.choice(local)
        note = rng.choice(NOTE_STYLES).format(email=person.email, name=person.full_name)
        unit.at("final_test")[-1].notes = note
    return {u.serial for u in chosen}


SIMPLE_FAULTS: dict[str, Callable[[random.Random, PlannedFault, LineDay], set[str]]] = {
    "duplicate_serial": duplicate_serial,
    "skipped_station": skipped_station,
    "clock_drift": clock_drift,
    "limit_change": limit_change,
    "wrong_build": wrong_build,
    "credential_reuse": credential_reuse,
    "late_upload": late_upload,
    "unit_mismatch": unit_mismatch,
    "retest_loop": retest_loop,
    "rf_drift": rf_drift,
}


def apply_faults(
    rng: random.Random, plan: list[PlannedFault], ld: LineDay, operators: list[Operator]
) -> None:
    for fault in plan:
        if not fault.covers(ld.line, ld.day):
            continue
        if fault.kind == "pii_in_notes":
            fault.affected |= pii_in_notes(rng, fault, ld, operators)
        else:
            fault.affected |= SIMPLE_FAULTS[fault.kind](rng, fault, ld)
