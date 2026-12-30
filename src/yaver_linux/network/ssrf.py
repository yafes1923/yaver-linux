"""Shared SSRF IP Normalization & Non-Global Target Validation for IP-Pinned Transports.

Upstream Provenance & License Notice:
- Embedded IPv6 (`_embedded_ipv4`: IPv4-mapped, IPv4-compatible, NAT64 `64:ff9b::/96`, 6to4 `2002::/16`)
  and disguised IPv4 (`socket.inet_aton`: decimal, hex, octal, short-dotted) normalization patterns
  selectively adapted from Stanford OpenYaver (`https://github.com/open-jarvis/OpenYaver`,
  commit `556ddf32456bdf5c40195714a3385b339b5f98f9`, `src/openjarvis/security/ssrf.py`, Apache-2.0).
- Preserves and strengthens Yaver Linux's stronger pre-connection IP-pinning transports
  (`PinnedHTTPS` and `PinnedForwardProxy`) — NEVER replaces socket-level IP pinning with a
  vulnerable pre-check-only DNS lookup.
"""
from __future__ import annotations

import ipaddress
import re
import socket

from .. import _native

BLOCKED_METADATA_HOSTS: frozenset[str] = frozenset({
    "169.254.169.254",
    "metadata.google.internal",
    "metadata.google.com",
    "100.100.100.200",
})

_BLOCKED_CIDRS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),   # CGNAT / Alibaba metadata
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # Link-local / cloud metadata
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),    # IETF protocol assignments
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),   # Benchmarking
    ipaddress.ip_network("224.0.0.0/4"),     # Multicast
    ipaddress.ip_network("240.0.0.0/4"),     # Reserved / broadcast
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("64:ff9b:1::/48"),  # Local-use NAT64 (RFC 8215)
    ipaddress.ip_network("fc00::/7"),        # ULA
    ipaddress.ip_network("fe80::/10"),       # Link-local IPv6
    ipaddress.ip_network("ff00::/8"),        # Multicast IPv6
)

_PUBLIC_PROTOCOL_IPS: frozenset[ipaddress.IPv4Address] = frozenset({
    ipaddress.ip_address("192.0.0.9"),
    ipaddress.ip_address("192.0.0.10"),
})

_IPV4_ALT_PART_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]+|[0-9]+)$", re.I)


def extract_embedded_ipv4(addr: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """Extract embedded IPv4 from IPv4-mapped, IPv4-compatible, NAT64 (`64:ff9b::/96`), or 6to4 (`2002::/16`)."""
    mapped = addr.ipv4_mapped
    if mapped is not None:
        return mapped
    packed = addr.packed
    # NAT64 well-known prefix (RFC 6052): 0064:ff9b::/96
    if packed[:12] == bytes.fromhex("0064ff9b0000000000000000"):
        return ipaddress.IPv4Address(packed[12:])
    # 6to4 (RFC 3056): 2002::/16 embeds IPv4 in bytes 2..6
    if packed[:2] == b"\x20\x02":
        return ipaddress.IPv4Address(packed[2:6])
    # IPv4-compatible (RFC 4291 §2.5.5.1): ::a.b.c.d (exclude :: and ::1)
    if (
        packed[:12] == b"\x00" * 12
        and addr != ipaddress.IPv6Address("::")
        and addr != ipaddress.IPv6Address("::1")
    ):
        return ipaddress.IPv4Address(packed[12:])
    return None


def parse_ip_any_form(host: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address | None, bool]:
    """Parse canonical, IPv6-embedded (mapped/compat/NAT64/6to4), decimal, hex, octal, and short-dotted IPv4.

    Returns `(ip_obj, is_obfuscated_or_embedded)`.
    """
    if _native.is_available():
        packed = _native.ssrf_classify_host(host or "")
        if packed is not None:
            raw_ip, is_v6, obfuscated, _blocked, _meta = packed
            if raw_ip is None:
                return None, False
            return (ipaddress.IPv6Address(raw_ip) if is_v6 else ipaddress.IPv4Address(raw_ip)), obfuscated
    clean = (host or "").strip().strip("[]").lower()
    if not clean:
        return None, False
    # Strip IPv6 zone index if present (e.g. fe80::1%eth0)
    zone_stripped = clean.split("%", 1)[0]
    had_zone = zone_stripped != clean
    try:
        ip_obj = ipaddress.ip_address(zone_stripped)
        if isinstance(ip_obj, ipaddress.IPv6Address):
            emb = extract_embedded_ipv4(ip_obj)
            if emb is not None:
                return emb, True
        return ip_obj, had_zone
    except ValueError:
        pass

    trimmed = zone_stripped.rstrip(".")
    if trimmed != zone_stripped:
        try:
            ip_obj = ipaddress.ip_address(trimmed)
            if isinstance(ip_obj, ipaddress.IPv6Address):
                emb = extract_embedded_ipv4(ip_obj)
                if emb is not None:
                    return emb, True
            return ip_obj, True
        except ValueError:
            pass

    parts = trimmed.split(".")
    if 1 <= len(parts) <= 4 and all(_IPV4_ALT_PART_RE.fullmatch(p) for p in parts):
        try:
            packed = socket.inet_aton(trimmed)
            addr = ipaddress.IPv4Address(packed)
            return addr, (str(addr) != trimmed)
        except OSError:
            pass
        if len(parts) == 1:
            try:
                val = int(parts[0], 0)
                if 0 <= val <= 0xFFFFFFFF:
                    return ipaddress.IPv4Address(val), True
            except ValueError:
                pass
    return None, False


def is_blocked_non_global_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True for ANY loopback, private, link-local, CGNAT, NAT64-private, 6to4-private, multicast, or reserved IP."""
    if _native.is_available():
        packed = _native.ssrf_classify_host(str(ip_obj))
        if packed is not None and packed[0] is not None:
            return packed[3]
    if isinstance(ip_obj, ipaddress.IPv6Address):
        emb = extract_embedded_ipv4(ip_obj)
        if emb is not None:
            ip_obj = emb
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _PUBLIC_PROTOCOL_IPS:
        return False
    if any(ip_obj in net for net in _BLOCKED_CIDRS):
        return True
    return bool(
        ip_obj.is_loopback
        or ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or ip_obj.is_multicast
        or not ip_obj.is_global
    )


def is_blocked_metadata_host(host: str) -> bool:
    if _native.is_available():
        packed = _native.ssrf_classify_host(host or "")
        if packed is not None:
            return packed[4]
    clean = (host or "").strip().strip("[]").lower().rstrip(".")
    if clean in BLOCKED_METADATA_HOSTS:
        return True
    ip_obj, _ = parse_ip_any_form(clean)
    if ip_obj is not None and str(ip_obj) in BLOCKED_METADATA_HOSTS:
        return True
    return False
