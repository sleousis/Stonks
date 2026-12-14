"""Accepted security findings, each with a reason and an end date (REQ-QUAL-SEC-13).

``.github/audit/allowlist.json`` is the one list the three security gates of CI
read: pip-audit, npm audit (``.github/audit/npm-audit.mjs``) and CodeQL. An
entry names the ``tool`` (pip, npm or codeql), the finding ``id``, for CodeQL
also the ``path``, a ``reason`` and an ``expires`` date at most
``MAX_DAYS`` ahead. After that date the entry stops working and the finding
fails the build again, so nobody accepts a finding for good.

- ``python3 -m tools.audit_allowlist check``: the list is well formed. An
  expired entry is only a note here: it fails the gate of its own tool, and
  only while the finding is still there.
- ``python3 -m tools.audit_allowlist ids --tool pip``: the ids still accepted.
- ``python3 -m tools.audit_allowlist sarif FOLDER``: fail on a CodeQL finding
  of high or critical severity that is not accepted.

Standard library only, so CI runs it before anything is installed.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

ALLOWLIST = Path(__file__).resolve().parents[1] / ".github" / "audit" / "allowlist.json"
TOOLS = ("pip", "npm", "codeql")
MAX_DAYS = 365
MIN_REASON = 20
#: GitHub calls a CodeQL security severity of 7.0 and up high or critical.
HIGH = 7.0


@dataclass(frozen=True)
class Entry:
    tool: str
    id: str
    reason: str
    expires: date
    path: str | None = None

    def active(self, today: date) -> bool:
        return today <= self.expires


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    line: int
    severity: float
    message: str


def parse(data: Any, today: date) -> tuple[list[Entry], list[str]]:
    """The entries and what is wrong with the list."""
    entries: list[Entry] = []
    errors: list[str] = []
    allow = data.get("allow") if isinstance(data, dict) else None
    if not isinstance(allow, list):
        return [], ['the file must hold {"allow": [...]}']
    seen: set[tuple[str, str, str | None]] = set()
    for number, raw in enumerate(allow, 1):
        if not isinstance(raw, dict):
            errors.append(f"entry {number} is not an object")
            continue
        tool, ident = str(raw.get("tool", "")), str(raw.get("id", ""))
        where = f"entry {number} ({tool} {ident})"
        reason, path = str(raw.get("reason", "")).strip(), raw.get("path")
        if tool not in TOOLS:
            errors.append(f"{where}: tool must be one of {', '.join(TOOLS)}")
        if not ident:
            errors.append(f"{where}: id is missing")
        if len(reason) < MIN_REASON:
            errors.append(f"{where}: say in reason why the finding is accepted")
        if (tool == "codeql") != bool(path):
            errors.append(f"{where}: path is for codeql entries, and they need one")
        try:
            expires = date.fromisoformat(str(raw.get("expires", "")))
        except ValueError:
            errors.append(f"{where}: expires must be a date such as 2027-06-01")
            continue
        if expires > today + timedelta(days=MAX_DAYS):
            errors.append(f"{where}: expires is more than {MAX_DAYS} days ahead")
        key = (tool, ident, path)
        if key in seen:
            errors.append(f"{where}: listed twice")
        seen.add(key)
        entries.append(Entry(tool, ident, reason, expires, path))
    return entries, errors


def load(path: Path, today: date) -> tuple[list[Entry], list[str]]:
    return parse(json.loads(path.read_text(encoding="utf-8")), today)


def accepted_ids(entries: Iterable[Entry], tool: str, today: date) -> list[str]:
    return [e.id for e in entries if e.tool == tool and e.active(today)]


def _severity(rule: dict[str, Any]) -> float:
    try:
        return float(rule.get("properties", {}).get("security-severity", 0))
    except ValueError:
        return 0.0


def sarif_findings(sarif: dict[str, Any]) -> Iterator[Finding]:
    """Every result of a SARIF log with its rule's security severity."""
    for run in sarif.get("runs", []):
        tool = run.get("tool", {})
        rules: dict[str, dict[str, Any]] = {}
        for part in (tool.get("driver", {}), *tool.get("extensions", [])):
            for rule in part.get("rules", []):
                rules[rule["id"]] = rule
        for result in run.get("results", []):
            rule_id = result.get("ruleId") or result.get("rule", {}).get("id", "")
            place = (result.get("locations") or [{}])[0].get("physicalLocation", {})
            yield Finding(
                rule=rule_id,
                path=place.get("artifactLocation", {}).get("uri", ""),
                line=int(place.get("region", {}).get("startLine", 0)),
                severity=_severity(rules.get(rule_id, {})),
                message=" ".join(str(result.get("message", {}).get("text", "")).split()),
            )


def split_findings(
    findings: Iterable[Finding], entries: Iterable[Entry], today: date
) -> tuple[list[Finding], list[Finding]]:
    """``(blocking, accepted)`` among the high and critical findings."""
    accepted = {(e.id, e.path) for e in entries if e.tool == "codeql" and e.active(today)}
    blocking: list[Finding] = []
    allowed: list[Finding] = []
    for finding in findings:
        if finding.severity >= HIGH:
            (allowed if (finding.rule, finding.path) in accepted else blocking).append(finding)
    return blocking, allowed


def _gate_sarif(folder: Path, entries: list[Entry], today: date) -> int:
    logs = sorted(folder.rglob("*.sarif"))
    if not logs:
        print(f"no SARIF file under {folder}: CodeQL gave no result, which is never a pass")
        return 1
    findings = [
        f for log in logs for f in sarif_findings(json.loads(log.read_text(encoding="utf-8")))
    ]
    blocking, allowed = split_findings(findings, entries, today)
    for finding in allowed:
        print(f"accepted  {finding.path}:{finding.line} {finding.rule}")
    for finding in blocking:
        print(
            f"::error file={finding.path},line={finding.line}::"
            f"{finding.rule} (severity {finding.severity}): {finding.message}"
        )
    print(f"CodeQL: {len(findings)} findings, {len(allowed)} accepted, {len(blocking)} blocking")
    if blocking:
        print("Fix them, or add an entry with a reason and an end date to")
        print(".github/audit/allowlist.json (docs/security.md, Security checks in CI).")
    return 1 if blocking else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--file", type=Path, default=ALLOWLIST)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    ids = commands.add_parser("ids")
    ids.add_argument("--tool", choices=TOOLS, required=True)
    sarif = commands.add_parser("sarif")
    sarif.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    today = datetime.now(UTC).date()
    entries, errors = load(args.file, today)
    if errors:
        for error in errors:
            print(f"::error::{args.file.name}: {error}")
        return 1
    if args.command == "ids":
        print("\n".join(accepted_ids(entries, args.tool, today)))
        return 0
    if args.command == "sarif":
        return _gate_sarif(args.folder, entries, today)
    for entry in entries:
        if not entry.active(today):
            print(f"note: {entry.tool} {entry.id} expired on {entry.expires}, remove or renew it")
    print(f"{len(entries)} accepted finding(s), each with a reason and an end date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
