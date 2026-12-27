"""The ticket lifecycle: which status may follow which, and who changed it."""

from datetime import datetime

from linewatch import config, db

NEXT = {
    "new": {"triaged"},
    "triaged": {"investigating"},
    "investigating": {"waiting", "resolved"},
    "waiting": {"investigating", "resolved"},
    "resolved": {"closed", "investigating"},
    "closed": set(),
}


def move(ticket_id: str, to_status: str, by: str, at: datetime = config.NOW) -> None:
    """Change the status and write the change to the history, in one transaction."""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT status FROM core.tickets WHERE ticket_id = %s FOR UPDATE", (ticket_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"no ticket {ticket_id}")
        if to_status not in NEXT[row["status"]]:
            raise ValueError(f"{ticket_id} cannot go from {row['status']} to {to_status}")
        done = to_status in ("resolved", "closed")
        conn.execute(
            """UPDATE core.tickets SET status = %s, owner = coalesce(owner, %s),
                      resolved_at = CASE WHEN %s THEN coalesce(resolved_at, %s) END
               WHERE ticket_id = %s""",
            (to_status, by, done, at, ticket_id),
        )
        # One second is added when several moves share the same simulated moment.
        conn.execute(
            """INSERT INTO core.ticket_history (ticket_id, changed_at, from_status, to_status,
                                                changed_by)
               VALUES (%s, greatest(%s, (SELECT max(changed_at) + interval '1 second'
                       FROM core.ticket_history WHERE ticket_id = %s)), %s, %s, %s)""",
            (ticket_id, at, ticket_id, row["status"], to_status, by),
        )


def after_investigation(ticket_id: str, handoff: bool) -> str:
    """Move an open ticket on. With a handoff it waits for a person, otherwise it is resolved."""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT status FROM core.tickets WHERE ticket_id = %s", (ticket_id,)
        ).fetchone()
    status = row["status"] if row else ""
    if status in ("resolved", "closed", ""):
        return status  # already finished by a person: do not touch it
    for step in ("triaged", "investigating"):
        if step in NEXT[status]:
            move(ticket_id, step, "investigator")
            status = step
    target = "waiting" if handoff else "resolved"
    if target in NEXT[status]:
        move(ticket_id, target, "investigator")
        status = target
    return status
