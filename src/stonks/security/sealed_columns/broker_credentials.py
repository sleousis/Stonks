"""Broker credentials, sealed per connection."""

from stonks.connections.service import credentials_aad
from stonks.security.rewrap import SealedColumn

COLUMN = SealedColumn(
    name="broker_credentials",
    table="broker_credentials",
    key="connection_id",
    value="ciphertext",
    aad=lambda row: credentials_aad(row["connection_id"]),
    key_id_column="key_id",
    rotated_at_column="rotated_at",
)
