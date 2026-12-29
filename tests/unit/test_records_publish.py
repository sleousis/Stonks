"""Publishing a sealed record (REQ-LEAD-PUB-1, -2, -3, -10): the install's
gate, the exact files, what may never be in them, and a page that loads
from any static host."""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import re
import sqlite3
import threading
import urllib.request
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from stonks.core.clock import FixedClock
from stonks.records import RecordError, declare_record, list_entries, seal_due, verify_record
from stonks.records.publish import (
    IndexLine,
    index_line_allowed,
    preview_files,
    publication,
    publish_record,
    publishing_open,
    record_check,
    set_publish_switch,
    switch_blockers,
    update_published,
    withdraw_record,
)
from stonks.records.publish.files import PublicFile, PublicFiles, published_files
from stonks.records.publish.person import PersonRecords
from stonks.records.publish.privacy import KEYS, check_label, privacy_problems, private_words
from stonks.records.publish.publishing import UpdateRun
from stonks.records.settings import PublishSettings, RecordsSettings
from stonks.records.timestamps import set_outside_timestamps
from stonks.records.verify import chain_problem

PF = "pf_public"
DECLARED = FixedClock(datetime(2027, 1, 4, 18, 0, tzinfo=UTC))
LATER = FixedClock(datetime(2027, 1, 12, 22, 0, tzinfo=UTC))
LABEL = "Slow trend, real money"

#: Everything about the owner and the book that must never be public.
SECRETS = {
    "owner name": "Aristea Papadaki",
    "first name": "Aristea",
    "email": "aristea.papadaki@example.com",
    "account": "U7654321",
    "ticker": "NVDA",
    "ticker id": "NVDA.US",
    "benchmark": "SPY",
    "order": "ord_secret_1",
    "portfolio": PF,
    "strategy": "momentum_secret",
    "record name": "My private record name",
    "value": "10302.55",
    "value with commas": "10,302.55",
    "price": "190.37",
    "quantity": "13.25",
    "fee": "1.07",
}


@pytest.fixture
def host_dir(tmp_path):
    folder = tmp_path / "public"
    folder.mkdir()
    return folder


@pytest.fixture
def settings(host_dir) -> PublishSettings:
    return PublishSettings(folder=str(host_dir), base_url="https://records.example.org")


@pytest.fixture
def record(state):
    state.execute(
        "INSERT INTO users (id, email, display_name, role, created_at)"
        " VALUES ('usr_a', ?, ?, 'trader', '2026-01-01')",
        [SECRETS["email"], SECRETS["owner name"]],
    )
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, external_account_id, created_at)"
        " VALUES (?, 'usr_a', 'House money', 'simulated', ?, '2026-01-01')",
        [PF, SECRETS["account"]],
    )
    _snapshot(state, "2027-01-04", 10_000.0)
    _snapshot(state, "2027-01-05", 10_100.0)
    _snapshot(state, "2027-01-06", 10_302.55, positions={"NVDA.US": 13.25})
    _snapshot(state, "2027-01-07", 10_199.0)
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
        " portfolio_id, created_at, updated_at)"
        " VALUES (?, 'NVDA.US', 'buy', 13.25, 'market', 'filled', ?, 'x', 'x')",
        [SECRETS["order"], PF],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, 'NVDA.US', 13.25, 190.37, 1.07, '2027-01-05T14:31:00Z', ?)",
        [SECRETS["order"], PF],
    )
    found = declare_record(
        state,
        portfolio_id=PF,
        name=SECRETS["record name"],
        benchmark="SPY.US",
        start_date=date(2027, 1, 5),
        versions={"momentum_secret": "v3"},
        rules={"max_positions": 10},
        actor="user:usr_a",
        clock=DECLARED,
    )
    seal_due(state, found.id, date(2027, 1, 7), clock=LATER)
    return found


def _snapshot(state, day: str, value: float, positions=None):
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
        " total_value, portfolio_id, source) VALUES (NULL, ?, ?, ?, ?, ?, ?, 'tick')",
        [day, f"{day}T21:00:00Z", value, json.dumps(positions or {}), value, PF],
    )


def _stamp(state, record):
    set_outside_timestamps(state, record.id, on=True, actor="user:usr_a", clock=LATER)
    newest = list_entries(state, record.id)[-1]
    state.execute(
        "INSERT INTO record_timestamps (record_id, seq, public_hash, service, ok, receipt,"
        " attempted_at) VALUES (?, ?, ?, 'opentimestamps', 1, 'QUJD', '2027-01-12T22:05:00Z')",
        [record.id, newest.seq, newest.public_hash],
    )


def _open(state, record, settings):
    _stamp(state, record)
    record_check(state, "legal_check", done_on=date(2027, 1, 11), passed=True,
                 note="a lawyer, letter in the safe", actor="user:admin", clock=LATER)  # fmt: skip
    set_publish_switch(state, on=True, actor="user:admin", settings=settings, clock=LATER)


def _publish(state, record, settings, label=LABEL, **kw):
    files = preview_files(state, record.id, label, settings, clock=LATER)
    return publish_record(state, record.id, label, files_hash=files.files_hash,
                          actor="user:usr_a", settings=settings, clock=LATER, **kw)  # fmt: skip


# ---- REQ-LEAD-PUB-10: the install's gate ------------------------------------------------


def test_publishing_is_off_and_every_missing_step_is_named(state, record):
    codes = [b.code for b in switch_blockers(state, PublishSettings())]
    assert codes == ["legal_check", "outside_timestamps", "host", "address"]
    assert publishing_open(state, PublishSettings()) is False
    with pytest.raises(RecordError, match="legal check"):
        set_publish_switch(state, on=True, actor="user:admin", settings=PublishSettings())


@pytest.mark.parametrize("missing", ["legal_check", "outside_timestamps"])
def test_the_switch_stays_off_while_one_step_is_missing(state, record, settings, missing):
    if missing != "outside_timestamps":
        _stamp(state, record)
    if missing != "legal_check":
        record_check(state, "legal_check", done_on=date(2027, 1, 11), passed=True, note="n",
                     actor="a", clock=LATER)  # fmt: skip
    assert [b.code for b in switch_blockers(state, settings)] == [missing]
    with pytest.raises(RecordError, match="publishing stays off"):
        set_publish_switch(state, on=True, actor="user:admin", settings=settings)


def test_a_failed_legal_check_never_opens_it_and_a_later_one_closes_it(state, record, settings):
    _stamp(state, record)
    record_check(state, "legal_check", done_on=date(2027, 1, 8), passed=False, note="not yet",
                 actor="a", clock=LATER)  # fmt: skip
    with pytest.raises(RecordError):
        set_publish_switch(state, on=True, actor="a", settings=settings)
    _open(state, record, settings)
    assert publishing_open(state, settings)
    record_check(state, "legal_check", done_on=date(2027, 1, 12), passed=False, note="revoked",
                 actor="a", clock=LATER)  # fmt: skip
    assert publishing_open(state, settings) is False
    with pytest.raises(RecordError, match="publishing is off"):
        _publish(state, record, settings)


def test_a_check_may_be_dated_today_where_the_person_lives(state):
    late = FixedClock(datetime(2027, 1, 10, 22, 30, tzinfo=UTC))  # the 11th in Berlin
    done = record_check(state, "legal_check", done_on=date(2027, 1, 11), passed=True, note="n",
                        actor="a", clock=late)  # fmt: skip
    assert done.done_on == date(2027, 1, 11)


def test_a_check_has_a_past_day_and_a_note_and_is_kept_for_good(state):
    with pytest.raises(RecordError, match="future"):
        record_check(state, "legal_check", done_on=date(2027, 2, 1), passed=True, note="n",
                     actor="a", clock=LATER)  # fmt: skip
    with pytest.raises(RecordError, match="who gave the answer"):
        record_check(state, "legal_check", done_on=date(2027, 1, 1), passed=True, note=" ",
                     actor="a", clock=LATER)  # fmt: skip
    record_check(state, "legal_check", done_on=date(2027, 1, 1), passed=True, note="n",
                 actor="a", clock=LATER)  # fmt: skip
    for sql in ("UPDATE record_publish_checks SET passed = 0", "DELETE FROM record_publish_checks"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            state.execute(sql)


def _index(record, sessions):
    return IndexLine("Large US companies", dict.fromkeys(sessions, 0.5))


def test_no_index_line_until_the_data_vendor_agreed_in_writing(state, record, settings):
    def pages():
        files = preview_files(state, record.id, LABEL, settings, index=_index).as_mapping()
        return files["index.html"].decode(), json.loads(files["record.json"])

    html, figures = pages()
    assert "Large US companies" not in html and figures["index"] is None
    assert "None may be shown" in html
    record_check(state, "data_agreement", done_on=date(2027, 1, 9), passed=False, note="no",
                 actor="a", clock=LATER)  # fmt: skip
    assert index_line_allowed(state) is False and pages()[1]["index"] is None
    record_check(state, "data_agreement", done_on=date(2027, 1, 11), passed=True, note="yes",
                 actor="a", clock=LATER)  # fmt: skip
    html, figures = pages()
    assert "Large US companies" in html
    assert figures["index"]["result_pct"] == pytest.approx(1.5075, abs=1e-3)


# ---- REQ-LEAD-PUB-1: the owner sees the exact files first ----------------------------------


def test_a_preview_puts_nothing_anywhere(state, record, settings, host_dir):
    preview_files(state, record.id, LABEL, settings)
    assert list(host_dir.iterdir()) == []
    assert publication(state, record.id) is None


def test_exactly_the_files_shown_become_public(state, record, settings, host_dir):
    _open(state, record, settings)
    shown = preview_files(state, record.id, LABEL, settings, clock=LATER)
    done = _publish(state, record, settings)
    assert done.address == f"https://records.example.org/{record.id}/"
    [person] = [p for p in host_dir.iterdir() if p.name != record.id]
    assert re.fullmatch(r"person_[0-9a-f]{16}", person.name)
    on_disk = {p.name: p.read_bytes() for p in (host_dir / record.id).iterdir()}
    on_disk |= {f"person/{p.name}": p.read_bytes() for p in person.iterdir()}
    assert on_disk == shown.as_mapping()


def test_files_that_changed_since_are_refused(state, record, settings, host_dir):
    _open(state, record, settings)
    shown = preview_files(state, record.id, LABEL, settings, clock=LATER)
    _snapshot(state, "2027-01-08", 10_250.0)
    seal_due(state, record.id, date(2027, 1, 8), clock=LATER)
    with pytest.raises(RecordError, match="changed since you looked"):
        publish_record(state, record.id, LABEL, files_hash=shown.files_hash, actor="user:usr_a",
                       settings=settings, clock=LATER)  # fmt: skip
    with pytest.raises(RecordError, match="changed since you looked"):  # another label too
        publish_record(state, record.id, "Other", files_hash=shown.files_hash,
                       actor="user:usr_a", settings=settings, clock=LATER)  # fmt: skip
    assert list(host_dir.iterdir()) == []


def test_a_record_without_its_own_outside_timestamp_waits(state, record, settings):
    _open(state, record, settings)
    set_outside_timestamps(state, record.id, on=False, actor="user:usr_a", clock=LATER)
    other = declare_record(
        state, portfolio_id=PF, name="x", benchmark="SPY.US", start_date=date(2027, 1, 13),
        versions={"m": "1"}, rules={}, actor="user:usr_a", clock=LATER,
    )  # fmt: skip
    set_outside_timestamps(state, other.id, on=True, actor="user:usr_a", clock=LATER)
    with pytest.raises(RecordError, match="turn outside timestamps on"):
        _publish(state, record, settings)
    with pytest.raises(RecordError, match="no outside timestamp yet"):
        _publish(state, other, settings)


def test_a_host_that_refuses_leaves_no_row(state, record, settings, host_dir):
    _open(state, record, settings)
    host_dir.rmdir()
    with pytest.raises(RecordError, match="does not exist"):
        _publish(state, record, settings)
    assert publication(state, record.id) is None


@pytest.mark.parametrize("published_before", [False, True])
def test_a_publish_that_fails_half_way_changes_nothing_public(
    state, record, settings, host_dir, monkeypatch, published_before
):
    from stonks.records.publish.hosts import folder

    _open(state, record, settings)
    page = host_dir / record.id
    if published_before:
        _publish(state, record, settings)
    before = {f.name: f.read_bytes() for f in page.iterdir()} if published_before else {}
    real, calls = folder.os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) == 3:
            raise OSError("disk full")
        real(src, dst)

    monkeypatch.setattr(folder.os, "replace", replace)
    with pytest.raises(RecordError, match="could not be written"):
        _publish(state, record, settings, label="Another label")
    if published_before:
        assert {f.name: f.read_bytes() for f in page.iterdir()} == before
        assert publication(state, record.id).label == LABEL
    else:
        assert not page.exists()
        assert publication(state, record.id) is None


def test_withdraw_leaves_the_label_the_dates_and_the_word(state, record, settings, host_dir):
    _open(state, record, settings)
    _publish(state, record, settings)
    set_publish_switch(state, on=False, actor="user:admin", settings=settings, clock=LATER)
    withdraw_record(state, record.id, actor="user:usr_a", settings=settings, clock=LATER)
    left = {p.name: p.read_text("utf-8") for p in (host_dir / record.id).iterdir()}
    assert set(left) == {"index.html", "index.el.html"}
    page = left["index.html"]
    assert LABEL in page and "Withdrawn" in page and "5 Jan 2027" in page and "7 Jan 2027" in page
    assert "Αποσύρθηκε" in left["index.el.html"]
    body = page.split("<main>")[1]
    assert "%" not in body and not re.search(r"[0-9a-f]{64}", body)
    now = publication(state, record.id)
    assert now is not None and not now.public
    with pytest.raises(RecordError, match="not public"):
        withdraw_record(state, record.id, actor="user:usr_a", settings=settings, clock=LATER)


# ---- REQ-LEAD-PUB-2: what the files may hold -----------------------------------------------


def test_no_file_holds_anything_private(state, record, settings):
    _open(state, record, settings)
    files = preview_files(state, record.id, LABEL, settings)
    assert {f.name for f in files.files} == {
        "index.html", "index.el.html", "record.json", "entries.jsonl", "timestamps.json",
        "check_record.py", "person/index.html", "person/index.el.html", "person/records.json",
    }  # fmt: skip
    for f in files.files:
        text = re.sub(r"url\(data:[^)]*\)", "", f.content.decode("utf-8"))
        for what, secret in SECRETS.items():
            assert secret.lower() not in text.lower(), f"{f.name} holds the {what}"


def test_the_json_files_hold_only_the_listed_figures(state, record, settings):
    files = preview_files(state, record.id, LABEL, settings).as_mapping()

    def keys(value):
        if isinstance(value, dict):
            for k, v in value.items():
                yield k
                yield from keys(v)
        elif isinstance(value, list):
            for v in value:
                yield from keys(v)

    lines = [json.loads(line) for line in files["entries.jsonl"].decode().splitlines()]
    found = {*keys(json.loads(files["record.json"])), *keys(lines)}
    assert found <= set(KEYS)
    assert not found & {"benchmark", "ticker", "name", "value", "amount", "versions", "rules"}


@pytest.mark.parametrize(
    ("planted", "kind"),
    [
        ("Aristea", "a name"),
        ("aristea.papadaki@example.com", "an email"),
        ("U7654321", "an account number"),
        ("NVDA", "a ticker"),
        ("ord_secret_1", "an order"),
        ("momentum_secret", "a strategy"),
        ("EUR 12,500", "an amount of money"),
    ],
)
def test_a_planted_secret_is_found_and_never_repeated(state, record, planted, kind):
    files = PublicFiles((PublicFile("index.html", f"<p>{planted}</p>".encode()),))
    problems = privacy_problems(files, private_words(state, record))
    assert f"index.html: {kind}" in problems
    assert planted not in " ".join(problems)


def test_a_hash_that_reads_like_canadian_dollars_is_no_amount(state, record):
    """A sealed hash never changes, so taking one for an amount would keep
    its record from ever being published."""
    words = private_words(state, record)
    entry = {
        "record": "rec_0123456789a15cad",
        "private_hash": "0" * 60 + "5cad",
        "prev_hash": "cad4" + "0" * 60,
        "public_hash": "f" * 60 + "0cad",
    }
    for name in ("entries.jsonl", "record.json"):
        files = PublicFiles((PublicFile(name, json.dumps(entry).encode()),))
        assert privacy_problems(files, words) == []
    # only a value that has the shape of a hash is passed over
    odd = PublicFiles((PublicFile("record.json", b'{"public_hash": "5 CAD"}'),))
    assert "record.json: an amount of money" in privacy_problems(odd, words)


def test_a_new_key_in_a_public_file_is_refused(state, record):
    files = PublicFiles((PublicFile("record.json", b'{"cash_value": 5}'),))
    [problem] = privacy_problems(files, private_words(state, record))
    assert "cash_value" in problem


@pytest.mark.parametrize(
    "label",
    ["", "  ", "me@example.com", "10,000 to a million", "€500 a month", "account 12345678",
     "https://example.org", "x" * 61],
)  # fmt: skip
def test_a_label_that_says_too_much_is_refused(label):
    with pytest.raises(RecordError):
        check_label(label)


def test_a_label_may_name_a_year():
    assert check_label("  Slow trend,  since 2027 ") == "Slow trend, since 2027"


def test_the_owners_own_name_in_the_label_is_refused(state, record, settings):
    with pytest.raises(RecordError, match="a name"):
        preview_files(state, record.id, "Aristea trades", settings)


def test_every_figure_follows_from_the_public_entries(state, record, settings):
    files = preview_files(state, record.id, LABEL, settings).as_mapping()
    entries = [json.loads(line) for line in files["entries.jsonl"].decode().splitlines()]
    assert chain_problem(entries) is None
    level = 1.0
    for e in entries[1:]:
        level *= 1 + e["return_pct"] / 100
    figures = json.loads(files["record.json"])
    assert figures["result_pct"] == pytest.approx((level - 1) * 100, abs=1e-3)
    assert figures["result_pct"] == pytest.approx(1.99, abs=1e-3)
    assert figures["worst_drop_pct"] == pytest.approx(1.0051, abs=1e-3)
    entries[2]["return_pct"] = 9.0
    assert "does not match its hash" in (chain_problem(entries) or "")
    person = PersonRecords("person_x", (), date(2027, 1, 12))
    with pytest.raises(ValueError, match="hash"):
        published_files(LABEL, entries, [], person=person)


def test_the_new_public_declaration_names_no_index_and_old_ones_still_verify(state, record):
    assert "benchmark" not in list_entries(state, record.id)[0].public
    assert verify_record(state, record.id).ok


def test_paper_and_real_money_are_never_joined():
    def entry(seq, day, pct, stage):
        return {"kind": "session", "seq": seq, "session": day, "return_pct": pct, "stage": stage}

    from stonks.records.publish.files import build_public_record

    first = {"kind": "declare", "seq": 0, "record": "rec_x", "declared_on": "2027-01-04",
             "start_date": "2027-01-05"}  # fmt: skip
    r = build_public_record(
        LABEL,
        [first, entry(1, "2027-01-05", 50.0, "broker_paper"),
         entry(2, "2027-01-06", 1.0, "live_small")],
        stamped_seq=None,
        updated_on=date(2027, 1, 6),
    )  # fmt: skip
    assert r.money == "real_money" and r.result_pct == 1.0 and r.paper_before == 1
    assert [s.session for s in r.sessions] == ["2027-01-06"]


# ---- REQ-LEAD-PUB-3: static files, apart from Stonks, at a neutral address -------------------


@pytest.mark.parametrize(
    "address",
    ["http://records.example.org", "https://someone.github.io/record", "https://localhost/r",
     "https://192.168.1.5", "https://me:pw@example.org", "https://nas.local", "https://nas",
     "https://box.tail1234.ts.net"],
)  # fmt: skip
def test_an_address_that_is_not_neutral_and_public_is_refused(address):
    with pytest.raises(ValidationError):
        RecordsSettings(publish=PublishSettings(base_url=address))


def test_an_address_with_the_owners_name_is_refused(state, record, host_dir):
    named = PublishSettings(folder=str(host_dir), base_url="https://aristea.example.org")
    with pytest.raises(RecordError, match="address carries a person's name"):
        preview_files(state, record.id, LABEL, named)


def test_the_public_folder_is_never_one_the_console_serves(tmp_path):
    from stonks.config import Settings

    dist = tmp_path / "dist"
    with pytest.raises(ValidationError, match="apart from the console"):
        Settings.model_validate(
            {"api": {"ui_dist": str(dist)},
             "records": {"publish": {"folder": str(dist / "records")}}}
        )  # fmt: skip


def test_the_page_loads_from_a_plain_web_server_with_stonks_off(state, record, settings, host_dir):
    _open(state, record, settings)
    _publish(state, record, settings)
    handler = lambda *a: http.server.SimpleHTTPRequestHandler(*a, directory=str(host_dir))  # noqa: E731
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{server.server_port}/{record.id}/"
        page = urllib.request.urlopen(base, timeout=10).read().decode("utf-8")
        for name in re.findall(r'href="([^"]+)"', page):
            assert urllib.request.urlopen(base + name, timeout=10).status == 200
    finally:
        server.shutdown()
        server.server_close()
    assert LABEL in page and "REAL MONEY" not in page and "PAPER" in page


def test_the_page_asks_nothing_of_anybody(state, record, settings):
    files = preview_files(state, record.id, LABEL, settings).as_mapping()
    for name in ("index.html", "index.el.html"):
        page = files[name].decode("utf-8")
        assert "default-src 'none'" in page
        assert not re.search(r"<iframe|<img|https?://(?!\.\.\.)|@import|<form|\ssrc=", page)
        # the one script is the page's own, and the policy names its hash
        [script] = re.findall(r"<script>(.*?)</script>", page, re.DOTALL)
        assert page.count("<script") == 1
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        assert f"script-src 'sha256-{digest}'" in page
    assert '<html lang="el">' in files["index.el.html"].decode("utf-8")


# ---- REQ-LEAD-PUB-4 and -5: what stands before the chart --------------------------------------


def _figure(page: str, key: str) -> str:
    found = re.search(rf'data-figure="{key}">([^<]*)<', page)
    assert found, key
    return found.group(1)


def _entry(seq, day, pct, stage="live_small", **more):
    return {
        "kind": "session",
        "seq": seq,
        "session": day,
        "return_pct": pct,
        "stage": stage,
        **more,
    }


def _built(sessions, **kw):
    from stonks.records.publish.files import build_public_record

    first = {"kind": "declare", "seq": 0, "record": "rec_x", "declared_on": "2026-01-01",
             "start_date": "2026-01-02"}  # fmt: skip
    kw.setdefault("updated_on", date(2027, 2, 1))
    return build_public_record(LABEL, [first, *sessions], stamped_seq=None, **kw)


@pytest.mark.parametrize("stage", ["live_small", "broker_paper"])
@pytest.mark.parametrize("lang", ["en", "el"])
def test_everything_a_reader_needs_stands_before_the_chart(lang, stage):
    from stonks.records.publish.page import WORDS, render_page

    r = _built([_entry(1, "2026-01-02", 2.0, stage), _entry(2, "2026-01-05", -1.0, stage)])
    page = render_page(r, lang, PersonRecords("person_x", (), date(2027, 2, 1)))
    w = WORDS[lang]
    before, chart = page.split("<figure>")
    assert "<svg" not in before and "<svg" in chart
    for figure in ("money", "start_date", "sessions", "result_pct", "worst_drop_pct"):
        assert f'data-figure="{figure}"' in before
    assert _figure(before, "money") == (w.real_stamp if stage == "live_small" else w.paper_stamp)
    assert w.no_index in before and w.past in before
    assert _figure(before, "proven") == w.proof_no


def test_no_yearly_rate_under_12_months():
    from stonks.records.publish.files import record_json
    from stonks.records.publish.page import EN, render_page

    person = PersonRecords("person_x", (), date(2027, 2, 1))
    short = _built([_entry(1, "2026-01-02", 5.0), _entry(2, "2027-01-01", 5.0)])
    assert short.yearly_pct is None and record_json(short)["yearly_pct"] is None
    assert EN.yearly not in render_page(short, "en", person)
    full = _built([_entry(1, "2026-01-02", 5.0), _entry(2, "2027-01-02", 5.0)])
    assert full.yearly_pct == pytest.approx(10.25)
    assert EN.yearly in render_page(full, "en", person)


# ---- REQ-LEAD-PUB-6: every record the person declared ------------------------------------------


def _other(state, name, pf=PF, start=date(2027, 1, 13)):
    return declare_record(
        state, portfolio_id=pf, name=name, benchmark="SPY.US", start_date=start,
        versions={"m": "1"}, rules={}, actor="user:usr_a", clock=LATER,
    )  # fmt: skip


def test_the_persons_page_counts_the_records_nobody_sees(state, record, settings, host_dir):
    _other(state, "never shown")
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, status, created_at)"
        " VALUES ('pf_old', 'usr_a', 'x', 'simulated', 'archived', '2026-01-01')"
    )
    _other(state, "given up", "pf_old")
    state.execute(
        "INSERT INTO users (id, email, display_name, role, created_at)"
        " VALUES ('usr_b', 'b@example.com', 'Somebody Else', 'trader', '2026-01-01')"
    )
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES ('pf_b', 'usr_b', 'x', 'simulated', '2026-01-01')"
    )
    _other(state, "of another person", "pf_b")
    _open(state, record, settings)
    _publish(state, record, settings)
    [person] = host_dir.glob("person_*")
    data = json.loads((person / "records.json").read_text("utf-8"))
    assert data["counts"] == {
        "declared": 3, "running": 2, "stopped": 1, "losing": 0,
        "published": 1, "not_published": 2, "withdrawn": 0,
    }  # fmt: skip
    assert [r["label"] for r in data["published"]] == [LABEL]
    page = (person / "index.html").read_text("utf-8")
    assert "has declared" in page and f"../{record.id}/index.html" in page
    assert "given up" not in page and "never shown" not in page
    shown = (host_dir / record.id / "index.html").read_text("utf-8")
    assert f"../{person.name}/index.html" in shown and "Every record of the same person" in shown


def test_a_losing_and_a_quiet_record_count_as_such(state, record):
    from stonks.records.publish.person import person_records

    _snapshot(state, "2027-01-08", 9_000.0)
    seal_due(state, record.id, date(2027, 1, 8), clock=LATER)
    now = person_records(state, record, {}, today=date(2027, 2, 12))
    assert now.counts["losing"] == 1 and now.counts["stopped"] == 0
    assert person_records(state, record, {}, today=date(2027, 2, 13)).counts["stopped"] == 1


def test_the_persons_page_goes_with_the_last_public_record(state, record, settings, host_dir):
    _open(state, record, settings)
    _publish(state, record, settings)
    withdraw_record(state, record.id, actor="user:usr_a", settings=settings, clock=LATER)
    assert [p.name for p in host_dir.iterdir()] == [record.id]


# ---- REQ-LEAD-PUB-7: after each month end, and when nobody updates it ---------------------------

FEBRUARY = FixedClock(datetime(2027, 2, 1, 6, 0, tzinfo=UTC))


def test_a_public_record_is_written_again_after_the_month_whatever_the_result(
    state, record, settings, host_dir
):
    _open(state, record, settings)
    _publish(state, record, settings)
    page = host_dir / record.id / "index.html"
    assert update_published(state, settings, clock=LATER) == UpdateRun(waiting=1)
    _snapshot(state, "2027-01-08", 5_000.0)  # half of it lost
    seal_due(state, record.id, date(2027, 1, 8), clock=LATER)
    assert update_published(state, settings, clock=FEBRUARY) == UpdateRun(updated=1)
    text = page.read_text("utf-8")
    assert _figure(text, "result_pct") == "-50.00%" and _figure(text, "updated_on") == "1 Feb 2027"
    assert _figure(text, "stale_from") == "9 Mar 2027" and 'data-from="2027-03-09" hidden' in text
    assert publication(state, record.id).updated_at.startswith("2027-02-01")
    assert update_published(state, settings, clock=FEBRUARY) == UpdateRun(waiting=1)


def test_no_update_while_publishing_is_off_or_after_a_withdrawal(state, record, settings, host_dir):
    _open(state, record, settings)
    _publish(state, record, settings)
    before = (host_dir / record.id / "index.html").read_bytes()
    set_publish_switch(state, on=False, actor="user:admin", settings=settings, clock=LATER)
    run = update_published(state, settings, clock=FEBRUARY)
    assert run.updated == 0 and "off" in (run.reason or "")
    assert (host_dir / record.id / "index.html").read_bytes() == before
    withdraw_record(state, record.id, actor="user:usr_a", settings=settings, clock=LATER)
    set_publish_switch(state, on=True, actor="user:admin", settings=settings, clock=LATER)
    assert update_published(state, settings, clock=FEBRUARY) == UpdateRun()


def test_an_update_that_fails_changes_nothing_and_is_tried_again(state, record, settings, host_dir):
    _open(state, record, settings)
    _publish(state, record, settings)
    moved = host_dir.rename(host_dir.with_name("away"))
    assert update_published(state, settings, clock=FEBRUARY).failed == 1
    assert publication(state, record.id).updated_at.startswith("2027-01-12")
    moved.rename(host_dir)
    assert update_published(state, settings, clock=FEBRUARY).updated == 1


@pytest.mark.parametrize("withdrawn_first", [False, True])
def test_a_person_who_leaves_takes_every_public_file_along(
    state, record, settings, host_dir, withdrawn_first
):
    _open(state, record, settings)
    _publish(state, record, settings)
    if withdrawn_first:
        withdraw_record(state, record.id, actor="user:usr_a", settings=settings, clock=LATER)
    set_publish_switch(state, on=False, actor="user:admin", settings=settings, clock=LATER)
    state.execute("UPDATE users SET deletion_due_at = '2027-01-20' WHERE id = 'usr_a'")
    assert update_published(state, settings, clock=LATER).taken_down == 1
    assert list(host_dir.iterdir()) == []
    assert update_published(state, settings, clock=LATER).taken_down == 0


def test_a_public_update_row_is_kept_for_good(state, record, settings):
    _open(state, record, settings)
    _publish(state, record, settings)
    update_published(state, settings, clock=FEBRUARY)
    for sql in ("UPDATE record_publication_updates SET files_hash = 'x'",
                "DELETE FROM record_publication_updates"):  # fmt: skip
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            state.execute(sql)


# ---- REQ-LEAD-SEAL-6 on the page ----------------------------------------------------------------


def test_the_page_shows_each_gap_and_each_rebuilt_session():
    from stonks.records.publish.page import render_page

    r = _built([
        _entry(1, "2026-01-02", 1.0),
        _entry(2, "2026-01-07", 1.0, missing_before=["2026-01-05", "2026-01-06"]),
        _entry(3, "2026-01-06", 1.0, rebuilt_on="2026-01-09"),
    ])  # fmt: skip
    assert r.missing == ("2026-01-05",) and r.rebuilt == 1
    page = render_page(r, "en", PersonRecords("person_x", (), date(2027, 2, 1)))
    assert "No entry" in page and "rebuilt on 9 Jan 2026" in page
    assert _figure(page, "missing") == "1" and _figure(page, "day:2026-01-05") == "5 Jan 2026"
