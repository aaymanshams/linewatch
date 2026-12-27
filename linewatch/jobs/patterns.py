"""Finds failure modes that keep coming back, from finished investigations and from the data.

A single ticket is a repair job. Several tickets with the same cause, or the same cause at several
stations, point to something that should be fixed at the source.
"""

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import DictRow

from linewatch import config, db
from linewatch.catalogue import CAUSES
from linewatch.checks import Scope, find_sql, to_findings
from linewatch.generator.world import FACTORIES
from linewatch.mcp_server import tools

NO_FACTORY = "none"  # activations with no factory record cannot be tied to a factory


@dataclass
class Issue:
    kind: str
    factory_id: str
    tickets: set[str] = field(default_factory=set)
    stations: set[str] = field(default_factory=set)
    units: int = 0
    days: list[date] = field(default_factory=list)

    @property
    def summary(self) -> str:
        place = (
            f"in {FACTORIES[self.factory_id].name}"
            if self.factory_id in FACTORIES
            else "with no factory on record"
        )
        count = len(self.tickets)
        tickets = "No ticket yet, but the data shows" if not count else f"{count} tickets trace to"
        if count == 1:
            tickets = "1 ticket traces to"
        stations = f" at {len(self.stations)} stations" if len(self.stations) > 1 else ""
        return (
            f'{tickets} "{CAUSES[self.kind].title.lower()}" {place}{stations}, '
            f"{self.units:,} units, {min(self.days)} to {max(self.days)}."
        )


def latest_reports(conn: psycopg.Connection[DictRow]) -> list[DictRow]:
    """The newest investigation of each ticket."""
    return conn.execute(
        """SELECT DISTINCT ON (ticket_id) ticket_id, report FROM core.investigations
           WHERE provider <> 'baseline' ORDER BY ticket_id, created_at DESC"""
    ).fetchall()


def find_issues(conn: psycopg.Connection[DictRow]) -> list[Issue]:
    issues: dict[tuple[str, str], Issue] = {}
    # 1. What the data shows, whether or not anyone wrote a ticket about it.
    for kind in CAUSES:
        rows = tools.run_sql(find_sql(kind, Scope()))["rows"]
        for f in to_findings(kind, rows):
            factory = f.line_id[:3] if f.line_id else NO_FACTORY
            issue = issues.setdefault((kind, factory), Issue(kind, factory))
            issue.units += f.units
            issue.days += [f.date_from, f.date_to]
            if f.station_id:
                issue.stations.add(f.station_id)
    # 2. Which tickets were traced back to each of them.
    for row in latest_reports(conn):
        for cause in (row["report"]["report"] or {}).get("root_causes", []):
            factory = cause["line_id"][:3] if cause["line_id"] else NO_FACTORY
            if (cause["kind"], factory) in issues:
                issues[cause["kind"], factory].tickets.add(row["ticket_id"])
    recurring = [i for i in issues.values() if len(i.tickets) > 1 or len(i.stations) > 1]
    return sorted(recurring, key=lambda i: (-len(i.tickets), i.kind))


def save_issues(conn: psycopg.Connection[DictRow], issues: list[Issue]) -> None:
    conn.execute("DELETE FROM core.recurring_issues")
    db.copy_rows(
        conn,
        "core.recurring_issues",
        ["kind", "factory_id", "first_day", "last_day", "tickets", "stations", "units",
         "ticket_ids", "summary"],
        [(i.kind, i.factory_id, min(i.days), max(i.days), len(i.tickets), len(i.stations),
          i.units, sorted(i.tickets), i.summary) for i in issues],
    )  # fmt: skip


def draft_articles(
    conn: psycopg.Connection[DictRow], issues: list[Issue], folder: Path
) -> list[Path]:
    """Write one knowledge base draft per failure mode, from the saved investigations."""
    by_kind: dict[str, list[Issue]] = defaultdict(list)
    for issue in issues:
        by_kind[issue.kind].append(issue)
    reports = {r["ticket_id"]: r["report"]["report"] for r in latest_reports(conn)}
    subjects = {
        r["ticket_id"]: r["subject"]
        for r in conn.execute(
            "SELECT ticket_id, core.mask_pii(subject) AS subject FROM core.tickets"
        )
    }
    paths = []
    folder.mkdir(parents=True, exist_ok=True)
    for kind, group in sorted(by_kind.items()):
        cause = CAUSES[kind]
        tickets = sorted({t for i in group for t in i.tickets})
        evidence = next(
            (
                [e["finding"] for e in reports[t]["evidence"]]
                for t in tickets
                if [c["kind"] for c in reports[t]["root_causes"]] == [kind]
            ),
            [],
        )
        lines = [
            f"# {cause.title}",
            "",
            "Draft written by the investigator from its own finished investigations. "
            "A person should review it before it is used.",
            "",
            "## In plain words",
            "",
            cause.plain,
            "",
            "## How it gets reported",
            "",
            *[f"- {t}: {json.dumps(subjects[t])}" for t in tickets],
            "",
            "## Where it was seen",
            "",
            *[f"- {i.summary}" for i in group],
            "",
            "## How to confirm it",
            "",
            f"Affected units are {cause.affected_units}. Find the place first:",
            "",
            "```sql",
            find_sql(kind, Scope(date_from=config.FIRST_DAY, date_to=config.NOW.date())),
            "```",
            "",
            *(["What this showed in one investigation:", "", *[f"- {e}" for e in evidence], ""]
              if evidence else []),
            "## Fix",
            "",
            cause.fix,
            "",
            f"Owner: {cause.owner.replace('_', ' ')}. "
            + ("Needs a person, because stored data changes." if cause.changes_data
               else "No stored data has to change."),
        ]  # fmt: skip
        path = folder / f"{kind.replace('_', '-')}.md"
        path.write_text("\n".join(lines) + "\n")
        paths.append(path)
    return paths


if __name__ == "__main__":
    with db.connect() as connection:
        found = find_issues(connection)
        save_issues(connection, found)
        written = draft_articles(connection, found, config.ROOT / "docs" / "kb")
    for one in found:
        print(one.summary)
    print(f"{len(written)} knowledge base drafts written")
