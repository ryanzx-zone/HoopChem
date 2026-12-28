import gzip
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture
def load_game():
    def load(game_id):
        with gzip.open(ROOT / "tests" / "fixtures" / f"{game_id}.json.gz", "rt", encoding="utf-8") as f:
            return json.load(f)
    return load
