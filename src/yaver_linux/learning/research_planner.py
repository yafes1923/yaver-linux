"""Dynamic Autonomous R&D Planner & Multi-Source Comparative Evaluator (Phase 6 Final).

Moves autonomous research far beyond static release pings:
- Introspects Yaver's own source code, hardware, installed packages/components, failed/slow episodes,
  and desktop/Guardian bottlenecks to choose high-value, diversified research topics dynamically.
- Evaluates multiple authoritative free sources:
  * Scientific papers (`export.arxiv.org` Atom API)
  * GitHub repository & release comparisons (`api.github.com`)
  * Official Python package metadata (`pypi.org`)
  * Official Linux/KDE/Arch/Mesa/MCP documentation
- Filters out already-installed versions and redundant knowledge (`novel_gain = False`) so existing
  system state is NEVER recorded as a fake "new gain".
- Zero paid APIs, zero unnecessary LLM calls, strict HTTPS allowlist, immutable security files untouched.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from importlib import metadata as importlib_metadata
from pathlib import Path
import platform
import re
from typing import Any
from urllib.parse import quote_plus
import xml.etree.ElementTree as ET

from .store import LearningStore


_IMMUTABLE_CODE_MARKERS = (
    "security_policy.py",
    "permissions.py",
    "learning/guard.py",
    "ActionButton.qml",
)


@dataclass(frozen=True)
class DynamicResearchPlan:
    key: str
    category: str
    title_tr: str
    rationale_tr: str
    source_urls: tuple[tuple[str, str, str], ...]  # (kind: 'arxiv'|'github_search'|'github_release'|'pypi'|'local', label_tr, url)
    installed_component: str = ""
    installed_version: str = ""
    license_hint: str = "Açık kaynak (resmî kaynak doğrulaması)"
    compatibility_tr: str = "CachyOS + KDE Plasma 6 Wayland + Python 3.14"
    expected_benefit_tr: str = ""
    security_risk_tr: str = "Düşük — yalnızca salt okunur resmî/bilimsel kaynaklar incelenir; kod onaysız değişmez"
    priority: int = 50
    tags: tuple[str, ...] = field(default_factory=tuple)


def parse_semver_tuple(raw: str) -> tuple[int, ...]:
    """Extract numeric version tuple like 'v0.7.67' -> (0, 7, 67) for honest newer-than checks."""
    m = re.search(r"(\d+(?:\.\d+){1,3})", str(raw or ""))
    if not m:
        return ()
    return tuple(int(p) for p in m.group(1).split("."))


def version_is_newer(remote_ver: str, installed_ver: str) -> bool | None:
    """Return True if remote > installed, False if equal/older, None if either cannot be parsed."""
    r = parse_semver_tuple(remote_ver)
    i = parse_semver_tuple(installed_ver)
    if not r or not i:
        return None
    # Pad shorter tuple with zeros for clean comparison
    n = max(len(r), len(i))
    rp = r + (0,) * (n - len(r))
    ip = i + (0,) * (n - len(i))
    return rp > ip


def inspect_installed_stack(repo_root: Path) -> dict[str, Any]:
    """Read-only inspection of installed components, Python packages, kernel, desktop, and GPU."""
    installed: dict[str, str] = {}

    # 1. computer-use-linux installed version (from .tools/computer-use/current)
    cur_file = repo_root / ".tools" / "computer-use" / "current"
    if cur_file.is_file():
        try:
            ver_txt = cur_file.read_text(encoding="utf-8").strip()
            if ver_txt:
                installed["computer-use-linux"] = ver_txt
        except OSError:
            pass

    # 2. Installed Python packages in active venv
    for pkg in ("PySide6", "faster-whisper", "piper-tts", "playwright", "psutil", "yara-x", "mcp"):
        try:
            installed[pkg] = importlib_metadata.version(pkg)
        except Exception:
            pass

    # 3. Kernel & Desktop & GPU hardware
    kernel_rel = platform.release()
    gpu_hint = "AMD Radeon"
    drm = Path("/sys/class/drm")
    if drm.is_dir():
        for uev in sorted(drm.glob("card*/device/uevent"))[:4]:
            try:
                txt = uev.read_text(encoding="utf-8", errors="ignore")
                if "DRIVER=amdgpu" in txt:
                    gpu_hint = "AMD Radeon (amdgpu / RADV)"
                    break
                if "DRIVER=nvidia" in txt:
                    gpu_hint = "NVIDIA"
                    break
                if "DRIVER=i915" in txt or "DRIVER=xe" in txt:
                    gpu_hint = "Intel GPU"
                    break
            except OSError:
                continue

    return {
        "components": installed,
        "kernel": kernel_rel,
        "python": platform.python_version(),
        "gpu": gpu_hint,
        "os": "CachyOS / Arch Linux + KDE Plasma Wayland",
    }


def inspect_jarvis_source_code(repo_root: Path) -> dict[str, Any]:
    """Read-only static audit of Yaver's own source tree (strictly skipping immutable security files)."""
    src_dir = repo_root / "src" / "yaver_linux"
    if not src_dir.is_dir():
        return {"files_scanned": 0, "hotspots": [], "summary_tr": "Kaynak dizini bulunamadı."}

    hotspots: list[dict[str, Any]] = []
    files_scanned = 0
    total_lines = 0

    for py_file in sorted(src_dir.rglob("*.py")):
        rel = str(py_file.relative_to(repo_root)).replace("\\", "/")
        if any(marker in rel for marker in _IMMUTABLE_CODE_MARKERS):
            continue
        try:
            text = py_file.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        files_scanned += 1
        lines = text.splitlines()
        line_cnt = len(lines)
        total_lines += line_cnt

        if line_cnt >= 1400:
            hotspots.append({
                "kind": "large_module",
                "file": rel,
                "metric": f"{line_cnt} satır",
                "opportunity_tr": f"{py_file.name} modülü {line_cnt} satır; sorumlu alt modüllere bölünerek bakım ve test hızı artırılabilir.",
                "benefit_tr": "Daha kolay bakım, daha hızlı başlangıç ve daha izole hata ayıklama",
                "risk_tr": "Orta — yeniden düzenleme öncesi tam regresyon ve yalıtılmış test gerektirir",
            })
        sleep_hits = len(re.findall(r"\btime\.sleep\s*\(", text))
        if sleep_hits >= 3 and "ui" not in rel and "test" not in rel:
            hotspots.append({
                "kind": "blocking_sleep",
                "file": rel,
                "metric": f"{sleep_hits} adet time.sleep",
                "opportunity_tr": f"{py_file.name} içinde {sleep_hits} bekleme çağrısı var; olay tabanlı bekleme ile tepki süresi kısaltılabilir.",
                "benefit_tr": "Görev yanıt gecikmesinde düşüş ve daha az boşta bekleme",
                "risk_tr": "Düşük — davranış eşdeğerliği birim testlerle doğrulanabilir",
            })

    hotspots.sort(key=lambda h: (0 if h["kind"] == "blocking_sleep" else 1, h["file"]))
    top = hotspots[:4]
    if top:
        summary_tr = (
            f"Yaver kaynak kodunda {files_scanned} Python dosyası ({total_lines:,} satır) tarandı; "
            f"{len(hotspots)} iyileştirme noktası saptandı. Öne çıkan: {top[0]['opportunity_tr']}"
        )
    else:
        summary_tr = f"Yaver kaynak kodunda {files_scanned} Python dosyası tarandı; acil darboğaz saptanmadı."
    return {
        "files_scanned": files_scanned,
        "total_lines": total_lines,
        "hotspots": top,
        "summary_tr": summary_tr,
    }


def inspect_failure_and_perf_hotspots(store: LearningStore) -> list[dict[str, Any]]:
    """Identify recurring failures, high latency, or excessive screenshot usage from real telemetry."""
    hotspots: list[dict[str, Any]] = []
    episodes = store.list_episodes(limit=60)
    domain_fails: dict[str, int] = {}
    domain_slow: dict[str, list[int]] = {}
    domain_shots: dict[str, int] = {}

    for ep in episodes:
        tags = [str(t).lower() for t in (ep.get("domain_tags") or [])] or ["general"]
        dom = tags[0]
        if ep.get("outcome_class") in ("failed", "recovered_success"):
            domain_fails[dom] = domain_fails.get(dom, 0) + 1
        dur = int(ep.get("duration_ms") or 0)
        if dur >= 7500:
            domain_slow.setdefault(dom, []).append(dur)
        shots = int(ep.get("screenshots_count") or 0)
        if shots >= 2:
            domain_shots[dom] = domain_shots.get(dom, 0) + shots

    for dom, cnt in sorted(domain_fails.items(), key=lambda x: -x[1]):
        if cnt >= 1:
            hotspots.append({
                "domain": dom,
                "kind": "failures",
                "count": cnt,
                "reason_tr": f"Son görevlerde «{dom}» alanında {cnt} hata veya kurtarma kaydı görüldü.",
            })
    for dom, shots in sorted(domain_shots.items(), key=lambda x: -x[1]):
        hotspots.append({
            "domain": dom,
            "kind": "screenshots",
            "count": shots,
            "reason_tr": f"«{dom}» görevlerinde {shots} ekran görüntüsü harcandı; doğrudan erişilebilirlik/DOM yöntemleri araştırılmalı.",
        })
    for dom, durs in sorted(domain_slow.items(), key=lambda x: -len(x[1])):
        avg_s = round(sum(durs) / max(1, len(durs)) / 1000.0, 1)
        hotspots.append({
            "domain": dom,
            "kind": "latency",
            "count": len(durs),
            "reason_tr": f"«{dom}» alanında {len(durs)} görev ortalama {avg_s} sn sürdü; hızlandırma yöntemleri incelenmeli.",
        })
    return hotspots[:6]


def parse_arxiv_atom(xml_text: str, *, limit: int = 3) -> list[dict[str, str]]:
    """Parse official arXiv Atom XML response safely into structured paper summaries."""
    out: list[dict[str, str]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    for entry in root.findall("atom:entry", ns)[:limit]:
        title = re.sub(r"\s+", " ", (entry.findtext("atom:title", "", ns) or "")).strip()
        link = (entry.findtext("atom:id", "", ns) or "").strip()
        if link.startswith("http://arxiv.org/"):
            link = "https://" + link[len("http://"):]
        pub = (entry.findtext("atom:published", "", ns) or "")[:10]
        summary = re.sub(r"\s+", " ", (entry.findtext("atom:summary", "", ns) or "")).strip()
        if title and link.startswith("https://"):
            out.append({
                "kind": "Bilimsel Makale",
                "title": title[:160],
                "url": link,
                "published": pub,
                "summary": summary[:260],
            })
    return out


def summarize_github_comparison(payload: dict[str, Any], *, limit: int = 3) -> list[dict[str, Any]]:
    """Extract top comparable open-source repositories from GitHub Search API response (preferring maintained high-star repos)."""
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    parsed: list[dict[str, Any]] = []
    for item in items[: max(limit * 3, 6)]:
        if not isinstance(item, dict):
            continue
        html_url = str(item.get("html_url") or "").strip()
        if not html_url.startswith("https://"):
            continue
        lic_obj = item.get("license") or {}
        lic_name = str(lic_obj.get("spdx_id") or lic_obj.get("name") or "Belirtilmemiş")
        parsed.append({
            "kind": "GitHub Projesi",
            "title": str(item.get("full_name") or item.get("name") or ""),
            "url": html_url,
            "published": str(item.get("pushed_at") or "")[:10],
            "stars": int(item.get("stargazers_count") or 0),
            "license": lic_name,
            "description": str(item.get("description") or "")[:200],
        })
    # Prefer genuinely active repositories with >= 5 stars when available
    strong = [p for p in parsed if p["stars"] >= 5]
    chosen = strong if strong else parsed
    return chosen[:limit]


def summarize_pypi_package(payload: dict[str, Any], *, installed_ver: str = "") -> dict[str, Any]:
    """Parse PyPI JSON metadata and compare strictly against the locally installed version."""
    info = payload.get("info") if isinstance(payload, dict) else None
    if not isinstance(info, dict):
        return {}
    latest = str(info.get("version") or "").strip()
    name = str(info.get("name") or "").strip()
    home = str(info.get("project_url") or info.get("package_url") or f"https://pypi.org/project/{name}/").strip()
    if not home.startswith("https://"):
        home = f"https://pypi.org/project/{name}/"
    lic = str(info.get("license") or "Resmî PyPI lisansı").splitlines()[0][:60]
    req_py = str(info.get("requires_python") or "")
    newer = version_is_newer(latest, installed_ver) if installed_ver else True
    return {
        "kind": "Resmî Paket (PyPI)",
        "name": name,
        "latest_version": latest,
        "installed_version": installed_ver,
        "is_newer": newer,
        "requires_python": req_py,
        "license": lic or "Açık kaynak",
        "url": home,
    }


def build_dynamic_research_agenda(
    store: LearningStore,
    repo_root: Path,
    recent_runs: list[dict[str, Any]],
) -> list[DynamicResearchPlan]:
    """Generate a prioritized, diversified dynamic R&D agenda from live hardware, code, and failures."""
    stack = inspect_installed_stack(repo_root)
    comps = stack["components"]
    hotspots = inspect_failure_and_perf_hotspots(store)
    last_cats = [
        str(r.get("category") or "")
        for r in recent_runs[:3]
        if r.get("category") not in ("guard", "")
    ]

    plans: list[DynamicResearchPlan] = []

    # 1. Failure- & performance-driven dynamic topic (highest priority when real issues exist!)
    for hs in hotspots[:2]:
        dom = hs["domain"]
        if dom in ("desktop", "interaction"):
            plans.append(DynamicResearchPlan(
                key=f"dynamic_hotspot_desktop_{hs['kind']}",
                category="failure_driven",
                title_tr="Masaüstü otomasyonunda erişilebilirlik (AT-SPI2) ve düşük ekran görüntülü yöntemler",
                rationale_tr=hs["reason_tr"],
                source_urls=(
                    ("arxiv", "arXiv GUI Agent & Desktop Automation çalışmaları",
                     "https://export.arxiv.org/api/query?search_query=" + quote_plus('ti:"GUI agent" OR (ti:"OS agent" AND abs:"desktop")') + "&sortBy=relevance&sortOrder=descending&max_results=3"),
                    ("github_search", "GitHub Wayland / Linux masaüstü otomasyon projeleri",
                     "https://api.github.com/search/repositories?q=" + quote_plus("wayland automation stars:>50") + "&sort=stars&order=desc&per_page=3"),
                ),
                installed_component="computer-use-linux",
                installed_version=comps.get("computer-use-linux", ""),
                expected_benefit_tr="Ekran görüntüsü ihtiyacını ve pencere etkileşim gecikmesini azaltır",
                priority=95,
                tags=("desktop", "wayland", "arxiv"),
            ))
        elif dom in ("browser", "web"):
            plans.append(DynamicResearchPlan(
                key=f"dynamic_hotspot_browser_{hs['kind']}",
                category="failure_driven",
                title_tr="Tarayıcı otomasyonunda DOM erişilebilirliği ve hızlı sayfa çözümleme teknikleri",
                rationale_tr=hs["reason_tr"],
                source_urls=(
                    ("pypi", "PyPI Playwright sürüm ve Python 3.14 uyumu", "https://pypi.org/pypi/playwright/json"),
                    ("arxiv", "arXiv Web Agent DOM karşılaştırmaları",
                     "https://export.arxiv.org/api/query?search_query=" + quote_plus('ti:"web agent" AND abs:"DOM"') + "&sortBy=relevance&sortOrder=descending&max_results=3"),
                ),
                installed_component="playwright",
                installed_version=comps.get("playwright", ""),
                expected_benefit_tr="Tarayıcı görevlerinde hata oranını ve sayfa bekleme süresini azaltır",
                priority=94,
                tags=("browser", "playwright", "arxiv"),
            ))
        elif dom in ("voice", "audio"):
            plans.append(DynamicResearchPlan(
                key=f"dynamic_hotspot_voice_{hs['kind']}",
                category="failure_driven",
                title_tr="Yerel Türkçe ses sentezi ve tanıma alternatiflerinin karşılaştırması",
                rationale_tr=hs["reason_tr"],
                source_urls=(
                    ("pypi", "PyPI faster-whisper uyumluluk kontrolü", "https://pypi.org/pypi/faster-whisper/json"),
                    ("arxiv", "arXiv düşük gecikmeli yerel TTS/STT çalışmaları",
                     "https://export.arxiv.org/api/query?search_query=" + quote_plus('ti:"text-to-speech" AND abs:"streaming"') + "&sortBy=relevance&sortOrder=descending&max_results=3"),
                ),
                installed_component="faster-whisper",
                installed_version=comps.get("faster-whisper", ""),
                expected_benefit_tr="Sesli yanıt başlama süresini ve Türkçe doğallığını iyileştirir",
                priority=93,
                tags=("voice", "tts", "stt"),
            ))

    # 2. Scientific & open-source comparative R&D topics (broad, diversified, high-relevance!)
    plans.extend([
        DynamicResearchPlan(
            key="scientific_continual_agent_memory",
            category="scientific_papers",
            title_tr="Yapay zekâ ajanlarında sürekli öğrenme, hafıza ayıklama ve beceri derleme (arXiv + GitHub)",
            rationale_tr="Yaver'in kendi öğrenme ve beceri derleme motorunu güncel bilimsel yöntemlerle karşılaştırmak için seçildi.",
            source_urls=(
                ("arxiv", "arXiv Continual Learning & Agent Memory makaleleri",
                 "https://export.arxiv.org/api/query?search_query=" + quote_plus('(ti:"agent" AND ti:"memory") OR (ti:"continual learning" AND abs:"LLM agent")') + "&sortBy=relevance&sortOrder=descending&max_results=3"),
                ("github_search", "GitHub açık kaynak ajan hafıza projeleri karşılaştırması",
                 "https://api.github.com/search/repositories?q=" + quote_plus("llm agent memory python stars:>200") + "&sort=stars&order=desc&per_page=3"),
            ),
            expected_benefit_tr="Ders güvenilirliği, çelişki çözümü ve beceri aktarım verimliliğini artırır",
            priority=82,
            tags=("scientific", "memory", "learning"),
        ),
        DynamicResearchPlan(
            key="comparative_local_turkish_voice_engines",
            category="voice",
            title_tr="Yerel ses motorları karşılaştırması (Faster-Whisper, Piper, Kokoro/Pocket TTS + arXiv)",
            rationale_tr=f"Kurulu ses bileşenleri ({comps.get('faster-whisper', 'bilinmiyor')} / {comps.get('piper-tts', 'bilinmiyor')}) ile yeni yerel alternatifler karşılaştırılıyor.",
            source_urls=(
                ("pypi", "PyPI faster-whisper güncel sürüm ve uyumluluk", "https://pypi.org/pypi/faster-whisper/json"),
                ("github_search", "GitHub açık kaynak yerel TTS/STT karşılaştırması",
                 "https://api.github.com/search/repositories?q=" + quote_plus("text-to-speech onnx stars:>100") + "&sort=stars&order=desc&per_page=3"),
                ("arxiv", "arXiv akışlı yerel konuşma sentezi çalışmaları",
                 "https://export.arxiv.org/api/query?search_query=" + quote_plus('ti:"text-to-speech" AND abs:"low-latency"') + "&sortBy=relevance&sortOrder=descending&max_results=2"),
            ),
            installed_component="faster-whisper",
            installed_version=comps.get("faster-whisper", ""),
            expected_benefit_tr="Çevrimdışı Türkçe konuşma kalitesi ve düşük CPU gecikmesi sağlar",
            priority=78,
            tags=("voice", "local_tts", "comparison"),
        ),
        DynamicResearchPlan(
            key="comparative_linux_runtime_security",
            category="security",
            title_tr="Linux çalışma zamanı güvenliği ve imza tarama alternatifleri (YARA-X, eBPF, Linux Security)",
            rationale_tr="Guardian'ın düşük CPU ile dosya/süreç anomali tespitini açık kaynak alternatiflerle kıyaslamak için seçildi.",
            source_urls=(
                ("github_release", "YARA-X resmî sürüm kontrolü", "https://api.github.com/repos/VirusTotal/yara-x/releases/latest"),
                ("github_search", "GitHub Linux eBPF/çalışma zamanı güvenlik projeleri",
                 "https://api.github.com/search/repositories?q=" + quote_plus("ebpf linux security stars:>300") + "&sort=stars&order=desc&per_page=3"),
                ("arxiv", "arXiv Linux eBPF güvenlik ve anomali algılama araştırmaları",
                 "https://export.arxiv.org/api/query?search_query=" + quote_plus('ti:"eBPF" AND abs:"security"') + "&sortBy=relevance&sortOrder=descending&max_results=2"),
            ),
            installed_component="yara-x",
            installed_version=comps.get("yara-x", ""),
            expected_benefit_tr="Guardian yanlış pozitif oranını düşürüp tarama verimliliğini artırır",
            priority=76,
            tags=("security", "guardian", "ebpf"),
        ),
        DynamicResearchPlan(
            key="comparative_wayland_computer_control",
            category="computer_control",
            title_tr="KDE Wayland pencere kontrolü ve düşük kotalı otomasyon karşılaştırması",
            rationale_tr=f"Kurulu computer-use-linux ({comps.get('computer-use-linux', 'bilinmiyor')}) sürümü ve Wayland otomasyon alternatifleri inceleniyor.",
            source_urls=(
                ("github_release", "computer-use-linux resmî sürüm kontrolü", "https://api.github.com/repos/agent-sh/computer-use-linux/releases/latest"),
                ("github_search", "GitHub Wayland masaüstü otomasyon alternatifleri",
                 "https://api.github.com/search/repositories?q=" + quote_plus("wayland desktop portal stars:>50") + "&sort=stars&order=desc&per_page=3"),
            ),
            installed_component="computer-use-linux",
            installed_version=comps.get("computer-use-linux", ""),
            expected_benefit_tr="Daha hızlı pencere okuma, daha az ekran görüntüsü ve Portal kararlılığı",
            priority=74,
            tags=("wayland", "computer_use", "kde"),
        ),
        DynamicResearchPlan(
            key="hardware_cachyos_amd_wayland_stack",
            category="hardware_os",
            title_tr=f"{stack['gpu']} + CachyOS ({stack['kernel']}) + KDE Plasma Wayland verimlilik araştırması",
            rationale_tr=f"Bu bilgisayardaki donanım ({stack['gpu']}) ve çekirdek ({stack['kernel']}) için güç, termal ve Wayland iyileştirmeleri taranıyor.",
            source_urls=(
                ("github_release", "CachyOS çekirdek sürümleri", "https://api.github.com/repos/CachyOS/linux-cachyos/releases/latest"),
                ("github_search", "GitHub AMD RDNA/Mesa/Wayland araçları",
                 "https://api.github.com/search/repositories?q=" + quote_plus("amdgpu linux monitor stars:>100") + "&sort=stars&order=desc&per_page=3"),
            ),
            installed_component="linux-cachyos",
            installed_version=stack["kernel"],
            expected_benefit_tr="Sıcaklık, güç yönetimi ve Wayland kararlılığı için donanıma özel rehberlik",
            priority=70,
            tags=("cachyos", "amd", "kernel"),
        ),
        DynamicResearchPlan(
            key="jarvis_self_code_and_telemetry_audit",
            category="self_code",
            title_tr="Yaver kendi kaynak kodu, bellek ve görev süresi darboğaz analizi",
            rationale_tr="Yaver kaynak kodu ve gerçek çalışma telemetrisi taranarak somut iyileştirme fırsatları aranıyor.",
            source_urls=(
                ("local", "Yaver Yerel Kaynak Kodu & Telemetri Taraması", "local://jarvis-self-audit"),
            ),
            expected_benefit_tr="Gereksiz bekleme, disk yazımı ve büyük modül darboğazlarını tespit eder",
            priority=72,
            tags=("self_code", "performance"),
        ),
        DynamicResearchPlan(
            key="provider_models_media_and_protocol_updates",
            category="provider_capabilities",
            title_tr="Yapay zekâ sağlayıcı model sürümleri, medya yetenekleri ve protokol değişiklikleri",
            rationale_tr="Codex CLI, Antigravity ACP ve MCP protokollerindeki yeni kararlı model, görsel/video yetenekleri ve güvenlik değişiklikleri taranıyor.",
            source_urls=(
                ("github_release", "OpenAI Codex CLI sürümleri", "https://api.github.com/repos/openai/codex/releases/latest"),
                ("github_release", "Model Context Protocol (MCP) sürümleri", "https://api.github.com/repos/modelcontextprotocol/specification/releases/latest"),
            ),
            expected_benefit_tr="Yeni kararlı model ve medya yeteneklerinin abonelik içinde güvenle keşfedilmesini sağlar",
            priority=76,
            tags=("models", "media", "protocol", "codex", "acp"),
        ),
    ])

    # Diversify: penalize categories used in the most recent runs so consecutive research covers varied areas!
    def _sort_key(p: DynamicResearchPlan) -> tuple[int, int]:
        recency_penalty = 0
        if last_cats and p.category == last_cats[0]:
            recency_penalty = 35
        elif p.category in last_cats:
            recency_penalty = 15
        return (-(p.priority - recency_penalty), p.key.__hash__() & 0xFFFF)

    plans.sort(key=_sort_key)
    return plans
