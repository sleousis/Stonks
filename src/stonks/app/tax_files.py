"""What a tax file was made with, so it can be made again
(REQ-BOOKS-AUD-3, REQ-BOOKS-INT-4, REQ-BOOKS-FX-8).

A closed year's files are fixed to the exchange rates and corporate actions
Stonks knew when the first of them was made (``tax_year_data``). What the
market data says later changes nothing until the trader rebuilds the year.
The trader's own acts (a setting, a lot pick, an import) do show at once:
they are deliberate, and each is in the audit log.

Every file is also kept as it was made (``tax_files``, state migration
137), with the settings it used, so an earlier one can always be had again
byte for byte. The caller has resolved the portfolio.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.app.serialize import UtcDatetime
from stonks.core.clock import SYSTEM_CLOCK
from stonks.store.state import SqliteState
from stonks.tax.pack import PackFile

ActionKind = Literal["split", "dividend"]


class TaxActionView(BaseModel):
    """A corporate action a year's files leave out, or took in on a rebuild."""

    ticker: str
    kind: ActionKind
    ex_date: date
    per_share: float = Field(
        description="New shares per old share for a split, cash per share in the "
        "instrument's currency for a dividend."
    )
    applied_at: UtcDatetime = Field(description="When it reached the portfolio.")

    def words(self) -> str:
        what = (
            f"split {self.per_share:g} for 1"
            if self.kind == "split"
            else f"dividend {self.per_share:g} a share"
        )
        return f"{self.ticker} {what} on {self.ex_date.isoformat()}"


class TaxYearDataView(BaseModel):
    """Which market data a year's tax files use."""

    portfolio_id: str
    year: int
    closed: bool = Field(description="The year is over, so its files stay as they were made.")
    data_known_at: UtcDatetime | None = Field(
        default=None,
        description="The exchange rates and corporate actions used are those known then. Null "
        "until the first file of a closed year, and while the year runs: then the newest.",
    )
    new_actions: list[TaxActionView] = Field(
        default_factory=list[TaxActionView],
        description="Corporate actions that came later and are left out until you rebuild: the "
        "year's dividends, and splits up to its end.",
    )


class TaxFileView(BaseModel):
    """A tax file as it was made."""

    id: int
    name: str = Field(description="For example gains-2025.csv.")
    kind: Literal["gains", "dividends", "open_lots", "fees", "interest"]
    year: int
    made_at: UtcDatetime
    data_known_at: UtcDatetime
    base_currency: str
    jurisdiction: str
    lot_method: str
    wash_sales: bool
    domicile: str
    sha256: str = Field(description="SHA-256 of the file.")


def utc_stamp(value: object) -> datetime | None:
    """A stored time, UTC, or ``None`` when it is not one."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def year_closed(year: int, today: date | None = None) -> bool:
    return year < (today or SYSTEM_CLOCK.now().date()).year


def known_times(state: SqliteState, portfolio_id: str, year: int) -> list[datetime]:
    """When the year's data was fixed: the first file, then each rebuild."""
    rows = state.sql(
        "SELECT known_at FROM tax_year_data WHERE portfolio_id = ? AND year = ? ORDER BY id",
        [portfolio_id, year],
    )
    return [t for r in rows if (t := utc_stamp(r["known_at"])) is not None]


def fix_year(
    state: SqliteState, portfolio_id: str, year: int, known_at: datetime, actor: str
) -> None:
    """Fix the year's files to the data known at ``known_at``."""
    state.execute(
        "INSERT INTO tax_year_data (portfolio_id, year, known_at, set_by) VALUES (?, ?, ?, ?)",
        [portfolio_id, year, known_at.astimezone(UTC).isoformat(), actor],
    )


def actions_of_year(
    state: SqliteState,
    portfolio_id: str,
    year: int,
    *,
    after: datetime,
    until: datetime | None = None,
) -> list[TaxActionView]:
    """The corporate actions behind the year's files that reached the
    portfolio after ``after`` (and by ``until``): the year's dividends, and
    every split up to its end, since an earlier one rescales lots sold in the
    year. One that met no holding changes nothing."""
    out: list[TaxActionView] = []
    for r in state.sql(
        "SELECT ticker, kind, ex_date, value, applied_at FROM corporate_action_ledger"
        " WHERE portfolio_id = ? AND (kind = 'split' OR ex_date >= ?) AND ex_date < ?"
        " AND (abs(quantity_before) > 1e-9 OR abs(quantity_after) > 1e-9)"
        " ORDER BY ex_date, ticker, kind",
        [portfolio_id, f"{year}-01-01", f"{year + 1}-01-01"],
    ):
        applied = utc_stamp(r["applied_at"])
        if applied is None or applied <= after or (until is not None and applied > until):
            continue
        out.append(
            TaxActionView(
                ticker=r["ticker"],
                kind=r["kind"],
                ex_date=date.fromisoformat(str(r["ex_date"])[:10]),
                per_share=float(r["value"]),
                applied_at=applied,
            )
        )
    return out


def data_notes(
    known_at: datetime | None, *, rebuilt: bool, added: Sequence[TaxActionView]
) -> list[str]:
    """The note rows that say which market data a file uses. ``added`` are
    the corporate actions its rebuilds took in."""
    if known_at is None:
        return [
            "# Exchange rates and corporate actions are the newest Stonks had when this file "
            "was made."
        ]
    when = f"{known_at.astimezone(UTC):%Y-%m-%d %H:%M} UTC"
    out = [
        f"# Exchange rates and corporate actions as Stonks knew them on {when}. Later changes "
        "are left out until you rebuild the year."
    ]
    if rebuilt:
        names = "; ".join(a.words() for a in added) or "none"
        out.append(f"# Rebuilt on {when}. Corporate actions added since the first file: {names}.")
    return out


def keep_file(
    state: SqliteState,
    portfolio_id: str,
    year: int,
    file: PackFile,
    text: str,
    *,
    settings: dict[str, Any],
    made_at: datetime,
    data_known_at: datetime,
    actor: str,
) -> None:
    """Keep ``text`` unless the newest file of that name is the same."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    last = state.sql(
        "SELECT sha256 FROM tax_files WHERE portfolio_id = ? AND name = ? ORDER BY id DESC LIMIT 1",
        [portfolio_id, file.name],
    )
    if last and last[0]["sha256"] == digest:
        return
    state.execute(
        "INSERT INTO tax_files (portfolio_id, kind, year, name, made_at, made_by, data_known_at,"
        " settings_json, sha256, content) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            portfolio_id,
            file.kind,
            year,
            file.name,
            made_at.astimezone(UTC).isoformat(),
            actor,
            data_known_at.astimezone(UTC).isoformat(),
            json.dumps(settings, sort_keys=True),
            digest,
            text,
        ],
    )


def kept_files(
    state: SqliteState, portfolio_id: str, year: int | None, *, limit: int, offset: int
) -> tuple[list[TaxFileView], int]:
    """One page of the files made, newest first, and how many there are."""
    where = "portfolio_id = ?"
    params: list[Any] = [portfolio_id]
    if year is not None:
        where, params = f"{where} AND year = ?", [*params, year]
    total = int(state.sql(f"SELECT COUNT(*) AS n FROM tax_files WHERE {where}", params)[0]["n"])
    rows = state.sql(
        "SELECT id, name, kind, year, made_at, data_known_at, settings_json, sha256"
        f" FROM tax_files WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
        [*params, limit, offset],
    )
    return [
        TaxFileView.model_validate(
            {
                **{k: r[k] for k in ("id", "name", "kind", "year", "sha256")},
                "made_at": utc_stamp(r["made_at"]),
                "data_known_at": utc_stamp(r["data_known_at"]),
                **json.loads(r["settings_json"]),
            }
        )
        for r in rows
    ], total


def kept_file(state: SqliteState, portfolio_id: str, file_id: int) -> tuple[str, str] | None:
    """``(name, content)`` of one file of the portfolio, as it was made."""
    rows = state.sql(
        "SELECT name, content FROM tax_files WHERE id = ? AND portfolio_id = ?",
        [file_id, portfolio_id],
    )
    return (str(rows[0]["name"]), str(rows[0]["content"])) if rows else None
