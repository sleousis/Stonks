"""The country of an IP address (REQ-ACCT-REG-14), for the sign-ups list.

Stonks ships no geo-IP data. An admin who wants countries downloads a free
IP to country range file and points ``[accounts] geoip_country_file`` at it.
The reader takes the common CSV layout, one range per line,
``first_ip,last_ip,country_code`` (for example DB-IP's "IP to Country Lite",
CC BY 4.0, no account needed), plain or gzipped. Without a file, or for an
address the file does not cover, there is no country and the list keeps its
words (Tailscale, Home network, Internet).

The ranges load once per file (and again when the file changes) into
compact numpy arrays: about 18 bytes a range, so a full world file costs
some 12 MB and a lookup is one binary search. IPv6 ranges are kept to their
first 64 bits, the network part, which is as fine as any country list goes.
"""

from __future__ import annotations

import csv
import gzip
import io
import ipaddress
import threading
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np

from stonks.logging import get_logger

_log = get_logger(__name__)

#: Codes some files use for "no country": reserved, unknown, anonymous.
_NO_COUNTRY = frozenset({"ZZ", "XX", "A1", "A2", "O1", "--"})


class CountryLookup(ABC):
    """IP address to ISO 3166-1 alpha-2 country code, or None."""

    @abstractmethod
    def country(self, ip: str | None) -> str | None: ...


class NoCountry(CountryLookup):
    """No geo-IP file: never a country."""

    def country(self, ip: str | None) -> str | None:
        return None


class _Ranges:
    """Sorted ``[start, end]`` ranges of one IP version with a country each."""

    def __init__(self, rows: list[tuple[int, int, int]]) -> None:
        rows.sort()
        self.starts = np.fromiter((r[0] for r in rows), dtype=np.uint64, count=len(rows))
        self.ends = np.fromiter((r[1] for r in rows), dtype=np.uint64, count=len(rows))
        self.codes = np.fromiter((r[2] for r in rows), dtype=np.uint16, count=len(rows))

    def find(self, key: int) -> int | None:
        at = int(np.searchsorted(self.starts, np.uint64(key), side="right")) - 1
        if at < 0 or key > int(self.ends[at]):
            return None
        return int(self.codes[at])


def _key(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> int:
    return int(addr) if addr.version == 4 else int(addr) >> 64


def _code(text: str) -> int | None:
    code = text.strip().upper()
    if len(code) != 2 or not (code.isascii() and code.isalpha()) or code in _NO_COUNTRY:
        return None
    return (ord(code[0]) << 8) | ord(code[1])


def _text(code: int) -> str:
    return chr(code >> 8) + chr(code & 0xFF)


class CsvCountryRanges(CountryLookup):
    """A ``first_ip,last_ip,country_code`` range file, plain or ``.gz``.
    Lines that do not parse (a header, a comment) are skipped."""

    def __init__(self, path: Path) -> None:
        v4: list[tuple[int, int, int]] = []
        v6: list[tuple[int, int, int]] = []
        skipped = 0
        raw = path.read_bytes()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        for row in csv.reader(io.StringIO(raw.decode("utf-8", errors="replace"))):
            if len(row) < 3:
                skipped += 1
                continue
            try:
                first = ipaddress.ip_address(row[0].strip())
                last = ipaddress.ip_address(row[1].strip())
            except ValueError:
                skipped += 1
                continue
            code = _code(row[2])
            if code is None or first.version != last.version:
                continue
            (v4 if first.version == 4 else v6).append((_key(first), _key(last), code))
        self._v4 = _Ranges(v4)
        self._v6 = _Ranges(v6)
        self.ranges = len(v4) + len(v6)
        _log.info("geoip.loaded", ranges=self.ranges, skipped=skipped)

    def country(self, ip: str | None) -> str | None:
        if not ip:
            return None
        try:
            addr = ipaddress.ip_address(ip.strip())
        except ValueError:
            return None
        if addr.version == 6 and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        if not addr.is_global:
            return None
        found = (self._v4 if addr.version == 4 else self._v6).find(_key(addr))
        return None if found is None else _text(found)


_lock = threading.Lock()
_loaded: dict[Path, tuple[float, CountryLookup]] = {}


def country_lookup(path: Path | None) -> CountryLookup:
    """The lookup for ``path``, loaded once and again after the file
    changes. No path, a missing file or one that does not read: no country
    (logged, never raised: the sign-ups list must always show)."""
    if path is None:
        return NoCountry()
    try:
        stamp = path.stat().st_mtime
    except OSError:
        _log.warning("geoip.missing", path=str(path))
        return NoCountry()
    with _lock:
        hit = _loaded.get(path)
        if hit is not None and hit[0] == stamp:
            return hit[1]
        try:
            lookup: CountryLookup = CsvCountryRanges(path)
        except Exception as exc:  # a damaged download must not hide the sign-ups list
            _log.warning("geoip.unreadable", path=str(path), error_type=type(exc).__name__)
            lookup = NoCountry()
        _loaded.clear()
        _loaded[path] = (stamp, lookup)
        return lookup
