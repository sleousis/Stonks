"""After a restore the journal, the tax files and the P&L of past days are
what they were before the backup, byte for byte (REQ-BOOKS-FAIL-3)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd

from stonks.app.context import AppContext
from stonks.app.exports import ExportService
from stonks.app.services import Services
from stonks.app.tax import TaxService
from stonks.ops.backup import DataPaths, create_backup
from stonks.ops.restore import restore_backup
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

PF = "pf_default"


def _rates(settings, rate: float, known_at: datetime) -> None:
    days = ("2025-01-02", "2025-06-02", "2026-03-20")
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_fx_rates(
            pd.DataFrame(
                [
                    {
                        "base_currency": "EUR",
                        "quote_currency": "USD",
                        "observation_date": date.fromisoformat(day),
                        "rate": rate,
                        "source": "fake",
                    }
                    for day in days
                ]
            ),
            known_at=known_at,
        )


def _trades(settings, *rows: tuple[str, str, float, float, str]) -> None:
    with SqliteState(settings.state.path) as state:
        for cid, side, qty, price, at in rows:
            state.execute(
                "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status,"
                " created_at, updated_at, portfolio_id) VALUES (?, 'DOWN.US', ?, ?, 'market',"
                " 'filled', ?, ?, ?)",
                [cid, side, qty, at, at, PF],
            )
            state.execute(
                "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
                " portfolio_id) VALUES (?, 'DOWN.US', ?, ?, 1.5, ?, ?)",
                [cid, qty, price, at, PF],
            )


def _books(settings) -> dict[str, object]:
    ctx = AppContext(settings)
    services = Services.create(ctx)
    exports, tax = ExportService(ctx, services.portfolio), TaxService(ctx)
    try:
        return {
            "journal": exports.journal(PF).body,
            # an open trade's age runs to this second, so only the closed ones
            "round_trips": [
                line for line in exports.round_trips(PF).body.splitlines() if ",closed," in line
            ],
            "fills": exports.fills(PF).body,
            "pnl": exports.pnl(PF).body,
            "gains": tax.gains_csv(PF, 2025),
            "dividends": tax.dividends_csv(PF, 2025),
            "open_lots": tax.open_lots_csv(PF, date(2025, 12, 31)),
            "pack": tax.pack(PF, 2025),
            "base_rows": services.operations.pnl(portfolio_id=PF).model_dump()["base_rows"],
        }
    finally:
        ctx.close()


def test_past_days_read_the_same_after_a_restore(settings, seeded, tmp_path):
    with SqliteState(settings.state.path) as state:
        state.migrate()
        state.execute("UPDATE portfolios SET base_currency = 'EUR' WHERE id = ?", [PF])
    with DuckDBLake(settings.lake.path) as lake:
        lake.migrate()
    _rates(settings, 1.1, datetime(2025, 1, 3, tzinfo=UTC))
    _trades(
        settings,
        ("b1", "buy", 10, 90.0, "2025-01-02T15:00:00+00:00"),
        ("s1", "sell", 6, 120.0, "2025-06-02T15:00:00+00:00"),
    )
    before = _books(settings)
    assert before["round_trips"] and before["base_rows"]
    assert _books(settings) == before  # reading twice changes nothing

    paths = DataPaths(
        lake=settings.lake.path, state=settings.state.path, artifacts=settings.registry.artifacts_dir
    )  # fmt: skip
    backup = create_backup(paths, tmp_path / "backups")

    # life goes on: a late fill, revised rates and a rebuilt year
    _trades(settings, ("s2", "sell", 4, 80.0, "2025-07-01T15:00:00+00:00"))
    _rates(settings, 1.4, datetime.now(UTC))
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO tax_year_data (portfolio_id, year, known_at, set_by)"
            " VALUES (?, 2025, ?, 'service:test')",
            [PF, datetime.now(UTC).isoformat()],
        )
    changed = _books(settings)
    assert changed["gains"] != before["gains"] and changed["journal"] != before["journal"]

    assert restore_backup(backup, paths, force=True, settings=settings)
    after = _books(settings)
    for name, content in before.items():
        assert after[name] == content, name
