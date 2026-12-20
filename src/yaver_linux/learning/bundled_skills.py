"""Bundled Linux Ready Skill Library (Phase 6.8).

Distributes verified, environment-adaptive Linux skills directly with Yaver so
new Windows-to-Linux users benefit immediately on a clean install without waiting
for Yaver to re-learn basic Linux workflows from scratch.

Guarantees:
- Loaded read-only from `catalog/ready_skills.json` (zero idle disk writes).
- Every skill is validated through `LearningSecurityGuard` and checked for
  forbidden capabilities on load.
- Dynamically adapts to detected distro, package manager, desktop environment,
  display session, GPU stack, audio stack, and backup tooling (`EnvironmentProfile`).
- Strictly honest about verification: only CachyOS + KDE Plasma Wayland is marked
  as live-verified (`verified`); other distros/DEs are transparently marked as
  `unverified_adapted`.
- Supports per-user enable/disable, outcome telemetry, and safe evolution via
  `LearningStore` (`bundled_skill_state` + evolved `SKILL.md`) without mutating
  packaged catalog files.
"""
from __future__ import annotations

import re

import hashlib
import json
from pathlib import Path
import shutil
from typing import Any

from .env_adapter import (
    EnvironmentProfile,
    adapt_text_to_environment,
    detect_environment_profile,
)
from .guard import LearningSecurityGuard
from .turkish_nlp import normalize_turkish_text, tokenize_turkish

_FORBIDDEN_CAP_TOKENS = (
    "polkit",
    "sudo",
    "bypass",
    "permission_gate",
    "security_policy",
    "disable_guardian",
)

CATALOG_PATH = Path(__file__).resolve().parent / "catalog" / "ready_skills.json"

CATEGORY_ORDER: tuple[str, ...] = (
    "packages_apps",
    "windows_alternatives",
    "package_troubleshoot",
    "system_health_perf",
    "network_audio_hw",
    "desktop_customization",
    "gaming_drivers",
    "security_backup_recovery",
    "documents_files_code",
)


# Question and filler words say how something is asked, not what it is about.
_NON_TOPIC_TOKENS = frozenset((
    "hangi", "hangisi", "ne", "nedir", "nasil", "neden", "niye", "en", "iyi", "icin", "var", "mi", "mu",
    "bir", "bu", "su", "o", "yap", "et", "lutfen", "bana", "beni", "benim",
))


def _informative_tokens(tokens: set[str]) -> set[str]:
    return {t for t in tokens if t not in _NON_TOPIC_TOKENS and len(t) >= 2}


def _distinct_stems(tokens: set[str]) -> set[str]:
    """Collapse inflected duplicates ("gel"/"gelmiyor") so one word is not counted twice."""
    out: set[str] = set()
    for t in sorted(tokens, key=len):
        if not any(t.startswith(s) for s in out if len(s) >= 3):
            out.add(t)
    return out


class BundledSkillLibrary:
    """Read-only loader, environment adapter, and matcher for Yaver's bundled Linux skills."""

    def __init__(
        self,
        *,
        catalog_path: Path | None = None,
        env_profile: EnvironmentProfile | None = None,
        guard: LearningSecurityGuard | None = None,
    ) -> None:
        self.catalog_path = Path(catalog_path or CATALOG_PATH)
        self.env_profile = env_profile or detect_environment_profile()
        self._guard = guard or LearningSecurityGuard()
        self.schema_version = 1
        self.catalog_version = "6.8.0"
        self.catalog_sha256 = ""
        self.categories: dict[str, str] = {}
        self._raw_skills: list[dict[str, Any]] = []
        self._by_slug: dict[str, dict[str, Any]] = {}
        self._load_catalog()

    def _load_catalog(self) -> None:
        if not self.catalog_path.is_file() or self.catalog_path.is_symlink():
            return
        raw_bytes = self.catalog_path.read_bytes()
        self.catalog_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        data = json.loads(raw_bytes.decode("utf-8"))
        self.schema_version = int(data.get("schema_version") or 1)
        self.catalog_version = str(data.get("catalog_version") or "6.8.0")
        self.categories = {str(k): str(v) for k, v in (data.get("categories") or {}).items()}

        loaded: list[dict[str, Any]] = []
        by_slug: dict[str, dict[str, Any]] = {}
        for item in data.get("skills") or []:
            if not isinstance(item, dict):
                continue
            slug = str(item.get("slug") or "").strip().lower()
            if not slug or slug in by_slug:
                continue
            caps = [str(c).strip() for c in (item.get("allowed_capabilities") or []) if str(c).strip()]
            if any(tok in c.casefold() for c in caps for tok in _FORBIDDEN_CAP_TOKENS):
                continue
            mode = str(item.get("min_mode") or "advice").strip().lower()
            if mode not in ("advice", "root"):
                continue

            # Security-inspect every bundled text field (zero injection/secret tolerance)
            text_parts = [
                str(item.get("title_tr") or ""),
                str(item.get("description_tr") or ""),
                str(item.get("rollback_tr") or ""),
                " ".join(str(s) for s in (item.get("steps") or [])),
                " ".join(str(p) for p in (item.get("preconditions") or [])),
                " ".join(str(v) for v in (item.get("verification") or [])),
            ]
            verdict = self._guard.inspect_text(" ".join(text_parts), max_len=6000)
            if not verdict.allowed:
                continue

            entry = dict(item)
            entry["slug"] = slug
            entry["min_mode"] = mode
            entry["allowed_capabilities"] = caps
            loaded.append(entry)
            by_slug[slug] = entry

        self._raw_skills = loaded
        self._by_slug = by_slug

    @property
    def count(self) -> int:
        return len(self._raw_skills)

    def get_raw(self, slug: str) -> dict[str, Any] | None:
        raw = self._by_slug.get(str(slug or "").strip().lower())
        return dict(raw) if raw is not None else None

    def render_markdown(self, adapted: dict[str, Any]) -> str:
        pre_lines = "\n".join(f"- {p}" for p in (adapted.get("preconditions") or []))
        step_lines = "\n".join(f"{idx}. {st}" for idx, st in enumerate(adapted.get("steps") or [], start=1))
        ver_lines = "\n".join(f"- {v}" for v in (adapted.get("verification") or []))
        caps_csv = ", ".join(adapted.get("allowed_capabilities") or [])
        exec_lbl = adapted.get("execution_mode_tr") or "Yapay Zekâ Destekli"
        return (
            f"# {adapted['title_tr']}\n\n"
            f"{adapted['description_tr']}\n\n"
            f"- **Kategori:** {adapted['category_tr']}\n"
            f"- **Platform durumu:** {adapted['verification_badge_tr']}\n"
            f"- **Çalışma yolu:** {exec_lbl}\n"
            f"- **En düşük izin modu:** `{adapted['min_mode']}`\n"
            f"- **İzinli yetenekler:** `{caps_csv or 'salt-okunur'}`\n\n"
            f"## Önkoşullar\n{pre_lines}\n\n"
            f"## Adımlar\n{step_lines}\n\n"
            f"## Doğrulama Kriterleri\n{ver_lines}\n\n"
            f"## Geri Alma\n{adapted['rollback_tr']}\n"
        )

    def adapt_skill(
        self,
        raw: dict[str, Any],
        *,
        profile: EnvironmentProfile | None = None,
        state: dict[str, Any] | None = None,
        evolved_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Adapt one bundled skill to the active EnvironmentProfile and merge optional profile state/evolution."""
        prof = profile or self.env_profile
        st = state or {}
        evo = evolved_override if (isinstance(evolved_override, dict) and evolved_override.get("integrity_ok", True)) else None

        is_verified, ver_tier, ver_badge = prof.verification_status(raw.get("verified_platforms") or [])
        exec_mode = str(raw.get("execution_mode") or "ai_assisted")
        exec_labels = {
            "local_r0": "Modelsiz Hızlı (0 Kota)",
            "local_guide": "Modelsiz Rehber + Canlı Kontrol (0 Kota)",
            "ai_assisted": "Yapay Zekâ Destekli",
        }
        exec_tr = exec_labels.get(exec_mode, "Yapay Zekâ Destekli")

        title_tr = adapt_text_to_environment(str((evo or {}).get("title_tr") or raw.get("title_tr") or ""), prof)
        desc_tr = adapt_text_to_environment(str((evo or {}).get("description_tr") or raw.get("description_tr") or ""), prof)
        steps = [adapt_text_to_environment(str(s), prof) for s in (raw.get("steps") or [])]
        preconditions = [adapt_text_to_environment(str(p), prof) for p in (raw.get("preconditions") or [])]
        verification = [adapt_text_to_environment(str(v), prof) for v in (raw.get("verification") or [])]
        rollback_tr = adapt_text_to_environment(str((evo or {}).get("rollback_tr") or raw.get("rollback_tr") or ""), prof)

        succ = int(st.get("success_count") or 0) + (int(evo.get("success_count") or 0) if evo else 0)
        fail = int(st.get("failure_count") or 0) + (int(evo.get("failure_count") or 0) if evo else 0)
        consec_fail = int(st.get("consecutive_failures") or 0)
        enabled = bool(st.get("enabled", True))
        if evo is not None and str(evo.get("status") or "") == "disabled":
            enabled = False
        status = "active" if enabled else "disabled"
        if consec_fail >= 3 and enabled:
            needs_reval = True
            reval_reason = f"Son {consec_fail} denemede hata görüldü; alternatif yöntemle yeniden değerlendirilecek."
        else:
            needs_reval = False
            reval_reason = ""

        # Bundled verified skills start with calibrated baseline confidence (0.90 on verified OS, 0.72 on adapted)
        prior_a = 9.0 if is_verified else 5.0
        prior_b = 1.0 if is_verified else 2.0
        conf = round(max(0.15, min(0.99, (prior_a + succ) / (prior_a + prior_b + succ + fail))), 4)

        cat_key = str(raw.get("category") or "packages_apps")
        cat_tr = self.categories.get(cat_key, cat_key)
        is_evolved = evo is not None
        version = int(evo.get("version") or 2) if is_evolved else 1
        evolved_reason_tr = str(st.get("evolved_reason_tr") or "")

        adapted = {
            "slug": raw["slug"],
            "category": cat_key,
            "category_tr": cat_tr,
            "title_tr": title_tr,
            "description_tr": desc_tr,
            "steps": steps,
            "min_mode": str(raw.get("min_mode") or "advice"),
            "allowed_capabilities": list((evo or {}).get("allowed_capabilities") or raw.get("allowed_capabilities") or []),
            "preconditions": preconditions,
            "verification": verification,
            "rollback_tr": rollback_tr,
            "keywords": list(raw.get("keywords") or []),
            "domain_tags": list(raw.get("domain_tags") or []),
            "execution_mode": exec_mode,
            "execution_mode_tr": exec_tr,
            "local_capability": str(raw.get("local_capability") or ""),
            "local_params": dict(raw.get("local_params") or {}),
            "alternatives_spec": dict(raw.get("alternatives_spec") or {}) if raw.get("alternatives_spec") else None,
            "verified_platforms": list(raw.get("verified_platforms") or []),
            "verified_on_current_os": is_verified,
            "verification_tier": ver_tier,
            "verification_badge_tr": ver_badge,
            "origin": "bundled",
            "is_bundled": True,
            "is_evolved": is_evolved,
            "evolved_reason_tr": evolved_reason_tr,
            "version": version,
            "status": status,
            "integrity_ok": True,
            "success_count": succ,
            "failure_count": fail,
            "consecutive_failures": consec_fail,
            "confidence": conf,
            "provider_origin": "bundled",
            "needs_revalidation": needs_reval,
            "revalidation_reason_tr": reval_reason,
            "catalog_version": self.catalog_version,
            "catalog_sha256": self.catalog_sha256,
            "updated_at": float(st.get("updated_at") or (evo or {}).get("updated_at") or 0.0),
            "created_at": 0.0,
        }
        adapted["content_md"] = (
            str(evo.get("content_md")) if (evo and evo.get("content_md")) else self.render_markdown(adapted)
        )
        return adapted

    def list_adapted(
        self,
        *,
        profile: EnvironmentProfile | None = None,
        states_by_slug: dict[str, dict[str, Any]] | None = None,
        evolved_by_slug: dict[str, dict[str, Any]] | None = None,
        only_active: bool = False,
        category: str = "",
    ) -> list[dict[str, Any]]:
        prof = profile or self.env_profile
        states = states_by_slug or {}
        evolved = evolved_by_slug or {}
        cat_filter = str(category or "").strip().lower()
        out: list[dict[str, Any]] = []
        for raw in self._raw_skills:
            if cat_filter and cat_filter != "all" and raw.get("category") != cat_filter:
                continue
            sk = self.adapt_skill(
                raw,
                profile=prof,
                state=states.get(raw["slug"]),
                evolved_override=evolved.get(raw["slug"]),
            )
            if only_active and sk["status"] != "active":
                continue
            out.append(sk)
        return out

    def match_for_query(
        self,
        query: str,
        *,
        profile: EnvironmentProfile | None = None,
        states_by_slug: dict[str, dict[str, Any]] | None = None,
        evolved_by_slug: dict[str, dict[str, Any]] | None = None,
        limit: int = 3,
        min_score: float = 1.6,
    ) -> list[dict[str, Any]]:
        """Score active bundled skills using Turkish tokenization + keywords + domain tags (zero hardcoded sentences)."""
        q_toks = set(tokenize_turkish(query))
        if not q_toks:
            return []
        q_norm = normalize_turkish_text(query)
        candidates = self.list_adapted(
            profile=profile,
            states_by_slug=states_by_slug,
            evolved_by_slug=evolved_by_slug,
            only_active=True,
        )
        q_toks = _informative_tokens(q_toks)
        scored: list[tuple[float, dict[str, Any]]] = []
        for sk in candidates:
            kw_toks = set(tokenize_turkish(" ".join(sk.get("keywords") or [])))
            title_toks = set(tokenize_turkish(f"{sk['title_tr']} {sk['description_tr']}"))
            tag_toks = set(tokenize_turkish(" ".join(sk.get("domain_tags") or [])))
            kw_matched = _distinct_stems(q_toks & kw_toks)
            kw_hits = len(kw_matched)
            title_hits = len(_distinct_stems(q_toks & title_toks))
            tag_hits = len(q_toks & tag_toks)

            # Bonus when a specific Windows app name appears in alternatives_spec. Whole words only:
            # a substring test made "pro" (Premiere Pro) match "proton".
            win_app_bonus = 0.0
            alt_spec = sk.get("alternatives_spec")
            if isinstance(alt_spec, dict):
                for app_name in alt_spec.get("windows_apps") or []:
                    app_toks = [t for t in tokenize_turkish(str(app_name)) if len(t) >= 3 and t not in ("microsoft", "adobe", "windows")]
                    if any(t in q_toks or (len(t) >= 5 and re.search(rf"\b{re.escape(t)}[a-z]{{0,5}}\b", q_norm))
                           for t in app_toks):
                        win_app_bonus += 2.5
                        break

            # Relevance needs two distinct request words, or one that is also the skill's domain
            # (steam, proton, disk) or a named Windows app. One generic verb ("uygula", "aç", "incele",
            # "çıkış") is shared by too many unrelated requests to select a skill on its own.
            anchored = kw_hits >= 2 or win_app_bonus > 0 or bool(kw_matched & tag_toks)
            # Object names alone do not imply an editor, storage or package decision.
            if sk["slug"] == "win_alt_photo_graphics" and not win_app_bonus:
                anchored = anchored and bool(q_toks & {
                    "alternatif", "yerine", "program", "uygulama", "editor", "tasarim",
                })
            elif sk["slug"] == "sys_disk_space_hogs":
                anchored = anchored and bool(q_toks & {
                    "disk", "ssd", "depolama", "klasor", "dosya", "doluluk", "kaplayan", "dolu", "doldu",
                })
            elif sk["slug"] == "linux_flatpak_vs_native_choice":
                anchored = anchored and bool(q_toks & {
                    "flatpak", "aur", "depo", "pacman", "apt", "dnf", "paket", "kurulum", "yazilim",
                })
            elif sk["slug"] == "pkg_integrity_verify":
                # Generic words like "bozuk/dosya/doğrula" occur in CSV/report tasks; require package context.
                anchored = anchored and bool(q_toks & {
                    "paket", "pacman", "kurulu", "uygulama", "program", "butunluk", "rpm", "dpkg", "apt", "dnf", "yay", "paru", "alpm",
                })
            elif sk["slug"] == "doc_translate_preserve":
                # Generic words like "belge/rapor/dosya/biçim" occur in ordinary reports; require translation intent.
                anchored = anchored and bool(q_toks & {
                    "cevir", "ceviri", "cevirisi", "cevirisini", "tercume", "translate",
                    "ingilizce", "ingilizceye", "turkceye", "almanca", "almancaya", "fransizca", "dil",
                })
            elif sk["slug"] == "sec_snapshot_backup_status":
                # Do not trigger local backup inspection for general web/concept research about Btrfs snapshots.
                is_research_article = bool(q_toks & {"arastir", "rapor", "makale", "rehber", "nedir", "karsilastir"})
                asks_local_backup = bool(
                    q_toks & {
                        "sistemim", "sistemimde", "sistemdeki", "bilgisayarimda", "bilgisayarimdaki",
                        "bende", "durum", "durumu", "durumum", "kontrol", "listele", "mevcut",
                    }
                    or re.search(
                        r"\b(?:geri\s+yukle|anlik\s+goruntu\s+(?:al|olustur|listele)|yedek\s+(?:al|durumu|kontrol))\b",
                        q_norm,
                    )
                )
                if is_research_article and not asks_local_backup:
                    anchored = False
                elif asks_local_backup and bool(q_toks & {"snapper", "limine", "snapshot"}):
                    anchored = True
                elif not bool(q_toks & {"yedek", "yedekleme", "snapshot", "snapper", "limine", "kurtarma", "anlik"}):
                    anchored = False
            # General rule: pure research/report/article writing queries must not pull in local
            # diagnostic/maintenance skills unless the user actually asks to inspect or fix their machine.
            if anchored and sk["slug"].startswith(("audio_", "pkg_", "sys_", "sec_")):
                is_research_report_q = (
                    bool(q_toks & {"arastir", "rapor", "makale", "rehber", "karsilastir", "mimari", "mimarisi", "mimarisini"})
                    and bool(q_toks & {"kaynak", "kaynaklardan", "rapor", "makale", "md", "html", "pdf", "yaz", "hazirla", "arastir"})
                )
                asks_local_diag = bool(
                    q_toks & {
                        "sistemim", "sistemimde", "bilgisayarim", "bilgisayarimda", "bende", "benim",
                        "gelmiyor", "calismiyor", "gitmiyor", "algilanmiyor", "bozuk", "hata", "cokme", "cokuyor",
                        "yavas", "isiniyor", "doldu", "dolu", "kontrol", "tani", "tanila", "duzelt", "coz",
                        "durum", "durumu", "durumum", "listele", "guncelle", "temizle", "bakim",
                    }
                    or re.search(
                        r"\b(?:ses\s+yok|ses\s+gelmiyor|geri\s+yukle|anlik\s+goruntu\s+(?:al|listele))\b",
                        q_norm,
                    )
                )
                if is_research_report_q and not asks_local_diag:
                    anchored = False
            if not anchored:
                continue
            raw_score = kw_hits * 1.4 + title_hits * 0.65 + tag_hits * 0.5 + win_app_bonus
            if raw_score < min_score:
                continue
            penalty = 0.75 if sk.get("needs_revalidation") else 1.0
            evolved_boost = 1.12 if sk.get("is_evolved") else 1.0
            final_score = raw_score * float(sk.get("confidence") or 0.85) * penalty * evolved_boost
            scored.append((final_score, sk))

        scored.sort(key=lambda x: x[0], reverse=True)
        out: list[dict[str, Any]] = []
        for score, sk in scored[: max(1, min(8, int(limit)))]:
            item = dict(sk)
            item["_match_score"] = round(score, 3)
            out.append(item)
        return out


def render_windows_alternatives_local_answer(
    skill: dict[str, Any],
    profile: EnvironmentProfile,
) -> tuple[str, str, dict[str, Any]]:
    """Build a verified, 0-LLM Turkish answer + yaver-card for a Windows-alternatives skill with live install checks."""
    spec = skill.get("alternatives_spec") or {}
    recs = list(spec.get("recommendations") or [])
    topic_tr = str(spec.get("topic_tr") or skill.get("title_tr") or "Linux Alternatifleri")
    tip_tr = str(spec.get("beginner_tip_tr") or "")

    installed_names: list[str] = []
    missing_names: list[str] = []
    card_items: list[dict[str, Any]] = []

    for rec in recs:
        name = str(rec.get("name") or "")
        bins = [str(b) for b in (rec.get("binaries") or [])]
        why = str(rec.get("why_tr") or "")
        is_installed = any(
            (Path(b).is_file() if b.startswith("/") else bool(shutil.which(b)))
            for b in bins
        )
        if is_installed:
            installed_names.append(name)
            st_label = "Sisteminde kurulu"
            tone = "success"
        else:
            missing_names.append(name)
            st_label = f"Kurulabilir ({profile.pkg_manager_label_tr})"
            tone = "info"
        card_items.append({
            "label": name,
            "value": f"{st_label} · {why}",
            "tone": tone,
        })

    if installed_names:
        lead = (
            f"{topic_tr} için önerilen Linux alternatifleri aşağıdadır. "
            f"Sisteminde zaten kurulu olanlar: **{', '.join(installed_names)}**."
        )
    else:
        lead = (
            f"{topic_tr} için {profile.distro_name} ({profile.desktop_label_tr}) üzerinde kullanabileceğin seçenekleri listeledim."
        )

    body_parts = [lead, "Birini seçersen kurulumdan önce kaynağını ve bağımlılıklarını gösterip onayını isterim."]

    _, _, ver_badge = profile.verification_status(skill.get("verified_platforms") or [])
    card = {
        "title": f"{topic_tr} — Linux Alternatifleri",
        "subtitle": f"Hazır Beceri (0 yapay zekâ kotası) · {ver_badge}",
        "tone": "success" if installed_names else "info",
        "badge": f"{len(installed_names)} Kurulu" if installed_names else "Hazır Rehber",
        "summary": tip_tr or "Önerilen tüm araçlar yerel sisteminde anlık olarak kontrol edildi.",
        "items": card_items,
    }
    full = "\n\n".join(body_parts) + "\n\n```yaver-card\n" + json.dumps(card, ensure_ascii=False) + "\n```"
    spoken = lead
    meta = {
        "skill_slug": skill["slug"],
        "installed": installed_names,
        "available": missing_names,
        "verified_on_current_os": bool(skill.get("verified_on_current_os")),
    }
    return full, spoken, meta
