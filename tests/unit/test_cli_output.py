"""What ``stonks`` prints and where: results and ``--json`` on stdout,
errors, logs and progress on stderr, color only for a terminal, and never a
color without its word (REQ-API-CLI-4, 5, 6, 16). The commands come from the
real command tree and the source, so a new command is covered too."""

from __future__ import annotations

import ast
import importlib
import io
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from typer.testing import CliRunner

from stonks import cli, cli_common
from tests.unit.test_cli_bad_options import GOOD
from tools.cli_parity import READS, commands

SRC = Path(cli.__file__).parent
MODULES = [
    *sorted(SRC.glob("cli*.py")),
    SRC / "ops" / "commands.py",
    SRC / "universes" / "commands.py",
]

#: Commands that only read and print no list or record: their output is a
#: file, a check or one calculation.
NOT_A_LIST = {
    "report": "writes an HTML file",
    "lab ic": "writes JSON to a file with --json FILE",
    "lab importance": "writes JSON to a file with --json FILE",
    "factors tearsheet": "writes JSON to a file with --json FILE",
    "factors dataset": "writes a data file",
    "record preview": "writes the public files into a folder",
    "tax pack": "writes a ZIP",
    "backup check-restore": "a check with an exit code",
    "audit filed-facts": "a check with an exit code, misses go to --misses-csv",
    "ideas check": "a check with an exit code",
    "backup offsite keygen": "prints one key",
    "audit filing-review draw": "writes a review sheet",
    "audit filing-review score": "a check with an exit code",
    "audit source-compare": "a check with an exit code, JSON to a file with --json FILE",
    "audit sample-check": "a check with an exit code, JSON to a file with --json FILE",
    "factors ranktest-verify": "a check with an exit code, JSON to a file with --json FILE",
}


def _json_flag(command: Any) -> Any:
    return next((p for p in command.params if "--json" in p.opts and p.is_flag), None)


def test_every_list_or_show_command_offers_json():
    tree = commands()
    assert set(NOT_A_LIST) <= READS
    missing = [n for n in sorted(READS - set(NOT_A_LIST)) if _json_flag(tree[n]) is None]
    assert missing == []


# ---- stdout is JSON and nothing else --------------------------------------------------


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory) -> str:
    """A migrated data folder with the starter strategies."""
    root = tmp_path_factory.mktemp("cli-output")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("STONKS_DATA_DIR", str(root))
        patch.setattr(importlib.import_module("stonks.env_secrets"), "load_env", lambda: None)
        for line in (["db", "init"], ["starter", "install"]):
            assert CliRunner().invoke(cli.app, line).exit_code == 0
    return str(root)


@pytest.fixture
def shell(data_dir, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("STONKS_DATA_DIR", data_dir)
    monkeypatch.chdir(tmp_path)
    for name in ("NO_COLOR", "FORCE_COLOR", "PY_COLORS", "GITHUB_ACTIONS", "TTY_COMPATIBLE"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "x").write_text("date,symbol\n", encoding="utf-8")
    monkeypatch.setattr(importlib.import_module("stonks.env_secrets"), "load_env", lambda: None)


#: A value that finds something in the starter data.
FOUND = {
    "strategy_id": "starter_etf_trend",
    "portfolio": "pf_default",
    "user": "u_owner",
    "factor_id": "mom_12_1",
    "expression": "$close/Ref($close,20)-1",
    "structure": "long_call",
    "version": "1",
}
#: They ask a vendor, the running app or the bucket.
NEEDS_A_NETWORK = {"ingest exchanges", "ops status", "backup offsite list"}
WITH_JSON = sorted(READS - set(NOT_A_LIST) - NEEDS_A_NETWORK)


def _args(name: str, command: Any) -> list[str]:
    options: list[str] = []
    positional: list[str] = []
    for param in command.params:
        if not param.required:
            continue
        value = FOUND.get(param.name) or GOOD.get(param.name) or "x"
        if param.opts[0].startswith("-"):
            options += [param.opts[0], value]
        else:
            positional.append(value)
    return [*name.split(), *options, "--json", *positional]


@pytest.mark.parametrize("name", WITH_JSON)
def test_json_is_the_only_thing_on_stdout(shell, name):
    result = CliRunner().invoke(cli.app, _args(name, commands()[name]))
    assert result.exception is None or isinstance(result.exception, SystemExit), result.output
    if result.stdout.strip():
        if name == "live journal":  # one event per line
            for line in result.stdout.splitlines():
                json.loads(line)
        else:
            json.loads(result.stdout)
    else:
        assert result.exit_code != 0 or name == "live journal", "no JSON and no error"
        assert result.stderr.strip()


def test_most_commands_answer_on_the_starter_data(shell):
    """The sweep above would also pass with nothing but refusals."""
    lines = ["registry list", "registry show starter_etf_trend", "users list", "halts list"]
    lines += ["settings list", "db info", "pnl", "screener metrics", "factors list", "tax settings"]
    for line in lines:
        result = CliRunner().invoke(cli.app, [*line.split(), "--json"])
        if "no strategy" in result.stderr:
            continue
        assert result.exit_code == 0, (line, result.output)
        assert json.loads(result.stdout) is not None


def test_an_empty_list_is_an_empty_json_list(shell):
    result = CliRunner().invoke(cli.app, ["tickets", "list", "--json"])
    assert json.loads(result.stdout) == []


@dataclass(frozen=True)
class _Row:
    day: date
    score: float
    facts: Any


def test_print_json_writes_plain_text(capsys):
    cli_common.print_json([_Row(date(2026, 1, 2), float("nan"), MappingProxyType({"a": [1]}))])
    out = capsys.readouterr().out
    assert json.loads(out) == [{"day": "2026-01-02", "score": None, "facts": {"a": [1]}}]


def test_schedule_lists_are_json_too(capsys):
    from stonks.scheduling import __main__ as schedule

    parsed = schedule._parser().parse_args(["runs", "--json"])
    assert parsed.json is True
    assert schedule._parser().parse_args(["next", "--json"]).json is True


# ---- errors and logs go to stderr -----------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "registry show nope",
        "registry history nope",
        "registry promote nope",
        "golive check nope",
        "factors check $close+",
        "reconcile show nope",
        "universe show nope",
        "live stage show nope",
        "backup verify nope",
        "registry swap-check nope 1",
        "tickets show nope",
        "registry list --status nope",
    ],
)
def test_an_error_is_on_stderr_only(shell, line):
    result = CliRunner().invoke(cli.app, line.split())
    assert result.exit_code in (1, 2)
    assert result.stdout == ""
    assert result.stderr.strip()


def test_the_entry_points_own_errors_are_on_stderr(monkeypatch, capsys):
    from stonks.store.lake import LakeLocked

    def run() -> None:
        raise LakeLocked(Path("lake.duckdb"))

    monkeypatch.setattr(cli, "app", run)
    with pytest.raises(SystemExit):
        cli.main()
    out, err = capsys.readouterr()
    assert out == "" and "running app" in err


def test_log_lines_go_to_stderr_during_a_command(capsys):
    from stonks.logging import configure_logging, get_logger, logs_to_stderr

    configure_logging()
    logger = get_logger("tests.cli_output")
    logs_to_stderr()
    try:
        logger.warning("during")
    finally:
        logs_to_stderr(False)
    logger.warning("after")
    out, err = capsys.readouterr()
    assert "during" in err and "during" not in out
    assert "after" in out


def _blocks(tree: ast.AST) -> Iterator[list[ast.stmt]]:
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(node, field, None)
            if isinstance(block, list):
                yield block


#: A failed check is the command's result, so its verdict is on stdout.
_VERDICTS = ("UNHEALTHY", "FAIL", "print_json(", "app.done(")


def test_a_message_right_before_a_failing_exit_goes_to_stderr():
    wrong: list[str] = []
    for path in MODULES:
        for block in _blocks(ast.parse(path.read_text(encoding="utf-8"))):
            for said, then in zip(block, block[1:], strict=False):
                end = ast.unparse(then)
                if not end.startswith("raise typer.Exit(") or end.startswith("raise typer.Exit()"):
                    continue
                text = ast.unparse(said)
                prints = text.startswith(("console.print(", "print(", "typer.echo("))
                if prints and "err=True" not in text and not any(v in text for v in _VERDICTS):
                    wrong.append(f"{path.name}:{said.lineno}")
    assert wrong == []


def test_no_module_makes_its_own_console():
    """One console, so the stream and color rules hold everywhere."""
    own = [
        p.name
        for p in MODULES
        if p.name != "cli_common.py" and "rich.console" in p.read_text(encoding="utf-8")
    ]
    assert own == []


# ---- color ----------------------------------------------------------------------------

_COLOR_CODE = re.compile(r"\x1b\[[0-9;]*m")


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _healthless(monkeypatch, *, terminal: bool) -> str:
    """Stdout of a command that prints in color, as a person sees it. The
    clock is a minute off, so the report has a failed check."""
    monkeypatch.setattr("stonks.ops.clock_check.clock_offset", lambda server: 60.0)
    out = _Terminal() if terminal else io.StringIO()
    monkeypatch.setattr("rich.console.detect_legacy_windows", lambda: False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.argv", ["stonks", "health", "--tickers", "AAPL.US"])
    with pytest.raises(SystemExit):
        cli.main()
    return out.getvalue()


def test_a_terminal_gets_color(shell, monkeypatch):
    assert "\x1b[31m" in _healthless(monkeypatch, terminal=True)


def test_no_color_turns_color_off_and_keeps_the_words(shell, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    text = _healthless(monkeypatch, terminal=True)
    colors = {c for c in _COLOR_CODE.findall(text) if re.search(r"[\[;](3|4|9|10)[0-7]", c)}
    assert colors == set()
    assert "UNHEALTHY" in text and "FAIL" in text


def test_a_pipe_gets_no_color(shell, monkeypatch):
    text = _healthless(monkeypatch, terminal=False)
    assert "\x1b" not in text
    assert "UNHEALTHY" in text


# ---- a status is a word ---------------------------------------------------------------

_COLORS = "red|green|yellow|cyan|magenta|blue|dim"
_SPAN = re.compile(rf"\[({_COLORS}|\{{[^}}]*\}})\](.*?)\[/(?:{_COLORS}|\{{[^}}]*\}})?\]", re.S)


def _texts(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Every string of a module. An f-string keeps ``{expression}``."""
    inside: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                inside.add(id(value))
                if isinstance(value, ast.FormattedValue):
                    parts.append("{" + ast.unparse(value.value).replace("}", ")") + "}")
                elif isinstance(value, ast.Constant):
                    parts.append(str(value.value))
            yield node.lineno, "".join(parts)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in inside
        ):
            yield node.lineno, node.value


def _colored(tree: ast.AST) -> Iterator[tuple[int, str, str, str]]:
    for line, text in _texts(tree):
        for tag, shown in _SPAN.findall(text):
            yield line, text, tag, shown


def test_colored_text_always_holds_a_word():
    wrong = [
        f"{path.name}:{line}: {shown!r}"
        for path in MODULES
        for line, _, _, shown in _colored(ast.parse(path.read_text(encoding="utf-8")))
        if not re.search(r"[A-Za-z]{2}", shown)
    ]
    assert wrong == []


def test_a_color_picked_at_run_time_comes_with_the_status_word():
    """``[{color}]...`` says something, so the same line names the status."""
    wrong = [
        f"{path.name}:{line}: {text!r}"
        for path in MODULES
        for line, text, tag, _ in _colored(ast.parse(path.read_text(encoding="utf-8")))
        if tag.startswith("{") and not re.search(r"status|verdict", text)
    ]
    assert wrong == []


def test_two_outcomes_never_differ_by_color_alone():
    wrong: list[str] = []
    for path in MODULES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.IfExp):
                choices = [node.body, node.orelse]
            elif isinstance(node, ast.Dict):
                choices = node.values
            else:
                continue
            said = [
                c.value for c in choices if isinstance(c, ast.Constant) and isinstance(c.value, str)
            ]
            marked = [s for s in said if _SPAN.search(s)]
            plain = [_SPAN.sub(r"\2", s) for s in marked]
            if len(set(plain)) != len(plain):
                wrong.append(f"{path.name}:{node.lineno}")
    assert wrong == []


def test_a_style_argument_is_only_for_errors():
    """``style=`` colors a whole line, so only an error sentence takes it."""
    for path in MODULES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and any(k.arg == "style" for k in node.keywords):
                assert ast.unparse(node.func) == "err_console.print", f"{path.name}:{node.lineno}"
