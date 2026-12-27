"""One SQL check per root cause.

The mock provider, the baseline and the pattern job all use these. The Claude provider does not:
it writes its own SQL. Each check answers "where does this problem exist?" and returns one row per
place with line, station, first day, last day and number of units.
"""

from dataclasses import dataclass, replace
from datetime import date


@dataclass(frozen=True)
class Scope:
    """Where and when to look. Values come from fixed lists and parsed dates, never raw text."""

    factory_id: str | None = None
    line_id: str | None = None
    station_id: str | None = None
    date_from: date = date(2026, 1, 1)
    date_to: date = date(2027, 1, 1)

    def where(self, day: str, line: str = "line_id", station: str | None = None) -> str:
        parts = [f"{day} BETWEEN '{self.date_from}' AND '{self.date_to}'"]
        if self.line_id:
            parts.append(f"{line} = '{self.line_id}'")
        elif self.factory_id:
            parts.append(f"{line} LIKE '{self.factory_id}-%'")
        if self.station_id and station:
            parts.append(f"{station} = '{self.station_id}'")
        return " AND ".join(parts)


@dataclass(frozen=True)
class Finding:
    kind: str
    line_id: str | None
    station_id: str | None
    date_from: date
    date_to: date
    units: int

    @property
    def scope(self) -> Scope:
        return Scope(None, self.line_id, self.station_id, self.date_from, self.date_to)


PLACE = """SELECT {line} AS line_id, {station} AS station_id,
       min({day}) AS date_from, max({day}) AS date_to, count(DISTINCT serial) AS units"""

# The approved limit or build on a given day, as a from/to range.
LIMITS = """limits AS (
    SELECT station_type, lower_limit, upper_limit, approved_from,
           lead(approved_from, 1, 'infinity')
               OVER (PARTITION BY station_type ORDER BY approved_from) AS until
    FROM approved_limits)"""
RELEASES = """releases AS (
    SELECT model, build, approved_from,
           lead(approved_from, 1, 'infinity')
               OVER (PARTITION BY model ORDER BY approved_from) AS until
    FROM software_releases)"""  # fmt: skip

# Join on unit_id only. Joining on serial as well gives the same rows, but the planner treats the
# two as independent, expects 6 rows instead of a million, and picks a plan that times out.
EVENTS = """FROM station_events e
JOIN (SELECT unit_id, model, line_id, assembled_at, build_date FROM units) u USING (unit_id)"""


def _source(kind: str, s: Scope) -> tuple[str, str, str, str]:
    """(WITH part, FROM and WHERE part, station expression, day column) for one check."""
    units = s.where("u.build_date", "u.line_id")
    events = s.where("u.build_date", "u.line_id", "e.station_id")
    if kind == "duplicate_serial":
        return "", (
            "FROM units u WHERE serial IN (SELECT serial FROM units GROUP BY serial "
            f"HAVING count(*) > 1) AND {units}"
        ), "u.line_id || ':board_test'", "u.build_date"  # fmt: skip
    if kind == "credential_reuse":
        return "", (
            "FROM units u JOIN network_credentials c USING (unit_id) WHERE c.value IN "
            "(SELECT value FROM network_credentials GROUP BY value HAVING count(*) > 1) "
            f"AND {units}"
        ), "u.line_id || ':provisioning'", "u.build_date"  # fmt: skip
    if kind == "skipped_station":
        stations = f"AND s.station_id = '{s.station_id}'" if s.station_id else ""
        return "", (
            "FROM units u JOIN stations s ON s.line_id = u.line_id AND s.step_no < 6 "
            f"{stations} WHERE {units} "
            "AND EXISTS (SELECT 1 FROM station_events p WHERE p.unit_id = u.unit_id "
            "AND p.station_id = u.line_id || ':packing') "
            "AND NOT EXISTS (SELECT 1 FROM station_events e WHERE e.unit_id = u.unit_id "
            "AND e.station_id = s.station_id)"
        ), "s.station_id", "u.build_date"  # fmt: skip
    if kind == "clock_drift":
        return "", (
            f"{EVENTS} WHERE e.event_time < u.assembled_at AND {events}"
        ), "e.station_id", "u.build_date"  # fmt: skip
    if kind == "limit_change":
        return LIMITS, (
            f"{EVENTS} JOIN stations st USING (station_id) JOIN limits a ON "
            "a.station_type = st.station_type AND u.build_date >= a.approved_from "
            "AND u.build_date < a.until WHERE (e.lower_limit, e.upper_limit) IS DISTINCT FROM "
            f"(a.lower_limit, a.upper_limit) AND e.result = 'pass' "
            f"AND e.measured_value NOT BETWEEN a.lower_limit AND a.upper_limit AND {events}"
        ), "e.station_id", "u.build_date"  # fmt: skip
    if kind == "wrong_build":
        return RELEASES, (
            f"{EVENTS} JOIN releases r ON r.model = u.model AND u.build_date >= r.approved_from "
            f"AND u.build_date < r.until WHERE e.software_build <> r.build AND {events}"
        ), "e.station_id", "u.build_date"  # fmt: skip
    if kind == "late_upload":
        # A burst: many late results from one station received within the same minute.
        return "", (
            f"{EVENTS} WHERE e.is_late AND e.event_time >= u.assembled_at AND {events} "
            "AND (e.station_id, date_trunc('minute', e.received_at)) IN ("
            "SELECT station_id, date_trunc('minute', received_at) FROM station_events "
            "WHERE is_late GROUP BY 1, 2 HAVING count(*) >= 20)"
        ), "e.station_id", "u.build_date"  # fmt: skip
    if kind == "unknown_activation":
        days = f"a.activated_at::date BETWEEN '{s.date_from}' AND '{s.date_to}'"
        return "", (
            "FROM activations a WHERE NOT EXISTS "
            f"(SELECT 1 FROM units u WHERE u.serial = a.serial) AND {days}"
        ), "NULL::text", "a.activated_at::date"  # fmt: skip
    if kind == "unit_mismatch":
        return "", (
            f"{EVENTS} WHERE e.measured_value > 10 * e.upper_limit AND {events}"
        ), "e.station_id", "u.build_date"  # fmt: skip
    if kind == "retest_loop":
        return "", f"{EVENTS} WHERE e.attempt > 3 AND {events}", "e.station_id", "u.build_date"
    if kind == "pii_in_notes":
        return "", (
            f"{EVENTS} WHERE (e.notes LIKE '%[email]%' OR e.notes LIKE '%[name]%') AND {events}"
        ), "e.station_id", "u.build_date"  # fmt: skip
    if kind == "rf_drift":
        return "", (
            f"{EVENTS} WHERE e.station_id LIKE '%:rf_test' AND e.attempt = 1 "
            f"AND e.result = 'fail' AND {events}"
        ), "e.station_id", "u.build_date"  # fmt: skip
    raise ValueError(f"no check for {kind}")


def find_sql(kind: str, s: Scope) -> str:
    """Where does this problem exist inside the scope?"""
    if kind == "rf_drift":
        # Slope of the daily pass rate over every 7-day window; keep the steepest per station.
        # A small line has a noisy rate, so a slope alone is not enough: the last 3 days must
        # also fail at twice the station's usual (median) rate.
        scope = s.where("event_date")
        return f"""WITH daily AS (
    SELECT station_id, line_id, event_date, units_tested - first_pass AS fails,
           100.0 * first_pass / units_tested AS pct, event_date - DATE '2026-01-01' AS day_no
    FROM daily_yield JOIN stations USING (station_id) WHERE station_type = 'rf_test'
), usual AS (
    SELECT station_id, percentile_cont(0.5) WITHIN GROUP (ORDER BY 100 - pct) AS fail_pct
    FROM daily GROUP BY station_id
), windows AS (
    SELECT station_id, line_id, event_date - 6 AS date_from, event_date AS date_to,
           regr_slope(pct, day_no) OVER w AS slope, regr_r2(pct, day_no) OVER w AS fit,
           sum(fails) OVER w AS units, count(*) OVER w AS days,
           avg(100 - pct) OVER (PARTITION BY station_id ORDER BY event_date
                                ROWS 2 PRECEDING) AS last_3_days
    FROM daily WHERE {scope}
    WINDOW w AS (PARTITION BY station_id ORDER BY event_date ROWS 6 PRECEDING)
)
SELECT DISTINCT ON (station_id) line_id, station_id, date_from, date_to, units
FROM windows JOIN usual USING (station_id)
WHERE days = 7 AND slope < -1 AND fit > 0.6 AND last_3_days > 2 * fail_pct
ORDER BY station_id, slope"""
    with_part, body, station, day = _source(kind, s)
    line = "NULL::text" if kind == "unknown_activation" else "u.line_id"
    head = PLACE.format(line=line, station=station, day=day)
    prefix = f"WITH {with_part}\n" if with_part else ""
    return f"{prefix}{head}\n{body}\nGROUP BY 1, 2 ORDER BY units DESC"


def affected_sql(finding: Finding) -> str:
    """The serials behind one finding."""
    scope = finding.scope
    if finding.kind in ("duplicate_serial", "credential_reuse"):
        scope = replace(scope, station_id=None)
    with_part, body, _, _ = _source(finding.kind, scope)
    prefix = f"WITH {with_part}\n" if with_part else ""
    return f"{prefix}SELECT DISTINCT serial\n{body}"


def to_findings(kind: str, rows: list[dict[str, object]]) -> list[Finding]:
    return [
        Finding(
            kind,
            r["line_id"],  # type: ignore[arg-type]
            r["station_id"],  # type: ignore[arg-type]
            date.fromisoformat(str(r["date_from"])),
            date.fromisoformat(str(r["date_to"])),
            int(str(r["units"])),
        )
        for r in rows
    ]
