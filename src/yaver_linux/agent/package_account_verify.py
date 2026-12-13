"""Exact verification of system-account changes made by a pacman package transaction.

When a package such as `clamav` is installed, pacman's systemd-sysusers hook appends the package-declared system
account to /etc/passwd, /etc/shadow and /etc/group. Guardian sees only metadata (size/mtime; contents of shadow
are unreadable and never read), so it used to raise a confirmed critical threat for an ordinary install.

A change is accepted as a verified package operation only when ALL of these hold:
- only size/mtime changed (no permission/owner/existence change) and only account files changed;
- the files' new mtime falls inside a pacman transaction recorded in /var/log/pacman.log;
- the added accounts are declared in /usr/lib/sysusers.d files owned by that transaction's packages;
- every account is a non-root system account without a login shell;
- each file grew by exactly the bytes of those accounts' lines (passwd/group read from the world-readable files,
  shadow/gshadow from the fixed systemd-sysusers line format).
Anything else stays a threat. Nothing here grants a standing exception.
"""
from __future__ import annotations

import re
import subprocess
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any, Callable, Iterable

ACCOUNT_KEYS = {"etc_passwd": "/etc/passwd", "etc_group": "/etc/group", "etc_shadow": "/etc/shadow",
                "etc_gshadow": "/etc/gshadow"}
PACMAN_LOG = Path("/var/log/pacman.log")
PACMAN_LOCK = Path("/var/lib/pacman/db.lck")
_LINE_RE = re.compile(r"^\[(?P<ts>[^\]]+)\] \[ALPM\] (?P<msg>.*)$")
_PKG_RE = re.compile(r"^(installed|upgraded|reinstalled|downgraded) (\S+) \(")
_NOLOGIN = {"nologin", "false"}
# Hooks (systemd-sysusers) run right after "transaction completed".
_WINDOW_BEFORE_S = 5
_WINDOW_AFTER_S = 120


def _parse_ts(raw: str) -> float | None:
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return None


def parse_pacman_transactions(log_text: str) -> list[dict[str, Any]]:
    """[{start, end, packages}] for each ALPM transaction in the log text."""
    out: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in log_text.splitlines():
        m = _LINE_RE.match(line)
        if not m:
            continue
        ts = _parse_ts(m.group("ts"))
        msg = m.group("msg")
        if ts is None:
            continue
        if msg.startswith("transaction started"):
            cur = {"start": ts, "end": ts, "packages": []}
            out.append(cur)
        elif cur is not None and msg.startswith("transaction completed"):
            cur["end"] = ts
            cur = None
        elif cur is not None:
            pm = _PKG_RE.match(msg)
            if pm:
                cur["packages"].append(pm.group(2))
                cur["end"] = ts
    return out


def read_pacman_log_tail(path: Path = PACMAN_LOG, max_bytes: int = 512 * 1024) -> str:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes))
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def pacman_activity_near(ts: float, *, log_text: str | None = None, lock: Path = PACMAN_LOCK) -> bool:
    """True while pacman holds its lock or a transaction ended moments ago (used to defer realtime alerts)."""
    if lock.exists():
        return True
    for tx in parse_pacman_transactions(log_text if log_text is not None else read_pacman_log_tail()):
        if tx["start"] - _WINDOW_BEFORE_S <= ts <= tx["end"] + _WINDOW_AFTER_S:
            return True
    return False


def _default_package_files(pkg: str) -> list[str]:
    try:
        res = subprocess.run(["pacman", "-Qlq", pkg], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return []
    return [p for p in res.stdout.splitlines() if p.startswith("/usr/lib/sysusers.d/") and p.endswith(".conf")]


def _default_read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _declared_accounts(packages: Iterable[str], package_files: Callable[[str], list[str]],
                       read_text: Callable[[str], str]) -> tuple[set[str], set[str]]:
    users: set[str] = set()
    groups: set[str] = set()
    for pkg in packages:
        for conf in package_files(pkg):
            if not conf.startswith("/usr/lib/sysusers.d/"):
                continue
            for raw in read_text(conf).splitlines():
                parts = raw.split()
                if len(parts) < 2 or parts[0].startswith("#"):
                    continue
                kind, name = parts[0], parts[1]
                if kind in ("u", "u!"):
                    users.add(name)
                    groups.add(name)
                elif kind == "g":
                    groups.add(name)
    return users, groups


def _entries(text: str) -> dict[str, str]:
    return {line.split(":", 1)[0]: line for line in text.splitlines() if ":" in line}


def _subset_with_sum(cands: dict[str, list[int]], target: int) -> list[str] | None:
    """Names whose (one-of) line lengths add up to target exactly; smallest subset first."""
    names = sorted(cands)
    for r in range(1, len(names) + 1):
        for combo in combinations(names, r):
            sums = {0}
            for n in combo:
                sums = {s + v for s in sums for v in cands[n]}
            if target in sums:
                return list(combo)
    return None


def verify_account_file_changes(
    changes: list[dict[str, Any]],
    *,
    log_text: str | None = None,
    package_files: Callable[[str], list[str]] = _default_package_files,
    read_text: Callable[[str], str] = _default_read_text,
) -> dict[str, Any]:
    fail = lambda why: {"verified": False, "reason_tr": why, "accounts": [], "packages": []}  # noqa: E731
    if not changes or any(c.get("key") not in ACCOUNT_KEYS for c in changes):
        return fail("Yalnız hesap dosyaları doğrulanabilir.")
    for c in changes:
        fields = c.get("fields") or {}
        if set(fields) - {"size", "mtime"} or "size" not in fields or "mtime" not in fields:
            return fail("İzin, sahip veya varlık değişikliği paket hesabı eklenmesiyle açıklanamaz.")
        a, b = fields["size"]
        if not isinstance(a, int) or not isinstance(b, int) or b <= a:
            return fail("Dosya büyümedi; hesap eklenmesiyle açıklanamaz.")

    mtimes = [float(c["fields"]["mtime"][1]) for c in changes]
    txs = parse_pacman_transactions(log_text if log_text is not None else read_pacman_log_tail())
    covering = [t for t in txs if all(t["start"] - _WINDOW_BEFORE_S <= m <= t["end"] + _WINDOW_AFTER_S for m in mtimes)]
    tx_packages = sorted({p for t in covering for p in t["packages"]})
    if not tx_packages:
        return fail("Değişiklik zamanında kayıtlı bir paket işlemi yok.")

    users, groups = _declared_accounts(tx_packages, package_files, read_text)
    if not users and not groups:
        return fail("İşlemdeki paketler sistem hesabı tanımlamıyor.")

    passwd = _entries(read_text("/etc/passwd"))
    group = _entries(read_text("/etc/group"))
    for name in users:
        line = passwd.get(name)
        if line is None:
            continue
        f = line.split(":")
        if len(f) < 7 or not f[2].isdigit() or int(f[2]) == 0 or int(f[2]) >= 1000 or Path(f[6]).name not in _NOLOGIN:
            return fail(f"{name} hesabı yetkili veya oturum açabilen bir hesap; kabul edilmedi.")

    lastchg = int(max(mtimes) // 86400)
    chosen: dict[str, list[str]] = {}
    for c in changes:
        key = c["key"]
        a, b = c["fields"]["size"]
        delta = b - a
        if key == "etc_passwd":
            cands = {n: [len(passwd[n]) + 1] for n in users if n in passwd}
        elif key == "etc_group":
            cands = {n: [len(group[n]) + 1] for n in groups if n in group}
        elif key == "etc_shadow":
            cands = {n: [len(f"{n}:{p}:{lastchg}::::::\n") for p in ("!*", "!", "*")] for n in users if n in passwd}
        else:  # etc_gshadow
            cands = {n: [len(f"{n}:{p}::\n") for p in ("!*", "!", "*")] for n in groups if n in group}
        picked = _subset_with_sum(cands, delta)
        if picked is None:
            return fail(f"{ACCOUNT_KEYS[key]} boyut farkı ({delta} bayt) paketin tanımladığı hesaplarla birebir eşleşmiyor.")
        chosen[key] = picked
    if "etc_passwd" in chosen and "etc_shadow" in chosen and set(chosen["etc_passwd"]) != set(chosen["etc_shadow"]):
        return fail("passwd ve shadow eklemeleri aynı hesaplara ait değil.")
    accounts = sorted({n for v in chosen.values() for n in v})
    pkgs = [p for p in tx_packages if set(accounts) & set().union(*_declared_accounts([p], package_files, read_text))]
    return {
        "verified": True,
        "accounts": accounts,
        "packages": pkgs,
        "reason_tr": (f"Doğrulanmış paket işlemi: {', '.join(pkgs)} paketi kurulurken tanımladığı sistem hesabı "
                      f"({', '.join(accounts)}) eklendi; boyut farkı birebir eşleşti, oturum açamayan sistem hesabı."),
    }
