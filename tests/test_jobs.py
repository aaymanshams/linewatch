"""Retention, the privacy scan, quality scores and pattern detection."""

from datetime import timedelta

import psycopg
import pytest

from linewatch import config
from linewatch.agent.mock import MockProvider
from linewatch.agent.runner import save
from linewatch.jobs.patterns import draft_articles, find_issues, save_issues
from tests.test_agent import run


def one(conn, query, *params):
    return next(iter(conn.execute(query, params or None).fetchone().values()))


# ------------------------------------------------------------ retention
def test_retention_removes_only_old_links_to_people(conn):
    cutoff = config.NOW - timedelta(days=14)
    total = one(conn, "SELECT count(*) FROM core.operator_logins")
    old = one(conn, "SELECT count(*) FROM core.operator_logins WHERE login_at < %s", cutoff)
    assert 0 < old < total

    assert one(conn, "SELECT core.anonymise_old_logins(14, %s)", config.NOW) == old
    assert one(conn, "SELECT count(*) FROM core.operator_logins") == total  # rows are kept
    wrong = one(
        conn,
        "SELECT count(*) FROM core.operator_logins WHERE (login_at < %s) <> (operator_id IS NULL)",
        cutoff,
    )
    assert wrong == 0
    assert one(conn, "SELECT core.anonymise_old_logins(14, %s)", config.NOW) == 0  # second run


def test_retention_refuses_zero_days(conn):
    with pytest.raises(psycopg.errors.RaiseException):
        conn.execute("SELECT core.anonymise_old_logins(0, %s)", (config.NOW,))


# ------------------------------------------------------------ free-text scan
def test_scan_finds_the_planted_notes_and_masks_only_those(conn):
    planted = conn.execute(
        "SELECT * FROM truth.planted_faults WHERE kind = 'pii_in_notes'"
    ).fetchone()
    harmless = one(conn, "SELECT count(*) FROM core.station_events WHERE notes = 'cleaned probe'")
    conn.execute("SELECT core.scan_notes_for_pii(false, %s)", (config.NOW,))
    assert one(conn, "SELECT count(*) FROM core.station_events WHERE notes LIKE '%@%'") > 0

    conn.execute("SELECT core.scan_notes_for_pii(true, %s)", (config.NOW,))
    found = conn.execute(
        """SELECT DISTINCT e.serial, p.data_region, p.masked FROM core.privacy_findings p
           JOIN core.station_events e USING (event_id) WHERE p.finding = 'email'"""
    ).fetchall()
    assert {r["serial"] for r in found} == set(planted["affected_serials"])
    assert {(r["data_region"], r["masked"]) for r in found} == {("EU", True)}
    assert one(conn, "SELECT count(*) FROM core.station_events WHERE notes LIKE '%@%'") == 0
    after = one(conn, "SELECT count(*) FROM core.station_events WHERE notes = 'cleaned probe'")
    assert after == harmless > 0


def test_no_operator_name_survives_masking(conn):
    row = conn.execute(
        """SELECT count(*) AS people,
                  count(*) FILTER (WHERE core.mask_pii('call ' || upper(full_name) || ' at '
                    || email || ' ' || employee_no) = 'call [name] at [email] [employee]') AS ok
           FROM core.operators"""
    ).fetchone()
    assert row["people"] == row["ok"] == 90


def test_brno_people_are_tagged_eu(conn):
    rows = conn.execute("SELECT DISTINCT factory_id, data_region FROM core.operators").fetchall()
    assert {(r["factory_id"], r["data_region"]) for r in rows} == {
        ("BRN", "EU"), ("CHN", "non-EU"), ("BNH", "non-EU"),
    }  # fmt: skip


# ------------------------------------------------------------ quality scores
@pytest.mark.parametrize(
    ("kind", "part"),
    [
        ("skipped_station", "completeness"),
        ("duplicate_serial", "uniqueness"),
        ("credential_reuse", "uniqueness"),
        ("late_upload", "timeliness"),
        ("unit_mismatch", "validity"),
        ("clock_drift", "validity"),
    ],
)
def test_fault_lowers_the_right_score_on_the_right_day(conn, kind, part):
    bad = conn.execute(
        f"""SELECT q.{part} AS value, f.fault_id IS NOT NULL AS planted
            FROM core.data_quality_daily q LEFT JOIN truth.planted_faults f
              ON f.kind = %s AND f.line_id = q.line_id
              AND q.build_date BETWEEN f.date_from AND f.date_to""",
        (kind,),
    ).fetchall()
    assert all(r["value"] < 100 for r in bad if r["planted"])
    others = {"completeness": 0, "uniqueness": 2, "timeliness": 6, "validity": 8}[part]
    assert sum(r["value"] < 100 for r in bad if not r["planted"]) <= others


def test_quality_has_one_row_per_line_and_day(conn):
    assert one(conn, "SELECT count(*) FROM core.data_quality_daily") == 9 * 30


# ------------------------------------------------------------ patterns
def test_patterns_join_tickets_and_data(conn, tmp_path):
    labels = conn.execute(
        """SELECT l.ticket_id FROM truth.ticket_labels l JOIN truth.planted_faults f
             ON l.fault_ids = ARRAY[f.fault_id]
           WHERE f.kind = 'clock_drift' AND l.category = 'single'"""
    ).fetchall()
    numbers = [save(run(MockProvider(), r["ticket_id"]), "test", config.DATABASE) for r in labels]
    try:
        issues = find_issues(conn)
        clock = next(i for i in issues if i.kind == "clock_drift")
        assert len(clock.tickets) == 6 and len(clock.stations) == 2
        assert '6 tickets trace to "station clock is wrong"' in clock.summary
        save_issues(conn, issues)
        assert one(conn, "SELECT count(*) FROM core.recurring_issues") == len(issues)
        paths = draft_articles(conn, issues, tmp_path)
        text = (tmp_path / "clock-drift.md").read_text()
        assert "## Fix" in text and "SELECT" in text and "@" not in text
        assert len(paths) == len({i.kind for i in issues})
    finally:
        conn.rollback()
        conn.execute("DELETE FROM core.investigations WHERE investigation_id = ANY(%s)", (numbers,))
        conn.commit()
