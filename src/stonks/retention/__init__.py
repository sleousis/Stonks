"""Retention: how long each kind of record is kept, and the daily job that
applies it (REQ-QUAL-PRIV-2, REQ-ACCT-AUD-8, REQ-OPS-OBS-11,
REQ-QUAL-OPEN-23, REQ-DATA-QUAL-16; docs/retention.md).

Every rule is one module in :mod:`stonks.retention.rules` with a class
decorated ``@register_rule``; :func:`run_retention` runs each one and
never lets a failing rule stop the others. No rule ever touches the bar
store: the owner's lake bars are never pruned.
"""

from stonks.retention.base import (
    RetentionContext,
    RetentionReport,
    RetentionRule,
    RuleOutcome,
    register_rule,
    retention_rules,
    run_retention,
)
from stonks.retention.settings import RetentionSettings

__all__ = [
    "RetentionContext",
    "RetentionReport",
    "RetentionRule",
    "RetentionSettings",
    "RuleOutcome",
    "register_rule",
    "retention_rules",
    "run_retention",
]
