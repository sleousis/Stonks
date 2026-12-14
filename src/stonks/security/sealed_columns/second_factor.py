"""Authenticator (TOTP) secrets, sealed per person."""

from stonks.auth.service import totp_aad
from stonks.security.rewrap import SealedColumn

COLUMN = SealedColumn(
    name="second_factor",
    table="users",
    key="id",
    value="totp_secret_enc",
    aad=lambda row: totp_aad(row["id"]),
)
