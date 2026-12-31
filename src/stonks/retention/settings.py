"""``[retention]``: how long Stonks keeps each kind of record (Owner
ACCT11, DATA10, QUAL8; docs/retention.md).

Records that a tax office or a dispute may ask for have a floor: they are
kept for at least ten years, whatever the setting says.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

#: The shortest time the audit log and trade and tax records are kept
#: (the longest tax record rule in the EU countries served).
RECORDS_YEARS_FLOOR = 10


class RetentionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Run the daily ``retention`` job. Off: nothing is pruned or warned.
    enabled: bool = True
    #: Years the audit log and trade and tax records are kept (at least 10).
    records_years: int = Field(default=RECORDS_YEARS_FLOOR, ge=RECORDS_YEARS_FLOOR, le=100)
    #: Days a log file is kept.
    log_days: int = Field(default=90, ge=7, le=3650)
    #: Folders whose ``*.log`` files the job prunes. Empty: the ``logs``
    #: folder next to the state file (and the engine's control folder).
    log_dirs: list[Path] = Field(default_factory=list)
    #: Days login attempts, ended sessions and expired API tokens are kept.
    #: At least 90: the new-device notice looks that far back.
    sign_in_days: int = Field(default=90, ge=90, le=3650)
    #: Days intraday P&L snapshots and the status and latency of an engine
    #: that no longer runs are kept.
    engine_telemetry_days: int = Field(default=365, ge=30, le=36500)
    #: Days quarantined bars are kept.
    quarantine_days: int = Field(default=730, ge=30, le=36500)
    #: Days finished ``ingest_runs`` rows are kept.
    ingest_run_days: int = Field(default=730, ge=30, le=36500)
    #: Days of end-of-day option quotes kept (REQ-ADV-OPTDATA-16). 0 keeps
    #: every day: the history is research data, so pruning is opt in.
    option_quote_days: int = Field(default=0, ge=0, le=36500)
    #: Days of API availability readings kept (docs/slo.md).
    slo_sample_days: int = Field(default=400, ge=100, le=3650)
    #: Days the scheduler's run records are kept. At least 100: the service
    #: levels count a whole quarter (docs/slo.md).
    scheduled_run_days: int = Field(default=120, ge=100, le=3650)
    #: Days they are kept when the job fires on an interval and had nothing
    #: to do. At least a week, longer than any fire is caught up.
    skipped_run_days: int = Field(default=7, ge=7, le=90)
    #: Days the counters of daily use (vendor credits, chat messages) are kept.
    usage_counter_days: int = Field(default=90, ge=7, le=3650)
    #: Days the scores of names a strategy did not pick are kept. 0 keeps
    #: every day: they are the record of what a strategy thought, so pruning
    #: is opt in. A pick, a change and a strategy's newest day always stay.
    signal_days: int = Field(default=0, ge=0, le=36500)
    #: Days a finished lab job (its stored result and progress tree) is kept
    #: after it ends (REQ-LAB-PERF-6). The trial ledger is never pruned.
    lab_job_days: int = Field(default=180, ge=30, le=36500)
    #: Months without a sign-in before an account counts as dormant.
    dormant_months: int = Field(default=24, ge=6, le=240)
    #: Days between the dormant warning and the erasure.
    dormant_grace_days: int = Field(default=30, ge=7, le=365)
