"""Plain-text station logs: one file per station per day, the way a factory PC would write them."""

import random
from datetime import datetime

from linewatch.generator.units import LineDay
from linewatch.generator.world import MEASUREMENTS, STATION_TYPES, approved_limits, local_time

LogLine = tuple[datetime, str, str, str]


def format_line(at: datetime, level: str, component: str, text: str) -> str:
    return f"{at:%Y-%m-%dT%H:%M:%SZ} {level:<5} {component:<9} {text}"


def render(
    rng: random.Random, ld: LineDay, logins: dict[str, list[tuple[datetime, str]]]
) -> dict[str, str]:
    """Return {station_type: file text}. Traces left by faults are already in ld.log_lines."""
    lines: dict[str, list[LogLine]] = {s: [] for s in STATION_TYPES}
    overridden = {s for s, _, _, component, _ in ld.log_lines if component in ("config", "ntp")}
    for station in STATION_TYPES:
        out = lines[station]
        boot = local_time(ld.line, ld.day, 5 * 60 + 45)
        out.append((boot, "INFO", "boot", f"station {ld.line.station(station)} started"))
        if station in MEASUREMENTS and station not in overridden:
            m = MEASUREMENTS[station]
            lower, upper = approved_limits(station, ld.day)
            text = f"limits loaded {m.parameter} lower={lower} upper={upper} source=central"
            out.append((local_time(ld.line, ld.day, 5 * 60 + 50), "INFO", "config", text))
        if station not in overridden:
            offset = rng.randint(-40, 40)
            out.append(
                (local_time(ld.line, ld.day, 366), "INFO", "ntp", f"synced, offset {offset}ms")
            )
        # Everyday noise, so a warning on its own proves nothing.
        if rng.random() < 0.05:
            at = local_time(ld.line, ld.day, rng.uniform(400, 1200))
            out.append((at, "WARN", "net", f"uplink flap {rng.randint(3, 25)}s, no data lost"))
        if rng.random() < 0.04:
            at = local_time(ld.line, ld.day, rng.uniform(400, 1200))
            out.append((at, "WARN", "ntp", "sync retry, recovered on second server"))
        for at, employee_no in logins.get(station, []):
            out.append((at, "INFO", "auth", f"operator login {employee_no}"))
    for station, at, level, component, text in ld.log_lines:
        lines[station].append((at, level, component, text))
    for unit in ld.units:
        for e in unit.events:
            if e.result == "fail":
                value = f"{e.measured_value}{e.unit_of_measure}"
                text = f"{e.serial} attempt={e.attempt} FAIL value={value}"
                lines[e.station_type].append((e.received_at, "INFO", "result", text))
    return {s: "\n".join(format_line(*x) for x in sorted(v)) + "\n" for s, v in lines.items()}
