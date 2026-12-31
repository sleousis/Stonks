"""What an options strategy must have shown before it opens a real position
(REQ-LEAD-OPT-2, P39).

Three things, each for the same strategy with the same settings and the
same underlyings (``strategy_runs.fingerprint``):

1. **Backtest.** Its newest validated options backtest on real quotes
   passed. One with any made-up quote does not count, nor does a pass on
   fewer days of real quotes than a result needs to be evidence
   (``options.data.evidence``). A later failure takes an earlier pass back.
2. **Paper days.** It ran on paper for at least :data:`MIN_PAPER_DAYS`
   trading days with real stored quotes, in the same trader's portfolios.
   Days after it was stopped, when only its positions close, do not count.
3. **One full expiry.** A contract it opened on paper reached its expiry
   date while the same run was still going.

They are checked when an order is planned and again before it is sent.
Closing orders never need them (P28).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.options.data.evidence import MIN_REAL_QUOTE_DAYS, SYNTHETIC_SOURCE
from stonks.options.live.strategy_runs import clean_underlyings, fingerprint, runs_enabled
from stonks.store.state import SqliteState

#: Trading days on paper before real money (REQ-LEAD-OPT-2).
MIN_PAPER_DAYS = 20

#: A day ``d`` of a run ``r`` that counts: real stored quotes, and done
#: before the strategy was stopped.
_COUNTS = "d.status = 'ok' AND (r.stopped_at IS NULL OR d.recorded_at <= r.stopped_at)"

StepId = Literal["backtest", "paper_days", "expiry"]
#: What a step found, for a caller that words it itself (the console's
#: Greek). ``waiting``: on the way, with ``have`` of ``need`` or ``on``.
StepCode = Literal["done", "missing", "made_up", "few_quotes", "failed", "waiting"]


@dataclass(frozen=True)
class EvidenceStep:
    id: StepId
    done: bool
    #: What is there, or what is missing, in plain words.
    text: str
    code: StepCode = "missing"
    have: int | None = None
    need: int | None = None
    #: The next expiry, or the last day of the newest backtest.
    on: date | None = None


@dataclass(frozen=True)
class Evidence:
    steps: tuple[EvidenceStep, ...]

    @property
    def complete(self) -> bool:
        return all(s.done for s in self.steps)

    @property
    def refusal(self) -> str | None:
        """One sentence naming what is missing, or ``None``."""
        missing = [s.text for s in self.steps if not s.done]
        return None if not missing else "no real position yet: " + ", and ".join(missing)


def record_backtest(
    state: SqliteState,
    *,
    strategy: str,
    params: dict[str, Any] | None,
    underlyings: Sequence[str],
    start: date,
    end: date,
    verdict: Literal["passed", "failed"],
    sources: Sequence[str],
    real_quote_days: int,
    sharpe: float | None = None,
    final_return: float | None = None,
    owner_id: str | None = None,
    job_id: str | None = None,
    clock: Clock = SYSTEM_CLOCK,
) -> None:
    """Keep a validated backtest: its job is deleted after a while."""
    from stonks.options.live.strategy_runs import option_strategy

    names = sorted({u.strip().upper() for u in underlyings})
    state.execute(
        "INSERT INTO option_backtests (fingerprint, strategy, params_json, underlyings_json,"
        " start_date, end_date, verdict, synthetic, real_quote_days, sources_json, sharpe,"
        " final_return, owner_id, job_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            fingerprint(strategy, params, names),
            strategy,
            json.dumps(option_strategy(strategy, params).params, sort_keys=True, default=str),
            json.dumps(names),
            start.isoformat(),
            end.isoformat(),
            verdict,
            int(not sources or SYNTHETIC_SOURCE in sources),
            real_quote_days,
            json.dumps(sorted(sources)),
            sharpe,
            final_return,
            owner_id,
            job_id,
            iso_now(clock),
        ],
    )


def evidence_for(
    state: SqliteState,
    owner_id: str | None,
    strategy: str,
    params: dict[str, Any] | None,
    underlyings: Sequence[str],
) -> Evidence:
    """The evidence of ``owner_id`` for one strategy, settings and
    underlyings."""
    return evidence_of(
        state, owner_id, fingerprint(strategy, params, clean_underlyings(underlyings))
    )


def evidence_of(state: SqliteState, owner_id: str | None, mark: str) -> Evidence:
    if not runs_enabled(state):
        return Evidence(
            (EvidenceStep("backtest", False, "the state DB is older than options strategies"),)
        )
    return Evidence(
        (
            _backtest(state, owner_id, mark),
            _paper_days(state, owner_id, mark),
            _expiry(state, owner_id, mark),
        )
    )


def _backtest(state: SqliteState, owner_id: str | None, mark: str) -> EvidenceStep:
    rows = state.sql(
        "SELECT verdict, synthetic, real_quote_days, start_date, end_date FROM option_backtests"
        " WHERE fingerprint = ? AND (owner_id IS NULL OR owner_id = ?) ORDER BY id DESC",
        [mark, owner_id],
    )
    real = [r for r in rows if not r["synthetic"]]
    # a failure counts on any number of days, a pass only on enough of them
    enough = [
        r for r in real if r["verdict"] != "passed" or r["real_quote_days"] >= MIN_REAL_QUOTE_DAYS
    ]
    if real and not enough:
        have = int(real[0]["real_quote_days"])
        return EvidenceStep(
            "backtest",
            False,
            f"its backtest had {have} of the {MIN_REAL_QUOTE_DAYS} days of real quotes it needs",
            "few_quotes",
            have=have,
            need=MIN_REAL_QUOTE_DAYS,
        )
    if not real:
        text = (
            "its backtest used made-up quotes, so it needs one on real quotes"
            if rows
            else "it has no validated backtest on real quotes"
        )
        return EvidenceStep("backtest", False, text, "made_up" if rows else "missing")
    newest = enough[0]
    span = f"{newest['start_date']} to {newest['end_date']}"
    until = date.fromisoformat(newest["end_date"])
    if newest["verdict"] != "passed":
        return EvidenceStep(
            "backtest",
            False,
            f"its newest backtest on real quotes failed ({span})",
            "failed",
            on=until,
        )
    return EvidenceStep(
        "backtest", True, f"its backtest on real quotes passed ({span})", "done", on=until
    )


def _paper_days(state: SqliteState, owner_id: str | None, mark: str) -> EvidenceStep:
    row = state.sql(
        "SELECT COUNT(DISTINCT d.as_of) AS n FROM option_strategy_runs r"
        " JOIN portfolios p ON p.id = r.portfolio_id AND p.kind = 'simulated'"
        " AND p.id <> 'pf_default' AND p.owner_id = ?"
        f" JOIN option_strategy_days d ON d.run_id = r.id AND {_COUNTS}"
        " WHERE r.fingerprint = ?",
        [owner_id, mark],
    )[0]
    have = int(row["n"])
    done = have >= MIN_PAPER_DAYS
    text = (
        f"it ran on paper for {have} trading days"
        if done
        else f"it ran on paper for {have} of {MIN_PAPER_DAYS} trading days"
    )
    code: StepCode = "done" if done else "waiting"
    return EvidenceStep("paper_days", done, text, code, have=have, need=MIN_PAPER_DAYS)


def _expiry(state: SqliteState, owner_id: str | None, mark: str) -> EvidenceStep:
    rows = state.sql(
        "SELECT MIN(c.first_expiry) AS expiry, MAX(CASE WHEN c.first_expiry <= ("
        "   SELECT MAX(d.as_of) FROM option_strategy_days d WHERE d.run_id = r.id"
        f"   AND {_COUNTS}) THEN 1 ELSE 0 END) AS passed"
        " FROM option_strategy_runs r"
        " JOIN portfolios p ON p.id = r.portfolio_id AND p.kind = 'simulated'"
        " AND p.id <> 'pf_default' AND p.owner_id = ?"
        " JOIN option_strategy_combos c ON c.run_id = r.id AND c.effect = 'open'"
        "   AND c.first_expiry IS NOT NULL"
        " WHERE r.fingerprint = ? AND EXISTS (SELECT 1 FROM fills f"
        "   WHERE f.order_client_id = c.combo_id || ':0' AND f.portfolio_id = c.portfolio_id)",
        [owner_id, mark],
    )
    row = rows[0]
    if row["passed"]:
        return EvidenceStep("expiry", True, "it ran on paper through a full expiry", "done")
    if row["expiry"] is None:
        return EvidenceStep("expiry", False, "it has not opened an option on paper yet")
    return EvidenceStep(
        "expiry",
        False,
        f"it has not run on paper through an expiry yet (the next one is {row['expiry']})",
        "waiting",
        on=date.fromisoformat(row["expiry"]),
    )
