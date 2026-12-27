"""The fictional company: factories, lines, stations, limits, software and operators."""

import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from linewatch import config

STATION_TYPES = [
    "board_test",
    "rf_test",
    "display_test",
    "final_test",
    "provisioning",
    "packing",
]
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Factory:
    factory_id: str
    name: str
    country: str
    timezone: str
    is_eu: bool


@dataclass(frozen=True)
class Line:
    line_id: str
    factory_id: str
    line_no: int
    model: str
    weight: float  # share of output compared with a normal line

    def station(self, station_type: str) -> str:
        return f"{self.line_id}:{station_type}"


FACTORIES = {
    "CHN": Factory("CHN", "Chennai", "India", "Asia/Kolkata", False),
    "BNH": Factory("BNH", "Bac Ninh", "Vietnam", "Asia/Ho_Chi_Minh", False),
    "BRN": Factory("BRN", "Brno", "Czech Republic", "Europe/Prague", True),
}

LINES = {
    line.line_id: line
    for line in [
        Line("CHN-L1", "CHN", 1, "Aria S2", 1.2),
        Line("CHN-L2", "CHN", 2, "Aria S2", 1.2),
        Line("CHN-L3", "CHN", 3, "Slate 11", 1.0),
        Line("CHN-L4", "CHN", 4, "Pulse 3", 1.0),
        Line("BNH-L1", "BNH", 1, "Slate 11", 1.0),
        Line("BNH-L2", "BNH", 2, "Pulse 3", 1.0),
        Line("BNH-L3", "BNH", 3, "Aria S2", 1.0),
        Line("BRN-L1", "BRN", 1, "Aria S2", 0.8),
        Line("BRN-L2", "BRN", 2, "Slate 11", 0.6),
    ]
}


@dataclass(frozen=True)
class Measurement:
    """What a station measures. Values follow a normal curve; a few fall outside the limits."""

    parameter: str
    unit: str
    mean: float
    spread: float
    lower: float
    upper: float
    decimals: int


MEASUREMENTS = {
    "board_test": Measurement("supply_voltage", "V", 5.0, 0.10, 4.75, 5.25, 3),
    "rf_test": Measurement("rf_power", "dBm", 17.0, 1.0, 15.1, 20.5, 2),
    "display_test": Measurement("brightness", "nits", 500.0, 50.0, 400.0, 650.0, 0),
    "final_test": Measurement("current_draw", "mA", 120.0, 8.0, 80.0, 136.5, 1),
}

# Two planned changes that apply to every line. They are not faults, but tickets ask about them.
PLANNED_LIMIT_CHANGE_DAY = config.FIRST_DAY + timedelta(days=17)
PLANNED_DISPLAY_LOWER = 390.0
RELEASE_DAY = config.FIRST_DAY + timedelta(days=9)

BUILDS = {  # model: (build before RELEASE_DAY, build from RELEASE_DAY)
    "Aria S2": ("5.2.0", "5.2.1"),
    "Slate 11": ("8.0.3", "8.1.0"),
    "Pulse 3": ("3.4.1", "3.4.2"),
}

FIRST_NAMES = {
    "CHN": ["Anitha", "Karthik", "Priya", "Senthil", "Divya", "Murugan", "Lakshmi", "Vignesh"],
    "BNH": ["Linh", "Minh", "Huong", "Tuan", "Thao", "Duc", "Mai", "Quang"],
    "BRN": ["Jana", "Petr", "Lucie", "Tomas", "Eva", "Marek", "Hana", "Jiri"],
}
LAST_NAMES = {
    "CHN": ["Raman", "Selvam", "Krishnan", "Pillai", "Natarajan", "Babu"],
    "BNH": ["Nguyen", "Tran", "Pham", "Hoang", "Vu", "Dang"],
    "BRN": ["Novakova", "Svoboda", "Dvorak", "Cerny", "Prochazka", "Kucera"],
}


@dataclass(frozen=True)
class Operator:
    operator_id: int
    factory_id: str
    full_name: str
    employee_no: str
    email: str
    data_region: str


def make_operators(rng: random.Random) -> list[Operator]:
    operators: list[Operator] = []
    for factory in FACTORIES.values():
        names = [
            (first, last)
            for first in FIRST_NAMES[factory.factory_id]
            for last in LAST_NAMES[factory.factory_id]
        ]
        for first, last in rng.sample(names, 30):
            number = len(operators) + 1
            operators.append(
                Operator(
                    number,
                    factory.factory_id,
                    f"{first} {last}",
                    f"KE-{10000 + number * 37}",
                    f"{first}.{last}@kestrel.example".lower(),
                    "EU" if factory.is_eu else "non-EU",
                )
            )
    return operators


def days() -> list[date]:
    return [config.FIRST_DAY + timedelta(days=n) for n in range(config.DAYS)]


def local_time(line: Line, day: date, minutes: float) -> datetime:
    """UTC time for a number of minutes after local midnight at the line's factory."""
    zone = ZoneInfo(FACTORIES[line.factory_id].timezone)
    midnight = datetime(day.year, day.month, day.day, tzinfo=zone)
    return (midnight + timedelta(minutes=minutes)).astimezone(ZoneInfo("UTC"))


def approved_build(model: str, day: date) -> str:
    before, after = BUILDS[model]
    return after if day >= RELEASE_DAY else before


def approved_limits(station_type: str, day: date) -> tuple[float, float]:
    m = MEASUREMENTS[station_type]
    if station_type == "display_test" and day >= PLANNED_LIMIT_CHANGE_DAY:
        return PLANNED_DISPLAY_LOWER, m.upper
    return m.lower, m.upper
