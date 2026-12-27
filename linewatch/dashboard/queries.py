"""All SQL used by the dashboard. Free text is masked before it leaves the database."""

from typing import Any

import pandas as pd

from linewatch import db

OPEN = "status NOT IN ('resolved', 'closed')"

TICKETS = """
    SELECT ticket_id, created_at, coalesce(f.name, 'not given') AS factory, status, priority,
           coalesce(owner, '-') AS owner, core.mask_pii(subject) AS subject
    FROM core.tickets t LEFT JOIN core.factories f USING (factory_id) ORDER BY ticket_id"""

RESOLVE_TIME = """
    SELECT priority, count(*) AS tickets,
           round(avg(extract(epoch FROM resolved_at - created_at)) / 3600, 1)::float AS hours
    FROM core.tickets WHERE resolved_at IS NOT NULL GROUP BY priority ORDER BY priority"""

YIELD_BY_DAY = """
    SELECT s.line_id, d.event_date, sum(d.units_tested)::int AS tested,
           (100.0 * sum(d.first_pass) / sum(d.units_tested))::float AS first_pass_yield
    FROM core.daily_yield d JOIN core.stations s USING (station_id)
    JOIN core.lines l USING (line_id)
    WHERE l.factory_id = %s AND s.station_type = %s GROUP BY 1, 2 ORDER BY 1, 2"""

YIELD_BY_STATION = """
    SELECT s.line_id, s.station_type, sum(d.units_tested)::int AS tested,
           (100.0 * sum(d.first_pass) / sum(d.units_tested))::float AS first_pass_yield
    FROM core.daily_yield d JOIN core.stations s USING (station_id)
    WHERE s.station_type IN ('board_test', 'rf_test', 'display_test', 'final_test')
    GROUP BY 1, 2 ORDER BY 1, 2"""

QUALITY = """
    SELECT q.line_id, q.build_date, q.units, q.score::float, q.completeness::float,
           q.uniqueness::float, q.timeliness::float, q.validity::float
    FROM core.data_quality_daily q JOIN core.lines l USING (line_id)
    WHERE l.factory_id = %s ORDER BY 1, 2"""

ISSUES = """
    SELECT summary, tickets, stations, units, first_day, last_day, ticket_ids
    FROM core.recurring_issues ORDER BY tickets DESC, units DESC"""

TICKET = """
    SELECT ticket_id, created_at, status, priority, owner, reporter_role,
           core.mask_pii(subject) AS subject, core.mask_pii(body) AS body
    FROM core.tickets WHERE ticket_id = %s"""

HISTORY = """
    SELECT changed_at, from_status, to_status, changed_by FROM core.ticket_history
    WHERE ticket_id = %s ORDER BY changed_at"""

INVESTIGATIONS = """
    SELECT * FROM core.investigations WHERE ticket_id = %s AND provider <> 'baseline'
    ORDER BY created_at DESC"""

STEPS = "SELECT * FROM core.investigation_steps WHERE investigation_id = %s ORDER BY step_no"


def rows(query: str, *params: Any) -> list[dict[str, Any]]:
    with db.connect() as conn:
        return conn.execute(query.encode(), params or None).fetchall()


def table(query: str, *params: Any) -> pd.DataFrame:
    return pd.DataFrame(rows(query, *params))
