"""``python -m stonks.platform_monitor <command>``.

- ``serve --config FILE``: collect and serve the routes until stopped (the
  hidden task 'Stonks monitor' runs this with ``pythonw.exe``).
- ``once --config FILE``: read every source once and print the board and
  the detail as JSON (a manual check; needs no token).
- ``check --config FILE``: validate the settings file and exit.
- ``bridge``: run ``monitor-bridge`` (inside its container).
"""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import time
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from stonks.platform_monitor.board import board_json
from stonks.platform_monitor.collector import Collector, build_sources
from stonks.platform_monitor.settings import (
    BRIDGE_TOKEN_ENV,
    MonitorSettings,
    load_settings,
    read_token,
)
from stonks.platform_monitor.store import HistoryStore

log = logging.getLogger("stonks.platform_monitor")


class _JsonFormatter(logging.Formatter):
    """One JSON object per line, like the app's structlog output."""

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": record.getMessage(),
        }
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data)


def _configure_logging(settings: MonitorSettings) -> None:
    logs = settings.home / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        logs / "monitor.log", maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(_JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)


def _serve(settings: MonitorSettings) -> int:
    from stonks.platform_monitor.server import make_server, serve_in_thread

    _configure_logging(settings)
    token = read_token(settings)
    if token is None:
        log.warning("no monitor token set: every route but /health answers 503")
    store = HistoryStore(settings.history_path, settings.retention_days, settings.history_max_mb)
    collector = Collector(settings, build_sources(settings), store)
    server = make_server(
        collector, token, store, bridge_token=read_token(settings, name=BRIDGE_TOKEN_ENV)
    )
    serve_in_thread(server)
    log.info(
        "monitor serving on %s:%s with sources %s",
        settings.bind_host,
        settings.port,
        ",".join(collector.sources),
    )

    def _stop(_signum: int, _frame: object) -> None:
        collector.stop()

    for name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, _stop)
    try:
        collector.run_forever()
    finally:
        server.shutdown()
        server.server_close()
        store.close()
        log.info("monitor stopped")
    return 0


def _once(settings: MonitorSettings) -> int:
    collector = Collector(settings, build_sources(settings))
    collector.run_sync()
    snap = collector.snapshot()
    now = time.time()
    parts = collector.parts_now()
    out = {
        "board": board_json(parts, now),
        "reasons": {k: list(p.reasons) for k, p in parts.items()},
        "readings": {k: r.to_json() for k, r in snap.readings.items()},
    }
    collector.stop()
    sys.stdout.write(json.dumps(out, indent=2, default=str) + "\n")
    return 0


def _bridge() -> int:
    from stonks.platform_monitor.bridge import bridge_from_env

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    server, _ = bridge_from_env()
    log.info("bridge serving on %s:%s", *server.server_address[:2])
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m stonks.platform_monitor")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("serve", "once", "check"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--config", type=Path, default=None)
    sub.add_parser("bridge")
    args = parser.parse_args(argv)
    if args.command == "bridge":
        return _bridge()
    settings = load_settings(args.config)
    if args.command == "check":
        sys.stdout.write("settings ok\n")
        return 0
    if args.command == "once":
        return _once(settings)
    return _serve(settings)


if __name__ == "__main__":
    raise SystemExit(main())
