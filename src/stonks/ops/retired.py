"""The marker that keeps the native app off a data folder that moved to
Docker Compose (REQ-OPS-DEP-28, docs/runbooks/pc-compose-cutover.md).

Two apps on two copies of the data would run every job and every order
twice. The cutover creates ``control/retired-native`` next to the data
folder. While it is there, ``stonks serve`` and ``stonks db init`` refuse
that folder, whatever starts them, and ``deploy/pc/run-app.ps1`` waits.
"""

from __future__ import annotations

from pathlib import Path

RETIRED_FILE = Path("control") / "retired-native"


def retired_marker(state_path: str | Path) -> Path | None:
    """The marker for the data folder that holds ``state_path``, when it is
    there. ``<data folder>/../control/retired-native``."""
    marker = Path(state_path).absolute().parent.parent / RETIRED_FILE
    return marker if marker.exists() else None


def refusal(marker: Path) -> str:
    return (
        f"this data folder was retired when Stonks moved to Docker Compose ({marker}). "
        "Nothing was started or changed. To move back, follow docs/runbooks/pc-compose-rollback.md."
    )
