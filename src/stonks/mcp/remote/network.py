"""Where the remote MCP may listen and who may reach it (REQ-API-MCP-22).

Only loopback and the Tailscale tailnet: ``100.64.0.0/10`` (Tailscale's
IPv4 CGNAT block) and ``fd7a:115c:a1e0::/48`` (its IPv6 block). A wildcard
or LAN bind is refused, and :class:`PeerGuard` answers 403 to any other
peer and to a Tailscale Funnel request (Funnel would put it on the
internet). ``tailscale serve`` proxies from loopback, so its peers pass.
"""

from __future__ import annotations

import ipaddress
from typing import Any

#: Tailscale's address blocks.
TAILNET_NETWORKS = (
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),
)
_LOOPBACK_NAMES = frozenset({"localhost"})
#: Set by ``tailscale serve`` on requests that came in through Funnel.
FUNNEL_HEADER = b"tailscale-funnel-request"


def _address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        addr = ipaddress.ip_address(value.strip("[]"))
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped
    return addr


def is_private_peer(value: str | None) -> bool:
    """Whether a peer address is loopback or on the tailnet."""
    if not value:
        return False
    if value.lower() in _LOOPBACK_NAMES:
        return True
    addr = _address(value)
    if addr is None:
        return False
    return addr.is_loopback or any(addr in net for net in TAILNET_NETWORKS)


def is_tailnet_or_loopback_host(value: str) -> bool:
    """Whether ``value`` is a bind address the remote MCP may listen on:
    an address literal, not a name (a name could resolve anywhere)."""
    if value.lower() in _LOOPBACK_NAMES:
        return True
    return _address(value) is not None and is_private_peer(value)


class PeerGuard:
    """ASGI middleware: 403 unless the peer is loopback or on the tailnet,
    and 403 for anything Tailscale Funnel forwarded from the internet."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket"):
            client = scope.get("client")
            peer = client[0] if client else None
            funnel = any(k.lower() == FUNNEL_HEADER for k, _ in scope.get("headers", []))
            if funnel or not is_private_peer(peer):
                if scope["type"] == "http":
                    await _forbidden(send)
                return
        await self.app(scope, receive, send)


async def _forbidden(send: Any) -> None:
    body = b'{"error":"forbidden","detail":"the Stonks MCP is reachable only on the tailnet"}'
    await send(
        {
            "type": "http.response.start",
            "status": 403,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
