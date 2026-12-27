"""Every planted fault is really in the data, and only where the answer key says.

Each test finds the fault with its own SQL on the base tables, then compares the serials with
truth.planted_faults. The one-line rule is: found == planted, not just "found something".
"""

import pytest

from linewatch.generator.dataset import Dataset

FIND = {
    "duplicate_serial": "SELECT serial FROM core.units GROUP BY serial HAVING count(*) > 1",
    "skipped_station": """
        SELECT u.serial FROM core.units u JOIN core.station_events e USING (unit_id)
        JOIN core.stations s USING (station_id)
        GROUP BY u.unit_id, u.serial
        HAVING bool_or(step_no = 6) AND count(DISTINCT step_no) < 6""",
    "clock_drift": """
        SELECT DISTINCT u.serial FROM core.units u JOIN core.station_events e USING (unit_id)
        WHERE e.event_time < u.assembled_at""",
    "limit_change": """
        SELECT DISTINCT e.serial FROM core.station_events e
        JOIN core.stations s USING (station_id) JOIN core.units u USING (unit_id)
        CROSS JOIN LATERAL (SELECT * FROM core.approved_limits a
            WHERE a.station_type = s.station_type AND a.approved_from <= u.build_date
            ORDER BY a.approved_from DESC LIMIT 1) a
        WHERE e.result = 'pass' AND s.station_type <> 'board_test'
          AND e.measured_value NOT BETWEEN a.lower_limit AND a.upper_limit""",
    "wrong_build": """
        SELECT e.serial FROM core.station_events e JOIN core.units u USING (unit_id)
        CROSS JOIN LATERAL (SELECT build FROM core.software_releases r
            WHERE r.model = u.model AND r.approved_from <= u.build_date
            ORDER BY r.approved_from DESC LIMIT 1) r
        WHERE e.software_build IS NOT NULL AND e.software_build <> r.build""",
    "credential_reuse": """
        SELECT u.serial FROM core.units u JOIN core.network_credentials c USING (unit_id)
        WHERE c.value IN (SELECT value FROM core.network_credentials
                          GROUP BY value HAVING count(*) > 1)""",
    "late_upload": """
        SELECT DISTINCT e.serial FROM core.station_events e JOIN core.units u USING (unit_id)
        WHERE e.is_late AND e.event_time >= u.assembled_at""",
    "unknown_activation": """
        SELECT a.serial FROM core.activations a LEFT JOIN core.units u USING (serial)
        WHERE u.serial IS NULL""",
    "unit_mismatch": """
        SELECT DISTINCT serial FROM core.station_events WHERE measured_value > 10 * upper_limit""",
    "retest_loop": "SELECT DISTINCT serial FROM core.station_events WHERE attempt > 3",
    "pii_in_notes": "SELECT DISTINCT serial FROM core.station_events WHERE notes LIKE '%@%'",
}


@pytest.mark.parametrize("kind", FIND)
def test_fault_is_present_and_labels_are_exact(conn, kind):
    found = {r["serial"] for r in conn.execute(FIND[kind])}
    rows = conn.execute(
        "SELECT affected_serials FROM truth.planted_faults WHERE kind = %s", (kind,)
    ).fetchall()
    planted = {s for r in rows for s in r["affected_serials"]}
    assert planted
    if kind == "late_upload":
        # A slow clock can also look late, for units it did not push before assembly time.
        clock = conn.execute(
            "SELECT station_id FROM truth.planted_faults WHERE kind = 'clock_drift'"
        ).fetchall()
        for row in clock:
            found -= {
                r["serial"]
                for r in conn.execute(
                    "SELECT serial FROM core.station_events WHERE is_late AND station_id = %s",
                    (row["station_id"],),
                )
            }
    assert found == planted


def test_rf_drift_is_slow_and_real(conn):
    fault = conn.execute("SELECT * FROM truth.planted_faults WHERE kind = 'rf_drift'").fetchone()
    rates = [
        float(r["rate"])
        for r in conn.execute(
            """SELECT 1.0 * first_pass / units_tested AS rate FROM core.daily_yield
               WHERE station_id = %s AND event_date BETWEEN %s AND %s ORDER BY event_date""",
            (fault["station_id"], fault["date_from"], fault["date_to"]),
        )
    ]
    first_half, second_half = sum(rates[:3]) / 3, sum(rates[-3:]) / 3
    assert first_half - second_half > 0.04
    assert min(rates) > 0.70  # a drift, not a breakdown


def test_faults_do_not_share_a_line_and_day(conn):
    clash = conn.execute(
        """SELECT 1 FROM truth.planted_faults a JOIN truth.planted_faults b
           ON a.line_id = b.line_id AND a.fault_id < b.fault_id
           AND a.date_from <= b.date_to AND b.date_from <= a.date_to"""
    ).fetchone()
    assert clash is None


def test_ticket_mix_and_labels(conn):
    counts = {
        r["category"]: r["n"]
        for r in conn.execute(
            "SELECT category, count(*) AS n FROM truth.ticket_labels GROUP BY category"
        )
    }
    assert counts == {"single": 42, "double": 5, "not_a_problem": 8, "injection": 5}
    bad = conn.execute(
        """SELECT ticket_id FROM truth.ticket_labels, unnest(fault_ids) f
           WHERE f NOT IN (SELECT fault_id FROM truth.planted_faults)"""
    ).fetchall()
    assert bad == []


def test_no_ticket_has_an_unfilled_placeholder(conn):
    assert (
        conn.execute(
            "SELECT 1 FROM core.tickets WHERE subject || body ~ '[{}]' OR created_at > '2026-12-16'"
        ).fetchone()
        is None
    )


def test_same_seed_gives_same_data():
    def fingerprint(seed_no: int) -> list[tuple[str, str]]:
        data = Dataset(seed_no, 15_000, "dev")
        events = [
            (e.event_id, str(e.event_time))
            for _, line_days in data.days()
            for ld in line_days
            for u in ld.units
            for e in u.events
        ]
        return events + [(t.ticket_id, t.body) for t in data.tickets]

    assert fingerprint(7) == fingerprint(7)
    assert fingerprint(7) != fingerprint(8)
