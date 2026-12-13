"""The closer watch on a newly approved strategy (REQ-STRAT-MON-6).

For the first ten trading days after an approval (``[production.
new_strategy_watch] sessions``), the admin who approved the strategy hears
about:

- every order of the strategy that filled on a real-money portfolio,
  called after a reconcile next to the owner's own fill alert. Paper fills
  send nothing, to anyone (owner decision NOTIF3);
- every risk rule that changed or dropped one of its orders, in any
  portfolio, paper ones too, called by the ``new_strategy_watch`` tick hook
  and the intraday engine.

The approval is the newest change to ``active`` in ``status_changes``. An
approval made from the shell, or by an admin who is one no longer, is
watched by every admin instead.

Admins never see other people's holdings, so a notice names the strategy,
the rule and how many orders, and never a portfolio, a person, a ticker, a
quantity or an amount. A fill uses the owner alert's dedupe key, so an
admin who owns the portfolio hears of each order once.

A failure is logged and never undoes a fill or a tick.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.production.new_strategy_watch_settings import NewStrategyWatchSettings
from stonks.production.rules import RiskAdjustment
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.portfolio.pipeline import PipelineResult

_log = get_logger("stonks.production.new_strategy_watch")

Publish = Callable[[Event], Any]


@dataclass(frozen=True)
class Watch:
    strategy_id: str
    approved_on: date
    audience: Audience


def watch_settings() -> NewStrategyWatchSettings:
    from stonks.config import load_settings

    return load_settings().production.new_strategy_watch


def watched(
    state: SqliteState,
    strategy_ids: Iterable[str],
    on: date,
    settings: NewStrategyWatchSettings | None = None,
) -> dict[str, Watch]:
    """The active strategies among ``strategy_ids`` still in their first
    trading days on ``on``, with who watches them."""
    ids = sorted(set(strategy_ids))
    if not ids:
        return {}
    marks = ", ".join("?" for _ in ids)
    rows = state.sql(
        "SELECT c.strategy_id, c.actor, c.created_at FROM status_changes c"
        " JOIN strategies s ON s.id = c.strategy_id AND s.status = 'active'"
        f" WHERE c.strategy_id IN ({marks}) AND c.id = (SELECT MAX(id) FROM status_changes"
        " WHERE strategy_id = c.strategy_id AND kind = 'status')"
        " AND c.to_status = 'active'",
        ids,
    )
    if not rows:
        return {}
    settings = settings or watch_settings()
    if not settings.enabled:
        return {}
    out: dict[str, Watch] = {}
    for r in rows:
        approved = datetime.fromisoformat(r["created_at"]).date()
        if _sessions_after(approved, on, settings.calendar) > settings.sessions:
            continue
        sid = str(r["strategy_id"])
        out[sid] = Watch(sid, approved, _watcher(state, str(r["actor"])))
    return out


def _sessions_after(approved: date, on: date, calendar: str) -> int:
    from stonks.scheduling.calendar import get_calendar

    first = approved + timedelta(days=1)
    return len(get_calendar(calendar).sessions(first, on)) if on >= first else 0


def _watcher(state: SqliteState, actor: str) -> Audience:
    """The approving admin, or every admin when the approval names no
    person who is an active admin today."""
    kind, _, user_id = actor.partition(":")
    if kind == "user" and user_id:
        rows = state.sql(
            "SELECT 1 FROM users WHERE id = ? AND role = 'admin' AND status = 'active'"
            " AND kind = 'human'",
            [user_id],
        )
        if rows:
            return Audience.users(user_id)
    return Audience.admins()


# ---- fills -------------------------------------------------------------------------------


def notify_watched_fills(
    state: SqliteState,
    portfolio_id: str,
    *,
    since: datetime,
    on: date,
    publish: Publish | None = None,
    settings: NewStrategyWatchSettings | None = None,
) -> int:
    """One notice per order of a newly approved strategy with a fill at or
    after ``since`` on a real-money portfolio. Returns how many events went
    to the router, which drops repeats. Never raises."""
    from stonks.notify.router import portfolio_is_real_money
    from stonks.production.ledger import ledger_filter

    try:
        if not portfolio_is_real_money(state, portfolio_id):
            return 0
        where, params = ledger_filter(state, "orders", portfolio_id, alias="o")
        rows = state.sql(
            "SELECT o.client_id, o.status, o.strategy_id FROM orders o"
            f" WHERE {where} AND o.status IN ('filled', 'partially_filled')"
            " AND o.strategy_id IS NOT NULL"
            " AND EXISTS (SELECT 1 FROM fills f WHERE f.order_client_id = o.client_id"
            " AND f.filled_at >= ?) ORDER BY o.client_id",
            [*params, since.astimezone(UTC).isoformat(timespec="seconds")],
        )
        watches = watched(state, (str(r["strategy_id"]) for r in rows), on, settings)
        if not watches:
            return 0
        names = _names(state, watches)
        send = publish or _publisher(state)
        sent = 0
        for r in rows:
            watch = watches.get(str(r["strategy_id"]))
            if watch is None:
                continue
            verb = "partly filled" if r["status"] == "partially_filled" else "filled"
            send(
                Event(
                    category="fill",
                    urgency="normal",
                    title=f"New strategy {names[watch.strategy_id]}: order {verb}",
                    body=f"An order of this strategy {verb} on a real-money portfolio. {_why(watch)}",
                    audience=watch.audience,
                    dedupe_key=f"fill:{r['client_id']}",  # the owner alert's key
                    deep_link=_link(watch),
                    strategy_id=watch.strategy_id,
                    live=True,
                )
            )
            sent += 1
        return sent
    except Exception as exc:  # alerting is a side channel
        _log.error("new_strategy_watch.fills_failed", portfolio_id=portfolio_id, error=str(exc))
        return 0


# ---- risk rules --------------------------------------------------------------------------


def hits_by_strategy(
    adjustments: Sequence[RiskAdjustment],
    pipeline: PipelineResult | None,
    book_strategies: Iterable[str] = (),
) -> dict[str, list[RiskAdjustment]]:
    """Whose orders each adjustment touched: the strategies that proposed or
    targeted its ticker, else the one that decided the book. A hit that
    names none of them belongs to every strategy of the book, so a watched
    strategy never misses one."""
    book = tuple(book_strategies)
    out: dict[str, list[RiskAdjustment]] = defaultdict(list)
    for adj in adjustments:
        owners: set[str] = set()
        if pipeline is not None:
            owners = {
                o.strategy_id for o in pipeline.proposed if o.ticker == adj.ticker and o.strategy_id
            } | set(pipeline.attribution.get(adj.ticker, {}))
            if not owners and pipeline.decided_by is not None:
                owners = {pipeline.decided_by}
        for sid in sorted(owners or set(book)):
            out[sid].append(adj)
    return dict(out)


def notify_rule_hits(
    state: SqliteState,
    portfolio_id: str,
    adjustments: Sequence[RiskAdjustment],
    pipeline: PipelineResult | None,
    *,
    on: date,
    book_strategies: Iterable[str] = (),
    publish: Publish | None = None,
    settings: NewStrategyWatchSettings | None = None,
) -> int:
    """One notice per newly approved strategy and rule that changed or
    dropped its orders in this decision. The same hits again the same day
    (a run repeated) send nothing. Returns how many events went to the
    router. Never raises."""
    from stonks.notify.router import portfolio_is_real_money

    try:
        if not adjustments:
            return 0
        hits = hits_by_strategy(adjustments, pipeline, book_strategies)
        watches = watched(state, hits, on, settings)
        if not watches:
            return 0
        names = _names(state, watches)
        live = portfolio_is_real_money(state, portfolio_id)
        send = publish or _publisher(state)
        sent = 0
        for sid, watch in watches.items():
            by_rule: dict[str, set[tuple[str, str]]] = defaultdict(set)
            for adj in hits[sid]:
                by_rule[adj.rule].add((adj.ticker, adj.side))
            for rule, orders in sorted(by_rule.items()):
                send(_rule_event(watch, names[sid], rule, orders, portfolio_id, on, live))
                sent += 1
        return sent
    except Exception as exc:  # alerting is a side channel
        _log.error("new_strategy_watch.rules_failed", portfolio_id=portfolio_id, error=str(exc))
        return 0


def _rule_event(
    watch: Watch,
    name: str,
    rule: str,
    orders: set[tuple[str, str]],
    portfolio_id: str,
    on: date,
    live: bool,
) -> Event:
    count = "1 order" if len(orders) == 1 else f"{len(orders)} orders"
    # hashed: the key stays short and tells one set of hits from another
    facts = "|".join([portfolio_id, rule, *sorted(f"{t}:{s}" for t, s in orders)])
    digest = hashlib.sha256(facts.encode()).hexdigest()[:16]
    return Event(
        category="risk",
        level="warning",
        urgency="normal",
        title=f"New strategy {name}: a risk rule stepped in",
        body=f"{rule.replace('_', ' ').capitalize()} changed or dropped {count}. {_why(watch)}",
        audience=watch.audience,
        dedupe_key=f"watch_rule:{on.isoformat()}:"
        f"{hashlib.sha256(watch.strategy_id.encode()).hexdigest()[:12]}:{digest}",
        deep_link=_link(watch),
        strategy_id=watch.strategy_id,
        live=live,
    )


def _why(watch: Watch) -> str:
    return f"You get this because it was approved on {watch.approved_on.isoformat()}."


def _link(watch: Watch) -> str:
    return f"/strategies/{quote(watch.strategy_id, safe='')}"


def _names(state: SqliteState, watches: Iterable[str]) -> dict[str, str]:
    from stonks.app.strategy_names import strategy_names

    return strategy_names(state, list(watches))


def _publisher(state: SqliteState) -> Publish:
    from stonks.notify.router import configured_router

    return configured_router(state).publish
