"""The evidence section of a backtest tear sheet (REQ-LEAD-HIST-2, -3)."""

from __future__ import annotations

from stonks.reporting.evidence import render_evidence_section


def test_nothing_read_no_section():
    assert render_evidence_section(None) == ""


def test_the_section_names_the_years_and_the_tables():
    html = render_evidence_section(
        {
            "sentence": "Not point in time: statements in 2019.",
            "statements": [
                {"year": 2019, "counts": {"loaded_later": 3, "seen_live": 1}, "total": 4}
            ],
            "sectors": [{"year": 2019, "counts": {"date_assumed": 2}, "total": 2}],
            "estimates": [{"year": 2020, "counts": {"seen_live": 5}, "total": 5}],
            "by_table": {
                "balance_sheet": [
                    {
                        "year": 2019,
                        "active": 10,
                        "active_with_value": 10,
                        "delisted": 4,
                        "delisted_with_value": 1,
                        "warn": True,
                    }
                ]
            },
            "non_us": {"sentence": "Not point in time before 2026-12-03 <b>"},
        }
    )
    assert "How trustworthy the history is" in html
    assert "Not point in time: statements in 2019." in html
    assert "loaded later 75%, kept at filing 25%" in html
    assert "sector labels" in html and "date assumed 100%" in html
    assert "analyst estimates" in html and "kept that year 100%" in html
    assert "Balance sheet" in html and "25%" in html and "fewer delisted names" in html
    assert "<b>" not in html  # escaped
