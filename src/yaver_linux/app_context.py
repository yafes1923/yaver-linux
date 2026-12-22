"""Shared structured application context hub across Yaver, Muhafız, and all UI pages (Bölüm 4).

Design goals:
1. Yaver reads its own subsystems (Muhafız/security, health, hardware, software, automation,
   learning) directly from structured read-only data — NEVER by taking screenshots of its own UI.
2. Zero cost on ordinary general chat: `build_turn_context()` returns `included=False`,
   `developer_context=""`, `char_count=0` unless the user query or explicit UI focus targets
   an internal domain.
3. Strict privacy & secret hygiene:
   - Never leaks passwords, API keys, tokens, cookies, KWallet keys, or raw `/home/<user>` paths
     (always masked to `~`).
   - Strictly separates main user profile from isolated/temporary test profiles (`profile_id`,
     `is_isolated`, `profile_scope`) so data never mixes across profiles.
4. Cache staleness & live system drift detection:
   - Flags stale caches (`cache_stale=True`) and compares cached kernel / package versions
     against live `uname -r` / local `pacman` data (`cache_mismatch_warning_tr`).
5. Multi-provider parity:
   - Emits a compact, provider-agnostic `developer_context` string usable identically by
     Codex, Antigravity ACP, and OpenAI/Free API within `max_chars` (default 2400 chars),
     without adding a single byte to the static 36,000-char instruction budget.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable

from .sensitive_text import MARK, mask_secrets

VALID_PAGES: frozenset[str] = frozenset({
    "chat",
    "yaver",
    "health",
    "security",
    "automation",
    "learning",
    "software",
    "hardware",
    "logs",
    "settings",
    "knowledge",
})

DOMAINS: tuple[str, ...] = (
    "security",
    "health",
    "hardware",
    "software",
    "automation",
    "learning",
    "logs",
    "knowledge",
    "settings",
    "performance",
)

PAGE_TO_DOMAINS: dict[str, tuple[str, ...]] = {
    "security": ("security",),
    "health": ("health",),
    "hardware": ("hardware",),
    "software": ("software",),
    "automation": ("automation",),
    "learning": ("learning",),
    "logs": ("logs",),
    "knowledge": ("knowledge",),
    "settings": ("settings",),
}

_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(?:password|parola|sifre|şifre|secret|token|api[_-]?key|auth[_-]?key|"
    r"cookie|kwallet|wallet[_-]?key|private[_-]?key|session[_-]?id|credential|bearer|csrf|oauth)"
)
_KWALLET_OR_COOKIE_VALUE_RE = re.compile(
    r"(?i)\b(?:kwallet(?::|//|\s+key|\s+anahtar\w*)|wallet[_-]?key|session[_-]?cookie|"
    r"cookie[_-]?jar|kwalletd\w*)\s*[:=]?\s*[^\s,;\"']+"
)
_HOME_PATH_RE = re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+")


def _tr_lower(text: str) -> str:
    s = str(text or "")
    s = s.replace("İ", "i").replace("I", "ı").lower().replace("i\u0307", "i")
    return " ".join(s.split())


def mask_home_paths(text: str) -> str:
    """Replace current user home and any `/home/<user>` or `/Users/<user>` prefix with `~`."""
    s = str(text or "")
    if not s:
        return ""
    home = str(Path.home())
    if home and home in s:
        s = s.replace(home, "~")
    return _HOME_PATH_RE.sub("~", s)


def sanitize_context_value(value: Any, *, _depth: int = 0) -> Any:
    """Recursively mask `/home/<user>` paths, secrets, cookies, tokens, and KWallet keys."""
    if _depth > 8:
        return "[kısaltıldı]"
    if isinstance(value, str):
        s = mask_home_paths(value)
        s = _KWALLET_OR_COOKIE_VALUE_RE.sub(MARK, s)
        s = mask_secrets(s)
        return s
    if isinstance(value, Path):
        return mask_home_paths(str(value))
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            ks = str(k)
            if _SENSITIVE_KEY_RE.search(ks):
                out[ks] = MARK
            else:
                out[ks] = sanitize_context_value(v, _depth=_depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize_context_value(item, _depth=_depth + 1) for item in value]
    return value


def _default_main_profile_roots() -> tuple[Path, ...]:
    home = Path.home()
    xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))
    xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (home / ".config"))
    return (
        (xdg_data / "yaver-linux").resolve(),
        (xdg_cfg / "yaver-linux").resolve(),
    )


def detect_profile_isolation(profile_root: Path | str | None) -> bool:
    """Distinguish main user profile (`False`) from isolated/temp test profiles (`True`)."""
    if profile_root is None or str(profile_root).strip() == "":
        return False
    resolved = Path(profile_root).expanduser().resolve()
    main_roots = _default_main_profile_roots()
    for mr in main_roots:
        if resolved == mr:
            return False
    tmp_root = Path(tempfile.gettempdir()).resolve()
    try:
        resolved.relative_to(tmp_root)
        return True
    except ValueError:
        pass
    parts_low = {p.casefold() for p in resolved.parts}
    if parts_low & {".dev", "tmp", "temp", "pytest", "isolated", "test-profile", "test_profile"}:
        return True
    if any(tok in resolved.name.casefold() for tok in ("isolated", "test", "tmp", "sandbox", "kabul")):
        return True
    # Any non-default explicit profile directory is treated as isolated unless it IS a main root.
    return True


def compute_profile_id(profile_root: Path | str | None, *, is_isolated: bool) -> str:
    """Return a stable, path-free profile identifier that never reveals `/home/<user>`."""
    norm = str(Path(profile_root).expanduser().resolve()) if profile_root else "default-main"
    digest = hashlib.blake2s(norm.encode("utf-8"), digest_size=6).hexdigest()
    prefix = "iso" if is_isolated else "main"
    return f"{prefix}-{digest}"


def _parse_timestamp_epoch(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if val > 1_000_000_000 else None
    s = str(raw).strip()
    if not s:
        return None
    try:
        val = float(s)
        return val if val > 1_000_000_000 else None
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _default_live_kernel_release() -> str:
    try:
        return str(os.uname().release or "").strip()
    except OSError:
        return ""


def _default_live_package_versions(pkg_names: list[str]) -> dict[str, str]:
    """Fast, strictly read-only local `pacman -Q` lookup for a small set of package names (zero network)."""
    clean = [
        p for p in dict.fromkeys(str(x or "").strip() for x in pkg_names)
        if p and re.fullmatch(r"[A-Za-z0-9@._+-]{1,96}", p)
    ][:12]
    if not clean or not shutil.which("pacman"):
        return {}
    try:
        proc = subprocess.run(
            ["pacman", "-Q", *clean],
            capture_output=True,
            text=True,
            timeout=2.5,
            env={**os.environ, "LC_ALL": "C"},
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    out: dict[str, str] = {}
    for line in (proc.stdout or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2:
            out[parts[0]] = parts[1]
    return out


def _read_os_release_pretty() -> str:
    try:
        raw = Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore")
        for line in raw.splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")[:80]
    except OSError:
        pass
    return ""


# ---- Domain relevance matching (general Turkish & English signals; zero hardcoded test prompts) ----

_DOMAIN_PATTERNS: dict[str, re.Pattern[str]] = {
    "security": re.compile(
        r"\b(?:muhafız\w*|güvenlik\w*|zafiyet\w*|cve(?:-\d{4}-\d+)?|"
        r"zararlı\w*|virüs\w*|karantina\w*|tehdit\w*|şüpheli\s+dosya\w*|"
        r"yedek\s+çekirdek\w*|standby\s+kernel|python\s+(?:paket|bağımlılık)\w*|"
        r"doğrulanamayan\s+paket\w*|kapsam\s+dışı\s+paket\w*|açık\s+var\s+mı|"
        r"güvenlik\s+açığ\w*|güvenlik\s+güncelleme\w*|ağ\s+dinleyici\w*|açık\s+port\w*)\b"
    ),
    "health": re.compile(
        r"\b(?:sistem\s+sağlığ\w*|sağlık\s+(?:durum\w*|sayfa\w*|özet\w*)|"
        r"sıcaklık\w*|ısın(?:ma|ıyor)\w*|kaç\s+derece|ssd\s+sağlığ\w*|"
        r"nvme\s+(?:sağlığ\w*|sıcaklı\w*)|disk\s+sağlığ\w*|smart\s+durum\w*|"
        r"bellek\s+baskı\w*|psi\s+(?:bellek|cpu|io)|sistemde\s+sorun\s+var\s+mı)\b"
    ),
    "hardware": re.compile(
        r"\b(?:donanım\w*|ram\s+(?:kullanım\w*|tüketim\w*|ne\s+kadar|durum\w*)|"
        r"bellek\s+(?:kullanım\w*|tüketim\w*|ne\s+kadar)|"
        r"cpu\s+(?:kullanım\w*|yüzde\w*|yük\w*)|işlemci\s+(?:kullanım\w*|yük\w*)|"
        r"gpu\s+(?:kullanım\w*|yük\w*|yüzde\w*)|ekran\s+kartı\s+(?:kullanım\w*|yük\w*)|"
        r"zram\w*|pss\b|kaynak\s+tüketim\w*|yaver\s+ne\s+kadar\s+(?:ram|bellek|cpu)|"
        r"muhafız\s+ne\s+kadar\s+(?:ram|bellek|cpu)|oyun\s+modu)\b"
    ),
    "software": re.compile(
        r"\b(?:yazılım\s+(?:bilgi\w*|sayfa\w*|durum\w*)|bekleyen\s+güncelleme\w*|"
        r"sistem\s+güncelleme\w*|paket\s+güncelleme\w*|pacman\s+güncelleme\w*|"
        r"güncelleme\s+var\s+mı|kurulu\s+(?:paket|çekirdek|sürüm)\w*|"
        r"çekirdek\s+sürüm\w*|kernel\s+sürüm\w*|flatpak\s+güncelleme\w*)\b"
    ),
    "automation": re.compile(
        r"\b(?:otomasyon\w*|rutin(?:ler\w*)?|zamanlanmış\s+görev\w*|"
        r"sabah\s+brifing\w*|brifing\s+durum\w*|başarısız\s+(?:rutin|otomasyon)\w*|"
        r"etkin\s+(?:rutin|otomasyon)\w*)\b"
    ),
    "learning": re.compile(
        r"\b(?:öğrenme\s+merkezi\w*|öğrendiğin\s+ders\w*|ders\s+sayı\w*|"
        r"beceri\s+sayı\w*|öğrenme\s+istatistik\w*|a/b\s+(?:özet\w*|ölçüm\w*|karşılaştırma\w*)|"
        r"iyileştirme\s+öneri\w*|otonom\s+araştırma\w*)\b"
    ),
}

_PAGE_DEICTIC_RE = re.compile(
    r"\b(?:bu\s+(?:sayfa\w*|ekran\w*|kart\w*|uyarı\w*|sorun\w*|kayıt\w*|sekme\w*|bölüm\w*|liste\w*)|"
    r"buradaki\s+(?:uyarı\w*|sorun\w*|kart\w*|kayıt\w*|veri\w*|sayı\w*|hata\w*)|"
    r"seçili\s+(?:kart\w*|sorun\w*|öğe\w*|kayıt\w*)|"
    r"açık\s+sayfa\w*|bu\s+kart\s+ne\s+diyor)\b"
)


_GUARDIAN_DATA_TR = {
    "package-coverage.json": "paket kapsam taraması",
    "extended-coverage.json": "Python/AUR/yerel bileşen taraması",
    "last_scan_at": "son dosya taraması",
    "last_vuln_scan_at": "güvenlik açığı taraması",
    "last_coverage_at": "paket kapsam taraması",
}


_services_at: dict[int, list[str]] = {}


def _services_started_at(epoch: float) -> list[str]:
    """System services systemd started within two seconds of `epoch`, read from its own journal entries."""
    key = int(epoch)
    if key not in _services_at:
        names: list[str] = []
        try:
            out = subprocess.run(
                ["journalctl", "--system", "-q", "_PID=1", "JOB_TYPE=start", f"--since=@{key - 2}", f"--until=@{key + 3}",
                 "-o", "json", "--output-fields=UNIT,MESSAGE", "-n", "40"],
                capture_output=True, text=True, timeout=2.0, check=False).stdout
            for line in out.splitlines():
                row = json.loads(line)
                unit = str(row.get("UNIT") or "")
                if unit.endswith(".service"):
                    names.append(f"{unit}: {str(row.get('MESSAGE') or '')[:90]}")
        except (OSError, subprocess.SubprocessError, ValueError):
            return []
        while len(_services_at) >= 32:
            _services_at.pop(next(iter(_services_at)))
        _services_at[key] = list(dict.fromkeys(names))[:3]
    return _services_at[key]


def _short_evidence(value: Any, limit: int = 220) -> str:
    """The reason stands at the end of the evidence line. A plain cut dropped it behind a long path, and Yaver then told
    the owner that the alert had no details."""
    text = re.sub(r"/[^\s·,;()]{40,}", lambda m: "/".join(m.group(0).split("/")[:2]) + "/…/" + "/".join(m.group(0).split("/")[-2:])[-60:],
                  str(value or ""))
    return text if len(text) <= limit else text[:limit // 2].rstrip() + " … " + text[-(limit // 2 - 3):].lstrip()


def _same_moment_services(issue: dict[str, Any]) -> dict[str, Any]:
    """An access whose program was gone before it could be named: tell what the system itself started just then.

    This is a clue for the explanation. The finding, its severity and its state stay as they are."""
    ev = issue.get("evidence") if isinstance(issue.get("evidence"), dict) else {}
    epoch = ev.get("event_time_epoch")
    if not isinstance(epoch, (int, float)) or any(isinstance(a, dict) and a.get("exe") for a in ev.get("accessors") or []):
        return {}
    services = _services_started_at(float(epoch))
    return {"services_started_same_second": services,
            "note": "Olası kaynak budur; süreç kimliği kesinleşmedi. Böyle anlat, telaşlandırma."} if services else {}


def _local_time(value: Any) -> str:
    epoch = _parse_timestamp_epoch(value)
    return time.strftime("%d.%m %H:%M", time.localtime(epoch)) if epoch else ""


def _age_tr(seconds: float) -> str:
    minutes = int(seconds // 60)
    return f"{minutes} dk önce" if minutes < 90 else f"{round(minutes / 60)} saat önce"


class AppContextHub:
    """Central structured context provider shared across Yaver chat, Muhafız, and all UI pages."""

    def __init__(
        self,
        *,
        profile_root: Path | str | None = None,
        is_isolated: bool | None = None,
        guardian_service: Any = None,
        automation_store: Any = None,
        learning_store: Any = None,
        providers: dict[str, Callable[..., dict[str, Any]]] | None = None,
        cache_max_age_s: float = 3600.0,
        live_kernel_getter: Callable[[], str] | None = None,
        live_package_versions_getter: Callable[[list[str]], dict[str, str]] | None = None,
        briefing_provider: Callable[[], dict[str, Any]] | None = None,
        storage_health_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._profile_root: Path = (
            Path(profile_root).expanduser().resolve()
            if profile_root is not None and str(profile_root).strip()
            else _default_main_profile_roots()[0]
        )
        self._is_isolated: bool = (
            bool(is_isolated)
            if is_isolated is not None
            else detect_profile_isolation(self._profile_root)
        )
        self._profile_id: str = compute_profile_id(self._profile_root, is_isolated=self._is_isolated)
        self._cache_max_age_s: float = max(60.0, float(cache_max_age_s or 3600.0))

        self._active_page: str = "chat"
        self._active_tab: str = ""
        self._selected_card_id: str = ""
        self._selected_issue_key: str = ""
        self._ui_updated_at: float = time.time()

        self._guardian = guardian_service
        self._automation = automation_store
        self._learning = learning_store
        self._briefing_provider = briefing_provider
        self._storage_health_provider = storage_health_provider
        self._live_kernel_getter = live_kernel_getter or _default_live_kernel_release
        self._live_pkg_versions_getter = live_package_versions_getter or _default_live_package_versions
        self._custom_providers: dict[str, Callable[..., dict[str, Any]]] = {}
        if isinstance(providers, dict):
            for dom, fn in providers.items():
                if dom in DOMAINS and callable(fn):
                    self._custom_providers[dom] = fn

    # ---- Profile boundary & identity ----

    @property
    def profile_id(self) -> str:
        return self._profile_id

    @property
    def is_isolated(self) -> bool:
        return self._is_isolated

    @property
    def profile_scope(self) -> str:
        return "isolated_profile" if self._is_isolated else "main_profile"

    def matches_profile(self, other_root: Path | str) -> bool:
        try:
            return Path(other_root).expanduser().resolve() == self._profile_root
        except OSError:
            return False

    def profile_metadata(self) -> dict[str, Any]:
        return {
            "profile_id": self._profile_id,
            "is_isolated": self._is_isolated,
            "profile_scope": self.profile_scope,
            "profile_path_masked": mask_home_paths(str(self._profile_root)),
        }

    # ---- Service & UI state wiring (Public API for controller.py & QML) ----

    def attach_services(
        self,
        *,
        guardian_service: Any = None,
        automation_store: Any = None,
        learning_store: Any = None,
        briefing_provider: Callable[[], dict[str, Any]] | None = None,
        storage_health_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        with self._lock:
            if guardian_service is not None:
                self._guardian = guardian_service
            if automation_store is not None:
                self._automation = automation_store
            if learning_store is not None:
                self._learning = learning_store
            if briefing_provider is not None:
                self._briefing_provider = briefing_provider
            if storage_health_provider is not None:
                self._storage_health_provider = storage_health_provider

    def register_provider(self, domain: str, adapter: Callable[..., dict[str, Any]]) -> None:
        dom = str(domain or "").strip().casefold()
        if dom not in DOMAINS:
            raise ValueError(f"Desteklenmeyen alan: {domain}. Geçerli alanlar: {', '.join(DOMAINS)}")
        if not callable(adapter):
            raise TypeError("Sağlayıcı adaptörü çağrılabilir (callable) olmalıdır.")
        with self._lock:
            self._custom_providers[dom] = adapter

    def set_ui_state(
        self,
        *,
        active_page: str | None = None,
        active_tab: str | None = None,
        selected_card_id: str | None = None,
        selected_issue_key: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if active_page is not None:
                cand = str(active_page).strip().casefold()
                if cand in VALID_PAGES:
                    if cand != self._active_page and selected_card_id is None and selected_issue_key is None:
                        self._selected_card_id = ""
                        self._selected_issue_key = ""
                    self._active_page = cand
            if active_tab is not None:
                self._active_tab = str(active_tab).strip()[:64]
            if selected_card_id is not None:
                self._selected_card_id = str(selected_card_id).strip()[:120]
            if selected_issue_key is not None:
                self._selected_issue_key = str(selected_issue_key).strip()[:160]
            self._ui_updated_at = time.time()
            return self.get_ui_state()

    def clear_selection(self) -> dict[str, Any]:
        return self.set_ui_state(selected_card_id="", selected_issue_key="")

    def get_ui_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "active_page": self._active_page,
                "active_tab": self._active_tab,
                "selected_card_id": self._selected_card_id,
                "selected_issue_key": self._selected_issue_key,
                "profile_id": self._profile_id,
                "is_isolated": self._is_isolated,
                "profile_scope": self.profile_scope,
            }

    # ---- Domain selection ----

    def select_relevant_domains(
        self,
        user_query: str,
        *,
        explicit_focus: dict[str, Any] | None = None,
    ) -> list[str]:
        """Select ONLY domains genuinely needed for this turn (returns `[]` on ordinary chat)."""
        selected: list[str] = []

        def _add(dom: str) -> None:
            if dom in DOMAINS and dom not in selected:
                selected.append(dom)

        # 1. Explicit focus (e.g., user clicked "Yaver ile İncele" on a card/issue)
        if isinstance(explicit_focus, dict) and explicit_focus:
            raw_doms = explicit_focus.get("domains")
            if isinstance(raw_doms, (list, tuple)):
                for d in raw_doms:
                    _add(str(d).strip().casefold())
            exp_domain = str(explicit_focus.get("domain") or "").strip().casefold()
            if exp_domain:
                _add(exp_domain)
            exp_page = str(explicit_focus.get("page") or explicit_focus.get("active_page") or "").strip().casefold()
            for d in PAGE_TO_DOMAINS.get(exp_page, ()):
                _add(d)
            exp_tab = str(explicit_focus.get("tab") or explicit_focus.get("active_tab") or "").strip().casefold()
            for d in PAGE_TO_DOMAINS.get(exp_tab, ()):
                _add(d)
            if (explicit_focus.get("card_id") or explicit_focus.get("selected_card_id")
                    or explicit_focus.get("issue_key") or explicit_focus.get("selected_issue_key")) and not selected:
                ui = self.get_ui_state()
                for d in PAGE_TO_DOMAINS.get(ui["active_page"], ("security",)):
                    _add(d)

        # 2. Query domain signals
        norm = _tr_lower(user_query)
        if norm:
            for dom, pat in _DOMAIN_PATTERNS.items():
                if pat.search(norm):
                    _add(dom)

        # 3. Deictic reference to currently open Yaver page/card/issue
        if norm and _PAGE_DEICTIC_RE.search(norm):
            ui = self.get_ui_state()
            page = ui["active_page"]
            tab = ui["active_tab"].casefold()
            if page in PAGE_TO_DOMAINS:
                for d in PAGE_TO_DOMAINS[page]:
                    _add(d)
            elif tab in PAGE_TO_DOMAINS:
                for d in PAGE_TO_DOMAINS[tab]:
                    _add(d)
            elif ui["selected_card_id"] or ui["selected_issue_key"]:
                _add("security")

        return selected

    # ---- 6 Built-in fault-tolerant read-only adapters ----

    def _detect_guardian_cache_timestamps(self, guardian: Any, dashboard: dict[str, Any]) -> tuple[float | None, float | None]:
        """Return `(oldest_epoch, cache_age_s)` from Guardian cache files/state."""
        now = time.time()
        epochs: list[float] = []
        named: dict[str, float] = {}  # which data is old: one old file must not make everything look old
        rt_dir = getattr(guardian, "runtime_dir", None)
        if rt_dir:
            base = Path(rt_dir)
            for rel in (
                "package-coverage.json",
                "extended-coverage.json",
                "actions/extended-coverage.json",
            ):
                p = base / rel
                if p.is_file():
                    try:
                        raw = json.loads(p.read_text(encoding="utf-8"))
                        ts = (
                            _parse_timestamp_epoch(raw.get("updated_at"))
                            or _parse_timestamp_epoch(raw.get("generated_at"))
                            or _parse_timestamp_epoch(raw.get("scanned_at"))
                        )
                        epochs.append(ts if ts is not None else p.stat().st_mtime)
                        named[_GUARDIAN_DATA_TR[p.name]] = max(epochs[-1], named.get(_GUARDIAN_DATA_TR[p.name], 0.0))
                    except (OSError, ValueError):
                        try:
                            epochs.append(p.stat().st_mtime)
                        except OSError:
                            pass
        get_state = getattr(guardian, "get_state", None)
        if callable(get_state):
            for key in ("last_scan_at", "last_vuln_scan_at", "last_coverage_at"):
                try:
                    ts = _parse_timestamp_epoch(get_state(key))
                    if ts is not None:
                        epochs.append(ts)
                        named[_GUARDIAN_DATA_TR[key]] = max(ts, named.get(_GUARDIAN_DATA_TR[key], 0.0))
                except Exception:
                    pass
        last_snap = getattr(guardian, "_last_snap", None)
        if isinstance(last_snap, dict):
            ts = _parse_timestamp_epoch(last_snap.get("captured_at") or last_snap.get("updated_at"))
            if ts is not None:
                epochs.append(ts)
        self._guardian_data_ages = {k: max(0.0, now - v) for k, v in named.items()}
        if not epochs:
            ts = _parse_timestamp_epoch(dashboard.get("updated_at"))
            if ts is not None:
                epochs.append(ts)
        if not epochs:
            return None, None
        oldest = min(epochs)
        return oldest, round(max(0.0, now - oldest), 1)

    def _read_security(self, *, selected_card_id: str = "", selected_issue_key: str = "") -> dict[str, Any]:
        guardian = self._guardian
        if guardian is None:
            return {"available": False, "note_tr": "Muhafız servisi bu bağlama bağlı değil."}

        dashboard = guardian.build_dashboard_summary() if callable(getattr(guardian, "build_dashboard_summary", None)) else {}
        manifest = guardian.build_report_manifest() if callable(getattr(guardian, "build_report_manifest", None)) else {}
        active_issues = guardian.list_issues("active") if callable(getattr(guardian, "list_issues", None)) else []
        vulns = guardian._current_vulnerabilities_view() if callable(getattr(guardian, "_current_vulnerabilities_view", None)) else {}
        ext_raw = guardian._read_raw_extended_coverage() if callable(getattr(guardian, "_read_raw_extended_coverage", None)) else {}

        py_cat = (ext_raw.get("categories") or {}).get("python_deps") if isinstance(ext_raw.get("categories"), dict) else {}
        if not isinstance(py_cat, dict):
            py_cat = {}
        py_items = [x for x in (py_cat.get("items") or []) if isinstance(x, dict)]
        py_total = int(py_cat.get("total_count") or 0)
        py_affected = int(py_cat.get("affected_count") if py_cat.get("affected_count") is not None else len(py_items))
        py_clean = int(py_cat.get("clean_count") if py_cat.get("clean_count") is not None else max(0, py_total - py_affected))

        active_vulns = [
            m for m in (vulns.get("matched") or [])
            if isinstance(m, dict) and m.get("impact_scope") != "standby_kernel"
        ]
        standby_kernels = [
            x for x in (vulns.get("standby_kernel_vulnerabilities") or [])
            if isinstance(x, dict)
        ]

        # Cache freshness + live system drift detection (`uname -r` and local `pacman -Q`)
        oldest_epoch, cache_age_s = self._detect_guardian_cache_timestamps(guardian, dashboard)
        cache_stale = bool(cache_age_s is not None and cache_age_s > self._cache_max_age_s)
        mismatch_warnings: list[str] = []

        live_kernel = ""
        try:
            live_kernel = str(self._live_kernel_getter() or "").strip()
        except Exception:
            live_kernel = ""
        cached_kernel_info = dashboard.get("running_kernel") if isinstance(dashboard.get("running_kernel"), dict) else {}
        cached_kernel_rel = str(
            cached_kernel_info.get("release") or vulns.get("running_kernel_release") or ""
        ).strip()
        if cached_kernel_rel and live_kernel and cached_kernel_rel != live_kernel:
            cache_stale = True
            mismatch_warnings.append(
                f"Muhafız önbelleği eski çekirdek sürümünü ({cached_kernel_rel}) gösteriyor; "
                f"güncel çalışan çekirdek {live_kernel}."
            )

        # Check cached versions of affected packages against live installed pacman versions
        pkg_expected: dict[str, str] = {}
        for item in active_vulns + standby_kernels:
            pname = str(item.get("package") or "").strip()
            pver = str(item.get("installed") or "").strip()
            if pname and pver:
                pkg_expected[pname] = pver
        for item in py_items:
            pname = str(item.get("pacman_package") or "").strip()
            pver = str(item.get("installed") or "").strip()
            if pname and pver:
                pkg_expected[pname] = pver
        if pkg_expected:
            try:
                live_pkgs = self._live_pkg_versions_getter(list(pkg_expected.keys())) or {}
            except Exception:
                live_pkgs = {}
            for pname, cached_ver in pkg_expected.items():
                live_ver = str(live_pkgs.get(pname) or "").strip()
                if live_ver and live_ver != cached_ver:
                    # Handle Arch epoch/pkgrel prefix/suffix safely: exact mismatch signals drift
                    if live_ver.split("-", 1)[0] != cached_ver.split("-", 1)[0] or (
                        "-" in cached_ver and live_ver != cached_ver
                    ):
                        cache_stale = True
                        mismatch_warnings.append(
                            f"Muhafız önbelleğindeki '{pname}' sürümü ({cached_ver}) ile güncel kurulu sürüm "
                            f"({live_ver}) farklı; önbellek bayat."
                        )

        if cache_stale and not mismatch_warnings and cache_age_s is not None:
            old = [f"{k} {_age_tr(a)}" for k, a in self._guardian_data_ages.items() if a > self._cache_max_age_s]
            fresh = [f"{k} {_age_tr(a)}" for k, a in self._guardian_data_ages.items() if a <= self._cache_max_age_s]
            mismatch_warnings.append(
                (f"Eski olan Muhafız verisi: {', '.join(old)}." + (f" Güncel: {', '.join(fresh)}." if fresh else "")
                 + " Yalnız adı geçen veriyi eski say.") if old
                else f"Muhafız önbelleği {_age_tr(cache_age_s)} güncellendi (bayat olabilir)."
            )

        # Selected card & selected issue detail (direct lossless focus)
        by_id = dashboard.get("by_id") if isinstance(dashboard.get("by_id"), dict) else {}
        selected_card = by_id.get(selected_card_id) if selected_card_id and selected_card_id in by_id else None
        selected_issue = None
        if selected_issue_key:
            low_key = selected_issue_key.casefold()
            for iss in active_issues:
                if not isinstance(iss, dict):
                    continue
                if str(iss.get("key") or "").casefold() == low_key or low_key in str(iss.get("title_tr") or "").casefold():
                    selected_issue = {
                        "key": str(iss.get("key") or ""),
                        "domain": str(iss.get("domain") or ""),
                        "severity": str(iss.get("severity") or ""),
                        "rule_id": str(iss.get("rule_id") or ""),
                        "title_tr": str(iss.get("title_tr") or "")[:140],
                        "summary_tr": str(iss.get("summary_tr") or iss.get("detail_tr") or "")[:240],
                    }
                    break
            if selected_issue is None:
                for pit in py_items:
                    if low_key in {
                        str(pit.get("name") or "").casefold(),
                        str(pit.get("pacman_package") or "").casefold(),
                    }:
                        selected_issue = {
                            "kind": "python_dep",
                            "name": str(pit.get("name") or ""),
                            "pacman_package": str(pit.get("pacman_package") or ""),
                            "installed": str(pit.get("installed") or ""),
                            "fix_available": bool(pit.get("fix_available")),
                            "managed_by": str(pit.get("managed_by") or pit.get("origin") or ""),
                            "advisory_ids": list(pit.get("advisory_ids") or [])[:4],
                        }
                        break

        compact_issues = [
            {
                "key": str(i.get("key") or ""),
                "severity": str(i.get("severity") or ""),
                "title_tr": str(i.get("title_tr") or "")[:100],
                # Without these the model can only repeat the title and alarm the owner.
                **({"evidence": _short_evidence(i.get("measurements_tr")),
                    "cause": str(i.get("possible_cause_tr") or "")[:150],
                    "last_seen": _local_time(i.get("last_seen")),
                    **_same_moment_services(i)} if n < 3 else {}),
            }
            for n, i in enumerate(active_issues[:5])
            if isinstance(i, dict)
        ]

        return {
            "available": True,
            "overall_tier": str(dashboard.get("overall_tier") or "unknown"),
            "overall_label_tr": str(dashboard.get("overall_label_tr") or ""),
            "running_kernel": {
                "cached_release": cached_kernel_rel,
                "live_release": live_kernel,
                "package": str(cached_kernel_info.get("package") or ""),
            },
            "counts": dict(manifest.get("counts") or {}),
            "verified_vulnerabilities": [
                {
                    "package": str(v.get("package") or ""),
                    "installed": str(v.get("installed") or ""),
                    "fix_available": bool(v.get("fix_available")),
                    "severity_tier": str(v.get("severity_tier") or ""),
                }
                for v in active_vulns[:5]
            ],
            "standby_kernels": [
                {
                    "package": str(k.get("package") or ""),
                    "installed": str(k.get("installed") or ""),
                    "active": False,
                }
                for k in standby_kernels[:3]
            ],
            "python_deps": {
                "total": py_total,
                "affected": py_affected,
                "clean": py_clean,
                "ratio_label": f"{py_affected}/{py_total}" if py_total else "0/0",
                "affected_items": [
                    {
                        "name": str(p.get("name") or ""),
                        "pacman_package": str(p.get("pacman_package") or ""),
                        "installed": str(p.get("installed") or ""),
                        "fix_available": bool(p.get("fix_available")),
                        "managed_by": str(p.get("managed_by") or p.get("origin") or ""),
                    }
                    for p in py_items[:4]
                ],
            },
            "active_issues_preview": compact_issues,
            "selected_card": selected_card,
            "selected_issue": selected_issue,
            "cache_updated_epoch": oldest_epoch,
            "cache_age_s": cache_age_s,
            "cache_stale": cache_stale,
            "cache_mismatch_warning_tr": " ".join(mismatch_warnings),
        }

    def _read_health(self, **_kw: Any) -> dict[str, Any]:
        from .workload_state import read_system_resource_snapshot
        from .agent.guardian_scan_cache import read_fast_hwmon_temps

        res = read_system_resource_snapshot(sample_cpu_ms=0)
        temps = read_fast_hwmon_temps()
        ram = res.get("ram") if isinstance(res.get("ram"), dict) else {}
        psi = res.get("psi") if isinstance(res.get("psi"), dict) else {}
        disk_io = res.get("disk_io") if isinstance(res.get("disk_io"), dict) else {}

        health_issues: list[dict[str, str]] = []
        if self._guardian is not None and callable(getattr(self._guardian, "list_issues", None)):
            try:
                for i in self._guardian.list_issues("active"):
                    if isinstance(i, dict) and i.get("domain") == "health":
                        health_issues.append({
                            "key": str(i.get("key") or ""),
                            "severity": str(i.get("severity") or ""),
                            "title_tr": str(i.get("title_tr") or "")[:100],
                        })
            except Exception:
                pass

        storage_summary: dict[str, Any] = {}
        if callable(self._storage_health_provider):
            try:
                raw_st = self._storage_health_provider()
                if isinstance(raw_st, dict):
                    storage_summary = raw_st
            except Exception:
                pass

        return {
            "available": True,
            "temperatures_c": temps,
            "ram": {
                "total_mib": ram.get("total_mib"),
                "used_mib": ram.get("used_mib"),
                "available_mib": ram.get("available_mib"),
                "used_pct": ram.get("used_pct"),
            },
            "pressure": {
                "memory_some_avg10": (psi.get("memory") or {}).get("some_avg10") if isinstance(psi.get("memory"), dict) else None,
                "cpu_some_avg10": (psi.get("cpu") or {}).get("some_avg10") if isinstance(psi.get("cpu"), dict) else None,
                "io_pressure": bool(disk_io.get("io_pressure", False)),
            },
            "health_issues_count": len(health_issues),
            "health_issues_preview": health_issues[:4],
            **({"storage_health": storage_summary} if storage_summary else {}),
        }

    def _read_hardware(self, **_kw: Any) -> dict[str, Any]:
        from .workload_state import (
            detect_workload,
            measure_component_consumption,
            read_system_resource_snapshot,
        )

        snap = read_system_resource_snapshot(sample_cpu_ms=0)
        comp = measure_component_consumption()
        wl = detect_workload()
        groups_raw = comp.get("groups") if isinstance(comp.get("groups"), dict) else comp
        component_pss: dict[str, dict[str, Any]] = {}
        for key in ("yaver", "muhafiz", "dev_agents"):
            g = groups_raw.get(key) if isinstance(groups_raw, dict) else None
            if isinstance(g, dict):
                component_pss[key] = {
                    "process_count": int(g.get("process_count") or 0),
                    "pss_mib": g.get("pss_mib"),
                    "cpu_time_s": g.get("cpu_time_s"),
                }

        return {
            "available": True,
            "ram": snap.get("ram") if isinstance(snap.get("ram"), dict) else {},
            "cpu": snap.get("cpu") if isinstance(snap.get("cpu"), dict) else {},
            "gpu": snap.get("gpu") if isinstance(snap.get("gpu"), dict) else {},
            "zram": snap.get("zram") if isinstance(snap.get("zram"), dict) else {},
            "component_pss": component_pss,
            "workload": {
                "gaming": bool(wl.get("gaming", False)) if isinstance(wl, dict) else False,
                "heavy": bool(wl.get("heavy", False)) if isinstance(wl, dict) else False,
                "active_games": list((wl.get("active_games") or [])[:4]) if isinstance(wl, dict) else [],
            },
        }

    def _read_software(self, **_kw: Any) -> dict[str, Any]:
        live_kernel = ""
        try:
            live_kernel = str(self._live_kernel_getter() or "").strip()
        except Exception:
            live_kernel = ""
        os_name = _read_os_release_pretty()

        pending_sec: dict[str, Any] = {}
        if self._guardian is not None and callable(getattr(self._guardian, "_pending_security_summary", None)):
            try:
                pending_sec = self._guardian._pending_security_summary() or {}
            except Exception:
                pending_sec = {}
        elif self._guardian is not None and getattr(self._guardian, "runtime_dir", None):
            try:
                from .agent.guardian import _read_local_pending_updates, classify_pending_security_updates
                pending_sec = classify_pending_security_updates(
                    Path(self._guardian.runtime_dir),
                    _read_local_pending_updates(),
                )
            except Exception:
                pending_sec = {}

        counts = pending_sec.get("counts") if isinstance(pending_sec.get("counts"), dict) else {}
        return {
            "available": True,
            "os_pretty": os_name,
            "running_kernel_release": live_kernel,
            "pending_total": int(pending_sec.get("total_pending") or 0),
            "pending_classification": {
                "confirmed_security_fix": int(counts.get("confirmed_security_fix") or 0),
                "security_sensitive_unverified": int(counts.get("security_sensitive_unverified") or 0),
                "regular_update": int(counts.get("regular_update") or 0),
            },
            "summary_tr": str(pending_sec.get("summary_tr") or "Bekleyen paket sınıflandırması hazır."),
            "confirmed_security_preview": [
                {
                    "name": str(x.get("name") or ""),
                    "old": str(x.get("old_version") or ""),
                    "new": str(x.get("new_version") or ""),
                }
                for x in (pending_sec.get("confirmed_security_fixes") or [])[:4]
                if isinstance(x, dict)
            ],
        }

    def _read_briefing_status(self) -> dict[str, Any]:
        if callable(self._briefing_provider):
            try:
                out = self._briefing_provider()
                if isinstance(out, dict):
                    return out
            except Exception:
                pass
        # Strictly read-only inspection of preferences under THIS profile_root only
        for cand in (
            self._profile_root / "preferences.json",
            self._profile_root / "runtime" / "preferences.json",
        ):
            if cand.is_file():
                try:
                    data = json.loads(cand.read_text(encoding="utf-8"))
                    if not isinstance(data, dict):
                        continue
                    if "startupBriefingEnabled" in data:
                        return {
                            "enabled": bool(data["startupBriefingEnabled"]),
                            "scheduled_time": str(data.get("startupBriefingScheduledTime") or "08:30"),
                            "frequency": str(data.get("startupBriefingFrequency") or "once_daily"),
                            "notify_desktop": bool(data.get("startupBriefingNotifyDesktop", True)),
                        }
                    sb = data.get("startupBriefing") or data.get("startup_briefing")
                    if isinstance(sb, dict):
                        return {
                            "enabled": bool(sb.get("enabled", False)),
                            "scheduled_time": str(sb.get("scheduled_time") or "08:30"),
                            "frequency": str(sb.get("frequency") or "once_daily"),
                            "notify_desktop": bool(sb.get("notify_desktop", True)),
                        }
                except (OSError, ValueError):
                    pass
        return {"enabled": False, "scheduled_time": "08:30", "frequency": "once_daily"}

    def _read_automation(self, **_kw: Any) -> dict[str, Any]:
        briefing = self._read_briefing_status()
        store = self._automation
        if store is None:
            return {
                "available": True,
                "store_attached": False,
                "active_count": 0,
                "paused_count": 0,
                "failed_recent_count": 0,
                "active_routines": [],
                "failed_runs": [],
                "morning_briefing": briefing,
            }
        tasks = store.list_tasks(limit=100) if callable(getattr(store, "list_tasks", None)) else []
        runs = store.list_runs(limit=20) if callable(getattr(store, "list_runs", None)) else []

        active_tasks = [
            t for t in tasks
            if isinstance(t, dict) and str(t.get("status") or "").casefold() in ("active", "enabled", "scheduled", "running")
        ]
        paused_tasks = [
            t for t in tasks
            if isinstance(t, dict) and str(t.get("status") or "").casefold() in ("paused", "disabled")
        ]
        failed_runs = [
            r for r in runs
            if isinstance(r, dict) and str(r.get("status") or "").casefold() in ("failed", "error")
        ]

        return {
            "available": True,
            "store_attached": True,
            "total_routines": len(tasks),
            "active_count": len(active_tasks),
            "paused_count": len(paused_tasks),
            "failed_recent_count": len(failed_runs),
            "active_routines": [
                {
                    "id": str(t.get("id") or ""),
                    "title": str(t.get("title") or t.get("name") or "")[:80],
                    "status": str(t.get("status") or ""),
                    "last_status": str(t.get("last_status") or ""),
                }
                for t in active_tasks[:5]
            ],
            "failed_runs": [
                {
                    "task_id": str(r.get("task_id") or ""),
                    "status": str(r.get("status") or ""),
                    "error": str(r.get("error") or r.get("summary") or r.get("summary_tr") or "")[:120],
                }
                for r in failed_runs[:4]
            ],
            "morning_briefing": briefing,
        }

    def _read_learning(self, **_kw: Any) -> dict[str, Any]:
        store = self._learning
        if store is None:
            return {"available": False, "note_tr": "Öğrenme merkezi deposu bu bağlama bağlı değil."}
        counts = store.summary_counts() if callable(getattr(store, "summary_counts", None)) else {}
        impact = store.compute_measurable_impact() if callable(getattr(store, "compute_measurable_impact", None)) else {}
        return {
            "available": True,
            "counts": {
                "episodes": int(counts.get("episodes") or 0),
                "lessons_active": int(counts.get("lessons_active") or 0),
                "lessons_candidate": int(counts.get("lessons_candidate") or 0),
                "lessons_quarantined": int(counts.get("lessons_quarantined") or 0),
                "skills_active": int(counts.get("skills_active") or 0),
                "proposals_awaiting": int(counts.get("proposals_awaiting") or 0),
                "research_runs": int(counts.get("research_runs") or 0),
            },
            "ab_summary": {
                "sufficient_data": bool(impact.get("sufficient_data", False)),
                "message_tr": str(impact.get("message_tr") or "Yeterli karşılaştırma verisi henüz oluşmadı"),
                "groups_count": len(impact.get("comparisons") or []),
                "duration_saved_pct": impact.get("duration_saved_pct"),
                "token_saved_pct": impact.get("token_saved_pct"),
                "tool_calls_saved": impact.get("tool_calls_saved"),
                "success_rate_delta_pp": impact.get("success_rate_delta_pp"),
            },
        }

    def read_domain(
        self,
        domain: str,
        *,
        selected_card_id: str = "",
        selected_issue_key: str = "",
    ) -> dict[str, Any]:
        """Fault-tolerant, sanitized read of a single structured domain."""
        dom = str(domain or "").strip().casefold()
        if dom not in DOMAINS:
            return {"available": False, "error": f"Geçersiz alan: {dom}"}

        with self._lock:
            custom = self._custom_providers.get(dom)
        try:
            if custom is not None:
                try:
                    raw = custom(selected_card_id=selected_card_id, selected_issue_key=selected_issue_key)
                except TypeError:
                    raw = custom()
            else:
                reader = {
                    "security": self._read_security,
                    "health": self._read_health,
                    "hardware": self._read_hardware,
                    "software": self._read_software,
                    "automation": self._read_automation,
                    "learning": self._read_learning,
                    "settings": lambda **_: {"available": True, "morning_briefing": self._read_briefing_status()},
                }.get(dom)
                raw = (reader(selected_card_id=selected_card_id, selected_issue_key=selected_issue_key)
                       if reader is not None else {"available": False})
        except Exception as exc:
            raw = {
                "available": False,
                "error": f"{dom} verisi okunamadı: {type(exc).__name__}: {str(exc)[:140]}",
            }
        if not isinstance(raw, dict):
            raw = {"available": False, "error": "Geçersiz sağlayıcı çıktısı."}
        return sanitize_context_value(raw)

    # ---- Turn context builder ----

    def build_turn_context(
        self,
        user_query: str,
        *,
        explicit_focus: dict[str, Any] | None = None,
        max_chars: int = 2400,
    ) -> dict[str, Any]:
        """Build compact, sanitized, provider-agnostic per-turn context ONLY when relevant.

        Returns 0 characters (`developer_context=""`, `char_count=0`, `included=False`) on
        ordinary general chat to protect quota and token budget.
        """
        ui_state = self.get_ui_state()
        eff_page = str((explicit_focus or {}).get("page") or (explicit_focus or {}).get("active_page") or ui_state["active_page"])
        eff_tab = str((explicit_focus or {}).get("tab") or (explicit_focus or {}).get("active_tab") or ui_state["active_tab"])
        eff_card = str((explicit_focus or {}).get("card_id") or (explicit_focus or {}).get("selected_card_id") or ui_state["selected_card_id"])
        eff_issue = str((explicit_focus or {}).get("issue_key") or (explicit_focus or {}).get("selected_issue_key") or ui_state["selected_issue_key"])

        domains = self.select_relevant_domains(user_query, explicit_focus=explicit_focus)
        effective_ui = sanitize_context_value({
            "active_page": eff_page,
            "active_tab": eff_tab,
            "selected_card_id": eff_card,
            "selected_issue_key": eff_issue,
            "profile_id": self._profile_id,
            "is_isolated": self._is_isolated,
            "profile_scope": self.profile_scope,
        })

        if not domains:
            return {
                "included": False,
                "domains": [],
                "developer_context": "",
                "char_count": 0,
                "profile_id": self._profile_id,
                "is_isolated": self._is_isolated,
                "profile_scope": self.profile_scope,
                "ui_state": effective_ui,
                "data": {},
                "cache_stale": False,
                "cache_mismatch_warning_tr": "",
            }

        data: dict[str, Any] = {}
        any_stale = False
        warnings: list[str] = []
        for dom in domains:
            dom_data = self.read_domain(
                dom,
                selected_card_id=eff_card,
                selected_issue_key=eff_issue,
            )
            data[dom] = dom_data
            if dom_data.get("cache_stale"):
                any_stale = True
            warn = str(dom_data.get("cache_mismatch_warning_tr") or "").strip()
            if warn:
                warnings.append(warn)

        combined_warning = " ".join(dict.fromkeys(warnings))
        budget = max(320, int(max_chars or 2400))

        header_lines = [
            "[YAVER UYGULAMA BAĞLAMI — Doğrudan Yapılandırılmış Veri (Ekran Görüntüsü Gerekmez)]",
            (
                f"Profil: {self._profile_id} ({'izole_test_profili' if self._is_isolated else 'ana_profil'})"
                f" | Sayfa: {eff_page}"
                + (f"/{eff_tab}" if eff_tab else "")
                + (f" | Kart: {eff_card}" if eff_card else "")
                + (f" | Sorun: {eff_issue}" if eff_issue else "")
            ),
        ]
        if combined_warning:
            header_lines.append(f"UYARI (Önbellek/Sistem Farkı): {combined_warning}")

        footer = (
            "Kural: Bu veriler Yaver'in kendi alt sistemlerinden doğrudan okundu; bunları okumak için ekran görüntüsü alma. "
            "Önbellek bayatsa güncel sistem verisiyle farkı açıkça belirt; doğrulanamayan paketleri güvenli ilan etme."
        )

        header_text = "\n".join(header_lines)
        overhead = len(header_text) + len(footer) + 4  # newlines
        json_budget = max(80, budget - overhead)

        serialized = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(serialized) > json_budget:
            # Progressively compact preview arrays before hard truncation
            slim = _compact_domain_payload(data)
            serialized = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
        if len(serialized) > json_budget:
            serialized = serialized[: max(1, json_budget - 1)] + "…"

        dev_text = f"{header_text}\n{serialized}\n{footer}"
        if len(dev_text) > budget:
            dev_text = dev_text[:budget]
        dev_text = sanitize_context_value(dev_text)

        return {
            "included": True,
            "domains": domains,
            "developer_context": dev_text,
            "char_count": len(dev_text),
            "profile_id": self._profile_id,
            "is_isolated": self._is_isolated,
            "profile_scope": self.profile_scope,
            "ui_state": effective_ui,
            "data": data,
            "cache_stale": any_stale,
            "cache_mismatch_warning_tr": combined_warning,
        }


def _compact_domain_payload(data: dict[str, Any]) -> dict[str, Any]:
    """Produce a smaller structured copy of domain data when nearing `max_chars`."""
    out: dict[str, Any] = {}
    for dom, val in data.items():
        if not isinstance(val, dict):
            out[dom] = val
            continue
        slim: dict[str, Any] = {}
        for k, v in val.items():
            if isinstance(v, list) and len(v) > 2:
                slim[k] = v[:2]
            elif isinstance(v, str) and len(v) > 120:
                slim[k] = v[:119] + "…"
            else:
                slim[k] = v
        out[dom] = slim
    return out
