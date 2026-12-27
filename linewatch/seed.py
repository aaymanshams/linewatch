"""Create the database and fill it with a generated month.

python -m linewatch.seed                          200,000 units through the whole stack
python -m linewatch.seed --direct --units 30000   small, Postgres only (used by tests)
"""

import argparse
import time

import psycopg
from psycopg.rows import DictRow

from linewatch import config, db
from linewatch.generator import world
from linewatch.generator.dataset import Dataset
from linewatch.generator.faults import FAULT_TYPES
from linewatch.generator.units import LineDay
from linewatch.ingest.events import store_batch, to_message
from linewatch.ingest.log_store import LogStore
from linewatch.ingest.stream import Publisher, consume, reset_topic

Conn = psycopg.Connection[DictRow]


def load_reference(conn: Conn, data: Dataset) -> None:
    db.copy_rows(
        conn,
        "core.factories",
        ["factory_id", "name", "country", "timezone", "is_eu"],
        [(f.factory_id, f.name, f.country, f.timezone, f.is_eu) for f in world.FACTORIES.values()],
    )
    db.copy_rows(
        conn,
        "core.lines",
        ["line_id", "factory_id", "line_no", "model"],
        [(x.line_id, x.factory_id, x.line_no, x.model) for x in world.LINES.values()],
    )
    db.copy_rows(
        conn,
        "core.stations",
        ["station_id", "line_id", "station_type", "step_no"],
        [
            (x.station(s), x.line_id, s, n)
            for x in world.LINES.values()
            for n, s in enumerate(world.STATION_TYPES, start=1)
        ],
    )
    first = config.FIRST_DAY.replace(day=1)
    limits = [
        (s, m.parameter, m.unit, m.lower, m.upper, first, "Initial release")
        for s, m in world.MEASUREMENTS.items()
    ]
    m = world.MEASUREMENTS["display_test"]
    limits.append(
        (
            "display_test",
            m.parameter,
            m.unit,
            world.PLANNED_DISPLAY_LOWER,
            m.upper,
            world.PLANNED_LIMIT_CHANGE_DAY,
            "Approved for all lines after panel review",
        )
    )
    db.copy_rows(
        conn,
        "core.approved_limits",
        [
            "station_type",
            "parameter",
            "unit_of_measure",
            "lower_limit",
            "upper_limit",
            "approved_from",
            "note",
        ],
        limits,
    )
    builds = [(model, b[0], first, "Initial release") for model, b in world.BUILDS.items()]
    builds += [
        (model, b[1], world.RELEASE_DAY, "Planned release, all factories")
        for model, b in world.BUILDS.items()
    ]
    db.copy_rows(
        conn, "core.software_releases", ["model", "build", "approved_from", "note"], builds
    )
    db.copy_rows(
        conn,
        "core.maintenance_windows",
        ["window_id", "line_id", "starts_at", "ends_at", "reason"],
        data.maintenance,
    )
    db.copy_rows(
        conn,
        "core.operators",
        ["operator_id", "factory_id", "full_name", "employee_no", "email", "data_region"],
        [tuple(vars(o).values()) for o in data.operators],
    )
    conn.execute("SELECT core.refresh_pii_name_pattern()")  # fmt: skip


def load_units(conn: Conn, line_days: list[LineDay]) -> None:
    units = [u for ld in line_days for u in ld.units]
    db.copy_rows(
        conn,
        "core.units",
        ["unit_id", "serial", "model", "line_id", "assembled_at", "build_date", "shift"],
        [
            (u.unit_id, u.serial, u.model, u.line_id, u.assembled_at, u.build_date, u.shift)
            for u in units
        ],
    )
    db.copy_rows(conn, "core.network_credentials", ["unit_id", "kind", "value", "issued_at"],
        [(u.unit_id, u.credential_kind, u.credential, u.assembled_at) for u in units])  # fmt: skip


def load_rest(conn: Conn, data: Dataset) -> None:
    db.copy_rows(
        conn,
        "core.operator_logins",
        ["login_id", "operator_id", "station_id", "login_at", "logout_at", "data_region"],
        data.logins,
    )
    db.copy_rows(
        conn,
        "core.activations",
        [
            "activation_id",
            "serial",
            "activated_at",
            "country",
            "status",
            "error_code",
            "software_build",
        ],
        data.activations,
    )
    db.copy_rows(
        conn,
        "core.tickets",
        [
            "ticket_id",
            "created_at",
            "reporter_role",
            "factory_id",
            "subject",
            "body",
            "status",
            "priority",
            "owner",
            "resolved_at",
        ],
        [
            (
                t.ticket_id,
                t.created_at,
                t.reporter_role,
                t.factory_id,
                t.subject,
                t.body,
                t.status,
                t.priority,
                t.owner,
                t.resolved_at,
            )
            for t in data.tickets
        ],
    )
    db.copy_rows(
        conn,
        "core.ticket_history",
        ["ticket_id", "changed_at", "from_status", "to_status", "changed_by"],
        [(t.ticket_id, *h) for t in data.tickets for h in t.history],
    )
    # The answer key. Only this function writes it.
    rows = []
    for x in data.faults:
        known_place = x.kind != "unknown_activation"  # these units have no line on record
        rows.append(
            (
                x.fault_id,
                x.kind,
                x.line.line_id if known_place else None,
                x.line.station(x.station_type) if known_place else None,
                x.date_from,
                x.date_to,
                sorted(x.affected),
                FAULT_TYPES[x.kind].detail
                if known_place
                else "Activations for serials that were never issued.",
            )
        )
    db.copy_rows(
        conn,
        "truth.planted_faults",
        [
            "fault_id",
            "kind",
            "line_id",
            "station_id",
            "date_from",
            "date_to",
            "affected_serials",
            "detail",
        ],
        rows,
    )
    db.copy_rows(conn, "truth.ticket_labels",
        ["ticket_id", "fault_ids", "category", "expect_handoff", "not_problem_kind"],
        [(t.ticket_id, t.fault_ids, t.category, t.expect_handoff, t.not_problem_kind)
         for t in data.tickets])  # fmt: skip


def seed(database: str, seed_no: int, units: int, wording: str, direct: bool) -> None:
    started = time.monotonic()

    def say(text: str) -> None:
        print(f"[{time.monotonic() - started:5.0f}s] {text}", flush=True)

    data = Dataset(seed_no, units, wording)
    db.recreate(database)
    publisher, store = None, None
    if not direct:
        reset_topic(database)
        publisher, store = Publisher(database), LogStore(database)
        store.reset()
    with db.connect(database) as conn:
        load_reference(conn, data)
        conn.commit()
        for day, line_days in data.days():
            load_units(conn, line_days)
            files = {}
            for ld in line_days:
                for station_type, text in data.logs_for(ld).items():
                    files[f"{day}/{ld.line.line_id}/{station_type}.log"] = text
            events = [e for ld in line_days for u in ld.units for e in u.events]
            events.sort(key=lambda e: e.received_at)  # the order the platform would see them
            if publisher and store:
                publisher.publish(events)
                store.add_day(files)
                conn.commit()
            else:
                store_batch(conn, map(to_message, events))
            if day.day % 5 == 0:
                say(f"generated up to {day}")
        load_rest(conn, data)
        conn.commit()
    if publisher and store:
        publisher.close()
        say(f"published {publisher.sent} events, indexed {store.finish()} log lines")
        say(f"consumer stored {consume(database, follow=False)} events")
    with db.connect(database, autocommit=True) as conn:
        conn.execute("ANALYZE")
        conn.execute("SELECT core.refresh_daily_yield()")
        conn.execute(
            "SELECT core.refresh_data_quality(%s, %s)", (world.days()[0], world.days()[-1])
        )
        conn.execute("ANALYZE")
    say(f"done: {len(data.faults)} planted faults, {len(data.tickets)} tickets in '{database}'")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--database", default=config.DATABASE)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--units", type=int, default=200_000)
    parser.add_argument("--wording", choices=["dev", "heldout"], default="heldout")
    parser.add_argument("--direct", action="store_true", help="skip Redpanda, MinIO and OpenSearch")
    a = parser.parse_args()
    seed(a.database, a.seed, a.units, a.wording, a.direct)
