"""Markup in streamed model text (design section 6.2, CHAT-TOOL-13, CHAT-STREAM-7).

Some local models write their reasoning inline (``<think>...</think>``) or
their tool calls as text (``<tool_call>{json}</tool_call>``,
``<function=name>{json}</function>``, Qwen's ``<|tool_call|>`` and fenced
``tool_code`` blocks) instead of using the API's fields. Raw markup must
never reach the person.

:class:`StreamSplitter` reads text deltas and yields what is safe to show,
reasoning, and complete tool-call blocks. It holds back any tail that could
still become a marker, so a marker split across deltas never leaks.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

THINK_OPEN = "<think>"
THINK_CLOSE = "</think>"

#: (opening marker, closing marker) of tool-call blocks written as text.
TOOL_MARKERS: tuple[tuple[str, str], ...] = (
    ("<tool_call>", "</tool_call>"),
    ("<|tool_call|>", "<|/tool_call|>"),
    ("<function=", "</function>"),
    ("```tool_code", "```"),
    ("```tool_call", "```"),
)

_OPENERS = (THINK_OPEN, *(m[0] for m in TOOL_MARKERS))


@dataclass(frozen=True)
class Piece:
    kind: Literal["text", "reasoning", "tool_markup"]
    text: str


@dataclass
class StreamSplitter:
    """Feed deltas; read safe pieces. Call :meth:`end` after the last delta."""

    _buf: str = ""
    _mode: Literal["text", "think", "tool"] = "text"
    _closer: str = ""
    _opener: str = ""
    blocks: list[str] = field(default_factory=list[str])

    def feed(self, delta: str) -> list[Piece]:
        self._buf += delta
        return self._drain(final=False)

    def end(self) -> list[Piece]:
        out = self._drain(final=True)
        if self._buf:
            if self._mode == "think":
                out.append(Piece("reasoning", self._buf))
            elif self._mode == "tool":
                # an unclosed tool block is dropped from the visible text
                self.blocks.append(self._opener + self._buf)
                out.append(Piece("tool_markup", self._opener + self._buf))
            else:
                out.append(Piece("text", self._buf))
            self._buf = ""
        return out

    def _drain(self, *, final: bool) -> list[Piece]:
        out: list[Piece] = []
        while self._buf:
            if self._mode == "text":
                idx, opener = _find_opener(self._buf)
                if idx < 0:
                    keep = 0 if final else _possible_prefix(self._buf)
                    emit = self._buf[: len(self._buf) - keep]
                    if emit:
                        out.append(Piece("text", emit))
                    self._buf = self._buf[len(self._buf) - keep :]
                    return out
                if idx:
                    out.append(Piece("text", self._buf[:idx]))
                self._buf = self._buf[idx + len(opener) :]
                if opener == THINK_OPEN:
                    self._mode, self._closer = "think", THINK_CLOSE
                else:
                    self._mode = "tool"
                    self._opener = opener
                    self._closer = dict(TOOL_MARKERS)[opener]
                continue
            end = self._buf.find(self._closer)
            if end < 0:
                if self._mode == "think":
                    keep = 0 if final else _suffix_overlap(self._buf, self._closer)
                    emit = self._buf[: len(self._buf) - keep]
                    if emit:
                        out.append(Piece("reasoning", emit))
                    self._buf = self._buf[len(self._buf) - keep :]
                return out
            body = self._buf[:end]
            self._buf = self._buf[end + len(self._closer) :]
            if self._mode == "think":
                if body:
                    out.append(Piece("reasoning", body))
            else:
                block = self._opener + body + self._closer
                self.blocks.append(block)
                out.append(Piece("tool_markup", block))
            self._mode = "text"
        return out


def _find_opener(text: str) -> tuple[int, str]:
    best, which = -1, ""
    for opener in _OPENERS:
        i = text.find(opener)
        if i >= 0 and (best < 0 or i < best):
            best, which = i, opener
    return best, which


def _possible_prefix(text: str) -> int:
    """Length of the longest tail of ``text`` that starts some opener."""
    longest = 0
    for opener in _OPENERS:
        longest = max(longest, _suffix_overlap(text, opener))
    return longest


def _suffix_overlap(text: str, marker: str) -> int:
    for size in range(min(len(text), len(marker) - 1), 0, -1):
        if marker.startswith(text[-size:]):
            return size
    return 0


_FUNCTION_NAME = re.compile(r"^<function=([A-Za-z0-9_\-]+)>")


def parse_tool_block(block: str) -> tuple[str, dict[str, Any]] | None:
    """``(name, arguments)`` of a complete tool-call block, or None."""
    m = _FUNCTION_NAME.match(block)
    if m:
        body = block[m.end() :].removesuffix("</function>").strip()
        args = _loads(body)
        return (m.group(1), args) if isinstance(args, dict) else None
    for opener, closer in TOOL_MARKERS:
        if block.startswith(opener):
            body = block[len(opener) :].removesuffix(closer).strip()
            data = _loads(body)
            if isinstance(data, dict):
                name = data.get("name") or (data.get("function") or {}).get("name")
                args = data.get("arguments", data.get("parameters", {}))
                if isinstance(args, str):
                    args = _loads(args)
                if isinstance(name, str) and isinstance(args, dict):
                    return name, args
            return None
    return None


def _loads(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def split_text(text: str) -> tuple[str, str, list[str]]:
    """A whole text at once: ``(visible, reasoning, tool blocks)``."""
    splitter = StreamSplitter()
    pieces = splitter.feed(text) + splitter.end()
    visible = "".join(p.text for p in pieces if p.kind == "text")
    reasoning = "".join(p.text for p in pieces if p.kind == "reasoning")
    return visible, reasoning, list(splitter.blocks)


#: Longest a model-written title or label may be (CHAT-MSG-12).
LABEL_MAX = 80

_IMAGE_OR_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_TAG = re.compile(r"<[^>]*>")
_MARKS = re.compile(r"[*_`#>~|\[\]\"]+")


def plain_label(text: str, limit: int = LABEL_MAX) -> str:
    """A model-written title or label as plain words (CHAT-MSG-12): links
    and images keep only their text, HTML tags and markdown marks go,
    space collapses, a closing dot goes, and the result is at most
    ``limit`` characters. The console shows it as text either way: this
    keeps the stored value clean for every other reader too."""
    out = _IMAGE_OR_LINK.sub(r"\1", text)
    out = _TAG.sub(" ", out)
    out = _MARKS.sub(" ", out)
    out = " ".join(out.split())[: min(limit, LABEL_MAX)]
    return out.rstrip(" .")
