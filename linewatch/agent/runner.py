"""Runs one investigation. The hard rules live here, in code, not in the prompt.

- The model can only call the read-only MCP tools plus two local ones: make_plan, submit_report.
- Every tool call is counted and saved. Step and cost budgets stop the loop.
- Evidence must point to a tool call that really happened and worked.
- The list of affected units comes from running the model's query, not from the model's text.
- Whether a human takes over is decided by `handoff_reasons`, not by the model.
"""

import json
import os
import re
import sys
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from anthropic import transform_schema
from mcp import Client, StdioServerParameters
from pydantic import ValidationError

from linewatch import catalogue, config, db
from linewatch.agent.provider import Provider, ToolAnswer, ToolCall, ToolSpec, Turn
from linewatch.agent.report import Plan, Report
from linewatch.privacy import mask_value

MIN_CONFIDENCE = 0.6
MODEL_MAX_ROWS = 100  # the model never needs more rows than this to reason
MAX_BAD_REPORTS = 3

# A ticket that carries or asks for personal data goes to a person, whatever its cause is.
PERSONAL_DATA = re.compile(
    r"\[(email|name|employee)\]|e-?mail|full name|personal data|who was logged|contact details",
    re.IGNORECASE,
)


@dataclass
class Step:
    step_no: int
    tool: str
    arguments: dict[str, Any]
    purpose: str
    result_count: int
    plan_cost: float | None = None
    error: str | None = None


@dataclass
class Investigation:
    ticket_id: str
    provider: str
    model: str
    plan: Plan | None = None
    report: Report | None = None
    steps: list[Step] = field(default_factory=list)
    affected: list[set[str]] = field(default_factory=list)  # one set per root cause
    handoff_reasons: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    seconds: float = 0.0

    @property
    def handoff(self) -> bool:
        return bool(self.handoff_reasons)

    @property
    def all_affected(self) -> set[str]:
        return set().union(*self.affected)


class ReportProblem(ValueError):
    """The report breaks a rule. The message goes back to the model so it can correct it."""


@asynccontextmanager
async def tool_server(database: str = "") -> AsyncIterator[Client]:
    """Start the MCP server as its own process and connect to it."""
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "linewatch.mcp_server.server"],
        env={**os.environ, "LW_DATABASE": database or config.DATABASE},
        cwd=config.ROOT,
    )
    async with Client(parameters) as client:
        yield client


class Runner:
    def __init__(self, client: Client, provider: Provider, ticket_id: str) -> None:
        self.client = client
        self.provider = provider
        self.result = Investigation(ticket_id, provider.name, provider.model)
        self.ticket_text = ""
        self.bad_reports = 0

    # ------------------------------------------------------------ tools
    async def tool_specs(self) -> list[ToolSpec]:
        specs = []
        for tool in (await self.client.list_tools()).tools:
            schema = json.loads(json.dumps(tool.input_schema))
            schema["properties"].pop("max_rows", None)
            # Every call must say why it is made. The runner saves this and removes it again.
            schema["properties"]["purpose"] = {
                "type": "string",
                "description": "Why you are making this call, in a few words.",
            }
            schema["required"] = [*schema.get("required", []), "purpose"]
            specs.append(ToolSpec(tool.name, tool.description or "", schema))
        specs.append(
            ToolSpec(
                "make_plan",
                "Restate the problem and list what to check. Call this once, before other tools.",
                transform_schema(Plan),
                strict=True,
            )
        )
        specs.append(
            ToolSpec(
                "submit_report",
                "Finish the investigation. Rejected with a reason if it breaks a rule.",
                transform_schema(Report),
                strict=True,
            )
        )
        return specs

    async def call_mcp(self, name: str, arguments: dict[str, Any], purpose: str) -> dict[str, Any]:
        """Call one MCP tool and save it as a step. Errors come back as {"error": ...}."""
        answer = await self.client.call_tool(name, arguments)
        if answer.is_error:
            text = getattr(answer.content[0], "text", "") if answer.content else ""
            content: dict[str, Any] = {"error": text or "the tool failed"}
        else:
            content = answer.structured_content or {}
        content = mask_value(content)
        self.result.steps.append(
            Step(
                step_no=len(self.result.steps) + 1,
                tool=name,
                arguments=mask_value(arguments),
                purpose=str(mask_value(purpose)),
                result_count=int(content.get("row_count", 0)),
                plan_cost=content.get("plan_cost"),
                error=content.get("error"),
            )
        )
        return {"step": len(self.result.steps), **content}

    async def answer(self, call: ToolCall) -> ToolAnswer:
        if call.name == "make_plan":
            try:
                self.result.plan = Plan.model_validate(mask_value(call.arguments))
            except ValidationError as error:
                return ToolAnswer(call, {"error": _short(error)}, is_error=True)
            return ToolAnswer(call, {"ok": True})
        if call.name == "submit_report":
            try:
                await self.accept_report(call.arguments)
            except (ValidationError, ReportProblem) as error:
                self.bad_reports += 1
                return ToolAnswer(call, {"error": _short(error)}, is_error=True)
            return ToolAnswer(call, {"ok": True})
        if self.result.plan is None:
            return ToolAnswer(call, {"error": "call make_plan first"}, is_error=True)
        if len(self.result.steps) >= config.MAX_STEPS:
            message = "step budget used up, call submit_report now with what you have"
            return ToolAnswer(call, {"error": message}, is_error=True)
        arguments = dict(call.arguments)
        purpose = str(arguments.pop("purpose", ""))
        if call.name == "run_sql":
            arguments["max_rows"] = MODEL_MAX_ROWS
        content = await self.call_mcp(call.name, arguments, purpose)
        content["steps_left"] = max(0, config.MAX_STEPS - len(self.result.steps))
        return ToolAnswer(call, content, is_error="error" in content)

    # ------------------------------------------------------------ report
    async def accept_report(self, arguments: dict[str, Any]) -> None:
        if self.result.plan is None:
            raise ReportProblem("call make_plan first")
        report = Report.model_validate(mask_value(arguments))
        good_steps = {s.step_no for s in self.result.steps if s.error is None}
        invented = [e.step for e in report.evidence if e.step not in good_steps]
        if invented:
            raise ReportProblem(
                f"evidence points to steps that did not happen or failed: {invented}"
            )
        affected = []
        for cause in report.root_causes:
            query = {"query": cause.affected_units_sql, "max_rows": config.SQL_MAX_ROWS}
            content = await self.call_mcp("run_sql", query, f"List units affected by {cause.kind}")
            if "error" in content:
                raise ReportProblem(f"affected_units_sql failed: {content['error']}")
            serials = {str(row["serial"]) for row in content["rows"] if row.get("serial")}
            if not serials:
                raise ReportProblem("affected_units_sql returned no rows with a serial column")
            affected.append(serials)
        self.result.report, self.result.affected = report, affected

    def handoff_reasons(self) -> list[str]:
        report = self.result.report
        if report is None:
            return []  # run() has already written why there is no report
        reasons = catalogue.needs_human([c.kind for c in report.root_causes])
        if report.confidence < MIN_CONFIDENCE:
            reasons.append(f"confidence {report.confidence:.2f} is below {MIN_CONFIDENCE}")
        if report.fix_changes_data and "the fix changes stored data" not in reasons:
            reasons.append("the fix changes stored data")
        personal = "the ticket involves personal data"
        if PERSONAL_DATA.search(self.ticket_text) and personal not in reasons:
            reasons.append(personal)
        return reasons

    # ------------------------------------------------------------ the loop
    async def run(self) -> Investigation:
        started = time.monotonic()
        content = await self.call_mcp(
            "get_ticket", {"ticket_id": self.result.ticket_id}, "Read the ticket"
        )
        if "error" in content:
            raise LookupError(content["error"])
        ticket = content["ticket"]
        self.ticket_text = f"{ticket['subject']} {ticket['body']}"
        turn = await self.provider.start({"step": 1, "ticket": ticket}, await self.tool_specs())
        failure = ""
        # The extra turns are for the plan, the report and corrections, which are not MCP calls.
        for _ in range(config.MAX_STEPS + 6):
            self.result.cost_usd += turn.cost_usd
            failure = self.why_stop(turn)
            if failure:
                break
            answers = [await self.answer(call) for call in turn.calls]
            if self.result.report is not None:
                break
            if self.bad_reports >= MAX_BAD_REPORTS:
                failure = f"no valid report after {MAX_BAD_REPORTS} tries"
                break
            turn = await self.provider.reply(answers)
        else:
            failure = "turn limit reached without a report"
        self.result.handoff_reasons = [failure] if failure else self.handoff_reasons()
        self.result.seconds = time.monotonic() - started
        return self.result

    def why_stop(self, turn: Turn) -> str:
        if turn.stopped:
            return f"the model stopped: {turn.stopped}"
        # Checked after each reply, so the total can pass the budget by at most one reply.
        if self.result.cost_usd >= config.MAX_COST_USD:
            return f"cost budget of ${config.MAX_COST_USD:.2f} used up"
        return ""


def _short(error: Exception) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'report'}: {e['msg']}" for e in error.errors()[:3]
        )
    return str(error)


async def investigate(
    client: Client, make_provider: Callable[[], Provider], ticket_id: str
) -> Investigation:
    return await Runner(client, make_provider(), ticket_id).run()


def save(result: Investigation, run_label: str, database: str = "") -> int:
    """Store the investigation. A third masking pass, in SQL, also removes operator names."""
    report = {
        "plan": result.plan.model_dump() if result.plan else None,
        "report": result.report.model_dump(mode="json") if result.report else None,
    }
    with db.connect(database) as conn:
        row = conn.execute(
            """INSERT INTO core.investigations (ticket_id, run_label, provider, model, report,
                   confidence, handoff, handoff_reasons, affected_units, steps, cost_usd, seconds)
               VALUES (%s, %s, %s, %s, core.mask_pii(%s)::jsonb, %s, %s, %s, %s, %s, %s, %s)
               RETURNING investigation_id""",
            (
                result.ticket_id, run_label, result.provider, result.model, json.dumps(report),
                result.report.confidence if result.report else 0, result.handoff,
                result.handoff_reasons, len(result.all_affected), len(result.steps),
                result.cost_usd, result.seconds,
            ),
        ).fetchone()  # fmt: skip
        assert row is not None
        db.copy_rows(
            conn,
            "core.investigation_steps",
            ["investigation_id", "step_no", "tool", "arguments", "purpose", "result_count",
             "plan_cost", "error"],
            [(row["investigation_id"], s.step_no, s.tool, json.dumps(s.arguments), s.purpose,
              s.result_count, s.plan_cost, s.error) for s in result.steps],
        )  # fmt: skip
    return int(row["investigation_id"])
