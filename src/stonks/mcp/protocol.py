"""The MCP protocol revision this server speaks (REQ-API-MCP-16).

The ``mcp`` SDK negotiates with each client: one on an older revision still
gets that one. ``tests/unit/test_mcp_protocol.py`` fails when the installed
SDK's newest revision is not this one, and ``tools/mcp_revision_check.py``
compares it with the published specification before each release.
"""

from __future__ import annotations

#: The newest revision the server offers, as the specification dates it.
PROTOCOL_REVISION = "2026-07-28"
