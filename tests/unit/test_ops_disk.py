"""Free disk space (REQ-OPS-HLT-9, REQ-OPS-BAK-21)."""

from __future__ import annotations

from stonks.ops import disk
from stonks.ops.disk import DiskSpace, format_bytes, measure, same_disk


def test_measure_reads_the_disk_of_a_folder_that_does_not_exist_yet(tmp_path):
    space = measure(tmp_path / "not" / "made" / "yet")
    assert space.total > 0
    assert 0 <= space.free <= space.total


def test_free_pct():
    assert DiskSpace(total=200, free=30).free_pct == 15.0
    assert DiskSpace(total=0, free=0).free_pct == 0.0


def test_sizes_read_in_decimal_units():
    assert format_bytes(20 * 10**9) == "20.0 GB"
    assert format_bytes(1_500_000_000_000) == "1.5 TB"
    assert format_bytes(850 * 10**6) == "850.0 MB"
    assert format_bytes(512) == "512 bytes"


def test_one_folder_is_on_its_own_disk(tmp_path):
    assert same_disk(tmp_path, tmp_path / "missing")


def test_tests_see_a_roomy_disk_unless_they_set_one(tmp_path):
    assert disk.disk_space(tmp_path).free >= 10**12
