"""Why a lake file does not open, in plain words (REQ-DATA-STORE-14)."""

from __future__ import annotations

import duckdb
import pytest

from stonks.store.lake import DuckDBLake, LakeLocked
from stonks.store.lake_open import is_file_problem, open_or_problem, open_problem


def test_a_damaged_file_says_so_and_never_names_the_folder(tmp_path):
    path = tmp_path / "lake.duckdb"
    path.write_bytes(b"not a database" * 1000)
    lake, problem = open_or_problem(path)
    assert lake is None and problem is not None
    assert problem.startswith("the lake file lake.duckdb cannot be opened: the file is damaged")
    assert str(tmp_path) not in problem


def test_a_block_that_fails_its_checksum_is_damage(tmp_path):
    path = tmp_path / "lake.duckdb"
    DuckDBLake(path).close()
    raw = bytearray(path.read_bytes())
    raw[4096:4160] = raw[8192:8256] = b"\x55" * 64  # both header copies
    path.write_bytes(bytes(raw))
    assert "damaged" in (open_or_problem(path)[1] or "")


def test_a_good_file_opens(tmp_path):
    lake, problem = open_or_problem(tmp_path / "lake.duckdb")
    assert lake is not None and problem is None
    lake.close()


@pytest.mark.parametrize(
    ("exc", "words"),
    [
        (
            duckdb.IOException(
                "IO Error: Trying to read a database file with version number 99, but we can "
                "only read versions between 64 and 68. The database file was created with a "
                "newer version of DuckDB."
            ),
            "a newer DuckDB wrote it",
        ),
        (
            duckdb.IOException('IO Error: Could not set lock on file "x": Conflicting lock'),
            "another process has it open",
        ),
        (
            duckdb.IOException("IO Error: it is being used by another process."),
            "another process has it open",
        ),
        (
            duckdb.FatalException(
                "FATAL Error: Failed: database has been invalidated because of a previous "
                "fatal error."
            ),
            "The app opens it again by itself",
        ),
        (PermissionError(13, "Permission denied"), "Permission denied"),
    ],
)
def test_each_cause_has_its_own_words(tmp_path, exc, words):
    assert words in open_problem(tmp_path / "lake.duckdb", exc)


def test_an_unknown_cause_keeps_its_message_without_the_folder(tmp_path):
    path = tmp_path / "lake.duckdb"
    said = open_problem(path, duckdb.IOException(f'IO Error: Cannot open file "{path}": no'))
    assert "Cannot open file" in said and str(tmp_path) not in said


def test_a_lake_the_app_holds_is_not_a_bad_file(tmp_path, monkeypatch):
    path = tmp_path / "lake.duckdb"

    def held(_path):
        raise LakeLocked(path)

    monkeypatch.setattr("stonks.store.lake_open.DuckDBLake", held)
    with pytest.raises(LakeLocked):
        open_or_problem(path)


def test_only_file_errors_count_as_a_damaged_file():
    assert is_file_problem(duckdb.IOException("IO Error: could not read"))
    assert not is_file_problem(duckdb.CatalogException("Table with name x does not exist"))
    assert not is_file_problem(RuntimeError("refusing to drop a table with data"))
