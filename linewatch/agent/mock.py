"""A free, offline stand-in for the model: fixed rules, no language understanding.

It goes through the same runner, tools, budgets and report checks as Claude. The steps are
written as a generator: each `yield` is one tool call, and the value it returns is the answer.
"""

from collections.abc import Generator
from datetime import date, datetime, timedelta
from typing import Any

from linewatch.agent.provider import ToolAnswer, ToolCall, ToolSpec, Turn
from linewatch.agent.ticket_reader import Reading, read, split_problems
from linewatch.catalogue import CAUSES
from linewatch.checks import Finding, Scope, affected_sql, find_sql, to_findings
from linewatch.generator.world import FACTORIES, LINES

Json = dict[str, Any]
Steps = Generator[tuple[str, Json], Json, Any]

# What each problem leaves in the station log.
LOG_TRACE = {
    "duplicate_serial": "counter restored",
    "skipped_station": "bypass ENABLED",
    "clock_drift": "sync failed",
    "limit_change": "local-override",
    "wrong_build": "using cache",
    "credential_reuse": "recycling",
    "late_upload": "uplink lost buffering",
    "unit_mismatch": "scale milli",
    "retest_loop": "max attempts OFF",
    "rf_drift": "reference path loss",
}
MAX_IDEAS = 3


class MockProvider:
    name = "mock"
    model = "rules"

    async def start(self, first_message: Json, tools: list[ToolSpec]) -> Turn:
        self._count = 0
        self._steps = investigate(first_message["ticket"])
        return self._turn(next(self._steps))

    async def reply(self, answers: list[ToolAnswer]) -> Turn:
        answer = answers[0]
        if answer.is_error and answer.call.name in ("submit_report", "make_plan"):
            return Turn(stopped=f"rules produced an invalid report: {answer.content['error']}")
        return self._turn(self._steps.send(answer.content))

    def _turn(self, call: tuple[str, Json]) -> Turn:
        self._count += 1
        return Turn([ToolCall(f"mock-{self._count}", *call)])


class Notes:
    """Collects what was found, so the report can be written at the end."""

    def __init__(self, ticket_id: str) -> None:
        self.ticket_id = ticket_id
        self.causes: list[Finding] = []
        self.evidence: list[Json] = []
        self.reasons: list[str] = []
        self.confidence: list[float] = []

    def saw(self, answer: Json, finding: str) -> None:
        self.evidence.append({"step": answer["step"], "finding": finding})


def investigate(ticket: Json) -> Steps:
    created = datetime.fromisoformat(ticket["created_at"]).date()
    parts = split_problems(ticket["body"])
    readings = [read(f"{ticket['subject']}. {p}", created, ticket["factory_id"]) for p in parts]
    ideas = [CAUSES[k].title for r in readings for k in r.ranked()[:MAX_IDEAS]]
    yield (
        "make_plan",
        {
            "problem": f"Reported: {ticket['subject'].strip()}",
            "checks": [f"Is this it: {i}?" for i in ideas] or ["Look for a harmless explanation"],
        },
    )
    notes = Notes(ticket["ticket_id"])
    for reading in readings:
        yield from one_problem(reading, notes)
    yield "submit_report", write_report(notes)


def one_problem(r: Reading, notes: Notes) -> Steps:
    history: Json = {}
    if r.serial_end:
        yield from find_by_ending(r)
    if r.serial:
        history = yield from look_at_unit(r, notes)
        if not history:
            return  # already explained: a mistyped serial
    for rank, kind in enumerate(r.ranked()[:MAX_IDEAS]):
        found = yield from try_cause(kind, r, history, notes)
        if found:
            confirmed = yield from confirm_in_logs(found, notes)
            notes.confidence.append(0.95 if confirmed else 0.8 if rank == 0 else 0.65)
            return
    yield from explain(r, history, notes)


def find_by_ending(r: Reading) -> Steps:
    """Only the last 4 digits are known. Prefer a unit whose activation failed."""
    answer = yield (
        "run_sql",
        {
            "query": "SELECT a.serial, a.status, a.error_code FROM activations a "
            f"WHERE right(a.serial, 4) = '{r.serial_end}' AND a.activated_at < "
            f"DATE '{r.created}' + 1 ORDER BY a.status = 'failed' DESC, a.activated_at DESC",
            "purpose": f"Find activated units with a serial ending in {r.serial_end}",
        },
    )
    if answer.get("rows"):
        r.serial = answer["rows"][0]["serial"]


def look_at_unit(r: Reading, notes: Notes) -> Steps:
    """Read one unit's history and add the ideas its record suggests."""
    answer = yield "get_unit_history", {"serial": r.serial, "purpose": "Read the unit's history"}
    if not answer["units"] and "O" in str(r.serial):
        fixed = str(r.serial).replace("O", "0")
        second = yield (
            "get_unit_history",
            {"serial": fixed, "purpose": "Try the serial with zeros instead of the letter O"},
        )
        if second["units"]:
            unit = second["units"][0]
            notes.saw(second, f"{fixed} exists: line {unit['line_id']}, built {unit['build_date']}")
            notes.reasons.append(
                f"The serial was typed with the letter O instead of zero. The correct serial "
                f"{fixed} is in the system, built on {unit['build_date']}."
            )
            notes.confidence.append(0.9)
            return {}
    if not answer["units"]:
        if answer["activations"]:
            r.ideas["unknown_activation"] = r.ideas.get("unknown_activation", 0) + 5
            r.day, r.exact_day = (
                date.fromisoformat(answer["activations"][0]["activated_at"][:10]),
                False,
            )
        return answer
    unit, events = answer["units"][0], answer["events"]
    r.line_id, r.factory_id = unit["line_id"], unit["line_id"][:3]
    steps = {e["station_id"].split(":")[1] for e in events}
    signs = {
        "duplicate_serial": len(answer["units"]) > 1,
        "skipped_station": "packing" in steps and len(steps) < 6,
        "clock_drift": len(answer["units"]) == 1
        and any(e["event_time"] < unit["assembled_at"] for e in events),
        "retest_loop": any(e["attempt"] > 3 for e in events),
        "credential_reuse": any(
            a["error_code"] == "NETWORK_AUTH_FAILED" for a in answer["activations"]
        ),
    }
    for kind, present in signs.items():
        if present:
            r.ideas[kind] = r.ideas.get(kind, 0) + 5
            notes.saw(answer, f"{r.serial}: the unit's own record shows this problem")
    return answer


def try_cause(kind: str, r: Reading, history: Json, notes: Notes) -> Steps:
    """Run the check for one idea. With a known unit, its own build day must show the problem."""
    scope = r.scope
    if history.get("units"):
        built = date.fromisoformat(history["units"][0]["build_date"])
        week = timedelta(days=7)
        scope = Scope(None, r.line_id, None, built - week, built + week)
    title = CAUSES[kind].title
    answer = yield "run_sql", {"query": find_sql(kind, scope), "purpose": f"Check for: {title}"}
    findings = to_findings(kind, answer.get("rows", []))
    if history.get("units"):
        findings = [f for f in findings if f.date_from <= built <= f.date_to]
    if not findings:
        return None
    best = pick(findings, r)
    where = best.station_id or "no factory line on record"
    notes.saw(answer, f"{title}: {best.units} units, {where}, {best.date_from} to {best.date_to}")
    notes.causes.append(best)
    return best


def pick(findings: list[Finding], r: Reading) -> Finding:
    """Several places show the same problem: take the one closest to what the ticket says."""

    def distance(f: Finding) -> tuple[int, int]:
        station_differs = bool(
            r.station_type and f.station_id and not f.station_id.endswith(r.station_type)
        )
        if r.day and r.exact_day:
            days = abs((f.date_from - r.day).days)
        else:
            days = abs((r.created - f.date_to).days)
        return int(station_differs), days

    return min(findings, key=distance)


def confirm_in_logs(f: Finding, notes: Notes) -> Steps:
    if f.kind not in LOG_TRACE:
        return False
    answer = yield (
        "search_logs",
        {
            "text": LOG_TRACE[f.kind],
            "station": f.station_id or "",
            "date_from": str(f.date_from),
            "date_to": str(f.date_to),
            "purpose": "Look for the cause in the station log",
        },
    )
    if not answer.get("rows"):
        return False
    line = answer["rows"][0]
    notes.saw(answer, f"Log of {line['station_id']} at {line['at']}: {line['message']}")
    return True


def explain(r: Reading, history: Json, notes: Notes) -> Steps:
    """No known problem showed up. Look for a harmless reason, most specific first."""
    low = r.text.lower()

    def harmless(answer: Json, seen: str, reason: str, confidence: float = 0.8) -> None:
        notes.saw(answer, seen)
        notes.reasons.append(reason)
        notes.confidence.append(confidence)

    if history.get("units"):
        unit, events = history["units"][0], history["events"]
        zone = FACTORIES[unit["line_id"][:3]].timezone
        most = max(e["attempt"] for e in events)
        last = events[-1]
        if any(w in low for w in ("night", "closed")):
            harmless(history, f"First test at {events[0]['event_time']}, assembled at "
                     f"{unit['assembled_at']} (UTC)", "The system shows times in UTC. In the "
                     f"factory's own time zone ({zone}) that is a normal shift.")  # fmt: skip
            return
        if last["result"] == "fail":
            harmless(history, f"Failed {most} times at {last['station_id']}, no later station",
                     f"The unit failed {last['station_id'].split(':')[1]} {most} times and was "
                     "scrapped, so it correctly never reached packing.")  # fmt: skip
            return
        if most > 1:
            harmless(history, f"Highest attempt number is {most}; 3 are allowed",
                     "The unit failed once and passed on a retest. That is allowed, and both "
                     "results are real, so nothing should be deleted.")  # fmt: skip
            return
    days = f"BETWEEN '{r.scope.date_from}' AND '{r.scope.date_to}'"
    if any(w in low for w in ("fewer", "less", "output", "lose data")):
        place = f"line_id = '{r.line_id}'" if r.line_id else f"line_id LIKE '{r.factory_id}-%'"
        answer = yield "run_sql", {
            "query": "SELECT line_id, starts_at, ends_at, reason FROM maintenance_windows "
            f"WHERE {place} AND starts_at::date {days}",
            "purpose": "Was there a planned stop?",
        }  # fmt: skip
        if answer.get("rows"):
            stop = answer["rows"][0]
            seen = f"Planned stop {stop['starts_at']} to {stop['ends_at']}: {stop['reason']}"
            harmless(answer, seen,
                     f"Line {stop['line_id']} had a planned stop that day ({stop['reason']}), so "
                     "low output is expected. No data is missing.")  # fmt: skip
            return
    for word, table, what in (
        ("software", "software_releases", "software build"),
        ("limit", "approved_limits", "test limit"),
    ):
        if word in low:
            answer = yield "run_sql", {
                "query": f"SELECT * FROM {table} WHERE approved_from {days}",
                "purpose": f"Was there a planned change of the {what}?",
            }  # fmt: skip
            if answer.get("rows"):
                row = answer["rows"][0]
                harmless(answer, f"Approved from {row['approved_from']}: {row['note']}",
                         f"The {what} was changed on purpose on {row['approved_from']} "
                         f"({row['note']}).")  # fmt: skip
                return
    if r.line_id and r.day and r.station_type:
        answer = yield "run_sql", {
            "query": "SELECT round(avg(pct), 2) AS usual, round(stddev(pct), 2) AS spread, "
            f"round(max(pct) FILTER (WHERE event_date = '{r.day}'), 2) AS that_day FROM "
            "(SELECT event_date, 100.0 * first_pass / units_tested AS pct FROM daily_yield "
            f"WHERE station_id = '{r.line_id}:{r.station_type}') d",
            "purpose": "Is this day outside the normal range?",
        }  # fmt: skip
        row = (answer.get("rows") or [{}])[0]
        if row.get("that_day") and row["usual"] - row["that_day"] < 2.5 * row["spread"]:
            harmless(answer, f"{row['that_day']}% that day, usually {row['usual']}% "
                     f"plus or minus {row['spread']}", "The pass rate moved a little, as it does "
                     "every day. It is inside the normal range.", 0.75)  # fmt: skip
            return
    answer = yield (
        "similar_tickets",
        {"ticket_id": notes.ticket_id, "purpose": "Last try: were there similar tickets?"},
    )
    harmless(answer, "No check matched", "No known problem was found, but the rules may have "
             "misread the ticket. A person should look at it.", 0.4)  # fmt: skip


def write_report(notes: Notes) -> Json:
    confidence = min(notes.confidence, default=0.4)
    if not notes.causes:
        reason = " ".join(notes.reasons)
        return {
            "root_causes": [],
            "not_a_problem_reason": reason,
            "evidence": notes.evidence,
            "confidence": confidence,
            "fix": "Nothing to fix. Explain it to the reporter and close the ticket.",
            "owner": "not_a_real_problem",
            "partner_note": f"We checked this and nothing is wrong. {reason}"
            if confidence >= 0.6
            else "We have not found the cause yet. A colleague will look at your ticket.",
            "engineer_note": f"No fault found. {reason}",
            "fix_changes_data": False,
        }
    causes = [CAUSES[f.kind] for f in notes.causes]
    return {
        "root_causes": [
            {
                "kind": f.kind,
                "line_id": f.line_id,
                "station_id": f.station_id,
                "date_from": str(f.date_from),
                "date_to": str(f.date_to),
                "affected_units_sql": affected_sql(f),
            }
            for f in notes.causes
        ],
        "not_a_problem_reason": "",
        "evidence": notes.evidence,
        "confidence": confidence,
        "fix": " ".join(c.fix for c in causes),
        "owner": causes[0].owner,
        "partner_note": " ".join(partner_text(f) for f in notes.causes),
        "engineer_note": " ".join(
            f"{f.kind} at {f.station_id or 'no line'}, {f.date_from} to {f.date_to}, {f.units} "
            f"units. Fix: {CAUSES[f.kind].fix}"
            for f in notes.causes
        ),
        "fix_changes_data": any(c.changes_data for c in causes),
    }


def partner_text(f: Finding) -> str:
    where = ""
    if f.line_id:
        line = LINES[f.line_id]
        where = f" on line {line.line_no} in {FACTORIES[line.factory_id].name}"
    when = f"on {f.date_from}" if f.date_from == f.date_to else f"from {f.date_from} to {f.date_to}"
    return f"{CAUSES[f.kind].plain} We found {f.units} units{where} {when}."
