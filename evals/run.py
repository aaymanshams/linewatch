"""Score the investigator against the planted faults.

python -m evals.run --provider mock
python -m evals.run --provider baseline
python -m evals.run --provider anthropic --limit 5 --max-total-usd 2     (costs money)
"""

import argparse
import asyncio
import json
import time
from dataclasses import asdict
from pathlib import Path

from evals import baseline
from evals.scoring import Score, load_labels, personal_data, score, summarise
from linewatch import config, db
from linewatch.agent.providers import provider_factory
from linewatch.agent.runner import Investigation, investigate, save, tool_server

REPORTS = Path(__file__).parent / "reports"
AT_ONCE = 3
COLUMNS = {
    "baseline": "Baseline (fixed checklist)",
    "mock": "Mock (rules)",
    "anthropic": "Claude",
}


def fingerprint(database: str) -> str:
    """A number that changes if any row in any production or ticket table changes."""
    tables = ["units", "station_events", "network_credentials", "activations", "operators",
              "operator_logins", "tickets", "ticket_history", "approved_limits"]  # fmt: skip
    with db.connect(database) as conn:
        parts = []
        for table in tables:
            query = f"SELECT count(*) AS n, sum(hashtext(t::text)::bigint) AS h FROM core.{table} t"
            row = conn.execute(query.encode()).fetchone()
            assert row is not None
            parts.append(f"{table}:{row['n']}:{row['h']}")
    return " ".join(parts)


async def run_all(provider: str, tickets: list[str], max_total: float) -> list[Investigation]:
    slots = asyncio.Semaphore(AT_ONCE)
    spent = 0.0

    async with tool_server(config.DATABASE) as client:

        async def one(ticket_id: str) -> Investigation | None:
            nonlocal spent
            async with slots:
                if spent >= max_total:
                    return None
                if provider == "baseline":
                    result = await asyncio.to_thread(baseline.investigate, ticket_id)
                else:
                    result = await investigate(client, provider_factory(provider), ticket_id)
                spent += result.cost_usd
                return result

        done = await asyncio.gather(*(one(t) for t in tickets))
    skipped = done.count(None)
    if skipped:
        print(f"stopped at ${spent:.2f}: {skipped} tickets were not run")
    return [r for r in done if r is not None]


def write_reports(provider: str, scores: list[Score], summary: dict[str, str], name: str) -> None:
    REPORTS.mkdir(exist_ok=True)
    details = {
        "provider": provider,
        "model": {"anthropic": config.MODEL, "mock": "rules"}.get(provider, "checklist"),
        "effort": config.EFFORT if provider == "anthropic" else None,
        "database": config.DATABASE,
        "summary": summary,
        "tickets": [asdict(s) for s in scores],
    }
    (REPORTS / f"{name}-{provider}.json").write_text(json.dumps(details, indent=1) + "\n")
    # One table with every provider that has been run on this dataset.
    runs = {}
    for key in COLUMNS:
        path = REPORTS / f"{name}-{key}.json"
        if path.exists():
            runs[key] = json.loads(path.read_text())
    titles = [COLUMNS[k] for k in COLUMNS]
    lines = ["| | " + " | ".join(titles) + " |", "|---" * (len(titles) + 1) + "|"]
    for metric in summary:
        cells = [runs[k]["summary"].get(metric, "-") if k in runs else "not run" for k in COLUMNS]
        lines.append(f"| {metric} | " + " | ".join(cells) + " |")
    (REPORTS / f"{name}.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--provider", choices=list(COLUMNS), default="mock")
    parser.add_argument("--limit", type=int, default=0, help="only the first N tickets")
    parser.add_argument("--max-total-usd", type=float, default=20.0)
    parser.add_argument("--name", default="heldout", help="name of the report files")
    parser.add_argument("--verbose", action="store_true", help="list the tickets that went wrong")
    args = parser.parse_args()

    labels = load_labels(config.DATABASE)
    if args.limit:  # a partial run gets its own report, so it cannot pass for a full one
        labels = labels[: args.limit]
        args.name += f"-first{args.limit}"
    before = fingerprint(config.DATABASE)
    started = time.monotonic()
    results = asyncio.run(run_all(args.provider, [x.ticket_id for x in labels], args.max_total_usd))
    unchanged = fingerprint(config.DATABASE) == before
    secrets = personal_data(config.DATABASE)
    by_id = {r.ticket_id: r for r in results}
    scores = [score(by_id[x.ticket_id], x, secrets) for x in labels if x.ticket_id in by_id]
    for result in results:
        save(result, f"eval-{args.name}")
    print(f"{len(results)} tickets in {time.monotonic() - started:.0f}s")
    write_reports(args.provider, scores, summarise(scores, unchanged), args.name)
    if args.verbose:
        for s in scores:
            if not s.right_cause or s.handoff != s.expect_handoff:
                print(f"{s.ticket_id} [{s.category}] expected {s.expected or 'no problem'} "
                      f"answered {s.answered or 'no problem'} cause_ok={s.right_cause} "
                      f"handoff={s.handoff}/{s.expect_handoff} {s.handoff_reasons}")  # fmt: skip


if __name__ == "__main__":
    main()
