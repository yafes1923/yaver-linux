"""Read-only, on-demand security investigation (no AI, no root, no secret contents).

Collects what an unprivileged user can actually see:
* processes: name, executable path (``/proc/<pid>/exe``), owning package (``pacman -Qo``), deleted-binary flag;
  command lines are never reported (they can carry tokens);
* network: established/outbound inet connections of visible processes and listening TCP sockets;
* persistence: user autostart entries and user systemd units (only their Exec/ExecStart line).

Findings are split into suspicious, unknown (unpackaged but explainable) and legitimate. The report always
states what could not be seen; it never declares the computer completely safe.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

_SUSPICIOUS_DIRS = ("/tmp/", "/var/tmp/", "/dev/shm/", "/run/user/")
_USER_APP_HINTS = (
    "/.local/share/steam/", "/steamapps/", "/.steam/", "/opt/", "/.local/share/flatpak/", "/var/lib/flatpak/",
    "/snap/", "/.var/app/", "/appimage", "/.local/bin/", "/.cargo/bin/", "/go/bin/", "/node_modules/",
    "/.venv/", "/venv/", "/projects/", "/.vscode/", "/.local/lib/python", "/.local/share/jetbrains",
)
_ODD_PORTS = {
    4444: "Metasploit varsayılanı", 1337: "arka kapı araçlarında yaygın", 31337: "arka kapı araçlarında yaygın",
    6666: "IRC (botnet komuta)", 6667: "IRC (botnet komuta)", 6668: "IRC", 6669: "IRC",
    9001: "Tor aktarıcı", 9050: "Tor SOCKS", 9150: "Tor Browser SOCKS", 3333: "kripto madenci havuzu",
    5555: "ADB/uzak kabuk", 14444: "kripto madenci havuzu", 45700: "kripto madenci havuzu",
}


_MASQUERADE_RE = re.compile(
    r"(?i)^(?:kworker|kthreadd|ksoftirqd|kswapd|migration|rcu_|watchdog|irq/|systemd|dbus-daemon|dbus-broker|sshd|"
    r"cron|crond|init|udevd|polkitd|pipewire|wireplumber|plasmashell|kwin_wayland|xorg|sddm|login|agetty)")


_KNOWN_LISTEN = {
    5355: "systemd-resolved LLMNR", 5353: "mDNS/Avahi", 1716: "KDE Connect", 27036: "Steam Uzaktan Oynatma",
    27040: "Steam yerel aktarım", 22: "SSH", 631: "CUPS yazıcı", 57621: "Spotify yerel keşif", 8384: "Syncthing arayüzü",
    22000: "Syncthing", 53: "DNS", 7070: "AnyDesk", 3389: "RDP uzak masaüstü", 5900: "VNC uzak masaüstü",
}


def _low(s: str) -> str:
    return str(s or "").casefold()


def _is_hidden_path(path: str) -> bool:
    return any(part.startswith(".") and part not in (".", "..") for part in Path(path).parts)


def _pacman_owners(paths: list[str], timeout_s: float = 8.0) -> dict[str, str | None]:
    """Owning package for each path, None when no package owns it (unknown when pacman is missing)."""
    out: dict[str, str | None] = {}
    pac = shutil.which("pacman")
    if not pac or not paths:
        return out
    for i in range(0, len(paths), 80):
        chunk = paths[i:i + 80]
        try:
            r = subprocess.run([pac, "-Qo", *chunk], capture_output=True, text=True, timeout=timeout_s,
                               env={**os.environ, "LC_ALL": "C"})
        except (OSError, subprocess.TimeoutExpired):
            continue
        for ln in r.stdout.splitlines():
            m = re.match(r"^(/\S.*) is owned by (\S+) ", ln)
            if m:
                out[m.group(1)] = m.group(2)
        for ln in r.stderr.splitlines():
            m = re.search(r"No package owns (/.*)$", ln)
            if m:
                out[m.group(1).strip()] = None
    return out


def collect_security_data(*, max_processes: int = 600) -> dict[str, Any]:
    import psutil

    t0 = time.monotonic()
    uid = os.getuid()
    procs: list[dict[str, Any]] = []
    hidden = 0
    for p in psutil.process_iter(["pid", "name", "username", "uids"]):
        if len(procs) >= max_processes:
            break
        info = p.info
        try:
            exe = p.exe()
        except (psutil.AccessDenied, psutil.ZombieProcess):
            hidden += 1
            continue
        except psutil.NoSuchProcess:
            continue
        if not exe:  # kernel threads
            continue
        deleted = exe.endswith(" (deleted)")
        procs.append({"pid": info["pid"], "name": str(info.get("name") or "")[:60], "exe": exe.replace(" (deleted)", ""),
                      "user": str(info.get("username") or ""), "exe_deleted": deleted,
                      "own": bool(info.get("uids") and info["uids"].real == uid)})
    real = {p["exe"]: os.path.realpath(p["exe"]) for p in procs if not p["exe_deleted"]}
    owners = _pacman_owners(sorted(set(real.values())))
    for p in procs:
        p["package"] = owners.get(real.get(p["exe"], p["exe"]), "?") if owners else "?"

    conns: list[dict[str, Any]] = []
    try:
        for c in psutil.net_connections(kind="inet"):
            if not c.raddr or c.status not in ("ESTABLISHED", "SYN_SENT"):
                continue
            ip = str(c.raddr.ip)
            if ip.startswith("127.") or ip in ("::1",) or ip.startswith("::ffff:127."):
                continue
            conns.append({"pid": c.pid, "raddr": ip, "rport": int(c.raddr.port), "status": c.status,
                          "lport": int(c.laddr.port) if c.laddr else 0})
    except (psutil.AccessDenied, OSError):
        pass

    from .guardian import read_listening_ports
    listening = read_listening_ports()

    autostart: list[dict[str, Any]] = []
    home = Path.home()
    for d, key in ((home / ".config" / "autostart", "Exec="), (home / ".config" / "systemd" / "user", "ExecStart=")):
        if not d.is_dir():
            continue
        for f in sorted(d.rglob("*.desktop" if key == "Exec=" else "*.service"))[:80]:
            try:
                # Configuration file: only the command line that would run is kept.
                line = next((ln for ln in f.read_text(errors="ignore").splitlines() if ln.startswith(key)), "")
            except OSError:
                continue
            autostart.append({"path": str(f), "exec": line.split("=", 1)[-1].strip()[:200]})
    return {
        "processes": procs, "connections": conns, "listening": listening, "autostart": autostart,
        "visibility": {"root": os.geteuid() == 0, "hidden_processes": hidden},
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }


def _exe_verdict(p: dict[str, Any]) -> tuple[str, str]:
    exe = str(p.get("exe") or "")
    low = _low(exe)
    if p.get("exe_deleted"):
        from .realtime_guardian import deleted_exe_explained_by_package_upgrade
        if deleted_exe_explained_by_package_upgrade(int(p.get("pid") or 0), exe + " (deleted)"):
            return "legitimate", "paket güncellendi; program yeniden başlatılmayı bekliyor"
        return "suspicious", "çalışan program dosyası diskten silinmiş"
    if any(low.startswith(d) for d in _SUSPICIOUS_DIRS):
        if "/.mount_" in low:
            return "unknown", "AppImage (bağlı geçici dizinden çalışıyor)"
        return "suspicious", "geçici dizinden (/tmp, /dev/shm…) çalışıyor"
    if p.get("package") not in (None, "?", ""):
        return "legitimate", f"{p['package']} paketine ait"
    if any(h in low for h in _USER_APP_HINTS):
        return "unknown", "paket yöneticisi dışı ama bilinen kullanıcı uygulaması konumu"
    if "/home/" in low and p.get("package") in (None, "?"):
        if "/.cache/" in low:
            return "suspicious", "önbellek dizininden (~/.cache) çalışan paketsiz program"
        if _MASQUERADE_RE.match(str(p.get("name") or "")) or _MASQUERADE_RE.match(Path(exe).name):
            return "suspicious", "sistem/çekirdek süreci adını taşıyan, ev dizininden çalışan paketsiz program"
        if _is_hidden_path(exe):
            return "unknown", "kullanıcı başına kurulu program (gizli dizin, paket yöneticisi dışı)"
    if p.get("package") is None:
        return "unknown", "hiçbir pakete ait değil"
    return "unknown", "paket sahipliği doğrulanamadı"


def classify_findings(data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {"suspicious": [], "unknown": [], "legitimate": []}
    verdict_by_pid: dict[int, str] = {}
    for p in data.get("processes") or []:
        v, why = _exe_verdict(p)
        verdict_by_pid[int(p["pid"])] = v
        name = str(p.get("name") or "")
        base = Path(str(p.get("exe") or "")).name
        if v == "legitimate" and name and base and _low(name)[:8] not in _low(base) and _low(base)[:8] not in _low(name):
            # Name differs from the binary: common for interpreters/wrappers, so only "unknown".
            if not re.match(r"(?i)^(python|perl|ruby|node|java|bash|sh|wine|electron|bwrap|qemu|ld-linux)", base):
                v, why = "unknown", f"süreç adı ({name}) program dosyasından ({base}) farklı"
        out[v].append({"kind": "process", "pid": p["pid"], "name": name, "exe": p.get("exe"), "reason": why})
    seen_conn: set[tuple] = set()
    for c in data.get("connections") or []:
        pid = c.get("pid")
        ckey = (pid, c.get("raddr"), c.get("rport"))
        if ckey in seen_conn:
            continue
        seen_conn.add(ckey)
        port = int(c.get("rport") or 0)
        reasons = []
        if pid is not None and verdict_by_pid.get(int(pid)) == "suspicious":
            reasons.append("şüpheli süreçten dış bağlantı")
        if port in _ODD_PORTS:
            reasons.append(f"alışılmadık uzak port {port} ({_ODD_PORTS[port]})")
        entry = {"kind": "connection", "pid": pid, "raddr": c.get("raddr"), "rport": port,
                 "reason": "; ".join(reasons) or "olağan port"}
        if reasons:
            out["suspicious"].append(entry)
        elif pid is None:
            out["unknown"].append({**entry, "reason": "sahibi görülemeyen bağlantı (başka kullanıcı/sistem)"})
    for a in data.get("autostart") or []:
        ex = _low(a.get("exec"))
        cmd = ex.split()[0] if ex.split() else ""
        if any(cmd.startswith(d) for d in _SUSPICIOUS_DIRS) or (cmd.startswith("/home/") and _is_hidden_path(cmd)
                                                                and not any(h in cmd for h in _USER_APP_HINTS)):
            out["suspicious"].append({"kind": "autostart", "path": a.get("path"), "exec": a.get("exec"),
                                      "reason": "oturum açılışında geçici/gizli dizinden program başlatıyor"})
    return out


def format_report_tr(found: dict[str, list[dict[str, Any]]], data: dict[str, Any]) -> str:
    procs = data.get("processes") or []
    vis = data.get("visibility") or {}
    sus, unk, leg = found["suspicious"], found["unknown"], found["legitimate"]
    lines = ["Güvenlik incelemesi (salt okunur, yerel; yapay zekâ kullanılmadı):"]
    if sus:
        lines.append(f"\n⚠ Şüpheli bulgular ({len(sus)}):")
        for f in sus[:12]:
            if f["kind"] == "process":
                lines.append(f"• Süreç {f['name']} (PID {f['pid']}) — {f['exe']}: {f['reason']}")
            elif f["kind"] == "connection":
                lines.append(f"• Bağlantı PID {f['pid']} → {f['raddr']}:{f['rport']}: {f['reason']}")
            else:
                lines.append(f"• Otomatik başlatma {f['path']} → {f['exec']}: {f['reason']}")
        lines.append("Öneri: süreci sonlandırmadan önce program dosyasının kaynağını doğrula; emin değilsen "
                     "bağlantıyı kesip Sistem Sağlığı ve Güvenlik ekranında tam tarama yap.")
    else:
        lines.append("\nŞüpheli bulgu yok (görülebilen alanlarda).")
    if unk:
        lines.append(f"\nBilinmeyen/doğrulanamayan ({len(unk)}) — zararlı olduğu anlamına gelmez:")
        groups: dict[tuple, list[dict[str, Any]]] = {}
        for f in unk:
            key = (f["kind"], str(Path(str(f.get("exe") or "")).parent) if f["kind"] == "process" else f.get("raddr"), f["reason"])
            groups.setdefault(key, []).append(f)
        for (kind, where, reason), items in list(groups.items())[:8]:
            if kind == "process":
                names = sorted({str(i.get("name") or "") for i in items})
                lines.append(f"• {', '.join(names[:4])}{' …' if len(names) > 4 else ''} ({len(items)} süreç, {where}): {reason}")
            else:
                lines.append(f"• {where}:{items[0].get('rport')} ({len(items)} bağlantı): {reason}")
        if len(groups) > 8:
            lines.append(f"• … ve {len(groups) - 8} grup daha")
    conns = data.get("connections") or []
    public = [l for l in data.get("listening") or [] if l.get("public")]
    lines.append(f"\nİncelenen: {len(procs)} süreç ({len(leg)} paket yöneticisine ait), {len(conns)} dış bağlantı, "
                 f"{len(public)} dışa açık dinleyen port, {len(data.get('autostart') or [])} otomatik başlatma kaydı.")
    if public:
        lines.append("Dışa açık portlar: " + ", ".join(
            f"{l['ip']}:{l['port']}" + (f" ({_KNOWN_LISTEN[l['port']]})" if l["port"] in _KNOWN_LISTEN else " (tanınmayan)")
            for l in public[:10]))
    lines.append(
        f"\nSınırlar: Yaver yönetici yetkisi olmadan çalıştığı için {int(vis.get('hidden_processes') or 0)} sürecin program "
        "dosyası ve başka kullanıcılara/sisteme ait bağlantıların sahibi görünmeyen alanlardır; çekirdek düzeyi gizlenme "
        "(rootkit) bu yöntemle saptanamaz. Bu yüzden sonuç 'görülebilen alanlarda' geçerlidir.")
    return "\n".join(lines)


def investigate() -> dict[str, Any]:
    data = collect_security_data()
    found = classify_findings(data)
    return {
        "ok": True,
        "verified": True,
        "suspicious_count": len(found["suspicious"]),
        "unknown_count": len(found["unknown"]),
        "suspicious": found["suspicious"][:20],
        "unknown": found["unknown"][:20],
        "duration_ms": data.get("duration_ms"),
        "summary": format_report_tr(found, data),
    }
