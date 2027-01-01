"""Declared and sealed records of a portfolio (REQ-LEAD-SEAL-1 to -5, -8).

A **record** is a portfolio's result that its trader declared before the
first session: the strategy versions, the rules, the comparison index and
the start date. After each session the record gets one **sealed entry** in
two layers:

- the **private** layer holds that session's value, cash flows, fills,
  fees, stage and versions, hashed with a secret random salt;
- the **public** layer holds the return in percent, the date, the stage,
  the counts, the private hash and the hash of the public entry before it,
  so the public entries form one chain anyone can check.

A late fill or a corrected value adds a correction entry with the old and
the new figures and the reason. ``stonks record verify`` works out both
layers of every entry again from the ledger and names the first session
that was changed, removed, added or reordered.

The modules: :mod:`.seal` (declare, seal, correct), :mod:`.ledger` (what a
session holds, read from the ledger), :mod:`.restores` (what a restore from
a backup lost) and :mod:`.verify`.
"""

from stonks.records.seal import (
    Record,
    RecordError,
    SealedEntry,
    add_correction,
    declare_record,
    get_record,
    list_entries,
    list_records,
    records_enabled,
    seal_due,
    seal_session,
)
from stonks.records.verify import Problem, VerifyResult, verify_record

__all__ = [
    "Problem",
    "Record",
    "RecordError",
    "SealedEntry",
    "VerifyResult",
    "add_correction",
    "declare_record",
    "get_record",
    "list_entries",
    "list_records",
    "records_enabled",
    "seal_due",
    "seal_session",
    "verify_record",
]
