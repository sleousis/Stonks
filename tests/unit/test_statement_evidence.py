"""Evidence grades on statement versions (REQ-LEAD-HIST-1, P12).

Each stored statement version says how far it can be trusted: as filed,
seen live (stored within 7 days of its filing date), loaded later (may
hold corrected values) or date assumed (no filing date)."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from stonks.store.evidence import evidence_grade
from stonks.store.lake import DuckDBLake

FILED = date(2024, 5, 1)


@pytest.mark.parametrize(
    ("known_at", "filing_date", "as_filed", "grade"),
    [
        (datetime(2024, 5, 2, 20), FILED, False, "seen_live"),
        (datetime(2024, 5, 8, 23), FILED, False, "seen_live"),  # day 7
        (datetime(2024, 5, 9), FILED, False, "loaded_later"),  # day 8
        (datetime(2026, 12, 1), FILED, False, "loaded_later"),
        (datetime(2024, 5, 2), None, False, "date_assumed"),
        (datetime(2026, 12, 1), FILED, True, "as_filed"),
    ],
)
def test_evidence_grade(known_at, filing_date, as_filed, grade):
    assert evidence_grade(known_at, filing_date, as_filed=as_filed) == grade


def _row(revenue: float, filing_date: date | None = FILED, period=date(2024, 3, 31)):
    return pd.DataFrame(
        [
            {
                "ticker": "A.US",
                "period_end": period,
                "frequency": "Q",
                "filing_date": filing_date,
                "revenue": revenue,
            }
        ]
    )


@pytest.fixture
def lake():
    db = DuckDBLake(Path(":memory:"))
    db.migrate()
    yield db
    db.close()


def test_each_version_carries_its_grade(lake):
    lake.upsert_income_statement(_row(100.0), known_at=datetime(2024, 5, 2, 20))
    lake.upsert_income_statement(_row(80.0), known_at=datetime(2024, 8, 10))
    lake.upsert_income_statement(
        _row(5.0, filing_date=None, period=date(2023, 12, 31)), known_at=datetime(2024, 1, 2)
    )
    versions = lake.get_statement_versions("income_statement", "A.US")
    assert list(versions["evidence_grade"]) == ["date_assumed", "seen_live", "loaded_later"]


def test_history_loaded_today_is_not_called_as_filed(lake):
    # the gap of REQ-LEAD-HIST-1: a first version loaded years after its
    # filing date used to read as the one as filed
    lake.upsert_income_statement(_row(100.0), known_at=datetime(2026, 12, 1))
    versions = lake.get_statement_versions("income_statement", "A.US")
    assert list(versions["evidence_grade"]) == ["loaded_later"]


def test_a_version_read_from_the_filing_is_as_filed(lake):
    lake.upsert_income_statement(_row(100.0), known_at=datetime(2026, 12, 1), as_filed=True)
    versions = lake.get_statement_versions("balance_sheet", "A.US")
    assert versions.empty
    versions = lake.get_statement_versions("income_statement", "A.US")
    assert list(versions["evidence_grade"]) == ["as_filed"]


def test_a_row_without_a_version_reads_as_loaded_later(lake):
    lake.con.execute(
        "INSERT INTO cash_flow_statement (ticker, period_end, frequency, filing_date)"
        " VALUES ('A.US', DATE '2024-03-31', 'Q', DATE '2024-05-01')"
    )
    versions = lake.get_statement_versions("cash_flow_statement", "A.US")
    assert list(versions["evidence_grade"]) == ["loaded_later"]


def test_the_migration_grades_backfilled_versions_as_loaded_later(tmp_path, monkeypatch):
    # migration 018 stamped rows it backfilled with their filing date: when
    # they were really seen is unknown, so they are not called seen live
    import shutil

    import stonks.store.lake as lake_module

    full = lake_module.MIGRATIONS_DIR
    older = tmp_path / "older"
    older.mkdir()
    for sql in full.glob("*.sql"):
        if int(sql.stem.split("_", 1)[0]) < 33:
            shutil.copy(sql, older / sql.name)
    db = DuckDBLake(tmp_path / "lake.duckdb")
    monkeypatch.setattr(lake_module, "MIGRATIONS_DIR", older)
    db.migrate()
    monkeypatch.setattr(lake_module, "MIGRATIONS_DIR", full)
    db.con.execute(
        "INSERT INTO income_statement_versions (ticker, period_end, frequency, filing_date,"
        " known_at) VALUES"
        " ('A.US', DATE '2024-03-31', 'Q', DATE '2024-05-01', TIMESTAMP '2024-05-01 00:00:00'),"
        " ('A.US', DATE '2024-06-30', 'Q', DATE '2024-08-01', TIMESTAMP '2024-08-02 21:00:00'),"
        " ('A.US', DATE '2024-09-30', 'Q', NULL, TIMESTAMP '2024-09-30 00:00:00')"
    )
    db.migrate()
    grades = db.con.execute(
        "SELECT evidence_grade FROM income_statement_versions ORDER BY period_end"
    ).fetchall()
    db.close()
    assert [g[0] for g in grades] == ["loaded_later", "seen_live", "date_assumed"]


def test_the_grade_leaves_the_lab_fingerprint_unchanged(lake):
    from stonks.lab.manifest import _statement_hashes

    lake.upsert_income_statement(_row(100.0), known_at=datetime(2024, 5, 2, 20))
    before = _statement_hashes(lake, ["A.US"], date(2025, 1, 1))
    lake.con.execute("UPDATE income_statement_versions SET evidence_grade = 'as_filed'")
    assert _statement_hashes(lake, ["A.US"], date(2025, 1, 1)) == before


def test_the_grade_leaves_a_declared_table_hash_unchanged(lake):
    from stonks.lab.manifest import _table_hash

    lake.upsert_income_statement(_row(100.0), known_at=datetime(2024, 5, 2, 20))
    before = _table_hash(lake, "income_statement", ["A.US"], date(2025, 1, 1))
    lake.con.execute("UPDATE income_statement_versions SET evidence_grade = 'as_filed'")
    assert _table_hash(lake, "income_statement", ["A.US"], date(2025, 1, 1)) == before
