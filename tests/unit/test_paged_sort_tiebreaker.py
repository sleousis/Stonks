"""Every paged SQL read sorts deterministically, ending in a unique key, so
offset paging never repeats or skips rows with equal sort keys
(REQ-API-LIST-9).

The test reads every ``LIMIT ? OFFSET ?`` query in ``src/stonks`` and
checks the last ``ORDER BY`` term: an ``id`` or ``rowid`` column, a
:class:`~stonks.app.pagination.Keyset` that ends in one, or a composite key
named below with the table key that makes it unique. Lists read in full and
cut with ``page_of`` name their sort in ``MEMORY_PAGED``.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "stonks"

#: Sorts that end in a composite unique key instead of an id: the file, the
#: ORDER BY text as written, and the key that makes it unique.
COMPOSITE_KEYS: dict[tuple[str, str], str] = {
    (
        "production/decisions.py",
        "as_of DESC, tick_id DESC, ticker",
    ): "trade_decisions PRIMARY KEY (tick_id, portfolio_id, ticker), one portfolio per read",
    (
        "universes/store.py",
        "COALESCE(end_date, start_date) DESC, ticker, start_date DESC",
    ): "universe_membership PRIMARY KEY (universe_id, ticker, start_date), one universe per read",
    (
        "app/market.py",
        "{order}",
    ): "every sort ends in ticker, interval: one row per series",
    (
        "app/market.py",
        "{rank_sql}coalesce(is_delisted, false), id",
    ): "instruments.id is the primary key",
    (
        "ingest/backfill/state.py",
        "phase, updated_at DESC, unit_key",
    ): "backfill_units PRIMARY KEY (phase, unit_key)",
    (
        "app/studio.py",
        "d.number DESC",
    ): "ROW_NUMBER() over one draft's backtests: one number per backtest",
    (
        "app/studio.py",
        "number DESC",
    ): "draft_revisions UNIQUE (draft_id, number), one draft per read",
    (
        "store/lake.py",
        "f.ticker, f.period_end, f.frequency, f.check_id",
    ): "statement_flags PRIMARY KEY (ticker, period_end, frequency, check_id), reviews joined on it",
}

_ID_TAIL = re.compile(r"^(\w+\.)?(id|rowid)(\s+(ASC|DESC))?$", re.I)
_KEYSET = re.compile(r"^\{(\w+)\.order_by\}$")


def _paged_sorts() -> list[tuple[str, str]]:
    """``(file, ORDER BY text)`` of every ``LIMIT ? OFFSET ?`` query."""
    found: list[tuple[str, str]] = []
    for path in sorted(SRC.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"LIMIT \? OFFSET \?", text):
            head = text[max(0, match.start() - 600) : match.start()]
            at = head.rfind("ORDER BY")
            assert at >= 0, f"{path}: a paged query with no ORDER BY"
            raw = head[at + len("ORDER BY") :]
            # Join the pieces of a string split over lines.
            sort = re.sub(r'"\s*\n\s*f?"', "", raw)
            sort = re.sub(r"\s+", " ", sort).strip().strip('"').strip()
            found.append((path.relative_to(SRC).as_posix(), sort))
    return found


def _keyset_tail(rel: str, name: str) -> str | None:
    text = (SRC / rel).read_text(encoding="utf-8")
    match = re.search(rf"{name} = Keyset\(([^)]*)\)", text)
    if not match:
        return None
    return match.group(1).split(",")[-1].strip().strip('"')


def test_the_scan_finds_the_paged_queries():
    sorts = _paged_sorts()
    assert len(sorts) >= 20
    assert ("app/orders.py", "{_ORDER_KEYS.order_by}") in sorts


def test_every_paged_sort_ends_in_a_unique_key():
    loose = []
    for rel, sort in _paged_sorts():
        if (rel, sort) in COMPOSITE_KEYS:
            continue
        keyset = _KEYSET.match(sort)
        if keyset:
            tail = _keyset_tail(rel, keyset.group(1))
            if tail is not None and _ID_TAIL.match(tail):
                continue
            loose.append((rel, sort))
            continue
        last = sort.split(",")[-1].strip()
        if not _ID_TAIL.match(last):
            loose.append((rel, sort))
    assert loose == [], "end the ORDER BY in a unique key (id) or name the key in COMPOSITE_KEYS"


def test_the_composite_list_is_not_stale():
    assert set(COMPOSITE_KEYS) <= set(_paged_sorts())


#: Lists read in full and cut with ``page_of``: how the call reads, then the
#: file and the sort that orders it. Every sort ends in a unique key. A new
#: ``page_of`` call needs a row here.
MEMORY_PAGED: dict[str, tuple[str, str]] = {
    "services.account.list_exports": ("accounts/data_export.py", "ORDER BY created_at DESC, id"),
    "services.assistant.turns": ("assistant/store.py", "ORDER BY started_at, id"),
    "auth.list_passkeys": ("auth/service.py", "ORDER BY created_at, id"),
    "auth.list_tokens": ("auth/service.py", "ORDER BY created_at, id"),
    # One call: the last uses of one API token (auth.token_uses).
    "uses": ("auth/token_uses.py", "ORDER BY id DESC"),
    "auth.list_sessions": (
        "auth/service.py",
        "ORDER BY last_seen_at DESC, created_at DESC, id_hash",
    ),
    "moves.list": ("ingest/source_moves.py", "ORDER BY id DESC"),
    "services.ranking_models.models": ("app/ranking_models.py", "ORDER BY created_at, id"),
    "services.notifications.deliveries": ("notify/history.py", "ORDER BY d.id DESC"),
    "services.records.of_portfolio": ("records/seal.py", "ORDER BY declared_at, id"),
    "services.backups.list": ("ops/backup.py", "key=lambda r: (r.created_at, r.id)"),
    "_service(services).list@cash_flows": ("insights/flows.py", "ORDER BY c.flow_date, c.id"),
    "services.connections.list": ("connections/service.py", "ORDER BY c.created_at, c.id"),
    # One connection per read: UNIQUE (connection_id, external_account_id).
    "services.connections.accounts": (
        "connections/service.py",
        "ORDER BY a.first_seen_at, a.external_account_id",
    ),
    "halts.list": ("production/halts.py", "ORDER BY id DESC"),
    "halts.strategy_stops": ("production/strategy_stops.py", "ORDER BY id DESC"),
    # One trade per read: the version is unique in it.
    "journal.review_history": ("journal/store.py", "ORDER BY version DESC"),
    "journal.orphaned_reviews": ("app/journal.py", "key=lambda a: (a.updated_at, a.trade_id)"),
    "journal.playbooks": ("journal/store.py", "ORDER BY name, id"),
    # One note per read: the version is unique in it (journal_note_versions).
    "tca.note_history": ("production/tca.py", "ORDER BY version DESC"),
    # One strategy per read: the version is unique in it.
    "services.model_versions.list": ("registry/versions.py", "ORDER BY version"),
    "services.model_versions.history": ("registry/versions.py", "ORDER BY id"),
    "services.model_versions.candidates": (
        "registry/versions.py",
        "ORDER BY s.created_at, mv.strategy_id, mv.version",
    ),
    "services.notifications.failed": (
        "notify/resend.py",
        "ORDER BY d.updated_at DESC, d.id DESC",
    ),
    "services.notifications.devices": ("notify/service.py", "ORDER BY created_at, rowid"),
    # Then the running ones first, a stable sort.
    "services.option_strategies.runs": (
        "options/live/strategy_runs.py",
        "ORDER BY started_at DESC, rowid DESC",
    ),
    "services.options.underlyings": (
        "options/store.py",
        "GROUP BY underlying ORDER BY underlying",
    ),
    "services.order_drafts.list": (
        "production/order_drafts.py",
        "ORDER BY created_at DESC, id DESC",
    ),
    "services.plans.list": (
        "app/plans.py",
        "ORDER BY status = 'ended', created_at, id",
    ),
    # One plan per read: PRIMARY KEY (plan_id, due_date).
    "services.plans.dates": ("app/plans.py", "ORDER BY due_date DESC"),
    "services.portfolio.list_mine": ("accounts/portfolios.py", "ORDER BY p.created_at, p.id"),
    "services.portfolio_access.shares": ("accounts/shares.py", "ORDER BY created_at, id"),
    "services.portfolio.trading_modes": ("accounts/portfolios.py", "ORDER BY p.created_at, p.id"),
    "services.subscriptions.list": ("accounts/subscriptions.py", "ORDER BY s.created_at, s.id"),
    "services.price_alerts.list": ("app/price_alerts.py", "ORDER BY created_at, id"),
    "reports@reconcile": ("production/live/checks.py", "ORDER BY taken_at DESC, rowid DESC"),
    "services.retirement_choices.list_open": ("accounts/retirement.py", "ORDER BY asked_at, id"),
    "services.ranking.list": ("app/ranking.py", "ORDER BY created_at, id"),
    "services.screener.list": ("app/screener.py", "ORDER BY created_at, id"),
    # One alert per screen: screen_id is the primary key.
    "services.screen_alerts.list": (
        "app/screen_alerts.py",
        "ORDER BY a.created_at, a.screen_id",
    ),
    "_service(services).list@statement_imports": (
        "app/statement_imports.py",
        "ORDER BY i.created_at DESC, i.id DESC",
    ),
    "services.strategies.history": ("registry/store.py", "ORDER BY id"),
    # PRIMARY KEY (old_symbol, valid_to, source). The bundled list follows,
    # sorted by the same day and symbol.
    "changes.list": ("store/lake.py", "FROM symbol_changes ORDER BY valid_to, old_symbol, source"),
    # One draft per read.
    "waiting@studio": ("app/studio_proposals.py", "ORDER BY created_at DESC, rowid DESC"),
    "waiting": ("accounts/access_requests.py", "ORDER BY r.sent_at, r.id"),
    # One call: GET /api/people reads it before it pages (people.attention).
    "found": ("app/people.py", "key=lambda a: (not a.blocked, -a.problems, a.user_id)"),
    # PRIMARY KEY (sell_fill_id, buy_fill_id).
    "_service(services).picks": ("app/tax.py", "ORDER BY p.sell_fill_id, p.buy_fill_id"),
    "services.tickets.list": ("production/tickets.py", "ORDER BY created_at DESC, ticker, id"),
    "services.universes.list": ("universes/store.py", "FROM universe_definitions ORDER BY id"),
    "services.universes.exchanges": ("universes/store.py", "GROUP BY exchange ORDER BY exchange"),
    "_service(services).list@watchlists": ("app/watchlists.py", "ORDER BY created_at, id"),
    "users@auth": ("accounts/users.py", "ORDER BY id"),
    "items@assistant_chat": ("assistant/chat_store.py", "ORDER BY m.created_at DESC, m.id DESC"),
    "rows@assistant_models": ("assistant/switch_store.py", "ORDER BY created_at DESC, id DESC"),
    # Two calls: tool groups in registration order (a fixed tuple of unique
    # names) and the sign-ups.
    "views@auth": ("signup/service.py", "THEN 0 ELSE 1 END, created_at DESC, id"),
}


def _memory_pages() -> set[str]:
    """What each ``page_of(...)`` call cuts: the service call or the name,
    with ``@<file>`` when the text alone does not say which."""
    found: set[str] = set()
    for path in sorted(SRC.rglob("*.py")):
        if path.name == "pagination.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and ast.unparse(node.func) == "page_of"):
                continue
            items = node.args[0]
            if isinstance(items, ast.ListComp):
                items = items.generators[0].iter
            text = ast.unparse(items.func if isinstance(items, ast.Call) else items)
            if f"{text}@{path.stem}" in MEMORY_PAGED:
                text = f"{text}@{path.stem}"
            found.add(text)
    return found


def test_every_list_paged_in_memory_names_its_sort():
    assert _memory_pages() == set(MEMORY_PAGED), "add the list and its unique sort to MEMORY_PAGED"


def test_the_named_sorts_are_the_ones_in_the_code():
    gone = []
    for call, (rel, sort) in MEMORY_PAGED.items():
        text = (SRC / rel).read_text(encoding="utf-8")
        text = re.sub(r"\s+", " ", re.sub(r'"\s*\n\s*f?"', "", text))
        # Nothing may follow the unique key: not a longer name, not another term.
        end = "" if sort.startswith("key=") else r"(?![\w.,]| DESC)"
        if not re.search(re.escape(sort) + end, text):
            gone.append((call, rel, sort))
    assert gone == [], "the sort changed: end it in a unique key and update MEMORY_PAGED"
