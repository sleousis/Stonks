"""What a table says about the figures in its cells: the column header gives
the measure and the row its ticker or day, or the other way round."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from stonks.assistant.figures import measures, phrases
from stonks.assistant.figures.layout import Span, cells
from stonks.assistant.figures.page import Claim, Context, Page, one_of_each

#: Headers such as "Value" over rows that name their own measure.
_ANY_MEASURE = frozenset({"value", "price"})


@dataclass(frozen=True)
class _Column:
    context: Context
    measures: frozenset[str]
    unit: phrases.SaidUnit


def read_table(
    page: Page, header: Span, rows: Sequence[Span], scopes: Sequence[Context]
) -> dict[int, Claim]:
    """The claim of each figure in the table's rows. ``scopes``: what the
    headings and lines above it say, the nearest last."""
    columns = [_column(page, cell) for cell in cells(page.text, header)]
    nothing = _Column(Context(), frozenset(), "")
    out: dict[int, Claim] = {}
    for line in rows:
        spans = cells(page.text, line)
        row = [page.context(span) for span in spans]
        for n, span in enumerate(spans):
            column = columns[n] if n < len(columns) else nothing
            for i in page.figures(span):
                out[i] = _claim(page, i, spans, row, n, column, scopes)
    return out


def _column(page: Page, cell: Span) -> _Column:
    text = page.text[slice(*cell)].strip(" *_")
    context = page.context(cell)
    held = measures.of_key(text) if text.isascii() else frozenset[str]()
    return _Column(context, held or context.measures, phrases.unit_of_label(text))


def _claim(
    page: Page,
    i: int,
    spans: Sequence[Span],
    row: Sequence[Context],
    n: int,
    column: _Column,
    scopes: Sequence[Context],
) -> Claim:
    m, (start, end) = page.mentions[i], spans[n]
    here, label = row[n], row[0]
    others = [c for k, c in enumerate(row) if k != n]
    subjects = here.subjects or frozenset(e for c in others for e in c.subjects)
    subjects, sure = subjects or column.context.subjects, True
    if not subjects and not page.names_another(spans[0]):
        subjects = next((s.subjects for s in reversed(scopes) if s.subjects), frozenset())
        sure = one_of_each(subjects)
    days = here.days or tuple(d for c in others for d in c.days) or column.context.days
    said = here.measures or column.measures
    if column.measures <= _ANY_MEASURE and not here.measures:
        if n > 0 and label.measures:
            said = label.measures  # "| P/E | 28.4 |" under "Metric | Value"
        elif not (subjects or label.days):
            said = frozenset()  # "| Stocks up | 312 |"
    said = said or next((s.measures for s in reversed(scopes) if s.measures), frozenset())
    before, after = page.said((start, m.start)), page.said((m.start + len(m.text), end))
    unit = (
        phrases.unit_of_figure(page.text, m)
        or column.unit
        or phrases.unit_of_label(page.text[slice(*spans[0])])
    )
    percent = unit == "percent"
    direction = phrases.direction_before(before)
    direction = direction or phrases.direction_after(after, percent=percent)
    if direction and not said & measures.SIDED:
        said |= {"gain"}
    return Claim(
        m,
        subjects,
        sure,
        said,
        unit,
        direction,
        loss_near=any(c.loss for c in (column.context, *row, *scopes)),
        days=days if len(days) == 1 else (),
        some_time=len(days) > 1,
        extreme=any(c.extreme for c in (column.context, label, *scopes)),
    )


__all__ = ["read_table"]
