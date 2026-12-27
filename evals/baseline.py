"""The baseline: the same checklist for every ticket, no reading of the ticket text.

This is what a careful but hurried analyst could script: run every known check for the factory
picked on the form, over the two weeks before the ticket, and report the most recent hit.
"""

import time
from datetime import date, datetime, timedelta

from linewatch import catalogue
from linewatch.agent.report import Evidence, Report, RootCause
from linewatch.agent.runner import Investigation, Step
from linewatch.catalogue import CAUSES
from linewatch.checks import Finding, Scope, affected_sql, find_sql, to_findings
from linewatch.mcp_server import tools


def investigate(ticket_id: str) -> Investigation:
    started = time.monotonic()
    result = Investigation(ticket_id, "baseline", "checklist")

    def sql(query: str, purpose: str, max_rows: int = 100) -> list[dict[str, object]]:
        answer = tools.run_sql(query, max_rows)
        result.steps.append(
            Step(len(result.steps) + 1, "run_sql", {"query": query}, purpose, answer["row_count"],
                 answer["plan_cost"])
        )  # fmt: skip
        return list(answer["rows"])

    ticket = tools.get_ticket(ticket_id)["ticket"]
    created: date = datetime.fromisoformat(ticket["created_at"]).date()
    scope = Scope(ticket["factory_id"], date_from=created - timedelta(days=14), date_to=created)
    findings: list[Finding] = []
    for kind in CAUSES:
        findings += to_findings(kind, sql(find_sql(kind, scope), kind))

    if findings:
        best = max(findings, key=lambda f: f.date_to)
        query = affected_sql(best)
        serials = {str(r["serial"]) for r in sql(query, "affected units", 5000)}
        result.affected = [serials]
        cause = CAUSES[best.kind]
        causes = [
            RootCause(
                kind=best.kind,  # type: ignore[arg-type]
                line_id=best.line_id, station_id=best.station_id, date_from=best.date_from,
                date_to=best.date_to, affected_units_sql=query,
            )
        ]  # fmt: skip
        fix, owner, reason = cause.fix, cause.owner, ""
    else:
        causes, fix, owner = [], "Nothing to fix.", "not_a_real_problem"
        reason = "No check found anything."
    result.report = Report(
        root_causes=causes, not_a_problem_reason=reason, confidence=0.7, fix=fix, owner=owner,
        evidence=[Evidence(step=len(result.steps), finding="checklist result")],
        partner_note="(the baseline writes no notes)", engineer_note="",
        fix_changes_data=False,
    )  # fmt: skip
    result.handoff_reasons = catalogue.needs_human([c.kind for c in causes])
    result.seconds = time.monotonic() - started
    return result
