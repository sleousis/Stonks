"""Account data hooks: one module per area that holds a person's data
(REQ-QUAL-XA-2, REQ-QUAL-XA-3).

Each module defines one :class:`~stonks.accounts.hooks.base.AccountDataHook`
subclass. Account deletion
(:class:`~stonks.accounts.erasure.AccountErasure`) calls every hook's
``erase`` and the data export
(:class:`~stonks.accounts.data_export.DataExportService`) calls every
hook's ``export``. Hooks are found with :mod:`stonks.core.discovery`, so a
new area that stores personal data adds one module here and edits no list.
"""
