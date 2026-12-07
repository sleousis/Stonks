"""The ingest_runs ledger stores naive UTC times; the API must say so (Z),
or a browser reads them as local time and the Data updates page is off by
the person's offset."""

from datetime import UTC, datetime, timedelta, timezone

from stonks.app.ingest import IngestRunView


def _view(**times: datetime | None) -> IngestRunView:
    base = {
        "id": 1,
        "source": "eodhd",
        "kind": "prices",
        "tickers_ok": 1,
        "tickers_failed": 0,
        "status": "ok",
        "error": None,
    }
    return IngestRunView(**base, **times)  # type: ignore[arg-type]


def test_naive_times_are_read_as_utc():
    view = _view(
        started_at=datetime(2026, 12, 6, 18, 23), finished_at=datetime(2026, 12, 6, 18, 24)
    )
    assert view.started_at == datetime(2026, 12, 6, 18, 23, tzinfo=UTC)
    assert view.finished_at == datetime(2026, 12, 6, 18, 24, tzinfo=UTC)


def test_aware_times_are_converted_to_utc():
    cet = timezone(timedelta(hours=1))
    view = _view(started_at=datetime(2026, 12, 6, 19, 23, tzinfo=cet), finished_at=None)
    assert view.started_at == datetime(2026, 12, 6, 18, 23, tzinfo=UTC)
    assert view.finished_at is None


def test_json_times_carry_the_zone():
    view = _view(
        started_at=datetime(2026, 12, 6, 18, 23), finished_at=datetime(2026, 12, 6, 18, 24)
    )
    data = view.model_dump(mode="json")
    assert data["started_at"] == "2026-12-06T18:23:00Z"
    assert data["finished_at"] == "2026-12-06T18:24:00Z"
