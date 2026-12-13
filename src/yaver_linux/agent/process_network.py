"""Headless per-process network usage from per-socket TCP counters (`ss -tinp`), no privileges needed.

Two samples a few seconds apart give each process's real send/receive bytes and rate. Only the user's own
processes are visible; UDP/QUIC traffic (e.g. browser HTTP/3) has no byte counters in `ss` and is reported as
open UDP sockets, never estimated.
"""
from __future__ import annotations

import re
import time
from typing import Any

_USER_RE = re.compile(r'\("(?P<name>[^"]{1,64})",pid=(?P<pid>\d+),fd=\d+\)')
_SENT_RE = re.compile(r"\bbytes_sent:(\d+)")
_RECV_RE = re.compile(r"\bbytes_received:(\d+)")

SocketKey = tuple[str, str, int]


def parse_ss_tcp(text: str) -> dict[SocketKey, tuple[str, int, int]]:
    """Map (local, peer, pid) -> (process name, bytes_sent, bytes_received). Sockets without an owner are skipped."""
    rows: dict[SocketKey, tuple[str, int, int]] = {}
    current: tuple[str, str, str, int] | None = None
    for line in str(text or "").splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            current = None
            head, _, users = line.partition("users:(")
            addrs = [t for t in head.split() if ":" in t]
            u = _USER_RE.search(users) if users else None
            if u and len(addrs) >= 2:
                current = (addrs[-2], addrs[-1], u.group("name"), int(u.group("pid")))
            continue
        if current is None:
            continue
        sent, recv = _SENT_RE.search(line), _RECV_RE.search(line)
        local, peer, name, pid = current
        rows[(local, peer, pid)] = (name, int(sent[1]) if sent else 0, int(recv[1]) if recv else 0)
        current = None
    return rows


def summarize_process_traffic(before: dict, after: dict, *, seconds: float, limit: int = 10) -> dict[str, Any]:
    """Per-process byte deltas between two samples; a socket new in `after` counts from zero, a reset never goes negative."""
    seconds = max(float(seconds), 0.001)
    per: dict[tuple[str, int], dict[str, Any]] = {}
    for key, (name, sent, recv) in after.items():
        _, prev_sent, prev_recv = before.get(key, (name, 0, 0))
        tx = sent - prev_sent if sent >= prev_sent else sent
        rx = recv - prev_recv if recv >= prev_recv else recv
        entry = per.setdefault((name, key[2]), {"name": name, "pid": key[2], "tx_bytes": 0, "rx_bytes": 0, "sockets": 0})
        entry["tx_bytes"] += tx
        entry["rx_bytes"] += rx
        entry["sockets"] += 1
    procs = sorted(per.values(), key=lambda e: (e["rx_bytes"] + e["tx_bytes"], e["sockets"]), reverse=True)
    for e in procs:
        e["rx_bps"] = e["rx_bytes"] * 8 / seconds
        e["tx_bps"] = e["tx_bytes"] * 8 / seconds
    return {"seconds": seconds, "tcp_only": True, "processes": procs[: max(1, int(limit))]}


def count_udp_sockets(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for u in _USER_RE.finditer(str(text or "")):
        counts[u.group("name")] = counts.get(u.group("name"), 0) + 1
    return counts


def _rate(bps: float) -> str:
    if bps >= 1_000_000:
        return f"{bps / 1_000_000:.2f} Mbit/sn"
    if bps >= 1_000:
        return f"{bps / 1_000:.1f} kbit/sn"
    return f"{bps:.0f} bit/sn"


def measure_process_network(run, *, seconds: float = 5.0, limit: int = 10, cancel_event=None) -> dict[str, Any]:
    """Sample `ss` twice through the caller's safe runner and summarise. `run(argv, timeout)` returns {exit_code, output}."""
    seconds = min(max(float(seconds), 1.0), 15.0)
    first = run(["/usr/bin/ss", "-tinpH", "state", "established"], 4.0)
    if first.get("exit_code") != 0:
        return {"ok": False, "verified": False, "summary": "Süreç başına ağ sayaçları okunamadı (ss)."}
    started = time.monotonic()
    if cancel_event is not None and cancel_event.wait(seconds):
        return {"ok": False, "verified": False, "summary": "Ölçüm iptal edildi."}
    if cancel_event is None:
        time.sleep(seconds)
    second = run(["/usr/bin/ss", "-tinpH", "state", "established"], 4.0)
    elapsed = time.monotonic() - started
    if second.get("exit_code") != 0:
        return {"ok": False, "verified": False, "summary": "Süreç başına ağ sayaçları ikinci kez okunamadı (ss)."}
    data = summarize_process_traffic(parse_ss_tcp(first["output"]), parse_ss_tcp(second["output"]),
                                     seconds=elapsed, limit=limit)
    udp = run(["/usr/bin/ss", "-uapH"], 4.0)
    data["udp_sockets"] = count_udp_sockets(udp.get("output", "")) if udp.get("exit_code") == 0 else {}
    lines = [
        f"• {p['name']} (PID {p['pid']}): indirme {_rate(p['rx_bps'])}, yükleme {_rate(p['tx_bps'])} "
        f"({p['sockets']} TCP bağlantısı)"
        for p in data["processes"]
    ] or ["• Ölçüm süresinde kullanıcı süreçlerine ait kurulu TCP bağlantısı yok."]
    note = ("Yalnız TCP sayaçları ölçüldü; UDP/QUIC (ör. tarayıcı HTTP/3, oyun ve görüntülü görüşme) bayt sayacı vermez"
            + (f", açık UDP soketleri: {', '.join(f'{k} ×{v}' for k, v in sorted(data['udp_sockets'].items()))}"
               if data["udp_sockets"] else "")
            + ". Başka kullanıcıların ve sistem hizmetlerinin süreçleri görünmez.")
    data.update(ok=True, verified=True,
                summary=f"Süreç başına ağ kullanımı ({elapsed:.1f} sn gerçek ölçüm, ekransız):\n" + "\n".join(lines) + "\n" + note)
    return data
