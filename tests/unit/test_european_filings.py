"""Yearly figures of EU and UK companies from the free European filings
index, seen only once the index had added them (REQ-LEAD-HIST-14, P12)."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.sources.base import DataSourceError
from stonks.ingest.sources.european_filings import (
    EuropeanFilingsSource,
    parse_index,
    parse_report,
)
from stonks.store.european_facts import latest_european_facts, leis_of
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PointInTimeLake

LEI = "969500AAAAAAAAAAAA01"


def _row(n: int, end: str, added: str, *, system: str = "ESEF", json: str | None = "") -> dict:
    return {
        "type": "filing",
        "id": str(n),
        "attributes": {
            "period_end": end,
            "country": "FR",
            "fxo_id": f"{LEI}-{end}-{system}-FR-{n}",
            "date_added": added,
            "sha256": f"sha{n}",
            "json_url": f"/{LEI}/{n}.json" if json == "" else json,
        },
        "relationships": {"entity": {"data": {"type": "entity", "id": "7"}}},
    }


def _index(*rows: dict) -> dict:
    entity = {"type": "entity", "id": "7", "attributes": {"identifier": LEI, "name": "Example"}}
    return {"data": list(rows), "included": [entity]}


def _fact(concept: str, period: str, value: str, unit: str = "iso4217:EUR", **more) -> dict:
    about = {"concept": f"ifrs-full:{concept}", "entity": f"scheme:{LEI}", "period": period}
    return {"value": value, "decimals": -5, "dimensions": about | {"unit": unit} | more}


def _report(year: int, assets: float, revenue: float, prior: float | None = None) -> dict:
    facts = [
        _fact("Assets", f"{year + 1}-01-01T00:00:00", str(assets)),
        _fact("Revenue", f"{year}-01-01T00:00:00/{year + 1}-01-01T00:00:00", str(revenue)),
    ]
    if prior is not None:
        facts.append(_fact("Assets", f"{year}-01-01T00:00:00", str(prior)))
    return {"facts": {str(i): f for i, f in enumerate(facts)}}


class Session:
    def __init__(self, pages: dict[str, object]) -> None:
        self.pages, self.asked, self.agents = pages, [], set()

    def get(self, url: str, headers: dict, timeout: float):
        path = url.removeprefix("https://filings.xbrl.org")
        self.asked.append(path)
        self.agents.add(headers["User-Agent"])
        body = self.pages.get(path)

        class Response:
            status_code = 404 if body is None else body if isinstance(body, int) else 200
            content = b"{}"

            @staticmethod
            def json():
                return body

        return Response()


PAGES = {
    "/indexes/filings-2022.json": _index(_row(1, "2022-12-31", "2023-05-10 09:00:00.5")),
    "/indexes/filings-2023.json": _index(
        _row(2, "2023-12-31", "2024-04-20 10:00:00"),
        _row(3, "2023-12-31", "2024-04-20 11:00:00", json=None),
    ),
    # an older year the index added late, with the value since corrected
    "/indexes/filings-2021.json": _index(_row(4, "2021-12-31", "2024-09-01 08:00:00")),
    f"/{LEI}/1.json": _report(2022, 100.0, 50.0, prior=90.0),
    f"/{LEI}/2.json": _report(2023, 120.0, 60.0, prior=101.0),
    f"/{LEI}/4.json": _report(2021, 95.0, 40.0),
}


def _source(pages=PAGES) -> EuropeanFilingsSource:
    return EuropeanFilingsSource(session=Session(pages), sleep=lambda _: None)


def test_only_whole_company_yearly_figures_are_read():
    year = "2023-01-01T00:00:00/2024-01-01T00:00:00"
    facts = [
        _fact("Assets", "2024-01-01T00:00:00", "10.0"),
        _fact("Assets", "2024-01-01T00:00:00", "9.5") | {"decimals": 0},
        _fact("Assets", "2024-01-01T00:00:00", "4.0", **{"ifrs-full:SegmentsAxis": "x:Retail"}),
        _fact("Revenue", "2023-07-01T00:00:00/2024-01-01T00:00:00", "5.0"),
        _fact("ProfitLoss", year, "3.0"),
        _fact("BasicEarningsLossPerShare", year, "1.5", unit="iso4217:GBP/xbrli:shares"),
        _fact("Assets", "2025-01-01T00:00:00", "99.0"),
        _fact("Goodwill", "2024-01-01T00:00:00", "nil"),
    ]
    got = parse_report({"facts": {str(i): f for i, f in enumerate(facts)}}, date(2023, 12, 31))
    assert {(f.concept, f.unit, f.start, f.end, f.value) for f in got} == {
        # the more precise of the two, dated on the day the year ended
        ("ifrs-full:Assets", "EUR", None, date(2023, 12, 31), 9.5),
        (
            "ifrs-full:BasicEarningsLossPerShare",
            "GBP/shares",
            date(2023, 1, 1),
            date(2023, 12, 31),
            1.5,
        ),
    }


def test_the_index_gives_eu_and_uk_reports_with_figures_only():
    rows = [
        _row(1, "2023-12-31", "2024-05-01 00:00:00"),
        _row(2, "2023-12-31", "2024-04-01 00:00:00", system="UKSEF"),
        _row(3, "2023-12-31", "2024-04-01 00:00:00", system="UAIFRS"),
        _row(4, "2023-12-31", "2024-04-01 00:00:00", json=None),
        _row(5, "2023-12-31", "2024-04-01 00:00:00", json="https://elsewhere.example/x.json"),
    ]
    assert [f.sha256 for f in parse_index(_index(*rows), [LEI.lower()])] == ["sha2", "sha1"]
    assert parse_index(_index(*rows), ["969500BBBBBBBBBBBB02"]) == []


def test_each_correction_is_a_version_and_a_late_old_report_corrects_nothing():
    rows = _source().fetch_european_facts(LEI, [2021, 2022, 2023])
    assets = [(r.period_end.year, r.value, r.filing_sha256) for r in rows if "Assets" in r.concept]
    assert sorted(assets) == [
        (2021, 90.0, "sha1"),
        (2022, 100.0, "sha1"),
        (2022, 101.0, "sha2"),
        (2023, 120.0, "sha2"),
    ]
    # its revenue was not known before, so the late report still adds it
    late = [r for r in rows if r.filing_sha256 == "sha4"]
    assert [(r.line_item, r.value, r.known_at) for r in late] == [
        ("revenue", 40.0, datetime(2024, 9, 2))
    ]


@pytest.fixture
def lake():
    with DuckDBLake(":memory:") as lake:
        lake.migrate()
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class, lei) VALUES ('EX.PA', 'equity', ?),"
            " ('EX.LSE', 'equity', ?), ('NONE.PA', 'equity', NULL)",
            [LEI, LEI],
        )
        yield lake


def test_a_decision_sees_a_figure_only_after_the_index_added_it(lake):
    assert leis_of(lake) == {LEI: ["EX.LSE", "EX.PA"]}
    assert leis_of(lake, ["NONE.PA"]) == {}
    pipeline = IngestPipeline(_source(), lake)
    assert pipeline.run_european_facts([LEI], [2021, 2022, 2023]).tickers_ok == 1

    def total_assets(day: datetime) -> dict[int, float]:
        seen = PointInTimeLake(lake, day).get_european_facts(["EX.PA"])
        seen = latest_european_facts(seen)
        if seen.empty:
            return {}
        seen = seen[seen["line_item"] == "total_assets"]
        return {d.year: v for d, v in zip(seen["period_end"], seen["value"], strict=True)}

    assert total_assets(datetime(2023, 5, 10)) == {}
    assert total_assets(datetime(2023, 5, 11)) == {2021: 90.0, 2022: 100.0}
    # the correction of 2022 is invisible until the next report was added
    assert total_assets(datetime(2024, 4, 20)) == {2021: 90.0, 2022: 100.0}
    assert total_assets(datetime(2024, 4, 21)) == {2021: 90.0, 2022: 101.0, 2023: 120.0}

    # a second run adds nothing
    before = len(lake.get_european_facts())
    IngestPipeline(_source(), lake).run_european_facts([LEI], [2021, 2022, 2023])
    assert len(lake.get_european_facts()) == before


def test_one_broken_report_is_skipped_and_all_broken_is_an_error():
    broken = PAGES | {f"/{LEI}/1.json": 500}
    assert _source(broken).fetch_european_facts(LEI, [2022, 2023])
    with pytest.raises(DataSourceError, match="500"):
        _source(broken).fetch_european_facts(LEI, [2022])
    # a year without an index file has no reports
    assert _source().fetch_european_facts(LEI, [1999]) == []


@pytest.mark.parametrize(
    "facts",
    [
        ["not a map"],
        {"a": "text"},
        {
            "a": {
                "value": "1",
                "decimals": "many",
                "dimensions": {
                    "concept": "ifrs-full:Assets",
                    "unit": "iso4217:EUR",
                    "period": "2023-01-01T00:00:00",
                },
            }
        },
    ],
)
def test_a_malformed_report_is_skipped_like_a_broken_one(facts):
    broken = PAGES | {f"/{LEI}/1.json": {"facts": facts}}
    assert _source(broken).fetch_european_facts(LEI, [2022, 2023])
    with pytest.raises(DataSourceError, match="malformed"):
        _source(broken).fetch_european_facts(LEI, [2022])


def test_the_client_names_itself_and_reads_each_index_once():
    session = Session(PAGES)
    source = EuropeanFilingsSource(session=session, sleep=lambda _: None)
    source.filings([LEI], [2023])
    source.filings([LEI], [2023])
    assert session.asked == ["/indexes/filings-2023.json"] and session.agents == {"stonks"}
