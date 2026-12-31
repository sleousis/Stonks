"""``stonks plans``: a person's regular investing plans (Gap 2 of
docs/requirements/lead.md), with the same actions as the API and MCP.

Mounted by :mod:`stonks.cli`. Plans belong to a person, so every command
but ``run`` names one with ``--user``. The shell has no second factor: a
change that puts more real money at stake is saved as a draft, which the
person applies in the web app (REQ-LEAD-EASE-3)."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import typer
from rich.table import Table

from stonks import cli_app_writes as app_writes
from stonks import cli_common
from stonks.cli_common import (
    JSON_FLAG,
    call,
    confirm,
    console,
    parse_day,
    person_principal,
    print_json,
)
from stonks.cli_forward import through_app

app = typer.Typer(help="Regular investing plans of a person", no_args_is_help=True)

_USER = typer.Option(..., "--user", help="the person (email or id)")
_PLAN = typer.Argument(..., help="a plan id from `stonks plans list`")
_MIX = typer.Option(None, "--mix", help="shares in percent, like VWCE.XETRA=80,EUNA.XETRA=20")
_CADENCE = "weekly | monthly | quarterly"
_ACTS = "remind (a list, you buy) | ask (waits for your yes) | auto (does it by itself)"

_WHO_BUYS = {"remind": "reminds you", "ask": "asks you first", "auto": "automatic"}


def _service() -> tuple[Any, Any]:
    from stonks.app.plans import PlanService

    return cli_common.service(PlanService.standalone)


def parse_mix(text: str) -> dict[str, float]:
    """``AAA.US=60,BBB.US=40`` as fractions."""
    out: dict[str, float] = {}
    for part in (p.strip() for p in text.split(",") if p.strip()):
        ticker, sep, share = part.partition("=")
        try:
            weight = float(share.rstrip("% ")) / 100
        except ValueError:
            sep = ""
            weight = 0.0
        if not sep or not ticker.strip():
            raise typer.BadParameter(f"write TICKER=percent, not {part!r}", param_hint="--mix")
        out[ticker.strip().upper()] = weight
    return out


def _target(mix: str | None, strategy: str | None) -> dict[str, Any] | None:
    if mix and strategy:
        raise typer.BadParameter("give --mix or --strategy, not both")
    if mix:
        return {"kind": "mix", "weights": parse_mix(mix)}
    return {"kind": "strategy", "strategy_id": strategy} if strategy else None


def _say(text: str) -> None:
    console.print(text, markup=False, highlight=False)


def _aims(terms: Any) -> str:
    if terms.target.kind == "strategy":
        return f"strategy {terms.target.strategy_id}"
    return ", ".join(f"{t} {w:.0%}" for t, w in terms.target.weights.items())


def _headline(plan: Any) -> str:
    t = plan.terms
    money = "paper money" if plan.money == "paper" else "your own money"
    return (
        f"{plan.id} {t.name or ''}".rstrip()
        + f": {t.amount:,.2f} {t.currency} {t.cadence} into {_aims(t)}"
        + f" ({plan.status}, {_WHO_BUYS[t.acts]}, {money})"
    )


def _show(plan: Any) -> None:
    _say(_headline(plan))
    nxt = plan.next
    if nxt is not None:
        skipped = ", skipped by you" if nxt.skipped else ""
        _say(f"next date {nxt.due_date}, worked {nxt.trade_date}{skipped}")
        for ln in nxt.lines:
            what = f"{ln.shares:g} shares at {ln.price:,.2f}" if ln.shares else ln.reason or "-"
            _say(f"  {ln.ticker}: {what}")
    _say(f"carried to the next date: {plan.carried:,.2f} {plan.terms.currency}")
    for stop in plan.stops:
        _say(f"not bought: {stop.ticker}, {stop.reason}")
    for reason in plan.halts:
        _say(f"halted: {reason}")
    if plan.drift is not None and plan.drift.suggest:
        _say(
            f"the mix is off by {plan.drift.largest:.1%}, over your band of"
            f" {plan.drift.band:.1%}: see `stonks plans rebalance {plan.id}`"
        )
    for d in plan.drafts:
        _say(f"waits for you in the web app: {d.action} ({d.id}, by {d.created_by})")


@app.command("list")
def list_plans(user: str = _USER, as_json: bool = JSON_FLAG) -> None:
    """A person's plans, the ended ones last."""
    context, service = _service()
    found = call(lambda: service.list(person_principal(context, user)))
    if as_json:
        print_json(found)
        return
    if not found:
        _say("no plans")
    for plan in found:
        _say(_headline(plan))


@app.command("show")
def show(plan_id: str = _PLAN, user: str = _USER, as_json: bool = JSON_FLAG) -> None:
    """One plan: its next date, what it carries and what waits for the person."""
    context, service = _service()
    plan = call(lambda: service.get(person_principal(context, user), plan_id))
    print_json(plan) if as_json else _show(plan)


@app.command("dates")
def dates(plan_id: str = _PLAN, user: str = _USER, as_json: bool = JSON_FLAG) -> None:
    """Every past due date, newest first, with what it did and why."""
    context, service = _service()
    found = call(lambda: service.dates(person_principal(context, user), plan_id))
    if as_json:
        print_json(found)
        return
    table = Table(title=f"dates of {plan_id}")
    for col in ("due", "state", "money", "carried on", "bought", "reason"):
        table.add_column(col)
    for d in found:
        shares = [
            (ln.ticker, ln.filled_shares or ln.entered_shares or 0.0)
            for ln in d.lines
            if ln.filled_shares or ln.entered_shares
        ]
        table.add_row(
            d.due_date.isoformat(),
            d.state,
            f"{d.amount:,.2f}",
            f"{d.carried_out:,.2f}" if d.carried_out is not None else "-",
            ", ".join(f"{t} {q:g}" for t, q in shares) or "-",
            d.reason or "",
        )
    console.print(table)


@app.command("create")
def create(
    portfolio: str = typer.Option(..., "--portfolio", help="one of the person's portfolios"),
    amount: float = typer.Option(..., "--amount", help="the money of each date"),
    currency: str = typer.Option("EUR", "--currency"),
    cadence: str = typer.Option("monthly", "--cadence", help=_CADENCE),
    first: str = typer.Option(..., "--first", help="the first date, YYYY-MM-DD"),
    mix: str | None = _MIX,
    strategy: str | None = typer.Option(None, "--strategy", help="or a followed strategy"),
    acts: str = typer.Option("remind", "--acts", help=_ACTS),
    name: str | None = typer.Option(None, "--name"),
    band: float | None = typer.Option(
        None, "--band", help="drift in percentage points before a rebalance is suggested (5)"
    ),
    preview: bool = typer.Option(False, "--preview", help="show what it would do, save nothing"),
    user: str = _USER,
) -> None:
    """Start a plan, as reminders or on paper. Real orders come later, from
    the plan's page in the web app."""
    from stonks.app.plan_views import PlanCreate, PlanPreviewAsk

    target = _target(mix, strategy)
    if target is None:
        raise typer.BadParameter("give --mix or --strategy")
    body = call(
        lambda: PlanCreate.model_validate(
            {
                "portfolio_id": portfolio,
                "amount": amount,
                "currency": currency.upper(),
                "cadence": cadence,
                "first_date": parse_day(first, "--first"),
                "target": target,
                "acts": acts,
                "name": name,
                **({"drift_band": band / 100} if band is not None else {}),
            }
        )
    )
    context, service = _service()
    who = person_principal(context, user)
    if preview:
        _preview(
            call(lambda: service.preview(who, PlanPreviewAsk(**body.model_dump()))), body.currency
        )
        return
    _show(call(lambda: service.create(who, body)))


def _preview(view: Any, currency: str) -> None:
    if view.next is not None:
        _say(f"first date {view.next.due_date}, worked {view.next.trade_date}")
        for ln in view.next.lines:
            what = f"{ln.shares:g} shares, {ln.money:,.2f} {currency}"
            _say(f"  {ln.ticker}: {what if ln.shares else ln.reason or '-'}")
    for s in view.saving:
        wait = "decades" if s.far else f"about {s.months} months"
        _say(f"one share of {s.ticker} costs {s.price:,.2f}: {wait} of saving")
    for cut in view.limits:
        _say(f"a limit would cut {cut.ticker}: {cut.reason}")
    for b in view.buyable.names if view.buyable is not None else []:
        _say(f"you may not buy {b.ticker} with real money: {b.reason}")
    for problem in view.problems:
        _say(f"cannot be saved: {problem}")


@app.command("change")
def change(
    plan_id: str = _PLAN,
    amount: float | None = typer.Option(None, "--amount"),
    cadence: str | None = typer.Option(None, "--cadence", help=_CADENCE),
    first: str | None = typer.Option(None, "--first", help="the next first date, YYYY-MM-DD"),
    mix: str | None = _MIX,
    strategy: str | None = typer.Option(None, "--strategy"),
    acts: str | None = typer.Option(None, "--acts", help=_ACTS),
    name: str | None = typer.Option(None, "--name"),
    band: float | None = typer.Option(None, "--band", help="in percentage points"),
    user: str = _USER,
) -> None:
    """New terms from the next date. What you leave out stays."""
    from stonks.app.plan_views import PlanDraftCreate
    from stonks.plans.terms import PlanTerms

    given = {
        "amount": amount,
        "cadence": cadence,
        "first_date": parse_day(first, "--first") if first else None,
        "target": _target(mix, strategy),
        "acts": acts,
        "name": name,
        "drift_band": band / 100 if band is not None else None,
    }
    given = {k: v for k, v in given.items() if v is not None}
    if not given:
        raise typer.BadParameter("say what should change")
    context, service = _service()
    who = person_principal(context, user)
    now = call(lambda: service.get(who, plan_id)).terms.model_dump()
    merged = {**now, **given}
    if merged["acts"] == "remind":
        merged["book"] = "paper"  # a reminder sends no orders
    terms = call(lambda: PlanTerms.model_validate(merged))
    _or_draft(
        service,
        who,
        plan_id,
        lambda: service.change(who, plan_id, terms),
        PlanDraftCreate(action="change", terms=terms),
    )


def _or_draft(service: Any, who: Any, plan_id: str, act: Callable[[], Any], draft: Any) -> None:
    """Make the change, or leave a draft of it when it asks for a second
    factor, which only the web app can take."""
    from stonks.auth.errors import StepUpRequired

    def run() -> Any:
        try:
            return act()
        except StepUpRequired:
            return None

    plan = call(run)
    if plan is not None:
        _show(plan)
        return
    made = call(lambda: service.draft(who, plan_id, draft))
    _say(
        "this puts more real money at stake, so it needs your second factor. Nothing changed:"
        f" the change waits on the plan's page in the web app ({made.id})"
    )


def _act(plan_id: str, action: Any, user: str) -> None:
    from stonks.app.plan_views import PlanDraftCreate

    context, service = _service()
    who = person_principal(context, user)
    _or_draft(
        service,
        who,
        plan_id,
        lambda: service.act(who, plan_id, action),
        PlanDraftCreate(action=action),
    )


@app.command("pause")
def pause(plan_id: str = _PLAN, user: str = _USER) -> None:
    """Stop buying until you resume. Dates that pass are skipped."""
    _act(plan_id, "pause", user)


@app.command("resume")
def resume(plan_id: str = _PLAN, user: str = _USER) -> None:
    """Carry on from the next date."""
    _act(plan_id, "resume", user)


@app.command("skip")
def skip(plan_id: str = _PLAN, user: str = _USER) -> None:
    """Leave out only the next date."""
    _act(plan_id, "skip", user)


@app.command("end")
def end(
    plan_id: str = _PLAN,
    yes: bool = typer.Option(False, "--yes", help="do not ask"),
    user: str = _USER,
) -> None:
    """End a plan for good. What it bought stays yours."""
    confirm(f"end {plan_id} for good?", yes=yes)
    _act(plan_id, "end", user)


@app.command("rebalance")
def rebalance(plan_id: str = _PLAN, user: str = _USER, as_json: bool = JSON_FLAG) -> None:
    """The trades that bring the plan back to its mix, with their cost and
    tax. Nothing is ordered."""
    context, service = _service()
    view = call(lambda: service.rebalance(person_principal(context, user), plan_id))
    if as_json:
        print_json(view)
        return
    _say(f"the mix is off by {view.drift.largest:.1%}, your band is {view.drift.band:.1%}")
    for ln in view.trades.lines:
        if ln.quantity:
            _say(f"  {ln.side} {ln.quantity:g} {ln.ticker}")
    _say(f"cost about {view.trades.total_cost:,.2f}")
    if view.trades.tax_total is not None:
        _say(f"tax about {view.trades.tax_total:,.2f}")
    if not view.tax_known:
        _say("tax is not known: you bought these shares at your own broker")


def _outcomes(rows: Iterable[tuple[str, Any]]) -> None:
    """Where the same money ended, one row for each way."""
    table = Table()
    for col in ("", "put in", "worth", "return on money", "worst fall"):
        table.add_column(col)
    for name, o in rows:
        if o is None:
            continue
        yearly = " a year" if o.return_is_yearly else ""
        table.add_row(
            name,
            f"{o.deposited:,.2f}",
            f"{o.value:,.2f}",
            f"{o.money_return:.1%}{yearly}" if o.money_return is not None else "-",
            f"{o.worst_fall:.1%}" if o.worst_fall is not None else "-",
        )
    console.print(table)


def _strategy_replay(
    context: Any,
    service: Any,
    person: Any,
    plan_id: str,
    start: str | None,
    end_day: str | None,
    benchmark: str | None,
    as_json: bool,
) -> None:
    """A plan on a followed strategy: a backtest of it with the plan's
    deposits, counted like any other test of the strategy."""
    from stonks.app.plan_strategy_replay import replay_now

    request = call(
        lambda: service.strategy_replay(
            person,
            plan_id,
            start=parse_day(start, "--start") if start else None,
            end=parse_day(end_day, "--end") if end_day else None,
            benchmark=benchmark,
        )
    )
    result = call(lambda: replay_now(context, request, owner_id=person.user_id))
    if as_json:
        print_json(result)
        return
    money = result.money
    if money is None:
        _say("the strategy had no prices to trade on in this range")
        return
    _say(f"{money.deposits} dates from {result.start} to {result.end}")
    names = ("this plan", "kept in cash", result.benchmark.name if result.benchmark else "")
    _outcomes(zip(names, (money.strategy, money.cash, money.benchmark), strict=True))
    if result.checks is not None:
        _say(f"Checks of this strategy so far: {result.checks.n_checks}")


@app.command("replay")
def replay(
    plan_id: str = _PLAN,
    start: str | None = typer.Option(None, "--start", help="YYYY-MM-DD, default 5 years ago"),
    end_day: str | None = typer.Option(None, "--end", help="YYYY-MM-DD, default today"),
    benchmark: str | None = typer.Option(None, "--benchmark", help="one ticker to compare with"),
    user: str = _USER,
    as_json: bool = JSON_FLAG,
) -> None:
    """The plan's own terms over past prices, beside cash and a benchmark."""
    context, service = _service()
    person = person_principal(context, user)
    if call(lambda: service.get(person, plan_id)).terms.target.kind == "strategy":
        _strategy_replay(context, service, person, plan_id, start, end_day, benchmark, as_json)
        return
    view = call(
        lambda: service.replay(
            person_principal(context, user),
            plan_id,
            start=parse_day(start, "--start") if start else None,
            end=parse_day(end_day, "--end") if end_day else None,
            benchmark=benchmark,
        )
    )
    if as_json:
        print_json(view)
        return
    _say(f"{view.dates} dates from {view.start} to {view.end}")
    _outcomes((o.name, o) for o in (view.plan, view.cash, view.benchmark) if o is not None)
    if (months := view.start_months) is not None:
        yearly = " a year" if months.return_is_yearly else ""
        _say(
            f"started in {months.tried} different months, {months.dates} dates each:"
            f" worst {months.worst.month} ({months.worst.money_return:.1%}{yearly}),"
            f" best {months.best.month} ({months.best.money_return:.1%}{yearly})"
        )
        _say(
            f"all the money at once ended higher in {months.lump_sum_better}"
            f" of {months.tried} months"
        )
        _say(months.note)
    for note in view.notes:
        _say(note)


@app.command("run")
@through_app(app_writes.plans_run)
def run() -> None:
    """Work every due date now, for everyone (the scheduler's `plans` job)."""
    context, service = _service()
    with context.lake():
        pass  # held by the app: it works the dates itself
    out = call(service.run)
    _say(
        f"plans {out.plans}, worked {out.worked}, skipped {out.skipped},"
        f" missed {out.missed}, waiting {out.waiting}, failed {out.failed}"
    )
    if out.failed:
        raise typer.Exit(code=cli_common.ExitCode.FAILED)
