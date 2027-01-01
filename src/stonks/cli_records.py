"""``stonks record``: declare a portfolio's record, seal it and verify it
(REQ-LEAD-SEAL-1 to -5, -8). Mounted by :mod:`stonks.cli`.

The trading run seals every declared record itself after each session.
``seal`` catches up by hand, ``correct`` seals a correction with a written
reason, and ``verify`` works out every sealed entry again from the ledger.
``timestamps`` turns outside timestamps on or off and shows them, ``stamp``
sends the due ones now. ``progress`` and ``reports`` show how far a record
is and what its fixed reports say. Exit code 1 when ``verify`` finds a
problem.

``preview`` writes the files a public record would have into a folder on
this PC. ``publishing`` holds the install's gate: the legal check, the data
vendor's agreement and the switch (REQ-LEAD-PUB-10). No command here
publishes a record: only its owner can, in the console."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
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
    stop_at_drop: float | None = typer.Option(
        None,
        "--stop-at-drop",
        help="the quit rule: the fall from a peak at which you stop, e.g. 0.2 (default: from"
        " the strategies' tests)",
    ),
) -> None:
    """Declare a record before its first session. Its reports after 20, 60,
    120 and 252 sessions, its quit rule and what its tests expect are fixed
    now and sealed with it."""
    from stonks.records import declare_record

    try:
        parsed = json.loads(rules)
    except ValueError:
        raise typer.BadParameter("--rules must be JSON") from None
    if not isinstance(parsed, dict):
        raise typer.BadParameter("--rules must be a JSON object")
    if stop_at_drop is not None:
        parsed["quit_rule"] = {"stop_at_drop": stop_at_drop}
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
    drop = record.rules["quit_rule"]["stop_at_drop"]
    console.print(
        "no quit rule: no test gives a drop. Declare again with --stop-at-drop to have one"
        if drop is None
        else f"quit rule: stop at a fall of {drop:.1%} from a peak"
    )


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
            "rebuilt_on": e.private.get("rebuilt_on"),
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
            str(row["reason"] or "")
            or (f"Rebuilt on {row['rebuilt_on']}" if row["rebuilt_on"] else ""),
        )
    console.print(table)
    for m in reversed(marks):
        console.print(f"{m.month}: {month_label(m)}")
    for e in entries:
        if missing := e.private.get("missing_before"):
            console.print(f"no entry for {', '.join(missing)}, before {e.session}", markup=False)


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


def _pct(value: float | None, *, signed: bool = True) -> str:
    return "-" if value is None else f"{value:{'+' if signed else ''}.2%}"


@app.command("progress")
def progress(
    record_id: str = typer.Argument(..., help="the record id"),
    as_json: bool = typer.Option(False, "--json", help="print the progress as JSON"),
) -> None:
    """How far a record is from a full year of real-money sessions
    (REQ-LEAD-PROOF-1)."""
    from dataclasses import asdict

    from stonks.records import get_record
    from stonks.records.progress import market_days, record_progress

    def read(state: Any) -> Any:
        record = get_record(state, record_id)
        return record_progress(state, record, session_days=market_days(record.benchmark))

    with _state() as state:
        p = cli_common.call(lambda: read(state))
    if as_json:
        typer.echo(json.dumps({**asdict(p), "full": p.full}, sort_keys=True))
        return
    console.print(f"{record_id}: {'a full record' if p.full else 'not a full record yet'}")
    console.print(f"  sessions   {p.sessions} of {p.sessions_needed}, {len(p.gaps)} gaps")
    for session, on in p.rebuilt:
        console.print(f"  {session}  Rebuilt on {on} after a restore")
    share = "-" if p.reconciled_pct is None else f"{p.reconciled_pct:.1f}%"
    console.print(f"  reconciled {share} of the sessions, {p.reconciled_needed_pct:.0f}% needed")
    console.print(f"  months     {len(p.months_checked)} of {len(p.months)} checked")


@app.command("reports")
def reports(
    record_id: str = typer.Argument(..., help="the record id"),
    as_json: bool = JSON_FLAG,
) -> None:
    """The reports written after 20, 60, 120 and 252 sessions."""
    from stonks.records import get_record
    from stonks.records.reports import record_reports

    with _state() as state:
        record = cli_common.call(lambda: get_record(state, record_id))
        written = record_reports(state, record.id)
    if as_json:
        print_json(written)
        return
    due = record.rules.get("reports_after_sessions") or []
    if not written:
        console.print(f"no report yet: due after {', '.join(str(n) for n in due)} sessions")
        return
    table = Table("after", "through", "says", "result", "test range", "worst drop", "why")
    for r in written:
        table.add_row(
            str(r.after_sessions),
            r.session,
            r.decision,
            _pct(r.result),
            f"{_pct(r.expected_low)} to {_pct(r.expected_high)}",
            _pct(r.worst_drop, signed=False),
            r.reason,
        )
    console.print(table)


@app.command("preview")
def preview(
    record_id: str = typer.Argument(..., help="the record id"),
    label: str = typer.Option(..., "--label", help="the public label"),
    out: Path = typer.Option(..., "--out", help="an empty folder on this PC"),  # noqa: B008
) -> None:
    """Write the files a public record would have into a folder here, to
    read them. It publishes nothing."""
    from stonks.records.publish import preview_files

    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise typer.BadParameter(f"{out} is not an empty folder")
    settings = cli_common.shell_context(migrate_state=False).settings.records.publish
    with _state() as state:
        files = cli_common.call(lambda: preview_files(state, record_id, label, settings))
    out.mkdir(parents=True, exist_ok=True)
    for f in files.files:
        (out / f.name).parent.mkdir(exist_ok=True)
        (out / f.name).write_bytes(f.content)
        console.print(f"  {f.name}  {len(f.content):,} bytes  {f.sha256}", markup=False)
    console.print(f"wrote {len(files.files)} files to {out}. Nothing was published", markup=False)


publishing = typer.Typer(
    help="May this install publish records at all (the legal check, the data vendor, the switch)",
    no_args_is_help=True,
)
app.add_typer(publishing, name="publishing")


@publishing.command("show")
def publishing_show(as_json: bool = JSON_FLAG) -> None:
    """The switch, what still keeps it off, and the recorded checks."""
    from stonks.records.publish import latest_check, publishing_open, switch_blockers, switch_on

    settings = cli_common.shell_context(migrate_state=False).settings.records.publish
    with _state() as state:
        opened, on = publishing_open(state, settings), switch_on(state)
        blockers = switch_blockers(state, settings)
        checks = {k: latest_check(state, k) for k in ("legal_check", "data_agreement")}
    if as_json:
        waits = [b.text for b in blockers]
        print_json({"open": opened, "switch_on": on, "waits_for": waits, **checks})
        return
    console.print(f"publishing is {'open' if opened else 'off'} (switch {'on' if on else 'off'})")
    for b in blockers:
        console.print(f"  waits: {b.text}", markup=False)
    for kind, title in (("legal_check", "legal check"), ("data_agreement", "data agreement")):
        c = checks[kind]
        text = (
            "none"
            if c is None
            else f"{c.done_on}, {'passed' if c.passed else 'not passed'}: {c.note}"
        )
        console.print(f"  {title}: {text}", markup=False)


def _check(kind: Any, done_on: str, passed: bool, note: str) -> None:
    from stonks.records.publish import record_check

    with _state() as state:
        cli_common.call(
            lambda: record_check(
                state,
                kind,
                done_on=_day(done_on),
                passed=passed,
                note=note,
                actor=cli_common.shell_actor_name(),
            )
        )
    console.print("recorded")


@publishing.command("legal-check")
def legal_check(
    done_on: str = typer.Option(..., "--date", help="the day of the check (YYYY-MM-DD)"),
    passed: bool = typer.Option(..., "--passed/--not-passed", help="its outcome"),
    note: str = typer.Option(..., "--note", help="who gave the answer and where it is kept"),
) -> None:
    """Record the date and outcome of a legal check on public results."""
    _check("legal_check", done_on, passed, note)


@publishing.command("data-agreement")
def data_agreement(
    done_on: str = typer.Option(..., "--date", help="the day of the answer (YYYY-MM-DD)"),
    agreed: bool = typer.Option(..., "--agreed/--not-agreed", help="the vendor's answer"),
    note: str = typer.Option(..., "--note", help="what they wrote and where it is kept"),
) -> None:
    """Record the data vendor's written answer on showing index data."""
    _check("data_agreement", done_on, agreed, note)


@publishing.command("switch")
def publishing_switch(
    on: bool = typer.Option(..., "--on/--off", help="turn the install's publish switch"),
) -> None:
    """Turn the publish switch. On is refused while anything is missing."""
    from stonks.records.publish import set_publish_switch

    settings = cli_common.shell_context(migrate_state=False).settings.records.publish
    with _state() as state:
        cli_common.call(
            lambda: set_publish_switch(
                state, on=on, actor=cli_common.shell_actor_name(), settings=settings
            )
        )
    console.print(f"the publish switch is {'on' if on else 'off'}")
