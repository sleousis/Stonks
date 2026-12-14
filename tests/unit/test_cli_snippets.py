"""The guides' ``stonks`` commands match the real CLI (REQ-API-DOCS-11)."""

from __future__ import annotations

import typer

from tools import cli_snippets as cs


def _tree():
    app = typer.Typer(add_completion=False)
    ingest = typer.Typer()
    app.add_typer(ingest, name="ingest")

    @app.callback()
    def root(as_admin: str = typer.Option("", "--as"), quiet: bool = False) -> None: ...

    @ingest.command("prices")
    def prices(tickers: str = typer.Option("", "--tickers"), since: str = "") -> None: ...

    @ingest.command("macro")
    def macro() -> None: ...

    @app.command("health")
    def health(notify: bool = typer.Option(False, "--notify", "-n")) -> None: ...

    @app.command(
        "schedule", context_settings={"allow_extra_args": True, "ignore_unknown_options": True}
    )
    def schedule(ctx: typer.Context) -> None: ...

    return typer.main.get_command(app)


def _problems(text: str) -> list[str]:
    tree = _tree()
    return [p.message for s in cs.extract(text, "guide.md") for p in cs.check(s, tree)]


def test_a_matching_command_passes():
    text = "```bash\nuv run stonks ingest prices --tickers AAPL.US --since 2025-01-01\n```\n"
    assert _problems(text) == []


def test_a_renamed_option_fails_and_names_it():
    problems = _problems("```bash\nuv run stonks ingest prices --ticker AAPL.US\n```\n")
    assert problems == ["`stonks ingest prices` has no option `--ticker`"]


def test_an_unknown_subcommand_fails():
    assert _problems("Run `stonks ingest price --tickers X`.") == [
        "`stonks ingest` has no command `price`"
    ]


def test_inline_code_in_prose_is_checked():
    assert _problems("Then `stonks health --notfy` opens the halt.") == [
        "`stonks health` has no option `--notfy`"
    ]


def test_placeholders_brackets_and_alternatives_pass():
    text = (
        "```bash\n"
        "stonks ingest prices [--tickers ...] [--since YYYY-MM-DD]\n"
        "stonks ingest prices|macro\n"
        "stonks health [-n|--notify]\n"
        "stonks ingest prices --tickers=AAPL.US\n"
        "$ stonks health --help\n"
        "STONKS_DATA_DIR=/x uv run stonks health\n"
        "```\n"
    )
    assert _problems(text) == []


def test_options_of_the_program_itself_come_before_the_command():
    assert _problems("`stonks --as ann@example.com health --notify`") == []
    assert _problems("`stonks --quiet --as=ann@example.com health --notify`") == []
    assert _problems("`stonks --as ann@example.com health --bad`") == [
        "`stonks health` has no option `--bad`"
    ]
    assert _problems("`stonks --who ann@example.com health`") == ["`stonks` has no option `--who`"]


def test_an_unknown_alternative_fails():
    assert _problems("`stonks ingest prices|macros`") == ["`stonks ingest` has no command `macros`"]


def test_pass_through_commands_check_only_their_name():
    assert _problems("`stonks schedule run-now --anything`") == []


def test_other_programs_and_words_are_not_commands():
    text = (
        "```bash\n"
        "wsl --install --name stonks --no-launch\n"
        "stonks-deploy status --json\n"
        "uv run pytest -k stonks\n"
        "```\n"
        "The stonks app, and `stonks.cli:main`.\n"
    )
    assert cs.extract(text) == []


def test_a_continued_line_is_one_command():
    text = "```bash\nuv run stonks ingest prices \\\n  --tickers AAPL.US \\\n  --nope\n```\n"
    snippets = cs.extract(text)
    assert len(snippets) == 1 and snippets[0].line == 2
    assert _problems(text) == ["`stonks ingest prices` has no option `--nope`"]


def test_a_shell_pipe_or_comment_ends_the_command():
    text = "```bash\nstonks health --notify | tee out.txt --bogus  # --also\n```\n"
    assert _problems(text) == []


def test_the_report_names_file_and_line(tmp_path):
    guide = tmp_path / "guide.md"
    guide.write_text("intro\n\n`stonks health --bad`\n", encoding="utf-8")
    problems = cs.scan([guide], _tree(), root=tmp_path)
    assert [str(p) for p in problems] == [
        "guide.md:3: `stonks health` has no option `--bad` in `stonks health --bad`"
    ]


def test_main_exits_1_on_a_problem_and_0_when_clean(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cs, "stonks_command", _tree)
    bad = tmp_path / "bad.md"
    bad.write_text("`stonks health --bad`\n", encoding="utf-8")
    good = tmp_path / "good.md"
    good.write_text("`stonks health --notify`\n", encoding="utf-8")
    assert cs.main([str(bad)]) == 1
    assert cs.main([str(good)]) == 0
    assert "all match" in capsys.readouterr().out


def test_the_repository_guides_match_the_cli():
    """The same check CI runs in the lint job."""
    problems = cs.scan(cs.guide_paths(), cs.stonks_command())
    assert not problems, "\n".join(map(str, problems))
