"""``stonks chat`` and ``stonks ask``: talk to the assistant from a terminal.

Mounted by :mod:`stonks.cli`. Both are clients of the running app and need
your personal API token in ``STONKS_CLI_TOKEN``, so a chat is the same one
the console shows. :mod:`stonks.terminal` holds the work.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
from typing import TYPE_CHECKING, Any

import typer

from stonks.cli_common import ExitCode, app_client
from stonks.terminal.screen import NoTerminal, PlainPane, is_terminal, read_pipe, use_utf8

if TYPE_CHECKING:
    from stonks.terminal.api import ChatApi
    from stonks.terminal.ask import Question

_SERVER = typer.Option(
    None, "--server", help="the app's URL; default: STONKS_API_URL, then the settings"
)
_WORDS = typer.Argument(None, metavar="[QUESTION]...", help="the question, or - to read a pipe")


def _connect(url: str, token: str) -> ChatApi:
    """The client of the app (the seam the tests replace)."""
    from stonks.terminal.api import ChatApi

    return ChatApi(url, token=token)


def _fail(message: str, code: ExitCode) -> typer.Exit:
    typer.echo(message, err=True)
    return typer.Exit(code=code)


def _question(words: list[str]) -> str:
    """The question from the words, the pipe, or both with a ``-``."""
    from stonks.terminal.api import MAX_MESSAGE
    from stonks.terminal.clean import clean

    given = " ".join(w for w in words if w != "-")
    if not words or "-" in words:
        if is_terminal(sys.stdin):
            raise _fail('Write a question: stonks ask "How is my portfolio?"', ExitCode.USAGE)
        given = "\n\n".join(filter(None, [given, read_pipe(sys.stdin.buffer)]))
    text = clean(given).strip()
    if not text:
        raise _fail("The question is empty.", ExitCode.USAGE)
    if len(text) > MAX_MESSAGE:
        raise _fail(
            f"The question has {len(text):,} characters. {MAX_MESSAGE:,} fit in one.",
            ExitCode.USAGE,
        )
    return text


def ask(
    question: list[str] | None = _WORDS,
    chat: str | None = typer.Option(None, "--chat", help="ask in this chat; default: a new one"),
    model: str | None = typer.Option(None, "--model", help="the model; default: the app's"),
    read_only: bool = typer.Option(
        False, "--read-only", help="offer the assistant nothing that changes anything"
    ),
    as_json: bool = typer.Option(False, "--json", help="print one JSON object, nothing else"),
    server: str | None = _SERVER,
) -> None:
    """Ask the assistant one question and print the answer.

    In a pipe the answer alone goes to stdout, as Markdown, and the steps to
    stderr. Exits with 0 when it answered, 1 when it did not, 2 for a wrong
    call and 4 when the answer waits for a yes, which only the console takes.

        stonks ask "How is my portfolio today?"
        type notes.txt | stonks ask "What does this say about risk?" -
    """
    from stonks.terminal.ask import Question

    if chat is not None and read_only:
        raise _fail("--read-only is for a new chat. Leave out --chat.", ExitCode.USAGE)
    use_utf8(sys.stdout, sys.stderr)
    asked = Question(_question(question or []), chat, model, read_only)
    api = app_client(server, _connect, whose="your")
    code = asyncio.run(_ask(api, asked, as_json=as_json))
    raise typer.Exit(code=code)


async def _ask(api: ChatApi, question: Question, *, as_json: bool) -> ExitCode:
    from stonks.terminal.api import ApiError
    from stonks.terminal.ask import Asking, JsonSink, PageSink, PipeSink, exit_code

    pane: Any = PlainPane(sys.stdout)
    blocks = True
    if as_json:
        sink: Any = JsonSink(sys.stdout)
    elif is_terminal(sys.stdout):
        with contextlib.suppress(NoTerminal):
            from stonks.terminal.prompt import TtyPane, draws_blocks, open_output

            output = open_output()
            pane, blocks = TtyPane(output), draws_blocks(output)
        sink = PageSink(pane, api.base_url, blocks=blocks)
    else:
        sink = PipeSink(sys.stdout, PlainPane(sys.stderr), api.base_url)
    async with api:
        try:
            return await Asking(api, question, sink, pane.show, pane.width()).run()
        except ApiError as error:
            pane.show([])
            typer.echo(str(error), err=True)
            return exit_code(error)


def chat(
    chat: str | None = typer.Option(None, "--chat", help="open this chat (its id)"),
    last: bool = typer.Option(False, "--continue", "-c", help="open the chat you used last"),
    model: str | None = typer.Option(None, "--model", help="the model for this chat"),
    server: str | None = _SERVER,
) -> None:
    """Talk to the assistant. The chats are the ones the console shows.

    Type /help inside for the commands and keys. Ctrl+C stops an answer and
    keeps the chat. A change or an order is never confirmed here: the chat
    shows the console page that takes your yes."""
    refusal = "stonks chat needs a terminal. In a script or a pipe use: stonks ask"
    if not (is_terminal(sys.stdin) and is_terminal(sys.stdout)):
        raise _fail(refusal, ExitCode.USAGE)
    if chat is not None and last:
        raise _fail("Give --chat or --continue, not both.", ExitCode.USAGE)
    from stonks.terminal.prompt import ChatPrompt

    api = app_client(server, _connect, whose="your")
    try:
        prompt = ChatPrompt()
    except NoTerminal:
        raise _fail(refusal, ExitCode.USAGE) from None
    code = asyncio.run(_chat(api, prompt, chat, last=last, model=model))
    raise typer.Exit(code=code)


async def _chat(
    api: ChatApi, prompt: Any, chat: str | None, *, last: bool, model: str | None
) -> ExitCode:
    from stonks.terminal.api import ApiError
    from stonks.terminal.ask import exit_code
    from stonks.terminal.chat import Chat

    async with api:
        talk = Chat(api, prompt, blocks=prompt.blocks)
        try:
            await talk.start(chat, last=last, model=model)
        except ApiError as error:
            await talk.close()
            await prompt.written()
            typer.echo(str(error), err=True)
            return exit_code(error)
        before: list[str] = []
        with contextlib.suppress(ApiError):
            before = list(reversed(await api.sent_before()))
        try:
            await prompt.run(talk, before)
        finally:
            await talk.close()
            await prompt.written()
    return ExitCode.OK


def register(app: typer.Typer) -> None:
    app.command("chat")(chat)
    app.command("ask")(ask)
