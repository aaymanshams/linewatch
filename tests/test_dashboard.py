"""Every dashboard page opens without an error, and the lifecycle rules hold."""

import pytest
from streamlit.testing.v1 import AppTest

from linewatch import config, db, tickets
from linewatch.agent.mock import MockProvider
from linewatch.agent.runner import save
from linewatch.config import ROOT
from tests.test_agent import run

PAGES = ["tickets_page", "yield_page", "quality_page", "issues_page", "ticket_page"]


@pytest.fixture(scope="module")
def saved(database):
    number = save(run(MockProvider(), "T001"), "test", config.DATABASE)
    yield number
    with db.connect() as conn:
        conn.execute("DELETE FROM core.investigations WHERE investigation_id = %s", (number,))


@pytest.mark.parametrize("name", PAGES)
def test_page_opens(saved, name):
    source = (ROOT / "linewatch/dashboard/app.py").read_text()
    body = source.split("st.set_page_config(")[0] + f"\n{name}()\n"
    app = AppTest.from_string(body, default_timeout=120).run()
    assert not app.exception and app.title
    text = " ".join(str(x.value) for x in [*app.text, *app.caption, *app.markdown])
    assert "@" not in text


@pytest.fixture
def new_ticket(database):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM core.tickets WHERE status = 'new' LIMIT 1").fetchone()
    yield row["ticket_id"]
    with db.connect() as conn:
        conn.execute(
            "UPDATE core.tickets SET status = 'new', owner = NULL, resolved_at = NULL "
            "WHERE ticket_id = %s", (row["ticket_id"],),
        )  # fmt: skip
        conn.execute(
            "DELETE FROM core.ticket_history WHERE ticket_id = %s AND to_status <> 'new'",
            (row["ticket_id"],),
        )


@pytest.mark.parametrize(("handoff", "status"), [(True, "waiting"), (False, "resolved")])
def test_ticket_moves_on_after_an_investigation(new_ticket, handoff, status):
    assert tickets.after_investigation(new_ticket, handoff) == status
    with db.connect() as conn:
        steps = conn.execute(
            "SELECT to_status FROM core.ticket_history WHERE ticket_id = %s ORDER BY changed_at",
            (new_ticket,),
        ).fetchall()
    assert [s["to_status"] for s in steps] == ["new", "triaged", "investigating", status]


def test_a_status_cannot_be_skipped(new_ticket):
    with pytest.raises(ValueError, match="cannot go from new to resolved"):
        tickets.move(new_ticket, "resolved", "analyst-1")
