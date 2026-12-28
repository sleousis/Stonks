"""``python -m stonks.engine``: run, replay, check or stop the intraday
engine (roadmap 21.2.5).

- ``run [--session D]``: the live engine for a session. It takes the engine
  lock, streams through ``[streaming]``, trades the ``[engine]`` books and
  stops itself at the close plus ``stop_after_close_minutes``. The
  scheduler's ``engine_start`` job starts this.
- ``replay PATH [--session D] [--state F]``: a recording through the same
  loop, on a fake clock, with simulated books only. It runs on a scratch
  copy of the state DB (``engine_replays/`` beside it, or ``--state F`` to
  resume one) with its own control files: it never writes the live ledger
  and never takes the live engine's lock. The summary names the copy.
- ``status``: whether an engine runs, and its latest run row.
- ``stop``: ask the running engine to stop and wait for it.

Exit codes: 0 done, 2 not configured or off, 3 another engine runs,
4 the start failed (an order still unknown after reconciliation), 5 the
crash limit stops every start (REQ-ADV-PROC-9).
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from stonks.config import Settings
    from stonks.core.protocols import Strategy
    from stonks.engine.process import EngineProcess


def _settings() -> Settings:
    from stonks.config import load_settings
    from stonks.config_overrides import with_overrides
    from stonks.env_secrets import load_env

    load_env()
    # the admin's console overrides (risk limits among them) on top of TOML,
    # as the CLI and the scheduler apply them
    return with_overrides(load_settings())


def _session(raw: str | None) -> date:
    return date.fromisoformat(raw) if raw else datetime.now(UTC).date()


def _control(settings: Settings) -> Any:
    from stonks.engine.control import EngineControl
    from stonks.engine.settings import control_dir_for

    return EngineControl(control_dir_for(settings.engine, settings.state.path))


def _replay_settings(settings: Settings, session: date, state_path: str | None) -> Settings:
    """``settings`` pointed at the replay's scratch state and control
    folder (:mod:`stonks.engine.replay_state`)."""
    from stonks.engine.replay_state import prepare_replay_state

    scratch = prepare_replay_state(settings.state.path, session, path=state_path)
    out = settings.model_copy(deep=True)
    out.state.path = scratch.path
    out.engine.control_dir = scratch.control_dir
    return out


def _on_signals(process: EngineProcess) -> None:
    def handler(signum: int, _frame: Any) -> None:
        process.stop(f"signal {signum}", actor="service:system")

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, handler)
            except ValueError:  # not the main thread (tests)
                return


def _serve(
    settings: Settings,
    session: date,
    *,
    replay: str | None = None,
    speed: float | None = None,
    write_bars: bool = False,
    replay_state: str | None = None,
    strategies: Mapping[str, Strategy] | None = None,
) -> int:
    from stonks.core.clock import SYSTEM_CLOCK, FakeClock
    from stonks.engine.after_close import AfterClose
    from stonks.engine.book_checks import EngineBookError
    from stonks.engine.control import EngineAlreadyRunningError
    from stonks.engine.crash_guard import EngineCrashLoopError
    from stonks.engine.process import build_engine, engine_universe, session_window
    from stonks.engine.replay_state import ReplayStateError
    from stonks.engine.session_log import SessionLog, log_path
    from stonks.execution.order_state import ReconciliationPendingError
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState
    from stonks.streaming.runner import build_runner
    from stonks.streaming.sources.replay import ReplaySource

    cfg = settings.engine
    if not cfg.books:
        print(
            "no portfolio trades during the day: set one up on a paper portfolio's page, or add"
            " [[engine.books]]",
            file=sys.stderr,
        )
        return 2
    if replay is not None:
        try:
            settings = _replay_settings(settings, session, replay_state)
        except ReplayStateError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        cfg = settings.engine
    control = _control(settings)
    try:
        lock = control.acquire()
    except EngineAlreadyRunningError as exc:
        print(str(exc), file=sys.stderr)
        return 3
    try:
        window = session_window(cfg.calendar, session)
        if replay is None and window is None:
            print(f"{session} is not a session on {cfg.calendar}: nothing to trade")
            return 0
        # a replay reads the lake and writes bars only with --write-bars
        read_only = replay is not None and not write_bars
        with (
            DuckDBLake(settings.lake.path, read_only=read_only) as lake,
            SqliteState(settings.state.path) as state,
        ):
            if replay is not None:
                start = window[0] if window else datetime(*session.timetuple()[:3], tzinfo=UTC)
                clock: Any = FakeClock(start)
                source = ReplaySource(replay, speed=speed)
                process = build_engine(
                    settings,
                    lake=lake,
                    state=state,
                    session=session,
                    source=source,
                    clock=clock,
                    control=control,
                    strategies=strategies,
                    write_bars=write_bars,
                    brokers={"ibkr": _no_replay_broker},
                )
            else:
                runner = build_runner(
                    settings, lake=lake, state=state, clock=SYSTEM_CLOCK, source_id=cfg.source
                )
                runner.tickers = engine_universe(settings)
                process = build_engine(
                    settings,
                    lake=lake,
                    state=state,
                    session=session,
                    runner=runner,
                    control=control,
                    strategies=strategies,
                )
                SessionLog(log_path(control.dir, session)).attach(process)
            _on_signals(process)
            try:
                process.start()
            except ReconciliationPendingError as exc:
                print(f"the engine did not start: {exc}", file=sys.stderr)
                return 4
            except EngineCrashLoopError as exc:
                print(f"the engine did not start: {exc}", file=sys.stderr)
                return 5
            stats = process.run()
            out = {"run_id": process.run_id, **stats.snapshot()}
            if replay is not None:
                out["state"] = str(settings.state.path)
            print(json.dumps(out, indent=2))
    except EngineBookError as exc:
        print(f"the engine did not start: {exc}", file=sys.stderr)
        return 2
    finally:
        lock.release()
    if replay is None:
        # the run stored its own minutes, so there is nothing to wait for
        AfterClose(
            lambda: settings,
            state=lambda: SqliteState(settings.state.path),
            lake=lambda: DuckDBLake(settings.lake.path),
            wait=timedelta(0),
        ).check(session)
    return 0


def _no_replay_broker(settings: Settings, portfolio_id: str) -> Any:
    raise ValueError(f"a replay trades simulated books only ({portfolio_id} is at a broker)")


#: The actor of requests made from this command line.
CLI_ACTOR = "service:cli"


def _history(settings: Settings, kind: Any, reason: str) -> None:
    """A start or stop request in the engine history (REQ-ADV-IMON-12)."""
    from stonks.engine.history import EngineHistory
    from stonks.store.state import SqliteState

    try:
        with SqliteState(settings.state.path) as state:
            EngineHistory(state).record(kind, actor=CLI_ACTOR, reason=reason)
    except Exception as exc:  # the request goes on without its row
        print(f"could not write the engine history: {exc}", file=sys.stderr)


def _status(settings: Settings) -> int:
    from stonks.engine.recovery import EngineRuns
    from stonks.store.state import SqliteState

    control = _control(settings)
    with SqliteState(settings.state.path) as state:
        latest = EngineRuns(state).latest()
    out: dict[str, Any] = {"running": control.running(), "enabled": settings.engine.enabled}
    if latest is not None:
        out["latest"] = {
            "id": latest.id,
            "session": latest.session_date.isoformat(),
            "mode": latest.mode,
            "status": latest.status,
            "last_close_at": latest.last_close_at.isoformat() if latest.last_close_at else None,
            "bar_closes": latest.bar_closes,
            "orders_routed": latest.orders_routed,
            "heartbeat_at": latest.heartbeat_at,
            "stop_reason": latest.stop_reason,
            "stopped_by": latest.stopped_by,
        }
    print(json.dumps(out, indent=2))
    return 0


def _stop(settings: Settings, timeout: float | None) -> int:
    control = _control(settings)
    if not control.running():
        print("no engine is running")
        return 0
    reason = "python -m stonks.engine stop"
    _history(settings, "stop_request", reason)
    control.request_stop(reason, actor=CLI_ACTOR)
    wait = settings.engine.stop_timeout_seconds if timeout is None else timeout
    if control.wait_stopped(wait):
        print("the engine stopped")
        return 0
    print(f"the engine is still running after {wait:g} s", file=sys.stderr)
    return 1


def main(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    strategies: Mapping[str, Strategy] | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m stonks.engine")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="the live engine for a session")
    run.add_argument("--session", help="YYYY-MM-DD, default today (UTC)")
    rep = sub.add_parser("replay", help="a recording through the engine on a fake clock")
    rep.add_argument("path")
    rep.add_argument("--session", help="YYYY-MM-DD, default today (UTC)")
    rep.add_argument("--speed", type=float, help="1.0 waits the recorded gaps")
    rep.add_argument("--write-bars", action="store_true", help="store the bars in the lake")
    rep.add_argument(
        "--state",
        dest="replay_state",
        help="scratch state DB to use (copied from the live one when missing; never the live one)",
    )
    sub.add_parser("status", help="whether an engine runs, and its latest run")
    stop = sub.add_parser("stop", help="stop the running engine")
    stop.add_argument("--timeout", type=float)
    args = parser.parse_args(argv)

    settings = settings or _settings()
    if args.command == "status":
        return _status(settings)
    if args.command == "stop":
        return _stop(settings, args.timeout)
    if args.command == "run":
        if not settings.engine.enabled:
            print("the engine is off: set [engine] enabled = true first", file=sys.stderr)
            return 2
        if not settings.streaming.enabled:
            print("real-time prices are off: set [streaming] enabled = true first", file=sys.stderr)
            return 2
        if settings.engine.run_in_app:
            # the app holds the lake and runs the engine itself (REQ-ADV-STREAM-13)
            print(
                "[engine] run_in_app is on: stonks serve runs the engine."
                " Start it from the console or the scheduler",
                file=sys.stderr,
            )
            return 2
        return _serve(settings, _session(args.session), strategies=strategies)
    return _serve(
        settings,
        _session(args.session),
        replay=args.path,
        speed=args.speed,
        write_bars=args.write_bars,
        replay_state=args.replay_state,
        strategies=strategies,
    )


if __name__ == "__main__":
    raise SystemExit(main())
