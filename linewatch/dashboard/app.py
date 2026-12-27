"""The dashboard: streamlit run linewatch/dashboard/app.py"""

from typing import Any

import pandas as pd
import streamlit as st

from linewatch import config
from linewatch.catalogue import CAUSES
from linewatch.dashboard import charts, queries
from linewatch.dashboard.queries import rows, table

FACTORIES = {"Chennai": "CHN", "Bac Ninh": "BNH", "Brno": "BRN"}
STATIONS = {
    "RF test": "rf_test",
    "Board test": "board_test",
    "Display test": "display_test",
    "Final test": "final_test",
}


def pick_factory(key: str) -> str:
    name = st.segmented_control("Factory", list(FACTORIES), default="Chennai", key=key)
    return FACTORIES[name or "Chennai"]


def tickets_page() -> None:
    st.title("Tickets")
    data = table(queries.TICKETS)
    places = st.multiselect("Factory", sorted(data["factory"].unique()), placeholder="All")
    if places:
        data = data[data["factory"].isin(places)]
    is_open = ~data["status"].isin(["resolved", "closed"])
    done = table(queries.RESOLVE_TIME)
    left, middle, right = st.columns(3)
    left.metric("Open tickets", int(is_open.sum()))
    middle.metric("Open P1 tickets", int((is_open & (data["priority"] == "P1")).sum()))
    hours = (done["hours"] * done["tickets"]).sum() / max(done["tickets"].sum(), 1)
    right.metric("Mean time to resolve (all factories)", f"{hours:.0f} h")

    def count(column: str, order: list[str]) -> pd.DataFrame:
        return data[column].value_counts().reindex(order, fill_value=0).rename_axis(column)\
            .reset_index(name="tickets")  # fmt: skip

    a, b, c = st.columns(3)
    for box, title, column, order in (
        (a, "By status", "status", charts.STATUSES),
        (b, "By priority", "priority", ["P1", "P2", "P3", "P4"]),
        (c, "By factory", "factory", [*FACTORIES, "not given"]),
    ):
        box.subheader(title)
        box.altair_chart(charts.bars(count(column, order), column, "tickets", order))
    a, b = st.columns([1, 2])
    a.subheader("Hours to resolve, by priority")
    a.altair_chart(charts.bars(done, "priority", "hours", ["P1", "P2", "P3", "P4"]))
    b.subheader("All tickets")
    b.dataframe(data, hide_index=True, height=300)


def yield_page() -> None:
    st.title("First-pass yield")
    st.caption("Share of units that passed a station on the first attempt, in percent.")
    st.subheader("Whole month, by line and station")
    grid = table(queries.YIELD_BY_STATION)
    st.altair_chart(charts.yield_grid(grid))
    st.subheader("Day by day")
    left, right = st.columns(2)
    with left:
        factory = pick_factory("yield_factory")
    station = right.segmented_control("Station", list(STATIONS), default="RF test") or "RF test"
    data = table(queries.YIELD_BY_DAY, factory, STATIONS[station])
    st.altair_chart(charts.daily_lines(data, "event_date", "first_pass_yield", "yield %"))
    with st.expander("Show as table"):
        st.dataframe(
            data.pivot(index="event_date", columns="line_id", values="first_pass_yield").round(2)
        )


def quality_page() -> None:
    st.title("Data quality")
    st.caption(
        "Each line gets four marks a day, from 0 to 100: are all test results there, are serials "
        "and network credentials unique, did data arrive on time, and are the values possible. "
        "The score is their average."
    )
    data = table(queries.QUALITY, pick_factory("quality_factory"))
    parts = ["score", "completeness", "uniqueness", "timeliness", "validity"]
    part = st.segmented_control("Show", parts, default="score") or "score"
    st.altair_chart(charts.daily_lines(data, "build_date", part, part))
    st.subheader("Ten worst days")
    st.dataframe(data.nsmallest(10, part).round(2), hide_index=True)


def issues_page() -> None:
    st.title("Recurring issues")
    st.caption("Same cause in more than one ticket or at more than one station. Rebuilt daily.")
    data = table(queries.ISSUES)
    if data.empty:
        st.info("Nothing yet. Run: python -m linewatch.jobs.daily")
        return
    data["ticket_ids"] = data["ticket_ids"].map(", ".join)
    for summary in data["summary"].head(3):
        st.markdown(f"- {summary}")
    st.dataframe(
        data, hide_index=True, column_config={"summary": st.column_config.Column(width=600)}
    )


def ticket_page() -> None:
    st.title("Ticket detail")
    labels = {t["ticket_id"]: f"{t['ticket_id']}  {t['subject']}" for t in rows(queries.TICKETS)}
    chosen = st.selectbox("Ticket", list(labels), format_func=labels.__getitem__)
    ticket = rows(queries.TICKET, chosen)[0]
    st.caption(
        f"{ticket['priority']}, {ticket['status']}, owner {ticket['owner'] or 'none'}, from "
        f"{ticket['reporter_role'].replace('_', ' ')}, {ticket['created_at']:%d %b %Y %H:%M} UTC"
    )
    st.text(ticket["body"])  # plain text: ticket content is never rendered as markdown
    with st.expander("Status history"):
        st.dataframe(table(queries.HISTORY, chosen), hide_index=True)
    runs = {r["investigation_id"]: r for r in rows(queries.INVESTIGATIONS, chosen)}
    if not runs:
        st.info(f"Not investigated yet. Run: python -m linewatch.agent {chosen}")
        return

    def name(run_id: int) -> str:
        r = runs[run_id]
        return f"{r['created_at']:%d %b %H:%M}, {r['provider']} ({r['model']}), {r['run_label']}"

    show_investigation(runs[st.selectbox("Investigation", list(runs), format_func=name)])


def show_investigation(run: dict[str, Any]) -> None:
    plan, report = run["report"]["plan"], run["report"]["report"]
    if run["handoff"]:
        st.warning("Needs a person: " + "; ".join(run["handoff_reasons"]), icon=":material/person:")
    a, b, c, d = st.columns(4)
    a.metric("Confidence", f"{run['confidence']:.2f}")
    b.metric("Affected units", f"{run['affected_units']:,}")
    c.metric("Steps", run["steps"])
    d.metric("Cost", f"${run['cost_usd']:.3f}")
    if plan:
        st.subheader("Plan")
        st.text("\n".join([plan["problem"], *(f"- {check}" for check in plan["checks"])]))
    if report:
        st.subheader("Root cause")
        for cause in report["root_causes"]:
            where = cause["station_id"] or cause["line_id"] or "no factory line on record"
            title = CAUSES[cause["kind"]].title
            st.text(f"{title}: {where}, {cause['date_from']} to {cause['date_to']}")
        if not report["root_causes"]:
            st.text(f"Not a real problem. {report['not_a_problem_reason']}")
        st.dataframe(pd.DataFrame(report["evidence"]), hide_index=True)
        st.text(f"Fix: {report['fix']}\nOwner: {report['owner'].replace('_', ' ')}")
        left, right = st.columns(2)
        left.subheader("Note to the factory partner")
        left.text(report["partner_note"])
        right.subheader("Note to the engineer")
        right.text(report["engineer_note"])
    st.subheader("Every query")
    for step in rows(queries.STEPS, run["investigation_id"]):
        result = f"error: {step['error']}" if step["error"] else f"{step['result_count']} results"
        with st.expander(f"{step['step_no']}. {step['tool']}: {step['purpose']} ({result})"):
            if "query" in step["arguments"]:
                st.code(step["arguments"]["query"], language="sql", wrap_lines=True)
            else:
                st.json(step["arguments"])


st.set_page_config(page_title="linewatch", layout="wide")
page = st.navigation(
    [
        st.Page(tickets_page, title="Tickets", url_path="tickets", default=True),
        st.Page(yield_page, title="First-pass yield", url_path="yield"),
        st.Page(quality_page, title="Data quality", url_path="quality"),
        st.Page(issues_page, title="Recurring issues", url_path="issues"),
        st.Page(ticket_page, title="Ticket detail", url_path="ticket"),
    ]
)
st.sidebar.caption(
    f"Generated data about a fictional company. The data ends on {config.NOW:%d %b %Y}."
)
page.run()
