"""Untrusted text, made safe to write to a terminal.

An answer can quote a news article or a filing, and a chat title or a label
can come from another person. A terminal obeys control codes in all of it:
they can clear the screen, rewrite a price that is already printed, change
the window title, write to the clipboard or hide where a link goes. So every
text goes through here before it is written. Codes are removed whole, also
when a stream cuts one into pieces.

What stays: every printed character of any script, new lines and tabs, and
the joiners emoji and some scripts need. A carriage return becomes a new
line, so nothing can overwrite a line. A code that never ends stops at the
end of its line, so it cannot hide what follows.
"""

from __future__ import annotations

import re

from stonks.core.text import capped, one_line

#: The first character of anything that is not plain text.
_ODD = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u061c\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f"
    "\ufeff\ud800-\udfff"
    "\U000e0000-\U000e007f]"
)
_ESC = "\x1b"
_BEL = "\x07"
#: A string code (a title, a link, the clipboard) longer than this is broken.
_MAX_STRING = 4096
_NEW_LINES = "\r\u2028\u2029"

#: What follows ESC, and the one character form of the same opener.
_CSI = ("[", "\x9b")
_STRINGS = ("]PX^_", "\x9d\x90\x98\x9e\x9f")
_STRING_END = "\x9c"


class Cleaner:
    """Cleans one stream. It remembers a code that is not finished yet."""

    def __init__(self) -> None:
        #: "" text, "esc" after ESC, "charset" after ESC and an intermediate,
        #: "csi", "string", or "string-esc" after an ESC inside a string.
        self._state = ""
        self._length = 0
        self._after_return = False

    def feed(self, text: str) -> str:
        """The printable part of ``text``, the next piece of the stream."""
        if not self._state and not self._after_return and not _ODD.search(text):
            return text
        return "".join(self._one(ch) for ch in text)

    def _one(self, ch: str) -> str:
        after_return, self._after_return = self._after_return, False
        if after_return and ch == "\n":
            return ""  # the second half of \r\n
        if not self._state:
            return self._plain(ch)
        if ch in "\n\r":  # a code never reaches over the end of a line
            self._state = ""
            return self._plain(ch)
        return self._inside(ch)

    def _plain(self, ch: str) -> str:
        if ch in "\n\t" or not _ODD.match(ch):
            return ch
        if ch in _NEW_LINES:
            self._after_return = ch == "\r"
            return "\n"
        if ch == _ESC:
            self._state = "esc"
        elif ch == _CSI[1]:
            self._state = "csi"
        elif ch in _STRINGS[1]:
            self._open_string()
        elif "\ud800" <= ch <= "\udfff":
            return "\ufffd"
        return ""

    def _open_string(self) -> None:
        self._state, self._length = "string", 0

    def _inside(self, ch: str) -> str:
        match self._state:
            case "esc":
                self._state = ""
                if ch == _CSI[0]:
                    self._state = "csi"
                elif ch in _STRINGS[0]:
                    self._open_string()
                elif " " <= ch <= "/":
                    self._state = "charset"
                elif not "0" <= ch <= "~":
                    return self._plain(ch)
            case "charset":
                if not " " <= ch <= "/":
                    self._state = ""
                    if not "0" <= ch <= "~":
                        return self._plain(ch)
            case "csi":
                if "@" <= ch <= "~":
                    self._state = ""
                elif not " " <= ch <= "?":  # broken: this is text again
                    self._state = ""
                    return self._plain(ch)
            case _:
                return self._inside_string(ch)
        return ""

    def _inside_string(self, ch: str) -> str:
        self._length += 1
        ended = ch in (_BEL, _STRING_END) or (self._state == "string-esc" and ch == "\\")
        if ended or self._length > _MAX_STRING:
            self._state = ""
        else:
            self._state = "string-esc" if ch == _ESC else "string"
        return ""


def clean(text: object) -> str:
    """``text`` without control codes. New lines and tabs stay."""
    return Cleaner().feed(str(text))


def clean_line(text: object, limit: int | None = None) -> str:
    """One line of ``text`` for a label, cut to ``limit``. ``None`` is empty."""
    if text is None:
        return ""
    flat = clean(text)
    return one_line(flat) if limit is None else capped(flat, limit)
