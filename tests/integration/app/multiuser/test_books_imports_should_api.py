"""Saved mappings, safe undo, busy limits, the books archive and hidden
amounts in notifications, through the REST API.

- REQ-BOOKS-IMP-11: a named column mapping is saved and read the next file
  with the same headers.
- REQ-BOOKS-IMP-16: undo is refused with the reason when a later import or
  a journal review depends on the rows, unless the trader confirms.
- REQ-BOOKS-LIM-2: at most 3 imports and 10 exports at a time per person,
  then a plain 429 with a wait time.
- REQ-BOOKS-SEC-5: the data export holds every books table of the person.
- REQ-BOOKS-INT-5: with amounts hidden, what the channels send has no money.
"""

from __future__ import annotations

import json
import zipfile
from contextlib import contextmanager

from stonks.accounts.data_export import DataExportService
from stonks.connections.outside_trades import ACTIVITY_ID_BASE
from stonks.notify.events import Audience, Event
from stonks.notify.router import NotificationRouter
from stonks.store.state import SqliteState

HEADER = "Date,Action,Symbol,Quantity,Price,Amount,Commission,Currency\n"
JAN = HEADER + (
    "2026-01-02,DEPOSIT,,,,10000,,USD\n2026-01-05,BUY,AAPL,10,190.00,-1901.00,1.00,USD\n"
)
FEB = JAN + "2026-02-03,SELL,AAPL,4,200,799,1,USD\n"
MAPPING = {
    "date": "Date",
    "type": "Action",
    "symbol": "Symbol",
    "quantity": "Quantity",
    "price": "Price",
    "amount": "Amount",
    "fee": "Commission",
    "currency": "Currency",
    "types": {"BUY": "trade", "SELL": "trade", "DEPOSIT": "deposit"},
    "sell_values": ["SELL"],
}
HEADERS = HEADER.strip().split(",")


def _import(client, headers, content, **target):
    made = client.post(
        "/api/statement-imports",
        json={"content": content, "mapping": MAPPING, "filename": "f.csv", **target},
        headers=headers,
    )
    assert made.status_code == 201, made.text
    return made.json()


# ---- REQ-BOOKS-IMP-11 -------------------------------------------------------------------


def test_a_saved_mapping_reads_the_next_file_of_the_same_broker(client, people):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    saved = client.post(
        "/api/statement-imports/mappings",
        json={"name": "Old broker", "headers": HEADERS, "mapping": MAPPING},
        headers=alice,
    )
    assert saved.status_code == 201, saved.text
    m = saved.json()
    assert m["name"] == "Old broker" and m["mapping"]["type"] == "Action"
    assert m["headers"] == HEADERS
    again = client.post(
        "/api/statement-imports/mappings",
        json={"name": "Old broker", "headers": HEADERS, "mapping": MAPPING},
        headers=alice,
    )
    assert again.status_code == 409

    # no mapping given: the saved one with the same headers reads the file
    preview = client.post(
        "/api/statement-imports/preview",
        json={"content": FEB, "new_portfolio": "Old"},
        headers=alice,
    )
    assert preview.status_code == 200, preview.text
    p = preview.json()
    assert p["saved_mapping"] == {"id": m["id"], "name": "Old broker"}
    assert p["guessed"] is False and p["mapping"]["types"]["SELL"] == "trade"
    assert (p["new"], p["skipped"]) == (3, 0)
    # named on purpose
    named = client.post(
        "/api/statement-imports/preview",
        json={"content": FEB, "new_portfolio": "Old", "saved_mapping": m["id"]},
        headers=alice,
    )
    assert named.status_code == 200 and named.json()["saved_mapping"]["id"] == m["id"]
    made = client.post(
        "/api/statement-imports",
        json={"content": FEB, "new_portfolio": "Old", "saved_mapping": m["id"]},
        headers=alice,
    )
    assert made.status_code == 201 and made.json()["rows_added"] == 3
    listed = client.get("/api/statement-imports/mappings", headers=alice).json()
    assert [x["id"] for x in listed] == [m["id"]] and listed[0]["last_used_at"]

    # another person neither sees nor uses it, and their file is guessed
    assert client.get("/api/statement-imports/mappings", headers=bob).json() == []
    theirs = client.post(
        "/api/statement-imports/preview",
        json={"content": FEB, "new_portfolio": "B", "saved_mapping": m["id"]},
        headers=bob,
    )
    assert theirs.status_code == 404
    guessed = client.post(
        "/api/statement-imports/preview", json={"content": FEB, "new_portfolio": "B"}, headers=bob
    ).json()
    assert guessed["saved_mapping"] is None and guessed["guessed"] is True
    assert (
        client.delete(f"/api/statement-imports/mappings/{m['id']}", headers=bob).status_code == 404
    )

    assert (
        client.delete(f"/api/statement-imports/mappings/{m['id']}", headers=alice).status_code
        == 204
    )
    assert client.get("/api/statement-imports/mappings", headers=alice).json() == []


def test_saved_mappings_are_capped_per_person(client, people, monkeypatch):
    monkeypatch.setattr("stonks.app.statement_imports.MAX_SAVED_MAPPINGS", 1)
    body = {"headers": HEADER.strip().split(","), "mapping": MAPPING}
    for who in ("alice", "bob"):
        headers = people[who]["headers"]
        first = client.post(
            "/api/statement-imports/mappings", json={**body, "name": "One"}, headers=headers
        )
        assert first.status_code == 201, first.text
    over = client.post(
        "/api/statement-imports/mappings",
        json={**body, "name": "Two"},
        headers=people["alice"]["headers"],
    )
    assert over.status_code == 409 and "Delete one" in over.json()["detail"]


def test_a_saved_mapping_and_a_mapping_together_are_refused(client, people):
    alice = people["alice"]["headers"]
    both = client.post(
        "/api/statement-imports/preview",
        json={"content": FEB, "new_portfolio": "x", "mapping": MAPPING, "saved_mapping": "map_1"},
        headers=alice,
    )
    assert both.status_code == 422


# ---- REQ-BOOKS-IMP-16 -------------------------------------------------------------------


def test_undo_names_a_later_import_that_holds_the_same_rows(client, people):
    alice = people["alice"]["headers"]
    jan = _import(client, alice, JAN, new_portfolio="Old")
    pid = jan["portfolio_id"]
    feb = _import(client, alice, FEB, portfolio_id=pid)
    assert (feb["rows_added"], feb["rows_duplicate"]) == (1, 2)

    check = client.get(f"/api/statement-imports/{jan['id']}/undo-check", headers=alice)
    assert check.status_code == 200, check.text
    [effect] = check.json()["effects"]
    assert effect["kind"] == "later_import" and effect["rows"] == 2
    assert effect["import_id"] == feb["id"]

    refused = client.post(f"/api/statement-imports/{jan['id']}/undo", headers=alice)
    assert refused.status_code == 409
    assert "later import" in refused.json()["detail"] and "f.csv" in refused.json()["detail"]
    # nothing changed
    assert (
        client.get("/api/statement-imports", headers=alice).json()["items"][1]["undone_at"] is None
    )

    done = client.post(
        f"/api/statement-imports/{jan['id']}/undo", params={"confirm": True}, headers=alice
    )
    assert done.status_code == 200 and done.json()["undone_at"]
    # the later import has nothing left to depend on, and no effects
    assert (
        client.get(f"/api/statement-imports/{feb['id']}/undo-check", headers=alice).json()[
            "effects"
        ]
        == []
    )


def test_undo_names_the_journal_reviews_it_would_orphan(client, people):
    alice = people["alice"]["headers"]
    imp = _import(client, alice, FEB, new_portfolio="Old")
    pid = imp["portfolio_id"]
    legs = client.get("/api/journal/trades", params={"portfolio_id": pid}, headers=alice).json()
    [trade_id] = {leg["trade_id"] for leg in legs["items"]}
    assert trade_id > ACTIVITY_ID_BASE
    saved = client.put(
        f"/api/journal/trades/{trade_id}/review",
        params={"portfolio_id": pid},
        json={"review": "sold too early"},
        headers=alice,
    )
    assert saved.status_code == 200, saved.text

    [effect] = client.get(f"/api/statement-imports/{imp['id']}/undo-check", headers=alice).json()[
        "effects"
    ]
    assert effect["kind"] == "journal_review" and effect["rows"] == 1
    refused = client.post(f"/api/statement-imports/{imp['id']}/undo", headers=alice)
    assert refused.status_code == 409 and "journal review" in refused.json()["detail"]
    done = client.post(
        f"/api/statement-imports/{imp['id']}/undo", params={"confirm": True}, headers=alice
    )
    assert done.status_code == 200


def test_another_persons_undo_check_is_a_404(client, people):
    alice, bob = people["alice"]["headers"], people["bob"]["headers"]
    imp = _import(client, alice, JAN, new_portfolio="Old")
    assert (
        client.get(f"/api/statement-imports/{imp['id']}/undo-check", headers=bob).status_code == 404
    )


# ---- REQ-BOOKS-LIM-2 --------------------------------------------------------------------


def test_a_fourth_import_at_once_gets_a_429_with_a_wait(app, client, people):
    alice, bob = people["alice"], people["bob"]
    slots = app.state.person_slots
    held = [slots.take("import", alice["id"], 3) for _ in range(3)]
    busy = client.post(
        "/api/statement-imports/preview",
        json={"content": JAN, "mapping": MAPPING, "new_portfolio": "x"},
        headers=alice["headers"],
    )
    assert busy.status_code == 429
    assert int(busy.headers["Retry-After"]) >= 1
    assert "3 imports" in busy.json()["detail"]
    # someone else is not held up
    other = client.post(
        "/api/statement-imports/preview",
        json={"content": JAN, "mapping": MAPPING, "new_portfolio": "x"},
        headers=bob["headers"],
    )
    assert other.status_code == 200
    for release in held:
        release()
    ok = client.post(
        "/api/statement-imports/preview",
        json={"content": JAN, "mapping": MAPPING, "new_portfolio": "x"},
        headers=alice["headers"],
    )
    assert ok.status_code == 200
    # a finished request gives its slot back
    assert slots.in_use("import", alice["id"]) == 0


def test_an_eleventh_export_at_once_gets_a_429(app, client, people):
    alice = people["alice"]
    pid = _import(client, alice["headers"], JAN, new_portfolio="Old")["portfolio_id"]
    slots = app.state.person_slots
    held = [slots.take("export", alice["id"], 10) for _ in range(10)]
    busy = client.get("/api/exports/orders", params={"portfolio_id": pid}, headers=alice["headers"])
    assert busy.status_code == 429 and busy.headers["Retry-After"]
    taxed = client.get(
        "/api/tax/exports/gains",
        params={"portfolio_id": pid, "year": 2026},
        headers=alice["headers"],
    )
    assert taxed.status_code == 429
    for release in held:
        release()
    assert (
        client.get(
            "/api/exports/orders", params={"portfolio_id": pid}, headers=alice["headers"]
        ).status_code
        == 200
    )


# ---- REQ-BOOKS-SEC-5 --------------------------------------------------------------------


def test_the_data_export_holds_every_books_table(client, people, settings, tmp_path):
    alice, bob = people["alice"], people["bob"]
    imp = _import(client, alice["headers"], FEB, new_portfolio="Old")
    pid = imp["portfolio_id"]
    legs = client.get(
        "/api/journal/trades", params={"portfolio_id": pid}, headers=alice["headers"]
    ).json()
    trade_id = legs["items"][0]["trade_id"]
    client.put(
        f"/api/journal/trades/{trade_id}/review",
        params={"portfolio_id": pid},
        json={"review": "kept"},
        headers=alice["headers"],
    )
    client.put(
        "/api/tax/settings",
        params={"portfolio_id": pid},
        json={"jurisdiction": "eu", "lot_method": "fifo", "wash_sales": False},
        headers=alice["headers"],
    )
    client.post(
        "/api/statement-imports/mappings",
        json={"name": "Old broker", "headers": HEADERS, "mapping": MAPPING},
        headers=alice["headers"],
    )
    _import(client, bob["headers"], JAN, new_portfolio="Bobs")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO journal_review_images (id, portfolio_id, trade_id, content_type,"
            " size_bytes, data, created_by, created_at)"
            " VALUES ('img_1', ?, ?, 'image/png', 4, ?, 'x', '2026-02-04')",
            [pid, trade_id, b"\x89PNG"],
        )
        state.execute(
            "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount,"
            " created_by, created_at)"
            " VALUES (?, '2026-02-04', 'deposit', 50, 'x', '2026-02-04')",
            [pid],
        )

    @contextmanager
    def factory():
        with SqliteState(settings.state.path) as state:
            yield state

    svc = DataExportService(factory, data_dir=lambda: tmp_path)
    info = svc.create(alice["id"], actor=f"user:{alice['id']}")
    svc.run(info.id)
    with zipfile.ZipFile(svc.download(alice["id"], info.id)) as zf:
        names = set(zf.namelist())
        tables = {n[:-5]: json.loads(zf.read(n)) for n in names if n.endswith(".json")}
        readme = zf.read("README.txt").decode()
        assert zf.read("journal_review_images/img_1.png") == b"\x89PNG"
    for table in (
        "broker_activities",  # trades, dividends and flows from imports
        "statement_imports",
        "statement_mappings",
        "trade_annotations",
        "trade_review_versions",
        "portfolio_tax_settings",
        "portfolio_cash_flows",
    ):
        assert table in tables, table
    assert {r["import_id"] for r in tables["broker_activities"]} == {imp["id"]}
    assert all(r["user_id"] == alice["id"] for r in tables["statement_imports"])
    assert "trades" in readme and "tax settings" in readme


def test_the_data_export_holds_the_lines_of_a_holdings_import(people, settings, tmp_path):
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('con_csv1', ?, 'csv', 'active', '2026-01-01', '2026-01-01')",
            [alice["id"]],
        )
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, created_at)"
            " VALUES ('pf_h', ?, 'H', 'broker', 'EUR', '2026-01-01')",
            [alice["id"]],
        )
        state.execute(
            "INSERT INTO statement_imports (id, user_id, portfolio_id, connection_id,"
            " mapping_json, rows_total, rows_added, rows_duplicate, rows_skipped, created_at,"
            " kind, as_of) VALUES ('imp_h', ?, 'pf_h', 'con_csv1', '{}', 1, 1, 0, 0,"
            " '2026-01-02', 'holdings', '2026-01-02')",
            [alice["id"]],
        )
        state.execute(
            "INSERT INTO statement_import_holdings (import_id, row_id, raw_symbol, quantity)"
            " VALUES ('imp_h', 'r1', 'US0378331005', 3)"
        )

    @contextmanager
    def factory():
        with SqliteState(settings.state.path) as state:
            yield state

    svc = DataExportService(factory, data_dir=lambda: tmp_path)
    info = svc.create(alice["id"], actor=f"user:{alice['id']}")
    svc.run(info.id)
    with zipfile.ZipFile(svc.download(alice["id"], info.id)) as zf:
        lines = json.loads(zf.read("statement_import_holdings.json"))
    assert [r["raw_symbol"] for r in lines] == ["US0378331005"]


# ---- REQ-BOOKS-INT-5 --------------------------------------------------------------------


def test_hidden_amounts_keep_money_out_of_what_channels_send(client, people, settings):
    alice, bob = people["alice"], people["bob"]
    turned = client.put(
        "/api/notifications/privacy", json={"hide_amounts": True}, headers=alice["headers"]
    )
    assert turned.status_code == 200, turned.text
    assert turned.json()["hide_amounts"] is True
    assert (
        client.get("/api/notifications/preferences", headers=alice["headers"]).json()[
            "hide_amounts"
        ]
        is True
    )
    with SqliteState(settings.state.path) as state:
        NotificationRouter(state, {}).publish(
            Event(
                category="fill",
                title="Bought 10 AAPL for $1,901.00",
                body="Book value now 12,345.67 USD, P&L +€250.10 today. Up 2.5%.",
                audience=Audience.users(alice["id"], bob["id"]),
            )
        )
        rows = {
            r["user_id"]: (r["title"], r["body"])
            for r in state.sql("SELECT user_id, title, body FROM notification_outbox")
        }
    title, body = rows[alice["id"]]
    assert "1,901" not in title and "12,345.67" not in body and "250.10" not in body
    assert "AAPL" in title and "2.5%" in body  # what and how much in percent stay
    # Bob left the switch off: amounts stay home anyway (REQ-NOTIF-TRADE-7).
    assert rows[bob["id"]][0] == "Bought 10 AAPL for $•••"


def test_hiding_amounts_masks_what_quiet_hours_still_hold(client, people, settings):
    """A message queued before the switch must not leave with its amount."""
    alice = people["alice"]
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO notification_outbox (id, user_id, category, level, urgency, title, body,"
            " created_at) VALUES (901, ?, 'risk', 'error', 'normal', 'Halt',"
            " 'day loss 5.20% from 10123.45 reached', '2026-01-01T00:00:00+00:00')",
            [alice["id"]],
        )
        state.execute(
            "INSERT INTO notification_deliveries (notification_id, user_id, channel, target_id,"
            " status, next_attempt_at, created_at, updated_at) VALUES (901, ?, 'telegram', '1',"
            " 'deferred', '2026-01-01', '2026-01-01', '2026-01-01')",
            [alice["id"]],
        )
    client.put("/api/notifications/privacy", json={"hide_amounts": True}, headers=alice["headers"])
    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT body FROM notification_outbox WHERE id = 901")
    assert "10123" not in row["body"] and "5.20%" in row["body"]
