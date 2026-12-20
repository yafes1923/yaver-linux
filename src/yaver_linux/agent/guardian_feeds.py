"""Automatic, verified, offline-resilient threat database & rule updates for Yaver Guardian.

Security invariants:
- Strictly HTTPS with fixed host allowlist; no unsigned code execution; no system package (pacman)
  modifications; no privilege escalation; zero AI model quota consumed; zero user files uploaded.
- Atomic staging -> schema/checksum/signature validation -> self-test (EICAR + benign negative check)
  -> atomic active pointer swap -> automatic rollback to last known good on any error.
- Works both inside Yaver and while Yaver is closed via `yaver-zamanlayici.timer` (`Persistent=true`)
  and `jarvis --update-guardian-feeds`, automatically catching up missed updates.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable
from urllib.parse import urlparse
import urllib.request
import zipfile

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
except Exception:  # pragma: no cover
    Ed25519PublicKey = None  # type: ignore[assignment]
    InvalidSignature = Exception  # type: ignore[assignment]

from ..time_format import TURKEY_TZ

# EICAR standard antivirus test string (100% benign industry test pattern, split to avoid naïve AV noise on source)
EICAR_TEST_STRING = (
    "X5O!P%@AP[4\\PZX54(P^)7CC)7}$"
    "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)
EICAR_SHA256 = hashlib.sha256(EICAR_TEST_STRING.encode("ascii")).hexdigest()

ALLOWED_FEED_HOSTS: frozenset[str] = frozenset({
    "security.archlinux.org",
    "www.cisa.gov",
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "mb-api.abuse.ch",
    "threatfox-api.abuse.ch",
    "urlhaus-api.abuse.ch",
})

ARCH_ADVISORIES_URL = "https://security.archlinux.org/all.json"
CISA_KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
YARA_FORGE_LATEST_API = "https://api.github.com/repos/YARAHQ/yara-forge/releases/latest"

FAILED_SOURCE_RETRY_S = 3600  # a source that failed is asked again after an hour, not after the full interval
OVERDUE_GRACE_S = 3600  # the background service checks every 15 minutes; later than this means something holds it back
DEFAULT_UPDATE_INTERVAL_S = 4 * 3600  # 4 hours; conditional ETag/304 + missed runs caught up automatically
MAX_FEED_BYTES = 16 * 1024 * 1024  # 16 MiB hard safety cap per feed download

# Built-in verified baseline signatures (always available offline, zero external dependency)
BUILTIN_RULE_VERSION = "2026.12.07-1"
BUILTIN_PATTERNS: list[dict[str, Any]] = [
    {
        "id": "eicar_standard_test",
        "name": "EICAR Standart Güvenlik Test Dosyası",
        "severity": "critical",
        "finding_class": "confirmed",
        "kind": "literal",
        "pattern": EICAR_TEST_STRING,
        "description_tr": "Zararsız standart antivirüs doğrulama dosyası (EICAR).",
    },
    {
        "id": "shell_dev_tcp_revshell",
        "name": "Ters Kabuk Bağlantı Deseni (/dev/tcp)",
        "severity": "critical",
        "finding_class": "suspected",
        "kind": "regex",
        "pattern": r"(?:bash|sh|zsh)\s+-i\s+>&\s*/dev/tcp/\d{1,3}(?:\.\d{1,3}){3}/\d{1,5}",
        "description_tr": "Uzaktan etkileşimli kabuk bağlantısı açmaya çalışan komut kalıbı.",
    },
    {
        "id": "nc_exec_revshell",
        "name": "Netcat Uzak Kabuk Deseni",
        "severity": "high",
        "finding_class": "suspected",
        "kind": "regex",
        "pattern": r"\b(?:nc|ncat|netcat)\b[^\n]{0,80}(?:-e\s+/bin/(?:ba)?sh|-c\s+['\"]?/bin/(?:ba)?sh)",
        "description_tr": "Netcat üzerinden uzak kabuk çalıştıran komut kalıbı.",
    },
    {
        "id": "python_socket_revshell",
        "name": "Python Soket Ters Kabuk Deseni",
        "severity": "high",
        "finding_class": "suspected",
        "kind": "regex",
        "pattern": r"socket\.socket\([^\n]{0,120}os\.dup2\([^\n]{0,120}(?:pty\.spawn|subprocess\.(?:call|Popen))",
        "description_tr": "Python ile uzak kabuk yönlendirmesi yapan betik kalıbı.",
    },
    {
        "id": "curl_pipe_hidden_shell",
        "name": "İndirip Doğrudan Çalıştıran Gizli Betik",
        "severity": "high",
        "finding_class": "suspected",
        "kind": "regex",
        "pattern": r"(?:curl|wget)\s+[^\n]{0,160}\|\s*(?:base64\s+-d\s*\|\s*)?(?:bash|sh)\b",
        "description_tr": "İnternetten indirdiği içeriği denetlemeden kabukta doğrudan çalıştıran komut.",
    },
    {
        "id": "ld_preload_temp_hijack",
        "name": "Geçici Dizinden LD_PRELOAD Enjeksiyonu",
        "severity": "critical",
        "finding_class": "suspected",
        "kind": "regex",
        "pattern": r"LD_PRELOAD\s*=\s*['\"]?(?:/tmp/|/dev/shm/|/var/tmp/)",
        "description_tr": "Geçici dizindeki bir kütüphaneyi süreçlere zorla yükleme girişimi.",
    },
    {
        "id": "memfd_fileless_exec",
        "name": "Bellekten Dosyasız Çalıştırma Kalıbı (memfd_create)",
        "severity": "high",
        "finding_class": "suspected",
        "kind": "regex",
        "pattern": r"memfd_create\([^\n]{0,80}/proc/self/fd/",
        "description_tr": "Diske yazmadan bellek üzerinden ikili çalıştırma kalıbı.",
    },
]


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fmt_tr(iso_s: str) -> str:
    if not iso_s:
        return "—"
    try:
        dt = datetime.fromisoformat(str(iso_s).replace("Z", "+00:00")).astimezone(TURKEY_TZ)
        return dt.strftime("%d.%m.%Y %H:%M TSİ")
    except ValueError:
        return str(iso_s)


def _fmt_tr_datetime(iso_s: str) -> str:
    if not iso_s:
        return "—"
    try:
        dt = datetime.fromisoformat(str(iso_s).replace("Z", "+00:00")).astimezone(TURKEY_TZ)
        return dt.strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return str(iso_s)


def validate_feed_url(url: str) -> str:
    """Ensure feed URL uses HTTPS and an explicitly allowlisted host."""
    raw = str(url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise ValueError(f"Yalnızca HTTPS kaynakları kabul edilir: {raw}")
    host = (parsed.hostname or "").casefold()
    if host not in ALLOWED_FEED_HOSTS:
        raise ValueError(f"İzin verilmeyen tehdit kaynağı sunucusu: {host}")
    if parsed.username or parsed.password:
        raise ValueError("Kaynak URL'sinde kimlik bilgisi bulunamaz.")
    return raw


def verify_sha256(data: bytes, expected_hex: str) -> bool:
    clean = str(expected_hex or "").strip().lower()
    if clean.startswith("sha256:"):
        clean = clean[7:]
    if not re.fullmatch(r"[0-9a-f]{64}", clean):
        return False
    return hmac.compare_digest(hashlib.sha256(data).hexdigest(), clean)


def verify_manifest_signature(
    payload: bytes,
    signature_hex: str,
    *,
    ed25519_public_key_bytes: bytes | None = None,
    hmac_key: bytes | None = None,
) -> bool:
    """Verify detached manifest signature (Ed25519 preferred, HMAC-SHA256 fallback for local tests)."""
    sig_clean = str(signature_hex or "").strip()
    try:
        sig_bytes = bytes.fromhex(sig_clean)
    except ValueError:
        return False
    if ed25519_public_key_bytes is not None:
        if Ed25519PublicKey is None:
            return False
        try:
            pub = Ed25519PublicKey.from_public_bytes(ed25519_public_key_bytes)
            pub.verify(sig_bytes, payload)
            return True
        except (ValueError, InvalidSignature):
            return False
    if hmac_key is not None:
        expected = hmac.new(hmac_key, payload, hashlib.sha256).digest()
        return hmac.compare_digest(sig_bytes, expected)
    return False


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_feed_url(newurl)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            orig_host = (urlparse(req.full_url).hostname or "").casefold()
            new_host = (urlparse(new_req.full_url).hostname or "").casefold()
            if orig_host != new_host:
                for hdr in ("Auth-Key", "Auth-key", "Authorization"):
                    new_req.remove_header(hdr)
        return new_req


def default_http_fetch(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float = 15.0,
    max_bytes: int = MAX_FEED_BYTES,
) -> tuple[int, bytes, dict[str, str]]:
    """Safe bounded HTTPS fetch with host allowlist and redirect validation."""
    safe_url = validate_feed_url(url)
    req_headers = {"User-Agent": "YaverLinux-Guardian/1.0 (+local-security-feeds)"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(safe_url, headers=req_headers)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200))
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            chunks: list[bytes] = []
            total = 0
            while True:
                buf = resp.read(65536)
                if not buf:
                    break
                total += len(buf)
                if total > max_bytes:
                    raise ValueError(f"Kaynak boyutu güvenlik sınırını aştı (>{max_bytes} bayt).")
                chunks.append(buf)
            return status, b"".join(chunks), resp_headers
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return 304, b"", {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        raise


def _atomic_write_bytes(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _atomic_write_json(path: Path, obj: Any) -> None:
    raw = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    _atomic_write_bytes(path, raw)


def _parse_cisa_kev(raw: bytes) -> dict[str, Any]:
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict) or not isinstance(parsed.get("vulnerabilities"), list):
        raise ValueError("CISA KEV şeması geçersiz.")
    vulns = parsed["vulnerabilities"]
    if len(vulns) < 50:
        raise ValueError("CISA KEV kayıt sayısı beklenenden düşük.")
    by_cve: dict[str, dict[str, str]] = {}
    for item in vulns:
        if not isinstance(item, dict):
            continue
        cve = str(item.get("cveID") or "").strip().upper()
        if not re.fullmatch(r"CVE-\d{4}-\d{4,}", cve):
            continue
        by_cve[cve] = {
            "vendor": str(item.get("vendorProject") or "")[:80],
            "product": str(item.get("product") or "")[:80],
            "name": str(item.get("vulnerabilityName") or "")[:160],
            "date_added": str(item.get("dateAdded") or "")[:20],
            "ransomware": str(item.get("knownRansomwareCampaignUse") or "Unknown")[:32],
        }
    if len(by_cve) < 50:
        raise ValueError("CISA KEV geçerli CVE sayısı yetersiz.")
    return {
        "catalog_version": str(parsed.get("catalogVersion") or ""),
        "date_released": str(parsed.get("dateReleased") or ""),
        "count": len(by_cve),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "cves": by_cve,
    }


def _parse_arch_advisories(raw: bytes) -> dict[str, Any]:
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, list) or len(parsed) < 50:
        raise ValueError("Arch Security Tracker şeması geçersiz veya eksik.")
    sample = parsed[0]
    if not isinstance(sample, dict) or "packages" not in sample or "status" not in sample:
        raise ValueError("Arch Security Tracker öğe alanları eksik.")
    return {
        "count": len(parsed),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "raw": raw,
    }


def _safe_extract_yara_zip(raw_zip: bytes, *, max_uncompressed: int = 24 * 1024 * 1024) -> tuple[str, int]:
    """Validate zip-slip & size limits and return concatenated safe .yar text + rule count."""
    total_out = 0
    texts: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in Path(name).parts:
                raise ValueError(f"ZIP yol geçişi reddedildi: {name}")
            if not name.lower().endswith((".yar", ".yara")):
                continue
            total_out += int(info.file_size)
            if total_out > max_uncompressed:
                raise ValueError("YARA arşivi açılmış boyut sınırını aştı.")
            chunk = zf.read(info)
            if len(chunk) > max_uncompressed:
                raise ValueError("YARA kural dosyası boyut sınırını aştı.")
            texts.append(chunk.decode("utf-8", errors="ignore"))
    combined = "\n".join(texts)
    rule_count = len(re.findall(r"(?m)^\s*(?:private\s+|global\s+)?rule\s+[A-Za-z_][A-Za-z0-9_]*", combined))
    if rule_count < 10:
        raise ValueError("YARA-Forge paketinde geçerli kural bulunamadı.")
    return combined, rule_count


def count_clamav_signatures(db_dirs: list[Path]) -> dict[str, Any]:
    """Count exact ClamAV signatures from local .cvd/.cld 512-byte headers (zero-cost, no clamd)."""
    total = 0
    files_info: dict[str, dict[str, Any]] = {}
    seen_names: set[str] = set()
    for d in db_dirs:
        if not d.is_dir():
            continue
        for cand in sorted(d.glob("*.c[lv]d")):
            if cand.is_symlink() or not cand.is_file():
                continue
            stem = cand.stem.casefold()
            if stem in seen_names:
                continue
            try:
                with cand.open("rb") as fh:
                    hdr = fh.read(512).decode("ascii", errors="ignore").rstrip("\x00").strip()
                parts = hdr.split(":")
                if len(parts) >= 4 and parts[0] == "ClamAV-VDB" and parts[3].isdigit():
                    cnt = int(parts[3])
                    ver = parts[2]
                    total += cnt
                    seen_names.add(stem)
                    files_info[cand.name] = {"version": ver, "signatures": cnt}
            except OSError:
                continue
    return {"total": total, "files": files_info}


class GuardianFeedManager:
    """Manages local threat databases, atomic verified updates, self-tests, and rollback."""

    def __init__(
        self,
        runtime_dir: Path,
        *,
        fetch_fn: Callable[..., tuple[int, bytes, dict[str, str]]] | None = None,
        abuse_ch_key_getter: Callable[[], str] | None = None,
        integrity_key_provider: Callable[[bool], bytes | None] | None = None,
        freshclam_bin: str | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self.root = self.runtime_dir / "guardian-feeds"
        self.current_dir = self.root / "current"
        self.previous_dir = self.root / "previous"
        self.staging_root = self.root / "staging"
        self.state_file = self.root / "state.json"
        self.arch_cache_path = self.runtime_dir / "actions" / "arch_advisories_cache.json"
        self._fetch = fetch_fn or default_http_fetch
        self._abuse_ch_key_getter = abuse_ch_key_getter
        self._integrity_key_provider = integrity_key_provider
        self._freshclam_bin = freshclam_bin
        self._ensure_baseline()

    def _ensure_baseline(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.current_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        rules_file = self.current_dir / "rules.json"
        if not rules_file.is_file():
            bundle = {
                "version": BUILTIN_RULE_VERSION,
                "updated_at": _now_utc_iso(),
                "patterns": BUILTIN_PATTERNS,
                "sha256_iocs": {
                    EICAR_SHA256: {
                        "name": "EICAR Standart Güvenlik Test Dosyası",
                        "family": "EICAR-Test",
                        "source": "builtin",
                        "severity": "critical",
                    }
                },
                "malicious_domains": [],
            }
            _atomic_write_json(rules_file, bundle)
        if not self.state_file.is_file():
            _atomic_write_json(self.state_file, {
                "auto_update_enabled": True,
                "engine_auto_update_enabled": True,
                "interval_seconds": DEFAULT_UPDATE_INTERVAL_S,
                "yara_forge_enabled": True,
                "abuse_ch_enabled": False,
                "last_attempt_at": "",
                "last_success_at": "",
                "last_status": "baseline",
                "last_message_tr": "Yerleşik tehdit veritabanı hazır; ilk çevrimiçi güncelleme bekleniyor.",
                "offline_fallback": False,
                "has_previous_backup": False,
                "engine_update": {"status": "idle", "last_checked_at": "", "yara_x_version": ""},
                "feeds": {
                    "builtin_rules": {"version": BUILTIN_RULE_VERSION, "count": len(BUILTIN_PATTERNS), "status": "ok"},
                    "arch_security": {"version": "", "count": 0, "status": "pending"},
                    "cisa_kev": {"version": "", "count": 0, "etag": "", "status": "pending"},
                    "yara_forge_core": {"version": "", "count": 0, "status": "pending"},
                    "abuse_ch": {"version": "", "count": 0, "status": "optional_key_required"},
                    "clamav_db": {"version": "", "count": 0, "status": "not_installed"},
                },
                "history": [],
            })
            self.record_self_integrity()

    def _get_abuse_ch_key(self) -> str:
        if callable(self._abuse_ch_key_getter):
            try:
                return str(self._abuse_ch_key_getter() or "").strip()
            except Exception:
                return ""
        # Never read the owner's real Auth-Key (and so never call abuse.ch) from an automated run.
        from ..desktop_notifications import desktop_side_effects_allowed
        if not desktop_side_effects_allowed():
            return ""
        try:
            from ..credentials import SecretStore
            return SecretStore().get("abuse-ch").strip()
        except Exception:
            return ""

    def clamav_user_db_dir(self) -> Path:
        # Profile-scoped: a test or alternate profile must never share (or download into) the owner's database.
        return self.root / "clamav"

    def _resolve_freshclam(self) -> str | None:
        """The FreshClam binary to run, or None. Automated runs never start the real one (network + disk)."""
        if self._freshclam_bin is not None:
            return self._freshclam_bin or None
        from ..desktop_notifications import desktop_side_effects_allowed
        if not desktop_side_effects_allowed():
            return None
        return shutil.which("freshclam")

    def _integrity_manifest_path(self) -> Path:
        return self.root / "integrity.json"

    def _get_integrity_hmac_key(self, *, create: bool = False) -> bytes | None:
        """Retrieve (or create on live desktop) a 32-byte HMAC key stored in OS keyring (KWallet)."""
        if callable(self._integrity_key_provider):
            try:
                return self._integrity_key_provider(create)
            except Exception:
                return None
        # Never touch the user's real KWallet during headless/automated unit tests
        try:
            from ..desktop_notifications import desktop_side_effects_allowed
            if not desktop_side_effects_allowed():
                return None
        except Exception:
            if os.environ.get("YAVER_DESKTOP_SIDE_EFFECTS") == "0":
                return None
        try:
            from ..credentials import SecretStore
            store = SecretStore()
            val = store.get("guardian-integrity").strip()
            if val and re.fullmatch(r"[0-9a-fA-F]{64}", val):
                return bytes.fromhex(val)
            if create:
                new_hex = secrets.token_hex(32)
                store.store("guardian-integrity", new_hex)
                return bytes.fromhex(new_hex)
        except Exception:
            return None
        return None

    def _tracked_self_files(self) -> list[Path]:
        files = [
            self.current_dir / "rules.json",
            self.current_dir / "cisa_kev.json",
            self.current_dir / "yara_forge_core.yrx",
            self.state_file,
        ]
        svc = Path.home() / ".config" / "systemd" / "user" / "yaver-muhafiz.service"
        if svc.is_file():
            files.append(svc)
        return [p for p in files if p.is_file() and not p.is_symlink()]

    def _root_service_fingerprint(self) -> dict[str, Any]:
        """Inspect optional root-owned Guardian access monitor service provenance."""
        p = Path("/etc/systemd/system/yaver-muhafiz-erisim.service")
        if not p.is_file() or p.is_symlink():
            return {"installed": False}
        try:
            st = p.lstat()
            return {
                "installed": True,
                "uid": int(st.st_uid),
                "mode": int(stat.S_IMODE(st.st_mode)),
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            }
        except OSError:
            return {"installed": True, "unreadable": True}

    @staticmethod
    def _canonical_integrity_payload(payload: dict[str, Any]) -> bytes:
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def record_self_integrity(self, *, config_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        """Record SHA-256 digests of Guardian's critical files and sign with KWallet HMAC-SHA256 when available."""
        digests: dict[str, str] = {}
        for p in self._tracked_self_files():
            try:
                digests[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError:
                continue
        payload: dict[str, Any] = {
            "version": 2,
            "recorded_at": _now_utc_iso(),
            "files": digests,
            "root_service": self._root_service_fingerprint(),
        }
        if config_snapshot is not None:
            payload["config_sha256"] = hashlib.sha256(
                self._canonical_integrity_payload(config_snapshot)
            ).hexdigest()
        else:
            mp = self._integrity_manifest_path()
            if mp.is_file() and not mp.is_symlink():
                try:
                    prev_doc = json.loads(mp.read_text(encoding="utf-8"))
                    if isinstance(prev_doc, dict) and prev_doc.get("config_sha256"):
                        payload["config_sha256"] = str(prev_doc["config_sha256"])
                except (OSError, ValueError):
                    pass
        key = self._get_integrity_hmac_key(create=True)
        if not key:
            # Never downgrade our own signed manifest because KWallet is momentarily unreachable (still locked at
            # login, D-Bus timeout): that rewrite was what later raised "HMAC koruması düşürülmüş" against ourselves.
            mp = self._integrity_manifest_path()
            try:
                prev_scheme = json.loads(mp.read_text(encoding="utf-8")).get("mac_scheme") if mp.is_file() else ""
            except (OSError, ValueError, AttributeError):
                prev_scheme = ""
            if prev_scheme == "hmac-sha256-keyring":
                return {"files": digests, "hmac_protected": False, "mac_scheme": prev_scheme, "deferred": True}
        doc: dict[str, Any] = dict(payload)
        if key:
            mac_hex = hmac.new(key, self._canonical_integrity_payload(payload), hashlib.sha256).hexdigest()
            doc["mac_scheme"] = "hmac-sha256-keyring"
            doc["mac_hmac_sha256"] = mac_hex
        else:
            doc["mac_scheme"] = "sha256-local-unauthenticated"
            doc["mac_hmac_sha256"] = ""
        _atomic_write_json(self._integrity_manifest_path(), doc)
        return {
            "files": digests,
            "hmac_protected": bool(key),
            "mac_scheme": doc["mac_scheme"],
        }

    def _signed_but_key_unavailable(self) -> bool:
        mp = self._integrity_manifest_path()
        try:
            signed = mp.is_file() and json.loads(mp.read_text(encoding="utf-8")).get("mac_scheme") == "hmac-sha256-keyring"
        except (OSError, ValueError, AttributeError):
            return False
        return signed and not self._get_integrity_hmac_key(create=False)

    def check_self_integrity(self, *, config_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
        """Detect unauthorized tampering with Guardian's rules, state, user/root service, or integrity.json itself."""
        mp = self._integrity_manifest_path()
        key = self._get_integrity_hmac_key(create=False)
        if mp.is_symlink():
            return {
                "ok": False,
                "hmac_protected": bool(key),
                "tampered": [{"path": str(mp), "reason": "Bütünlük kayıt dosyası sembolik bağlantıyla değiştirilmiş"}],
            }
        if not mp.is_file():
            # If state.json already has history or last_attempt_at, missing integrity.json is suspicious deletion!
            st_raw = {}
            try:
                if self.state_file.is_file():
                    st_raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                st_raw = {}
            if key or st_raw.get("last_attempt_at") or st_raw.get("history"):
                return {
                    "ok": False,
                    "hmac_protected": bool(key),
                    "tampered": [{"path": str(mp), "reason": "Guardian öz-bütünlük kayıt dosyası (integrity.json) dışarıdan silinmiş"}],
                }
            rec = self.record_self_integrity(config_snapshot=config_snapshot)
            return {"ok": True, "hmac_protected": bool(rec.get("hmac_protected")), "tampered": []}

        tampered: list[dict[str, str]] = []
        try:
            st_mp = mp.lstat()
            if stat.S_IMODE(st_mp.st_mode) & 0o077:
                tampered.append({"path": str(mp), "reason": "Bütünlük kaydının dosya izinleri zayıflatılmış (0600 olmalı)"})
        except OSError:
            pass

        try:
            doc = json.loads(mp.read_text(encoding="utf-8"))
            if not isinstance(doc, dict):
                raise ValueError("not dict")
        except (OSError, ValueError):
            return {
                "ok": False,
                "hmac_protected": bool(key),
                "tampered": [{"path": str(mp), "reason": "Bütünlük kayıt dosyası bozulmuş"}],
            }

        mac_scheme = str(doc.get("mac_scheme") or "sha256-local-unauthenticated")
        got_mac = str(doc.get("mac_hmac_sha256") or "")
        hmac_ok = False
        if key:
            if mac_scheme != "hmac-sha256-keyring" or not got_mac:
                tampered.append({
                    "path": str(mp),
                    "reason": "Bütünlük kaydının HMAC-SHA256 koruması kaldırılmış veya düşürülmüş",
                })
            else:
                payload = {k: v for k, v in doc.items() if k not in ("mac_scheme", "mac_hmac_sha256")}
                want_mac = hmac.new(key, self._canonical_integrity_payload(payload), hashlib.sha256).hexdigest()
                if not hmac.compare_digest(got_mac, want_mac):
                    tampered.append({
                        "path": str(mp),
                        "reason": "Bütünlük kaydının (integrity.json) HMAC-SHA256 imzası geçersiz — dışarıdan değiştirilmiş",
                    })
                else:
                    hmac_ok = True
        elif mac_scheme == "hmac-sha256-keyring":
            # Signed, but KWallet is locked/unreachable right now: not verified, and not evidence of tampering.
            # Digests are meaningless without the signature, so nothing is claimed either way; checked again later.
            return {
                "ok": False,
                "unverified": True,
                "hmac_protected": True,
                "mac_scheme": mac_scheme,
                "tampered": [],
                "message_tr": "KWallet kilitli olduğu için Guardian öz-bütünlüğü şu an doğrulanamadı; kilit açılınca yeniden denetlenecek.",
            }

        expected = doc.get("files") if isinstance(doc.get("files"), dict) else {}
        for fpath, want_sha in expected.items():
            p = Path(fpath)
            if p.is_symlink():
                tampered.append({"path": fpath, "reason": "Dosya sembolik bağlantıyla değiştirilmiş"})
                continue
            if not p.is_file():
                tampered.append({"path": fpath, "reason": "Guardian koruma dosyası silinmiş"})
                continue
            try:
                got_sha = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError:
                tampered.append({"path": fpath, "reason": "Dosya okunamıyor"})
                continue
            if not hmac.compare_digest(got_sha, str(want_sha)):
                tampered.append({"path": fpath, "reason": "Guardian koruma dosyası dışarıdan değiştirilmiş"})

        if config_snapshot is not None and doc.get("config_sha256"):
            got_cfg = hashlib.sha256(self._canonical_integrity_payload(config_snapshot)).hexdigest()
            if not hmac.compare_digest(got_cfg, str(doc["config_sha256"])):
                tampered.append({"path": "guardian_config", "reason": "Guardian koruma ayarları dışarıdan değiştirilmiş"})

        rec_root = doc.get("root_service") if isinstance(doc.get("root_service"), dict) else {}
        if rec_root.get("installed") and rec_root.get("sha256"):
            cur_root = self._root_service_fingerprint()
            if not cur_root.get("installed"):
                tampered.append({"path": "/etc/systemd/system/yaver-muhafiz-erisim.service", "reason": "Çekirdek koruma hizmet dosyası kaldırılmış"})
            elif cur_root.get("uid") != 0 or (int(cur_root.get("mode", 0)) & 0o022):
                tampered.append({"path": "/etc/systemd/system/yaver-muhafiz-erisim.service", "reason": "Çekirdek koruma hizmet dosyasının sahipliği/izinleri bozulmuş"})
            elif cur_root.get("sha256") != rec_root.get("sha256"):
                tampered.append({"path": "/etc/systemd/system/yaver-muhafiz-erisim.service", "reason": "Çekirdek koruma hizmet dosyası değiştirilmiş"})

        return {
            "ok": not tampered,
            "hmac_protected": hmac_ok,
            "mac_scheme": mac_scheme,
            "tampered": tampered,
        }

    def signature_summary(self) -> dict[str, Any]:
        """Return exact separated signature counters: malware signatures, YARA rules, IOC records, and CVE records."""
        st = self.get_state_raw()
        feeds = st.get("feeds") or {}
        bundle = self.load_rules_bundle()
        builtin_n = len(bundle.get("patterns") or [])
        ioc_n = len(bundle.get("sha256_iocs") or {})
        dom_n = len(bundle.get("malicious_domains") or [])
        yf_n = int((feeds.get("yara_forge_core") or {}).get("count") or 0) if (self.current_dir / "yara_forge_core.yrx").is_file() else 0
        kev_n = int((feeds.get("cisa_kev") or {}).get("count") or 0) if (self.current_dir / "cisa_kev.json").is_file() else 0
        arch_n = int((feeds.get("arch_security") or {}).get("count") or 0)
        clam_info = count_clamav_signatures([self.clamav_user_db_dir(), Path("/var/lib/clamav")])
        clam_n = int(clam_info.get("total") or 0) or int((feeds.get("clamav_db") or {}).get("count") or 0)
        malware_sigs = clam_n + builtin_n
        yara_rules = yf_n
        ioc_records = ioc_n + dom_n
        cve_records = kev_n + arch_n
        return {
            "malware_signatures": malware_sigs,
            "yara_rules": yara_rules,
            "ioc_records": ioc_records,
            "cve_records": cve_records,
            "builtin_rules": builtin_n,
            "yara_forge_rules": yf_n,
            "sha256_iocs": ioc_n,
            "malicious_domains": dom_n,
            "cisa_kev": kev_n,
            "arch_advisories": arch_n,
            "clamav_signatures": clam_n,
            "clamav_files": clam_info.get("files") or {},
            "total_signatures": malware_sigs + yara_rules + ioc_records + cve_records,
            "yara_forge_compiled": (self.current_dir / "yara_forge_core.yrx").is_file(),
        }

    def get_state_raw(self) -> dict[str, Any]:
        self._ensure_baseline()
        try:
            st = json.loads(self.state_file.read_text(encoding="utf-8"))
            return st if isinstance(st, dict) else {}
        except (OSError, ValueError):
            return {}

    def get_state(self) -> dict[str, Any]:
        st = self.get_state_raw()
        if st:
            st["last_success_tr"] = _fmt_tr(st.get("last_success_at") or "")
            st["last_attempt_tr"] = _fmt_tr(st.get("last_attempt_at") or "")
            bulk = st.get("last_bulk_update") if isinstance(st.get("last_bulk_update"), dict) else {}
            if bulk and bulk.get("finished_at") and not bulk.get("finished_at_tr"):
                bulk = {**bulk, "finished_at_tr": _fmt_tr_datetime(str(bulk.get("finished_at") or ""))}
            st["last_bulk_update"] = bulk
            # Pick the genuinely NEWEST real feed update timestamp across bulk update, automatic
            # last_success_at, and individual successful feed entries (never let an old bulk update
            # mask a newer automatic update, and never fabricate a timestamp when none succeeded).
            cand_isos: list[str] = []
            for raw_iso in (bulk.get("finished_at"), st.get("last_success_at")):
                if isinstance(raw_iso, str) and raw_iso.strip():
                    cand_isos.append(raw_iso.strip())
            feeds_map = st.get("feeds") if isinstance(st.get("feeds"), dict) else {}
            for _fk, _fv in feeds_map.items():
                if isinstance(_fv, dict) and str(_fv.get("status") or "").lower() == "ok":
                    u_iso = str(_fv.get("updated_at") or "").strip()
                    if u_iso:
                        cand_isos.append(u_iso)
            best_iso = ""
            best_ts = -1.0
            for iso_s in cand_isos:
                try:
                    ts_v = datetime.fromisoformat(iso_s.replace("Z", "+00:00")).timestamp()
                except ValueError:
                    ts_v = 0.0
                if ts_v > best_ts:
                    best_ts = ts_v
                    best_iso = iso_s
            st["last_security_update_tr"] = _fmt_tr_datetime(best_iso) if best_iso else ""
            st["has_previous_backup"] = (self.previous_dir / "rules.json").is_file() or (self.previous_dir / "cisa_kev.json").is_file()
            st["abuse_ch_key_configured"] = bool(self._get_abuse_ch_key())
            st["signatures"] = self.signature_summary()
            mp = self._integrity_manifest_path()
            mac_scheme = ""
            if mp.is_file() and not mp.is_symlink():
                try:
                    mac_scheme = str(json.loads(mp.read_text(encoding="utf-8")).get("mac_scheme") or "")
                except (OSError, ValueError):
                    mac_scheme = "corrupted"
            st["self_integrity"] = {
                "hmac_protected": mac_scheme == "hmac-sha256-keyring",
                "mac_scheme": mac_scheme or "uninitialized",
            }
        return st

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        st = self.get_state_raw()
        if "auto_update_enabled" in patch:
            st["auto_update_enabled"] = bool(patch["auto_update_enabled"])
        if "engine_auto_update_enabled" in patch:
            st["engine_auto_update_enabled"] = bool(patch["engine_auto_update_enabled"])
        if "yara_forge_enabled" in patch:
            st["yara_forge_enabled"] = bool(patch["yara_forge_enabled"])
        if "abuse_ch_enabled" in patch:
            st["abuse_ch_enabled"] = bool(patch["abuse_ch_enabled"])
        if "interval_seconds" in patch:
            st["interval_seconds"] = max(3600, min(7 * 86400, int(patch["interval_seconds"])))
        _atomic_write_json(self.state_file, st)
        self.record_self_integrity()
        return self.get_state()

    def load_rules_bundle(self) -> dict[str, Any]:
        self._ensure_baseline()
        p = self.current_dir / "rules.json"
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("patterns"), list):
                return data
        except (OSError, ValueError):
            pass
        return {
            "version": BUILTIN_RULE_VERSION,
            "patterns": BUILTIN_PATTERNS,
            "sha256_iocs": {
                EICAR_SHA256: {
                    "name": "EICAR Standart Güvenlik Test Dosyası",
                    "family": "EICAR-Test",
                    "source": "builtin",
                    "severity": "critical",
                }
            },
            "malicious_domains": [],
        }

    def load_kev_map(self) -> dict[str, dict[str, str]]:
        p = self.current_dir / "cisa_kev.json"
        if not p.is_file():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            cves = data.get("cves") if isinstance(data, dict) else None
            return cves if isinstance(cves, dict) else {}
        except (OSError, ValueError):
            return {}

    def run_self_test(self, candidate_dir: Path) -> tuple[bool, str]:
        """Verify candidate database passes positive EICAR check, benign negative check, and schema checks."""
        rules_p = candidate_dir / "rules.json"
        if not rules_p.is_file():
            return False, "Aday kural dosyası eksik."
        try:
            bundle = json.loads(rules_p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return False, f"Aday kural JSON bozuk: {exc}"
        patterns = bundle.get("patterns")
        iocs = bundle.get("sha256_iocs")
        if not isinstance(patterns, list) or not patterns or not isinstance(iocs, dict):
            return False, "Kural veya IOC şeması geçersiz."
        # 1. Compile every regex to ensure zero broken syntax enters active DB
        eicar_matched = False
        benign_sample = "Merhaba Yaver Linux — güvenli günlük metin dosyası 2026."
        for pat in patterns:
            if not isinstance(pat, dict) or not pat.get("id") or not pat.get("pattern"):
                return False, "Eksik kural tanımı."
            kind = str(pat.get("kind") or "literal")
            val = str(pat.get("pattern"))
            if kind == "literal":
                if val in EICAR_TEST_STRING:
                    eicar_matched = True
                if val in benign_sample:
                    return False, f"Yanlış pozitif öz-test başarısız: {pat['id']}"
            elif kind == "regex":
                try:
                    rx = re.compile(val, re.I)
                except re.error as exc:
                    return False, f"Geçersiz regex ({pat['id']}): {exc}"
                if rx.search(benign_sample):
                    return False, f"Yanlış pozitif regex öz-testi başarısız: {pat['id']}"
            else:
                return False, f"Desteklenmeyen kural türü: {kind}"
        if EICAR_SHA256 in iocs:
            eicar_matched = True
        if not eicar_matched:
            return False, "EICAR doğrulama öz-testi başarısız."
        kev_p = candidate_dir / "cisa_kev.json"
        if kev_p.is_file():
            try:
                kev = json.loads(kev_p.read_text(encoding="utf-8"))
                if not isinstance(kev.get("cves"), dict) or len(kev["cves"]) < 50:
                    return False, "CISA KEV öz-test doğrulaması başarısız."
            except (OSError, ValueError) as exc:
                return False, f"CISA KEV dosyası okunamadı: {exc}"
        return True, "Öz-test geçti (EICAR pozitif, zararsız negatif, şema doğrulandı)."

    def is_update_due(self, *, now_ts: float | None = None) -> bool:
        st = self.get_state_raw()
        if not st.get("auto_update_enabled", True):
            return False
        raw_interval = int(st.get("interval_seconds") or DEFAULT_UPDATE_INTERVAL_S)
        # Migrate legacy 12h default smoothly to the new 4h cadence
        if raw_interval == 12 * 3600:
            raw_interval = DEFAULT_UPDATE_INTERVAL_S
        interval = max(3600, raw_interval)
        if st.get("last_status") == "partial":
            interval = min(interval, FAILED_SOURCE_RETRY_S)
        last_ok = str(st.get("last_success_at") or "")
        if not last_ok:
            return True
        try:
            prev_ts = datetime.fromisoformat(last_ok.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return True
        now = time.time() if now_ts is None else now_ts
        return (now - prev_ts) >= interval

    @property
    def _waiting_path(self) -> Path:
        return self.root / "waiting.json"

    def _note_waiting(self, reason: str) -> None:
        """Remember why a due update was held back. Informational only: never read as a security decision."""
        try:
            if not reason:
                self._waiting_path.unlink(missing_ok=True)
            elif self.waiting_reason() != reason:
                _atomic_write_json(self._waiting_path, {"reason": reason, "since": _now_utc_iso()})
        except OSError:
            pass

    def waiting_reason(self) -> str:
        try:
            return str(json.loads(self._waiting_path.read_text(encoding="utf-8")).get("reason") or "")[:60]
        except (OSError, ValueError, AttributeError):
            return ""

    def overdue_tr(self, *, now_ts: float | None = None) -> str:
        """'' while updates run on time, otherwise a sentence saying they are late and why."""
        now = time.time() if now_ts is None else now_ts
        if not self.get_state_raw().get("auto_update_enabled", True):
            return "Otomatik güncelleme kapalı."
        if not self.is_update_due(now_ts=now - OVERDUE_GRACE_S):
            return ""
        if self.waiting_reason() == "integrity_key_unavailable":
            return "Güncelleme bekliyor: imza anahtarı için KWallet cüzdanının açılması gerekiyor."
        return "Güncelleme gecikti; son doğrulanan veritabanıyla koruma sürüyor."

    @staticmethod
    def _mark_sources(feeds: dict[str, Any], source_results: list[dict[str, str]], now_iso: str) -> None:
        """A source that could not be read keeps its data but is no longer reported as current."""
        for result in source_results:
            meta = feeds.get(result.get("id") or "")
            if not isinstance(meta, dict):
                continue
            if result.get("status") == "failed":
                meta.update(status="error", failed_at=now_iso, last_error=str(result.get("detail_tr") or "")[:100])
            elif result.get("status") == "ok":
                meta.pop("failed_at", None)
                meta.pop("last_error", None)

    def update_feeds(
        self,
        *,
        force: bool = False,
        allow_network: bool = True,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Perform an atomic, self-tested threat feed update with ETag/304 conditional requests and automatic rollback."""
        st = self.get_state_raw()
        if int(st.get("interval_seconds") or 0) == 12 * 3600:
            st["interval_seconds"] = DEFAULT_UPDATE_INTERVAL_S
        now_iso = _now_utc_iso()
        if not force and not self.is_update_due():
            return {"ok": True, "skipped": True, "reason": "not_due", "source_results": [], "state": self.get_state()}
        if self._signed_but_key_unavailable():
            # Updating now would change signed files we cannot re-sign; wait until KWallet is unlocked.
            self._note_waiting("integrity_key_unavailable")
            return {"ok": True, "skipped": True, "reason": "integrity_key_unavailable", "source_results": [], "state": self.get_state()}
        if not allow_network:
            st["last_attempt_at"] = now_iso
            st["offline_fallback"] = True
            st["last_status"] = "offline_cached"
            st["last_message_tr"] = "Çevrimdışı mod: son doğrulanan tehdit veritabanı ile koruma sürüyor."
            _atomic_write_json(self.state_file, st)
            self.record_self_integrity()
            return {"ok": True, "offline": True, "source_results": [], "state": self.get_state()}

        self._note_waiting("")
        self.staging_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        stage = Path(tempfile.mkdtemp(prefix="stage-", dir=str(self.staging_root)))
        os.chmod(stage, 0o700)
        try:
            feeds = dict(st.get("feeds") or {})
            updated_any = False
            files_changed = False
            staged_files: dict[str, bytes] = {}
            errors: list[str] = []
            source_results: list[dict[str, str]] = []
            arch_raw_to_sync: bytes | None = None

            def _emit_step(stage_tr: str, completed: int) -> None:
                if callable(on_progress):
                    try:
                        on_progress({
                            "stage_tr": stage_tr,
                            "completed": completed,
                            "total": 6,
                            "source_results": list(source_results),
                        })
                    except Exception:
                        pass

            # 1. Arch Security Tracker (official JSON, conditional ETag/Last-Modified, no API key)
            _emit_step("Güvenlik açığı veritabanı (Arch Security) kontrol ediliyor…", 0)
            try:
                prev_arch = dict(feeds.get("arch_security") or {})
                arch_hdrs: dict[str, str] = {}
                if (self.current_dir / "arch_advisories.json").is_file():
                    if prev_arch.get("etag"):
                        arch_hdrs["If-None-Match"] = str(prev_arch["etag"])
                    if prev_arch.get("last_modified"):
                        arch_hdrs["If-Modified-Since"] = str(prev_arch["last_modified"])
                status, raw, resp_hdrs = self._fetch(ARCH_ADVISORIES_URL, headers=arch_hdrs or None, timeout_s=15.0)
                if status == 304:
                    feeds.setdefault("arch_security", {})["status"] = "ok"
                    feeds["arch_security"]["checked_at"] = now_iso
                    updated_any = True
                    source_results.append({"id": "arch_security", "label_tr": "Arch Güvenlik Duyuruları", "status": "ok", "detail_tr": "Güncel"})
                elif status == 200 and raw:
                    parsed_arch = _parse_arch_advisories(raw)
                    if parsed_arch["sha256"] != prev_arch.get("sha256") or not (self.current_dir / "arch_advisories.json").is_file():
                        staged_files["arch_advisories.json"] = raw
                        arch_raw_to_sync = raw
                        files_changed = True
                    feeds["arch_security"] = {
                        "version": now_iso[:10],
                        "count": parsed_arch["count"],
                        "sha256": parsed_arch["sha256"],
                        "etag": resp_hdrs.get("etag") or prev_arch.get("etag") or "",
                        "last_modified": resp_hdrs.get("last-modified") or prev_arch.get("last_modified") or "",
                        "updated_at": now_iso,
                        "status": "ok",
                    }
                    updated_any = True
                    source_results.append({"id": "arch_security", "label_tr": "Arch Güvenlik Duyuruları", "status": "ok", "detail_tr": f"{parsed_arch['count']} kayıt"})
                else:
                    raise ValueError(f"HTTP {status}")
            except Exception as exc:
                errors.append(f"Arch Security Tracker: {exc}")
                source_results.append({"id": "arch_security", "label_tr": "Arch Güvenlik Duyuruları", "status": "failed", "detail_tr": str(exc)[:100]})

            # 2. CISA KEV Catalog (official JSON, ETag conditional, no API key)
            _emit_step("Güvenlik açığı kataloğu (CISA KEV) kontrol ediliyor…", 1)
            try:
                prev_kev = dict(feeds.get("cisa_kev") or {})
                prev_etag = str(prev_kev.get("etag") or "")
                req_hdrs = {"If-None-Match": prev_etag} if prev_etag and (self.current_dir / "cisa_kev.json").is_file() else {}
                status, raw, hdrs = self._fetch(CISA_KEV_URL, headers=req_hdrs or None, timeout_s=15.0)
                if status == 304:
                    feeds.setdefault("cisa_kev", {})["status"] = "ok"
                    feeds["cisa_kev"]["checked_at"] = now_iso
                    updated_any = True
                    source_results.append({"id": "cisa_kev", "label_tr": "CISA KEV Zafiyet Kataloğu", "status": "ok", "detail_tr": "Güncel"})
                elif status == 200 and raw:
                    parsed_kev = _parse_cisa_kev(raw)
                    if parsed_kev["sha256"] != prev_kev.get("sha256") or not (self.current_dir / "cisa_kev.json").is_file():
                        staged_files["cisa_kev.json"] = json.dumps(parsed_kev, ensure_ascii=False, indent=2).encode("utf-8")
                        files_changed = True
                    feeds["cisa_kev"] = {
                        "version": parsed_kev["catalog_version"] or now_iso[:10],
                        "count": parsed_kev["count"],
                        "sha256": parsed_kev["sha256"],
                        "etag": hdrs.get("etag") or prev_etag,
                        "updated_at": now_iso,
                        "status": "ok",
                    }
                    updated_any = True
                    source_results.append({"id": "cisa_kev", "label_tr": "CISA KEV Zafiyet Kataloğu", "status": "ok", "detail_tr": f"{parsed_kev['count']} CVE"})
                else:
                    raise ValueError(f"HTTP {status}")
            except Exception as exc:
                errors.append(f"CISA KEV: {exc}")
                source_results.append({"id": "cisa_kev", "label_tr": "CISA KEV Zafiyet Kataloğu", "status": "failed", "detail_tr": str(exc)[:100]})

            # 3. YARA-Forge Core ruleset (conditional ETag on GitHub release API + SHA-256 + worker compile)
            _emit_step("YARA kuralları (YARA-Forge) güncelleniyor…", 2)
            if st.get("yara_forge_enabled", True):
                try:
                    prev_yf = dict(feeds.get("yara_forge_core") or {})
                    yf_hdrs = (
                        {"If-None-Match": str(prev_yf["etag"])}
                        if prev_yf.get("etag") and (self.current_dir / "yara_forge_core.yrx").is_file()
                        else None
                    )
                    status, rel_raw, rel_hdrs = self._fetch(YARA_FORGE_LATEST_API, headers=yf_hdrs, timeout_s=12.0)
                    if status == 304:
                        feeds.setdefault("yara_forge_core", {})["status"] = "ok"
                        feeds["yara_forge_core"]["checked_at"] = now_iso
                        updated_any = True
                        source_results.append({"id": "yara_forge_core", "label_tr": "YARA Kuralları", "status": "ok", "detail_tr": "Güncel"})
                    elif status == 200 and rel_raw:
                        rel = json.loads(rel_raw.decode("utf-8"))
                        tag = str(rel.get("tag_name") or "")
                        asset = next(
                            (a for a in (rel.get("assets") or []) if str(a.get("name") or "") == "yara-forge-rules-core.zip"),
                            None,
                        )
                        if not asset or not asset.get("browser_download_url"):
                            raise ValueError("YARA-Forge core paketi bulunamadı.")
                        expected_digest = str(asset.get("digest") or "")
                        if not expected_digest:
                            raise ValueError("YARA-Forge SHA-256 doğrulama özeti eksik; reddedildi.")
                        prev_tag = str(prev_yf.get("version") or "")
                        if tag and tag == prev_tag and (self.current_dir / "yara_forge_core.yrx").is_file():
                            feeds["yara_forge_core"]["status"] = "ok"
                            if rel_hdrs.get("etag"):
                                feeds["yara_forge_core"]["etag"] = rel_hdrs["etag"]
                            feeds["yara_forge_core"]["checked_at"] = now_iso
                            updated_any = True
                            source_results.append({"id": "yara_forge_core", "label_tr": "YARA Kuralları", "status": "ok", "detail_tr": f"Güncel ({tag})"})
                        else:
                            zst, zraw, _ = self._fetch(str(asset["browser_download_url"]), timeout_s=25.0)
                            if zst != 200 or not verify_sha256(zraw, expected_digest):
                                raise ValueError("YARA-Forge SHA-256 bütünlük doğrulaması başarısız.")
                            combined_yar, rule_cnt = _safe_extract_yara_zip(zraw)
                            yar_dst = stage / "yara_forge_core.yar"
                            _atomic_write_bytes(yar_dst, combined_yar.encode("utf-8"))
                            yrx_dst = stage / "yara_forge_core.yrx"
                            # Compile into serialized YARA-X binary in a short-lived worker subprocess (0 idle RAM!)
                            project_src = str(Path(__file__).resolve().parents[2])
                            env = dict(os.environ)
                            env["PYTHONPATH"] = project_src + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
                            comp = subprocess.run(
                                [sys.executable, "-m", "yaver_linux.agent.guardian_scan_worker",
                                 "--compile-yara", str(yar_dst), str(yrx_dst)],
                                capture_output=True, text=True, timeout=60, env=env, check=False,
                            )
                            if comp.returncode != 0:
                                raise ValueError(f"YARA-X derleme/öz-test başarısız: {(comp.stdout or comp.stderr).strip()[:180]}")
                            comp_meta = json.loads((comp.stdout.strip().splitlines() or ["{}"])[-1])
                            if not comp_meta.get("ok"):
                                raise ValueError(str(comp_meta.get("error") or "YARA-X derleme başarısız"))
                            yar_dst.unlink(missing_ok=True)
                            staged_files["yara_forge_core.yrx"] = yrx_dst.read_bytes()
                            files_changed = True
                            feeds["yara_forge_core"] = {
                                "version": tag or now_iso[:10],
                                "count": int(comp_meta.get("rule_count") or rule_cnt),
                                "sha256": expected_digest,
                                "yrx_sha256": str(comp_meta.get("yrx_sha256") or ""),
                                "etag": rel_hdrs.get("etag") or "",
                                "updated_at": now_iso,
                                "status": "ok",
                            }
                            updated_any = True
                            source_results.append({"id": "yara_forge_core", "label_tr": "YARA Kuralları", "status": "ok", "detail_tr": f"{feeds['yara_forge_core']['count']} kural"})
                    else:
                        raise ValueError(f"HTTP {status}")
                except Exception as exc:
                    errors.append(f"YARA-Forge Core: {exc}")
                    source_results.append({"id": "yara_forge_core", "label_tr": "YARA Kuralları", "status": "failed", "detail_tr": str(exc)[:100]})
            else:
                source_results.append({"id": "yara_forge_core", "label_tr": "YARA Kuralları", "status": "skipped", "detail_tr": "Koruma ayarlarından kapalı"})

            # 4. abuse.ch authenticated feeds (ThreatFox + MalwareBazaar + URLhaus — only when Auth-Key stored in keyring)
            _emit_step("IOC kaynakları kontrol ediliyor…", 3)
            api_key = self._get_abuse_ch_key()
            if api_key:
                try:
                    rules_bundle = json.loads((self.current_dir / "rules.json").read_text(encoding="utf-8"))
                    iocs = dict(rules_bundle.get("sha256_iocs") or {})
                    domains = set(rules_bundle.get("malicious_domains") or [])
                    added_hashes = 0
                    added_domains = 0
                    tf_count = 0
                    mb_count = 0
                    uh_count = 0

                    # 4a. ThreatFox recent IOCs (hashes + domains) — allowlist redirect opener strips Auth-Key cross-host
                    safe_opener = urllib.request.build_opener(_SafeRedirectHandler())
                    tf_req = urllib.request.Request(
                        validate_feed_url("https://threatfox-api.abuse.ch/api/v1/"),
                        data=json.dumps({"query": "get_iocs", "days": 1}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "Auth-Key": api_key, "User-Agent": "YaverLinux-Guardian/1.0"},
                        method="POST",
                    )
                    with safe_opener.open(tf_req, timeout=15.0) as resp:
                        tf_parsed = json.loads(resp.read(MAX_FEED_BYTES).decode("utf-8"))
                    for row in (tf_parsed.get("data") or [])[:1500]:
                        if not isinstance(row, dict):
                            continue
                        itype = str(row.get("ioc_type") or "")
                        val = str(row.get("ioc") or "").strip().lower()
                        if itype == "sha256_hash" and re.fullmatch(r"[0-9a-f]{64}", val):
                            iocs[val] = {
                                "name": str(row.get("malware_printable") or "ThreatFox IOC")[:80],
                                "family": str(row.get("malware") or "unknown")[:48],
                                "source": "abuse.ch/threatfox",
                                "severity": "critical",
                            }
                            added_hashes += 1
                            tf_count += 1
                        elif itype == "domain" and val and "." in val:
                            domains.add(val[:128])
                            added_domains += 1
                            tf_count += 1

                    # 4b. MalwareBazaar recent SHA-256 samples
                    mb_req = urllib.request.Request(
                        validate_feed_url("https://mb-api.abuse.ch/api/v1/"),
                        data=b"query=get_recent&selector=100",
                        headers={"Content-Type": "application/x-www-form-urlencoded", "Auth-Key": api_key, "User-Agent": "YaverLinux-Guardian/1.0"},
                        method="POST",
                    )
                    with safe_opener.open(mb_req, timeout=15.0) as resp:
                        mb_parsed = json.loads(resp.read(MAX_FEED_BYTES).decode("utf-8"))
                    for row in (mb_parsed.get("data") or [])[:500]:
                        if not isinstance(row, dict):
                            continue
                        h = str(row.get("sha256_hash") or "").strip().lower()
                        if re.fullmatch(r"[0-9a-f]{64}", h):
                            iocs[h] = {
                                "name": str(row.get("signature") or row.get("file_name") or "MalwareBazaar")[:80],
                                "family": str(row.get("signature") or "malware")[:48],
                                "source": "abuse.ch/malwarebazaar",
                                "severity": "critical",
                            }
                            added_hashes += 1
                            mb_count += 1

                    # 4c. URLhaus recent malicious distribution hosts
                    uh_req = urllib.request.Request(
                        validate_feed_url("https://urlhaus-api.abuse.ch/api/v1/urls/recent/limit/200/"),
                        headers={"Auth-Key": api_key, "User-Agent": "YaverLinux-Guardian/1.0"},
                    )
                    with safe_opener.open(uh_req, timeout=15.0) as resp:
                        uh_parsed = json.loads(resp.read(MAX_FEED_BYTES).decode("utf-8"))
                    for row in (uh_parsed.get("urls") or [])[:200]:
                        if not isinstance(row, dict):
                            continue
                        host = (urlparse(str(row.get("url") or "")).hostname or "").casefold()
                        if host and "." in host:
                            domains.add(host[:128])
                            added_domains += 1
                            uh_count += 1

                    # Bound IOC table size cleanly (keep EICAR + freshest 5000 hashes, 2000 domains)
                    if len(iocs) > 5000:
                        eicar_entry = iocs.get(EICAR_SHA256)
                        trimmed = dict(list(iocs.items())[-4999:])
                        if eicar_entry:
                            trimmed[EICAR_SHA256] = eicar_entry
                        iocs = trimmed
                    rules_bundle["sha256_iocs"] = iocs
                    rules_bundle["malicious_domains"] = sorted(domains)[:2000]
                    rules_bundle["updated_at"] = now_iso
                    staged_files["rules.json"] = json.dumps(rules_bundle, ensure_ascii=False, indent=2).encode("utf-8")
                    files_changed = True
                    feeds["abuse_ch"] = {
                        "version": now_iso[:10],
                        "count": added_hashes + added_domains,
                        "hashes": added_hashes,
                        "domains": added_domains,
                        "sources": {
                            "threatfox": tf_count,
                            "malwarebazaar": mb_count,
                            "urlhaus": uh_count,
                        },
                        "updated_at": now_iso,
                        "status": "ok",
                    }
                    updated_any = True
                    source_results.append({"id": "abuse_ch", "label_tr": "IOC Kaynakları (abuse.ch)", "status": "ok", "detail_tr": f"{added_hashes + added_domains} kayıt"})
                except Exception as exc:
                    errors.append(f"abuse.ch: {exc}")
                    source_results.append({"id": "abuse_ch", "label_tr": "IOC Kaynakları (abuse.ch)", "status": "failed", "detail_tr": str(exc)[:100]})
            else:
                feeds["abuse_ch"] = {"version": "", "count": 0, "status": "optional_key_required"}
                source_results.append({"id": "abuse_ch", "label_tr": "IOC Kaynakları (abuse.ch)", "status": "skipped", "detail_tr": "İsteğe bağlı anahtar tanımlı değil"})

            # 5. Optional user-space FreshClam CVD update (respects ClamAV CDN limits via ScriptedUpdates + 4h cadence)
            _emit_step("ClamAV imza veritabanı güncelleniyor…", 4)
            freshclam_bin = self._resolve_freshclam()
            if freshclam_bin:
                try:
                    from .guardian_scan_cache import apply_low_io_and_cpu_priority
                    cdb = self.clamav_user_db_dir()
                    cdb.mkdir(parents=True, exist_ok=True, mode=0o700)
                    cfg_p = cdb / "freshclam.conf"
                    cfg_text = (
                        f"DatabaseDirectory {cdb}\nDatabaseMirror database.clamav.net\n"
                        "DNSDatabaseInfo current.cvd.clamav.net\nScriptedUpdates yes\n"
                    )
                    if not cfg_p.is_file() or cfg_p.read_text(encoding="utf-8", errors="ignore") != cfg_text:
                        cfg_p.write_text(cfg_text, encoding="utf-8")
                        os.chmod(cfg_p, 0o600)
                    fr = subprocess.run(
                        [freshclam_bin, f"--config-file={cfg_p}", f"--datadir={cdb}", "--no-warnings"],
                        capture_output=True, text=True, timeout=180, check=False,
                        preexec_fn=lambda: apply_low_io_and_cpu_priority(nice_inc=15),
                    )
                    clam_info = count_clamav_signatures([cdb, Path("/var/lib/clamav")])
                    sig_cnt = int(clam_info.get("total") or 0)
                    if sig_cnt == 0:
                        m_sig = re.search(r"(\d+)\s+signatures", fr.stdout + "\n" + fr.stderr)
                        if m_sig:
                            sig_cnt = int(m_sig.group(1))
                    if fr.returncode == 0 or sig_cnt > 0:
                        feeds["clamav_db"] = {
                            "version": now_iso[:10],
                            "count": sig_cnt,
                            "files": clam_info.get("files") or {},
                            "updated_at": now_iso,
                            "status": "ok",
                        }
                        updated_any = True
                        source_results.append({"id": "clamav_db", "label_tr": "ClamAV İmzaları", "status": "ok", "detail_tr": f"{sig_cnt:,} imza".replace(",", ".") if sig_cnt else "Güncel"})
                    else:
                        detail = (fr.stderr or fr.stdout).strip()[:160]
                        feeds["clamav_db"] = {
                            **{k: v for k, v in (feeds.get("clamav_db") or {}).items() if k in ("version", "count", "files")},
                            "status": "error",
                            "message_tr": "ClamAV imza veritabanı indirilemedi; diğer korumalar sürüyor.",
                            "detail": detail,
                            "checked_at": now_iso,
                        }
                        errors.append(f"ClamAV (FreshClam): {detail}")
                        source_results.append({"id": "clamav_db", "label_tr": "ClamAV İmzaları", "status": "failed", "detail_tr": detail[:100] or "İndirilemedi"})
                except Exception as exc:
                    feeds["clamav_db"] = {
                        **{k: v for k, v in (feeds.get("clamav_db") or {}).items() if k in ("version", "count", "files")},
                        "status": "error",
                        "message_tr": "ClamAV imza veritabanı güncellemesi çalışmadı; diğer korumalar sürüyor.",
                        "detail": str(exc)[:160],
                        "checked_at": now_iso,
                    }
                    errors.append(f"ClamAV (FreshClam): {exc}")
                    source_results.append({"id": "clamav_db", "label_tr": "ClamAV İmzaları", "status": "failed", "detail_tr": str(exc)[:100]})
            elif shutil.which("clamscan"):
                feeds["clamav_db"] = {**(feeds.get("clamav_db") or {}), "status": "not_checked",
                                      "message_tr": "ClamAV kurulu; imza güncellemesi uygulama içinden yapılır."}
                source_results.append({"id": "clamav_db", "label_tr": "ClamAV İmzaları", "status": "skipped", "detail_tr": "FreshClam bulunamadı"})
            else:
                feeds["clamav_db"] = {"version": "", "count": 0, "status": "not_installed"}
                source_results.append({"id": "clamav_db", "label_tr": "ClamAV İmzaları", "status": "skipped", "detail_tr": "ClamAV kurulu değil"})

            if not updated_any and errors:
                if "clamav_db" in feeds:
                    st.setdefault("feeds", {})["clamav_db"] = feeds["clamav_db"]
                self._mark_sources(st.setdefault("feeds", {}), source_results, now_iso)
                st["last_attempt_at"] = now_iso
                st["offline_fallback"] = True
                st["last_status"] = "offline_cached"
                st["last_message_tr"] = (
                    "Tehdit veritabanı güncellenemedi (ağ veya kaynak erişimi yok); "
                    "son doğrulanan veritabanıyla koruma kesintisiz sürüyor."
                )
                hist = list(st.get("history") or [])
                hist.insert(0, {"at": now_iso, "at_tr": _fmt_tr(now_iso), "status": "offline_cached", "detail": "; ".join(errors)[:240]})
                st["history"] = hist[:20]
                _atomic_write_json(self.state_file, st)
                self.record_self_integrity()
                return {"ok": False, "offline_fallback": True, "errors": errors, "source_results": source_results, "state": self.get_state()}

            # Only stage, self-test, backup & rewrite files when signature payloads actually changed (saves ~18 MiB SSD writes per 304!)
            test_msg = "Değişiklik yok; mevcut doğrulanan veritabanı güncel."
            if files_changed:
                def _link_or_copy(src: Path, dst: Path) -> None:
                    try:
                        os.link(src, dst)
                    except OSError:
                        shutil.copy2(src, dst)

                for item in self.current_dir.iterdir():
                    if item.is_file() and not item.is_symlink() and item.name not in staged_files:
                        _link_or_copy(item, stage / item.name)
                for fname, payload_bytes in staged_files.items():
                    _atomic_write_bytes(stage / fname, payload_bytes)

                ok_test, test_msg = self.run_self_test(stage)
                if not ok_test:
                    st["last_attempt_at"] = now_iso
                    st["last_status"] = "rolled_back"
                    st["last_message_tr"] = f"Güncelleme öz-testi geçemedi; önceki sağlam veritabanı korundu ({test_msg})."
                    hist = list(st.get("history") or [])
                    hist.insert(0, {"at": now_iso, "at_tr": _fmt_tr(now_iso), "status": "rolled_back", "detail": test_msg})
                    st["history"] = hist[:20]
                    _atomic_write_json(self.state_file, st)
                    self.record_self_integrity()
                    return {"ok": False, "rolled_back": True, "error": test_msg, "source_results": source_results, "state": self.get_state()}

                # Atomic backup of current -> previous, then promote changed files into current
                backup_tmp = Path(tempfile.mkdtemp(prefix="prev-", dir=str(self.staging_root)))
                os.chmod(backup_tmp, 0o700)
                for item in self.current_dir.iterdir():
                    if item.is_file() and not item.is_symlink():
                        _link_or_copy(item, backup_tmp / item.name)
                if self.previous_dir.exists():
                    shutil.rmtree(self.previous_dir, ignore_errors=True)
                os.replace(backup_tmp, self.previous_dir)

                try:
                    for fname, payload_bytes in staged_files.items():
                        _atomic_write_bytes(self.current_dir / fname, payload_bytes)
                    if arch_raw_to_sync is not None:
                        _atomic_write_bytes(self.arch_cache_path, arch_raw_to_sync)
                except Exception as swap_exc:
                    self.rollback()
                    raise RuntimeError(f"Atomik geçiş hatası, geri alındı: {swap_exc}") from swap_exc

            st["last_attempt_at"] = now_iso
            st["last_success_at"] = now_iso
            st["offline_fallback"] = False
            self._mark_sources(feeds, source_results, now_iso)
            st["feeds"] = feeds
            st["last_status"] = "partial" if errors else "ok"
            st["last_message_tr"] = (
                f"Tehdit veritabanı güncellendi ve doğrulandı (bazı isteğe bağlı kaynaklara ulaşılamadı: {len(errors)})."
                if errors else (
                    "Tehdit veritabanı güncellendi, bütünlük ve öz-test doğrulandı."
                    if files_changed else
                    "Tehdit veritabanı güncel (yeni değişiklik yok)."
                )
            )
            hist = list(st.get("history") or [])
            hist.insert(0, {
                "at": now_iso,
                "at_tr": _fmt_tr(now_iso),
                "status": st["last_status"],
                "detail": test_msg + (f" · Uyarılar: {'; '.join(errors)[:160]}" if errors else ""),
            })
            st["history"] = hist[:20]
            _atomic_write_json(self.state_file, st)
            self.record_self_integrity()
            return {"ok": True, "updated": True, "files_changed": files_changed, "errors": errors, "source_results": source_results, "state": self.get_state()}
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def update_guardian_engine(
        self,
        *,
        allow_network: bool = True,
        force: bool = False,
        python_exe: Path | str | None = None,
        backup_root: Path | None = None,
        pypi_reader: Callable[[str], bytes] | None = None,
        local_find_links: Path | None = None,
        post_verify: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Auto-update Guardian's YARA-X venv engine with publisher/ABI checks, SHA-256, EICAR probe & rollback."""
        st = self.get_state_raw()
        if (not force and not st.get("engine_auto_update_enabled", True)) or not allow_network:
            return {"ok": True, "skipped": True}
        try:
            from ..venv_updater import (
                VenvComponentUpdater,
                _installed_version_in_env,
                assess_venv_compatibility,
                fetch_pypi_latest_release,
            )
            py = Path(python_exe or sys.executable)
            cur_ver = _installed_version_in_env(py, "yara-x")
            now_iso = _now_utc_iso()
            if not cur_ver:
                engine_info = {
                    "status": "not_installed",
                    "last_checked_at": now_iso,
                    "yara_x_version": "",
                    "verification": "YARA-X hedef ortamda kurulu değil.",
                }
                st["engine_update"] = engine_info
                _atomic_write_json(self.state_file, st)
                self.record_self_integrity()
                return {"ok": True, "engine_update": engine_info}

            rel = fetch_pypi_latest_release("yara-x", reader=pypi_reader)
            latest_ver = str(rel.get("version") or "")
            if rel.get("yanked"):
                engine_info = {
                    "status": "blocked_yanked",
                    "last_checked_at": now_iso,
                    "yara_x_version": cur_ver,
                    "candidate_version": latest_ver,
                    "verification": "Aday sürüm PyPI üzerinde geri çekilmiş (yanked); kurulmadı.",
                }
                st["engine_update"] = engine_info
                _atomic_write_json(self.state_file, st)
                self.record_self_integrity()
                return {"ok": False, "reason": "yanked", "engine_update": engine_info}

            if not rel.get("publisher_verified"):
                engine_info = {
                    "status": "blocked_untrusted_publisher",
                    "last_checked_at": now_iso,
                    "yara_x_version": cur_ver,
                    "candidate_version": latest_ver,
                    "verification": "Yayıncı kaynağı (VirusTotal/yara-x) doğrulanamadı; güncelleme reddedildi.",
                }
                st["engine_update"] = engine_info
                _atomic_write_json(self.state_file, st)
                self.record_self_integrity()
                return {"ok": False, "reason": "untrusted_publisher", "engine_update": engine_info}

            compat = assess_venv_compatibility(
                "yara-x",
                cur_ver,
                latest_ver,
                prerelease=bool(rel.get("prerelease")),
                requires_python=str(rel.get("requires_python") or ""),
                python_exe=py,
            )
            engine_info: dict[str, Any] = {
                "status": "up_to_date",
                "last_checked_at": now_iso,
                "yara_x_version": cur_ver,
                "candidate_version": latest_ver,
                "publisher_verified": True,
                "compat_tier": compat.get("tier", ""),
                "compat_reason_tr": compat.get("reason_tr", ""),
                "verification": "PyPI HTTPS + VirusTotal yayıncı eşleşmesi + SHA-256 + Python ABI + EICAR öz-testi + otomatik geri dönüş",
            }
            if compat.get("tier") == "current":
                st["engine_update"] = engine_info
                _atomic_write_json(self.state_file, st)
                self.record_self_integrity()
                return {"ok": True, "engine_update": engine_info}

            if not compat.get("auto_eligible"):
                engine_info["status"] = "skipped_compat"
                st["engine_update"] = engine_info
                _atomic_write_json(self.state_file, st)
                self.record_self_integrity()
                return {"ok": True, "skipped": True, "reason": compat.get("tier"), "engine_update": engine_info}

            broot = Path(backup_root) if backup_root is not None else (self.runtime_dir / "venv-backups")
            updater = VenvComponentUpdater(broot, python_exe=py, reader=pypi_reader)
            try:
                res = updater.update_component(
                    "yara-x",
                    latest_ver,
                    post_verify=post_verify,
                    local_find_links=local_find_links,
                )
                engine_info["status"] = "updated" if res.get("ok") else "rolled_back"
                engine_info["yara_x_version"] = _installed_version_in_env(py, "yara-x") or cur_ver
                engine_info["backup_id"] = res.get("backup_id", "")
                engine_info["verified_sha256"] = res.get("verified_sha256") or {}
                st["engine_update"] = engine_info
                _atomic_write_json(self.state_file, st)
                self.record_self_integrity()
                return {"ok": True, "updated": True, "engine_update": engine_info, "result": res}
            except Exception as upd_exc:
                engine_info["status"] = "rolled_back"
                engine_info["error"] = str(upd_exc)[:240]
                engine_info["yara_x_version"] = _installed_version_in_env(py, "yara-x") or cur_ver
                st["engine_update"] = engine_info
                _atomic_write_json(self.state_file, st)
                self.record_self_integrity()
                return {"ok": False, "rolled_back": True, "error": str(upd_exc), "engine_update": engine_info}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def rollback(self) -> dict[str, Any]:
        """Atomically restore the previous verified threat database."""
        if not self.previous_dir.is_dir():
            return {"ok": False, "error": "Geri dönülecek önceki sağlam veritabanı yedeği yok."}
        ok_prev, msg_prev = self.run_self_test(self.previous_dir)
        if not ok_prev:
            return {"ok": False, "error": f"Önceki yedek doğrulamadan geçemedi: {msg_prev}"}
        for item in self.previous_dir.iterdir():
            if item.is_file() and not item.is_symlink():
                _atomic_write_bytes(self.current_dir / item.name, item.read_bytes())
        st = self.get_state_raw()
        now_iso = _now_utc_iso()
        st["last_status"] = "rolled_back"
        st["last_message_tr"] = "Önceki sağlam tehdit veritabanı sürümü geri yüklendi."
        hist = list(st.get("history") or [])
        hist.insert(0, {"at": now_iso, "at_tr": _fmt_tr(now_iso), "status": "rolled_back", "detail": st["last_message_tr"]})
        st["history"] = hist[:20]
        _atomic_write_json(self.state_file, st)
        self.record_self_integrity()
        return {"ok": True, "state": self.get_state()}

    def update_all_security(
        self,
        *,
        force: bool = True,
        allow_network: bool = True,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        engine_kwargs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """One-click verified bulk update: ClamAV, YARA, IOC, vulnerability DBs & Guardian YARA-X engine.

        Strictly reuses existing SHA-256/HMAC/self-test/rollback pipelines and NEVER updates OS packages.
        """
        total_steps = 6

        def _emit(
            *,
            running: bool,
            completed: int,
            stage_tr: str,
            sources: list[dict[str, str]],
            status: str = "running",
            summary_tr: str = "",
            finished_at_tr: str = "",
        ) -> None:
            if not callable(on_progress):
                return
            succ = [s for s in sources if s.get("status") == "ok"]
            fail = [s for s in sources if s.get("status") == "failed"]
            skip = [s for s in sources if s.get("status") == "skipped"]
            try:
                on_progress({
                    "running": running,
                    "completed": min(completed, total_steps),
                    "total": total_steps,
                    "stage_tr": stage_tr,
                    "sources": list(sources),
                    "succeeded": succ,
                    "failed": fail,
                    "skipped": skip,
                    "status": status,
                    "summary_tr": summary_tr,
                    "finished_at_tr": finished_at_tr,
                })
            except Exception:
                pass

        sources: list[dict[str, str]] = []
        _emit(
            running=True,
            completed=0,
            stage_tr="Güvenlik kaynakları güncelleniyor…",
            sources=sources,
        )

        def _feed_progress(p: dict[str, Any]) -> None:
            nonlocal sources
            sources = list(p.get("source_results") or [])
            _emit(
                running=True,
                completed=int(p.get("completed") or 0),
                stage_tr=str(p.get("stage_tr") or "Güvenlik kaynakları güncelleniyor…"),
                sources=sources,
            )

        feed_res = self.update_feeds(force=force, allow_network=allow_network, on_progress=_feed_progress)
        sources = list(feed_res.get("source_results") or sources)

        if feed_res.get("offline"):
            now_iso = _now_utc_iso()
            fin_tr = _fmt_tr_datetime(now_iso)
            summary = "Çevrimdışı mod: son doğrulanan güvenlik veritabanıyla koruma sürüyor."
            _emit(running=False, completed=total_steps, stage_tr=summary, sources=sources, status="offline", summary_tr=summary, finished_at_tr=fin_tr)
            return {"ok": True, "offline": True, "summary_tr": summary, "sources": sources, "state": self.get_state()}

        if feed_res.get("reason") == "integrity_key_unavailable":
            summary = "KWallet bütünlük anahtarı kilitli olduğu için güncelleme ertelendi."
            _emit(running=False, completed=total_steps, stage_tr=summary, sources=sources, status="skipped", summary_tr=summary, finished_at_tr="")
            return {"ok": False, "reason": "integrity_key_unavailable", "summary_tr": summary, "sources": sources, "state": self.get_state()}

        # Step 6: Supported Guardian security component (YARA-X venv engine — never OS packages!)
        _emit(
            running=True,
            completed=5,
            stage_tr="Guardian tarama motoru (YARA-X) kontrol ediliyor…",
            sources=sources,
        )
        eng_res = self.update_guardian_engine(
            allow_network=allow_network,
            force=force,
            **(engine_kwargs or {}),
        )
        eng_info = eng_res.get("engine_update") if isinstance(eng_res.get("engine_update"), dict) else {}
        eng_status = str(eng_info.get("status") or ("skipped" if eng_res.get("skipped") else ("ok" if eng_res.get("ok") else "error")))
        if eng_status in ("up_to_date", "updated"):
            ver = str(eng_info.get("yara_x_version") or "")
            detail = f"Güncellendi ({ver})" if eng_status == "updated" else (f"Güncel ({ver})" if ver else "Güncel")
            sources.append({"id": "guardian_engine", "label_tr": "Guardian Motoru (YARA-X)", "status": "ok", "detail_tr": detail})
        elif eng_status in ("not_installed", "skipped_compat", "skipped"):
            reason_tr = str(eng_info.get("compat_reason_tr") or eng_info.get("verification") or "Atlandı")[:100]
            sources.append({"id": "guardian_engine", "label_tr": "Guardian Motoru (YARA-X)", "status": "skipped", "detail_tr": reason_tr})
        else:
            err_tr = str(eng_info.get("verification") or eng_info.get("error") or eng_res.get("error") or "Güncellenemedi")[:100]
            sources.append({"id": "guardian_engine", "label_tr": "Guardian Motoru (YARA-X)", "status": "failed", "detail_tr": err_tr})

        succ = [s for s in sources if s.get("status") == "ok"]
        fail = [s for s in sources if s.get("status") == "failed"]
        skip = [s for s in sources if s.get("status") == "skipped"]

        now_iso = _now_utc_iso()
        fin_tr = _fmt_tr_datetime(now_iso)
        if feed_res.get("rolled_back"):
            overall_status = "rolled_back"
            summary = "Doğrulama geçilemedi; önceki sağlam güvenlik veritabanı korundu."
        elif fail and succ:
            overall_status = "partial"
            summary = f"{len(succ)} kaynak güncellendi, {len(fail)} kaynak başarısız."
        elif fail and not succ:
            overall_status = "error"
            summary = f"Güvenlik kaynaklarına ulaşılamadı ({len(fail)} hata); mevcut veritabanı korundu."
        else:
            overall_status = "ok"
            summary = f"Tüm etkin güvenlik kaynakları güncel ({len(succ)} kaynak doğrulandı)."

        bulk_record = {
            "finished_at": now_iso,
            "finished_at_tr": fin_tr,
            "status": overall_status,
            "summary_tr": summary,
            "succeeded": succ,
            "failed": fail,
            "skipped": skip,
            "sources": sources,
        }
        st = self.get_state_raw()
        st["last_bulk_update"] = bulk_record
        if overall_status in ("ok", "partial"):
            st["last_success_at"] = now_iso
        st["last_attempt_at"] = now_iso
        st["last_status"] = overall_status
        st["last_message_tr"] = summary
        hist = list(st.get("history") or [])
        succ_names = ", ".join(s["label_tr"] for s in succ)
        fail_names = ", ".join(s["label_tr"] for s in fail)
        detail_parts = []
        if succ_names:
            detail_parts.append(f"Başarılı: {succ_names}")
        if fail_names:
            detail_parts.append(f"Başarısız: {fail_names}")
        hist.insert(0, {
            "at": now_iso,
            "at_tr": _fmt_tr(now_iso),
            "kind": "bulk_security_update",
            "status": overall_status,
            "detail": " · ".join(detail_parts) if detail_parts else summary,
        })
        st["history"] = hist[:25]
        _atomic_write_json(self.state_file, st)
        self.record_self_integrity()

        _emit(
            running=False,
            completed=total_steps,
            stage_tr=summary,
            sources=sources,
            status=overall_status,
            summary_tr=summary,
            finished_at_tr=fin_tr,
        )
        return {
            "ok": overall_status in ("ok", "partial"),
            "status": overall_status,
            "summary_tr": summary,
            "succeeded": succ,
            "failed": fail,
            "skipped": skip,
            "sources": sources,
            "finished_at_tr": fin_tr,
            "feed_result": feed_res,
            "engine_result": eng_res,
            "state": self.get_state(),
        }
