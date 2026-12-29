"""The key an address counts under in every limit per address: the sign-in
lock, the failed bearer tokens and the sign-up limits.

One subscriber usually owns a whole IPv6 /64, so an IPv6 address counts as
its network. The audit log keeps the full address.
"""

from __future__ import annotations

import ipaddress


def rate_key(ip: str | None) -> str | None:
    """IPv4 as is, IPv6 cut to its /64. Anything else stays as given, a key
    this function made included."""
    if not ip:
        return None
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)
