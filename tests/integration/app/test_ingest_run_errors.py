"""The ingest ledger as people read it: a bar run's quality summary
(REQ-DATA-ING-9), a plain error for everyone with the raw vendor error for
admins only (REQ-DATA-ING-10), and a refused data key that marks the source
not configured until the key changes (REQ-DATA-SRC-13)."""

from __future__ import annotations

import pytest

from stonks.accounts.models import Role
from stonks.app.ingest import IngestRequest
from stonks.auth.principal import ROLE_SCOPES, Principal
from stonks.ingest.key_refusals import (
    KEY_REFUSED_MESSAGE,
    clear_refusals,
    key_fingerprint,
    record_refusal,
)


@pytest.fixture(autouse=True)
def _no_refusals():
    clear_refusals()
    yield
    clear_refusals()


def _person(role: Role) -> Principal:
    return Principal(
        user_id=f"usr_{role.value}",
        kind="human",
        role=role,
        scopes=frozenset(ROLE_SCOPES[role]),
        mfa_fresh=False,
        via="session",
    )


def test_the_result_and_the_run_list_carry_the_quality_summary(services):
    result = services.ingest.run(IngestRequest(kind="prices", tickers=["NEW.US"]))
    assert result.quality is not None
    assert result.quality.bars_checked == 3
    assert result.quality.bars_quarantined == 0
    assert result.quality.supplied_by == {}

    [run] = services.ingest.runs(limit=5, offset=0).items
    assert run.id == result.run_id
    assert run.quality is not None
    assert run.quality.bars_checked == 3
    assert run.quality.warnings == result.quality.warnings


def test_a_run_with_no_quality_summary_reads_none(services):
    with services.context.lake() as lake:
        run_id = lake.open_ingest_run("eodhd", "fundamentals")
        lake.close_ingest_run(run_id, 1, 0, "ok")
    [run] = services.ingest.runs(limit=5, offset=0).items
    assert run.quality is None


def test_the_raw_vendor_error_is_for_admins_only(services):
    with services.context.lake() as lake:
        run_id = lake.open_ingest_run("eodhd", "prices")
        lake.close_ingest_run(
            run_id,
            0,
            1,
            "error",
            error="The data provider could not supply 1 of 1 item. An admin can see the details.",
            error_detail="HTTPError: 500 Server Error for url: https://eodhd.test/api/eod/X",
        )

    for role in (Role.VIEWER, Role.TRADER):
        [run] = services.ingest.runs(limit=5, offset=0, principal=_person(role)).items
        assert run.error.startswith("The data provider could not supply")
        assert run.error_detail is None
    [run] = services.ingest.runs(limit=5, offset=0, principal=_person(Role.ADMIN)).items
    assert run.error_detail is not None and "HTTPError" in run.error_detail


def test_a_refused_key_marks_the_source_not_configured_until_the_key_changes(services):
    ctx = services.context
    base = ctx.base_settings
    base.sources.eodhd.api_key = "first-key"  # type: ignore[assignment]
    ctx.settings = base

    def eodhd() -> tuple[bool, str | None]:
        info = {s.id: s for s in services.ingest.sources()}["eodhd"]
        return info.configured, info.detail

    assert eodhd() == (True, None)
    record_refusal("eodhd", key_fingerprint("first-key"))
    assert eodhd() == (False, KEY_REFUSED_MESSAGE)

    base.sources.eodhd.api_key = "second-key"  # type: ignore[assignment]
    ctx.settings = base
    assert eodhd() == (True, None)
