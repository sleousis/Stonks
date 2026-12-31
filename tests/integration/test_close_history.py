"""The closes that value a portfolio's past days (``fx.valuation.load_closes``)."""

from __future__ import annotations

from datetime import date, datetime

from stonks.fx.valuation import load_closes

START, END = date(2026, 3, 2), date(2026, 3, 4)


def _bar(lake, ticker: str, day: date, close: float | None) -> None:
    lake.con.execute(
        "INSERT INTO bars (ticker, timestamp, interval, close) VALUES (?, ?, '1d', ?)",
        [ticker, datetime.combine(day, datetime.min.time()), close],
    )


def test_only_the_last_close_before_the_first_day_is_read(lake, monkeypatch):
    for day, close in ((date(2020, 1, 2), 1.0), (date(2026, 2, 27), 10.0), (END, 12.0)):
        _bar(lake, "A.US", day, close)
    _bar(lake, "A.US", date(2026, 3, 5), 99.0)  # after the last day
    _bar(lake, "OLD.US", date(2021, 5, 3), 3.0)  # stopped trading long before
    rows: list[int] = []
    real = type(lake).sql

    def counted(self, *args, **kwargs):
        df = real(self, *args, **kwargs)
        rows.append(len(df))
        return df

    monkeypatch.setattr(type(lake), "sql", counted)
    closes = load_closes(lake, ["A.US", "OLD.US"], START, END)
    assert sum(rows) == 3  # one close before the first day each, one inside
    assert closes.close("A.US", START) == 10.0
    assert closes.close("A.US", END) == 12.0
    assert closes.close("OLD.US", END) == 3.0
    assert closes.close("A.US", date(2026, 2, 26)) is None


def test_a_close_on_the_first_day_values_it(lake):
    _bar(lake, "A.US", START, 11.0)
    assert load_closes(lake, ["A.US"], START, END).close("A.US", START) == 11.0


def test_no_tickers_read_nothing():
    assert load_closes(None, [], START, END).close("A.US", END) is None
