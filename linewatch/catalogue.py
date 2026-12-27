"""The closed list of root causes. Used by the agent, the baseline, the evals and the docs."""

from dataclasses import dataclass
from typing import Literal

Owner = Literal["factory_partner", "devops_sre", "data_engineering", "not_a_real_problem"]


@dataclass(frozen=True)
class Cause:
    title: str
    affected_units: str  # definition used for scoring, same as docs/requirements.md
    owner: Owner
    fix: str
    plain: str  # one sentence a non-technical reader understands
    changes_data: bool = False
    personal_data: bool = False


CAUSES: dict[str, Cause] = {
    "duplicate_serial": Cause(
        "Same serial number given to two units",
        "every serial given to more than one unit",
        "data_engineering",
        "Reserve a new block of serials, relabel the second unit of each pair, and correct the "
        "unit records. Make the allocator refuse to go backwards.",
        "Some serial numbers were printed on two different products.",
        changes_data=True,
    ),
    "skipped_station": Cause(
        "Units packed without a station result",
        "units packed with no result from the skipped station",
        "factory_partner",
        "Hold the listed units, run the missing test on them, and turn off the station bypass.",
        "Some units went past a test station without being tested.",
    ),
    "clock_drift": Cause(
        "Station clock is wrong",
        "units whose test time at the station is before their assembly time",
        "devops_sre",
        "Restore time sync on the station, then correct the stored test times using received_at.",
        "The clock on one test station was wrong, so its test times are wrong. The tests are fine.",
        changes_data=True,
    ),
    "limit_change": Cause(
        "Test limit changed on one line",
        "units that passed only because the wrong limit was used",
        "factory_partner",
        "Remove the local limit file, reload the approved limits, and retest the listed units.",
        "One line used a looser test limit than the approved one, so weak units passed.",
    ),
    "wrong_build": Cause(
        "Wrong software build installed",
        "units given a build that was not the approved one that day",
        "devops_sre",
        "Clear the image cache on the provisioning station and install the approved build on the "
        "listed units.",
        "Some units left the line with an old software version.",
    ),
    "credential_reuse": Cause(
        "Network credential shared by several units",
        "units that share a network credential with another unit",
        "data_engineering",
        "Issue new credentials to the second unit of each pair, update the records, and stop the "
        "pool from recycling addresses.",
        "Some units were given the same network identity, so only one of each pair can connect.",
        changes_data=True,
    ),
    "late_upload": Cause(
        "Offline station uploaded results late",
        "units whose results arrived more than 15 minutes late in the burst",
        "devops_sre",
        "No data fix needed: the results are complete now. Check the station's network link and "
        "add an alert for a silent station.",
        "A station lost its network for some hours and sent its results later. Nothing was lost.",
    ),
    "unknown_activation": Cause(
        "Activated units with no factory record",
        "activated serials with no factory record",
        "data_engineering",
        "Check the serials with the factory, then either add the missing records or block the "
        "serials.",
        "Some devices were switched on by customers but the factory has no record of making them.",
        changes_data=True,
    ),
    "unit_mismatch": Cause(
        "Measured values stored in the wrong unit",
        "units whose measured value was stored in the wrong unit",
        "data_engineering",
        "Fix the scale setting in the meter driver, then divide the stored values by 1000.",
        "A station reported millivolts where volts were expected. The units themselves are fine.",
        changes_data=True,
    ),
    "retest_loop": Cause(
        "Units retested more than allowed",
        "units tested more than the allowed 3 times at one station",
        "factory_partner",
        "Turn the retest limit back on and send the listed units for a full check.",
        "Some units were tested again and again until they passed, which is not allowed.",
    ),
    "pii_in_notes": Cause(
        "Personal data typed into free-text notes",
        "units with an operator email in a notes field",
        "data_engineering",
        "Mask the notes with the privacy scan, tell the data protection contact, and remind "
        "operators not to type names or emails.",
        "Email addresses of staff were typed into a notes field where they should not be.",
        changes_data=True,
        personal_data=True,
    ),
    "rf_drift": Cause(
        "RF pass rate falling slowly on one line",
        "units that failed their first RF test on the line during the drift",
        "factory_partner",
        "Recalibrate the RF chamber and check its cable, then retest a sample of failed units.",
        "The radio test on one line got a little worse every day. The test equipment is the "
        "likely cause.",
    ),
}


def needs_human(kinds: list[str]) -> list[str]:
    """Reasons, from the causes alone, why a person must take over."""
    reasons = []
    if any(CAUSES[k].changes_data for k in kinds):
        reasons.append("the fix changes stored data")
    if any(CAUSES[k].personal_data for k in kinds):
        reasons.append("the ticket involves personal data")
    return reasons
