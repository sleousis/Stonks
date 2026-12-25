"""The country of a sign-up IP from an IP to country range file (REQ-ACCT-REG-14)."""

from __future__ import annotations

import gzip
import os

from stonks.auth.geoip import CsvCountryRanges, NoCountry, country_lookup

RANGES = """\
first,last,country
1.0.0.0,1.0.0.255,AU
5.54.0.0,5.55.255.255,GR
8.8.8.0,8.8.8.255,US
10.0.0.0,10.255.255.255,ZZ
2a02:580::,2a02:587:ffff:ffff:ffff:ffff:ffff:ffff,GR
not an ip,9.9.9.9,US
"""


def test_a_range_file_names_the_country_of_public_addresses(tmp_path):
    path = tmp_path / "ranges.csv"
    path.write_text(RANGES, encoding="utf-8")
    geo = CsvCountryRanges(path)
    assert geo.ranges == 4
    assert geo.country("5.55.12.1") == "GR"
    assert geo.country("8.8.8.8") == "US"
    assert geo.country("1.0.0.0") == "AU" and geo.country("1.0.0.255") == "AU"
    assert geo.country("2a02:582:1::5") == "GR"
    assert geo.country("::ffff:5.54.1.1") == "GR"


def test_no_country_for_gaps_private_addresses_and_junk(tmp_path):
    path = tmp_path / "ranges.csv"
    path.write_text(RANGES, encoding="utf-8")
    geo = CsvCountryRanges(path)
    assert geo.country("1.0.1.0") is None  # between ranges
    assert geo.country("10.1.2.3") is None  # private, and ZZ in the file
    assert geo.country("100.101.1.1") is None  # Tailscale
    assert geo.country("127.0.0.1") is None
    assert geo.country("nonsense") is None and geo.country(None) is None


def test_a_gzipped_file_reads_the_same(tmp_path):
    path = tmp_path / "ranges.csv.gz"
    path.write_bytes(gzip.compress(RANGES.encode()))
    assert CsvCountryRanges(path).country("5.54.0.9") == "GR"


def test_the_lookup_loads_once_and_again_when_the_file_changes(tmp_path):
    path = tmp_path / "ranges.csv"
    path.write_text(RANGES, encoding="utf-8")
    first = country_lookup(path)
    assert country_lookup(path) is first
    path.write_text("8.8.8.0,8.8.8.255,CA\n", encoding="utf-8")
    stat = path.stat()
    os.utime(path, (stat.st_atime, stat.st_mtime + 5))
    assert country_lookup(path).country("8.8.8.8") == "CA"


def test_a_damaged_file_means_no_country(tmp_path):
    whole = bytearray(gzip.compress(RANGES.encode() * 50))
    whole[40:60] = b"\xff" * 20
    for n, raw in enumerate((bytes(whole), bytes(whole[:30]), b"\x1f\x8bnot gzip")):
        path = tmp_path / f"broken-{n}.csv.gz"
        path.write_bytes(raw)
        assert country_lookup(path).country("8.8.8.8") is None


def test_a_code_that_is_not_latin_letters_is_skipped(tmp_path):
    path = tmp_path / "ranges.csv"
    path.write_text("8.8.8.0,8.8.8.255,ΕΛ\n5.54.0.0,5.55.255.255,GR\n", encoding="utf-8")
    assert country_lookup(path).country("8.8.8.8") is None
    assert country_lookup(path).country("5.54.0.9") == "GR"


def test_no_file_or_a_missing_one_means_no_country(tmp_path):
    assert isinstance(country_lookup(None), NoCountry)
    assert country_lookup(tmp_path / "missing.csv").country("8.8.8.8") is None
