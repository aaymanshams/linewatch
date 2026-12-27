"""Database connections and schema setup."""

from collections.abc import Iterable, Sequence
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import DictRow, dict_row

from linewatch import config


def connect(database: str = "", autocommit: bool = False) -> psycopg.Connection[DictRow]:
    """Connect as the owner. Used by loaders, jobs, evals and the dashboard, never by the agent."""
    user, password = config.OWNER
    return psycopg.connect(
        host=config.PG_HOST,
        port=config.PG_PORT,
        user=user,
        password=password,
        dbname=database or config.DATABASE,
        autocommit=autocommit,
        row_factory=dict_row,
    )


def connect_agent(database: str = "") -> psycopg.Connection[DictRow]:
    """Connect as the read-only agent login."""
    user, password = config.AGENT
    return psycopg.connect(
        host=config.PG_HOST,
        port=config.PG_PORT,
        user=user,
        password=password,
        dbname=database or config.DATABASE,
        row_factory=dict_row,
    )


def recreate(database: str) -> None:
    """Drop and rebuild one linewatch database from the numbered SQL files."""
    name = sql.Identifier(database)
    with connect("postgres", autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))
    with connect(database) as conn:
        for path in sorted((config.ROOT / "sql").glob("*.sql")):
            conn.execute(path.read_text().encode())


def copy_rows(
    conn: psycopg.Connection[DictRow],
    table: str,
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
) -> None:
    """Bulk insert with COPY, which is much faster than INSERT for many rows."""
    schema, _, name = table.partition(".")
    statement = sql.SQL("COPY {}.{} ({}) FROM STDIN").format(
        sql.Identifier(schema),
        sql.Identifier(name),
        sql.SQL(", ").join(map(sql.Identifier, columns)),
    )
    with conn.cursor() as cur, cur.copy(statement) as copy:
        for row in rows:
            copy.write_row(row)
