"""What each write command asks the running app to do while the app holds
the lake (REQ-API-CLI-10).

One function per command, named after it. Each takes the app and the
command's own options (:func:`stonks.cli_forward.through_app`), and the
command has already checked the option values by then. An option the app's
route has no field for ends with one sentence and exit code 3, never with
the option dropped."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from stonks.cli_common import NO_REASON, print_json, shell_reason, split_csv
from stonks.cli_forward import RunningApp
from stonks.core.progress import counted

INGEST = "/api/ingest/runs"


def _seg(value: object) -> str:
    """One path segment."""
    return quote(str(value), safe="")


def _given(**fields: Any) -> dict[str, Any]:
    """The fields that were given."""
    return {k: v for k, v in fields.items() if v is not None}


def _ingest(app: RunningApp, body: dict[str, Any], *, what: str) -> None:
    """One ingest job, with the reason its audit row keeps (REQ-QUAL-LIFT-2)."""
    app.job(INGEST, {**body, "reason": shell_reason()}, what=what)


# ---- ingest ---------------------------------------------------------------------------


def ingest_prices(
    app: RunningApp,
    *,
    tickers: str | None,
    exchange: str | None,
    asset_class: str | None,
    since: str | None,
    until: str | None,
    source_id: str,
) -> None:
    from stonks import cli

    names = cli.price_tickers(tickers, exchange, asset_class)
    body = _given(
        kind="prices",
        source=source_id,
        tickers=names.tickers or None,
        exchange=names.exchange,
        since=since,
        until=until,
    )
    _ingest(app, body, what="price ingest")


def ingest_fundamentals(
    app: RunningApp, *, tickers: str, asset_class: str | None, source_id: str
) -> None:
    body = {"kind": "fundamentals", "source": source_id, "tickers": split_csv(tickers)}
    _ingest(app, body, what="fundamentals ingest")


def ingest_metadata(
    app: RunningApp, *, tickers: str | None, asset_class: str | None, source_id: str
) -> None:
    from stonks import cli

    # The route takes tickers only, so a class is listed here first.
    names = cli.metadata_tickers(
        tickers, asset_class, lambda: cli._build_source(app.settings, source_id)
    )
    body = {"kind": "metadata", "source": source_id, "tickers": names}
    _ingest(app, body, what="metadata ingest")


def ingest_intraday(
    app: RunningApp,
    *,
    tickers: str,
    interval: str,
    since: str | None,
    until: str | None,
    source_id: str,
) -> None:
    body = _given(
        kind="intraday",
        source=source_id,
        tickers=split_csv(tickers),
        interval=interval,
        since=since,
        until=until,
    )
    _ingest(app, body, what="intraday ingest")


def ingest_macro(
    app: RunningApp, *, countries: str, indicators: str | None, source_id: str
) -> None:
    wanted = split_csv(indicators)
    if [w.lower() for w in wanted] == ["all"]:
        wanted = ["all"]
    body = {
        "kind": "macro",
        "source": source_id,
        "countries": [c.upper() for c in split_csv(countries)],
        "indicators": wanted,
    }
    _ingest(app, body, what="macro ingest")


def ingest_tvl(app: RunningApp, *, chains: str, since: str | None, source_id: str) -> None:
    body = _given(kind="tvl", source=source_id, chains=split_csv(chains), since=since)
    _ingest(app, body, what="TVL ingest")


def ingest_fx(app: RunningApp, *, pairs: str | None, since: str | None, source_id: str) -> None:
    body = _given(kind="fx", source=source_id, pairs=split_csv(pairs), since=since)
    _ingest(app, body, what="FX ingest")


def ingest_borrow(app: RunningApp, *, markets: str | None) -> None:
    _ingest(app, {"kind": "borrow", "markets": split_csv(markets)}, what="borrow rate ingest")


def ingest_funds(app: RunningApp, *, tickers: str, source_id: str) -> None:
    body = {"kind": "funds", "source": source_id, "tickers": split_csv(tickers)}
    _ingest(app, body, what="fund holdings ingest")


def ingest_edgar(
    app: RunningApp,
    *,
    tickers: str | None,
    filers: str | None,
    kinds: str,
    since: str | None,
    until: str | None,
) -> None:
    chosen = set(split_csv(kinds))
    for kind in ("filings", "insiders", "holdings", "facts"):
        if kind not in chosen:
            continue
        names = {"filers": split_csv(filers)} if kind == "holdings" else {}
        names = names or {"tickers": split_csv(tickers)}
        body = {"kind": kind, **names, **_given(since=since, until=until)}
        _ingest(app, body, what=f"EDGAR {kind} ingest")


def ingest_europe(app: RunningApp, *, tickers: str | None, since: str | None) -> None:
    body = {"kind": "europe", "tickers": split_csv(tickers), **_given(since=since)}
    _ingest(app, body, what="ingest of European yearly reports")


def ingest_aggregate(
    app: RunningApp, *, tickers: str, source_interval: str, target_interval: str
) -> None:
    body = {
        "kind": "aggregate",
        "tickers": split_csv(tickers),
        "interval": source_interval,
        "target_interval": target_interval,
    }
    _ingest(app, body, what="aggregation")


def ingest_all_intervals(
    app: RunningApp,
    *,
    tickers: str,
    since: str | None,
    until: str | None,
    intraday_since: str | None,
    source_id: str,
) -> None:
    body = _given(
        kind="all_intervals",
        source=source_id,
        tickers=split_csv(tickers),
        since=since,
        until=until,
        intraday_since=intraday_since,
    )
    _ingest(app, body, what="ingest of every interval")


def options_ingest(
    app: RunningApp,
    *,
    underlyings: str,
    since: str | None,
    until: str | None,
    source_id: str,
    max_expiry_days: int | None,
    strike_band: float | None,
) -> None:
    if (max_expiry_days, strike_band) != (365, 0.3):
        app.refuse("it keeps chains to 365 days and a 0.3 strike band: leave those options out")
    body = _given(
        kind="options",
        source=source_id,
        tickers=split_csv(underlyings),
        since=since or None,
        until=until or None,
    )
    _ingest(app, body, what="options ingest")


def options_paper_day(app: RunningApp, *, as_of: str | None) -> None:
    from stonks.cli_options import _print_day

    _print_day(
        app.post(
            "/api/options/runs/evaluate",
            _given(as_of=as_of or None),
            what="day of the options strategies",
        )
    )


def audit_statements(app: RunningApp, *, tickers: str | None) -> None:
    body = {"kind": "statement_audit", "tickers": split_csv(tickers)}
    _ingest(app, body, what="statement audit")


def backfill_run(
    app: RunningApp,
    *,
    phases: str | None,
    exchanges: str | None,
    max_calls: int | None,
    budget: int | None,
    until_budget: bool,
) -> None:
    if max_calls is not None:
        app.refuse("its backfill has no --max-calls: use --budget, or stop the app first")
    if until_budget:
        app.refuse(
            "its backfill waits for the daily reset by itself: leave --until-budget out, or stop"
            " the app first"
        )
    body = _given(
        phases=split_csv(phases) or None,
        exchanges=split_csv(exchanges) or None,
        budget=budget,
        reason=shell_reason(),
    )
    view = app.post("/api/ingest/backfill/start", body, what="backfill")
    app.done(f"backfill {view.get('state')} (stonks ingest backfill status shows it)")


def backfill_preview(app: RunningApp, *, phase: str, as_json: bool) -> None:
    from stonks.cli_backfill import print_preview

    view = app.get(f"/api/ingest/backfill/preview?phase={_seg(phase)}", what="backfill preview")
    print_preview(view, as_json=as_json)


def calendars_refresh(
    app: RunningApp,
    *,
    source: str,
    start: str | None,
    end: str | None,
    tickers: str | None,
    countries: str | None,
    alerts: bool,
) -> None:
    body = _given(
        source=source,
        start=start,
        end=end,
        tickers=split_csv(tickers) or None,
        countries=[c.upper() for c in split_csv(countries)] or None,
        alerts=alerts,
    )
    app.job("/api/calendars/refresh", body, what="calendar refresh")


# ---- universes and screens ------------------------------------------------------------


def _definition_body(definition: Any) -> dict[str, Any]:
    return definition.model_dump(
        mode="json", include={"kind", "name", "description", "spec"}, exclude_none=True
    )


def universe_create(
    app: RunningApp,
    *,
    universe_id: str,
    kind: str,
    tickers: str | None,
    csv: Path | None,
    spec: str | None,
    name: str | None,
    description: str | None,
) -> None:
    from stonks.universes.commands import _definition

    made = _definition(universe_id, kind, tickers, csv, spec, name, description)
    app.post("/api/universes", {"id": universe_id, **_definition_body(made)}, what="new universe")
    app.done(f"created {universe_id} ({kind}); refresh it to add members")


def universe_update(
    app: RunningApp,
    *,
    universe_id: str,
    kind: str | None,
    tickers: str | None,
    csv: Path | None,
    spec: str | None,
    name: str | None,
    description: str | None,
) -> None:
    from stonks.universes.commands import _definition

    path = f"/api/universes/{_seg(universe_id)}"
    current = app.get(path, what="universe change")
    new_kind = kind or current["kind"]
    changed = _definition(
        universe_id,
        new_kind,
        tickers,
        csv,
        spec,
        current.get("name") if name is None else name,
        current.get("description") if description is None else description,
        current=current["spec"] if new_kind == current["kind"] else {},
    )
    app.put(path, _definition_body(changed), what="universe change")
    app.done(f"updated {universe_id}; refresh it to rebuild the members")


def universe_delete(app: RunningApp, *, universe_id: str, yes: bool) -> None:
    app.delete(f"/api/universes/{_seg(universe_id)}", what="universe delete")
    app.done(f"deleted {universe_id}")


def universe_refresh(app: RunningApp, *, universe_id: str, as_of: str | None) -> None:
    if as_of is not None:
        app.refuse("it refreshes a universe as of today: leave --as-of out")
    app.job(f"/api/universes/{_seg(universe_id)}/refresh", what="universe refresh")


def universe_ensure(
    app: RunningApp, *, universe_id: str, start: str, end: str, interval: str, source: str
) -> None:
    body = {"start": start, "end": end, "interval": interval, "source": source}
    app.job(f"/api/universes/{_seg(universe_id)}/ensure", body, what="fetch of missing bars")


def universe_import_index(app: RunningApp, *, index_id: str, path: Path, fmt: str | None) -> None:
    body = {
        "index_id": index_id,
        "format": fmt or ("json" if path.suffix.lower() == ".json" else "csv"),
        "content": path.read_text(encoding="utf-8"),
    }
    view = app.post("/api/universes/index-history", body, what="index import")
    app.done(f"{index_id}: {view['constituents']} constituents, {view['changes']} changes")


def universe_delete_index_day(app: RunningApp, *, index_id: str, day: str, reason: str) -> None:
    path = f"/api/universes/index-history/{_seg(index_id)}/{_seg(day)}?reason={_seg(reason)}"
    view = app.delete(path, what="index day delete")
    latest = view.get("as_of") if isinstance(view, dict) else None
    app.done(f"{index_id}: removed {day}; latest snapshot now {latest or 'none'}")


def screener_save(app: RunningApp, *, name: str, spec: str) -> None:
    from stonks.cli_screener import _spec

    saved = app.post("/api/screener/screens", {"name": name, "spec": _spec(spec)}, what="screen")
    app.done(f"saved {saved['id']} ({saved['name']})")


def ranking_save(
    app: RunningApp, *, name: str, spec: str | None, file: Path | None, copy_of: str | None
) -> None:
    from stonks.cli_rankings import read_spec

    body = _given(name=name, spec=read_spec(spec, file), copy_of=copy_of)
    saved = app.post("/api/factors/rankings", body, what="ranking system")
    app.done(f"saved {saved['id']} ({saved['name']}, {saved['factor_count']} factors)")


def ranking_delete(app: RunningApp, *, ranking_id: str) -> None:
    app.delete(f"/api/factors/rankings/{_seg(ranking_id)}", what="ranking system delete")
    app.done(f"deleted {ranking_id}")


def rank_test(
    app: RunningApp,
    *,
    factor: str,
    start: str,
    end: str,
    tickers: str | None,
    universe_id: str | None,
    interval: str,
    buckets: int,
    every_bars: int,
    benchmark: str,
    cash: float,
    currency: str | None,
    no_record: bool,
    json_path: str | None,
    compare_universe: str | None,
) -> None:
    """Queue the rank test in the running app, once per universe."""
    from stonks.cli import _parse_tickers

    if json_path is not None:
        app.refuse("--json is written by this shell only. Leave it out to queue the test there")
    body = _given(
        factor=factor,
        start=start,
        end=end,
        universe=_parse_tickers(tickers) or None,
        universe_id=universe_id,
        interval=interval,
        n_buckets=buckets,
        every_bars=every_bars,
        benchmark=benchmark,
        cash=cash,
        currency=currency,
        record=not no_record,
    )
    app.job("/api/factors/rank-tests", body, what="rank test")
    if compare_universe is not None:
        other = {k: v for k, v in body.items() if k != "universe"}
        app.job(
            "/api/factors/rank-tests", other | {"universe_id": compare_universe}, what="rank test"
        )


def factor_bench(
    app: RunningApp,
    *,
    factors: str,
    start: str,
    end: str,
    tickers: str | None,
    universe_id: str | None,
    interval: str,
    horizon: int,
    horizons: str,
    every_bars: int,
    q: float,
    no_record: bool,
    json_path: str | None,
) -> None:
    """Queue the factor bench in the running app."""
    from stonks.cli import _parse_tickers
    from stonks.cli_factors import _ints

    if json_path is not None:
        app.refuse("--json is written by this shell only. Leave it out to queue the bench there")
    body = _given(
        factors=factors,
        start=start,
        end=end,
        universe=_parse_tickers(tickers) or None,
        universe_id=universe_id,
        interval=interval,
        horizon=horizon,
        horizons=_ints(horizons, "--horizons"),
        every_bars=every_bars,
        q=q,
        record=not no_record,
    )
    app.job("/api/factors/bench", body, what="factor bench")


def ranking_model_save(app: RunningApp, *, name: str, recipe: Path) -> None:
    from stonks.cli_ranking_models import read_recipe

    body = {"name": name, "recipe": read_recipe(recipe)}
    saved = app.post("/api/factors/ranking-models", body, what="ranking model")
    app.done(f"saved {saved['id']} ({saved['name']}), {saved['untrained']} versions to train")


def ranking_model_train(app: RunningApp, *, model_id: str, through: str | None) -> None:
    path = f"/api/factors/ranking-models/{_seg(model_id)}/train"
    app.job(path, _given(through=through), what="training of the ranking model")


def ranking_model_delete(app: RunningApp, *, model_id: str) -> None:
    app.delete(f"/api/factors/ranking-models/{_seg(model_id)}", what="ranking model delete")
    app.done(f"deleted {model_id}")


def screener_delete(app: RunningApp, *, screen_id: str) -> None:
    app.delete(f"/api/screener/screens/{_seg(screen_id)}", what="screen delete")
    app.done(f"deleted {screen_id}")


def screener_universe(
    app: RunningApp,
    *,
    universe_id: str,
    spec: str | None,
    screen: str | None,
    mode: str,
    start: str | None,
    end: str | None,
    rebalance: str,
    name: str | None,
    refresh: bool,
) -> None:
    from stonks.cli_screener import _spec

    body = _given(
        universe_id=universe_id,
        spec=_spec(spec),
        screen_id=screen,
        mode=mode,
        start=start,
        end=end,
        rebalance=rebalance,
        name=name,
        refresh=refresh,
    )
    view = app.post("/api/screener/universes", body, what="universe from a screen")
    for warning in view.get("warnings") or []:
        app.say(f"warning: {warning}")
    job = view.get("refresh_job") or {}
    filling = f"; job {job['id']} fills its members" if job.get("id") else ""
    app.done(f"stored {mode} universe {universe_id}{filling}")


def screener_alerts_run(app: RunningApp, *, as_of: str | None) -> None:
    app.job("/api/screener/alerts/evaluate", _given(as_of=as_of or None), what="screen alerts")


def price_alerts_run(app: RunningApp, *, as_of: str | None) -> None:
    out = app.post("/api/price-alerts/evaluate", _given(as_of=as_of or None), what="price alerts")
    app.done(
        f"{out['rules']} rules, {out['checked']} checked, {out['fired']} fired, "
        f"{out['published']} sent"
    )


# ---- research --------------------------------------------------------------------------


def lab_verify(
    app: RunningApp,
    *,
    targets: list[str] | None,
    tolerance: float | None,
    alert: bool,
    as_json: bool,
    snapshot: bool = False,
    suite: bool = False,
) -> None:
    if as_json:
        app.refuse("it verifies as a job, which prints no result here: leave --json out")
    body = _given(
        targets=list(targets or []),
        tolerance=tolerance,
        alert=alert,
        on_snapshot=snapshot,
        suite=suite,
    )
    app.job("/api/lab/verify", body, what="lab verify")


def registry_retrain(
    app: RunningApp,
    *,
    strategy_ids: list[str] | None,
    as_of: str | None,
    force: bool,
    tickers: str | None,
) -> None:
    body = _given(
        strategy_ids=list(strategy_ids) if strategy_ids else None,
        as_of=as_of or None,
        force=force,
        tickers=split_csv(tickers) or None,
    )
    app.job("/api/model-versions/retrain", body, what="retrain")


# ---- orders and books -----------------------------------------------------------------


def _order_line(view: dict[str, Any]) -> str:
    line = f"{view['status']} {view['side']} {view['quantity']:g} {view['ticker']}"
    line += f" ({view['client_id']}) at ref {view['reference_price']:g}"
    if view.get("fill_price") is not None:
        line += f", filled at {view['fill_price']:g}"
    if view.get("reason"):
        line += f": {view['reason']}"
    if view.get("halt"):
        line += f"; halt in force: {view['halt']}"
    if view.get("duplicate"):
        line += "; this client id was placed before, nothing new was sent"
    return line


def orders_place(app: RunningApp, **options: Any) -> None:
    """The app applies every check of its own order route. A book that
    trades real money needs a fresh second factor there, which a token
    never carries, so such an order is refused and goes through the console."""
    from stonks.cli_orders import _request

    body = _request(**options).model_dump(mode="json", exclude_none=True)
    app.done(_order_line(app.post("/api/orders/manual", body, what="order")))


def orders_change(
    app: RunningApp,
    *,
    client_id: str,
    quantity: float | None,
    limit: float | None,
    reason: str,
    portfolio: str | None,
    allow_reduce: bool,
) -> None:
    body = _given(
        portfolio_id=portfolio,
        quantity=quantity,
        limit_price=limit,
        reason=reason,
        allow_reduce=allow_reduce,
    )
    view = app.post(f"/api/orders/{_seg(client_id)}/change", body, what="order change")
    app.done(_order_line(view))


def orders_cancel(app: RunningApp, *, client_id: str, reason: str, portfolio: str | None) -> None:
    body = _given(portfolio_id=portfolio, reason=reason)
    out = app.post(f"/api/orders/{_seg(client_id)}/cancel", body, what="cancel")
    word = "cancelled" if out["cancelled"] else "not cancelled"
    app.done(f"{word}: {out['client_id']} is {out['status']}")


def plan_confirm(
    app: RunningApp,
    *,
    portfolio: str,
    reason: str,
    strategy: str | None,
    targets: str | None,
    min_trade: float,
    short_rate: float | None,
    long_rate: float | None,
    yes: bool,
) -> None:
    from stonks.app.planner import RebalancePlanView
    from stonks.cli_common import confirm
    from stonks.cli_execution import _print_plan, _request

    fields = _request(portfolio, strategy, targets, min_trade, short_rate, long_rate)
    body = {k: v for k, v in fields.items() if v is not None}
    plan = RebalancePlanView.model_validate(app.post("/api/planner/plan", body, what="plan"))
    _print_plan(plan)
    trades = [line for line in plan.lines if line.side]
    if not trades:
        app.say("nothing to trade")
        return
    confirm(f"Write {counted(len(trades), 'ticket')} for approval?", yes=yes)
    done = app.post("/api/planner/confirm", {**body, "reason": reason}, what="plan")
    app.done(
        f"{counted(done['written'], 'ticket')} written (key {done['key']}): "
        "approve them with stonks tickets approve"
    )
    for tid in done["ticket_ids"]:
        app.say(f"  {tid}")


def cash_flows_record(
    app: RunningApp,
    *,
    kind: str,
    amount: float,
    currency: str | None,
    on: str | None,
    note: str | None,
    portfolio: str | None,
) -> None:
    from stonks.accounts import DEFAULT_PORTFOLIO_ID

    pid = portfolio or DEFAULT_PORTFOLIO_ID
    body = _given(
        kind=kind,
        amount=amount,
        currency=currency.upper() if currency else None,
        flow_date=on,
        note=note,
    )
    view = app.post(f"/api/portfolios/{_seg(pid)}/cash-flows", body, what=kind)
    app.done(
        f"recorded {view['kind']} of {view['amount']:,.2f} {view['currency']} "
        f"on {view['flow_date']} ({pid})"
    )


def plans_run(app: RunningApp) -> None:
    out = app.post("/api/plans/run", {}, what="plans run")
    app.done(
        f"plans {out['plans']}, worked {out['worked']}, skipped {out['skipped']}, "
        f"missed {out['missed']}, waiting {out['waiting']}, failed {out['failed']}"
    )


# ---- operations -----------------------------------------------------------------------


def health(app: RunningApp, *, tickers: str | None, notify: bool, as_json: bool) -> None:
    """The app's own health run. Exit code 1 when unhealthy, as here."""
    import typer

    if notify:
        app.refuse("it sends the health alerts after its own checks: leave --notify out")
    body = {"tickers": split_csv(tickers)} if tickers else {}
    report = app.post("/api/health/run", body, what="health check")
    if as_json:
        print_json(report)
        if not report["healthy"]:
            raise typer.Exit(code=1)
        return
    for check in report["checks"]:
        app.say(f"{'ok' if check['ok'] else 'FAIL'} {check['name']}: {check['detail']}")
    if not report["healthy"]:
        app.done("UNHEALTHY")
        raise typer.Exit(code=1)
    app.done("healthy")


def retention_run(app: RunningApp, *, dry_run: bool, reason: str | None = None) -> None:
    import typer

    body = {"dry_run": dry_run, "reason": reason or NO_REASON}
    view = app.post("/api/ops/retention", body, what="retention run")
    for rule in view["rules"]:
        counts = ", ".join(f"{k} {v}" for k, v in (rule.get("counts") or {}).items())
        app.say(f"{rule['rule']} {rule['status']} {counts}".rstrip())
    app.done("retention counted, nothing changed" if dry_run else "retention applied")
    if any(rule["status"] == "failed" for rule in view["rules"]):
        raise typer.Exit(1)


def source_move(
    app: RunningApp, *, ticker: str, to_source: str, from_source: str, reason: str
) -> None:
    body = {"ticker": ticker, "to_source": to_source, "from_source": from_source, "reason": reason}
    view = app.post("/api/source-moves", body, what="source move")
    app.done(f"{ticker} to {to_source}: {view['status']}. {view['detail']}")


def quarantine_release(app: RunningApp, *, bar_id: int, reason: str) -> None:
    path = f"/api/data/quarantine/{bar_id}/release"
    view = app.post(path, {"reason": reason.strip()}, what="release")
    app.done(f"released {view['ticker']} {view['timestamp']} ({view['interval']})")


# ---- paper futures ---------------------------------------------------------------------


def futures_import_contracts(app: RunningApp, *, file: Path) -> None:
    from stonks.cli_futures import read_rows

    out = app.post("/api/futures/contracts", {"contracts": read_rows(file)}, what="contracts")
    app.done(f"stored contracts: {out['stored']}")


def futures_import_prices(app: RunningApp, *, file: Path) -> None:
    from stonks.cli_futures import read_rows

    out = app.post("/api/futures/prices", {"prices": read_rows(file)}, what="prices")
    app.done(f"stored prices: {out['stored']}")


def futures_hold(app: RunningApp, *, symbol: str, weight: float, portfolio: str) -> None:
    path = f"/api/futures/books/{_seg(portfolio)}/position"
    view = app.put(path, {"symbol": symbol, "weight": weight}, what="futures position")
    held = ", ".join(f"{p['quantity']} {p['symbol']}" for p in view["positions"]) or "nothing"
    app.done(f"{portfolio} holds {held}")


def futures_run(app: RunningApp, *, as_of: str | None) -> None:
    out = app.post("/api/futures/run", _given(as_of=as_of), what="futures run")
    app.done(
        f"{out['as_of']}: books {out['books']}, rolled {out['rolled']}, "
        f"closed {out['closed']}, failed {out['failed'] + out['broken']}"
    )
