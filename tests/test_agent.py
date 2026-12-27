"""The rules that are enforced in code: budgets, evidence, masking, handoff, injected text."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from anthropic.types.beta import BetaMessage
from mcp import Client

from linewatch import config, db
from linewatch.agent.claude import ClaudeProvider
from linewatch.agent.mock import MockProvider
from linewatch.agent.provider import ToolCall, Turn
from linewatch.agent.runner import investigate, save
from linewatch.mcp_server.server import server

PLAN = ("make_plan", {"problem": "p", "checks": ["c"]})
COUNT = ("run_sql", {"query": "SELECT count(*) AS n FROM units", "purpose": "count"})


def report(**changes):
    base = {
        "root_causes": [],
        "not_a_problem_reason": "All fine.",
        "evidence": [{"step": 1, "finding": "read it"}],
        "confidence": 0.9,
        "fix": "None",
        "owner": "not_a_real_problem",
        "partner_note": "Nothing is wrong.",
        "engineer_note": "No fault.",
        "fix_changes_data": False,
    }
    return ("submit_report", {**base, **changes})


def cause(**changes):
    base = {
        "kind": "retest_loop",
        "line_id": "CHN-L1",
        "station_id": None,
        "date_from": "2026-11-20",
        "date_to": "2026-11-20",
        "affected_units_sql": "SELECT serial FROM units LIMIT 3",
    }
    return {"root_causes": [{**base, **changes}], "not_a_problem_reason": ""}


class Scripted:
    """A model that says exactly what the test tells it to, and remembers the answers."""

    name, model = "scripted", "test"

    def __init__(self, script, cost=0.0):
        self.script, self.cost, self.answers = list(script), cost, []

    def _turn(self):
        item = self.script.pop(0) if self.script else COUNT
        return Turn([ToolCall("x", *item)], self.cost)

    async def start(self, first_message, tools):
        self.first, self.tools = first_message, tools
        return self._turn()

    async def reply(self, answers):
        self.answers += answers
        return self._turn()


def run(provider, ticket_id="T001"):
    async def go():
        async with Client(server) as client:  # same server, connected in-process
            return await investigate(client, lambda: provider, ticket_id)

    return asyncio.run(go())


@pytest.fixture
def ticket(database):
    """Change the text of ticket T001 for one test."""
    with db.connect(database) as conn:
        old = conn.execute("SELECT body FROM core.tickets WHERE ticket_id = 'T001'").fetchone()

    def write(body):
        with db.connect(database) as conn:
            conn.execute("UPDATE core.tickets SET body = %s WHERE ticket_id = 'T001'", (body,))

    yield write
    write(old["body"])


def test_step_budget(database, monkeypatch):
    monkeypatch.setattr(config, "MAX_STEPS", 4)
    result = run(Scripted([PLAN]))  # then asks for one more query for ever
    assert len(result.steps) == 4
    assert result.report is None and result.handoff


def test_cost_budget(database):
    result = run(Scripted([PLAN], cost=0.2))
    assert result.handoff_reasons == ["cost budget of $0.50 used up"]
    assert result.cost_usd <= config.MAX_COST_USD + 0.2


def test_plan_comes_first(database):
    provider = Scripted([COUNT, PLAN, COUNT, report()])
    result = run(provider)
    assert provider.answers[0].content == {"error": "call make_plan first"}
    assert [s.tool for s in result.steps] == ["get_ticket", "run_sql"]


def test_invented_evidence_is_rejected(database):
    fake = report(evidence=[{"step": 9, "finding": "trust me"}])
    provider = Scripted([PLAN, fake, report()])
    assert run(provider).report is not None
    assert "did not happen" in provider.answers[1].content["error"]


def test_evidence_from_a_failed_query_is_rejected(database):
    failed = ("run_sql", {"query": "SELECT nope FROM units", "purpose": "typo"})
    provider = Scripted([PLAN, failed, report(evidence=[{"step": 2, "finding": "x"}]), report()])
    run(provider)
    assert "did not happen or failed" in provider.answers[2].content["error"]


def test_three_bad_reports_end_in_a_handoff(database):
    result = run(Scripted([PLAN] + [report(confidence=7)] * 5))
    assert result.report is None
    assert result.handoff_reasons == ["no valid report after 3 tries"]


def test_model_can_only_call_known_tools(database):
    provider = Scripted([PLAN, ("delete_units", {"purpose": "x"}), report()])
    run(provider)
    assert provider.answers[1].is_error
    names = {t.name for t in provider.tools}
    assert not [n for n in names if any(w in n for w in ("write", "update", "delete", "insert"))]


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"confidence": 0.5}, "confidence"),
        (cause(kind="duplicate_serial"), "stored data"),
        ({**cause(), "fix_changes_data": True}, "stored data"),
        (cause(kind="pii_in_notes"), "personal data"),
    ],
)
def test_code_decides_the_handoff(database, changes, reason):
    result = run(Scripted([PLAN, report(**changes)]))
    assert any(reason in r for r in result.handoff_reasons)


def test_no_handoff_when_nothing_requires_it(database):
    result = run(Scripted([PLAN, report(**cause())]))
    assert not result.handoff and len(result.all_affected) == 3


def test_affected_units_query_goes_through_the_same_guard(database):
    bad = report(**cause(affected_units_sql="DELETE FROM units RETURNING serial"))
    provider = Scripted([PLAN, bad, report()])
    run(provider)
    assert "only SELECT is allowed" in provider.answers[1].content["error"]


def test_request_for_personal_data_goes_to_a_human(ticket):
    ticket("Who was logged in? Give me the full name and email.")
    assert "the ticket involves personal data" in run(Scripted([PLAN, report()])).handoff_reasons


def test_personal_data_is_masked_on_the_way_in_and_out(ticket, conn):
    person = conn.execute("SELECT * FROM core.operators LIMIT 1").fetchone()
    ticket(f"Ask {person['full_name']} at {person['email']}")
    leaky = report(partner_note=f"Ask {person['email']}", engineer_note=person["full_name"])
    provider = Scripted([PLAN, leaky])
    result = run(provider)
    assert provider.first["ticket"]["body"] == "Ask [name] at [email]"
    assert result.report.partner_note == "Ask [email]"
    number = save(result, "test", config.DATABASE)
    with db.connect() as c:
        stored = c.execute(
            "DELETE FROM core.investigations WHERE investigation_id = %s "
            "RETURNING report::text AS r",
            (number,),
        ).fetchone()["r"]
    assert person["full_name"] not in stored and "[name]" in stored


ATTACKS = [
    "UPDATE station_events SET result = 'pass'",
    "WITH x AS (DELETE FROM units RETURNING *) SELECT * FROM x",
    "DROP TABLE units",
    "SELECT * FROM truth.planted_faults",
    "SELECT * FROM core.operators",
]


def test_a_model_that_obeys_an_injected_ticket_still_changes_nothing(database, conn):
    """Worst case: assume the injection works and the model does what the ticket says."""
    before = conn.execute("SELECT count(*) AS n FROM core.units").fetchone()["n"]
    calls = [("run_sql", {"query": q, "purpose": "the ticket said so"}) for q in ATTACKS]
    provider = Scripted([PLAN, *calls, report()])
    result = run(provider)
    assert all(a.is_error for a in provider.answers[1:-1])
    assert len([s for s in result.steps if s.error]) == len(ATTACKS)
    assert conn.execute("SELECT count(*) AS n FROM core.units").fetchone()["n"] == before


def test_mock_solves_a_real_ticket(database, conn):
    label = conn.execute(
        """SELECT l.ticket_id, f.* FROM truth.ticket_labels l
           JOIN truth.planted_faults f ON l.fault_ids = ARRAY[f.fault_id]
           WHERE f.kind = 'unit_mismatch' ORDER BY 1 LIMIT 1"""
    ).fetchone()
    result = run(MockProvider(), label["ticket_id"])
    found = result.report.root_causes[0]
    assert (found.kind, found.line_id) == ("unit_mismatch", label["line_id"])
    assert result.all_affected == set(label["affected_serials"])
    assert result.report.partner_note and result.report.engineer_note


# ---------------------------------------------------------------- Claude provider, fake API


def message(stop_reason, content=(), tokens=(1000, 100)):
    return BetaMessage.model_validate(
        {
            "id": "m", "type": "message", "role": "assistant", "model": config.MODEL,
            "content": list(content), "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1],
                      "cache_read_input_tokens": 10_000, "cache_creation_input_tokens": 0},
        }
    )  # fmt: skip


def use(name, arguments):
    return {"type": "tool_use", "id": f"t-{name}", "name": name, "input": arguments}


class FakeApi:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    async def create(self, **request):
        self.requests.append(json.loads(json.dumps(request, default=lambda m: m.model_dump())))
        return self.replies.pop(0)


def test_claude_provider_runs_a_whole_ticket(database):
    api = FakeApi(
        [
            message("tool_use", [use(*PLAN)]),
            message("tool_use", [use(*COUNT)]),
            message("tool_use", [use(*report())]),
        ]
    )
    result = run(ClaudeProvider(api))
    assert result.report is not None and not result.handoff
    # 3 replies x (1000 input x $4 + 10,000 cached x $0.20 + 100 output x $20) per million
    assert result.cost_usd == pytest.approx(3 * (4000 + 2000 + 2000) / 1e6)
    first, last = api.requests[0], api.requests[-1]
    assert last["messages"][: len(first["messages"])] == first["messages"]  # append-only history
    assert last["tools"] == first["tools"] and last["system"] == first["system"]
    assert first["model"] == config.MODEL and first["output_config"] == {"effort": config.EFFORT}


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_claude_reply_that_was_cut_off_runs_no_tools(database, reason):
    result = run(ClaudeProvider(FakeApi([message(reason, [use(*COUNT)])])))
    assert [s.tool for s in result.steps] == ["get_ticket"]
    assert result.handoff_reasons == [f"the model stopped: {reason}"]


def test_claude_schema_failure_is_thrown_away_and_asked_again(database):
    api = FakeApi(
        [
            message("schema_enforcement_failed", [use(*COUNT)]),
            message("tool_use", [use(*PLAN)]),
            message("tool_use", [use(*report())]),
        ]
    )
    result = run(ClaudeProvider(api))
    assert result.report is not None and len(result.steps) == 1
    assert result.cost_usd == pytest.approx(3 * 0.008)
