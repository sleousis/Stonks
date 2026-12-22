"""Log files kept 90 days (Owner ACCT11, REQ-QUAL-PRIV-2). The app's own log
file drops old lines itself (``stonks.logging.RotatingLogFile``). In a
container Stonks logs to stdout: Docker rotates by size and
``deploy/scripts/prune-container-logs.sh`` clears lines by age. Files that
a local install writes (``*.log`` in the log folders, the engine's
``engine.log``) are deleted here once older than ``log_days``."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings


def log_dirs(ctx: RetentionContext) -> list[Path]:
    if ctx.settings.log_dirs:
        return list(ctx.settings.log_dirs)
    if ctx.data_dir is None:
        return []
    return [ctx.data_dir / "logs", ctx.data_dir / "engine"]


@register_rule
class LogFilesRule(RetentionRule):
    id = "log_files"
    store = "files"
    tables = ("*.log",)
    personal = True
    removed_by = "the daily retention job (container logs: deploy/scripts/prune-container-logs.sh)"
    order = 20

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.log_days} days"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        cutoff = (ctx.now - timedelta(days=ctx.settings.log_days)).timestamp()
        pruned = kept = 0
        for folder in log_dirs(ctx):
            if not folder.is_dir():
                continue
            for path in folder.glob("*.log*"):
                # a symlink could point anywhere: never follow one
                if not path.is_file() or path.is_symlink():
                    continue
                if path.stat().st_mtime >= cutoff:
                    kept += 1
                    continue
                pruned += 1
                if not ctx.dry_run:
                    path.unlink(missing_ok=True)
        return {"pruned": pruned, "kept": kept}
