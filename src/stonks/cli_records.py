"""``stonks record``: declare a portfolio's record, seal it and verify it
(REQ-LEAD-SEAL-1 to -5, -8). Mounted by :mod:`stonks.cli`.

The trading run seals every declared record itself after each session.
``seal`` catches up by hand, ``correct`` seals a correction with a written
reason, and ``verify`` works out every sealed entry again from the ledger.
``timestamps`` turns outside timestamps on or off and shows them, ``stamp``
sends the due ones now. Exit code 1 when ``verify`` finds a problem."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

import typer
from rich.table import Table

from stonks import cli_common
from stonks.cli_common import JSON_FLAG, console, print_json
from stonks.core.clock import SYSTEM_CLOCK, today

app = typer.Typer(help="Declared and sealed records of a portfolio", no_args_is_help=True)


@contextmanager
def _state() -> Iterator[Any]:
    context = cli_common.shell_context()
    with context.state() as state:
        yield state


def _timestamp_settings() -> Any:
    """``[records.timestamps]`` of the shell's settings."""
    return cli_common.shell_context(migrate_state=False).settings.records.timestamps


def _day(text: str | None) -> date:
    try:
        return date.fromisoformat(text) if text else today(SYSTEM_CLOCK)
    except ValueError:
        raise typer.BadParameter(f"{text!r} is not a date (YYYY-MM-DD)") from None


def _versions(pairs: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in pairs:
        strategy, sep, version = pair.partition("=")
        if not sep or not strategy.strip() or not version.strip():
            raise typer.BadParameter(f"{pair!r}: write STRATEGY=VERSION")
        out[strategy.strip()] = version.strip()
    return out


@app.command("declare")
def declare(
    portfolio: str = typer.Option(..., "--portfolio", help="the portfolio the record follows"),
    name: str = typer.Option(..., "--name", help="a short name for the record"),
    benchmark: str = typer.Option(..., "--benchmark", help="the comparison index, e.g. SPY.US"),
    start: str = typer.Option(..., "--start", help="first session, after today (YYYY-MM-DD)"),
    version: list[str] = typer.Option(  # noqa: B008
        ..., "--version", help="STRATEGY=VERSION, once per strategy"
    ),
    rules: str = typer.Option("{}", "--rules", help="the declared rules as JSON"),
) -> None:
    """Declare a record before its first session."""
    from stonks.records import declare_record

    try:
        parsed = json.loads(rules)
    except ValueError:
        raise typer.BadParameter("--rules must be JSON") from None
    if not isinstance(parsed, dict):
        raise typer.BadParameter("--rules must be a JSON object")
    with _state() as state:
        record = cli_common.call(
            lambda: declare_record(
                state,
                portfolio_id=portfolio,
                name=name,
                benchmark=benchmark,
                start_date=_day(start),
                versions=_versions(version),
                rules=parsed,
                actor=cli_common.shell_actor_name(),
            )
        )
    console.print(f"declared {record.id}: {record.name}, first session {record.start_date}")


@app.command("list")
def list_cmd(
    portfolio: str | None = typer.Option(None, "--portfolio"), as_json: bool = JSON_FLAG
) -> None:
    """The declared records."""
    from stonks.records import list_entries, list_records

    with _state() as state:
        rows = [
            {
                "id": r.id,
                "portfolio_id": r.portfolio_id,
                "name": r.name,
                "benchmark": r.benchmark,
                "start_date": r.start_date.isoformat(),
                "sessions": sum(1 for e in list_entries(state, r.id) if e.kind == "session"),
            }
            for r in list_records(state, portfolio)
        ]
    if as_json:
        print_json(rows)
        return
    table = Table("record", "portfolio", "name", "benchmark", "start", "sessions")
    for row in rows:
        table.add_row(*(str(v) for v in row.values()))
    console.print(table)


@app.command("show")
def show(
    record_id: str = typer.Argument(..., help="the record id"),
    public: bool = typer.Option(False, "--public", help="print the public layer as JSON lines"),
    as_json: bool = JSON_FLAG,
) -> None:
    """Every sealed entry of a record and each ended month against the
    broker's statement (REQ-LEAD-SEAL-7), or its public layer."""
    from stonks.production.live.broker_month import month_label, month_marks
    from stonks.records import get_record, list_entries

    with _state() as state:
        record = cli_common.call(lambda: get_record(state, record_id))
        entries = cli_common.call(lambda: list_entries(state, record_id))
        first = f"{record.start_date:%Y-%m}"
        marks = [m for m in month_marks(state, record.portfolio_id) if m.month >= first]
    if public:
        for e in entries:
            typer.echo(json.dumps({**e.public, "public_hash": e.public_hash}, sort_keys=True))
        return
    # never the whole private layer: it holds the secret salt
    rows = [
        {
            "seq": e.seq,
            "kind": e.kind,
            "session": e.session,
            "return_pct": e.public.get("return_pct", e.public.get("return_pct_new")),
            "stage": e.public.get("stage"),
            "reason": e.private.get("reason"),
        }
        for e in entries
    ]
    if as_json:
        print_json(rows)
        return
    table = Table("seq", "kind", "session", "return %", "stage", "reason")
    for row in rows:
        pct = row["return_pct"]
        table.add_row(
            str(row["seq"]),
            row["kind"],
            row["session"],
            "-" if pct is None else f"{pct:+.4f}",
            str(row["stage"] or "-"),
            str(row["reason"] or ""),
        )
    console.print(table)
    for m in reversed(marks):
        console.print(f"{m.month}: {month_label(m)}")


@app.command("seal")
def seal(
    record_id: str = typer.Argument(..., help="the record id"),
    through: str | None = typer.Option(None, "--through", help="last session (default today)"),
) -> None:
    """Seal every new session and every correction now."""
    from stonks.records import seal_due

    with _state() as state:
        entries = cli_common.call(lambda: seal_due(state, record_id, _day(through)))
    for e in entries:
        console.print(f"sealed {e.kind} {e.session} as entry {e.seq}")
    if not entries:
        console.print("nothing new to seal")


@app.command("correct")
def correct(
    record_id: str = typer.Argument(..., help="the record id"),
    session: str = typer.Option(..., "--session", help="the sealed session (YYYY-MM-DD)"),
    reason: str = typer.Option(..., "--reason", help="why the figures changed"),
) -> None:
    """Seal a correction of a session whose ledger changed, with a reason."""
    from stonks.records import add_correction

    with _state() as state:
        entry = cli_common.call(
            lambda: add_correction(state, record_id, _day(session), reason=reason)
        )
    if entry is None:
        console.print(f"the ledger of {session} matches the seal: nothing to correct")
    else:
        console.print(f"sealed correction of {session} as entry {entry.seq}")


@app.command("verify")
def verify(
    record_id: str = typer.Argument(..., help="the record id"),
    as_json: bool = typer.Option(False, "--json", help="print the result as JSON"),
) -> None:
    """Work out every sealed entry again from the ledger."""
    from stonks.records import verify_record

    with _state() as state:
        result = cli_common.call(lambda: verify_record(state, record_id))
    if as_json:
        typer.echo(json.dumps(result.as_dict(), sort_keys=True))
    elif result.ok:
        console.print(
            f"{record_id}: all {result.entries} entries check out ({result.sessions} sessions)"
        )
    else:
        first = result.first
        assert first is not None
        console.print(
            f"{record_id}: the first session that differs is {first.session} ({first.kind}):"
            f" {first.detail}",
            markup=False,
        )
        for p in result.problems:
            console.print(f"  {p.session} {p.kind}: {p.detail}", markup=False)
    if not result.ok:
        raise typer.Exit(code=1)


@app.command("timestamps")
def timestamps(
    record_id: str = typer.Argument(..., help="the record id"),
    on: bool | None = typer.Option(
        None, "--on/--off", help="turn outside timestamps on or off (omit to show where they stand)"
    ),
    as_json: bool = typer.Option(False, "--json", help="print the status as JSON"),
) -> None:
    """Outside timestamps of a record: only the hash of its newest public
    entry is sent, by the hourly record_timestamps job."""
    from stonks.records.timestamps import set_outside_timestamps, timestamp_status

    settings = _timestamp_settings()
    with _state() as state:
        if on is not None:
            cli_common.call(
                lambda: set_outside_timestamps(
                    state, record_id, on=on, actor=cli_common.shell_actor_name()
                )
            )
        status = cli_common.call(lambda: timestamp_status(state, record_id, settings=settings))
    if as_json:
        typer.echo(json.dumps(status, sort_keys=True))
        return
    if not status["on"]:
        console.print(f"{record_id}: outside timestamps are off")
        return
    stamped = status["stamped_seq"]
    console.print(
        f"{record_id}: outside timestamps are on ({settings.service}),"
        f" newest entry {status['newest_seq']},"
        f" newest stamped {'none yet' if stamped is None else stamped}"
    )
    if status["last_error"]:
        console.print(
            f"  last try {status['last_try_at']} failed: {status['last_error']}",
            markup=False,
        )
    if status["overdue"]:
        console.print(f"  the newest entry has had no stamp for over {settings.due_hours} hours")


@app.command("stamp")
def stamp() -> None:
    """Send the due outside timestamps now (what the hourly job does)."""
    from stonks.records.timestamps import run_record_timestamps

    settings = _timestamp_settings()
    with _state() as state:
        out = cli_common.call(lambda: run_record_timestamps(state, settings))
    if out.get("skipped"):
        console.print(out["reason"])
        return
    console.print(f"stamped {out['stamped']}, failed {len(out['failed'])}")
    for record_id in out["failed"]:
        console.print(f"  {record_id}: see `stonks record timestamps {record_id}`", markup=False)
