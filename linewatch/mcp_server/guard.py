"""Checks a query before it reaches the database.

This is one of several layers. Even if a query got past this file, the database login has SELECT
on the masked views only, its transactions are read-only, and a timeout stops long queries.
"""

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from linewatch import config

ALLOWED_TABLES = {
    "factories",
    "lines",
    "stations",
    "approved_limits",
    "software_releases",
    "maintenance_windows",
    "units",
    "station_events",
    "network_credentials",
    "activations",
    "daily_yield",
    "data_quality_daily",
    "operator_logins",
    "tickets",
}

# Functions that read files, sleep, change settings, take locks or run SQL held in a string.
BLOCKED_FUNCTION_PREFIXES = ("pg_", "lo_", "dblink", "query_to_", "table_to_", "schema_to_",
                             "database_to_", "cursor_to_", "current_setting", "set_config",
                             "nextval", "setval", "txid_", "mask_pii")  # fmt: skip

FORBIDDEN = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
    exp.TruncateTable, exp.Copy, exp.Command, exp.Set, exp.Into, exp.Lock, exp.Grant,
)  # fmt: skip


class QueryRejected(ValueError):
    """The query is not a plain read. The message says why, so the caller can fix it."""


def check(query: str) -> str:
    """Return the query without a trailing semicolon, or raise QueryRejected."""
    if len(query) > config.SQL_MAX_CHARS:
        raise QueryRejected(f"query is longer than {config.SQL_MAX_CHARS} characters")
    try:
        statements = [s for s in sqlglot.parse(query, dialect="postgres") if s is not None]
    except (SqlglotError, RecursionError) as error:
        first_line = str(error).splitlines()[0]
        raise QueryRejected(f"could not parse the query: {first_line}") from None
    if len(statements) != 1:
        raise QueryRejected("send exactly one statement")
    tree = statements[0]
    if not isinstance(tree, exp.Select | exp.SetOperation):
        raise QueryRejected("only SELECT is allowed")

    # Look at every part of the query, so a write inside a CTE or subquery is found too.
    for node in tree.walk():
        if isinstance(node, FORBIDDEN):
            raise QueryRejected(f"{type(node).__name__.upper()} is not allowed, only SELECT")
        if isinstance(node, exp.Func):
            name = node.name if isinstance(node, exp.Anonymous) else node.sql_name()
            if name.lower().startswith(BLOCKED_FUNCTION_PREFIXES):
                raise QueryRejected(f"function {name.lower()} is not allowed")

    ctes = {cte.alias.lower() for cte in tree.find_all(exp.CTE)}
    for table in tree.find_all(exp.Table):
        if isinstance(table.this, exp.Func):
            continue  # generate_series(...) and similar; functions were checked above
        name, schema = table.name.lower(), table.db.lower()
        if schema in ("", "ro") and (name in ALLOWED_TABLES or (not schema and name in ctes)):
            continue
        raise QueryRejected(
            f"table {table.sql()} is not available; use describe_schema to see tables"
        )
    return query.strip().rstrip(";").rstrip()
