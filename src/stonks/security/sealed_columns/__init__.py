"""The columns that hold sealed secrets, one module each (registry for
:func:`stonks.security.rewrap.sealed_columns`). A module declares
``COLUMN = SealedColumn(...)``; a new sealed column is one new module."""
