"""Chart helpers. One color per line number, so a line keeps its color on every page."""

import altair as alt
import pandas as pd

Chart = alt.Chart | alt.LayerChart

BLUE = "#257de0"
LINE_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600"]
MUTED = "#666666"
GRID = "#ececec"
STATUSES = ["new", "triaged", "investigating", "waiting", "resolved", "closed"]


def _style(chart: Chart, height: int) -> Chart:
    return (
        chart.properties(height=height)
        .configure_axis(gridColor=GRID, domain=False, ticks=False, labelColor=MUTED, title=None)
        .configure_view(strokeWidth=0)
        .configure_legend(title=None, orient="top", labelColor=MUTED)
    )


def bars(data: pd.DataFrame, category: str, value: str, order: list[str]) -> Chart:
    """Horizontal bars, one color, value written at the end of each bar."""
    y = alt.Y(f"{category}:N", sort=order, title=None)
    room = alt.Scale(domain=[0, float(data[value].max()) * 1.2 or 1])  # for the labels
    x = alt.X(f"{value}:Q", title=None, axis=None, scale=room)
    base = alt.Chart(data).encode(y=y, x=x, tooltip=list(data.columns))
    marks = base.mark_bar(color=BLUE, height=16, cornerRadiusEnd=4)
    labels = base.mark_text(align="left", dx=5, color=MUTED).encode(text=f"{value}:Q")
    return _style(marks + labels, 30 * len(data) + 10)


def daily_lines(data: pd.DataFrame, day: str, value: str, title: str) -> Chart:
    """One line per production line, with a rule and tooltip on the nearest day."""
    names = sorted(data["line_id"].unique())
    color = alt.Color(
        "line_id:N",
        scale=alt.Scale(domain=names, range=[LINE_COLORS[int(n[-1]) - 1] for n in names]),
    )
    low = min(float(data[value].min()), 95.0)
    base = alt.Chart(data).encode(
        x=alt.X(f"{day}:T", title=None, axis=alt.Axis(format="%d %b", grid=False)),
        y=alt.Y(f"{value}:Q", title=None, scale=alt.Scale(domain=[int(low) - 1, 100])),
    )
    near = alt.selection_point(nearest=True, on="pointerover", fields=[day], empty=False)
    tooltip = [
        alt.Tooltip("line_id:N", title="line"),
        alt.Tooltip(f"{day}:T", title="day", format="%d %b"),
        alt.Tooltip(f"{value}:Q", title=title, format=".1f"),
    ]
    lines = base.mark_line(strokeWidth=2).encode(color=color)
    points = (
        base.mark_circle(size=70)
        .encode(
            color=color, tooltip=tooltip,
            opacity=alt.condition(near, alt.value(1), alt.value(0)),
        )
        .add_params(near)
    )  # fmt: skip
    return _style(lines + points, 300)


def yield_grid(data: pd.DataFrame) -> Chart:
    """Line by station. Darker means more units failed the first time."""
    data = data.assign(failed=100 - data["first_pass_yield"])
    order = ["board_test", "rf_test", "display_test", "final_test"]
    base = alt.Chart(data).encode(
        x=alt.X(
            "station_type:N", sort=order, title=None, axis=alt.Axis(labelAngle=0, orient="top")
        ),
        y=alt.Y("line_id:N", title=None),
        tooltip=[
            alt.Tooltip("line_id:N", title="line"),
            alt.Tooltip("station_type:N", title="station"),
            alt.Tooltip("first_pass_yield:Q", title="first-pass yield %", format=".2f"),
            alt.Tooltip("tested:Q", title="units tested", format=","),
        ],
    )
    top = float(data["failed"].max())
    cells = base.mark_rect(cornerRadius=3, stroke="white", strokeWidth=2).encode(
        color=alt.Color(
            "failed:Q", legend=None,
            scale=alt.Scale(domain=[0, top], range=["#cce3fd", "#1757ac"]),
        )
    )  # fmt: skip
    text = base.mark_text().encode(
        text=alt.Text("first_pass_yield:Q", format=".1f"),
        color=alt.condition(
            f"datum.failed > {top * 0.55}", alt.value("white"), alt.value("#191919")
        ),
    )
    return _style(cells + text, 32 * data["line_id"].nunique() + 30)
