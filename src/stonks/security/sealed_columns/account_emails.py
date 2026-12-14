"""Bodies of account emails still waiting to be sent."""

from stonks.security.rewrap import SealedColumn
from stonks.signup.mailer import BODY_AAD

COLUMN = SealedColumn(
    name="account_emails",
    table="account_emails",
    key="id",
    value="body_sealed",
    aad=lambda row: BODY_AAD,
)
