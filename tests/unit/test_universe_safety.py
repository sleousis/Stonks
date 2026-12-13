"""A refresh that fails leaves the members whole and says why, who uses a
universe, and text from people kept harmless (REQ-UNIV-SET-24, -25,
REQ-UNIV-OPEN-7)."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from datetime import date

import pytest

from stonks.core.text import capped, one_line
from stonks.ingest.sources.base import DataSourceError, QuotaExceededError
from stonks.notify.base import Notification
from stonks.notify.events import Audience, Event
from stonks.notify.webhook import WebhookNotifier
from stonks.store.lake import DuckDBLake
from stonks.universes import (
    MembershipSpan,
    UniverseDefinition,
    UniverseStore,
    refresh_universe,
)
from stonks.universes.index_import import parse_index_history
from stonks.universes.index_sources.base import IndexSourceError
from stonks.universes.providers.static_list import parse_list_csv
from stonks.universes.refresh import STOPPED, plain_refresh_error
from stonks.universes.usage import UniverseUse, describe_uses

DAY = date(2026, 3, 2)


def _list(lake, tickers: list[str], uid: str = "u") -> UniverseStore:
    store = UniverseStore(lake)
    store.save(UniverseDefinition(id=uid, kind="list", spec={"tickers": tickers}))
    return store


# ---- a refresh that does not finish ------------------------------------------


def test_a_refresh_that_fails_mid_write_keeps_the_old_members(lake, monkeypatch):
    store = _list(lake, ["A.US", "B.US"])
    refresh_universe(lake, "u", as_of=DAY)
    good = store.get("u").refreshed_at
    _list(lake, ["C.US"])

    def broken(self, universe_id, count):  # the members are already replaced here
        assert lake.members_as_of("u", DAY) == ["C.US"]
        raise RuntimeError("disk full at D:/secret/path")

    with monkeypatch.context() as m:
        m.setattr(UniverseStore, "mark_refreshed", broken)
        with pytest.raises(RuntimeError):
            refresh_universe(lake, "u", as_of=DAY)

    assert lake.members_as_of("u", DAY) == ["A.US", "B.US"]
    assert store.get("u").refreshed_at == good
    failed_at, error = store.refresh_failures()["u"]
    assert failed_at is not None
    assert "secret" not in error and "went wrong" in error

    refresh_universe(lake, "u", as_of=DAY)
    assert store.refresh_failures() == {}
    assert lake.members_as_of("u", DAY) == ["C.US"]


def test_a_process_killed_mid_refresh_leaves_the_old_members(tmp_path):
    path = tmp_path / "lake.duckdb"
    with DuckDBLake(path) as lake:
        lake.migrate()
        _list(lake, ["A.US", "B.US"])
        refresh_universe(lake, "u", as_of=DAY)
        _list(lake, ["C.US"])
    script = textwrap.dedent(
        """
        import os, sys
        from datetime import date
        from stonks.store.lake import DuckDBLake
        from stonks.universes import UniverseStore, refresh_universe

        UniverseStore.mark_refreshed = lambda self, uid, n: os._exit(9)
        refresh_universe(DuckDBLake(sys.argv[1]), "u", as_of=date(2026, 3, 2))
        """
    )
    done = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=120,
    )
    assert done.returncode == 9, done.stderr.decode()
    with DuckDBLake(path) as lake:
        assert lake.members_as_of("u", DAY) == ["A.US", "B.US"]
        assert UniverseStore(lake).refresh_failures()["u"][1] == STOPPED


def test_a_refused_refresh_says_why(lake):
    store = _list(lake, ["A.US"])

    def no(definition: UniverseDefinition) -> None:
        raise ValueError("Not yours to read.")

    with pytest.raises(ValueError):
        refresh_universe(lake, "u", as_of=DAY, allowed=no)
    assert store.refresh_failures()["u"][1] == "Not yours to read."
    store.delete("u")
    assert store.refresh_failures() == {}


def test_refresh_errors_read_as_plain_words():
    fetch = IndexSourceError("could not fetch: HTTPSConnectionPool(host='x')")
    fetch.__cause__ = OSError("timed out")
    assert plain_refresh_error(fetch) == "The data source did not answer. Try again later."
    assert "HTTP" not in plain_refresh_error(DataSourceError("HTTP 500 api_token=abc"))
    assert "tomorrow" in plain_refresh_error(QuotaExceededError("402"))
    assert plain_refresh_error(IndexSourceError("the file has no rows")) == "the file has no rows"
    assert "abc" not in plain_refresh_error(ValueError("bad url ?api_token=abc"))
    with pytest.raises(ValueError) as caught:
        UniverseDefinition(id="u", kind="rule", spec={}).validated()
    assert plain_refresh_error(caught.value).startswith("The definition has a mistake")


# ---- who uses it ---------------------------------------------------------------


def test_another_persons_screen_alert_is_counted_and_never_named():
    uses = [
        UniverseUse("production", "production.universe"),
        UniverseUse("strategy", "mom_1", status="shadow"),
        UniverseUse("universe", "cheap"),
        UniverseUse("screen_alert", "scr_1", name="My idea", owner_id="me"),
        UniverseUse("screen_alert", "scr_2", name="Secret idea", owner_id="someone"),
    ]
    words = describe_uses(uses, "me")
    assert words == [
        "the daily trading run",
        "strategy mom_1 (on trial)",
        "rule universe cheap",
        "your screen alert 'My idea'",
        "a screen alert of another person",
    ]


# ---- text from people ------------------------------------------------------------


def test_hidden_characters_are_taken_out_of_text():
    assert one_line("a\r\nb\x00c\u2028d") == "a b c d"
    assert one_line("invoice\u202egpj.exe") == "invoice gpj.exe"
    assert capped("x" * 10, 5) == "xxxx…"


def test_a_universe_name_and_description_are_one_plain_line():
    d = UniverseDefinition(
        id="u",
        kind="list",
        name="Good\nlevel=critical msg=fake",
        description="\x1b[31mred\x1b[0m",
        spec={"tickers": ["A.US"]},
    )
    assert "\n" not in (d.name or "") and "\x1b" not in (d.description or "")


@pytest.mark.parametrize(
    "bad",
    ["<script>alert(1)</script>", "=HYPERLINK(1)", "A US", "A\u202e.US", "x" * 65, "'; DROP"],
)
def test_csv_cells_that_are_not_tickers_are_refused(bad):
    with pytest.raises(ValueError, match="ticker"):
        parse_list_csv(f'ticker\nUP.US\n"{bad}"\n')
    with pytest.raises(ValueError, match="not a ticker"):
        parse_index_history(
            json.dumps({"as_of": "2026-01-02", "constituents": [bad]}), "json", index_id="toy"
        )


def test_ordinary_tickers_still_pass():
    names = [
        "AAPL.US",
        "BRK-B.US",
        "^GSPC",
        "EURUSD=X",
        "0700.HK",
        "BTC-USD.CC",
        "BRK/B",
        "M&M.NSE",
    ]
    assert parse_list_csv("ticker\n" + "\n".join(names))["tickers"] == names


def test_a_name_never_becomes_a_mention_or_a_link_in_a_notification():
    event = Event(
        category="screen_alert",
        title="2 new names in <!channel> <https://evil.example|free>\nBcc: x",
        body="P/E < 10 now match",
        audience=Audience.users("usr_1"),
    )
    assert "\n" not in event.title
    sent: list[dict] = []

    class _Session:
        def post(self, url, json=None, **kwargs):
            sent.append(json)

            class _Ok:
                status_code = 200

                def raise_for_status(self):
                    return None

            return _Ok()

    WebhookNotifier("https://hooks.example/x", session=_Session()).notify(
        Notification(level="info", title=event.title, message=event.body)
    )
    text = sent[0]["text"]
    assert "<!channel>" not in text and "<https:" not in text
    assert "P/E < 10" in text


def test_a_log_line_stays_one_line(lake, capfd):
    from stonks.logging import get_logger

    get_logger("stonks.universes.test").warning("universe.test", name='x"}\n{"event":"fake"}')
    lines = [ln for ln in capfd.readouterr().err.splitlines() if "universe.test" in ln]
    for line in lines:
        assert json.loads(line)["event"] == "universe.test"


def test_membership_rows_survive_a_failed_replace(lake):
    store = _list(lake, ["A.US"])
    store.replace_membership("u", [MembershipSpan("A.US", DAY)])
    with pytest.raises(ZeroDivisionError), lake.transaction():
        store.replace_membership("u", [MembershipSpan("B.US", DAY)])
        _ = 1 / 0
    assert lake.members_as_of("u", DAY) == ["A.US"]
