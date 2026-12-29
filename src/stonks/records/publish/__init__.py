"""Publishing a sealed record as static files (REQ-LEAD-PUB-1 to -10).

Nothing is public by itself. Three people-made decisions stand in a row:

1. **The install** (:mod:`.gate`): its publish switch is off. An admin can
   turn it on only after recording a passed legal check, with outside
   timestamps on and a place to put the files.
2. **The record's own owner** (:mod:`.publishing`): sees the exact files
   first, then publishes them with a fresh second factor in the browser.
   Nobody can do it for them, an admin included.
3. **The files** (:mod:`.files`, :mod:`.page`): built from the public layer
   of the record alone. :mod:`.privacy` reads each one again and refuses
   any name, email, amount, account number, ticker, holding or order.

The files go to a :class:`~stonks.records.publish.hosts.PublicHost`, a
place apart from Stonks. They ask Stonks for nothing, so the page still
loads while Stonks is off and says by itself when it is out of date, and
Stonks itself gets no route that answers without sign-in.
"""

from stonks.records.publish.files import IndexLine, PublicFile, PublicFiles
from stonks.records.publish.gate import (
    Blocker,
    PublishCheck,
    index_line_allowed,
    latest_check,
    publishing_open,
    record_check,
    set_publish_switch,
    switch_blockers,
    switch_on,
)
from stonks.records.publish.publishing import (
    Publication,
    preview_files,
    publication,
    publish_record,
    update_published,
    withdraw_record,
)

__all__ = [
    "Blocker",
    "IndexLine",
    "PublicFile",
    "PublicFiles",
    "Publication",
    "PublishCheck",
    "index_line_allowed",
    "latest_check",
    "preview_files",
    "publication",
    "publish_record",
    "publishing_open",
    "record_check",
    "set_publish_switch",
    "switch_blockers",
    "switch_on",
    "update_published",
    "withdraw_record",
]
