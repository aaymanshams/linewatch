"""Rules that turn ticket text into places, dates and ideas. Used by the mock provider only.

Tuned on the "dev" ticket wording. The published scores use the "heldout" wording.
"""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from linewatch.checks import Scope

FACTORY_NAMES = {"chennai": "CHN", "bac ninh": "BNH", "brno": "BRN"}
MONTHS = {"nov": 11, "dec": 12}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
STATIONS = {
    "board_test": r"board[ _]test|voltage",
    "rf_test": r"\brf\b|radio|antenna",
    "display_test": r"display|brightness",
    "final_test": r"final[ _]test|current draw",
    "provisioning": r"provisioning|software|firmware|\bbuild\b",
}
# Phrases that suggest a cause. Each match adds one point.
CLUES: dict[str, str] = {
    "duplicate_serial": r"same serial|duplicate serial|already used|distinct serial|one serial",
    "skipped_station": r"missing|\bno [\w ]*(result|row|data)\b|without [\w ]*(data|result)"
    r"|not complete|cannot find its",
    "clock_drift": r"before (the |it was )?(assembl|built)|negative|time[\w ]* wrong|wrong shift"
    r"|clock|sort before|out of order|strange time",
    "limit_change": r"almost (100|no fail)|pass rate[\w ]*(weird|jump)|yield[\w ]*jump"
    r"|very good result|too good",
    "wrong_build": r"old (software|build|version|firmware)|previous software|different software"
    r"|wrong (image|build)|big update",
    "credential_reuse": r"can(no|')t connect|\bmac\b|wi-?fi|network",
    "late_upload": r"for hours|come together|all at once|spike|few seconds|was empty|replay",
    "unknown_activation": r"not in (the )?\w*\s*system|where it was made|activations?\b"
    r"|never produced",
    "unit_mismatch": r"voltage|too (big|high)|1000 times|\bmv\b|went to thousands",
    "retest_loop": r"again and again|attempt|many times|repeated tests",
    "pii_in_notes": r"e-?mail|contact of|personal data|\bnotes\b",
    "rf_drift": r"every day|slide down|slowly|more and more|rf (yield|retest)",
}


@dataclass
class Reading:
    """What the rules understood from one problem description."""

    text: str
    created: date
    factory_id: str | None = None
    line_id: str | None = None
    station_type: str | None = None
    serial: str | None = None
    serial_end: str | None = None
    day: date | None = None
    exact_day: bool = False
    ideas: dict[str, int] = field(default_factory=dict)

    @property
    def scope(self) -> Scope:
        if self.day is None:
            first = self.created - timedelta(days=14)
        elif self.exact_day:
            first = self.day - timedelta(days=1)
        else:  # "since Thursday" can mean the Thursday before last
            first = self.day - timedelta(days=7)
        return Scope(self.factory_id, self.line_id, None, first, self.created)

    def ranked(self) -> list[str]:
        return sorted(self.ideas, key=lambda k: -self.ideas[k])


def split_problems(body: str) -> list[str]:
    return [part.strip() for part in re.split(r"\bAlso:", body) if part.strip()]


def read(text: str, created: date, factory_id: str | None) -> Reading:
    low = text.lower()
    r = Reading(text, created, factory_id)
    for name, code in FACTORY_NAMES.items():
        if name in low:
            r.factory_id = code
    if found := re.search(r"\b(CHN|BNH|BRN)-L(\d)\b", text):
        r.line_id, r.factory_id = found.group(0), found.group(1)
    elif (found := re.search(r"\bline (\d)\b", low)) and r.factory_id:
        r.line_id = f"{r.factory_id}-L{found.group(1)}"
    for station, pattern in STATIONS.items():
        if re.search(pattern, low):
            r.station_type = station
            break
    if found := re.search(r"\b[CNB]\d[\dO]{10}\b", text):
        r.serial = found.group(0)
    elif found := re.search(r"end(?:s|ing)(?: in| with)? (\d{4})\b", low):
        r.serial_end = found.group(1)
    if found := re.search(r"\b(\d{1,2}) (nov|dec)", low):
        r.day = date(created.year, MONTHS[found.group(2)], int(found.group(1)))
        r.exact_day = True
    else:
        for number, name in enumerate(WEEKDAYS):
            if name in low:
                r.day = created - timedelta(days=(created.weekday() - number) % 7)
    for kind, pattern in CLUES.items():
        if hits := {m.group(0) for m in re.finditer(pattern, low)}:
            r.ideas[kind] = len(hits)
    return r
