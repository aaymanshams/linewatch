"""The daily jobs. Run by hand, or once a day by linewatch.jobs.scheduler.

python -m linewatch.jobs.daily                 report personal data in notes
python -m linewatch.jobs.daily --mask-notes    and also mask it in the stored notes
"""

import argparse
from datetime import timedelta

from linewatch import config, db
from linewatch.jobs.patterns import find_issues, save_issues


def run(mask_notes: bool = False) -> dict[str, int]:
    """Every step is one SQL function, so each can also be run and tested on its own."""
    done: dict[str, int] = {}

    def call(name: str, query: str, *params: object) -> None:
        row = conn.execute(query.encode(), params).fetchone()
        assert row is not None
        done[name] = int(row["n"])

    with db.connect() as conn:
        call("station days recalculated", "SELECT core.refresh_daily_yield() AS n")
        call(
            "quality scores updated",
            "SELECT core.refresh_data_quality(%s, %s) AS n",
            config.FIRST_DAY,
            config.FIRST_DAY + timedelta(days=config.DAYS - 1),
        )
        call(
            "operator logins anonymised",
            "SELECT core.anonymise_old_logins(%s, %s) AS n",
            config.LOGIN_RETENTION_DAYS,
            config.NOW,
        )
        call(
            "personal data findings in notes",
            "SELECT core.scan_notes_for_pii(%s, %s) AS n",
            mask_notes,
            config.NOW,
        )
        issues = find_issues(conn)
        save_issues(conn, issues)
        done["recurring issues"] = len(issues)
    return done


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--mask-notes", action="store_true")
    for name, count in run(parser.parse_args().mask_notes).items():
        print(f"{name}: {count}")
