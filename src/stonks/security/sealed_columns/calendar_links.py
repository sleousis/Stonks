"""Calendar provider refresh tokens (Google), sealed per person and provider."""

from stonks.app.calendar_push import push_link_aad
from stonks.security.rewrap import SealedColumn

COLUMN = SealedColumn(
    name="calendar_links",
    table="calendar_push_links",
    key="user_id",
    value="refresh_token_enc",
    aad=lambda row: push_link_aad(row["user_id"], row["provider"]),
)
