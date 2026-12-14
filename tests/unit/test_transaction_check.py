"""No write transaction stays open across a network call or slow file work
(REQ-QUAL-RES-5). The check runs over the real source here, so CI fails on a
new one."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.transaction_check import SRC, Checker, check


def _tree(tmp_path: Path, **modules: str) -> Path:
    src = tmp_path / "src"
    package = src / "stonks"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    for name, text in modules.items():
        (package / f"{name}.py").write_text(text)
    return src


def test_no_write_transaction_in_stonks_waits_on_the_network_or_a_file():
    found = check()
    assert not found, "\n".join(map(str, found))


def test_the_check_really_reads_the_transactions():
    assert sum(1 for _ in Checker(SRC).blocks()) > 200


@pytest.mark.parametrize(
    ("imports", "call"),
    [
        ("import requests", "requests.get('https://x')"),
        ("import time", "time.sleep(1)"),
        ("import subprocess", "subprocess.run(['x'])"),
        ("import shutil", "shutil.copytree('a', 'b')"),
        ("from urllib.request import urlopen", "urlopen('https://x')"),
        ("", "open('f')"),
        ("", "path.write_bytes(b'')"),
        ("", "self._broker.submit_order(o)"),
        ("", "source.fetch_prices('A')"),
    ],
)
def test_slow_work_inside_a_transaction_is_found(tmp_path, imports, call):
    code = f"{imports}\ndef save(self, state, path, source, o):\n    with state.transaction():\n"
    [found] = check(_tree(tmp_path, mod=f"{code}        {call}\n"))
    assert found.path == "src/stonks/mod.py" and found.line == 3


def test_slow_work_before_or_after_the_transaction_is_fine(tmp_path):
    code = (
        "import requests\n"
        "def save(state):\n"
        "    body = requests.get('https://x')\n"
        "    with state.transaction():\n"
        "        state.execute('INSERT', [body])\n"
        "    requests.post('https://x')\n"
    )
    assert check(_tree(tmp_path, mod=code)) == []


def test_calls_are_followed_through_methods_and_modules(tmp_path):
    found = check(
        _tree(
            tmp_path,
            far="import requests\ndef tell():\n    requests.post('https://x')\n",
            near=(
                "from stonks.far import tell\n"
                "class Book:\n"
                "    def save(self, state):\n"
                "        with state.transaction():\n"
                "            self._after()\n"
                "    def _after(self):\n"
                "        tell()\n"
            ),
        )
    )
    assert [f.chain for f in found] == [("_after", "tell", "requests.post")]


def test_a_transaction_begun_by_hand_is_checked_up_to_its_commit(tmp_path):
    code = (
        "import time\n"
        "def save(con):\n"
        "    con.execute('BEGIN IMMEDIATE')\n"
        "    {inside}\n"
        "    con.execute('COMMIT')\n"
        "    {after}\n"
    )
    late = _tree(tmp_path / "a", mod=code.format(inside="pass", after="time.sleep(1)"))
    held = _tree(tmp_path / "b", mod=code.format(inside="time.sleep(1)", after="pass"))
    assert check(late) == []
    assert [f.chain for f in check(held)] == [("time.sleep",)]


def test_a_call_that_must_stay_says_why(tmp_path):
    code = (
        "def save(state, path):\n"
        "    with state.transaction():\n"
        "        {note}\n"
        "        path.read_text()\n"
    )
    said = _tree(tmp_path / "a", mod=code.format(note="# transaction-io: a one line file"))
    mute = _tree(tmp_path / "b", mod=code.format(note="# transaction-io:"))
    assert check(said) == []
    assert len(check(mute)) == 1
