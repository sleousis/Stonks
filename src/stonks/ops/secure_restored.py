"""Make one restored state DB safe to start on, as a command of its own.

``python -m stonks.ops.secure_restored --state FILE --replaced FILE
--data-dir DIR --backup-id ID`` runs the state migrations and
:func:`stonks.ops.after_restore.secure_restored_state` on ``--state``, the
step ``stonks backup restore`` ends with. For the two places that put a state
DB back without that command, each before the file is the live one:

- the server scripts (``snapshot_restore`` in ``deploy/scripts/lib.sh``);
- the deployer (:mod:`stonks.autodeploy.rollback`). It runs **this file**
  with the Python of the release that starts next, which may be older than
  this file. So keep to calls the releases before it have. One that lacks
  them fails here, and the snapshot is not put back.

It exits 0 only when the file is safe to start on.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import typer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m stonks.ops.secure_restored")
    parser.add_argument("--state", type=Path, required=True, help="the restored state DB")
    parser.add_argument(
        "--replaced", type=Path, required=True, help="the state DB it replaces (read only)"
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        required=True,
        help="the folder whose files go live with --state (a deleted account's leave it)",
    )
    parser.add_argument("--backup-id", required=True, help="named in the halts and notices")
    args = parser.parse_args(argv)
    if not args.state.is_file() or args.state.stat().st_size == 0:
        typer.echo(f"no state DB at {args.state}", err=True)
        return 1

    from stonks.config import configured_secrets, load_settings
    from stonks.env_secrets import load_env
    from stonks.logging import configure_logging
    from stonks.ops.after_restore import secure_restored_state
    from stonks.store.state import SqliteState

    load_env()
    settings = load_settings()
    configure_logging(level=settings.logging.level, secrets=configured_secrets(settings))
    with SqliteState(args.state) as state:
        state.migrate()
        done = secure_restored_state(
            state,
            backup_id=args.backup_id,
            deletions_from=args.replaced,
            settings=settings,
            data_dir=args.data_dir,
        )
    typer.echo(
        f"sessions ended: {done.sessions_ended}, account deletions replayed:"
        f" {len(done.deletions_replayed)}, portfolios halted: {len(done.halted)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
