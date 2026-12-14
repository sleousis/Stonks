"""Stored file paths written on Windows still resolve on Linux (containers).

Old registry rows hold absolute Windows paths, and a relative path written
on Windows may use backslashes. On Linux neither is a path to the bundle
unless it is normalised at read time.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.core.paths import looks_absolute, resolve_stored_path, stored_parts


@pytest.mark.parametrize(
    ("stored", "parts"),
    [
        ("mom_1a2b", ["mom_1a2b"]),
        ("mom_1a2b/versions/v2", ["mom_1a2b", "versions", "v2"]),
        ("mom_1a2b\\versions\\v2", ["mom_1a2b", "versions", "v2"]),
        ("./mom_1a2b", ["mom_1a2b"]),
        (
            "C:\\Git\\Stonks\\data\\artifacts\\mom",
            ["C:", "Git", "Stonks", "data", "artifacts", "mom"],
        ),
    ],
)
def test_stored_parts_split_on_both_separators(stored: str, parts: list[str]) -> None:
    assert stored_parts(stored) == parts


@pytest.mark.parametrize(
    "stored",
    ["C:\\Git\\x", "c:/Git/x", "\\\\server\\share\\x", "/srv/stonks/data/artifacts/x"],
)
def test_absolute_spellings_are_seen_on_any_os(stored: str) -> None:
    assert looks_absolute(stored)


@pytest.mark.parametrize("stored", ["mom", "mom\\versions\\v1", "mom/versions/v1"])
def test_relative_spellings_are_not_absolute(stored: str) -> None:
    assert not looks_absolute(stored)


def test_relative_backslash_path_joins_under_the_base(tmp_path: Path) -> None:
    base = tmp_path / "artifacts"
    assert resolve_stored_path("mom\\versions\\v2", base) == base / "mom" / "versions" / "v2"


def test_windows_absolute_path_maps_to_the_tail_under_the_base(tmp_path: Path) -> None:
    base = tmp_path / "artifacts"
    (base / "mom_1" / "versions" / "v3").mkdir(parents=True)
    stored = "C:\\Git\\Stonks\\data\\eodhd\\artifacts\\mom_1\\versions\\v3"
    assert resolve_stored_path(stored, base) == base / "mom_1" / "versions" / "v3"


def test_folder_name_matches_without_case(tmp_path: Path) -> None:
    base = tmp_path / "artifacts"
    (base / "mom_1").mkdir(parents=True)
    assert resolve_stored_path("C:\\data\\Artifacts\\mom_1", base) == base / "mom_1"


def test_foreign_absolute_path_falls_back_to_the_bundle_name(tmp_path: Path) -> None:
    base = tmp_path / "artifacts"
    (base / "mom_1").mkdir(parents=True)
    # the old data folder had another name for the artifacts folder
    assert resolve_stored_path("D:\\old\\bundles\\mom_1", base) == base / "mom_1"


def test_missing_foreign_bundle_still_points_under_the_base(tmp_path: Path) -> None:
    base = tmp_path / "artifacts"
    got = resolve_stored_path("C:\\x\\artifacts\\gone_1\\versions\\v2", base)
    assert got == base / "gone_1" / "versions" / "v2"


def test_native_absolute_path_outside_the_base_is_never_returned(tmp_path: Path) -> None:
    base = tmp_path / "artifacts"
    elsewhere = tmp_path / "elsewhere" / "mom_1"
    elsewhere.mkdir(parents=True)
    assert resolve_stored_path(str(elsewhere), base) == base / "mom_1"  # REQ-STRAT-SEC-9


def test_registry_reads_a_windows_row(tmp_path: Path) -> None:
    from stonks.registry.store import StrategyRegistry

    base = tmp_path / "artifacts"
    (base / "mom_1").mkdir(parents=True)
    reg = StrategyRegistry.__new__(StrategyRegistry)
    reg._artifacts_dir = base  # only the path logic is under test
    assert reg.resolve_artifact_path("C:\\Git\\Stonks\\data\\artifacts\\mom_1") == base / "mom_1"
    assert reg.resolve_artifact_path("mom_1\\versions\\v2") == base / "mom_1" / "versions" / "v2"
