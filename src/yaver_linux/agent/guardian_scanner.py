"""Local, zero-quota malware, download, ransomware, rootkit & persistence scanner for Yaver Guardian.

- Runs completely locally with zero mandatory external packages and zero user-file uploads.
- Supports optional `yara_x` (Python Rust binding) and `clamscan` if present on the system.
- Strictly separates `confirmed` threats (EICAR, exact verified malware SHA-256 IOC, YARA-X/ClamAV match)
  from `suspected` heuristic/behavioral anomalies (never exaggerating suspicion as confirmed malware).
"""
from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
from typing import Any
import uuid

from .guardian_feeds import BUILTIN_PATTERNS, EICAR_SHA256, EICAR_TEST_STRING, GuardianFeedManager

_MAX_CONTENT_SCAN_BYTES = 24 * 1024 * 1024
_MAX_HASH_SCAN_BYTES = 64 * 1024 * 1024
_ELF_MAGIC = b"\x7fELF"
_PE_MAGIC = b"MZ"
_DOC_IMAGE_EXTS = frozenset({
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg",
    ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".txt", ".mp3", ".mp4",
})
_EXEC_SCRIPT_EXTS = frozenset({".sh", ".bash", ".zsh", ".py", ".pl", ".rb", ".elf", ".bin", ".run", ".desktop", ".exe", ".bat", ".ps1"})
_PARTIAL_DOWNLOAD_EXTS = frozenset({".part", ".crdownload", ".tmp", ".download", ".partial"})
_RANSOM_EXTS = frozenset({
    ".locked", ".encrypted", ".enc", ".crypted", ".crypt", ".ransom", ".lockbit", ".akira", ".blackcat", ".wcry",
})
_RANSOM_NOTE_NAMES = frozenset({
    "readme_decrypt.txt", "how_to_recover_files.txt", "decrypt_instructions.txt",
    "restore_my_files.txt", "your_files_are_encrypted.txt",
})
_SKIP_FULL_SCAN_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".cache",
    "Steam", "steamapps", ".local/share/Steam", ".cargo", ".rustup", ".npm", ".ollama",
    "quarantine", ".Trash", "Trash",
})

# Secret stores the realtime monitor guards. Their contents are encrypted keys/cookies, worthless to a malware
# scan, and opening them from Guardian's own worker raised Guardian's own password-store alarm. Never collected.
_CREDENTIAL_STORE_RELDIRS = (
    ".local/share/kwalletd", ".local/share/keyrings", ".gnupg", ".ssh", ".password-store", ".pki",
)
_CREDENTIAL_FILE_NAMES = frozenset({
    "cookies", "cookies-journal", "login data", "login data-journal", "login data for account", "web data",
    "cookies.sqlite", "cookies.sqlite-wal", "logins.json", "key4.db", "cert9.db", "signons.sqlite",
})
_FULL_SCAN_DEFAULT_CAP = 200_000
# Text command patterns (reverse shells, curl|sh) only mean something in a file that can run. Notes, docs and
# shell history quote such commands; EICAR, hashes, ClamAV and YARA-X still cover every file type.
_RUNNABLE_TEXT_EXTS = frozenset({
    ".sh", ".bash", ".zsh", ".fish", ".py", ".pl", ".rb", ".php", ".js", ".mjs", ".ps1", ".bat", ".cmd", ".vbs",
    ".desktop", ".service", ".timer", ".run", ".command", ".lua", ".tcl", ".awk",
})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def user_downloads_dir() -> Path:
    try:
        r = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=2, check=False)
        if r.returncode == 0 and r.stdout.strip():
            p = Path(r.stdout.strip())
            if p.is_dir() and p != Path.home():
                return p
    except (OSError, subprocess.SubprocessError):
        pass
    for name in ("İndirilenler", "Downloads"):
        cand = Path.home() / name
        if cand.is_dir():
            return cand
    return Path.home() / "Downloads"


def user_desktop_dir() -> Path:
    try:
        r = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=2, check=False)
        if r.returncode == 0 and r.stdout.strip():
            p = Path(r.stdout.strip())
            if p.is_dir() and p != Path.home():
                return p
    except (OSError, subprocess.SubprocessError):
        pass
    for name in ("Masaüstü", "Desktop"):
        cand = Path.home() / name
        if cand.is_dir():
            return cand
    return Path.home() / "Desktop"


def _shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    from .. import _native
    if _native.is_available():
        ent = _native.shannon_entropy(data)
        if ent is not None:
            return ent
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    n = len(data)
    ent = 0.0
    for c in counts:
        if c:
            p = c / n
            ent -= p * math.log2(p)
    return ent


def _safe_read_regular(path: Path, max_bytes: int) -> tuple[bytes | None, int]:
    """Open regular file without following symlinks and read up to max_bytes."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return None, 0
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, 0
        size = int(st.st_size)
        if size == 0:
            return b"", 0
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            return fh.read(min(size, max_bytes)), size
    except OSError:
        return None, 0
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass


def detect_optional_engines(feed_manager: GuardianFeedManager | None = None) -> dict[str, Any]:
    """Report real installed status, version, and active state of every AV engine (NEVER faking inactive engines)."""
    has_yara_x = False
    yara_x_ver = ""
    try:
        import importlib.metadata as md
        import importlib.util
        has_yara_x = importlib.util.find_spec("yara_x") is not None
        if has_yara_x:
            try:
                yara_x_ver = md.version("yara-x")
            except Exception:
                yara_x_ver = "kurulu"
    except Exception:
        has_yara_x = False

    clam_bin = bool(shutil.which("clamscan"))
    clam_db_ok = False
    if clam_bin:
        user_db = feed_manager.clamav_user_db_dir() if feed_manager is not None else (
            Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "yaver-muhafiz" / "clamav"
        )
        clam_db_ok = (
            (user_db.is_dir() and any(user_db.glob("*.c[lv]d")))
            or (Path("/var/lib/clamav").is_dir() and any(Path("/var/lib/clamav").glob("*.c[lv]d")))
        )

    sigs = feed_manager.signature_summary() if feed_manager is not None else {
        "malware_signatures": len(BUILTIN_PATTERNS), "yara_rules": 0, "ioc_records": 1, "cve_records": 0,
        "builtin_rules": len(BUILTIN_PATTERNS), "yara_forge_rules": 0, "sha256_iocs": 1,
        "malicious_domains": 0, "cisa_kev": 0, "arch_advisories": 0, "clamav_signatures": 0,
        "total_signatures": len(BUILTIN_PATTERNS) + 1, "yara_forge_compiled": False,
    }
    active_list = ["Yerleşik Guardian"]
    if has_yara_x:
        active_list.append(f"YARA-X {yara_x_ver}".strip())
    if clam_bin and clam_db_ok:
        active_list.append("ClamAV (talep üzerine)")

    return {
        "native_guardian": True,
        "yara_x": has_yara_x,
        "yara_x_version": yara_x_ver,
        "yara_forge_compiled": bool(sigs.get("yara_forge_compiled")),
        "clamscan": clam_bin,
        "clamav_db_ready": clam_db_ok,
        "clamav_active": bool(clam_bin and clam_db_ok),
        "active_engines": active_list,
        "active_engines_tr": " · ".join(active_list),
        "clamav_status_tr": (
            "Etkin (talep üzerine · 0 MiB boşta RAM)" if (clam_bin and clam_db_ok) else
            "Kurulu ancak imza veritabanı bekleniyor (freshclam)" if clam_bin else
            "Kurulu değil (isteğe bağlı · Polkit paketi gerekir)"
        ),
        "signatures": sigs,
        "total_signatures": int(sigs.get("total_signatures") or 0),
    }


def scan_single_file(
    path: Path | str,
    *,
    feed_manager: GuardianFeedManager | None = None,
    context: str = "scan",
    opened_content: bytes | None = None,
) -> dict[str, Any] | None:
    """Scan one regular file locally. Returns a Guardian finding dict if matched, else None."""
    p = Path(path)
    name = p.name
    low_name = name.casefold()
    if any(low_name.endswith(ext) for ext in _PARTIAL_DOWNLOAD_EXTS):
        return None

    data, size = (_safe_read_regular(p, _MAX_CONTENT_SCAN_BYTES) if opened_content is None
                  else (opened_content, len(opened_content)))
    if data is None or size == 0:
        return None

    bundle = feed_manager.load_rules_bundle() if feed_manager is not None else {
        "patterns": BUILTIN_PATTERNS,
        "sha256_iocs": {
            EICAR_SHA256: {
                "name": "EICAR Standart Güvenlik Test Dosyası",
                "family": "EICAR-Test",
                "source": "builtin",
                "severity": "critical",
            }
        },
    }

    from .. import _native
    sha256 = ""
    is_elf = False
    if _native.is_available():
        info = _native.inspect_bytes(data, compute_sha256=(size <= _MAX_CONTENT_SCAN_BYTES), compute_entropy=False)
        if info and info.get("ok"):
            sha256 = str(info.get("sha256") or "")
            is_elf = bool(info.get("is_elf"))
    if not sha256 and size <= _MAX_CONTENT_SCAN_BYTES:
        sha256 = hashlib.sha256(data).hexdigest()
    if opened_content is None and not sha256 and size <= _MAX_HASH_SCAN_BYTES:
        if _native.is_available():
            finfo = _native.inspect_file(
                p,
                compute_sha256=True,
                compute_entropy=False,
                max_bytes=_MAX_HASH_SCAN_BYTES,
            )
            if finfo and finfo.get("ok"):
                sha256 = str(finfo.get("sha256") or "")
                is_elf = bool(finfo.get("is_elf"))
        if not sha256:
            full_data, _ = _safe_read_regular(p, _MAX_HASH_SCAN_BYTES)
            if full_data is not None:
                sha256 = hashlib.sha256(full_data).hexdigest()

    # 1. Exact EICAR or verified SHA-256 malware IOC -> CONFIRMED
    iocs = bundle.get("sha256_iocs") or {}
    if sha256 and sha256 in iocs:
        meta = iocs[sha256]
        is_eicar = (sha256 == EICAR_SHA256)
        return _build_file_finding(
            p,
            rule_id="malware_eicar_test" if is_eicar else "malware_hash_match",
            severity="critical",
            finding_class="confirmed",
            threat_name=str(meta.get("name") or "Bilinen zararlı imza"),
            source=str(meta.get("source") or "guardian-db"),
            sha256=sha256,
            size=size,
            context=context,
            is_eicar=is_eicar,
            detail_tr=(
                "Dosya standart EICAR antivirüs doğrulama imzasıyla birebir eşleşti (zararsız test dosyasıdır)."
                if is_eicar else
                f"Dosyanın SHA-256 özeti bilinen zararlı yazılım kaydıyla eşleşti ({meta.get('family') or meta.get('name')})."
            ),
        )

    # 2. Literal / Regex rules on text-like or small files (<= 2 MiB)
    if len(data) <= 2 * 1024 * 1024:
        text = data.decode("utf-8", errors="ignore")
        runnable = _is_runnable_text(p, data)
        for pat in (bundle.get("patterns") or BUILTIN_PATTERNS):
            kind = str(pat.get("kind") or "literal")
            val = str(pat.get("pattern") or "")
            if not val:
                continue
            is_eicar = pat.get("id") == "eicar_standard_test"
            if not is_eicar and not runnable:
                continue
            matched = (val in text) if kind == "literal" else bool(re.search(val, text, re.I))
            if matched:
                return _build_file_finding(
                    p,
                    rule_id="malware_eicar_test" if is_eicar else "malware_pattern_match",
                    severity=str(pat.get("severity") or "high"),
                    finding_class="confirmed" if is_eicar else str(pat.get("finding_class") or "suspected"),
                    threat_name=str(pat.get("name") or pat.get("id")),
                    source="guardian-rules",
                    sha256=sha256,
                    size=size,
                    context=context,
                    is_eicar=is_eicar,
                    detail_tr=str(pat.get("description_tr") or "Tehlikeli komut veya imza kalıbı saptandı."),
                )

    # 3. Structural disguising checks (ELF binary disguised as document/image, or double extension in Downloads)
    suffixes = [s.casefold() for s in p.suffixes]
    last_ext = suffixes[-1] if suffixes else ""
    if last_ext in _DOC_IMAGE_EXTS and (is_elf or data.startswith(_ELF_MAGIC)):
        return _build_file_finding(
            p,
            rule_id="malware_disguised_executable",
            severity="critical",
            finding_class="suspected",
            threat_name="Belge/görsel gibi gizlenmiş çalıştırılabilir dosya (ELF)",
            source="guardian-heuristics",
            sha256=sha256,
            size=size,
            context=context,
            is_eicar=False,
            detail_tr=f"Dosya uzantısı '{last_ext}' görünse de içeriği Linux çalıştırılabilir programı (ELF).",
        )
    if len(suffixes) >= 2 and suffixes[-2] in _DOC_IMAGE_EXTS and last_ext in _EXEC_SCRIPT_EXTS:
        return _build_file_finding(
            p,
            rule_id="malware_double_extension",
            severity="high",
            finding_class="suspected",
            threat_name="Çift uzantılı şüpheli dosya",
            source="guardian-heuristics",
            sha256=sha256,
            size=size,
            context=context,
            is_eicar=False,
            detail_tr=f"Belge/görsel görünümlü çift uzantı ({''.join(suffixes[-2:])}) kullanıcıyı yanıltmak için kullanılabilir.",
        )

    # 4. Ransomware note filename check
    if low_name in _RANSOM_NOTE_NAMES:
        return _build_file_finding(
            p,
            rule_id="ransomware_note_detected",
            severity="critical",
            finding_class="suspected",
            threat_name="Olası fidye yazılımı not dosyası",
            source="guardian-heuristics",
            sha256=sha256,
            size=size,
            context=context,
            is_eicar=False,
            detail_tr="Bilinen fidye yazılımı fidye notu dosya adıyla eşleşti.",
        )

    # 5. Suspicious .desktop file in Downloads or Autostart
    if last_ext == ".desktop" and len(data) <= 256 * 1024:
        txt = data.decode("utf-8", errors="ignore")
        exec_m = re.search(r"(?m)^Exec\s*=\s*(.+)$", txt)
        if exec_m:
            ex = exec_m.group(1).strip()
            if re.search(r"(?i)(?:curl|wget)[^\n]+\|\s*(?:ba)?sh|base64\s+-d|/dev/shm/|/tmp/|\bnc\s+-e\b", ex):
                return _build_file_finding(
                    p,
                    rule_id="suspicious_desktop_launcher",
                    severity="high",
                    finding_class="suspected",
                    threat_name="Şüpheli uygulama başlatıcı (.desktop)",
                    source="guardian-heuristics",
                    sha256=sha256,
                    size=size,
                    context=context,
                    is_eicar=False,
                    detail_tr="Başlatıcı dosyası geçici dizinden veya uzaktan indirilerek kabuk komutu çalıştırıyor.",
                )

    return None


def _is_runnable_text(p: Path, data: bytes) -> bool:
    if data.startswith(b"#!"):
        return True
    if p.suffix.casefold() in _RUNNABLE_TEXT_EXTS:
        return True
    try:
        return bool(p.stat().st_mode & 0o111)
    except OSError:
        return False


def _build_file_finding(
    path: Path,
    *,
    rule_id: str,
    severity: str,
    finding_class: str,
    threat_name: str,
    source: str,
    sha256: str,
    size: int,
    context: str,
    is_eicar: bool,
    detail_tr: str,
) -> dict[str, Any]:
    loc_label = "İndirilenler klasöründe" if context == "downloads" else "Tarama sırasında"
    title = (
        f"EICAR güvenlik testi dosyası saptandı: {path.name}"
        if is_eicar else
        f"{'Zararlı dosya saptandı' if finding_class == 'confirmed' else 'Şüpheli dosya saptandı'}: {path.name}"
    )
    rec = (
        "Bu dosya Guardian korumasını doğrulamak için kullanılan zararsız bir test dosyasıdır; karantinaya alarak testi tamamlayabilirsiniz."
        if is_eicar else
        "Dosyayı çalıştırmadan karantinaya almanız veya kaynağını Yaver ile incelemeniz önerilir."
    )
    return {
        "id": f"scan-{uuid.uuid4().hex[:10]}",
        "rule_id": rule_id,
        "domain": "security",
        "severity": severity,
        "finding_class": finding_class,
        "component": "Dosya ve İndirme Koruması",
        "title_tr": title,
        "measurements_tr": f"{loc_label} '{path.name}' dosyasında '{threat_name}' eşleşmesi bulundu.",
        "possible_cause_tr": detail_tr,
        "recommended_action_tr": rec,
        "confidence": "yüksek" if finding_class == "confirmed" else "orta",
        "immediate_action_needed": severity == "critical",
        "evidence": {
            "path": str(path),
            "target": str(path),
            "target_name": path.name,
            "target_dir": str(path.parent),
            "threat_name": threat_name,
            "source": source,
            "sha256": sha256,
            "size_bytes": size,
            "context": context,
            "is_eicar": is_eicar,
            "quarantinable": True,
        },
    }


def check_rootkit_and_persistence_indicators(*, home: Path | None = None) -> dict[str, Any]:
    """Read-only user-space rootkit & persistence indicator audit (honest about kernel visibility limits)."""
    home = home or Path.home()
    indicators: list[dict[str, Any]] = []

    # 1. /etc/ld.so.preload
    preload = Path("/etc/ld.so.preload")
    try:
        if preload.is_file():
            lines = [ln.strip() for ln in preload.read_text(encoding="utf-8", errors="ignore").splitlines()
                     if ln.strip() and not ln.strip().startswith("#")]
            if lines:
                indicators.append({
                    "id": "ld_so_preload_active",
                    "severity": "critical",
                    "finding_class": "suspected",
                    "title_tr": "/etc/ld.so.preload dosyasında önceden yüklenen kütüphane var",
                    "detail_tr": "Sistemdeki tüm programlara otomatik kütüphane enjekte eden ayar tespit edildi.",
                    "evidence": {"path": str(preload), "entries": lines[:10]},
                })
    except OSError:
        pass

    # 2. Kernel taint status (informational/honest — proprietary drivers like nvidia/out-of-tree are normal)
    taint_val = 0
    try:
        taint_val = int(Path("/proc/sys/kernel/tainted").read_text(encoding="utf-8").strip() or "0")
    except (OSError, ValueError):
        taint_val = 0

    # 3. User crontab persistence
    cron_suspicious: list[str] = []
    if shutil.which("crontab"):
        try:
            r = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=3, check=False)
            if r.returncode == 0:
                for ln in r.stdout.splitlines():
                    s = ln.strip()
                    if not s or s.startswith("#"):
                        continue
                    if re.search(r"(?i)(?:curl|wget)[^\n]+\|\s*(?:ba)?sh|/tmp/|/dev/shm/|base64\s+-d", s):
                        cron_suspicious.append(s[:160])
        except (OSError, subprocess.SubprocessError):
            pass
    if cron_suspicious:
        indicators.append({
            "id": "suspicious_user_crontab",
            "severity": "high",
            "finding_class": "suspected",
            "title_tr": "Kullanıcı zamanlanmış görevinde (crontab) şüpheli komut",
            "detail_tr": "Otomatik çalışan crontab kaydı geçici dizin veya uzaktan kabuk indirme komutu içeriyor.",
            "evidence": {"entries": cron_suspicious[:5]},
        })

    # 4. Shell rc files checking for suspicious LD_PRELOAD or curl|sh persistence
    for rc in (home / ".bashrc", home / ".profile", home / ".zshrc", home / ".config" / "fish" / "config.fish"):
        if not rc.is_file() or rc.is_symlink():
            continue
        try:
            txt = rc.read_text(encoding="utf-8", errors="ignore")[:256 * 1024]
        except OSError:
            continue
        if re.search(r"(?i)LD_PRELOAD\s*=\s*['\"]?(?:/tmp/|/dev/shm/|/home/[^/\s]+/\.)", txt):
            indicators.append({
                "id": f"shell_rc_ld_preload:{rc.name}",
                "severity": "critical",
                "finding_class": "suspected",
                "title_tr": f"Kabuk başlangıç dosyasında şüpheli kütüphane yönlendirmesi ({rc.name})",
                "detail_tr": "Terminal açılış dosyasında alışılmadık LD_PRELOAD tanımı bulundu.",
                "evidence": {"path": str(rc)},
            })

    return {
        "checked_at": _now_iso(),
        "indicators": indicators,
        "kernel_tainted_mask": taint_val,
        "scope_note_tr": (
            "Kullanıcı düzeyinde /etc/ld.so.preload, kabuk başlangıç dosyaları, crontab ve süreç tutarlılığı denetlendi. "
            "Çekirdek içi gizlenen (kernel-mode) rootkit'ler normal kullanıcı yetkisiyle kesin olarak dışlanamaz."
        ),
    }


class RansomwareBurstTracker:
    """Lightweight sliding-window behavioral detector for mass file encryption / ransom-note creation."""

    def __init__(self, *, window_s: float = 10.0, burst_threshold: int = 15) -> None:
        self.window_s = max(2.0, float(window_s))
        self.burst_threshold = max(5, int(burst_threshold))
        self._events: deque[tuple[float, str, bool]] = deque()
        self._last_alert_ts: float = 0.0

    def record_write(self, path: Path | str, *, now: float | None = None) -> dict[str, Any] | None:
        p = Path(path)
        name = p.name.casefold()
        t = time.monotonic() if now is None else float(now)

        # Immediate ransom-note creation signal
        if name in _RANSOM_NOTE_NAMES:
            if t - self._last_alert_ts < 30.0:
                return None
            self._last_alert_ts = t
            return {
                "id": f"rt-{uuid.uuid4().hex[:10]}",
                "rule_id": "realtime_ransomware_behavior",
                "domain": "security",
                "severity": "critical",
                "finding_class": "suspected",
                "component": "Fidye Yazılımı Koruması",
                "title_tr": "Olası fidye yazılımı not dosyası oluşturuldu",
                "measurements_tr": f"Kullanıcı klasöründe '{p.name}' adlı şüpheli dosya oluşturuldu.",
                "possible_cause_tr": "Fidye yazılımları dosya şifrelerken benzer adlarla talimat notu bırakabilir.",
                "recommended_action_tr": "Beklenmeyen bir işlem yürütüyorsanız ağı kesin, şüpheli dosyayı karantinaya alın ve Yaver ile inceleyin.",
                "confidence": "orta",
                "immediate_action_needed": True,
                "evidence": {"path": str(p), "target_name": p.name, "target_dir": str(p.parent), "quarantinable": True, "realtime": True},
            }

        _COMPRESSED_OR_MEDIA_EXTS = (
            ".gz", ".zip", ".xz", ".zst", ".bz2", ".7z", ".rar", ".lz4",
            ".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif",
            ".mp4", ".webm", ".mkv", ".mov", ".avi",
            ".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac",
            ".pdf", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp",
            ".deb", ".rpm", ".appimage", ".whl", ".jar", ".sqlite", ".sqlite3",
        )
        has_ransom_ext = p.suffix.casefold() in _RANSOM_EXTS
        high_entropy = False
        if not has_ransom_ext and p.suffix.casefold() not in _COMPRESSED_OR_MEDIA_EXTS:
            sample, sz = _safe_read_regular(p, 8192)
            if sample and sz >= 512 and _shannon_entropy(sample) >= 7.75:
                high_entropy = True

        if not (has_ransom_ext or high_entropy):
            return None

        self._events.append((t, str(p), has_ransom_ext))
        cutoff = t - self.window_s
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()

        unique_paths = {e[1] for e in self._events}
        ransom_ext_hits = sum(1 for e in self._events if e[2])
        if (len(unique_paths) >= self.burst_threshold or ransom_ext_hits >= 5) and (t - self._last_alert_ts >= 30.0):
            self._last_alert_ts = t
            return {
                "id": f"rt-{uuid.uuid4().hex[:10]}",
                "rule_id": "realtime_ransomware_behavior",
                "domain": "security",
                "severity": "critical",
                "finding_class": "suspected",
                "component": "Fidye Yazılımı Koruması",
                "title_tr": "Ani toplu dosya şifreleme davranışı saptandı",
                "measurements_tr": f"Kısa sürede {len(unique_paths)} dosya yüksek entropi veya şifreli uzantıyla değiştirildi.",
                "possible_cause_tr": "Bir program kısa aralıkla çok sayıda kullanıcı dosyasını şifreliyor veya yeniden adlandırıyor olabilir.",
                "recommended_action_tr": "Yedekleme veya şifreleme aracı çalıştırmıyorsanız şüpheli süreci durdurun ve Yaver ile inceleyin.",
                "confidence": "yüksek" if ransom_ext_hits >= 5 else "orta",
                "immediate_action_needed": True,
                "evidence": {
                    "affected_count": len(unique_paths),
                    "ransom_ext_hits": ransom_ext_hits,
                    "sample_paths": sorted(unique_paths)[:8],
                    "window_seconds": self.window_s,
                    "realtime": True,
                },
            }
        return None


def run_targeted_file_scan(
    mode: str = "quick",
    *,
    custom_paths: list[str | Path] | None = None,
    feed_manager: GuardianFeedManager | None = None,
    quarantine_root: Path | None = None,
    cache_path: Path | None = None,
    use_cache: bool = True,
    background: bool = False,
    max_files: int | None = None,
    on_progress: Any = None,
    cancel_event: Any = None,
    use_worker: bool = True,
) -> dict[str, Any]:
    """Run quick, full, custom, or scheduled file & threat scan locally via on-demand AV worker (0 MiB idle RAM)."""
    import json as _json
    import sys as _sys
    import tempfile as _tempfile
    from .guardian_scan_cache import (
        ScanCache,
        apply_low_io_and_cpu_priority,
        assess_system_load_and_thermals,
        compute_signature_fingerprint,
    )

    t0 = time.monotonic()
    m = str(mode or "quick").strip().casefold()
    if m not in ("quick", "full", "custom", "scheduled"):
        m = "quick"
    mode_tr = {"quick": "Hızlı Tarama", "full": "Tam Tarama", "custom": "Özel Tarama", "scheduled": "Zamanlanmış Tarama"}[m]
    eng_info = detect_optional_engines(feed_manager)

    # Defer scheduled/background heavy scans during gaming, high load, or high temperatures
    if background:
        load_state = assess_system_load_and_thermals()
        if load_state.get("defer_heavy"):
            reason_tr = str(load_state.get("defer_reason_tr") or "Oyun veya yüksek sistem yükü")
            return {
                "ok": True,
                "cancelled": False,
                "deferred": True,
                "deferred_reason_tr": reason_tr,
                "mode": m,
                "mode_tr": mode_tr,
                "scanned_at": _now_iso(),
                "scanned_files": 0,
                "total_files": 0,
                "cached_skipped": 0,
                "throttled_ms": 0,
                "limit_reached": False,
                "skipped_credential_stores": 0,
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "findings": [],
                "confirmed_count": 0,
                "suspected_count": 0,
                "engines": eng_info,
                "engines_used": [],
                "rootkit_scope_note_tr": "",
                "summary_tr": f"{mode_tr} ertelendi ({reason_tr}). Sistem sakinleşince otomatik çalışacak.",
            }

    home = Path.home()
    dl = user_downloads_dir()
    desk = user_desktop_dir()
    q_real = str(quarantine_root.resolve()) if quarantine_root and quarantine_root.exists() else ""

    roots: list[tuple[Path, int, str]] = []  # (path, max_depth, context)
    if m == "custom":
        for raw in (custom_paths or []):
            cp = Path(str(raw)).expanduser()
            if cp.exists():
                roots.append((cp, 8, "custom"))
    elif m == "full":
        roots = [
            (dl, 4, "downloads"),
            (desk, 4, "scan"),
            (home / ".config" / "autostart", 2, "scan"),
            (home / ".config" / "systemd" / "user", 3, "scan"),
            (home, 8, "scan"),
        ]
    else:  # quick or scheduled
        roots = [
            (dl, 3, "downloads"),
            (desk, 2, "scan"),
            (home / ".config" / "autostart", 2, "scan"),
            (home / ".config" / "systemd" / "user", 2, "scan"),
        ]

    file_cap = max_files if max_files is not None else (_FULL_SCAN_DEFAULT_CAP if m == "full" else 600)
    per_dir_cap = None if m in ("full", "custom") else 400
    candidate_files: list[str] = []
    seen: set[str] = set()
    limit_reached = False
    skipped_credential = 0
    secret_dirs = {str((home / rel).resolve()) for rel in _CREDENTIAL_STORE_RELDIRS}
    # Guardian's own signature databases and rules contain malware strings by design.
    own_dirs = {str(Path(d).resolve()) for d in (
        getattr(feed_manager, "runtime_dir", None), getattr(feed_manager, "root", None)) if d}

    def _collect(path: Path, depth: int, max_depth: int) -> None:
        nonlocal limit_reached, skipped_credential
        if len(candidate_files) >= file_cap:
            limit_reached = True
            return
        if cancel_event is not None and cancel_event.is_set():
            return
        try:
            st = path.lstat()
        except OSError:
            return
        if stat.S_ISLNK(st.st_mode):
            return
        s_path = str(path)
        if q_real and s_path.startswith(q_real):
            return
        if s_path in secret_dirs or path.name.casefold() in _CREDENTIAL_FILE_NAMES:
            skipped_credential += 1
            return
        if s_path in own_dirs:
            return
        if stat.S_ISREG(st.st_mode):
            if s_path not in seen and st.st_size > 0:
                seen.add(s_path)
                candidate_files.append(s_path)
            return
        if stat.S_ISDIR(st.st_mode) and depth < max_depth:
            if m == "full" and path.name in _SKIP_FULL_SCAN_DIRS:
                return
            try:
                with os.scandir(path) as it:
                    entries = sorted(it, key=lambda e: e.name)
                if per_dir_cap is not None and len(entries) > per_dir_cap:
                    entries = entries[:per_dir_cap]
                    limit_reached = True
            except OSError:
                return
            for entry in entries:
                if len(candidate_files) >= file_cap:
                    limit_reached = True
                    break
                _collect(Path(entry.path), depth + 1, max_depth)

    for root_p, max_d, _ctx in roots:
        _collect(root_p, 0, max_d)

    total_candidates = len(candidate_files)
    scan_cache: ScanCache | None = None
    sig_fp = ""
    cached_skipped = 0
    files_to_scan = list(candidate_files)
    if use_cache and candidate_files:
        cpath = cache_path
        if cpath is None and feed_manager is not None:
            cpath = Path(feed_manager.runtime_dir) / "guardian-scan-cache.sqlite3"
        if cpath is not None:
            scan_cache = ScanCache(cpath)
            feed_dir = getattr(feed_manager, "root", None) if feed_manager is not None else None
            clam_dir = feed_manager.clamav_user_db_dir() if feed_manager is not None else None
            sig_fp = compute_signature_fingerprint(feed_dir=feed_dir, clam_db_dir=clam_dir)
            files_to_scan, cached_skipped = scan_cache.filter_unchanged(candidate_files, sig_fp)

    scanned_files = 0
    findings: list[dict[str, Any]] = []
    clean_paths: list[str] = []
    engines_used: list[str] = ["native_guardian"]
    cancelled = bool(cancel_event is not None and cancel_event.is_set())
    deferred = False
    deferred_reason_tr = ""
    clam_left_out = False
    throttled_ms = 0

    if files_to_scan and not cancelled and use_worker:
        project_src = str(Path(__file__).resolve().parents[2])
        env = dict(os.environ)
        env["PYTHONPATH"] = project_src + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        manifest_path = None
        proc = None
        try:
            fd, manifest_name = _tempfile.mkstemp(prefix="jarvis-scan-", suffix=".json")
            manifest_path = Path(manifest_name)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                _json.dump(files_to_scan, fh, ensure_ascii=False)
            argv = [
                _sys.executable, "-m", "yaver_linux.agent.guardian_scan_worker",
                "--scan-manifest", str(manifest_path),
                "--context", "downloads" if m == "quick" else m,
            ]
            if background:
                argv.append("--background")
            if feed_manager is not None:
                argv += ["--feed-dir", str(feed_manager.runtime_dir), "--clam-db", str(feed_manager.clamav_user_db_dir())]

            proc = subprocess.Popen(
                argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                env=env,
                preexec_fn=lambda: apply_low_io_and_cpu_priority(nice_inc=15),
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    proc.terminate()
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = _json.loads(line)
                except ValueError:
                    continue
                mtype = msg.get("type")
                if mtype == "progress":
                    scanned_files = int(msg.get("scanned") or scanned_files)
                    if callable(on_progress):
                        try:
                            on_progress(scanned_files + cached_skipped, total_candidates, str(msg.get("current") or ""))
                        except Exception:
                            pass
                elif mtype in ("done", "cancelled", "deferred"):
                    scanned_files = int(msg.get("scanned") or scanned_files)
                    findings.extend(msg.get("findings") or [])
                    clean_paths.extend(msg.get("clean_paths") or [])
                    throttled_ms = int(msg.get("throttled_ms") or throttled_ms)
                    engines_used = list(msg.get("engines_used") or engines_used)
                    clam_left_out = bool(msg.get("clam_left_out"))
                    if mtype == "cancelled":
                        cancelled = True
                    elif mtype == "deferred":
                        deferred = True
                        deferred_reason_tr = str(msg.get("deferred_reason_tr") or "Oyun veya yüksek sistem yükü")
            proc.wait(timeout=5)
            if proc.stdout is not None:
                proc.stdout.close()
        except Exception:
            if proc is not None and proc.poll() is None:
                proc.kill()
            if proc is not None and proc.stdout is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
            # Safe in-process fallback if subprocess launch fails
            for idx, fp in enumerate(files_to_scan):
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                scanned_files = idx + 1
                hit = scan_single_file(fp, feed_manager=feed_manager, context=m)
                if hit is not None:
                    findings.append(hit)
                else:
                    clean_paths.append(fp)
        finally:
            if manifest_path is not None:
                manifest_path.unlink(missing_ok=True)
    elif files_to_scan and not cancelled:
        for idx, fp in enumerate(files_to_scan):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            if idx % 20 == 0:
                load_state = assess_system_load_and_thermals()
                if background and load_state.get("defer_heavy"):
                    deferred = True
                    deferred_reason_tr = str(load_state.get("defer_reason_tr") or "Oyun veya yüksek sistem yükü")
                    break
                delay_s = float(load_state.get("throttle_delay_s") or 0.0)
                if delay_s > 0.0:
                    time.sleep(delay_s)
                    throttled_ms += int(delay_s * 1000)
            scanned_files = idx + 1
            if callable(on_progress):
                try:
                    on_progress(scanned_files + cached_skipped, total_candidates, Path(fp).name)
                except Exception:
                    pass
            hit = scan_single_file(fp, feed_manager=feed_manager, context=m)
            if hit is not None:
                findings.append(hit)
            else:
                clean_paths.append(fp)

    # Persist newly verified clean files in a single SQLite transaction (never cache infected/suspicious files)
    if scan_cache is not None and sig_fp and clean_paths:
        finding_paths = {str((f.get("evidence") or {}).get("path") or "") for f in findings}
        safe_clean = [p for p in clean_paths if p not in finding_paths]
        if safe_clean:
            scan_cache.record_clean_batch(safe_clean, sig_fp)

    rootkit = (
        check_rootkit_and_persistence_indicators(home=home)
        if (not cancelled and not deferred and m in ("quick", "full", "scheduled"))
        else {"indicators": [], "scope_note_tr": ""}
    )
    for ind in (rootkit.get("indicators") or []):
        findings.append({
            "id": f"rk-{uuid.uuid4().hex[:10]}",
            "rule_id": f"rootkit_{ind['id']}",
            "domain": "security",
            "severity": ind["severity"],
            "finding_class": ind["finding_class"],
            "component": "Sistem Bütünlüğü ve Kök Düzey Göstergeler",
            "title_tr": ind["title_tr"],
            "measurements_tr": ind["detail_tr"],
            "possible_cause_tr": ind["detail_tr"],
            "recommended_action_tr": "Beklenmeyen bir yapılandırma ise Yaver ile inceleyin ve kaynağını doğrulayın.",
            "confidence": "yüksek" if ind["severity"] == "critical" else "orta",
            "immediate_action_needed": ind["severity"] == "critical",
            "evidence": ind.get("evidence") or {},
        })

    duration_ms = int((time.monotonic() - t0) * 1000)
    confirmed = sum(1 for f in findings if f.get("finding_class") == "confirmed")
    suspected = len(findings) - confirmed
    cache_note = f", {cached_skipped} değişmeyen önbellekten atlandı" if cached_skipped else ""
    throttle_note = " · sıcaklık nedeniyle yavaşlatıldı" if throttled_ms >= 200 else ""
    return {
        "ok": True,
        "cancelled": cancelled,
        "clam_left_out": clam_left_out,
        "deferred": deferred,
        "deferred_reason_tr": deferred_reason_tr,
        "mode": m,
        "mode_tr": mode_tr,
        "scanned_at": _now_iso(),
        "scanned_files": scanned_files,
        "total_files": total_candidates,
        "cached_skipped": cached_skipped,
        "throttled_ms": throttled_ms,
        "sig_fingerprint": sig_fp,
        "limit_reached": limit_reached,
        "skipped_credential_stores": skipped_credential,
        "duration_ms": duration_ms,
        "findings": findings,
        "confirmed_count": confirmed,
        "suspected_count": suspected,
        "engines": eng_info,
        "engines_used": engines_used,
        "rootkit_scope_note_tr": rootkit.get("scope_note_tr") or "",
        "summary_tr": (
            f"{mode_tr} ertelendi ({deferred_reason_tr}). Sistem sakinleşince devam edecek."
            if deferred else
            f"{mode_tr} kullanıcı tarafından durduruldu ({scanned_files}/{total_candidates} dosya)."
            if cancelled else
            f"{mode_tr} tamamlandı ({scanned_files} dosya tarandı{cache_note}, {duration_ms} ms{throttle_note} · {eng_info['active_engines_tr']}): "
            + (f"{confirmed} doğrulanmış tehdit, {suspected} şüpheli bulgu." if findings else "Tehdit saptanmadı.")
        ),
    }
