"""All settings in one place, read from environment variables (or a .env file)."""

import os
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Read KEY=value lines from .env. Real environment variables win."""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and value.strip() and not key.strip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()

# --- services ---------------------------------------------------------------
DATABASE = os.environ.get("LW_DATABASE", "linewatch")
PG_HOST = os.environ.get("LW_PG_HOST", "localhost")
PG_PORT = int(os.environ.get("LW_PG_PORT", "5433"))
KAFKA = os.environ.get("LW_KAFKA", "localhost:19092")
S3_URL = os.environ.get("LW_S3_URL", "http://localhost:9000")
S3_USER = os.environ.get("LW_S3_USER", "linewatch")
S3_PASSWORD = os.environ.get("LW_S3_PASSWORD", "linewatch-local")
OPENSEARCH_URL = os.environ.get("LW_OPENSEARCH_URL", "http://localhost:9200")

# Database logins. Local containers only, so the passwords are not secret.
OWNER = ("linewatch", os.environ.get("LW_PG_PASSWORD", "linewatch"))
AGENT = ("lw_agent", os.environ.get("LW_AGENT_PASSWORD", "lw_agent"))

# --- the simulated month ----------------------------------------------------
FIRST_DAY = date(2026, 11, 16)
DAYS = 30
# "Now" in the simulation. The data ends here, so nothing should use the real clock.
NOW = datetime(2026, 12, 16, tzinfo=UTC)

# --- agent ------------------------------------------------------------------
PROVIDER = os.environ.get("LW_PROVIDER", "mock")
MODEL = os.environ.get("LW_MODEL", "claude-opus-5-6")
EFFORT = os.environ.get("LW_EFFORT", "medium")
MAX_STEPS = int(os.environ.get("LW_MAX_STEPS", "16"))
MAX_COST_USD = float(os.environ.get("LW_MAX_COST_USD", "0.50"))

# --- read-only SQL tool -----------------------------------------------------
SQL_TIMEOUT_MS = int(os.environ.get("LW_SQL_TIMEOUT_MS", "10000"))
SQL_MAX_ROWS = 5000
SQL_MAX_CHARS = 6000

# --- GDPR -------------------------------------------------------------------
LOGIN_RETENTION_DAYS = int(os.environ.get("LW_LOGIN_RETENTION_DAYS", "14"))


def topic(database: str = "") -> str:
    return f"station-events-{database or DATABASE}"


def bucket(database: str = "") -> str:
    return f"station-logs-{(database or DATABASE).replace('_', '-')}"


def log_index(database: str = "") -> str:
    return f"station-logs-{database or DATABASE}"
