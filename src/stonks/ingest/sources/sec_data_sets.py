"""The SEC's financial statement data sets (REQ-LEAD-HIST-10).

Each quarter the SEC publishes the figures of every XBRL filing it took in
that quarter as a zip of tab separated files
(https://www.sec.gov/dera/data/financial-statement-data-sets). Stonks reads
two of them to check what it stored from the company facts:

- ``sub.txt``: one row per filing (``adsh`` is the accession number).
- ``num.txt``: one row per figure: element (``tag`` with its taxonomy in
  ``version``), period end (``ddate``, rounded to the nearest month end),
  length in quarters (``qtrs``, 0 for an instant), unit (``uom``) and
  ``value``.

Only the whole-company figures of standard taxonomies are kept: rows with
a co-registrant or a dimension (``segments``) and company-specific
elements (whose ``version`` is the filing's own accession number) are
left out. The result uses domain column names.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

__all__ = ["SecDataSet", "read_financial_statement_data_set"]

#: Columns of :attr:`SecDataSet.figures`.
FIGURE_COLUMNS = ("accession_number", "concept", "unit", "period_end", "quarters", "value")


@dataclass(frozen=True)
class SecDataSet:
    """The filings one data set covers and their whole-company figures."""

    filings: frozenset[str]
    figures: pd.DataFrame


def _read(source: Path, name: str) -> pd.DataFrame:
    kw = {"sep": "\t", "dtype": str, "keep_default_na": False, "quoting": 3}
    if source.is_dir():
        return pd.read_csv(source / name, **kw)  # type: ignore[call-overload]
    with zipfile.ZipFile(source) as archive:
        data = archive.read(name)
    return pd.read_csv(io.BytesIO(data), encoding="utf-8", **kw)  # type: ignore[call-overload]


def read_financial_statement_data_set(source: str | Path) -> SecDataSet:
    """One quarter's data set, from its zip or a folder holding ``sub.txt``
    and ``num.txt``."""
    path = Path(source)
    filings = frozenset(_read(path, "sub.txt")["adsh"].str.strip())
    num = _read(path, "num.txt")
    for optional in ("segments", "coreg"):
        if optional not in num.columns:
            num[optional] = ""

    def col(name: str) -> pd.Series:
        return pd.Series(num[name], dtype=str).str.strip()

    version = col("version")
    keep = version.str.contains("/", regex=False) & (col("segments") == "") & (col("coreg") == "")
    figures = pd.DataFrame(
        {
            "accession_number": col("adsh")[keep],
            "concept": pd.Series(version[keep], dtype=str).str.split("/").str[0]
            + ":"
            + col("tag")[keep],
            "unit": col("uom")[keep],
            "period_end": pd.Series(pd.to_datetime(col("ddate")[keep], format="%Y%m%d")).dt.date,
            "quarters": pd.Series(pd.to_numeric(col("qtrs")[keep], errors="coerce")).astype(
                "Int64"
            ),
            "value": pd.to_numeric(col("value")[keep], errors="coerce"),
        },
        columns=list(FIGURE_COLUMNS),
    )
    return SecDataSet(
        filings=filings, figures=figures.dropna(subset=["value"]).reset_index(drop=True)
    )
