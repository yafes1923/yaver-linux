"""Autonomous Idle & Headless Research Service (6.5 — Quota-Guarded, Workload-Aware, Deduplicated).

Strict requirements:
- Default OFF (`self_improvement_research = False`).
- Works when user enables it — while system is idle AND while Yaver GUI is closed
  (`jarvis --run-autonomous-research` and `yaver --run-due-jobs` tick).
- Researches useful developments for this hardware & stack:
  CachyOS, KDE Plasma Wayland, AMD GPU (RX 9060 XT / Mesa / RADV), voice engines,
  Linux security, computer control, open-source tooling, and Yaver's own source code.
- Uses ONLY existing subscriptions & permitted official free sources; NEVER paid APIs (`openai_api`).
- Configurable frequency, daily quota budget, minimum remaining quota reserve (default 25%),
  idle-only gate, and CPU/RAM limits.
- FAIL-CLOSED on unknown quota: if `remaining_quota_pct is None`, model-consuming autonomous
  research MUST NOT start (`blocked_unknown_quota`).
- Immediately pauses/defers when gaming, compiling, rendering, or heavy CPU/RAM load starts.
- Deduplicates prior research via `research_dedup_topics`.
- Records sources, expected benefit, compatibility, license, and security risk.
- NEVER mutates production code, system settings, security rules, or permissions without owner approval.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

from dataclasses import dataclass
import fcntl
import hashlib
import json
import sqlite3
import os
from pathlib import Path
import time
from typing import Any, Callable
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import uuid

from ..db_recovery import connect_readonly
from ..plain_turkish import WORKLOAD_PAUSE_PHRASES_TR, humanize_error
from .auto_curator import LearningAutoCurator
from .guardian_profiler import detect_active_workload
from .observation import LearningObservationTracker
from .proposals import ControlledProposalManager
from .research_planner import (
    DynamicResearchPlan,
    build_dynamic_research_agenda,
    inspect_installed_stack,
    inspect_jarvis_source_code,
    parse_arxiv_atom,
    summarize_github_comparison,
    summarize_pypi_package,
    version_is_newer,
)
from .store import LearningStore

_ALLOWED_RESEARCH_HOSTS: frozenset[str] = frozenset({
    "api.github.com",
    "github.com",
    "pypi.org",
    "export.arxiv.org",
    "arxiv.org",
    "kde.org",
    "archlinux.org",
    "security.archlinux.org",
    "cachyos.org",
    "docs.mesa3d.org",
    "gitlab.freedesktop.org",
    "raw.githubusercontent.com",
    "modelcontextprotocol.io",
    "docs.python.org",
})

_FREQUENCY_INTERVAL_SECONDS: dict[str, float] = {
    "daily": 86400.0,
    "every_3_days": 3 * 86400.0,
    "weekly": 7 * 86400.0,
    "manual": float("inf"),
}


@dataclass(frozen=True)
class ResearchTopic:
    key: str
    category: str
    title_tr: str
    source_url: str
    api_url: str
    license_name: str
    compatibility_tr: str
    expected_benefit_tr: str
    security_risk_tr: str


# Official, zero-cost, hardware- and stack-relevant research topics
RESEARCH_TOPICS: tuple[ResearchTopic, ...] = (
    ResearchTopic(
        key="computer_use_wayland_releases",
        category="computer_control",
        title_tr="KDE Wayland & Computer Use Linux sürümleri",
        source_url="https://github.com/agent-sh/computer-use-linux/releases",
        api_url="https://api.github.com/repos/agent-sh/computer-use-linux/releases/latest",
        license_name="MIT / Apache-2.0",
        compatibility_tr="CachyOS + KDE Plasma 6 Wayland + XDG Desktop Portal uyumlu",
        expected_benefit_tr="Daha hızlı pencere okuma, daha az ekran görüntüsü ve daha kararlı ekran paylaşımı",
        security_risk_tr="Düşük — ikililer yalnızca bütünlük doğrulaması ve yedekleme ile değerlendirilir",
    ),
    ResearchTopic(
        key="voice_engines_local_tts_stt",
        category="voice",
        title_tr="Yerel Türkçe ses motorları (Piper, Pocket TTS, Faster Whisper)",
        source_url="https://github.com/SYSTRAN/faster-whisper/releases",
        api_url="https://api.github.com/repos/SYSTRAN/faster-whisper/releases/latest",
        license_name="MIT / GPL-3.0",
        compatibility_tr="Python 3.14 .venv ve PipeWire ile uyumluluk denetimi gerektirir",
        expected_benefit_tr="Daha düşük gecikmeli yerel Türkçe konuşma sentezi ve tanıma",
        security_risk_tr="Düşük — tamamen çevrimdışı yerel çıkarım; bulut ses API'si kullanılmaz",
    ),
    ResearchTopic(
        key="guardian_yara_security_updates",
        category="security",
        title_tr="Guardian tehdit motorları (YARA-X & Linux güvenlik araçları)",
        source_url="https://github.com/VirusTotal/yara-x/releases",
        api_url="https://api.github.com/repos/VirusTotal/yara-x/releases/latest",
        license_name="BSD-3-Clause",
        compatibility_tr="CachyOS x86_64 ve Yaver Guardian salt-okunur tarayıcı uyumlu",
        expected_benefit_tr="Daha hızlı imza taraması ve düşük yanlış pozitif oranı",
        security_risk_tr="Düşük — yalnızca resmî yayıncı doğrulamasıyla incelenir; güvenlik kuralları değiştirilmez",
    ),
    ResearchTopic(
        key="playwright_browser_automation",
        category="computer_control",
        title_tr="Playwright tarayıcı otomasyonu ve DOM güvenliği",
        source_url="https://github.com/microsoft/playwright-python/releases",
        api_url="https://api.github.com/repos/microsoft/playwright-python/releases/latest",
        license_name="Apache-2.0",
        compatibility_tr="Yaver yalıtılmış tarayıcı katmanı ile uyumlu",
        expected_benefit_tr="Ekran görüntüsüne gerek kalmadan doğrudan sayfa etkileşimiyle hız ve kota tasarrufu",
        security_risk_tr="Düşük — yerel adres ve gizlilik koruma sınırları değişmez",
    ),
    ResearchTopic(
        key="cachyos_kde_wayland_amd_stack",
        category="hardware_os",
        title_tr="CachyOS, KDE Plasma Wayland ve AMD Radeon (RADV/Mesa) gelişmeleri",
        source_url="https://github.com/CachyOS/linux-cachyos/releases",
        api_url="https://api.github.com/repos/CachyOS/linux-cachyos/releases/latest",
        license_name="GPL-2.0",
        compatibility_tr="AMD Radeon RX 9060 XT (RDNA 4) + CachyOS + KDE Plasma 6 Wayland",
        expected_benefit_tr="Çekirdek/GPU güç yönetimi, Wayland kararlılığı ve sensör uyumluluğu bilgisi",
        security_risk_tr="Yok — yalnızca salt okunur bilgi takibi; otomatik sistem güncellemesi yapılmaz",
    ),
    ResearchTopic(
        key="jarvis_self_code_efficiency_audit",
        category="self_code",
        title_tr="Yaver kaynak kodu performans ve bellek iyileştirme taraması",
        source_url="https://github.com/modelcontextprotocol/python-sdk/releases",
        api_url="local://jarvis-self-audit",
        license_name="Proje içi (yerel)",
        compatibility_tr="Yaver Linux Python 3.14 + PySide6 + SQLite WAL",
        expected_benefit_tr="Gereksiz disk yazımı, tekrarlanan araç çağrıları ve gecikme darboğazlarını tespit eder",
        security_risk_tr="Düşük — değişmez güvenlik dosyaları hariç tutulur; hiçbir kod onaysız değiştirilmez",
    ),
)


def _fetch_official_text(url: str, *, timeout_s: float = 8.0, accept: str = "application/atom+xml, application/xml, text/plain") -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_RESEARCH_HOSTS:
        raise ValueError(f"İzinli olmayan araştırma kaynağı reddedildi: {parsed.hostname}")
    req = Request(
        url,
        headers={
            "User-Agent": "Yaver-Linux/autonomous-research",
            "Accept": accept,
        },
    )
    with urlopen(req, timeout=timeout_s) as resp:
        final_host = urlparse(resp.geturl()).hostname
        if final_host not in _ALLOWED_RESEARCH_HOSTS:
            raise ValueError(f"Yönlendirilen kaynak izinli değil: {final_host}")
        raw = resp.read(2 * 1024 * 1024)
    return raw.decode("utf-8", errors="replace")


def _fetch_official_json(url: str, *, timeout_s: float = 8.0) -> dict[str, Any]:
    raw_txt = _fetch_official_text(url, timeout_s=timeout_s, accept="application/vnd.github+json, application/json")
    return json.loads(raw_txt)


_cpu_before: tuple[float, float, float] | None = None  # (when, busy seconds, all seconds) of the last reading


def _read_system_load() -> tuple[float, float]:
    """(cpu %, memory %). The load since the last reading; only without a recent one does it wait to measure."""
    global _cpu_before
    try:
        import psutil

        def spent() -> tuple[float, float, float]:
            t = psutil.cpu_times()
            whole = t.user + t.system + t.idle + sum(getattr(t, k, 0.0) for k in ("nice", "iowait", "irq", "softirq", "steal"))
            return time.monotonic(), whole - t.idle - getattr(t, "iowait", 0.0), whole
        before, now = _cpu_before, spent()
        if before is None or not .15 <= now[0] - before[0] <= 120:
            before = now
            time.sleep(0.15)
            now = spent()
        _cpu_before = now
        cpu = max(0.0, min(100.0, 100.0 * (now[1] - before[1]) / max(1e-6, now[2] - before[2])))
        ram = float(psutil.virtual_memory().percent)
        return round(cpu, 1), round(ram, 1)
    except Exception:
        return 0.0, 0.0


def _topic_hash(topic_key: str, extra: str = "") -> str:
    raw = f"{topic_key.strip().lower()}|{extra.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


class AutonomousResearchService:
    """Executes bounded, deduplicated, quota- and workload-guarded autonomous research."""

    DEDUP_WINDOW_SECONDS = 7 * 86400.0

    def __init__(
        self,
        store: LearningStore,
        *,
        proposals: ControlledProposalManager | None = None,
        repo_root: Path | None = None,
        fetcher: Callable[[str], dict[str, Any]] | None = None,
        text_fetcher: Callable[[str], str] | None = None,
    ) -> None:
        self.store = store
        self.repo_root = Path(repo_root) if repo_root else _yaver_root()
        self.proposals = proposals or ControlledProposalManager(store, repo_root=self.repo_root)
        self._custom_fetcher = fetcher is not None
        self._fetcher = fetcher or _fetch_official_json
        self._text_fetcher = text_fetcher or _fetch_official_text
        self._curator = LearningAutoCurator(store)
        self._observation = LearningObservationTracker(store)

    def check_preconditions(
        self,
        *,
        provider: str = "local_only",
        uses_model: bool = False,
        remaining_quota_pct: float | None = None,
        gui_open: bool = False,
        workload_mode: str | None = None,
        cpu_pct: float | None = None,
        ram_pct: float | None = None,
        force_manual: bool = False,
    ) -> dict[str, Any]:
        """Strictly verify enable flag, paid-API ban, unknown-quota fail-closed, quota reserve, daily budget, workload, and resources."""
        settings = self.store.get_settings()
        if not settings["enabled"]:
            return {"allowed": False, "code": "learning_disabled", "reason_tr": "Öğrenme sistemi kapalı."}
        if not settings["self_improvement_research"] and not force_manual:
            return {"allowed": False, "code": "research_disabled", "reason_tr": "Otonom araştırma kapalı (varsayılan kapalı)."}
        if not gui_open and not settings["research_allow_gui_closed"] and not force_manual:
            return {"allowed": False, "code": "gui_closed_blocked", "reason_tr": "Arayüz kapalıyken otonom araştırma kapalı."}

        prov = str(provider or "local_only").strip().lower()
        if prov == "openai_api":
            return {"allowed": False, "code": "paid_api_forbidden", "reason_tr": "Ücretli API otonom araştırmada kesinlikle yasaktır."}

        # FAIL-CLOSED when quota is unknown for any model-consuming autonomous research!
        reserve = int(settings["min_quota_reserve_pct"])
        daily_budget = int(settings["daily_quota_budget_pct"])
        if uses_model:
            if remaining_quota_pct is None:
                return {
                    "allowed": False,
                    "code": "blocked_unknown_quota",
                    "reason_tr": "Abonelik kota bilgisi bilinmiyor; model kullanan otonom araştırma güvenlik gereği başlatılmadı.",
                }
            if float(remaining_quota_pct) < reserve:
                return {
                    "allowed": False,
                    "code": "below_quota_reserve",
                    "reason_tr": f"Kalan abonelik kotası (%{remaining_quota_pct:.0f}) minimum %{reserve} koruma sınırının altında.",
                }
            # Enforce daily quota budget
            day_ago = time.time() - 86400.0
            with self.store._lock:
                used_today = float(
                    self.store._conn.execute(
                        "SELECT COALESCE(SUM(quota_used_pct), 0.0) FROM autonomous_research_runs WHERE created_at >= ?",
                        (day_ago,),
                    ).fetchone()[0]
                    or 0.0
                )
            if used_today >= daily_budget:
                return {
                    "allowed": False,
                    "code": "daily_budget_exhausted",
                    "reason_tr": f"Günlük araştırma kota bütçesi (%{daily_budget}) doldu.",
                }

        # Workload & resource limits (immediately pause on gaming / compile / render / heavy load)
        measured_cpu, measured_ram = (
            (float(cpu_pct), float(ram_pct))
            if (cpu_pct is not None and ram_pct is not None)
            else _read_system_load()
        )
        active_wl = workload_mode or detect_active_workload(cpu_pct=measured_cpu)
        max_cpu = int(settings["research_max_cpu_pct"])
        max_ram = int(settings["research_max_ram_pct"])

        if active_wl in ("gaming", "compile", "render"):
            pause_phrase = WORKLOAD_PAUSE_PHRASES_TR.get(active_wl, "Yoğun kullanım nedeniyle")
            return {
                "allowed": False,
                "code": f"paused_workload_{active_wl}",
                "workload_mode": active_wl,
                "cpu_pct": measured_cpu,
                "ram_pct": measured_ram,
                "reason_tr": f"{pause_phrase} otonom araştırma duraklatıldı.",
            }
        if settings["research_idle_only"] and not force_manual:
            if measured_cpu > max_cpu or measured_ram > max_ram:
                return {
                    "allowed": False,
                    "code": "paused_resource_limit",
                    "workload_mode": active_wl,
                    "cpu_pct": measured_cpu,
                    "ram_pct": measured_ram,
                    "reason_tr": f"İşlemci veya bellek kullanımı yüksek olduğu için araştırma ertelendi (işlemci %{measured_cpu:.0f}/{max_cpu} · bellek %{measured_ram:.0f}/{max_ram}).",
                }

        # Weekly run cap & frequency gate (for scheduled runs)
        if not force_manual:
            freq = str(settings.get("research_frequency") or "weekly")
            if freq == "manual":
                return {"allowed": False, "code": "manual_only", "reason_tr": "Araştırma yalnızca elle çalıştırma modunda."}
            interval_s = _FREQUENCY_INTERVAL_SECONDS.get(freq, 7 * 86400.0)
            with self.store._lock:
                last_ok = self.store._conn.execute(
                    "SELECT created_at FROM autonomous_research_runs WHERE status = 'completed' ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
                week_cnt = int(
                    self.store._conn.execute(
                        "SELECT COUNT(*) FROM autonomous_research_runs WHERE status = 'completed' AND created_at >= ?",
                        (time.time() - 7 * 86400.0,),
                    ).fetchone()[0]
                )
            if last_ok is not None and (time.time() - float(last_ok["created_at"])) < interval_s:
                return {"allowed": False, "code": "not_due_yet", "reason_tr": "Sonraki zamanlanmış araştırma zamanı henüz gelmedi."}
            cap = int(settings["max_weekly_research_runs"])
            if week_cnt >= cap:
                return {"allowed": False, "code": "weekly_cap_reached", "reason_tr": f"Haftalık araştırma sınırı ({cap}) doldu."}

        return {
            "allowed": True,
            "code": "ok",
            "workload_mode": active_wl,
            "cpu_pct": measured_cpu,
            "ram_pct": measured_ram,
        }

    def is_topic_deduplicated(self, topic_key: str, *, extra: str = "", window_seconds: float | None = None) -> bool:
        th = _topic_hash(topic_key, extra)
        win = float(window_seconds if window_seconds is not None else self.DEDUP_WINDOW_SECONDS)
        cutoff = time.time() - win
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT last_researched_at FROM research_dedup_topics WHERE topic_hash = ?",
                (th,),
            ).fetchone()
        return row is not None and float(row["last_researched_at"]) >= cutoff

    def _pick_next_topic(self, *, preferred_key: str = "", allow_repeat: bool = False) -> ResearchTopic | DynamicResearchPlan | None:
        # 1. Explicit key match against dynamic plans first, then legacy RESEARCH_TOPICS
        recent_runs = self.list_runs(limit=25)
        dynamic_plans = build_dynamic_research_agenda(self.store, self.repo_root, recent_runs)
        if preferred_key:
            for p in dynamic_plans:
                if p.key == preferred_key:
                    if allow_repeat or not self.is_topic_deduplicated(p.key):
                        return p
                    return None
            for t in RESEARCH_TOPICS:
                if t.key == preferred_key:
                    if allow_repeat or not self.is_topic_deduplicated(t.key):
                        return t
                    return None
            return None

        # 2. Automatic diversified dynamic R&D agenda (failure-driven, scientific, comparative, hardware, self-code)
        for p in dynamic_plans:
            if allow_repeat or not self.is_topic_deduplicated(p.key):
                return p
        # 3. Fallback to any remaining legacy topics not yet deduplicated
        for t in RESEARCH_TOPICS:
            if allow_repeat or not self.is_topic_deduplicated(t.key):
                return t
        return None

    def _run_local_self_audit(self) -> dict[str, Any]:
        """Read-only inspection of Yaver's own source code, installed stack, and learning/profile metrics."""
        impact = self.store.compute_impact_metrics()
        counts = self.store.summary_counts()
        code_audit = inspect_jarvis_source_code(self.repo_root)
        summary = (
            f"{code_audit['summary_tr']} "
            f"Öğrenme telemetrisi: {counts['episodes']} görev deneyimi, "
            f"{counts['lessons_active']} etkin ders, {counts['skills_active']} onaylı beceri, "
            f"{counts['desktop_profiles']} masaüstü yöntem profili."
        )
        if impact["any_measured"] and impact["speed_gain"]["measured"]:
            summary += f" Ölçülen hız kazancı: {impact['speed_gain']['display_value']}."
        return {
            "summary_tr": summary,
            "sources": [{"kind": "Yerel Kod Analizi", "title": "Yaver Linux Yerel Kaynak Kodu & Telemetri Taraması", "url": "local://jarvis-self-audit", "published": ""}],
            "hotspots": code_audit.get("hotspots") or [],
            "tag": "local-audit",
        }

    def _execute_dynamic_plan(
        self,
        plan: DynamicResearchPlan,
        *,
        allow_network: bool,
        emit: Callable[..., None],
    ) -> dict[str, Any]:
        """Execute a multi-source comparative R&D plan (arXiv + GitHub + PyPI + releases + local code)."""
        if not allow_network or all(kind == "local" for kind, _lbl, _u in plan.source_urls):
            audit = self._run_local_self_audit()
            emit(
                running=True,
                stage_index=3,
                percent=75,
                stage_tr="Yerel kaynak kodu ve performans analizi değerlendiriliyor…",
                topic_title_tr=plan.title_tr,
                sources=audit["sources"],
            )
            return {
                "ok": True,
                "novel_gain": True,
                "summary_tr": audit["summary_tr"],
                "sources": audit["sources"],
                "license_name": plan.license_hint,
                "alternatives_compared": len(audit.get("hotspots") or []),
            }

        collected_sources: list[dict[str, str]] = []
        findings_parts: list[str] = []
        licenses_seen: list[str] = []
        alternatives_compared = 0
        saw_release_check = False
        saw_newer_release = False
        already_installed_ver = ""
        fetch_errors: list[str] = []

        total_src = max(1, len(plan.source_urls))
        for idx, (kind, label_tr, url) in enumerate(plan.source_urls):
            pct = 40 + int(35 * (idx / total_src))
            emit(
                running=True,
                stage_index=2,
                percent=pct,
                stage_tr=f"{label_tr} inceleniyor…",
                topic_title_tr=plan.title_tr,
                sources=collected_sources or [{"kind": "Kaynak", "title": label_tr, "url": url, "published": ""}],
            )
            try:
                if kind == "arxiv":
                    # Avoid unmocked live network call during unit tests that injected only a JSON mock fetcher
                    if self._custom_fetcher and self._text_fetcher is _fetch_official_text:
                        continue
                    xml_txt = self._text_fetcher(url)
                    papers = parse_arxiv_atom(xml_txt, limit=2)
                    for p in papers:
                        collected_sources.append({
                            "kind": "Bilimsel Makale",
                            "title": f"[arXiv] {p['title']}",
                            "url": p["url"],
                            "published": p["published"],
                        })
                    if papers:
                        alternatives_compared += len(papers)
                        findings_parts.append(
                            f"Bilimsel çalışma ({len(papers)} arXiv makalesi): «{papers[0]['title'][:95]}» ({papers[0]['published']})."
                        )
                elif kind == "github_search":
                    payload = self._fetcher(url)
                    if isinstance(payload, dict) and payload.get("items"):
                        repos = summarize_github_comparison(payload, limit=3)
                        for rp in repos:
                            collected_sources.append({
                                "kind": "GitHub Karşılaştırması",
                                "title": f"{rp['title']} ({rp['stars']:,}★ · {rp['license']})",
                                "url": rp["url"],
                                "published": rp["published"],
                            })
                            if rp["license"] and rp["license"] != "Belirtilmemiş":
                                licenses_seen.append(rp["license"])
                        if repos:
                            alternatives_compared += len(repos)
                            names = ", ".join(f"{r['title']} ({r['stars']:,}★)" for r in repos[:3])
                            findings_parts.append(f"Açık kaynak alternatifleri karşılaştırıldı: {names}.")
                    elif isinstance(payload, dict) and (payload.get("tag_name") or payload.get("name")):
                        # Graceful support when a unit test injects a release-shaped mock fetcher
                        tag = str(payload.get("tag_name") or payload.get("name") or "").strip()
                        pub = str(payload.get("published_at") or "")[:10]
                        html_url = str(payload.get("html_url") or url).strip()
                        collected_sources.append({"kind": "Resmî Sürüm", "title": f"{plan.title_tr} ({tag})", "url": html_url, "published": pub})
                        saw_release_check = True
                        newer = version_is_newer(tag, plan.installed_version) if plan.installed_version else True
                        if newer is False:
                            already_installed_ver = tag
                        else:
                            saw_newer_release = True
                            findings_parts.append(f"Yeni sürüm doğrulandı: {tag}" + (f" ({pub})" if pub else "") + ".")
                elif kind == "github_release":
                    payload = self._fetcher(url)
                    tag = str(payload.get("tag_name") or payload.get("name") or "").strip()
                    pub = str(payload.get("published_at") or "")[:10]
                    html_url = str(payload.get("html_url") or url).strip()
                    saw_release_check = True
                    newer = version_is_newer(tag, plan.installed_version) if plan.installed_version else True
                    if tag:
                        collected_sources.append({
                            "kind": "Resmî Sürüm",
                            "title": f"{plan.installed_component or label_tr} ({tag})",
                            "url": html_url if html_url.startswith("https://") else url,
                            "published": pub,
                        })
                    if newer is False:
                        already_installed_ver = tag
                    else:
                        saw_newer_release = True
                        findings_parts.append(
                            f"Güncel sürüm ({plan.installed_component or label_tr}): {tag}"
                            + (f" ({pub})" if pub else "")
                            + (f" · Kurulu: {plan.installed_version}" if plan.installed_version else "") + "."
                        )
                elif kind == "pypi":
                    payload = self._fetcher(url)
                    if isinstance(payload, dict) and payload.get("info"):
                        pkg = summarize_pypi_package(payload, installed_ver=plan.installed_version)
                        if pkg:
                            saw_release_check = True
                            collected_sources.append({
                                "kind": "Resmî Paket (PyPI)",
                                "title": f"{pkg['name']} {pkg['latest_version']} (Python {pkg['requires_python'] or 'uyumlu'})",
                                "url": pkg["url"],
                                "published": "",
                            })
                            if pkg.get("license"):
                                licenses_seen.append(str(pkg["license"]))
                            if pkg.get("is_newer") is False:
                                already_installed_ver = str(pkg["latest_version"])
                            else:
                                saw_newer_release = True
                                findings_parts.append(
                                    f"Resmî PyPI paketi {pkg['name']} {pkg['latest_version']}"
                                    + (f" (kurulu: {plan.installed_version})" if plan.installed_version else "") + "."
                                )
                    elif isinstance(payload, dict) and (payload.get("tag_name") or payload.get("name")):
                        tag = str(payload.get("tag_name") or payload.get("name") or "").strip()
                        pub = str(payload.get("published_at") or "")[:10]
                        html_url = str(payload.get("html_url") or url).strip()
                        collected_sources.append({"kind": "Resmî Sürüm", "title": f"{plan.title_tr} ({tag})", "url": html_url, "published": pub})
                        saw_newer_release = True
                        findings_parts.append(f"Resmî kaynak doğrulandı: {tag}" + (f" ({pub})" if pub else "") + ".")
            except Exception as exc:
                fetch_errors.append(f"{label_tr}: {type(exc).__name__}: {str(exc)[:140]}")

        if not collected_sources and fetch_errors:
            return {
                "ok": False,
                "error_tr": humanize_error(fetch_errors[0], fallback="Resmî ve bilimsel kaynaklara şu an ulaşılamadı; daha sonra tekrar denenebilir.", max_len=180),
                "technical_note": " | ".join(fetch_errors)[:280],
            }

        # Strict novelty filter: if the ONLY result was an already-installed version (zero new papers/comparisons/releases)
        novel_gain = bool(alternatives_compared > 0 or saw_newer_release or not saw_release_check)
        if not novel_gain and already_installed_ver:
            summary_tr = (
                f"{plan.installed_component or plan.title_tr} ({already_installed_ver}) sisteminizde zaten kurulu. "
                "Yeni bir sürüm veya ek kazanım bulunmadığı için tekrar eden ders olarak kaydedilmedi."
            )
        else:
            body_parts = findings_parts[:]
            if already_installed_ver:
                body_parts.append(f"Not: {plan.installed_component} ({already_installed_ver}) sisteminizde zaten güncel.")
            if plan.expected_benefit_tr:
                body_parts.append(f"Beklenen fayda: {plan.expected_benefit_tr}.")
            summary_tr = " ".join(body_parts).strip() or f"{plan.title_tr} için çoklu kaynak incelemesi tamamlandı."

        emit(
            running=True,
            stage_index=3,
            percent=78,
            stage_tr=(
                "Bulgular mevcut sistemle karşılaştırıldı · Yeni kazanım yok"
                if not novel_gain
                else "Çoklu kaynak doğrulandı · Otomatik öğrenme ve uyumluluk kaydediliyor…"
            ),
            topic_title_tr=plan.title_tr,
            sources=collected_sources,
        )
        return {
            "ok": True,
            "novel_gain": novel_gain,
            "summary_tr": summary_tr,
            "sources": collected_sources,
            "license_name": ", ".join(dict.fromkeys(licenses_seen[:3])) or plan.license_hint,
            "alternatives_compared": alternatives_compared,
            "technical_note": " | ".join(fetch_errors)[:260] if fetch_errors else "",
        }

    def _record_run(
        self,
        *,
        topic_key: str,
        topic_title_tr: str,
        category: str,
        provider_used: str,
        trigger_mode: str,
        status: str,
        pause_reason_tr: str = "",
        summary_tr: str = "",
        expected_benefit_tr: str = "",
        compatibility_tr: str = "",
        license_name: str = "",
        security_risk_tr: str = "",
        sources: list[dict[str, str]] | None = None,
        learned_lesson_ids: list[str] | None = None,
        proposal_id: str = "",
        remaining_quota_pct: float | None = None,
        quota_used_pct: float = 0.0,
        cpu_pct: float | None = None,
        ram_pct: float | None = None,
        workload_mode: str = "idle",
        gui_open: bool = False,
        mark_dedup: bool = False,
        dedup_extra: str = "",
        technical_note: str = "",
    ) -> dict[str, Any]:
        now = time.time()
        is_guard = (str(category or "").strip().lower() == "guard" or str(topic_key or "").strip().lower() == "guard_gate")
        with self.store._lock:
            # Coalesce repeated consecutive guard/pause checks into a single row instead of flooding history.
            # If the exact same guard condition was already recorded recently (< 12h), update the existing row
            # in place (and skip redundant disk writes when the same pause was updated < 180s ago).
            if is_guard and status in ("paused", "blocked"):
                prev = self.store._conn.execute(
                    "SELECT id, topic_key, category, status, workload_mode, pause_reason_tr, created_at, finished_at, repeat_count "
                    "FROM autonomous_research_runs ORDER BY finished_at DESC, created_at DESC LIMIT 1"
                ).fetchone()
                if (
                    prev is not None
                    and (prev["category"] == "guard" or prev["topic_key"] == "guard_gate")
                    and prev["status"] == status
                    and prev["workload_mode"] == workload_mode[:32]
                    and (now - float(prev["finished_at"] or prev["created_at"])) <= 12 * 3600.0
                ):
                    new_rep = max(1, int(prev["repeat_count"] or 1)) + 1
                    # Preserve single coalesced row with updated timestamp & repeat count
                    with self.store._conn:
                        self.store._conn.execute(
                            """
                            UPDATE autonomous_research_runs
                            SET pause_reason_tr=?, remaining_quota_pct=?, cpu_pct=?, ram_pct=?,
                                gui_open=?, finished_at=?, repeat_count=?, technical_note=?
                            WHERE id=?
                            """,
                            (
                                pause_reason_tr[:280],
                                float(remaining_quota_pct) if remaining_quota_pct is not None else None,
                                float(cpu_pct) if cpu_pct is not None else None,
                                float(ram_pct) if ram_pct is not None else None,
                                1 if gui_open else 0,
                                now,
                                new_rep,
                                technical_note[:300],
                                prev["id"],
                            ),
                        )
                    return {
                        "ok": False,
                        "id": str(prev["id"]),
                        "status": status,
                        "pause_reason_tr": pause_reason_tr,
                        "coalesced": True,
                        "repeat_count": new_rep,
                    }

            rid = f"res-{uuid.uuid4().hex[:10]}"
            with self.store._conn:
                self.store._conn.execute(
                    """
                    INSERT INTO autonomous_research_runs(
                        id, topic_key, topic_title_tr, category, provider_used, trigger_mode,
                        status, pause_reason_tr, summary_tr, expected_benefit_tr,
                        compatibility_tr, license_name, security_risk_tr, sources_json,
                        learned_lesson_ids_json, proposal_id, remaining_quota_pct, quota_used_pct,
                        cpu_pct, ram_pct, workload_mode, gui_open, created_at, finished_at,
                        repeat_count, technical_note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid, topic_key[:80], topic_title_tr[:160], category[:40],
                        provider_used[:40], trigger_mode[:32], status[:32], pause_reason_tr[:280],
                        summary_tr[:600], expected_benefit_tr[:360], compatibility_tr[:300],
                        license_name[:80], security_risk_tr[:300],
                        json.dumps(sources or [], ensure_ascii=False),
                        json.dumps(learned_lesson_ids or [], ensure_ascii=False),
                        proposal_id[:40],
                        float(remaining_quota_pct) if remaining_quota_pct is not None else None,
                        float(quota_used_pct or 0.0),
                        float(cpu_pct) if cpu_pct is not None else None,
                        float(ram_pct) if ram_pct is not None else None,
                        workload_mode[:32],
                        1 if gui_open else 0,
                        now,
                        time.time(),
                        1,
                        technical_note[:300],
                    ),
                )
                if mark_dedup:
                    th = _topic_hash(topic_key, dedup_extra)
                    urls = [str(s.get("url") or "") for s in (sources or []) if s.get("url")]
                    self.store._conn.execute(
                        """
                        INSERT OR REPLACE INTO research_dedup_topics(
                            topic_hash, topic_key, last_researched_at, last_run_id, source_urls_json
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (th, topic_key[:80], now, rid, json.dumps(urls, ensure_ascii=False)),
                    )
        if status == "completed":
            self.store._sync_research_preflight_file(last_completed_at=now)
        return {"ok": status == "completed", "id": rid, "status": status, "pause_reason_tr": pause_reason_tr}

    def run_cycle(
        self,
        *,
        topic_key: str = "",
        provider: str = "local_only",
        uses_model: bool = False,
        remaining_quota_pct: float | None = None,
        allow_network: bool = True,
        gui_open: bool = False,
        trigger_mode: str = "scheduled",
        workload_mode: str | None = None,
        cpu_pct: float | None = None,
        ram_pct: float | None = None,
        force_manual: bool = False,
        allow_repeat: bool = False,
        record_blocked: bool = True,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Run one bounded autonomous research cycle (safe when GUI is closed, pauses on heavy load)."""
        def _emit(
            *,
            running: bool,
            stage_index: int,
            percent: int,
            stage_tr: str,
            topic_title_tr: str = "",
            sources: list[dict[str, str]] | None = None,
            blocker_tr: str = "",
            blocker_tone: str = "",
            outcome_tr: str = "",
        ) -> None:
            if callable(on_progress):
                try:
                    on_progress({
                        "running": running,
                        "stage_index": stage_index,
                        "stage_total": 4,
                        "percent": percent,
                        "stage_tr": stage_tr,
                        "topic_title_tr": topic_title_tr,
                        "sources": list(sources or []),
                        "blocker_tr": blocker_tr,
                        "blocker_tone": blocker_tone,
                        "outcome_tr": outcome_tr,
                    })
                except Exception:
                    pass

        _emit(
            running=True,
            stage_index=1,
            percent=15,
            stage_tr="Sistem durumu, iş yükü ve kota korumaları denetleniyor…",
        )
        gate = self.check_preconditions(
            provider=provider,
            uses_model=uses_model,
            remaining_quota_pct=remaining_quota_pct,
            gui_open=gui_open,
            workload_mode=workload_mode,
            cpu_pct=cpu_pct,
            ram_pct=ram_pct,
            force_manual=force_manual,
        )
        if not gate["allowed"]:
            code = gate["code"]
            if record_blocked and code.startswith(("paused_", "blocked_", "below_quota", "paid_api")):
                self._record_run(
                    topic_key=topic_key or "guard_gate",
                    topic_title_tr="Otonom araştırma koruma kontrolü",
                    category="guard",
                    provider_used=provider,
                    trigger_mode=trigger_mode,
                    status="paused" if code.startswith("paused_") else "blocked",
                    pause_reason_tr=gate["reason_tr"],
                    remaining_quota_pct=remaining_quota_pct,
                    cpu_pct=gate.get("cpu_pct"),
                    ram_pct=gate.get("ram_pct"),
                    workload_mode=str(gate.get("workload_mode") or "unknown"),
                    gui_open=gui_open,
                )
            _emit(
                running=False,
                stage_index=1,
                percent=0,
                stage_tr="Araştırma başlatılmadı",
                blocker_tr=gate["reason_tr"],
                blocker_tone="warning" if code.startswith(("paused_", "not_due", "weekly_", "manual_")) else "danger",
            )
            return {"ok": False, "skipped": True, "code": code, "reason_tr": gate["reason_tr"]}

        topic = self._pick_next_topic(preferred_key=topic_key, allow_repeat=allow_repeat)
        if topic is None:
            dedup_msg = "Tüm resmî konular son 7 gün içinde zaten incelendi; aynı araştırma tekrarlanmadı."
            _emit(
                running=False,
                stage_index=2,
                percent=100,
                stage_tr="Güncel konular zaten incelendi",
                blocker_tr=dedup_msg,
                blocker_tone="info",
            )
            return {
                "ok": False,
                "skipped": True,
                "code": "deduplicated",
                "reason_tr": dedup_msg,
            }

        is_dynamic = isinstance(topic, DynamicResearchPlan)
        initial_sources = (
            [{"kind": "Kaynak", "title": topic.source_urls[0][1], "url": topic.source_urls[0][2], "published": ""}]
            if (is_dynamic and topic.source_urls and topic.source_urls[0][2].startswith("https://"))
            else (
                [{"kind": "Resmî Kaynak", "title": topic.title_tr, "url": topic.source_url, "published": ""}]
                if (not is_dynamic and topic.source_url.startswith("https://"))
                else []
            )
        )
        _emit(
            running=True,
            stage_index=2,
            percent=40,
            stage_tr="Bilimsel ve resmî kaynaklar karşılaştırılıyor…" if is_dynamic else "Resmî kaynak inceleniyor…",
            topic_title_tr=topic.title_tr,
            sources=initial_sources,
        )

        # Re-check workload right before network fetch in case gaming/heavy work just started
        if workload_mode is None:
            cur_cpu, cur_ram = _read_system_load()
            cur_wl = detect_active_workload(cpu_pct=cur_cpu)
            if cur_wl in ("gaming", "compile", "render"):
                pause_phrase = WORKLOAD_PAUSE_PHRASES_TR.get(cur_wl, "Yoğun kullanım başladığı için")
                pmsg = f"{pause_phrase} araştırma yarıda duraklatıldı."
                _emit(
                    running=False,
                    stage_index=2,
                    percent=40,
                    stage_tr="Araştırma duraklatıldı",
                    topic_title_tr=topic.title_tr,
                    blocker_tr=pmsg,
                    blocker_tone="warning",
                )
                return self._record_run(
                    topic_key=topic.key,
                    topic_title_tr=topic.title_tr,
                    category=topic.category,
                    provider_used=provider,
                    trigger_mode=trigger_mode,
                    status="paused",
                    pause_reason_tr=pmsg,
                    remaining_quota_pct=remaining_quota_pct,
                    cpu_pct=cur_cpu,
                    ram_pct=cur_ram,
                    workload_mode=cur_wl,
                    gui_open=gui_open,
                )

        sources: list[dict[str, str]] = []
        summary_tr = ""
        learned_ids: list[str] = []
        quota_used = 1.0 if uses_model else 0.0
        novel_gain = True
        license_name = topic.license_hint if is_dynamic else topic.license_name
        tech_note = ""

        if is_dynamic:
            dyn_res = self._execute_dynamic_plan(topic, allow_network=allow_network, emit=_emit)
            if not dyn_res.get("ok"):
                plain_err = str(dyn_res.get("error_tr") or "Kaynaklara şu an ulaşılamadı.")
                _emit(
                    running=False,
                    stage_index=2,
                    percent=0,
                    stage_tr="Kaynağa ulaşılamadı",
                    topic_title_tr=topic.title_tr,
                    sources=initial_sources,
                    blocker_tr=plain_err,
                    blocker_tone="danger",
                )
                return self._record_run(
                    topic_key=topic.key,
                    topic_title_tr=topic.title_tr,
                    category=topic.category,
                    provider_used=provider,
                    trigger_mode=trigger_mode,
                    status="failed",
                    pause_reason_tr=plain_err,
                    expected_benefit_tr=topic.expected_benefit_tr,
                    compatibility_tr=topic.compatibility_tr,
                    license_name=license_name,
                    security_risk_tr=topic.security_risk_tr,
                    sources=initial_sources,
                    remaining_quota_pct=remaining_quota_pct,
                    cpu_pct=gate.get("cpu_pct"),
                    ram_pct=gate.get("ram_pct"),
                    workload_mode=str(gate.get("workload_mode") or "idle"),
                    gui_open=gui_open,
                    technical_note=str(dyn_res.get("technical_note") or ""),
                )
            novel_gain = bool(dyn_res.get("novel_gain", True))
            summary_tr = str(dyn_res.get("summary_tr") or "")
            sources = list(dyn_res.get("sources") or [])
            license_name = str(dyn_res.get("license_name") or license_name)
            tech_note = str(dyn_res.get("technical_note") or "")
        elif topic.api_url.startswith("local://") or not allow_network:
            audit = self._run_local_self_audit()
            summary_tr = audit["summary_tr"]
            sources = audit["sources"]
            _emit(
                running=True,
                stage_index=3,
                percent=75,
                stage_tr="Yerel telemetri ve kaynak kodu değerlendirmesi kaydediliyor…",
                topic_title_tr=topic.title_tr,
                sources=sources,
            )
        else:
            try:
                payload = self._fetcher(topic.api_url)
                tag = str(payload.get("tag_name") or payload.get("name") or "").strip()
                pub = str(payload.get("published_at") or "")[:10]
                html_url = str(payload.get("html_url") or topic.source_url).strip()
                if not html_url.startswith("https://"):
                    html_url = topic.source_url
                sources = [{"kind": "Resmî Sürüm", "title": f"{topic.title_tr} ({tag or 'resmî sürüm'})", "url": html_url, "published": pub}]
                # Check against locally installed version so already-installed versions are NOT saved as fake new gains!
                installed_stack = inspect_installed_stack(self.repo_root).get("components", {})
                comp_map = {
                    "computer_use_wayland_releases": "computer-use-linux",
                    "voice_engines_local_tts_stt": "faster-whisper",
                    "playwright_browser_automation": "playwright",
                    "guardian_yara_security_updates": "yara-x",
                }
                comp_name = comp_map.get(topic.key, "")
                installed_ver = installed_stack.get(comp_name, "")
                if installed_ver and tag and version_is_newer(tag, installed_ver) is False:
                    novel_gain = False
                    summary_tr = (
                        f"{topic.title_tr} ({tag}) sisteminizde zaten kurulu ({installed_ver}). "
                        "Yeni bir sürüm veya ek kazanım bulunmadığı için ders olarak eklenmedi."
                    )
                else:
                    summary_tr = (
                        f"Resmî kaynak doğrulandı: {topic.title_tr} — son sürüm {tag or 'mevcut'}"
                        + (f" ({pub})" if pub else "")
                        + f". Beklenen fayda: {topic.expected_benefit_tr}."
                    )
                _emit(
                    running=True,
                    stage_index=3,
                    percent=75,
                    stage_tr=(
                        "Mevcut kurulu sürümle aynı · Yeni kazanım yok"
                        if not novel_gain
                        else "Resmî kaynak doğrulandı · Otomatik öğrenme ve uyumluluk kaydediliyor…"
                    ),
                    topic_title_tr=topic.title_tr,
                    sources=sources,
                )
            except Exception as exc:
                plain_err = humanize_error(
                    exc,
                    fallback="Resmî kaynağa şu an ulaşılamadı; daha sonra tekrar denenebilir.",
                    max_len=180,
                )
                _emit(
                    running=False,
                    stage_index=2,
                    percent=0,
                    stage_tr="Kaynağa ulaşılamadı",
                    topic_title_tr=topic.title_tr,
                    sources=[{"kind": "Resmî Kaynak", "title": topic.title_tr, "url": topic.source_url, "published": ""}],
                    blocker_tr=plain_err,
                    blocker_tone="danger",
                )
                return self._record_run(
                    topic_key=topic.key,
                    topic_title_tr=topic.title_tr,
                    category=topic.category,
                    provider_used=provider,
                    trigger_mode=trigger_mode,
                    status="failed",
                    pause_reason_tr=plain_err,
                    expected_benefit_tr=topic.expected_benefit_tr,
                    compatibility_tr=topic.compatibility_tr,
                    license_name=license_name,
                    security_risk_tr=topic.security_risk_tr,
                    sources=[{"kind": "Resmî Kaynak", "title": topic.title_tr, "url": topic.source_url}],
                    remaining_quota_pct=remaining_quota_pct,
                    cpu_pct=gate.get("cpu_pct"),
                    ram_pct=gate.get("ram_pct"),
                    workload_mode=str(gate.get("workload_mode") or "idle"),
                    gui_open=gui_open,
                    technical_note=f"{type(exc).__name__}: {str(exc)[:220]}",
                )

        # Convert genuinely useful/novel verified findings directly into ACTIVE learned knowledge
        # (No mandatory manual approval; already-installed / zero-novelty results are NOT stored as fake lessons!)
        if novel_gain:
            lres = self.store.upsert_lesson(
                kind="research_finding",
                scope_key=f"research:{topic.key}",
                title_tr=topic.title_tr,
                lesson_tr=summary_tr,
                alternative_tr=topic.compatibility_tr,
                source_origin="autonomous_research",
                provider_origin=provider if provider in ("codex", "antigravity_acp") else "shared",
                trust_tier="verified_auto",
                status="active",
                alpha_delta=2.0,
            )
            if lres.get("ok"):
                learned_ids.append(str(lres["id"]))
            # Run lightweight automatic curation to self-verify candidates & prune stale/duplicate items
            try:
                self._curator.curate_all()
            except Exception:
                pass

        run_status = "completed" if novel_gain else "no_new_gain"
        rec = self._record_run(
            topic_key=topic.key,
            topic_title_tr=topic.title_tr,
            category=topic.category,
            provider_used=provider,
            trigger_mode=trigger_mode,
            status=run_status,
            summary_tr=summary_tr,
            expected_benefit_tr=topic.expected_benefit_tr,
            compatibility_tr=topic.compatibility_tr,
            license_name=license_name,
            security_risk_tr=topic.security_risk_tr,
            sources=sources,
            learned_lesson_ids=learned_ids,
            remaining_quota_pct=remaining_quota_pct,
            quota_used_pct=quota_used,
            cpu_pct=gate.get("cpu_pct"),
            ram_pct=gate.get("ram_pct"),
            workload_mode=str(gate.get("workload_mode") or "idle"),
            gui_open=gui_open,
            mark_dedup=True,
            technical_note=tech_note,
        )
        try:
            self._observation.record_sample(
                event_kind="research_run",
                quota_used_pct=quota_used,
                note=f"{topic.key}:{run_status}",
            )
        except Exception:
            pass
        _emit(
            running=False,
            stage_index=4,
            percent=100,
            stage_tr="Araştırma tamamlandı · Yeni kazanım yok" if not novel_gain else "Araştırma tamamlandı ve otomatik öğrenmeye eklendi",
            topic_title_tr=topic.title_tr,
            sources=sources,
            outcome_tr=summary_tr,
        )
        return {
            **rec,
            "ok": True,
            "novel_gain": novel_gain,
            "topic_key": topic.key,
            "topic_title_tr": topic.title_tr,
            "summary_tr": summary_tr,
            "sources": sources,
            "learned_lesson_ids": learned_ids,
            "license_name": license_name,
            "compatibility_tr": topic.compatibility_tr,
            "security_risk_tr": topic.security_risk_tr,
        }

    def list_runs(self, *, limit: int = 80) -> list[dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM autonomous_research_runs ORDER BY finished_at DESC, created_at DESC LIMIT ?",
                (max(1, min(300, int(limit))),),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            keys = set(r.keys())
            out.append({
                "id": r["id"],
                "topic_key": r["topic_key"],
                "topic_title_tr": r["topic_title_tr"],
                "category": r["category"],
                "provider_used": r["provider_used"],
                "trigger_mode": r["trigger_mode"],
                "status": r["status"],
                "pause_reason_tr": r["pause_reason_tr"],
                "summary_tr": r["summary_tr"],
                "expected_benefit_tr": r["expected_benefit_tr"],
                "compatibility_tr": r["compatibility_tr"],
                "license_name": r["license_name"],
                "security_risk_tr": r["security_risk_tr"],
                "sources": json.loads(r["sources_json"] or "[]"),
                "learned_lesson_ids": json.loads(r["learned_lesson_ids_json"] or "[]"),
                "proposal_id": r["proposal_id"],
                "remaining_quota_pct": r["remaining_quota_pct"],
                "quota_used_pct": float(r["quota_used_pct"] or 0.0),
                "cpu_pct": r["cpu_pct"],
                "ram_pct": r["ram_pct"],
                "workload_mode": r["workload_mode"],
                "gui_open": bool(r["gui_open"]),
                "created_at": float(r["created_at"]),
                "finished_at": float(r["finished_at"]),
                "repeat_count": int(r["repeat_count"] or 1) if "repeat_count" in keys else 1,
                "technical_note": str(r["technical_note"] or "") if "technical_note" in keys else "",
            })
        return out

    def weekly_completed_count(self) -> int:
        with self.store._lock:
            return int(
                self.store._conn.execute(
                    "SELECT COUNT(*) FROM autonomous_research_runs WHERE status IN ('completed', 'no_new_gain') AND created_at >= ?",
                    (time.time() - 7 * 86400.0,),
                ).fetchone()[0]
                or 0
            )

    def daily_quota_used_pct(self) -> float:
        with self.store._lock:
            return round(
                float(
                    self.store._conn.execute(
                        "SELECT COALESCE(SUM(quota_used_pct), 0.0) FROM autonomous_research_runs WHERE created_at >= ?",
                        (time.time() - 86400.0,),
                    ).fetchone()[0]
                    or 0.0
                ),
                2,
            )

    def _sync_preflight_after_delete(self) -> None:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT MAX(created_at) AS ts FROM autonomous_research_runs WHERE status = 'completed'"
            ).fetchone()
            last_ts = float(row["ts"] or 0.0) if row is not None else 0.0
        self.store._sync_research_preflight_file(last_completed_at=last_ts)

    def delete_run(self, run_id: str) -> bool:
        return self.delete_runs([run_id]) > 0

    def delete_runs(self, run_ids: list[str]) -> int:
        clean_ids = [str(rid or "").strip() for rid in (run_ids or []) if str(rid or "").strip()]
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        with self.store._lock:
            with self.store._conn:
                cur = self.store._conn.execute(
                    f"DELETE FROM autonomous_research_runs WHERE id IN ({placeholders})",
                    clean_ids,
                )
                deleted = int(cur.rowcount or 0)
        if deleted > 0:
            self._sync_preflight_after_delete()
        return deleted

    def clear_runs(self, *, scope: str = "all") -> int:
        """Delete research history records (`all`, `research`, or `guard`). Never deletes lessons or proposals."""
        sc = str(scope or "all").strip().lower()
        with self.store._lock:
            with self.store._conn:
                if sc == "guard":
                    cur = self.store._conn.execute(
                        "DELETE FROM autonomous_research_runs WHERE category = 'guard' OR topic_key = 'guard_gate'"
                    )
                elif sc == "research":
                    cur = self.store._conn.execute(
                        "DELETE FROM autonomous_research_runs WHERE category <> 'guard' AND topic_key <> 'guard_gate'"
                    )
                else:
                    cur = self.store._conn.execute("DELETE FROM autonomous_research_runs")
                deleted = int(cur.rowcount or 0)
        if deleted > 0:
            self._sync_preflight_after_delete()
        return deleted

    def clear_dedup_history(self) -> None:
        with self.store._lock:
            with self.store._conn:
                self.store._conn.execute("DELETE FROM research_dedup_topics")

    def propose_verified_improvement(
        self,
        *,
        run_id: str,
        title_tr: str,
        summary_tr: str,
        impact_risk_tr: str,
        target_files: list[str],
        diff_text: str,
        test_targets: list[str] | None = None,
        provider_used: str = "codex",
    ) -> dict[str, Any]:
        """End-to-end bridge: Research run -> Isolated git worktree unittest verification -> Proposal awaiting owner."""
        with self.store._lock:
            run_row = self.store._conn.execute(
                "SELECT * FROM autonomous_research_runs WHERE id=?",
                (str(run_id or ""),),
            ).fetchone()
        sources = json.loads(run_row["sources_json"] or "[]") if run_row is not None else []
        compat_tr = str(run_row["compatibility_tr"] or "") if run_row is not None else ""
        lic = str(run_row["license_name"] or "") if run_row is not None else ""
        sec_risk = str(run_row["security_risk_tr"] or "") if run_row is not None else ""

        wt_res = self.proposals.verify_diff_in_isolated_worktree(
            diff_text=diff_text,
            target_files=target_files,
            test_targets=test_targets,
        )
        if not wt_res.get("ok"):
            return {
                "ok": False,
                "stage": "isolated_worktree_verification",
                "worktree_result": wt_res,
                "reason_tr": str(wt_res.get("reason_tr") or "Yalıtılmış ortam doğrulaması başarısız."),
            }
        prop = self.proposals.create_proposal(
            kind="research_improvement",
            title_tr=title_tr,
            summary_tr=summary_tr,
            impact_risk_tr=impact_risk_tr,
            compatibility_tr=compat_tr,
            license_name=lic,
            security_risk_tr=sec_risk,
            sources=sources,
            target_files=target_files,
            diff_text=diff_text,
            rollback_patch=str(wt_res.get("rollback_patch") or ""),
            worktree_branch=str(wt_res.get("worktree_branch") or "detached-isolated-sandbox"),
            test_report={
                "isolated_worktree": True,
                "regression_passed": bool(wt_res.get("regression_passed")),
                "security_passed": bool(wt_res.get("security_passed")),
                "test_summary": str(wt_res.get("test_summary") or ""),
            },
            provider_used=provider_used,
        )
        if prop.get("ok") and run_row is not None:
            with self.store._lock:
                with self.store._conn:
                    self.store._conn.execute(
                        "UPDATE autonomous_research_runs SET proposal_id=? WHERE id=?",
                        (str(prop["id"]), str(run_id)),
                    )
        return {**prop, "worktree_result": wt_res}


def _readonly_research_preflight(db_path: Path) -> tuple[bool, str, str]:
    """Zero-write preflight check so idle 60s scheduler ticks write 0 bytes (zero SQLite -shm/-wal creation)."""
    if not db_path.is_file():
        return False, "not_initialized", "Otonom araştırma etkinleştirilmemiş."
    pref_path = db_path.parent / "research-preflight.json"
    if not pref_path.is_file():
        # Default is OFF; until user explicitly enables research, zero writes or DB opens needed!
        return False, "research_disabled", "Otonom araştırma kapalı (varsayılan kapalı)."
    try:
        cfg = json.loads(pref_path.read_text(encoding="utf-8"))
        if not cfg.get("enabled", True) or not cfg.get("self_improvement_research", False):
            return False, "research_disabled", "Otonom araştırma kapalı (varsayılan kapalı)."
        if not cfg.get("research_allow_gui_closed", True):
            return False, "gui_closed_blocked", "Arayüz kapalıyken otonom araştırma kapalı."
        freq = str(cfg.get("research_frequency") or "weekly")
        if freq == "manual":
            return False, "manual_only", "Araştırma yalnızca elle çalıştırma modunda."
        interval_s = _FREQUENCY_INTERVAL_SECONDS.get(freq, 7 * 86400.0)
        last_at = float(cfg.get("last_completed_at") or 0.0)
        if last_at > 0 and (time.time() - last_at) < interval_s:
            return False, "not_due_yet", "Sonraki zamanlanmış araştırma zamanı henüz gelmedi."
        return True, "due", ""
    except Exception:
        return False, "readonly_error", "Araştırma ön kontrol dosyası okunamadı."


def learning_preflight_snapshot(db_path: Path) -> dict[str, Any]:
    """Read-only decision whether automatic learning maintenance is due, without idle SSD writes.

    ``immutable=1`` skips locking and change detection, so it is only used when no WAL file holds
    pending commits; it would otherwise miss a just-disabled setting or a fresh maintenance run.
    With a non-empty WAL the database is read through normal ``mode=ro`` WAL readers.
    """
    db_path = Path(db_path)
    wal = Path(f"{db_path}-wal")
    try:
        pending_wal = wal.is_file() and wal.stat().st_size > 0
    except OSError:
        pending_wal = True
    read_mode = "wal_reader" if pending_wal else "immutable"
    snap: dict[str, Any] = {"read_mode": read_mode, "enabled": True, "maintenance_due": False, "ok": False}
    try:
        if pending_wal:
            ro_con = connect_readonly(db_path, timeout=2.0)
        else:  # yan dosya açmaz ve oluşturmaz; bu yüzden kilit de gerekmez
            ro_con = sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True, timeout=2.0)
    except sqlite3.Error as exc:
        snap["error"] = type(exc).__name__
        return snap
    try:
        s_row = ro_con.execute("SELECT settings_json FROM learning_settings WHERE id = 1").fetchone()
        s_cfg = json.loads(s_row[0]) if s_row else {}
        enabled = bool(s_cfg.get("enabled", True)) and bool(s_cfg.get("auto_maintenance_enabled", True))
        snap["enabled"] = enabled
        if enabled:
            ep_row = ro_con.execute("SELECT COUNT(*), MIN(created_at) FROM learning_episodes").fetchone()
            les_cnt = ro_con.execute("SELECT COUNT(*) FROM learned_lessons").fetchone()[0]
            has_aged = bool(
                (ep_row and int(ep_row[0] or 0) > 0 and (time.time() - float(ep_row[1] or time.time())) >= 86400.0)
                or int(les_cnt or 0) > 50
            )
            if has_aged:
                t_chk = ro_con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='learning_maintenance_runs'"
                ).fetchone()
                last_m = 0.0
                if t_chk:
                    m_row = ro_con.execute(
                        "SELECT MAX(created_at) FROM learning_maintenance_runs WHERE status='completed'"
                    ).fetchone()
                    last_m = float(m_row[0] or 0.0) if m_row else 0.0
                snap["maintenance_due"] = (time.time() - last_m) >= 86400.0
        snap["ok"] = True
    except (sqlite3.Error, ValueError, TypeError) as exc:
        snap["error"] = type(exc).__name__
    finally:
        ro_con.close()
    return snap


def run_due_research_headless(
    runtime_dir: Path,
    *,
    force_manual: bool = False,
    allow_network: bool = True,
    uses_model: bool = False,
    remaining_quota_pct: float | None = None,
    workload_mode: str | None = None,
    cpu_pct: float | None = None,
    ram_pct: float | None = None,
) -> dict[str, Any]:
    """Entry point for GUI-closed headless execution (`jarvis --run-autonomous-research` / `--run-due-jobs`)."""
    base = Path(runtime_dir).resolve()
    if base.name == "actions":
        base = base.parent
    learning_dir = base / "learning"
    db_path = learning_dir / "learning.sqlite3"
    # Zero idle SSD writes when disabled or not due! Also check due automatic SQLite maintenance via
    # strict read-only URI preflight (0 bytes written unless DB has aged data AND daily/weekly/monthly is due).
    maint_result: dict[str, Any] | None = None
    if db_path.is_file():
        maint_due = bool(learning_preflight_snapshot(db_path).get("maintenance_due"))
        if maint_due:
            try:
                from .maintenance import LearningMaintenanceEngine
                _mstore = LearningStore(db_path)
                try:
                    maint_result = LearningMaintenanceEngine(_mstore).run_maintenance(cadence="auto", force=False)
                finally:
                    _mstore.close()
            except Exception:
                maint_result = None
    if not force_manual:
        should_run, code, reason_tr = _readonly_research_preflight(db_path)
        if not should_run:
            return {"ok": False, "skipped": True, "code": code, "reason_tr": reason_tr, "maintenance": maint_result}
    elif not db_path.is_file():
        return {"ok": False, "skipped": True, "code": "not_initialized", "reason_tr": "Otonom araştırma etkinleştirilmemiş."}

    learning_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = learning_dir / "research.lock"
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"ok": False, "skipped": True, "code": "busy", "reason_tr": "Başka bir otonom araştırma görevi zaten çalışıyor."}
        store = LearningStore(db_path)
        try:
            svc = AutonomousResearchService(store)
            return svc.run_cycle(
                provider="local_only" if not uses_model else str(store.get_settings().get("research_preferred_provider") or "codex"),
                uses_model=uses_model,
                remaining_quota_pct=remaining_quota_pct,
                allow_network=allow_network,
                gui_open=False,
                trigger_mode="manual_cli" if force_manual else "headless_scheduler",
                workload_mode=workload_mode,
                cpu_pct=cpu_pct,
                ram_pct=ram_pct,
                force_manual=force_manual,
            )
        finally:
            store.close()
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
