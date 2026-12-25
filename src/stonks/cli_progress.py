"""Signs of life for a long shell command (REQ-API-CLI-13).

One rule for every command, so a new one needs no code: :func:`watching`
wraps the whole ``stonks`` run. A command that is still busy after
:data:`EVERY_SECONDS` gets a line on stderr, and another one each time that
long passes again. The line says how long it has run and, when the work
reports steps (:mod:`stonks.core.progress`), which step it is in::

    ingest prices: 16 s, Tickers: 3 of 20 tickers

Ctrl+C ends a command with :func:`stopped_note`, which says what is kept and
how to go on.

Servers and bots that run until they are stopped (:data:`UNTIL_STOPPED`) get
no lines, and neither does a command that waits for a person's answer
(:func:`quiet`).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress

import typer

from stonks.core.progress import ProgressTracker, progress_sentence, tracking

#: Seconds between two lines. Under the 10 the requirement allows.
EVERY_SECONDS = 8.0

#: Commands that run until someone stops them.
UNTIL_STOPPED = frozenset({"serve", "mcp", "schedule run", "telegram poll"})

#: What Ctrl+C leaves behind, by command or group. The longest match wins.
STOPPED_NOTES: dict[str, str] = {
    "ingest": "what was already fetched is kept; run the same command again to fetch the rest",
    "ingest backfill run": "every finished unit is kept; run it again and it goes on from there",
    "options ingest": "what was already fetched is kept; run the same command again for the rest",
    "universe ensure": "the bars already fetched are kept; run it again and only the gaps are fetched",
    "lab": "the trials already run stay counted; run the same command again to start over",
    "tick": "orders already placed stay placed; run it again and none of them is sent twice",
    "backup backup": "the unfinished backup is thrown away; run the same command again",
    "backup restore": "the data from before is back in place; run the same command again",
    "ops": "only this command stopped, the app goes on; see `stonks ops status`",
}
_DEFAULT_NOTE = "run the same command again to finish the work"

_quiet = threading.Event()


@contextmanager
def quiet() -> Iterator[None]:
    """No lines while a person is asked something."""
    _quiet.set()
    try:
        yield
    finally:
        _quiet.clear()


def command_name(args: Sequence[str], app: typer.Typer | None = None) -> str:
    """``ingest prices`` from ``["--as", "a@b.c", "ingest", "prices", ...]``."""
    if app is None:
        from stonks.cli import app
    command = typer.main.get_command(app)
    names: list[str] = []
    for arg in args:
        children = getattr(command, "commands", None) or {}
        if arg in children:
            names.append(arg)
            command = children[arg]
    if names == ["schedule"]:  # its subcommands are argparse's
        names += [a for a in args if a in ("run", "next", "runs", "run-now", "check", "metrics")][
            :1
        ]
    return " ".join(names)


def stopped_note(name: str) -> str:
    """One sentence for Ctrl+C: what is kept and how to go on."""
    keys = [k for k in STOPPED_NOTES if name == k or name.startswith(f"{k} ")]
    note = STOPPED_NOTES[max(keys, key=len)] if keys else _DEFAULT_NOTE
    return f"stopped: {note}"


def _elapsed(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole} s" if whole < 60 else f"{whole // 60} min {whole % 60} s"


@contextmanager
def watching(args: Sequence[str], *, every: float | None = None) -> Iterator[None]:
    """Print a line on stderr every ``every`` seconds while the body runs."""
    tracker = ProgressTracker(label="command")
    tracker.start()
    done = threading.Event()
    began = time.monotonic()
    wait = EVERY_SECONDS if every is None else every

    def lines() -> None:
        name: str | None = None
        while not done.wait(wait):
            if _quiet.is_set():
                continue
            with suppress(Exception):  # a missing line never stops the work
                if name is None:
                    name = command_name(args)
                if name in UNTIL_STOPPED:
                    return
                step = progress_sentence(tracker.snapshot())
                line = f"{name or 'stonks'}: {_elapsed(time.monotonic() - began)}"
                line += f", {step}" if step else ", still working"
                typer.echo(line, err=True)

    thread = threading.Thread(target=lines, name="cli-progress", daemon=True)
    thread.start()
    try:
        with tracking(tracker):
            yield
    finally:
        done.set()
        thread.join(timeout=2.0)
