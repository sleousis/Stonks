"""Every migration takes its own number.

Two lanes that merged the same number left main unable to migrate a fresh
state file (UNIQUE constraint failed: schema_migrations.version), because the
runner keys each migration by its number alone.
"""

from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "src" / "stonks" / "store"


@pytest.mark.parametrize("folder", ["migrations_sqlite", "migrations_duckdb"])
def test_no_two_migrations_share_a_number(folder: str) -> None:
    numbers = Counter(int(p.stem.split("_", 1)[0]) for p in (ROOT / folder).glob("*.sql"))
    assert numbers, folder
    assert [n for n, count in numbers.items() if count > 1] == []
