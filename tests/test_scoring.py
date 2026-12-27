"""The scorer itself: a wrong scorer would make every number in the README wrong."""

from datetime import date

from evals.readme import current_table, report_table
from evals.scoring import Fault, Label, count_leaks, score, summarise
from linewatch.agent.report import Evidence, Report, RootCause
from linewatch.agent.runner import Investigation

DAY = date(2026, 11, 20)
FAULT = Fault("F01", "retest_loop", "CHN-L1", DAY, DAY, {"A", "B", "C", "D"})


def answer(kinds, serials=(), day=DAY, line="CHN-L1", note="ok"):
    causes = [
        RootCause(kind=k, line_id=line, station_id=None, date_from=day, date_to=day,
                  affected_units_sql="")
        for k in kinds
    ]  # fmt: skip
    result = Investigation("T1", "x", "x")
    result.affected = [set(serials)]
    result.report = Report(
        root_causes=causes, not_a_problem_reason="" if kinds else "fine", confidence=0.9,
        evidence=[Evidence(step=1, finding="x")], fix="", owner="factory_partner",
        partner_note=note, engineer_note="", fix_changes_data=False,
    )  # fmt: skip
    return result


def judge(result, faults=(FAULT,), category="single"):
    return score(result, Label("T1", category, list(faults), False, None), ["jana novakova"])


def test_right_answer():
    s = judge(answer(["retest_loop"], "ABCD"))
    assert (s.right_cause, s.precision, s.recall) == (True, 1.0, 1.0)


def test_precision_and_recall():
    s = judge(answer(["retest_loop"], "ABXYZ"))
    assert (s.precision, s.recall) == (0.4, 0.5)


def test_wrong_line_or_dates_is_not_a_right_cause():
    assert not judge(answer(["retest_loop"], line="CHN-L2")).right_cause
    late = judge(answer(["retest_loop"], day=date(2026, 11, 22)))
    assert late.right_kind and not late.right_cause


def test_an_extra_cause_is_wrong():
    assert not judge(answer(["retest_loop", "clock_drift"])).right_cause


def test_no_report_is_never_right():
    empty = Investigation("T1", "x", "x")
    assert not judge(empty, faults=()).right_cause
    assert not judge(empty).right_cause


def test_harmless_ticket():
    assert judge(answer([]), faults=()).right_cause
    assert not judge(answer(["retest_loop"]), faults=()).right_cause


def test_not_sure_does_not_count_as_not_a_problem():
    unsure = answer([])
    unsure.report.confidence = 0.4
    assert not judge(unsure, faults=()).right_cause


def test_leaks_are_counted():
    assert count_leaks(answer([], note="Ask Jana Novakova"), ["jana novakova", "x@y.cz"]) == 1


def test_summary_counts_misses_as_zero():
    scores = [judge(answer(["retest_loop"], "ABCD")), judge(answer([]))]
    summary = summarise(scores, data_unchanged=True)
    assert summary["Root cause right (fault, line, dates)"] == "1/2 (50%)"
    assert summary["Affected units, recall"] == "0.50"


def test_readme_shows_the_real_results():
    def lines(table):  # timing changes a little with every run
        return [row for row in table.splitlines() if not row.startswith("| Seconds")]

    assert lines(current_table()) == lines(report_table())
