"""Indices for the ticker field (GET /api/market/indices and
/api/market/indices/{id}/members): stored histories with their member
counts, indices an index source can fetch, members on a day, and the
fetch-and-store path with its 403, 404, 502 and 503 answers."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.errors import ConfigurationError
from stonks.app.indices import IndexService
from stonks.app.services import Services
from stonks.store.lake import DuckDBLake
from stonks.universes import UniverseStore
from stonks.universes.base import IndexChange, IndexHistory
from stonks.universes.index_sources.base import IndexSource, IndexSourceError
from tests.integration.app.test_api import REMOTE


class TinySource(IndexSource):
    source_id = "tiny_source"
    index_ids: ClassVar[tuple[str, ...]] = ("tiny",)
    index_names: ClassVar[dict[str, str]] = {"tiny": "Tiny Three", "sp500": "S&P 500"}
    priority: ClassVar[int] = 10
    calls: ClassVar[list[str]] = []

    def fetch(self, index_id: str) -> IndexHistory:
        TinySource.calls.append(index_id)
        return IndexHistory(
            index_id=index_id,
            as_of=date(2026, 6, 1),
            constituents=("AAA.US", "BBB.US", "CCC.US"),
            source=self.source_id,
        )


class BrokenSource(IndexSource):
    source_id = "broken_source"
    index_ids: ClassVar[tuple[str, ...]] = ("broken",)
    index_names: ClassVar[dict[str, str]] = {"broken": "Broken Index"}

    def fetch(self, index_id: str) -> IndexHistory:
        raise IndexSourceError("the vendor said no")


class UnsetSource(IndexSource):
    source_id = "unset_source"
    index_ids: ClassVar[tuple[str, ...]] = ("unset",)
    index_names: ClassVar[dict[str, str]] = {"unset": "Needs A Key", "nasdaq100": "Nasdaq 100"}

    def fetch(self, index_id: str) -> IndexHistory:  # pragma: no cover - never built
        raise AssertionError("not configured")


BASE = "https://testserver"

SOURCES = {cls.source_id: cls for cls in (TinySource, BrokenSource, UnsetSource)}


def _build(source_id: str) -> IndexSource:
    if source_id == "unset_source":
        raise ConfigurationError("unset_source needs a key")
    return SOURCES[source_id]()


@pytest.fixture
def stored(settings, seeded) -> None:
    """sp500: a snapshot of three on 2026-01-02, DDD joins on 2026-02-02
    and CCC leaves on 2026-03-02."""
    with DuckDBLake(settings.lake.path) as lake:
        UniverseStore(lake).save_index_history(
            IndexHistory(
                index_id="sp500",
                as_of=date(2026, 1, 2),
                constituents=("AAA.US", "BBB.US", "CCC.US"),
                changes=(
                    IndexChange("DDD.US", date(2026, 2, 2), "add"),
                    IndexChange("CCC.US", date(2026, 3, 2), "remove"),
                ),
                source="import",
            )
        )


@pytest.fixture
def app(settings, seeded, fake_source, auth, stored):
    TinySource.calls.clear()
    settings.api.allowed_hosts = ["testserver"]
    ctx = AppContext(settings, source_factory=lambda: fake_source)
    svc = Services.create(ctx)
    svc.indices = IndexService(ctx, svc.runner, sources=SOURCES, build=_build)
    application = create_app(settings, services=svc)
    application.state.auth = auth
    return application


@pytest.fixture
def client(app):
    with TestClient(app, client=REMOTE, base_url=BASE) as c:
        yield c


def _list(client, who) -> list[dict]:
    res = client.get("/api/market/indices", headers=who["headers"])
    assert res.status_code == 200, res.text
    return res.json()


def test_list_stored_first_with_counts_then_fetchable(client, people):
    rows = _list(client, people["vic"])
    assert [r["id"] for r in rows] == ["sp500", "nasdaq100", "broken", "unset", "tiny"]
    sp = rows[0]
    assert sp["stored"] is True
    assert sp["name"] == "S&P 500"
    assert sp["members"] == 3  # AAA, BBB, DDD today
    assert sp["source"] == "import"
    assert sp["as_of"] == datetime.now(UTC).date().isoformat()
    tiny = rows[-1]
    assert tiny == {
        "id": "tiny",
        "name": "Tiny Three",
        "source": "tiny_source",
        "members": None,
        "as_of": None,
        "stored": False,
    }


def test_members_from_stored_history(client, people):
    url = "/api/market/indices/sp500/members"
    early = client.get(url, params={"as_of": "2026-01-15"}, headers=people["vic"]["headers"])
    assert early.status_code == 200, early.text
    assert early.json()["tickers"] == ["AAA.US", "BBB.US", "CCC.US"]
    assert early.json()["name"] == "S&P 500"
    now = client.get(url, headers=people["vic"]["headers"]).json()
    assert now["tickers"] == ["AAA.US", "BBB.US", "DDD.US"]
    assert now["as_of"] == datetime.now(UTC).date().isoformat()
    assert now["source"] == "import"
    assert TinySource.calls == []


def test_fetch_stores_then_answers(client, people):
    res = client.get("/api/market/indices/tiny/members", headers=people["alice"]["headers"])
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["tickers"] == ["AAA.US", "BBB.US", "CCC.US"]
    assert body["source"] == "tiny_source"
    assert body["name"] == "Tiny Three"
    # stored now: the next read and the list use the lake, no second fetch
    again = client.get("/api/market/indices/tiny/members", headers=people["vic"]["headers"])
    assert again.json()["tickers"] == body["tickers"]
    assert TinySource.calls == ["tiny"]
    tiny = next(r for r in _list(client, people["vic"]) if r["id"] == "tiny")
    assert tiny["stored"] is True and tiny["members"] == 3


def test_fetch_needs_lab_run(client, people):
    res = client.get("/api/market/indices/tiny/members", headers=people["vic"]["headers"])
    assert res.status_code == 403
    assert "vendor" in res.json()["detail"]
    assert TinySource.calls == []


def test_unknown_index_is_404(client, people):
    res = client.get("/api/market/indices/nope/members", headers=people["alice"]["headers"])
    assert res.status_code == 404


def test_vendor_failure_is_502(client, people):
    res = client.get("/api/market/indices/broken/members", headers=people["alice"]["headers"])
    assert res.status_code == 502
    detail = res.json()["detail"]
    assert detail.startswith("Could not fetch broken from")
    assert "the vendor said no" not in detail  # raw vendor text stays in the log


def test_no_configured_source_is_503(client, people):
    res = client.get("/api/market/indices/unset/members", headers=people["alice"]["headers"])
    assert res.status_code == 503


def test_offers_from_the_real_registry():
    """sp500 is served by EODHD first (full history with delisted names),
    with Wikipedia as the other source."""
    from stonks.universes.index_catalog import index_offers

    offers = index_offers()
    sp = [o for o in offers if o.index_id == "sp500"]
    assert [o.source_id for o in sp] == ["eodhd", "wikipedia_sp500"]
    assert sp[0].name == "S&P 500"
    ids = {o.index_id for o in offers}
    assert {"nasdaq100", "dow_jones_industrial", "russell2000"} <= ids
