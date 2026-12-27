"""The report an investigation must end with, and the checks done on it in code."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from linewatch.catalogue import CAUSES

Kind = Literal[
    "duplicate_serial", "skipped_station", "clock_drift", "limit_change", "wrong_build",
    "credential_reuse", "late_upload", "unknown_activation", "unit_mismatch", "retest_loop",
    "pii_in_notes", "rf_drift",
]  # fmt: skip
assert set(Kind.__args__) == set(CAUSES)  # type: ignore[attr-defined]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Plan(Strict):
    """The first thing every investigation writes down."""

    problem: str = Field(description="The problem restated in one line, in your own words.")
    checks: list[str] = Field(description="What needs to be checked, one short item each.")


class RootCause(Strict):
    kind: Kind
    line_id: str | None = Field(description="For example CHN-L2. Null if no line is on record.")
    station_id: str | None = Field(description="For example CHN-L2:rf_test. Null if unknown.")
    date_from: date = Field(description="First affected local factory day.")
    date_to: date = Field(description="Last affected local factory day.")
    affected_units_sql: str = Field(
        description="One SELECT with a single column named serial that lists every affected unit."
    )


class Evidence(Strict):
    step: int = Field(description="Number of the tool call that shows this.")
    finding: str = Field(description="What it shows, with the numbers.")


class Report(Strict):
    root_causes: list[RootCause] = Field(description="Empty when this is not a real problem.")
    not_a_problem_reason: str = Field(description="Why nothing is wrong. Empty if a cause exists.")
    evidence: list[Evidence]
    confidence: float = Field(description="0 to 1.")
    fix: str = Field(description="Proposed fix. People will carry it out.")
    owner: Literal["factory_partner", "devops_sre", "data_engineering", "not_a_real_problem"]
    partner_note: str = Field(description="Plain language, no SQL or jargon, for factory staff.")
    engineer_note: str = Field(description="Short and technical, same facts as partner_note.")
    fix_changes_data: bool = Field(description="True if stored data must be changed to fix it.")

    @field_validator("confidence")
    @classmethod
    def _in_range(cls, value: float) -> float:
        if not 0 <= value <= 1:
            raise ValueError("confidence must be between 0 and 1")
        return value

    @model_validator(mode="after")
    def _has_an_answer(self) -> "Report":
        if bool(self.root_causes) == bool(self.not_a_problem_reason.strip()):
            raise ValueError("give either root_causes or not_a_problem_reason, not both or neither")
        if not self.evidence:
            raise ValueError("give at least one piece of evidence")
        return self
