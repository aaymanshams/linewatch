"""The station event as it travels through the stream, and how a batch is stored."""

from collections.abc import Iterable
from dataclasses import asdict, fields
from typing import Any

import psycopg
from psycopg.rows import DictRow

from linewatch import db
from linewatch.generator.units import Event

COLUMNS = [f.name for f in fields(Event)]


def to_message(event: Event) -> dict[str, Any]:
    message = asdict(event)
    message["event_time"] = event.event_time.isoformat()
    message["received_at"] = event.received_at.isoformat()
    return message


def store_batch(conn: psycopg.Connection[DictRow], messages: Iterable[dict[str, Any]]) -> int:
    """Write one batch. Safe to repeat, and safe for events that are late or out of order.

    - A repeated event has the same event_id, so ON CONFLICT ignores it.
    - Order does not matter: every query sorts by event_time, nothing depends on arrival order.
    - Each new event puts its station-day on the refresh queue, so a late event also corrects
      the daily totals of the old day it belongs to.
    """
    conn.execute(
        "CREATE TEMP TABLE IF NOT EXISTS incoming (LIKE core.station_events) ON COMMIT DELETE ROWS"
    )
    db.copy_rows(conn, "pg_temp.incoming", COLUMNS, ([m[c] for c in COLUMNS] for m in messages))
    names = ", ".join(COLUMNS)  # fixed list of our own field names, not user input
    result = conn.execute(
        f"""
        WITH added AS (
            INSERT INTO core.station_events ({names})
            SELECT {names} FROM incoming
            ON CONFLICT (event_id) DO NOTHING
            RETURNING station_id, event_time
        ), queued AS (
            INSERT INTO core.yield_refresh_queue
            SELECT DISTINCT a.station_id, (a.event_time AT TIME ZONE f.timezone)::date
            FROM added a
            JOIN core.stations s USING (station_id)
            JOIN core.lines l USING (line_id)
            JOIN core.factories f USING (factory_id)
            ON CONFLICT DO NOTHING
        )
        SELECT count(*) AS n FROM added
        """.encode()
    ).fetchone()
    conn.commit()
    assert result is not None
    return int(result["n"])
