"""Accepted security findings end on a date (tools/audit_allowlist.py, REQ-QUAL-SEC-13)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from tools import audit_allowlist as gate

ROOT = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 13)
REASON = "Only reachable with a key the server made itself."


def entry(**changes):
    base = {"tool": "pip", "id": "PYSEC-1", "reason": REASON, "expires": "2027-01-31"}
    return base | changes


def errors(*entries) -> list[str]:
    return gate.parse({"allow": list(entries)}, TODAY)[1]


def sarif(severity: str, *, rule="py/x", path="src/a.py") -> dict:
    return {
        "runs": [
            {
                "tool": {
                    "driver": {"name": "CodeQL"},
                    "extensions": [
                        {"rules": [{"id": rule, "properties": {"security-severity": severity}}]}
                    ],
                },
                "results": [
                    {
                        "ruleId": rule,
                        "message": {"text": "bad\nthing"},
                        "locations": [
                            {
                                "physicalLocation": {
                                    "artifactLocation": {"uri": path},
                                    "region": {"startLine": 7},
                                }
                            }
                        ],
                    }
                ],
            }
        ]
    }


def test_a_good_entry_passes():
    assert errors(entry()) == []
    assert errors(entry(tool="codeql", id="py/x", path="src/a.py")) == []


@pytest.mark.parametrize(
    ("changes", "word"),
    [
        ({"reason": "ok"}, "reason"),
        ({"expires": ""}, "expires"),
        ({"expires": "2028-01-01"}, "ahead"),
        ({"tool": "snyk"}, "tool"),
        ({"id": ""}, "id"),
        ({"tool": "codeql"}, "path"),
        ({"path": "src/a.py"}, "path"),
    ],
)
def test_an_entry_needs_a_reason_and_an_end_date(changes, word):
    assert word in " ".join(errors(entry(**changes)))


def test_the_same_finding_twice_is_refused():
    assert "twice" in " ".join(errors(entry(), entry()))


def test_an_expired_entry_stops_counting():
    entries, _ = gate.parse({"allow": [entry(), entry(id="OLD", expires="2026-12-12")]}, TODAY)
    assert gate.accepted_ids(entries, "pip", TODAY) == ["PYSEC-1"]
    assert gate.accepted_ids(entries, "npm", TODAY) == []


@pytest.mark.parametrize(("severity", "blocks"), [("9.8", True), ("7.0", True), ("6.9", False)])
def test_a_high_codeql_finding_blocks(severity, blocks):
    blocking, _ = gate.split_findings(gate.sarif_findings(sarif(severity)), [], TODAY)
    assert bool(blocking) is blocks


def test_an_accepted_finding_passes_in_its_file_until_it_expires():
    entries, _ = gate.parse({"allow": [entry(tool="codeql", id="py/x", path="src/a.py")]}, TODAY)
    here = list(gate.sarif_findings(sarif("8.0")))
    elsewhere = list(gate.sarif_findings(sarif("8.0", path="src/b.py")))
    assert gate.split_findings(here, entries, TODAY) == ([], here)
    assert gate.split_findings(elsewhere, entries, TODAY) == (elsewhere, [])
    assert gate.split_findings(here, entries, date(2027, 2, 1)) == (here, [])


def test_the_command_fails_on_a_finding_and_on_no_result(tmp_path, capsys):
    listing = tmp_path / "allow.json"
    listing.write_text('{"allow": []}', encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    args = ["--file", str(listing), "sarif", str(out)]
    assert gate.main(args) == 1  # CodeQL wrote nothing
    (out / "python.sarif").write_text(json.dumps(sarif("8.0")), encoding="utf-8")
    assert gate.main(args) == 1
    assert "::error file=src/a.py,line=7::py/x" in capsys.readouterr().out
    (out / "python.sarif").write_text(json.dumps(sarif("3.0")), encoding="utf-8")
    assert gate.main(args) == 0


def test_the_checked_in_list_is_well_formed():
    """Its shape only. An entry that ran out fails its own gate in CI."""
    entries, found = gate.load(gate.ALLOWLIST, TODAY)
    assert found == []
    for item in entries:
        assert item.path is None or (ROOT / item.path).is_file()


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_npm_gate_reads_the_same_list_and_its_dates(tmp_path):
    """npm is swapped for a script that reports one high finding."""
    script = (ROOT / ".github" / "audit" / "npm-audit.mjs").read_text(encoding="utf-8")
    report = {
        "vulnerabilities": {
            "left-pad": {
                "via": [{"url": "https://x/GHSA-1", "severity": "high", "title": "t", "source": 1}]
            }
        }
    }
    fake, count = re.subn(
        r"let raw;\ntry \{.*?\n\}\nconst report",
        f"const raw = {json.dumps(json.dumps(report))};\nconst report",
        script.replace("\r\n", "\n"),
        flags=re.DOTALL,
    )
    assert count == 1
    (tmp_path / "npm-audit.mjs").write_text(fake, encoding="utf-8")

    def run(*entries) -> int:
        (tmp_path / "allowlist.json").write_text(
            json.dumps({"allow": list(entries)}), encoding="utf-8"
        )
        return subprocess.run(
            ["node", str(tmp_path / "npm-audit.mjs")], capture_output=True, check=False
        ).returncode

    assert run() == 1
    assert run(entry(tool="npm", id="GHSA-1", expires="2999-01-01")) == 0
    assert run(entry(tool="npm", id="GHSA-1", expires="2020-01-01")) == 1
    assert run(entry(tool="pip", id="GHSA-1", expires="2999-01-01")) == 1
