"""The stream consumer must cope with repeated, late and out-of-order events."""

import random

import pytest

from linewatch import config, db
from linewatch.generator.units import make_line_day
from linewatch.generator.world import LINES
from linewatch.ingest.events import store_batch, to_message
from linewatch.privacy import mask_text, mask_value

SCRATCH = "linewatch_test_ingest"


@pytest.fixture
def empty(database):
    """A database with places but no production, for tests that need to commit."""
    db.recreate(SCRATCH)
    with db.connect(database) as source, db.connect(SCRATCH) as target:
        for table in ("factories", "lines", "stations"):
            rows = source.execute(f"SELECT * FROM core.{table}".encode()).fetchall()
            db.copy_rows(target, f"core.{table}", list(rows[0]), [list(r.values()) for r in rows])
        target.commit()
        yield target
    with db.connect("postgres", autocommit=True) as admin:
        admin.execute(f"DROP DATABASE {SCRATCH} WITH (FORCE)".encode())


@pytest.fixture
def messages():
    ld = make_line_day(random.Random(1), LINES["BRN-L1"], config.FIRST_DAY, 60, 1)
    return [to_message(e) for u in ld.units for e in u.events]


def snapshot(conn):
    conn.execute("SELECT core.refresh_daily_yield()")
    return conn.execute("SELECT * FROM core.daily_yield ORDER BY station_id, event_date").fetchall()


def test_repeated_delivery_changes_nothing(empty, messages):
    assert store_batch(empty, messages) == len(messages)
    before = snapshot(empty)
    assert store_batch(empty, messages) == 0
    assert snapshot(empty) == before


def test_arrival_order_does_not_matter(empty, messages):
    store_batch(empty, messages)
    in_order = snapshot(empty)
    empty.execute("TRUNCATE core.station_events, core.daily_yield, core.yield_refresh_queue")
    random.Random(2).shuffle(messages)
    for start in range(0, len(messages), 50):
        store_batch(empty, messages[start : start + 50])
    assert snapshot(empty) == in_order


def test_late_event_corrects_a_day_that_was_already_calculated(empty, messages):
    late, rest = messages[0], messages[1:]
    store_batch(empty, rest)
    before = {r["station_id"]: r["units_tested"] for r in snapshot(empty)}
    late["received_at"] = late["received_at"].replace("2026-11-16", "2026-11-17")
    store_batch(empty, [late])
    after = {r["station_id"]: r for r in snapshot(empty)}
    station = late["station_id"]
    assert after[station]["units_tested"] == before[station] + 1
    assert after[station]["late_events"] == 1


def test_masking_text():
    assert mask_text("ask jana.novakova@kestrel.example") == "ask [email]"
    assert mask_text("login KE-10037 ok") == "login [employee] ok"
    assert mask_text("C22632000417 lower=15.1") == "C22632000417 lower=15.1"
    nested = {"rows": [{"notes": "a@b.cz"}, 5, None]}
    assert mask_value(nested) == {"rows": [{"notes": "[email]"}, 5, None]}
