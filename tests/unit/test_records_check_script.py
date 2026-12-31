"""The script a stranger runs on a public record (REQ-LEAD-PUB-8): it must
accept a true record and name each kind of false one, with nothing of
Stonks and nothing outside the standard library."""

from __future__ import annotations

import ast
import base64
import hashlib
import json
import random
import subprocess
import sys
import urllib.error
from datetime import UTC, date, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest

from stonks.records.publish.files import IndexLine, published_files
from stonks.records.publish.person import PersonRecords
from stonks.records.seal import canonical, sha256

SCRIPT = Path(__file__).parents[2] / "src/stonks/records/publish/assets/check_record.py"


@pytest.fixture(scope="module")
def check():
    spec = spec_from_file_location("check_record", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _chain(payloads: list[dict]) -> list[dict]:
    out, before = [], "0" * 64
    for i, p in enumerate(payloads):
        entry = {"v": 2, "record": "rec_0123456789abcdef", "seq": i, "private_hash": "a" * 64,
                 "prev_hash": before, **p}  # fmt: skip
        before = sha256(canonical(entry))
        out.append({**entry, "public_hash": before})
    return out


def _payloads(n: int = 300, stage: str = "live_small", drift: float = 0.1) -> list[dict]:
    rng = random.Random(3)
    first, out = date(2026, 1, 5), []
    out.append({"kind": "declare", "declared_on": "2026-01-02", "start_date": "2026-01-05"})
    for i in range(n):
        out.append(
            {"kind": "session", "session": (first + timedelta(days=i * 7 // 5)).isoformat(),
             "return_pct": round(rng.gauss(drift, 0.8), 6), "stage": stage, "fills": 1,
             "cash_flows": 0}
        )  # fmt: skip
    return out


def _write(folder: Path, entries: list[dict], stamps=(), index=None) -> Path:
    person = PersonRecords("person_x", (), date(2027, 4, 1))
    files = published_files("Slow trend", entries, stamps, person=person, index=index)
    for name, content in files.as_mapping().items():
        (folder / name).parent.mkdir(exist_ok=True)
        (folder / name).write_bytes(content)
    return folder


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, old
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def _no_network(url):
    raise AssertionError(f"asked {url}")


def test_it_needs_only_the_standard_library():
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"), feature_version=(3, 9))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert {n.split(".")[0] for n in names} <= set(sys.stdlib_module_names)


@pytest.mark.parametrize(
    "payloads",
    [
        _payloads(),
        _payloads(30, "broker_paper"),
        _payloads(40, drift=-0.4),
        _payloads(0),
        _payloads(1),
        _payloads(5, "broker_paper")
        + [{**p, "session": f"2026-03-0{i}"} for i, p in enumerate(_payloads(6)[1:], 1)],
        _payloads(3)
        + [
            {"kind": "correction", "session": "2026-01-06", "return_pct_old": 0.1,
             "return_pct_new": -9.5, "stage": "live_small", "corrects": 2},
            {"kind": "session", "session": "2026-01-14", "return_pct": None, "stage": "live_small",
             "missing_before": ["2026-01-08", "2026-01-09", "2026-01-12", "2026-01-13"]},
            {"kind": "session", "session": "2026-01-09", "return_pct": 1.25, "stage": "live_small",
             "rebuilt_on": "2026-01-15"},
        ],
    ],
    ids=["a year", "paper", "losing", "declared", "one session", "paper then real", "mended"],
)  # fmt: skip
def test_a_true_record_holds(check, tmp_path, capsys, payloads):
    folder = _write(tmp_path, _chain(payloads))
    assert check.main([str(folder), "--offline"], get=_no_network) == 2, capsys.readouterr().out
    out = capsys.readouterr().out
    assert "sealed entries: holds" in out and "Every figure on the page: holds" in out
    assert "NOT CHECKED" in out and "owner's own" in out


def test_the_index_line_is_named_as_not_checked(check, tmp_path, capsys):
    entries = _chain(_payloads(20))
    index = IndexLine("Large US companies", {e["session"]: 0.4 for e in entries[1:]})
    assert check.main([str(_write(tmp_path, entries, index=index)), "--offline"]) == 2
    assert "comes from a data vendor and was not checked" in capsys.readouterr().out


def test_it_runs_by_itself_from_a_folder(tmp_path):
    folder = _write(tmp_path, _chain(_payloads(25)))
    done = subprocess.run(
        [sys.executable, "-I", str(folder / "check_record.py"), str(folder), "--offline"],
        capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )  # fmt: skip
    assert done.returncode == 2, done.stdout + done.stderr
    assert "holds" in done.stdout


# ---- false records -----------------------------------------------------------------------


def test_a_changed_a_missing_and_a_forged_entry_are_named(check):
    entries = _chain(_payloads(5))
    assert check.check_chain(entries) == []
    changed = [dict(e) for e in entries]
    changed[2]["return_pct"] = 9.0
    assert "entry 2 was changed after it was sealed" in check.check_chain(changed)
    assert any("missing" in p for p in check.check_chain(entries[:3] + entries[4:]))
    twice = _payloads(3)
    late = _chain([*twice[:2], twice[3], twice[2]])
    assert any("does not say so" in p for p in check.check_chain(late))
    assert any("sealed twice" in p for p in check.check_chain(_chain([*twice, twice[3]])))


@pytest.mark.parametrize(
    ("name", "what"),
    [
        ("index.html", "result_pct"),
        ("index.el.html", "result_pct"),
        ("index.html", "worst_drop_pct"),
        ("index.html", "sessions"),
        ("index.html", "money"),
        ("index.html", "proof_needed"),
        ("index.el.html", "proven"),
        ("index.html", "return:2026-01-05"),
        ("index.html", "highest"),
    ],
)
def test_a_figure_that_does_not_follow_is_named(check, tmp_path, capsys, name, what):
    folder = _write(tmp_path, _chain(_payloads()))
    text = (folder / name).read_text(encoding="utf-8")
    start = text.index(f'data-figure="{what}">') + len(f'data-figure="{what}">')
    end = text.index("<", start)
    (folder / name).write_text(text[:start] + "9999" + text[end:], encoding="utf-8")
    assert check.main([str(folder), "--offline"]) == 1
    assert f"{name} shows {what} as '9999'" in capsys.readouterr().out


def test_other_ways_to_mislead_are_named(check, tmp_path, capsys):
    folder = _write(tmp_path, _chain(_payloads(30)))
    clean = (folder / "index.html").read_text(encoding="utf-8")
    for old, new, said in (
        ('data-line="own" d="M0', 'data-line="own" d="M1', "draws a line"),
        ("</main>", "<p>It earned 80% in a year</p></main>", "not one of the record's figures"),
        ('data-figure="result_pct"', 'data-x="result_pct"', "does not show result_pct"),
        ("It ends at ", "It ends at +99.00%, not ", "describes its chart"),
    ):
        _edit(folder / "index.html", old, new)
        assert check.main([str(folder), "--offline"]) == 1, said
        assert said in capsys.readouterr().out
        (folder / "index.html").write_text(clean, encoding="utf-8", newline="\n")
    stated = json.loads((folder / "record.json").read_text(encoding="utf-8"))
    stated["yearly_pct"] = 12.0
    (folder / "record.json").write_text(json.dumps(stated), encoding="utf-8")
    assert check.main([str(folder), "--offline"]) == 1
    assert "yearly_pct" in capsys.readouterr().out


def test_a_broken_folder_is_a_plain_sentence(check, tmp_path, capsys):
    assert check.main([str(tmp_path)]) == 1
    assert "cannot be read" in capsys.readouterr().out
    folder = _write(tmp_path, _chain(_payloads(3)))
    (folder / "entries.jsonl").write_text('{"kind": "declare"}\n', encoding="utf-8")
    assert check.main([str(folder), "--offline"]) == 1


# ---- the outside timestamps ------------------------------------------------------------------

BITCOIN = bytes.fromhex("0588960d73d71901")
PENDING = bytes.fromhex("83dfe30d2ef90c8e")
CALENDAR = "https://a.pool.opentimestamps.org"


def _pending(url: str = CALENDAR) -> bytes:
    """A receipt as a calendar gives it: append four bytes, hash, wait."""
    inner = bytes([len(url)]) + url.encode()
    return b"\xf0\x04abcd\x08\x00" + PENDING + bytes([len(inner)]) + inner


def _stamp(entry: dict, raw: bytes, at: str = "2027-04-01T22:05:00Z") -> dict:
    return {"seq": entry["seq"], "public_hash": entry["public_hash"], "service": "opentimestamps",
            "receipt": base64.b64encode(raw).decode(), "stamped_at": at}  # fmt: skip


class _Services:
    """A calendar and a block explorer that saw one entry."""

    def __init__(self, entry: dict, *, height: int = 900_000, in_block: bool = True):
        self.commitment = hashlib.sha256(bytes.fromhex(entry["public_hash"]) + b"abcd").digest()
        self.root = hashlib.sha256(self.commitment).digest()
        self.height, self.in_block, self.asked = height, in_block, []
        self.when = datetime(2027, 4, 2, 9, 0, tzinfo=UTC)

    def __call__(self, url: str) -> bytes:
        self.asked.append(url)
        if url == f"{CALENDAR}/timestamp/{self.commitment.hex()}":
            if not self.in_block:
                raise urllib.error.HTTPError(url, 404, "not found", None, None)  # type: ignore[arg-type]
            number, varint = self.height, b""
            while number >= 0x80:
                varint += bytes([number & 0x7F | 0x80])
                number >>= 7
            varint += bytes([number])
            return b"\x08\x00" + BITCOIN + bytes([len(varint)]) + varint
        if url.endswith(f"/block-height/{self.height}"):
            return b"0" * 64
        if url.endswith("/block/" + "0" * 64):
            return json.dumps(
                {"merkle_root": self.root[::-1].hex(), "timestamp": int(self.when.timestamp())}
            ).encode()
        raise urllib.error.URLError("no such place")


def test_a_real_timestamp_is_found_in_bitcoin(check, tmp_path, capsys):
    entries = _chain(_payloads(20))
    services = _Services(entries[-1])
    folder = _write(tmp_path, entries, [_stamp(entries[-1], _pending())])
    assert check.main([str(folder)], get=services) == 0
    out = capsys.readouterr().out
    assert "real, 1 of 1 are in Bitcoin" in out and "Bitcoin block 900000, 2027-04-02" in out
    assert "relies on the timestamp service and a public block explorer" in out
    assert "They cover 20 sessions. The longest wait" in out


def test_a_timestamp_that_is_not_real_is_named(check, tmp_path, capsys):
    entries = _chain(_payloads(20))
    services = _Services(entries[-1])
    services.root = b"\x01" * 32  # the block holds something else
    folder = _write(tmp_path, entries, [_stamp(entries[-1], _pending())])
    assert check.main([str(folder)], get=services) == 1
    assert "is not real" in capsys.readouterr().out
    other = _stamp(entries[-1], _pending()) | {"seq": 3}
    problems, *_ = check.check_stamps(entries, [other], _no_network)
    assert problems == ["the timestamp of entry 3 is for another entry"]
    for raw in (b"QUJD", _pending("https://evil.example.org"), b"\x08" * 2000):
        state, text, _ = check.check_stamp(_stamp(entries[-1], raw), _no_network, 1e18)
        assert state == "wrong", text


def test_a_young_timestamp_waits_and_an_old_one_that_nobody_knows_is_wrong(check):
    entry = _chain(_payloads(2))[-1]
    services = _Services(entry, in_block=False)
    young = datetime.now(UTC).isoformat()
    assert check.check_stamp(_stamp(entry, _pending(), young), services, 1e18)[0] == "waiting"
    old = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    assert check.check_stamp(_stamp(entry, _pending(), old), services, 1e18)[0] == "wrong"


def test_a_service_that_does_not_answer_leaves_the_question_open(check, tmp_path, capsys):
    entries = _chain(_payloads(20))

    def down(url):
        raise urllib.error.URLError("down")

    folder = _write(tmp_path, entries, [_stamp(entries[-1], _pending())])
    assert check.main([str(folder)], get=down) == 2
    assert "NOT CHECKED, 0 of 1" in capsys.readouterr().out
    # the time for the services is over: nothing more is asked
    assert check.check_stamp(_stamp(entries[-1], _pending()), _no_network, 0.0)[0] == "unreachable"
