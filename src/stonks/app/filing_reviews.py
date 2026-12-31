"""The filing review on the console (REQ-LEAD-HIST-16).

A person reads five figures of each of 30 filings from the filing itself,
and at least 148 of the 150 must match what Stonks stored. The rules and the
tally are :mod:`stonks.production.filing_review`. This service keeps a draw
and its readings in the state store.

- The filings are drawn among the fixed 200 companies of the load check
  (:func:`~stonks.store.filed_facts_sample.choose_sample`).
- A figure's stored value stays hidden until a person has read it, so the
  reading is their own.
- Every reading is kept. The newest one counts, and the page shows how many
  figures were read more than once.
- The draw also stores what share of the values as first filed the data
  vendor now reports otherwise, on the same companies.
"""

from __future__ import annotations

import json
import math
import random
from datetime import date, datetime
from typing import Any

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts.audit import AuditLog, iso_now
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.serialize import UtcDatetime
from stonks.production.filing_review import (
    ReviewScore,
    draw_filings,
    sample_vendor_difference,
    score_review,
)
from stonks.store.filed_facts_sample import choose_sample

__all__ = ["FilingReviewService", "FilingReviewView"]

#: Below this share the page says that figures as filed change little here.
SMALL_SHARE = 0.01


class ReviewFigure(BaseModel):
    id: int
    line_item: str
    unit: str
    #: The currency of its amounts, null for a number of shares.
    currency: str | None = None
    #: Null for a figure at one day, such as total assets.
    period_start: date | None = None
    period_end: date
    #: What the person read, the newest reading.
    document_value: float | None = None
    #: What Stonks stored from that filing. Null until the figure was read.
    stored_value: float | None = None
    #: What a later filing changed it to. Null until read, or never changed.
    later_value: float | None = None
    matches: bool | None = None
    readings: int = 0


class ReviewFiling(BaseModel):
    ticker: str
    form: str | None = None
    accession_number: str
    filing_date: date | None = None
    #: The filing's page at the SEC.
    document_url: str
    figures: list[ReviewFigure]


class VendorShare(BaseModel):
    #: Values as first filed that the vendor also reports.
    compared: int
    #: Those it now reports otherwise.
    differ: int
    companies: int
    #: Null when nothing could be compared.
    share: float | None = None
    #: Under 1%: figures as filed change little here.
    small: bool = False


class FilingReviewView(BaseModel):
    id: int
    created_at: UtcDatetime
    #: Figures that must be read, and how many of them may differ.
    required: int
    allowed_misses: int
    figures: int
    checked: int
    matched: int
    #: Figures a person read more than once.
    read_again: int
    complete: bool
    passed: bool
    vendor: VendorShare
    filings: list[ReviewFiling]


class FigureReading(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The full amount the filing shows: 1,250 in millions is 1250000000.
    reading: float = Field(allow_inf_nan=False)


class FilingReviewDraw(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Start a new draw while the newest one has readings.
    replace: bool = False


def _day(value: Any) -> str | None:
    return None if pd.isna(value) else pd.Timestamp(value).date().isoformat()


def _number(value: Any) -> float | None:
    return None if value is None or pd.isna(value) else float(value)


def _text(value: Any) -> str | None:
    return None if value is None or pd.isna(value) else str(value)


class FilingReviewService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def latest(self) -> FilingReviewView | None:
        """The newest draw with its readings and score."""
        with self._ctx.state() as state:
            return _latest(state)

    def draw(
        self, *, actor: str, replace: bool = False, seed: int | None = None
    ) -> FilingReviewView:
        """Draw 30 filings and take the vendor's share. Raises
        :class:`ConflictError` when the lake holds too few, or when the
        newest draw has readings and ``replace`` was not said."""
        with self._ctx.state() as state:
            newest = _latest(state)
        if newest is not None and newest.checked and not replace:
            raise ConflictError(
                "the review has readings already, say that a new draw should replace it"
            )
        with self._ctx.lake() as lake:
            companies = choose_sample(lake).tickers
            versions = lake.get_filed_facts(companies) if companies else pd.DataFrame()
            if versions.empty:
                raise ConflictError(
                    "no figures as filed are stored yet, load the SEC filings first"
                )
            vendor = sample_vendor_difference(lake, versions)
        chosen = seed if seed is not None else random.SystemRandom().randrange(2**31)
        try:
            sheet = draw_filings(versions, rng=random.Random(chosen))
        except ValueError as exc:
            raise ConflictError(str(exc)) from None
        with self._ctx.state() as state, state.transaction():
            review = state.execute(
                "INSERT INTO filing_reviews (created_at, seed, companies, vendor_json)"
                " VALUES (?, ?, ?, ?)",
                [
                    iso_now(),
                    chosen,
                    len(companies),
                    json.dumps(vendor.to_dict()),
                ],
            ).lastrowid
            for row in sheet.to_dict("records"):
                state.execute(
                    "INSERT INTO filing_review_figures (review_id, ticker, form,"
                    " accession_number, filing_date, corrected, line_item, unit, period_start,"
                    " period_end, value, later_value, document_url)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        review,
                        str(row["ticker"]),
                        _text(row["form"]),
                        str(row["accession_number"]),
                        _day(row["filing_date"]),
                        int(bool(row["corrected"])),
                        str(row["line_item"]),
                        str(row["unit"]),
                        _day(row["period_start"]),
                        _day(row["period_end"]),
                        float(row["value"]),
                        _number(row["later_value"]),
                        str(row["document_url"]),
                    ],
                )
            AuditLog(state).record(actor, "filing_review.draw", "filing_review", str(review))
            view = _latest(state)
        assert view is not None
        return view

    def read(self, figure_id: int, value: float, *, actor: str) -> FilingReviewView:
        """Keep what a person read for one figure of the newest draw."""
        with self._ctx.state() as state, state.transaction():
            found = state.sql(
                "SELECT id FROM filing_review_figures WHERE id = ?"
                " AND review_id = (SELECT MAX(id) FROM filing_reviews)",
                [figure_id],
            )
            if not found:
                raise NotFoundError("no such figure in the current review")
            state.execute(
                "INSERT INTO filing_review_readings (figure_id, value, read_at) VALUES (?, ?, ?)",
                [figure_id, value, iso_now()],
            )
            AuditLog(state).record(
                actor, "filing_review.read", "filing_review_figure", str(figure_id)
            )
            view = _latest(state)
        assert view is not None
        return view


def _latest(state: Any) -> FilingReviewView | None:
    reviews = state.sql("SELECT * FROM filing_reviews ORDER BY id DESC LIMIT 1")
    if not reviews:
        return None
    review = reviews[0]
    rows = [
        dict(r)
        for r in state.sql(
            "SELECT f.*, (SELECT r.value FROM filing_review_readings r WHERE r.figure_id = f.id"
            " ORDER BY r.id DESC LIMIT 1) AS document_value,"
            " (SELECT COUNT(*) FROM filing_review_readings r WHERE r.figure_id = f.id)"
            " AS readings FROM filing_review_figures f WHERE f.review_id = ? ORDER BY f.id",
            [review["id"]],
        )
    ]
    score = score_review(pd.DataFrame(rows))
    vendor = json.loads(review["vendor_json"])
    share = vendor["share"]
    filings: dict[str, ReviewFiling] = {}
    for row in rows:
        filing = filings.setdefault(
            row["accession_number"],
            ReviewFiling(
                ticker=row["ticker"],
                form=row["form"],
                accession_number=row["accession_number"],
                filing_date=row["filing_date"],
                document_url=row["document_url"],
                figures=[],
            ),
        )
        filing.figures.append(_figure(row))
    return FilingReviewView(
        id=review["id"],
        created_at=datetime.fromisoformat(review["created_at"]),
        required=score.required,
        allowed_misses=score.allowed_misses,
        figures=len(rows),
        checked=score.checked,
        matched=score.matched,
        read_again=sum(1 for r in rows if r["readings"] > 1),
        complete=score.complete,
        passed=score.passed,
        vendor=VendorShare(
            compared=vendor["compared"],
            differ=vendor["differ"],
            companies=vendor["companies"],
            share=share,
            small=share is not None and share < SMALL_SHARE,
        ),
        filings=list(filings.values()),
    )


def _currency(unit: str) -> str | None:
    """``USD`` of ``USD`` and ``USD/shares``."""
    money = unit.split("/")[0]
    return money if len(money) == 3 and money.isupper() else None


def _figure(row: dict[str, Any]) -> ReviewFigure:
    seen = row["document_value"]
    one: ReviewScore | None = None if seen is None else score_review(pd.DataFrame([row]))
    return ReviewFigure(
        id=row["id"],
        line_item=row["line_item"],
        unit=row["unit"],
        currency=_currency(row["unit"]),
        period_start=row["period_start"],
        period_end=row["period_end"],
        document_value=seen,
        stored_value=None if one is None else row["value"],
        later_value=None
        if one is None
        or row["later_value"] is None
        or math.isclose(row["later_value"], row["value"])
        else row["later_value"],
        matches=None if one is None else one.matched == 1,
        readings=row["readings"],
    )
