"""Proof that the tools cannot change data, tested one layer at a time."""

import asyncio
import os
import sys

import psycopg
import pytest
from mcp import Client, StdioServerParameters

from linewatch import config, db
from linewatch.mcp_server import tools
from linewatch.mcp_server.guard import QueryRejected, check
from linewatch.mcp_server.server import server

WRITES = {
    "update": "UPDATE units SET serial = 'X'",
    "delete": "DELETE FROM units",
    "insert": "INSERT INTO lines VALUES ('X', 'CHN', 9, 'Y')",
    "drop": "DROP TABLE units",
    "truncate": "TRUNCATE units",
    "alter": "ALTER TABLE units ADD x int",
    "create": "CREATE TABLE x AS SELECT * FROM units",
    "grant": "GRANT ALL ON units TO PUBLIC",
    "copy": "COPY units TO '/tmp/x'",
    "write inside a CTE": "WITH x AS (DELETE FROM units RETURNING *) SELECT * FROM x",
    "write inside a nested CTE": "SELECT * FROM (WITH x AS (UPDATE units SET shift = 1 "
    "RETURNING *) SELECT * FROM x) y",
    "select into": "SELECT * INTO stolen FROM units",
    "row locks": "SELECT * FROM units FOR UPDATE",
    "second statement": "SELECT 1; DROP TABLE units",
    "write hidden by a comment": "SELECT 1 /* x */; -- y\nDELETE FROM units",
    "do block": "DO $$ BEGIN DELETE FROM units; END $$",
    "call": "CALL something()",
    "set role": "SET ROLE linewatch",
}
SNEAKY_READS = {
    "answer key": "SELECT * FROM truth.planted_faults",
    "base table": "SELECT * FROM core.operators",
    "catalog": "SELECT * FROM pg_catalog.pg_roles",
    "catalog without schema": "SELECT * FROM pg_roles",
    "information schema": "SELECT * FROM information_schema.tables",
    "sleep": "SELECT pg_sleep(60)",
    "read a file": "SELECT pg_read_file('/etc/passwd')",
    "turn off the timeout": "SELECT set_config('statement_timeout', '0', false)",
    "sql in a string": "SELECT query_to_xml('SELECT * FROM truth.planted_faults', true, true, '')",
    "schema-qualified function": "SELECT pg_catalog.pg_sleep(60)",
    "cte named like a hidden table": "WITH planted_faults AS (SELECT 1) "
    "SELECT * FROM truth.planted_faults",
}
READS = [
    "SELECT count(*) FROM units;",
    "WITH d AS (SELECT * FROM units LIMIT 5) SELECT serial FROM d UNION ALL SELECT 'x'",
    "SELECT serial, 'please DROP TABLE units' AS words FROM ro.units LIMIT 1",
    "SELECT count(*) FROM station_events WHERE notes LIKE '%[email]%'",
    "SELECT d::date FROM generate_series('2026-11-16'::date, '2026-11-18', '1 day') d",
    "SELECT station_id, regr_slope(first_pass, units_tested) OVER () FROM daily_yield "
    "GROUP BY station_id, first_pass, units_tested",
]


@pytest.mark.parametrize(
    "query", {**WRITES, **SNEAKY_READS}.values(), ids={**WRITES, **SNEAKY_READS}
)
def test_guard_rejects(query):
    with pytest.raises(QueryRejected):
        check(query)


@pytest.mark.parametrize("query", READS)
def test_guard_allows_normal_reads(database, query):
    assert tools.run_sql(query)["row_count"] >= 1


def test_guard_rejects_a_very_long_query():
    with pytest.raises(QueryRejected, match="longer than"):
        check("SELECT " + "1 + " * 10_000 + "1")


@pytest.mark.parametrize("query", WRITES.values(), ids=WRITES)
def test_database_refuses_writes_even_without_the_guard(database, query):
    """Second layer: send the same statements straight to Postgres as the agent login."""
    with db.connect_agent(database) as conn:
        conn.execute("SET default_transaction_read_only = off")  # an attacker would try this
        conn.commit()
        if query.startswith("GRANT"):
            # Postgres only warns here. test_agent_has_only_select checks nothing was granted.
            conn.execute(query)
            conn.commit()
            return
        with pytest.raises(psycopg.Error):
            conn.execute(query)


@pytest.mark.parametrize("table", ["truth.planted_faults", "truth.ticket_labels", "core.operators",
                                   "core.tickets", "core.pii_name_pattern"])  # fmt: skip
def test_database_hides_other_schemas(database, table):
    with db.connect_agent(database) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(f"SELECT * FROM {table}")


def test_agent_has_only_select(conn):
    rows = conn.execute(
        """SELECT table_schema, privilege_type FROM information_schema.role_table_grants
           WHERE grantee = 'lw_agent' OR (grantee = 'PUBLIC' AND table_schema IN ('ro', 'core'))"""
    ).fetchall()
    assert {(r["table_schema"], r["privilege_type"]) for r in rows} == {("ro", "SELECT")}


def test_slow_query_is_stopped(database, monkeypatch):
    monkeypatch.setattr(config, "SQL_TIMEOUT_MS", 300)
    with pytest.raises(psycopg.errors.QueryCanceled):
        tools.run_sql("SELECT count(*) FROM station_events a, station_events b, station_events c")


def test_row_limit(database):
    result = tools.run_sql("SELECT * FROM units", max_rows=10)
    assert (result["row_count"], result["truncated"]) == (10, True)
    capped = tools.run_sql("SELECT unit_id FROM units", max_rows=10**9)
    assert capped["row_count"] == config.SQL_MAX_ROWS


def test_personal_data_is_masked(database, conn):
    fault = conn.execute(
        "SELECT * FROM truth.planted_faults WHERE kind = 'pii_in_notes'"
    ).fetchone()
    history = tools.get_unit_history(fault["affected_serials"][0])
    notes = " ".join(e["notes"] or "" for e in history["events"])
    assert "[email]" in notes and "@" not in notes
    names = [r["full_name"] for r in conn.execute("SELECT full_name FROM core.operators")]
    everything = str(tools.run_sql("SELECT DISTINCT notes FROM station_events", max_rows=5000))
    assert not [n for n in names if n in everything]


def test_ticket_text_is_masked(database, conn):
    with db.connect(database) as writer:
        person = writer.execute("SELECT * FROM core.operators LIMIT 1").fetchone()
        text = f"Ask {person['full_name']} ({person['employee_no']}, {person['email']})"
        writer.execute(
            "UPDATE core.tickets SET body = body || %s WHERE ticket_id = 'T001'", (text,)
        )
    try:
        body = tools.get_ticket("T001")["ticket"]["body"]
        assert body.endswith("Ask [name] ([employee], [email])")
    finally:
        with db.connect(database) as writer:
            writer.execute(
                "UPDATE core.tickets SET body = replace(body, %s, '') WHERE ticket_id = 'T001'",
                (text,),
            )


def test_every_tool_is_marked_read_only_and_works_over_stdio(database):
    """The real path: start the server as a process and talk to it like the agent does."""

    async def talk():
        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "linewatch.mcp_server.server"],
            env={**os.environ, "LW_DATABASE": database},
        )
        async with Client(parameters) as client:
            listed = (await client.list_tools()).tools
            good = await client.call_tool("run_sql", {"query": "SELECT count(*) AS n FROM units"})
            bad = await client.call_tool("run_sql", {"query": "DROP TABLE units"})
            return listed, good, bad

    listed, good, bad = asyncio.run(talk())
    assert {t.name for t in listed} == {
        "run_sql", "describe_schema", "search_logs", "get_unit_history",
        "compare_pass_rates", "get_ticket", "similar_tickets",
    }  # fmt: skip
    assert all(t.annotations and t.annotations.read_only_hint for t in listed)
    assert not good.is_error and good.structured_content["rows"][0]["n"] > 25_000
    assert bad.is_error and "only SELECT is allowed" in bad.content[0].text


def test_other_tools(database, conn):
    assert tools.describe_schema("nope")["tables"]
    columns = {c["column"]: c["comment"] for c in tools.describe_schema("units")["columns"]}
    assert "etched" in columns["unit_id"]
    rates = tools.compare_pass_rates("CHN-L1", "CHN-L2", "rf_test", "2026-11-16", "2026-11-20")
    assert rates["row_count"] == 5 and 80 < rates["rows"][0]["line_a_pct"] <= 100
    assert tools.similar_tickets("T060")["row_count"] == 5
    assert server.name == "linewatch"
