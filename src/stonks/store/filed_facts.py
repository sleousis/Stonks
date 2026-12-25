"""Reading filed statement figures (``filed_fact_versions``, REQ-LEAD-HIST-8).

The lake keeps every version of a figure: the value as first filed and
each later correction. A decision reads them through a
:class:`~stonks.store.pit.PointInTimeLake`, which drops the versions not
yet known, and :func:`as_filed_values` then keeps, per figure, the latest
version left. A correction filed after the decision is never seen (P12).
"""

from __future__ import annotations

import pandas as pd

__all__ = ["FIGURE_KEY", "as_filed_values"]

#: The columns that name one figure: one company, element, unit and period.
FIGURE_KEY = ("ticker", "issuer_cik", "concept", "unit", "period_start", "period_end")


def as_filed_values(versions: pd.DataFrame, *, first: bool = False) -> pd.DataFrame:
    """Per figure, the latest version in ``versions`` (by ``known_at``,
    then accession number), or the ``first`` one, sorted by ticker, line
    item and period end."""
    if versions.empty:
        return versions
    ordered = versions.sort_values(["known_at", "accession_number"], kind="stable")
    chosen = ordered.drop_duplicates(subset=list(FIGURE_KEY), keep="first" if first else "last")
    return chosen.sort_values(["ticker", "line_item", "period_end"], kind="stable").reset_index(
        drop=True
    )
