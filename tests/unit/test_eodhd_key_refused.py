"""REQ-DATA-SRC-13 at the EODHD adapter: a refused or missing key (HTTP 401,
or a 403 that is not the free-tier answer) raises ``KeyRefusedError`` on the
first answer, is never retried and never carries the key."""

from __future__ import annotations

import pytest

from stonks.ingest.key_refusals import key_fingerprint
from stonks.ingest.sources import eodhd
from stonks.ingest.sources.base import KeyRefusedError
from stonks.ingest.sources.eodhd import EodhdFreeTierError
from tests.unit.test_eodhd_backfill_support import SECRET, _Response, _Session, _source


@pytest.fixture
def sleeps(monkeypatch):
    out: list[float] = []
    monkeypatch.setattr(eodhd.time, "sleep", lambda s: out.append(s))
    return out


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (401, "Unauthenticated"),
        (401, ""),
        (403, "Invalid API token"),
        (403, "Wrong API key"),
    ],
)
def test_a_refused_key_is_not_retried_and_names_the_key_by_fingerprint(sleeps, status, body):
    session = _Session({"/eod/AAPL.US": _Response(status, body)})
    with pytest.raises(KeyRefusedError) as caught:
        list(_source(session).fetch_prices("AAPL.US"))
    assert len(session.requests) == 1  # never retried
    assert sleeps == []
    assert caught.value.source_id == "eodhd"
    assert caught.value.key_fingerprint == key_fingerprint(SECRET)
    assert SECRET not in str(caught.value)


def test_the_free_tier_answer_is_not_a_refused_key(sleeps):
    session = _Session({"/fundamentals/AAPL.US": _Response(403, "Only EOD data allowed")})
    with pytest.raises(EodhdFreeTierError):
        _source(session).fetch_fundamentals("AAPL.US")
    bare = _Session({"/fundamentals/AAPL.US": _Response(403, "Forbidden")})
    with pytest.raises(EodhdFreeTierError):
        _source(bare).fetch_fundamentals("AAPL.US")


def test_the_source_names_its_key_by_fingerprint_only():
    source = _source(_Session({}))
    assert source.key_fingerprint == key_fingerprint(SECRET)
    assert SECRET not in (source.key_fingerprint or "")
