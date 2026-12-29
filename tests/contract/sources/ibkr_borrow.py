"""IBKR's short stock file, in the shape it is published in."""

from __future__ import annotations

from stonks.ingest.sources.base import DataSource
from stonks.ingest.sources.ibkr_borrow import IbkrBorrowDataSource
from tests.contract.sources.kit import PAGE, REFUSAL, Mode
from tests.unit.test_borrow_rates import USA

_EMPTY = "\n".join([*USA.splitlines()[:2], "#EOF|0", ""])


def make(mode: Mode) -> DataSource:
    def fetch(name: str) -> str:
        if mode == "down":
            raise OSError("connection refused")
        return {"recorded": USA, "empty": _EMPTY, "garbage": PAGE, "refusal": REFUSAL}[mode]

    return IbkrBorrowDataSource(fetch_text=fetch)
