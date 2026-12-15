"""The notification tables are made from code (REQ-NOTIF-ROUTE-13,
REQ-NOTIF-ROUTE-16): the page is current, every producer is listed, and a
producer outside the list fails."""

from __future__ import annotations

from stonks.notify.events import CATEGORIES, DEFAULT_URGENCY, Audience, Event, default_urgency
from tools import notify_tables as nt


def test_the_page_shows_the_tables_the_code_makes():
    current = nt.DOC.read_text(encoding="utf-8")
    assert nt.render(current) == current, "run: uv run python -m tools.notify_tables"


def test_every_category_has_one_default_urgency_and_events_use_it():
    assert set(DEFAULT_URGENCY) == set(CATEGORIES)
    assert DEFAULT_URGENCY["risk"] == "high"
    for category in CATEGORIES:
        event = Event(category=category, title="t", body="b", audience=Audience.admins())  # type: ignore[arg-type]
        assert event.urgency == DEFAULT_URGENCY[category]
        assert default_urgency(category, "error") == "high"
    table = nt.category_table()
    assert "| `risk` | high | 24 h |" in table and "| `signal` | normal | 12 h |" in table


def test_every_producer_in_the_code_is_in_the_list():
    sites = nt.scan()
    assert len({s.module for s in sites}) >= 12
    assert nt.problems(sites) == []


def test_a_producer_outside_the_list_fails():
    source = """
from stonks.notify.events import Audience, Event

def tell():
    return Event(category="risk", level="error", title="x", body="y", audience=Audience.admins())
"""
    [site] = nt.scan_source("somewhere/new.py", source)
    assert site.category == "risk" and site.level == "error" and site.audience == "admins"
    assert site.urgency == "default"
    found = nt.problems([site])
    assert found[0].startswith("src/stonks/somewhere/new.py:5: publishes")


def test_a_listed_producer_with_a_new_category_level_or_audience_fails():
    source = """
from stonks.notify.events import Audience, Event

def tell(pid):
    shared = {"category": "fill", "level": "info"}
    a = Event(**shared, urgency="normal", title="x", body="y", audience=Audience.owner_of(pid))
    b = Event(category="signal", title="x", body="y", audience=Audience.owner_of(pid))
    c = Event(category="fill", level="error", urgency="normal", title="x", body="y",
              audience=Audience.admins())
    return a, b, c
"""
    sites = nt.scan_source("production/fill_alerts.py", source)
    found = nt.problems(sites)
    assert not any(":6:" in p for p in found)  # the dict spread is read
    assert any(":7: category 'signal'" in p for p in found)
    assert any(":8: level 'error'" in p for p in found)
    assert any(":8: audience 'admins'" in p for p in found)
