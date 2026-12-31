"""The line that says which data folder a command changes (REQ-API-CLI-25).

``stonks`` finds its data through ``.env``, ``STONKS_DATA_DIR`` and the
working folder, so a command that changes data names the folder first, on
stderr. Results and ``--json`` on stdout stay as they are.

A command with ``--json`` lists or shows (REQ-API-CLI-4), any other one
changes data. The names below are the exceptions, and
``tests/unit/test_cli_data_folder.py`` checks the rule against the table in
``tools/cli_parity.py``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

# Typer carries its own copy of click and offers no public way to the running
# command. The installed `click` never sees Typer's commands.
from typer._click.globals import get_current_context

from stonks.cli_common import err_console

if TYPE_CHECKING:
    from stonks.config import Settings

#: They change data and take ``--json`` too.
_WRITES_WITH_JSON = frozenset({"health", "lab verify", "record timestamps", "tax settings"})

#: They only read, and print or write a file instead of ``--json``.
_READS_WITHOUT_JSON = frozenset(
    {
        "audit filed-facts",
        "audit filing-review draw",
        "audit filing-review score",
        "audit sample-check",
        "audit source-compare",
        "backup check-restore",
        "backup offsite keygen",
        "factors dataset",
        "factors ranktest-verify",
        "factors tearsheet",
        "ideas check",
        "lab ic",
        "lab importance",
        "record preview",
        "report",
        "tax pack",
    }
)

#: They ask the running app, which has its own data folder.
NOT_HERE = frozenset(
    {
        "ask",
        "chat",
        "ingest backfill pause",
        "ingest backfill resume",
        "ingest backfill start",
        "mcp",
        "ops cancel",
        "ops drain",
        "ops restart",
    }
)

_SAID = "stonks.data_folder_said"


def changes_data(name: str, command: Any) -> bool:
    """Whether ``stonks <name>`` changes data in this process's data folder."""
    if name in NOT_HERE or name in _READS_WITHOUT_JSON:
        return False
    if name in _WRITES_WITH_JSON:
        return True
    return not any("--json" in p.opts and getattr(p, "is_flag", False) for p in command.params)


def data_folder_line(settings: Settings) -> str:
    folder = Path(settings.state.path).absolute().parent
    lake = Path(settings.lake.path).absolute()
    elsewhere = f" (lake: {lake})" if lake.parent != folder else ""
    return f"data folder: {folder}{elsewhere}"


def say_data_folder(settings: Settings) -> None:
    """Print the line once, when the running command changes data."""
    ctx: Any = get_current_context(silent=True)
    if ctx is None or ctx.parent is None or ctx.meta.get(_SAID):
        return
    names: list[str] = []
    command = ctx.command
    own = ctx.params.get("data_dir")  # a restore into a folder of its own
    while ctx.parent is not None:
        names.insert(0, ctx.info_name or "")
        ctx = ctx.parent
    if changes_data(" ".join(names), command):
        ctx.meta[_SAID] = True
        line = f"data folder: {Path(own).absolute()}" if own else data_folder_line(settings)
        err_console.print(line, markup=False, highlight=False, soft_wrap=True)
