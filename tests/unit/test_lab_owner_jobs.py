"""REQ-LAB-ROLE-11: the lab job kinds a disable cancels are the app's own."""

from __future__ import annotations

from stonks.app.factors import FACTOR_BENCH_JOB, FACTOR_TEARSHEET_JOB, RANK_TEST_JOB
from stonks.app.lab import BACKTEST_JOB, LAB_ENSURE_JOB, LAB_RUN_JOB, LAB_SWEEP_JOB
from stonks.app.lab_verify import VERIFY_JOB
from stonks.app.ranking_models import RANKING_MODEL_JOB
from stonks.app.signals import SIGNAL_IC_JOB
from stonks.app.studio import STUDIO_BACKTEST_JOB, STUDIO_LAB_RUN_JOB
from stonks.app.studio_lockbox import STUDIO_LOCKBOX_JOB
from stonks.lab.owner_jobs import LAB_JOB_KINDS


def test_lab_job_kinds_name_the_apps_lab_jobs():
    assert {
        BACKTEST_JOB,
        LAB_RUN_JOB,
        LAB_ENSURE_JOB,
        LAB_SWEEP_JOB,
        VERIFY_JOB,
        SIGNAL_IC_JOB,
        STUDIO_BACKTEST_JOB,
        STUDIO_LAB_RUN_JOB,
        STUDIO_LOCKBOX_JOB,
        FACTOR_BENCH_JOB,
        FACTOR_TEARSHEET_JOB,
        RANK_TEST_JOB,
        RANKING_MODEL_JOB,
    } == LAB_JOB_KINDS
