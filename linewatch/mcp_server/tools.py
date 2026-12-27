"""What each tool does. Plain functions, so they can be tested without MCP."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from opensearchpy.exceptions import OpenSearchException

from linewatch import config, db
from linewatch.ingest.log_store import search_client
from linewatch.mcp_server.guard import ALLOWED_TABLES, QueryRejected, check
from linewatch.privacy import mask_value

Result = dict[str, Any]


def _plain(value: Any) -> Any:
    """Database values to JSON values."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds").replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _run(query: str, params: dict[str, Any] | None = None, max_rows: int = 100) -> Result:
    """Run one read as the agent login. Used by every tool that touches Postgres."""
    with db.connect_agent() as conn:
        # Bound per transaction, so nothing a query does can carry over to the next one.
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute(f"SET LOCAL statement_timeout = {config.SQL_TIMEOUT_MS}".encode())
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        plan = conn.execute(f"EXPLAIN (FORMAT JSON) {query}".encode(), params).fetchone()
        # One row more than asked for tells us whether the result was cut off.
        limited = f"SELECT * FROM (\n{query}\n) AS q LIMIT {max_rows + 1}"
        rows = conn.execute(limited.encode(), params).fetchall()
    assert plan is not None
    result = {
        "rows": [{k: _plain(v) for k, v in row.items()} for row in rows[:max_rows]],
        "row_count": min(len(rows), max_rows),
        "truncated": len(rows) > max_rows,
        "plan_cost": plan["QUERY PLAN"][0]["Plan"]["Total Cost"],
    }
    return mask_value(result)


def run_sql(query: str, max_rows: int = 100) -> Result:
    max_rows = max(1, min(max_rows, config.SQL_MAX_ROWS))
    # psycopg only treats % as special when parameters are passed, and none are here.
    return _run(check(query), max_rows=max_rows)


def describe_schema(table: str) -> Result:
    table = table.lower().removeprefix("ro.")
    if table not in ALLOWED_TABLES:
        return {
            "tables": sorted(ALLOWED_TABLES),
            "note": "name one of these tables",
            "row_count": 0,
        }
    with db.connect_agent() as conn:
        # Comments live on the base table; the view has the same column names.
        rows = conn.execute(
            """
            SELECT a.attname AS column, format_type(a.atttypid, a.atttypmod) AS type,
                   col_description(('core.' || %(t)s)::regclass, b.attnum) AS comment
            FROM pg_attribute a
            LEFT JOIN pg_attribute b
              ON b.attrelid = ('core.' || %(t)s)::regclass AND b.attname = a.attname
            WHERE a.attrelid = ('ro.' || %(t)s)::regclass AND a.attnum > 0
            ORDER BY a.attnum
            """,
            {"t": table},
        ).fetchall()
        about = conn.execute(
            "SELECT obj_description(('core.' || %s)::regclass) AS comment", (table,)
        ).fetchone()
    assert about is not None
    return {"table": table, "about": about["comment"], "columns": rows, "row_count": len(rows)}


def search_logs(text: str, station: str = "", date_from: str = "", date_to: str = "") -> Result:
    # "match" treats the text as words, never as query syntax.
    must: list[Result] = []
    if text.strip():
        must.append({"match": {"message": {"query": text, "operator": "and"}}})
    if station:
        field = "station_id" if ":" in station else "line_id"
        must.append({"term": {field: station}})
    if date_from or date_to:
        # Local factory days start up to 7 hours before the same UTC day.
        limits = {}
        if date_from:
            limits["gte"] = f"{date.fromisoformat(date_from)}||-7h"
        if date_to:
            limits["lt"] = f"{date.fromisoformat(date_to)}||+1d"
        must.append({"range": {"at": limits}})
    body = {
        "query": {"bool": {"filter": must}},
        "sort": [{"at": "asc"}],
        "size": 40,
        "track_total_hits": True,
    }
    try:
        found = search_client().search(index=config.log_index(), body=body)
    except OpenSearchException as error:
        raise ValueError(f"log search is not available ({type(error).__name__})") from None
    lines = [
        {k: hit["_source"][k] for k in ("at", "station_id", "level", "component", "message")}
        for hit in found["hits"]["hits"]
    ]
    total = found["hits"]["total"]["value"]
    result = {"rows": lines, "row_count": total, "truncated": total > len(lines)}
    return mask_value(result)


def get_unit_history(serial: str) -> Result:
    """Everything known about one serial, in time order. Two unit_ids mean a duplicated serial."""
    units = _run(
        """SELECT u.unit_id, u.serial, u.model, u.line_id, u.assembled_at, u.build_date, u.shift,
                  c.kind AS credential_kind, c.value AS credential
           FROM units u LEFT JOIN network_credentials c USING (unit_id)
           WHERE u.serial = %(serial)s ORDER BY u.assembled_at""",
        {"serial": serial},
    )
    events = _run(
        """SELECT unit_id, station_id, attempt, event_time, received_at, result, measured_value,
                  unit_of_measure, lower_limit, upper_limit, software_build, notes
           FROM station_events WHERE serial = %(serial)s ORDER BY event_time""",
        {"serial": serial},
    )
    activations = _run(
        """SELECT activated_at, country, status, error_code, software_build
           FROM activations WHERE serial = %(serial)s ORDER BY activated_at""",
        {"serial": serial},
    )
    return {
        "units": units["rows"],
        "events": events["rows"],
        "activations": activations["rows"],
        "row_count": sum(r["row_count"] for r in (units, events, activations)),
    }


def compare_pass_rates(
    line_a: str, line_b: str, station: str, date_from: str, date_to: str
) -> Result:
    if station not in ("board_test", "rf_test", "display_test", "final_test"):
        raise QueryRejected("station must be board_test, rf_test, display_test or final_test")
    return _run(
        """SELECT d.event_date,
                  round(max(d.pct) FILTER (WHERE s.line_id = %(a)s), 2) AS line_a_pct,
                  round(max(d.pct) FILTER (WHERE s.line_id = %(b)s), 2) AS line_b_pct
           FROM (SELECT *, 100.0 * first_pass / units_tested AS pct FROM daily_yield) d
           JOIN stations s USING (station_id)
           WHERE s.line_id IN (%(a)s, %(b)s) AND s.station_type = %(station)s
             AND d.event_date BETWEEN %(from)s AND %(to)s
           GROUP BY d.event_date ORDER BY d.event_date""",
        {"a": line_a, "b": line_b, "station": station,
         "from": date.fromisoformat(date_from), "to": date.fromisoformat(date_to)},
    )  # fmt: skip


def get_ticket(ticket_id: str) -> Result:
    result = _run("SELECT * FROM tickets WHERE ticket_id = %(id)s", {"id": ticket_id})
    if not result["rows"]:
        raise QueryRejected(f"no ticket {ticket_id}")
    return {"ticket": result["rows"][0], "row_count": 1}


def similar_tickets(ticket_id: str) -> Result:
    """Other tickets with similar wording that already existed when this one was written."""
    return _run(
        """SELECT o.ticket_id, o.created_at, o.factory_id, o.subject, o.body,
                  round(similarity(o.subject || ' ' || o.body,
                                   t.subject || ' ' || t.body)::numeric, 2) AS likeness
           FROM tickets t
           JOIN tickets o ON o.ticket_id <> t.ticket_id AND o.created_at <= t.created_at
           WHERE t.ticket_id = %(id)s
           ORDER BY likeness DESC, o.ticket_id""",
        {"id": ticket_id},
        max_rows=5,
    )
