"""The SQL checks find exactly the planted places and units, through the read-only tool."""

import pytest

from linewatch.catalogue import CAUSES
from linewatch.checks import Scope, affected_sql, find_sql, to_findings
from linewatch.mcp_server import tools


@pytest.mark.parametrize("kind", CAUSES)
def test_check_finds_the_planted_faults_and_nothing_else(database, conn, kind):
    planted = conn.execute(
        "SELECT * FROM truth.planted_faults WHERE kind = %s ORDER BY station_id", (kind,)
    ).fetchall()
    rows = tools.run_sql(find_sql(kind, Scope()))["rows"]
    found = sorted(to_findings(kind, rows), key=lambda f: f.station_id or "")
    assert [(f.line_id, f.station_id) for f in found] == [
        (p["line_id"], p["station_id"]) for p in planted
    ]
    for finding, fault in zip(found, planted, strict=True):
        slack = 1 if kind in ("rf_drift", "limit_change") else 0
        assert abs((finding.date_from - fault["date_from"]).days) <= slack
        assert abs((finding.date_to - fault["date_to"]).days) <= slack
        serials = {r["serial"] for r in tools.run_sql(affected_sql(finding), max_rows=5000)["rows"]}
        truth = set(fault["affected_serials"])
        overlap = len(serials & truth) / len(serials | truth)
        assert overlap == 1 if slack == 0 else overlap > 0.8


def test_scope_limits_the_search(database, conn):
    fault = conn.execute("SELECT * FROM truth.planted_faults WHERE kind = 'retest_loop'").fetchone()
    other = Scope(line_id="CHN-L1" if fault["line_id"] != "CHN-L1" else "CHN-L2")
    assert tools.run_sql(find_sql("retest_loop", other))["rows"] == []
