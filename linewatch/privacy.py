"""Masking of personal data in text.

The database views already mask what the agent reads (sql/003_functions.sql). This is the second
layer: it runs on every tool result and on everything the agent writes.
"""

import re
from typing import Any

EMAIL = re.compile(r"[\w.%+-]+@[\w.-]+\.[A-Za-z]{2,}")
EMPLOYEE = re.compile(r"\bKE-\d{5}\b")


def mask_text(text: str) -> str:
    return EMPLOYEE.sub("[employee]", EMAIL.sub("[email]", text))


def mask_value(value: Any) -> Any:
    """Mask every string inside nested lists and dicts."""
    if isinstance(value, str):
        return mask_text(value)
    if isinstance(value, dict):
        return {k: mask_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [mask_value(v) for v in value]
    return value
