"""The versions of a strategy side by side, and newer versions of its blocks
(REQ-FLOW-VER-1, -3, -4).

What changed is said in whole sentences by :mod:`stonks.strategies.flow.changes`,
so the console, the assistant and a script read the same words. Two results
stand next to each other with how often the strategy was checked by then, and
with a warning when they did not test the same days and names.

Asking what a newer block version would have done differently compares buy
signals and no result, over the days a test may read, so it is no check (P2).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.fair_tests import FairTests
from stonks.app.serialize import FiniteFloat, UtcText
from stonks.app.studio_flow import Text, open_row, stored_list
from stonks.app.studio_values import sample_names
from stonks.app.universe_access import UniverseAccess
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.strategies.flow import FlowState, apply_edits, check
from stonks.strategies.flow.changes import Change, changes
from stonks.strategies.flow.edits import parse_edits
from stonks.strategies.flow.upgrades import signal_difference, upgrades_of
from stonks.strategies.flow.words import Words

if TYPE_CHECKING:  # pragma: no cover
    from stonks.app.studio import StudioService

#: Names and candles a newer block version is compared on.
UPGRADE_NAMES = 20
UPGRADE_BARS = 252


class VersionChange(BaseModel):
    kind: Literal["added", "removed", "changed", "text"]
    text: Text
    block: str | None = Field(description="The block it is about. Null: the whole strategy.")


class VersionResult(BaseModel):
    """The newest finished backtest of one version."""

    job_id: str
    start: date
    end: date
    n_names: int | None
    made: FiniteFloat
    worst_drop: FiniteFloat
    sharpe: FiniteFloat = Field(description="Null when it has too few trades to judge.")
    n_trades: int | None
    n_checks: int | None = Field(description="Results of this strategy seen by then.")


class VersionSide(BaseModel):
    number: int
    name: str
    updated_at: UtcText
    tested: bool
    on_trial: bool
    after_lockbox: bool = Field(description="Made after the months kept back were seen.")
    result: VersionResult | None


class VersionComparison(BaseModel):
    """``GET /api/studio/drafts/{id}/compare``: two versions, the older first."""

    before: VersionSide
    after: VersionSide
    changes: list[VersionChange] = Field(description="Empty when both are the same strategy.")
    caveat: Text | None = Field(
        description="Said when the two results do not answer the same question."
    )


class SignalExample(BaseModel):
    ticker: str
    day: date
    added: bool = Field(description="Only the newest version gives this buy signal.")


class BlockUpgrade(BaseModel):
    """A block with a newer version of its maths, and what it would change."""

    block: str
    name: Text
    version: int
    newest: int
    changed: Text | None = Field(description="What the newest version does differently.")
    n_names: int = Field(description="Names both versions were asked about.")
    n_days: int
    signals_before: int
    signals_after: int
    n_differ: int = Field(description="Buy signals only one of the two gives.")
    examples: list[SignalExample]
    message: Text


_OTHER_DAYS = Words(
    "The two tests read different days, so the difference may come from the days and not from "
    "the change.",
    "Οι δύο δοκιμές διάβασαν διαφορετικές ημέρες, οπότε η διαφορά μπορεί να οφείλεται στις "
    "ημέρες και όχι στην αλλαγή.",
)
_OTHER_NAMES = Words(
    "The two tests read different stocks, so the difference may come from the stocks and not "
    "from the change.",
    "Οι δύο δοκιμές διάβασαν διαφορετικές μετοχές, οπότε η διαφορά μπορεί να οφείλεται στις "
    "μετοχές και όχι στην αλλαγή.",
)
_OTHER_COSTS = Words(
    "The two tests used different costs or money, so the figures do not compare.",
    "Οι δύο δοκιμές είχαν διαφορετικά κόστη ή ποσό, οπότε τα νούμερα δεν συγκρίνονται.",
)
_UNTESTED = Words(
    "Test both versions to see their results side by side.",
    "Δοκιμάστε και τις δύο εκδόσεις για να δείτε τα αποτελέσματα δίπλα δίπλα.",
)
_ALIKE = Words(
    "Both versions give the same buy signals on {names} stocks over {days} days.",
    "Και οι δύο εκδόσεις δίνουν τα ίδια σήματα αγοράς σε {names} μετοχές για {days} ημέρες.",
)
_DIFFER = Words(
    "On {names} stocks over {days} days the buy signals go from {before} to {after}, and {n} of "
    "them are different.",
    "Σε {names} μετοχές για {days} ημέρες τα σήματα αγοράς πάνε από {before} σε {after}, και {n} "
    "από αυτά είναι διαφορετικά.",
)
_UNKNOWN = Words(
    "The difference cannot be shown here, because these rules also read more than the prices of "
    "one stock, or there are no prices yet. Test the strategy after the change.",
    "Η διαφορά δεν μπορεί να φανεί εδώ, γιατί οι κανόνες διαβάζουν κάτι παραπάνω από τις τιμές "
    "μίας μετοχής ή δεν υπάρχουν ακόμη τιμές. Δοκιμάστε τη στρατηγική μετά την αλλαγή.",
)


def changes_between(before: Any | None, after: Any) -> list[Change]:
    """What changed between two stored revisions. Nothing for the first."""
    if before is None:
        return []
    return changes(open_row(before)[0].document, open_row(after)[0].document)


def after_lockbox(row: Any, opened_at: datetime | None) -> bool:
    """REQ-FLOW-HONEST-9: an edit made once the months kept back were seen."""
    if opened_at is None or row["change"] == "renamed":
        return False
    return datetime.fromisoformat(row["updated_at"]) > opened_at


class StudioVersions:
    def __init__(self, studio: StudioService) -> None:
        self._studio = studio
        self._ctx = studio._ctx  # pyright: ignore[reportPrivateUsage]

    # ---- two versions --------------------------------------------------------------

    def compare(
        self, draft_id: str, first: int, second: int, principal: Principal | None = None
    ) -> VersionComparison:
        draft = self._studio.get_draft(draft_id, principal)
        if draft.kind != "rule":
            raise ValidationError("Only versions of a strategy made of rules can be compared.")
        if first == second:
            raise ValidationError("Choose two different versions.")
        with self._ctx.state() as state:
            opened_at = FairTests(self._ctx.settings, state).checks(draft_id).lockbox_opened_at
            rows = [_revision_row(state, draft_id, n) for n in sorted((first, second))]
            runs = [_newest_test(state, draft_id, r["number"]) for r in rows]
        older, newer = (
            VersionSide(
                number=row["number"],
                name=row["name"],
                updated_at=row["updated_at"],
                tested=row["tested_at"] is not None,
                on_trial=row["trial_at"] is not None,
                after_lockbox=after_lockbox(row, opened_at),
                result=None if run is None else _result(run),
            )
            for row, run in zip(rows, runs, strict=True)
        )
        return VersionComparison(
            before=older,
            after=newer,
            changes=[
                VersionChange(kind=c.kind, text=Text.of(c.text), block=c.block)
                for c in changes_between(rows[0], rows[1])
            ],
            caveat=_caveat(runs),
        )

    # ---- newer blocks ----------------------------------------------------------------

    def upgrades(self, draft_id: str, principal: Principal | None = None) -> list[BlockUpgrade]:
        """Each block with a newer version, with the buy signals that would
        change if only that block moved."""
        _, document = self._studio.flow.document(draft_id, principal)
        offers = upgrades_of(document)
        if not offers:
            return []
        old = check(document.as_json()).rules
        bars = self._bars(draft_id, document, principal) if old is not None else []
        out: list[BlockUpgrade] = []
        for offer in offers:
            moved = apply_edits(
                FlowState(document),
                parse_edits([{"op": "upgrade_block", "id": offer.block}]),
                today=SYSTEM_CLOCK.now().date().isoformat(),
            ).check.rules
            found = None
            if old is not None and moved is not None and bars and _reads_prices_only(old, moved):
                found = signal_difference(old, moved, bars, bars=UPGRADE_BARS)
            facts = {
                "n_names": found.names if found else 0,
                "n_days": found.days if found else 0,
                "signals_before": found.before if found else 0,
                "signals_after": found.after if found else 0,
                "n_differ": found.differ if found else 0,
            }
            if found is None:
                message = _UNKNOWN
            elif found.differ == 0:
                message = _ALIKE.fill(names=found.names, days=found.days)
            else:
                message = _DIFFER.fill(
                    names=found.names,
                    days=found.days,
                    before=found.before,
                    after=found.after,
                    n=found.differ,
                )
            out.append(
                BlockUpgrade(
                    block=offer.block,
                    name=Text.of(offer.name),
                    version=offer.version,
                    newest=offer.newest,
                    changed=Text.of(offer.changed) if offer.changed is not None else None,
                    examples=[
                        SignalExample(ticker=t, day=date.fromisoformat(d), added=added)
                        for t, d, added in (found.examples if found else ())
                    ],
                    message=Text.of(message),
                    **facts,
                )
            )
        return out

    def _bars(self, draft_id: str, document: Any, principal: Principal | None) -> Sequence[Any]:
        named = stored_list(document)
        if named is not None:
            UniverseAccess(self._ctx).check_user(
                None if principal is None else principal.user_id, named
            )
        with self._ctx.state() as state:
            fair = FairTests(self._ctx.settings, state)
            end = fair.practice_end_of(draft_id) or fair.latest_practice_end()
        today = SYSTEM_CLOCK.now().date()
        day = min(end, today) if end is not None else today
        interval = Interval.parse(document.decides.interval)
        values = self._studio.values
        with self._ctx.lake() as lake:
            universe = values.universe_on(lake, document.as_json(), day)
            names = sample_names(universe, f"flow-values:{draft_id}", UPGRADE_NAMES)
            found = [values.bars_until(lake, t, interval, day) for t in names]
        return [b for b in found if b is not None]


def _reads_prices_only(*rules: Any) -> bool:
    """Whether a name's own bars answer the buy rule: company figures, scores
    over a list and the market do not come from them."""
    from stonks.strategies.flow.measure import CompanyFigure
    from stonks.strategies.flow.registry import block_registry

    beyond = {"score"} | {
        b.reads_as() for b in block_registry().values() if isinstance(b, CompanyFigure)
    }
    return not any(ind.kind in beyond for spec in rules for ind in spec.indicators)


def _revision_row(state: Any, draft_id: str, number: int) -> Any:
    rows = state.sql(
        "SELECT * FROM draft_revisions WHERE draft_id = ? AND number = ?", [draft_id, number]
    )
    if not rows:
        raise NotFoundError(f"draft {draft_id} has no revision {number}")
    return rows[0]


def _newest_test(state: Any, draft_id: str, number: int) -> dict[str, Any] | None:
    figures = ", ".join(
        f"json_extract(j.result_json, '$.{path}') AS {name}"
        for name, path in (
            ("made", "final_return"),
            ("worst_drop", "max_drawdown"),
            ("sharpe", "summary.sharpe"),
            ("n_trades", "summary.n_trades"),
            ("n_checks", "checks.n_checks"),
        )
    )
    rows = state.sql(
        f"SELECT j.id, j.params_json, {figures} FROM draft_runs d JOIN jobs j ON j.id = d.job_id"
        " WHERE d.draft_id = ? AND d.revision = ? AND d.kind = 'backtest'"
        " AND j.status = 'succeeded' AND j.result_json IS NOT NULL"
        " ORDER BY d.created_at DESC, d.rowid DESC LIMIT 1",
        [draft_id, number],
    )
    return dict(rows[0]) if rows else None


def _request(run: dict[str, Any]) -> dict[str, Any]:
    params = json.loads(run["params_json"])
    return params.get("request", params)


def _result(run: dict[str, Any]) -> VersionResult:
    request = _request(run)
    return VersionResult(
        job_id=run["id"],
        start=request["start"],
        end=request["end"],
        n_names=len(request.get("universe") or []) or None,
        made=run["made"],
        worst_drop=run["worst_drop"],
        sharpe=run["sharpe"],
        n_trades=run["n_trades"],
        n_checks=run["n_checks"],
    )


def _caveat(runs: Iterable[dict[str, Any] | None]) -> Text | None:
    sent = [None if run is None else _request(run) for run in runs]
    if None in sent:
        return Text.of(_UNTESTED)
    a, b = sent
    assert a is not None and b is not None
    if (a["start"], a["end"]) != (b["start"], b["end"]):
        return Text.of(_OTHER_DAYS)
    if sorted(a.get("universe") or []) != sorted(b.get("universe") or []) or a.get(
        "universe_id"
    ) != b.get("universe_id"):
        return Text.of(_OTHER_NAMES)
    money = ("initial_cash", "cost_model", "slippage_bps", "fee_per_trade", "rebalance_every_bars")
    if any(a.get(k) != b.get(k) for k in money):
        return Text.of(_OTHER_COSTS)
    return None
