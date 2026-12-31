"""Pipes, live lines and the Windows, Unix and plain terminals
(REQ-API-CLI-20, REQ-API-CLI-24)."""

from __future__ import annotations

import io

import pytest

from stonks.terminal import screen
from stonks.terminal.layout import plain
from stonks.terminal.screen import PlainPane, Progress, is_terminal, read_pipe, use_utf8

GREEK = "Πώς πάει το χαρτοφυλάκιο;"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_a_pipe_is_read_whoever_wrote_it(encoding: str) -> None:
    assert read_pipe(io.BytesIO(GREEK.encode(encoding))) == GREEK


def test_an_old_code_page_is_read_as_the_console_writes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(screen, "_console_encoding", lambda: "cp737")
    assert read_pipe(io.BytesIO("Ανάλυση".encode("cp737"))) == "Ανάλυση"


def test_the_console_encoding_is_one_python_knows() -> None:
    "".encode(screen._console_encoding())  # pyright: ignore[reportPrivateUsage]


def test_greek_goes_into_a_pipe_of_an_old_code_page() -> None:
    raw = io.BytesIO()
    pipe = io.TextIOWrapper(raw, encoding="cp1252")
    use_utf8(pipe, None)
    PlainPane(pipe).write([[("", GREEK)]])
    assert raw.getvalue().decode("utf-8").rstrip() == GREEK


def test_a_plain_pane_writes_no_live_line_and_no_codes() -> None:
    out = io.StringIO()
    pane = PlainPane(out)
    pane.show([("accent", "Reading")])
    pane.write([[("strong", "Done"), ("dim", "  ")], []])
    assert out.getvalue() == "Done\n\n"


def test_a_closed_stream_is_no_terminal() -> None:
    out = io.StringIO()
    out.close()
    assert not is_terminal(out) and not is_terminal(None)


def test_the_progress_counts_the_seconds_of_each_state() -> None:
    now = [0.0]
    progress = Progress(lambda: now[0])
    assert progress.line(80) == []
    progress.set("Reading prices")
    assert plain(progress.line(80)) == "Reading prices"
    now[0] = 12.0
    progress.set("Reading prices")
    assert plain(progress.line(80)) == "Reading prices, 12 s"
    assert plain(progress.line(16)) == "Reading p…, 12 s"
    progress.set("Writing")
    assert plain(progress.line(80)) == "Writing"
