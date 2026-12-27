"""Puts the pieces together: a month of production, faults, logins, activations and tickets."""

import random
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta

from linewatch import config
from linewatch.generator import faults as f
from linewatch.generator import logs, tickets, world
from linewatch.generator.units import LineDay, Unit, make_line_day, make_serial
from linewatch.generator.world import LINES, Line

Login = tuple[int, int, str, datetime, datetime, str]
Activation = tuple[int, str, datetime, str, str, str | None, str | None]
COUNTRIES = ["IN", "VN", "CZ", "DE", "PL", "FR", "US", "AU"]
ACTIVATION_SHARE = 0.25
# Below this, a fault may touch only one or two units.
MIN_UNITS = 15_000


class Dataset:
    """Iterate over `days()` first. After that, activations, tickets and faults are complete."""

    def __init__(self, seed: int, units: int, wording: str) -> None:
        if units < MIN_UNITS:
            raise ValueError(f"use at least {MIN_UNITS} units")
        self.rng = random.Random(seed)
        self.target_units = units
        self.wording = wording
        self.operators = world.make_operators(self.rng)
        self.faults = f.schedule(self.rng)
        self.logins: list[Login] = []
        self.activations: list[Activation] = []
        self.tickets: list[tickets.Ticket] = []
        self.maintenance: list[tuple[int, str, datetime, datetime, str]] = []
        self._examples: dict[str, tuple[str, date]] = {}
        self._active_credentials: set[str] = set()
        self._oddities: list[tickets.OddityExample] = []
        self._first_pass: dict[tuple[str, date, str], float] = {}
        self._pick_oddity_days()

    # ---------------------------------------------------------------- harmless oddities
    def _pick_oddity_days(self) -> None:
        free = f.free_line_days(self.faults)
        self.rng.shuffle(free)
        self._free = free
        asian = [x for x in free if x[0].factory_id != "BRN"]
        self._oddity_plan: dict[str, tuple[Line, date]] = {}
        taken: set[tuple[str, int]] = set()
        for kind in ("maintenance", "timezone", "typo"):
            pool = asian if kind == "timezone" else free
            line, d = next(x for x in pool if (x[0].line_id, x[1]) not in taken)
            taken.add((line.line_id, d))
            self._oddity_plan[kind] = (line, config.FIRST_DAY + timedelta(days=d))
        for kind, day in tickets.ODDITY_DAYS.items():
            self._oddity_plan[kind] = (self.rng.choice(list(LINES.values())), day)
        second_stop = next(x for x in free if (x[0].line_id, x[1]) not in taken)
        stops = [
            self._oddity_plan["maintenance"],
            (second_stop[0], config.FIRST_DAY + timedelta(days=second_stop[1])),
        ]
        self._stops = {(line.line_id, day): (10 * 60.0, 17 * 60.0) for line, day in stops}
        for n, (line, day) in enumerate(stops, start=1):
            window = [world.local_time(line, day, m) for m in (10 * 60, 17 * 60)]
            self.maintenance.append(
                (n, line.line_id, window[0], window[1], "Planned conveyor service")
            )

    def _note_oddities(self, ld: LineDay) -> None:
        for kind, (line, day) in self._oddity_plan.items():
            if (line, day) != (ld.line, ld.day):
                continue
            example = tickets.OddityExample(kind, line, day)
            if kind == "timezone":
                unit = ld.units[len(ld.units) // 20]
                event = unit.events[0]
                example.serial, example.station_type = unit.serial, event.station_type
                example.utc_time = f"{event.event_time:%H:%M}"
            elif kind == "typo":
                example.serial = self.rng.choice(ld.units).serial
            self._oddities.append(example)
        self._note_unit_oddities(ld)

    def _note_unit_oddities(self, ld: LineDay) -> None:
        """Two tickets need a unit with a certain history: take the first one from a quiet day."""
        if (ld.line, (ld.day - config.FIRST_DAY).days) not in self._free:
            return
        done = {o.kind for o in self._oddities}
        failed_once = [
            e for u in ld.units for e in u.events if e.attempt == 2 and e.result == "pass"
        ]
        scrapped = [u.events[-1] for u in ld.units if not u.packed]
        for kind, found in (("allowed_retest", failed_once), ("scrapped", scrapped)):
            if found and kind not in done:
                event = self.rng.choice(found)
                self._oddities.append(
                    tickets.OddityExample(kind, ld.line, ld.day, event.station_type, event.serial)
                )

    def _normal_noise(self) -> tickets.OddityExample:
        """A day that was slightly worse than the day before, with nothing behind it."""
        free = {(line.line_id, config.FIRST_DAY + timedelta(days=d)) for line, d in self._free}
        for (line_id, day, station), rate in sorted(self._first_pass.items()):
            before = self._first_pass.get((line_id, day - timedelta(days=1), station))
            if (line_id, day) in free and before and 0.004 < before - rate < 0.012:
                if (LINES[line_id], day) in self._oddity_plan.values():
                    continue
                return tickets.OddityExample("normal_noise", LINES[line_id], day, station)
        raise RuntimeError("no ordinary dip found")

    # ---------------------------------------------------------------- the month
    def days(self) -> Iterator[tuple[date, list[LineDay]]]:
        day_weight = {d: (0.6 if d.weekday() == 6 else 1.0) for d in world.days()}
        total = sum(day_weight.values()) * sum(line.weight for line in LINES.values())
        next_id = 1_000_001
        for day in world.days():
            line_days = []
            for line in LINES.values():
                count = round(self.target_units * day_weight[day] * line.weight / total)
                stop = self._stops.get((line.line_id, day))
                ld = make_line_day(self.rng, line, day, count, next_id, stop)
                next_id += count
                f.apply_faults(self.rng, self.faults, ld, self.operators)
                self._remember(ld)
                self._note_oddities(ld)
                line_days.append(ld)
            yield day, line_days
        self._finish()

    def logs_for(self, ld: LineDay) -> dict[str, str]:
        """Station logins and log files for one line-day."""
        local = [o for o in self.operators if o.factory_id == ld.line.factory_id]
        employee: dict[str, list[tuple[datetime, str]]] = {}
        for station_type in world.STATION_TYPES:
            for start in (6 * 60, 14 * 60):
                who = self.rng.choice(local)
                login = world.local_time(ld.line, ld.day, start + self.rng.uniform(-10, 5))
                logout = login + timedelta(minutes=480)
                station = ld.line.station(station_type)
                self.logins.append(
                    (len(self.logins) + 1, who.operator_id, station, login, logout, who.data_region)
                )
                employee.setdefault(station_type, []).append((login, who.employee_no))
        return logs.render(self.rng, ld, employee)

    def _remember(self, ld: LineDay) -> None:
        for station in world.MEASUREMENTS:
            first = [u.at(station)[0].result == "pass" for u in ld.units if u.at(station)]
            self._first_pass[ld.line.line_id, ld.day, station] = sum(first) / len(first)
        reuse = [
            x for x in self.faults if x.kind == "credential_reuse" and x.covers(ld.line, ld.day)
        ]
        for unit in ld.units:
            shared = bool(reuse) and unit.serial in reuse[0].affected
            if unit.packed and (shared or self.rng.random() < ACTIVATION_SHARE):
                self._activate(unit, reuse[0] if shared else None)

    def _activate(self, unit: Unit, reuse: f.PlannedFault | None) -> None:
        wait = self.rng.uniform(3, 9) if reuse else 3 + self.rng.expovariate(1 / 7)
        at = unit.events[-1].received_at + timedelta(days=wait)
        if at >= config.NOW:
            return
        status, error = "ok", None
        if reuse:
            twin_is_active = unit.credential in self._active_credentials
            self._active_credentials.add(unit.credential)
            if twin_is_active:  # the second unit with the same address cannot join a network
                status, error = "failed", "NETWORK_AUTH_FAILED"
                self._examples.setdefault(reuse.fault_id, (unit.serial, at.date()))
        elif self.rng.random() < 0.003:
            status, error = "failed", "SETUP_TIMEOUT"
        build = next((e.software_build for e in unit.events if e.software_build), None)
        self.activations.append(
            (0, unit.serial, at, self.rng.choice(COUNTRIES), status, error, build)
        )

    def _unknown_activations(self) -> f.PlannedFault:
        """Serials that look right but were never issued."""
        line = self.rng.choice(list(LINES.values()))
        fault = f.PlannedFault(
            f"F{len(self.faults) + 1:02d}", "unknown_activation", line, "packing",
            self.rng.randint(12, 21), 5,
        )  # fmt: skip
        built = config.FIRST_DAY + timedelta(days=2)
        for n in range(40):
            serial = make_serial(line, built, 90001 + n * 7)
            start = datetime.combine(fault.date_from, time(), tzinfo=UTC)
            at = start + timedelta(hours=self.rng.uniform(1, 119))
            build = world.approved_build(line.model, built)
            self.activations.append((0, serial, at, self.rng.choice(COUNTRIES), "ok", None, build))
            fault.affected.add(serial)
        return fault

    def _finish(self) -> None:
        self.faults.append(self._unknown_activations())
        self.activations.sort(key=lambda a: a[2])
        self.activations = [(n, *a[1:]) for n, a in enumerate(self.activations, start=1)]
        self._oddities.append(self._normal_noise())
        self._oddities.sort(key=lambda o: list(tickets.text.NOT_A_PROBLEM["dev"]).index(o.kind))
        self.tickets = tickets.write_tickets(
            self.rng, self.faults, self._oddities, self._examples, self.wording
        )
