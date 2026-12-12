"""What IBKR's paper simulator does not model (REQ-EXEC-STAGE-10,
REQ-EXEC-ALGO-9).

An IBKR paper account fills orders with IBKR's own simulator, not at the
exchange. The gate reports into and out of ``broker_paper`` list these
limits, so the owner reads the TCA gap there as a test of the plumbing
(commission booked, arrival price stored), not of the cost model.

An execution algo declares whether the simulator runs it
(``ExecutionAlgo.paper_simulated``). When a portfolio in ``broker_paper``
uses one it does not run, the stage view warns, and the gate out of
``broker_paper`` says the algo was not exercised in paper. Neither blocks:
the algo still goes out as IBKR runs it at a live account.
"""

from __future__ import annotations

from stonks.execution.algos import AlgoParamsError, get_algo
from stonks.execution.algos.settings import list_settings
from stonks.production.live.stages import get_stage
from stonks.store.state import SqliteState

#: The stage whose fills IBKR's paper simulator makes.
PAPER_STAGE = "broker_paper"

#: What the simulator does not model, in plain words, for the gate report.
PAPER_SIMULATOR_LIMITS: tuple[str, ...] = (
    "Opening and closing auction orders: IBKR paper may not run the auction, so"
    " an auction order can go out as a day order instead.",
    "Some algo order types, such as VWAP, are not supported in paper.",
    "Fills are simulated at the top of book: no queue position, no depth and no"
    " real partial fills.",
    "Stop orders are simulated by IBKR, not held at the exchange.",
    "So the TCA gap at this stage only proves the plumbing (commission booked,"
    " arrival price stored), not the cost model.",
)


def unsupported_paper_algos(state: SqliteState, portfolio_id: str) -> list[str]:
    """The titles of the algos set on the portfolio (or a strategy in it)
    that IBKR's paper simulator does not run, sorted."""
    titles: set[str] = set()
    for setting in list_settings(state, portfolio_id):
        try:
            algo = get_algo(setting.algo)
        except AlgoParamsError:
            continue  # an algo no longer registered sends no order
        if not algo.paper_simulated:
            titles.add(algo.title or algo.name)
    return sorted(titles)


def unexercised_algo_note(titles: list[str]) -> str:
    names = ", ".join(titles)
    return (
        f"{names} is set on this portfolio but was not exercised in paper: IBKR's"
        " paper account does not run it. Its first real orders come at the next stage."
    )


def paper_algo_warnings(state: SqliteState, portfolio_id: str) -> list[str]:
    """One warning when the portfolio is in ``broker_paper`` and uses an
    algo the paper simulator does not run (empty otherwise)."""
    if get_stage(state, portfolio_id) != PAPER_STAGE:
        return []
    titles = unsupported_paper_algos(state, portfolio_id)
    return [unexercised_algo_note(titles)] if titles else []
