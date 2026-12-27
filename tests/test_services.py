"""The full path: Redpanda to Postgres, log files to MinIO, log lines to OpenSearch."""

import pytest

from linewatch import config, db
from linewatch.ingest.log_store import LogStore
from linewatch.ingest.stream import consume
from linewatch.mcp_server import tools
from linewatch.seed import seed

pytestmark = pytest.mark.services
STACK = "linewatch_test_stack"


@pytest.fixture(scope="module")
def stack():
    seed(STACK, seed_no=42, units=15_000, wording="dev", direct=False)
    yield STACK
    with db.connect("postgres", autocommit=True) as admin:
        admin.execute(f"DROP DATABASE {STACK} WITH (FORCE)".encode())


@pytest.fixture
def fault(stack, monkeypatch):
    monkeypatch.setattr(config, "DATABASE", stack)

    def get(kind):
        with db.connect(stack) as conn:
            return conn.execute(
                "SELECT * FROM truth.planted_faults WHERE kind = %s", (kind,)
            ).fetchone()

    return get


def test_every_unit_arrived_and_reading_again_adds_nothing(stack):
    with db.connect(stack) as conn:
        missing = conn.execute(
            """SELECT count(*) AS n FROM core.units u
               WHERE NOT EXISTS (SELECT 1 FROM core.station_events e WHERE e.unit_id = u.unit_id)"""
        ).fetchone()
    assert missing["n"] == 0
    assert consume(stack, follow=False) == 0


def test_late_burst_is_stored_with_both_times(fault):
    late = fault("late_upload")
    found = tools.run_sql(
        f"""SELECT count(*) AS n, count(DISTINCT date_trunc('minute', received_at)) AS minutes
            FROM station_events WHERE is_late AND station_id = '{late["station_id"]}'"""
    )["rows"][0]
    assert found["n"] >= len(late["affected_serials"]) and found["minutes"] <= 2


def test_log_search_finds_the_trace_of_a_fault(fault):
    late = fault("late_upload")
    day = str(late["date_from"])
    hits = tools.search_logs("uplink lost", late["station_id"], day, day)
    assert hits["row_count"] == 1 and hits["rows"][0]["level"] == "ERROR"
    assert tools.search_logs("uplink lost OR *", late["station_id"], day, day)["row_count"] == 0


def test_raw_file_keeps_employee_number_but_the_index_does_not(fault):
    store = LogStore(STACK)
    key = f"{config.FIRST_DAY}/BRN-L1/rf_test.log"
    raw = store.s3.get_object(Bucket=store.bucket, Key=key)["Body"].read().decode()
    assert "operator login KE-" in raw
    hits = tools.search_logs("operator login", "BRN-L1:rf_test")
    assert hits["row_count"] == 60 and all("[employee]" in r["message"] for r in hits["rows"])
