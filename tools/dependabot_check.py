"""Check that GitHub still sends security fixes (REQ-QUAL-SEC-14).

Two switches in the repository settings decide it, and no file in the
repository shows them: Dependabot alerts, and the pull requests Dependabot
opens for an alert. This tool reads both through the ``gh`` CLI:

    uv run python -m tools.dependabot_check

Exit code 1 when a switch is off. The fixes switch answers only to an admin
of the repository, so the nightly CI run reads the alerts alone and reports
the other as unknown. Unknown is printed and never fails, unless
``--strict`` (the release checklist, run by the owner).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from typing import Literal

Switch = Literal["on", "off", "unknown"]
#: ``gh api`` arguments to its JSON answer, None when GitHub refused.
Gh = Callable[[Sequence[str]], dict | None]

_QUERY = (
    "query($owner:String!,$name:String!){repository(owner:$owner,name:$name)"
    "{hasVulnerabilityAlertsEnabled}}"
)


def gh_api(args: Sequence[str]) -> dict | None:
    done = subprocess.run(
        ["gh", "api", *args], capture_output=True, text=True, encoding="utf-8", check=False
    )
    if done.returncode != 0:
        return None
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        return None
    return answer if isinstance(answer, dict) else None


def alerts(repo: str, gh: Gh) -> Switch:
    owner, _, name = repo.partition("/")
    answer = gh(["graphql", "-f", f"query={_QUERY}", "-f", f"owner={owner}", "-f", f"name={name}"])
    value = ((answer or {}).get("data") or {}).get("repository") or {}
    return _switch(value.get("hasVulnerabilityAlertsEnabled"))


def fixes(repo: str, gh: Gh) -> Switch:
    answer = gh([f"repos/{repo}/automated-security-fixes"])
    if answer is None:
        return "unknown"
    if answer.get("paused"):
        return "off"
    return _switch(answer.get("enabled"))


def _switch(value: object) -> Switch:
    return (
        {True: "on", False: "off"}.get(value, "unknown") if isinstance(value, bool) else "unknown"
    )


def main(argv: Sequence[str] | None = None, *, gh: Gh = gh_api) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--repo", default="sleousis/Stonks")
    parser.add_argument("--strict", action="store_true", help="fail on unknown too")
    args = parser.parse_args(argv)
    found = {
        "Dependabot alerts": alerts(args.repo, gh),
        "Dependabot security updates": fixes(args.repo, gh),
    }
    for name, state in found.items():
        print(f"{name}: {state}")
    bad = [n for n, s in found.items() if s == "off" or (args.strict and s == "unknown")]
    if bad:
        print(
            f"turn on {' and '.join(bad)} in the repository's Settings, Advanced Security",
            file=sys.stderr,
        )
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
