"""Project settings. Override any of them with environment variables."""

import os
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEASON = os.getenv("HOOPCHEM_SEASON", "2026-27")
SEASON_START = date.fromisoformat(os.getenv("HOOPCHEM_SEASON_START", "2026-10-20"))

RAW_DIR = Path(os.getenv("HOOPCHEM_RAW_DIR", ROOT / "data" / "raw" / SEASON))
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(ROOT / 'data' / 'hoopchem.db').as_posix()}")

# Seconds to wait between requests to NBA.com
REQUEST_DELAY = float(os.getenv("HOOPCHEM_REQUEST_DELAY", "1.5"))
