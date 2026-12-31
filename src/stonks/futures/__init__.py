"""Futures for research and paper (Phase LEAD stage 8, REQ-LEAD-FUT-1 to -4).

- :mod:`stonks.core.futures` is the contract and what it needs for a price.
- :mod:`.roll` says when a held contract must roll and onto which one.
- :mod:`.sizing` sizes by full contract value and checks a 20% gap.
- :mod:`.backtest` takes signals from a continuous series and trades the
  dated contracts.
- :mod:`.paper` is a paper book that rolls on time and alerts on a failed roll.
- :mod:`.ledger` keeps a portfolio's paper book in the state DB.
- :mod:`.daily` marks and rolls every stored book after the close.

Live futures are out of scope (LEAD6) and nothing here sends an order to a
broker.
"""
