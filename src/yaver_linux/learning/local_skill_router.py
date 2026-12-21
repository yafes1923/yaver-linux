"""Compositional Zero-LLM Local Skill Router (Phase 6.8).

Routes straightforward, strictly read-only Linux tasks and Windows-to-Linux
alternative lookups directly to Yaver's verified bundled skills with ZERO AI
model calls, while deferring compound, mutating, ambiguous, or multi-step
requests cleanly to the active AI provider.

Invariants:
- Respects user enable/disable switches in Learning Center: disabled bundled
  skills are never auto-routed.
- Strictly read-only (R0): never runs installs, removals, writes, or Root mutations.
- No brittle per-sentence hardcoded regex tables: uses Turkish stem/domain
  composition backed by the bundled skill catalog.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from ..memory_store import fold
from ..request_shape import analyze_request
from .bundled_skills import render_windows_alternatives_local_answer
from .skills import SkillCompiler
from .turkish_nlp import tokenize_turkish


@dataclass(frozen=True)
class LocalSkillRoute:
    slug: str
    title_tr: str
    execution_mode: str          # "local_r0" | "local_guide"
    capability: str              # Registered R0 capability (or "" for local_guide)
    params: dict[str, Any]
    domain_tags: tuple[str, ...]
    skill: dict[str, Any]


_PATH_OR_FILE_RE = re.compile(
    r"(?:(?<=\s)|^)(?:~|\.{1,2})?/[^\s,;]+"
    r"|\b[\w-]+\.(?:md|txt|pdf|docx?|odt|ods|html?|csv|xlsx?|png|jpe?g|webp|json|ya?ml|py|sh|log|conf|zip|tar|gz)\b",
    re.I,
)

# Mutations, web research, coding, or comparative reasoning must always go to the AI provider.
_MUTATION_OR_RESEARCH_RE = re.compile(
    r"\b(?:"
    r"kur\b|kurar|kuralim|kurulum\s+yap|yukle\b|yukler|indir\b|kaldir\b|sil\b|silsene|temizle\b|bosalt\b|"
    r"degistir\w*|ayarla(?:\b|sana|yabilir|yim|yalim|yip|r\s+misin)|duzenle\w*|olustur\w*|sabitle\w*|ekle\b|cikar\b|"
    r"baslat\b|durdur\b|kapat\b|yeniden\s+baslat|guncelle\b|yukselt\b|onar\b|duzelt\b|coz\b|"
    r"internette|webde|arastir\w*|haber\w*|gundem\w*|fiyat\w*|satin\s+al\w*|"
    r"kod\s+yaz|betik\s+yaz|uygulama\s+yap|cevir\w*|ozetle\w*|karsilastir\w*|vs\b|fark(?:i|lari|li)?"
    r")\b"
)

_HOW_OR_CONCEPT_RE = re.compile(
    r"\b(?:nasil\s+(?:kurulur|yapilir|degistirilir|duzeltilir|cozulur|calisir|temizlenir|silinir|kullanilir)|"
    r"ne\s+ise\s+yarar|ne\s+demek|acikla\w*|anlat\w*|detayli\s+anlat)\b"
)

_ALT_INTENT_STEMS = ("alternatif", "yerine", "muadil", "karsilik", "benzer")
_GENERIC_ALT_TOKENS = frozenset({
    "alternatif", "alternatifi", "yerine", "muadil", "karsilik", "benzer", "benzeri",
    "windows", "windowstaki", "linux", "linuxta", "program", "programi", "uygulama",
    "uygulamasi", "microsoft", "adobe", "player", "desktop", "reader", "arac", "oyun",
    "oyunlar", "oyunlari", "launcher", "dosya", "yazi", "kullan", "kullanabilir",
    "kullanabilirim", "nedir", "hangi", "icin", "var", "taraf", "sistem", "bilgisayar",
})
_INSPECT_CUE_STEMS = (
    "durum", "kontrol", "bak", "goster", "listele", "incele", "tara",
    "var", "neler", "hangi", "kac", "nasil", "calisiyor", "saglik", "aktif", "mevcut",
    "nedir", "gorunuyor", "tani",
)


def _has_stem(toks: list[str], stems: tuple[str, ...]) -> bool:
    return any(tok.startswith(st) for tok in toks for st in stems)


def _is_compound_request(raw: str) -> bool:
    if _PATH_OR_FILE_RE.search(raw):
        return True
    sentences = [part for part in re.split(r"[.!?;:]+(?:\s+|$)", raw.strip()) if part.strip()]
    if len(sentences) >= 2:
        return True
    folded = fold(raw)
    # Sequenced steps ("…, sonra …", "sırayla", "tek tek"), a written report, or an enumerated list of
    # several objects are multi-part: one bundled skill would silently drop the other parts.
    if re.search(
        r"\b(?:ardindan|sonrasinda|sonra|ve ayrica|bir de|bununla birlikte|sirayla|tek tek|adim adim|"
        r"rapor\w*|yaz\b|yazar misin|yazsana|ozet\s+cikar\w*)\b",
        folded,
    ):
        return True
    commas = raw.count(",")
    return commas >= 2 or (commas >= 1 and re.search(r"\bve\b", folded) is not None)


def classify_local_skill_route(
    text: str,
    skills: SkillCompiler,
    *,
    provider_connected: bool = False,
    mode_is_root: bool = False,
) -> LocalSkillRoute | None:
    """Resolve a simple user utterance to an active bundled zero-LLM skill if strictly safe."""
    if not text or not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or len(raw) > 220 or raw.startswith("/"):
        return None
    if not skills.store.get_settings().get("enabled", True):
        return None

    shape = analyze_request(raw)
    if shape.follow_up or shape.shaped_action:
        return None
    if _is_compound_request(raw):
        return None

    q = fold(raw).replace("'", " ").replace("’", " ").strip(" ?!.,")
    q = re.sub(r"^yaver[, ]+", "", q).strip()
    if not q:
        return None

    if _MUTATION_OR_RESEARCH_RE.search(q):
        return None

    toks = [t for t in re.findall(r"[a-z0-9_.\-+]+", q) if t]
    if not toks:
        return None

    active_bundled = {
        sk["slug"]: sk
        for sk in skills.list_bundled_skills(only_active=True)
    }
    if not active_bundled:
        return None

    # --- Path 1: Windows-to-Linux Alternatives Guide (0-LLM + live installed check) ---
    if _has_stem(toks, _ALT_INTENT_STEMS) and not _HOW_OR_CONCEPT_RE.search(q):
        q_toks = set(tokenize_turkish(raw)) - _GENERIC_ALT_TOKENS
        if not q_toks:
            return None
        # Evaluate across ALL bundled local_guide skills first so disabling one NEVER misroutes to another!
        all_bundled = skills.list_bundled_skills(only_active=False)
        best_score = 0.0
        best_skill: dict[str, Any] | None = None
        for sk in all_bundled:
            if sk.get("execution_mode") != "local_guide":
                continue
            spec = sk.get("alternatives_spec") or {}
            win_toks = set(tokenize_turkish(" ".join(spec.get("windows_apps") or []))) - _GENERIC_ALT_TOKENS
            kw_toks = set(tokenize_turkish(" ".join(sk.get("keywords") or []))) - _GENERIC_ALT_TOKENS
            win_hits = len(q_toks & win_toks)
            kw_hits = len(q_toks & kw_toks)
            score = win_hits * 3.0 + kw_hits * 1.5
            if score > best_score:
                best_score = score
                best_skill = sk
        if best_skill is not None and best_score >= 1.5:
            # Respect user's disable switch: if the matching guide is disabled, defer cleanly to AI!
            if best_skill["slug"] not in active_bundled:
                return None
            return LocalSkillRoute(
                slug=best_skill["slug"],
                title_tr=best_skill["title_tr"],
                execution_mode="local_guide",
                capability="",
                params={},
                domain_tags=tuple(best_skill.get("domain_tags") or ("windows_alternatives",)),
                skill=active_bundled[best_skill["slug"]],
            )
        return None

    # --- Path 2: Direct Read-Only R0 Bundled Skill Execution (0-LLM) ---
    if _HOW_OR_CONCEPT_RE.search(q):
        return None
    if re.search(
        r"\b(?:tavsiye|oner\w*|neden\w*|niye|nicin|acikla\w*|yorumla\w*|anlat\w*|tehlikeli|ciddi|endise\w*|"
        r"ne\s+yap(?:ayim|mali\w*|mam)|sence|normal\s+mi|ne\s+anlama|"
        r"hangi\s+arac\w*|araclarin\w*|yetenek\w*|neler\s+yapabilir\w*|ne\s+yapabilir\w*)\b",
        q,
    ):
        return None
    has_inspect = _has_stem(toks, _INSPECT_CUE_STEMS) or ("?" in raw)
    if not has_inspect:
        return None

    def _pick(slug: str, params_override: dict[str, Any] | None = None) -> LocalSkillRoute | None:
        sk = active_bundled.get(slug)
        if sk is None or sk.get("execution_mode") != "local_r0":
            return None
        cap = str(sk.get("local_capability") or "")
        if not cap:
            return None
        params = dict(sk.get("local_params") or {})
        if params_override:
            params.update(params_override)
        return LocalSkillRoute(
            slug=slug,
            title_tr=sk["title_tr"],
            execution_mode="local_r0",
            capability=cap,
            params=params,
            domain_tags=tuple(sk.get("domain_tags") or ()),
            skill=sk,
        )

    # 1. System updates check (read-only) vs package update errors
    if _has_stem(toks, ("guncelleme", "update", "yukseltme")):
        if _has_stem(toks, ("gunlug", "gunluk", "journal", "kayit")):
            # "günlükteki hata kayıtları ve güncellemeler" names two different subjects.
            return None
        if _has_stem(toks, ("hata", "ariza", "sorun", "kilit", "bozuk", "calismiyor")):
            return _pick("pkg_diagnose_update_errors")
        if _has_stem(toks, ("var", "bekleyen", "kontrol", "bak", "listele", "durum", "mevcut", "kac")):
            return _pick("linux_system_update_preview")

    # 2. Package manager error / lock diagnostics (read-only)
    if _has_stem(toks, ("pacman", "paket")) and _has_stem(toks, ("hata", "ariza", "kilit", "lock", "sorun")):
        return _pick("pkg_diagnose_update_errors")

    # 3. Network & DNS diagnostics vs Wi-Fi/interface/firewall inspection
    if "dns" in toks or (_has_stem(toks, ("internet", "baglanti")) and _has_stem(toks, ("sorun", "yavas", "kop", "tani", "hata", "kontrol", "test"))):
        return _pick("net_dns_connectivity_diag")
    if _has_stem(toks, ("guvenlik",)) and _has_stem(toks, ("duvar",)):
        return _pick("sec_firewall_network_ports")
    if _has_stem(toks, ("firewall", "ufw", "firewalld")) or ("port" in toks and _has_stem(toks, ("acik", "dinleyen", "ag"))):
        return _pick("sec_firewall_network_ports")
    if _has_stem(toks, ("wifi", "kablosuz", "ethernet", "ip")) and _has_stem(toks, ("durum", "adres", "bagli", "arayuz", "adaptor", "kontrol", "nedir", "goster")):
        return _pick("net_wifi_interface_inspect")

    # 4. Bluetooth service status
    if _has_stem(toks, ("bluetooth",)) or "bt" in toks:
        return _pick("hw_bluetooth_troubleshoot")

    # 5. Audio / PipeWire / GPU driver / Vulkan diagnostics
    if _has_stem(toks, ("pipewire", "wireplumber", "vulkan", "mesa", "radv")):
        if _has_stem(toks, ("vulkan", "mesa", "radv")):
            return _pick("game_gpu_driver_vulkan_check")
        return _pick("audio_pipewire_output_diag")
    if _has_stem(toks, ("ses", "hoparlor", "kulaklik")) and _has_stem(toks, ("cikis", "aygit", "gelmiyor", "sorun", "durum", "kontrol", "tani")):
        return _pick("audio_pipewire_output_diag")
    if _has_stem(toks, ("gpu", "ekran")) and _has_stem(toks, ("surucu", "driver", "vulkan", "hizlandirma")):
        return _pick("game_gpu_driver_vulkan_check")

    # 6. USB peripherals
    if "usb" in toks and _has_stem(toks, ("aygit", "cihaz", "bagli", "listele", "goster", "kontrol", "neler", "var", "gorunuyor")):
        return _pick("hw_usb_peripheral_inspect")

    # 7. Monitor resolution / refresh rate (Hz) / scaling
    if _has_stem(toks, ("monitor", "ekran")) and _has_stem(toks, ("cozunurluk", "hz", "yenileme", "olcekleme", "mod")):
        return _pick("hw_display_refresh_scaling")

    # 8. Hardware inventory (motherboard/BIOS/full specs)
    if _has_stem(toks, ("anakart", "bios", "donanim")) and _has_stem(toks, ("bilgi", "envanter", "model", "ozellik", "goster", "nedir", "ne", "listele")):
        return _pick("hw_full_inventory_inspect")

    # 9. Failed systemd services
    if _has_stem(toks, ("servis", "hizmet", "systemd")) and _has_stem(toks, ("hata", "failed", "coken", "calismayan", "sorun", "basarisiz")):
        return _pick("sys_failed_services_check")

    # 10. Disk space hogs
    if _has_stem(toks, ("disk", "depolama")) and _has_stem(toks, ("kapla", "buyuk", "klasor", "dolu", "nereye")):
        return _pick("sys_disk_space_hogs")

    # 11. General performance bottleneck diagnosis
    if _has_stem(toks, ("performans", "darbogaz")) and _has_stem(toks, ("durum", "kontrol", "tani", "incele", "nasil", "analiz")):
        return _pick("sys_performance_bottleneck")

    # 12. Current KDE desktop setup inspection
    if _has_stem(toks, ("tema", "panel", "masaustu", "widget")) and _has_stem(toks, ("mevcut", "aktif", "hangi", "durum", "incele", "goster", "nedir")):
        return _pick("desk_inspect_current_setup")

    # 13. Guardian security status
    if _has_stem(toks, ("guardian", "antivirus")) or (_has_stem(toks, ("guvenlik", "koruma")) and _has_stem(toks, ("durum", "uyari", "aktif", "kontrol", "nasil"))):
        return _pick("sec_guardian_status_check")

    # 14. Backup / snapshot status
    if _has_stem(toks, ("snapshot", "snapper", "yedek")) and _has_stem(toks, ("durum", "var", "kontrol", "nasil", "kapsam", "listele")):
        return _pick("sec_snapshot_backup_status")

    # 15. Wayland / XDG Portal health
    if _has_stem(toks, ("portal", "xdg")) and _has_stem(toks, ("durum", "saglik", "kontrol", "calisiyor", "tani", "nasil")):
        return _pick("sec_portal_wayland_health")

    return None


def execute_local_guide_skill(
    route: LocalSkillRoute,
    skills: SkillCompiler,
) -> tuple[str, str, dict[str, Any]]:
    """Execute a local_guide bundled skill with 0 AI tokens and live local install checks."""
    return render_windows_alternatives_local_answer(
        route.skill,
        skills.bundled.env_profile,
    )
