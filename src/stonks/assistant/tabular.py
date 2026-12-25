"""CSV attachments as a short table for the model (CHAT-ATT-17).

A CSV is read with the standard library's reader. The model gets one line
with the row and column counts, the header row and the first ``max_rows``
data rows, cut to ``max_columns`` columns, and a "truncated" note when rows
or columns were left out. Every row is counted, so the count is exact.

The bytes must be UTF-8 (a byte order mark is dropped). Anything else is
refused with the place of the first bad byte: the encoding is never
guessed, because a wrong guess turns numbers and names into other text
without a sign.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass

#: Separators the reader may pick from the first lines.
SEPARATORS = ",;\t|"
#: Characters of the file the separator is read from.
SAMPLE_CHARS = 16_384


class EncodingProblem(ValueError):
    """The bytes are not UTF-8. ``position`` is the first bad byte, from 0."""

    def __init__(self, position: int) -> None:
        super().__init__(f"not UTF-8 at byte {position + 1}")
        self.position = position


class TableProblem(ValueError):
    """The reader could not split the text into rows (a cell over the
    reader's limit, for one). The file then reaches the model as text."""


def decode_utf8(data: bytes) -> str:
    """The text of ``data``, or :class:`EncodingProblem` when it is not UTF-8."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise EncodingProblem(exc.start) from None


@dataclass(frozen=True)
class CsvSummary:
    header: list[str]
    sample: list[list[str]]
    rows: int
    columns: int
    shown_columns: int

    @property
    def shown_rows(self) -> int:
        return len(self.sample)

    @property
    def truncated(self) -> bool:
        return self.shown_rows < self.rows or self.shown_columns < self.columns

    def as_text(self) -> str:
        # the counts and the notes come first: a long table may be cut at the end
        lines = [f"CSV table: {self.rows} data rows, {self.columns} columns."]
        if self.shown_rows < self.rows:
            lines.append(
                f"[truncated: the first {self.shown_rows} of {self.rows} data rows are shown]"
            )
        if self.shown_columns < self.columns:
            lines.append(
                f"[truncated: the first {self.shown_columns} of {self.columns} columns are shown]"
            )
        if self.header or self.sample:
            out = io.StringIO()
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(self.header)
            writer.writerows(self.sample)
            lines.append(out.getvalue().rstrip("\n"))
        return "\n".join(lines) + "\n"

    def meta(self) -> dict[str, object]:
        return {"rows": self.rows, "columns": self.columns, "truncated": self.truncated}


def _separator(text: str) -> str:
    try:
        return csv.Sniffer().sniff(text[:SAMPLE_CHARS], delimiters=SEPARATORS).delimiter
    except csv.Error:
        return ","


def summarize(data: bytes, *, delimiter: str | None, max_rows: int, max_columns: int) -> CsvSummary:
    """The table in ``data``: the header, the first ``max_rows`` rows cut to
    ``max_columns`` columns, and the full counts. ``delimiter`` None reads
    the separator from the file."""
    text = decode_utf8(data)
    sep = delimiter or _separator(text)
    # the reader's own cell limit (128 KB) stays: it is shared by every thread
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep)
        header: list[str] | None = None
        sample: list[list[str]] = []
        rows = 0
        columns = 0
        for row in reader:
            if not row:  # a blank line is not a row
                continue
            columns = max(columns, len(row))
            if header is None:
                header = row
                continue
            rows += 1
            if len(sample) < max_rows:
                sample.append(row[:max_columns])
    except csv.Error as exc:
        raise TableProblem(str(exc)) from None
    return CsvSummary(
        header=(header or [])[:max_columns],
        sample=sample,
        rows=rows,
        columns=columns,
        shown_columns=min(columns, max_columns),
    )
