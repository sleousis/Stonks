"""The sample tour (REQ-LEAD-TRY-4): a read-only walk through the main pages
of Stonks with made-up data, built as plain static files.

The pages hold no script and no form, and each carries a Content Security
Policy of ``default-src 'none'``, so a browser refuses any connection the
page might try. Nothing in them points at an install, so they can sit on
any static host or be opened from a folder. Every figure comes from the
demo book's synthetic walk (:mod:`stonks.accounts.demo`) and the made-up
strategies in :mod:`stonks.tour.sample`.

Build it with ``python -m stonks.tour build --out DIR``. Building writes
files only. Putting them on a public host is a separate step this package
never takes.
"""

from __future__ import annotations

from stonks.tour.build import TOUR_PAGES, build_tour

__all__ = ["TOUR_PAGES", "build_tour"]
