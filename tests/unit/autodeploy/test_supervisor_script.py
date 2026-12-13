"""``deploy/pc/supervisor.ps1`` run for real against fake deployers
(REQ-OPS-CD-33, CD-35). Its sleeps and its clock are stood in for, so ten
minutes of crashes take seconds."""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.autodeploy.contract import DEPLOYER_POINTER, DeployerPointer, ReleasePointer
from stonks.autodeploy.files import read_model, write_json

from .harness import NEW, OLD, make_harness
from .launchers import PC, fake_program, needs_powershell, start_launcher, stop_launcher

pytestmark = needs_powershell

#: A deployer that notes it ran and exits with the next code of its list.
_DEPLOYER = """
import sys
from pathlib import Path
home = Path(sys.argv[sys.argv.index("--home") + 1])
assert sys.argv[1:3] == ["-m", "stonks.autodeploy"] and sys.argv[-1] == "run"
me = Path.cwd().name
codes = home / f"{me}.codes"
first, *rest = codes.read_text().split()
codes.write_text(" ".join(rest))
with (home / "runs.txt").open("a") as out:
    out.write(me + "\\n")
print(f"{me} exits with {first}")
sys.exit(int(first))
"""

_CLOCK = """
$global:now = [datetime]'2026-12-13T10:00:00Z'
function global:Get-Date {{ $global:now }}
function global:Start-Sleep([double]$Seconds) {{
    Add-Content -Path '{sleeps}' -Value $Seconds
    $global:now = $global:now.AddSeconds($Seconds + {extra})
}}
"""


def _copy(home: Path, sha: str, codes: str) -> Path:
    folder = home / "deployer" / sha
    fake_program(folder / ".venv" / "Scripts" / "python.exe", _DEPLOYER)
    (home / f"{sha}.codes").write_text(codes, encoding="utf-8")
    return folder


def _run(tmp_path: Path, home: Path, *, extra: int = 0) -> tuple[list[str], list[float]]:
    """Run the supervisor until it ends; the deployers it started and how
    long it slept between them."""
    sleeps = tmp_path / "sleeps.txt"
    sleeps.write_text("", encoding="utf-8")
    log = tmp_path / "supervisor-out.log"
    prelude = _CLOCK.format(sleeps=sleeps, extra=extra)
    proc = start_launcher(PC / "supervisor.ps1", home, prelude=prelude, log=log)
    try:
        code = proc.wait(timeout=90)
    finally:
        stop_launcher(proc)
    assert code == 0, log.read_text(encoding="utf-8", errors="replace")
    runs = (home / "runs.txt").read_text(encoding="utf-8").split()
    return runs, [float(v) for v in sleeps.read_text(encoding="utf-8-sig").split()]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    root = tmp_path / "deploy-home"
    root.mkdir()
    return root


def test_a_crashed_deployer_is_started_again_with_backoff(tmp_path: Path, home: Path) -> None:
    """REQ-OPS-CD-33. Exit code 0 is a stop on purpose: the supervisor ends
    and the task starts it again within 5 minutes."""
    folder = _copy(home, OLD, "1 -1 0")
    write_json(home / DEPLOYER_POINTER, DeployerPointer(sha=OLD, path=str(folder)))
    runs, sleeps = _run(tmp_path, home)
    assert runs == [OLD, OLD, OLD]
    assert sleeps == [5, 10]
    log = (home / "logs" / "supervisor.log").read_text(encoding="utf-8")
    assert "deployer exited with 1 (1 crashes in 10 min)" in log
    assert "deployer stopped" in log


def test_another_running_deployer_is_no_crash(tmp_path: Path, home: Path) -> None:
    """REQ-OPS-CD-33: exit code 4 waits and looks again, however often."""
    folder = _copy(home, NEW, "4 4 4 4 0")
    previous = ReleasePointer(sha=OLD, path=str(home / "gone"))
    write_json(
        home / DEPLOYER_POINTER, DeployerPointer(sha=NEW, path=str(folder), previous=previous)
    )
    runs, sleeps = _run(tmp_path, home)
    assert runs == [NEW] * 5 and sleeps == [60, 60, 60, 60]
    assert not (home / "outbox").exists()


def test_three_crashes_in_ten_minutes_put_the_previous_deployer_back(
    tmp_path: Path, home: Path
) -> None:
    """REQ-OPS-CD-35: the previous copy runs again and admins are alerted."""
    new, old = _copy(home, NEW, "1 1 1"), _copy(home, OLD, "0")
    previous = ReleasePointer(sha=OLD, path=str(old))
    write_json(home / DEPLOYER_POINTER, DeployerPointer(sha=NEW, path=str(new), previous=previous))
    runs, sleeps = _run(tmp_path, home)
    assert runs == [NEW, NEW, NEW, OLD]
    assert sleeps == [5, 10]
    pointer = read_model(home / DEPLOYER_POINTER, DeployerPointer)
    assert pointer is not None and pointer.sha == OLD and Path(pointer.path) == old
    assert pointer.previous is None  # no second fallback
    # The deployer that runs again delivers the queued alert.
    (tmp_path / "h").mkdir()
    h = make_harness(tmp_path / "h")
    h.notifier.outbox = home / "outbox"
    assert h.notifier.flush_outbox() == 1
    [notice] = h.app.notices
    assert notice.kind == "deployer_fallback" and notice.critical and notice.sha == NEW
    assert "crashed 3 times in 10 minutes" in notice.text


def test_crashes_spread_over_more_than_ten_minutes_keep_the_new_deployer(
    tmp_path: Path, home: Path
) -> None:
    """REQ-OPS-CD-35: only 3 crashes within 10 minutes fall back."""
    new = _copy(home, NEW, "1 1 1 0")
    previous = ReleasePointer(sha=OLD, path=str(home / "gone"))
    write_json(home / DEPLOYER_POINTER, DeployerPointer(sha=NEW, path=str(new), previous=previous))
    runs, _ = _run(tmp_path, home, extra=6 * 60)
    assert runs == [NEW] * 4
    pointer = read_model(home / DEPLOYER_POINTER, DeployerPointer)
    assert pointer is not None and pointer.sha == NEW
    assert not (home / "outbox").exists()


def test_a_hand_over_starts_the_new_copy_at_once(tmp_path: Path, home: Path) -> None:
    """REQ-OPS-CD-35: exit code 3 reads ``deployer.json`` again, no wait."""
    old = _copy(home, OLD, "3")
    new = _copy(home, NEW, "0")
    pointer = home / DEPLOYER_POINTER
    write_json(pointer, DeployerPointer(sha=OLD, path=str(old)))
    script = old / ".venv" / "Scripts" / "python.exe.py"
    hand_over = DeployerPointer(sha=NEW, path=str(new)).model_dump_json()
    script.write_text(
        script.read_text(encoding="utf-8").replace(
            "sys.exit(", f"(home / 'deployer.json').write_text({hand_over!r})\nsys.exit("
        ),
        encoding="utf-8",
    )
    runs, sleeps = _run(tmp_path, home)
    assert runs == [OLD, NEW] and sleeps == []
