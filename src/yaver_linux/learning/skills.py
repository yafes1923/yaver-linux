"""Verified Reusable Skill System (6.3 — Preconditions, Verification, Permissions, Versioning, Rollback & HMAC).

Security & quality invariants:
- Stored as `0o600` Markdown (`SKILL.md`) under `<runtime>/learning/skills/<slug>/SKILL.md`.
- Every skill is cryptographically verified (SHA-256 + per-profile HMAC-SHA256) on EVERY read/activation.
  Any out-of-band file modification immediately marks the skill `tampered` and blocks it.
- Explicit metadata: `preconditions`, `verification`, `min_mode` / `allowed_capabilities`, `version`, `rollback_tr`.
- Stale or repeatedly failing skills are automatically flagged `needs_revalidation` or `deprecated`.
- Skills are strictly advisory guides; they NEVER grant permissions or bypass `PermissionGate` / Polkit / Portal.
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any

from .bundled_skills import (
    BundledSkillLibrary,
    MANDATORY_CORE_SLUGS,
    USER_SKILL_CATEGORIES,
    build_skill_plain_fields,
)
from ..time_format import TURKEY_TZ
from .env_adapter import EnvironmentProfile
from .store import GENERIC_WORKFLOW_STEMS, LearningStore, obsolete_method
from .turkish_nlp import normalize_turkish_text, tokenize_turkish, turkish_light_stem

_LEARNED_SKILL_DOMAIN_ANCHORS: dict[str, frozenset[str]] = {
    "kde": frozenset({
        "kde", "plasma", "kwin", "tema", "panel", "widget", "duvar", "renk", "simge", "ikon",
        "masaustu", "gorunum", "ozellestir", "kisayol", "cubuk", "dekorasyon", "breeze", "obsidian", "kscreen",
    }),
    "desktop": frozenset({
        "pencere", "ekran", "masaustu", "tikla", "uygulama", "klavye", "imlec", "fare", "kapat",
        "odak", "buton", "dugme", "menu", "arayuz", "pano", "kwrite", "kate", "dolphin", "kcalc",
        "steam", "discord", "firefox", "brave", "editor",
    }),
    "office": frozenset({
        "belge", "docx", "pdf", "xlsx", "ods", "csv", "tablo", "sunum", "slayt", "pptx", "odp",
        "libreoffice", "onlyoffice", "ofis", "donustur", "yazdir", "toplanti", "tutanak",
    }),
    "packages": frozenset({
        "paket", "pacman", "flatpak", "aur", "yay", "paru", "kur", "kurulum", "kaldir",
        "guncelle", "guncelleme", "depo", "yazilim", "surum", "github", "release", "derle", "appimage",
    }),
    "audio": frozenset({
        "ses", "mikrofon", "hoparlor", "kulaklik", "pipewire", "wireplumber", "alsa", "pulseaudio",
        "sessiz", "mute", "sesim", "kayit",
    }),
    "browser": frozenset({
        "tarayici", "site", "sayfa", "forum", "onizleme", "url", "link", "web", "internet",
        "html", "css", "sekme", "form", "yukle",
    }),
    "research": frozenset({
        "arastir", "kaynak", "rapor", "internet", "web", "haber", "surum", "karsilastir",
        "analiz", "makale", "rehber", "video",
    }),
    "files": frozenset({
        "dosya", "klasor", "dizin", "cop", "arsiv", "zip", "tar", "rar", "yedek", "tasi",
        "kopyala", "disk", "tarama", "guvenlik", "rapor", "md", "html", "txt", "json", "csv", "kod", "betik",
    }),
}


def _learned_skill_domain(sk: dict[str, Any]) -> str:
    slug = str(sk.get("slug") or "").strip().lower()
    for prefix, dom in (
        ("kde_", "kde"),
        ("desktop_", "desktop"),
        ("clipboard_", "desktop"),
        ("interaction_", "desktop"),
        ("office_", "office"),
        ("packages_", "packages"),
        ("audio_", "audio"),
        ("browser_", "browser"),
        ("research_", "research"),
        ("files_", "files"),
    ):
        if slug.startswith(prefix):
            return dom
    caps = [str(c).strip().lower() for c in (sk.get("allowed_capabilities") or []) if str(c).strip()]
    for c in caps:
        fam = c.split(".", 1)[0]
        if fam in _LEARNED_SKILL_DOMAIN_ANCHORS:
            return fam
    return ""

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,47}$")
_ALLOWED_MODES = frozenset({"advice", "root"})
_FORBIDDEN_CAP_TOKENS = (
    "polkit",
    "sudo",
    "bypass",
    "permission_gate",
    "security_policy",
    "disable_guardian",
)


def usage_line(skill: dict[str, Any]) -> str:
    """Success rate from counted uses, last use and where the skill comes from; empty for one that was never used."""
    good, bad = int(skill.get("success_count") or 0), int(skill.get("failure_count") or 0)
    parts = [f"Başarı %{round(100 * good / (good + bad))} ({good}/{good + bad} kullanım)"] if good + bad else []
    if last := float(skill.get("last_used_at") or 0.0):
        parts.append("Son kullanım " + datetime.fromtimestamp(last, TURKEY_TZ).strftime("%d.%m.%Y"))
    if skill.get("origin") == "learned":
        parts.append("Kaynak: doğrulanmış görevler")
    return " · ".join(parts)


class SkillCompiler:
    """Compiles, verifies, matches, and lifecycle-manages reusable procedural skills (learned + bundled)."""

    def __init__(
        self,
        store: LearningStore,
        *,
        skills_root: Path | None = None,
        bundled: BundledSkillLibrary | None = None,
        env_profile: EnvironmentProfile | None = None,
    ) -> None:
        self.store = store
        self.skills_root = Path(skills_root or (store.learning_dir / "skills"))
        self.skills_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._bundled = bundled
        self._env_profile = env_profile

    @property
    def bundled(self) -> BundledSkillLibrary:
        if self._bundled is None:
            self._bundled = BundledSkillLibrary(
                env_profile=self._env_profile,
                guard=self.store.guard,
            )
        return self._bundled

    @bundled.setter
    def bundled(self, value: BundledSkillLibrary) -> None:
        self._bundled = value

    def _skill_file(self, slug: str) -> Path:
        return self.skills_root / slug / "SKILL.md"

    def _render_skill_markdown(
        self,
        *,
        slug: str,
        title_tr: str,
        description_tr: str,
        min_mode: str,
        allowed_capabilities: list[str],
        parameters_schema: dict[str, Any],
        preconditions: list[str],
        verification: list[str],
        rollback_tr: str,
        steps_markdown: str,
        version: int,
        provider_origin: str,
    ) -> str:
        pre_lines = "\n".join(f"- {p}" for p in (preconditions or ["Hedef uygulama veya araç erişilebilir olmalı."]))
        ver_lines = "\n".join(f"- {v}" for v in (verification or ["Sonuç çıktı/durum kontrolüyle doğrulanmalı."]))
        caps_csv = ", ".join(allowed_capabilities)
        schema_json = json.dumps(parameters_schema or {}, ensure_ascii=False, indent=2)
        rb_text = rollback_tr.strip() or "Salt okunur veya geri alınabilir adım; değişiklik yapıldıysa önceki duruma dön."
        return (
            "---\n"
            f"slug: {slug}\n"
            f"title_tr: {title_tr}\n"
            f"version: {version}\n"
            f"min_mode: {min_mode}\n"
            f"allowed_capabilities: [{caps_csv}]\n"
            f"provider_origin: {provider_origin}\n"
            f"os_fingerprint: {self.store.os_fingerprint}\n"
            "---\n\n"
            f"# {title_tr}\n\n"
            f"{description_tr}\n\n"
            "## Önkoşullar\n"
            f"{pre_lines}\n\n"
            "## Adımlar\n"
            f"{steps_markdown.strip()}\n\n"
            "## Doğrulama Kriterleri\n"
            f"{ver_lines}\n\n"
            "## İzin ve Güvenlik Sınırı\n"
            f"- En düşük çalışma modu: `{min_mode}`\n"
            f"- İzinli yetenekler: `{caps_csv or 'salt-okunur'}`\n"
            "- Bu beceri yalnızca yol göstericidir; tüm Güvenlik Anayasası, Polkit ve Portal kurallarına tabidir.\n\n"
            "## Geri Alma (Rollback)\n"
            f"{rb_text}\n\n"
            "## Parametre Şeması\n"
            "```json\n"
            f"{schema_json}\n"
            "```\n"
        )

    def create_candidate_skill(
        self,
        *,
        slug: str,
        title_tr: str,
        description_tr: str,
        steps_markdown: str,
        min_mode: str = "advice",
        allowed_capabilities: list[str] | None = None,
        parameters_schema: dict[str, Any] | None = None,
        preconditions: list[str] | None = None,
        verification: list[str] | None = None,
        rollback_tr: str = "",
        provider_origin: str = "shared",
        auto_activate: bool = False,
        verified_success_count: int = 3,
    ) -> dict[str, Any]:
        if not self.store.get_settings()["enabled"]:
            return {"ok": False, "reason": "Öğrenme kapalı."}
        clean_slug = str(slug or "").strip().lower()
        if not _SLUG_RE.match(clean_slug):
            return {"ok": False, "reason": "Geçersiz beceri kısa adı (yalnız küçük harf, rakam, - ve _)."}
        mode = str(min_mode or "advice").strip().lower()
        if mode not in _ALLOWED_MODES:
            return {"ok": False, "reason": "Geçersiz izin modu."}
        if int(verified_success_count) < 3:
            return {"ok": False, "reason": "Beceri adayı oluşturmak için en az 3 doğrulanmış başarı gerekir."}

        caps = [re.sub(r"[^A-Za-z0-9_.\-]", "", str(c)) for c in (allowed_capabilities or []) if str(c).strip()]
        pre_list = [str(p).strip()[:200] for p in (preconditions or []) if str(p).strip()]
        ver_list = [str(v).strip()[:200] for v in (verification or []) if str(v).strip()]

        # Inspect every text field through LearningSecurityGuard
        combined = " ".join([title_tr, description_tr, steps_markdown, rollback_tr, *pre_list, *ver_list])
        verdict = self.store.guard.inspect_text(combined, max_len=4000)
        if not verdict.allowed:
            return {"ok": False, "blocked_security": True, "reason": verdict.reason}

        v_title = self.store.guard.inspect_text(title_tr, max_len=140).sanitized_text
        v_desc = self.store.guard.inspect_text(description_tr, max_len=360).sanitized_text
        v_rb = self.store.guard.inspect_text(rollback_tr, max_len=320).sanitized_text if rollback_tr else ""

        now = time.time()
        with self.store._lock:
            if self.store._conn.execute("SELECT 1 FROM deleted_tombstones WHERE content_hash = ?", (f"skill:{clean_slug}",)).fetchone():
                return {"ok": False, "tombstone_blocked": True, "reason": "Kullanıcının sildiği beceri kendiliğinden geri gelmez."}
            existing = self.store._conn.execute(
                "SELECT version, success_count FROM learned_skills WHERE slug = ?",
                (clean_slug,),
            ).fetchone()
            next_ver = int(existing["version"]) + 1 if existing is not None else 1
            succ_cnt = max(int(verified_success_count), int(existing["success_count"]) if existing else 0)

        md_text = self._render_skill_markdown(
            slug=clean_slug,
            title_tr=v_title,
            description_tr=v_desc,
            min_mode=mode,
            allowed_capabilities=caps,
            parameters_schema=parameters_schema or {},
            preconditions=pre_list,
            verification=ver_list,
            rollback_tr=v_rb,
            steps_markdown=steps_markdown,
            version=next_ver,
            provider_origin=provider_origin or "shared",
        )
        raw_bytes = md_text.encode("utf-8")
        sha, mac = self.store.guard.sign_bytes(raw_bytes)

        skill_path = self._skill_file(clean_slug)
        skill_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(skill_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, raw_bytes)
            os.fsync(fd)
        finally:
            os.close(fd)

        # Safe automatic activation for verified advisory skills (no permission expansion ever):
        # requires >= 3 verified clean successes, passing LearningSecurityGuard, valid mode, and HMAC signing.
        has_forbidden_cap = any(
            tok in str(c or "").casefold()
            for c in caps
            for tok in ("polkit", "sudo", "bypass", "permission_gate", "security_policy", "disable_guardian")
        )
        status = "active" if (auto_activate and not has_forbidden_cap and int(verified_success_count) >= 3) else "candidate"
        with self.store._lock:
            with self.store._conn:
                self.store._conn.execute(
                    """
                    INSERT OR REPLACE INTO learned_skills(
                        slug, title_tr, description_tr, skill_path, min_mode,
                        allowed_capabilities_json, parameters_schema_json,
                        preconditions_json, verification_json, rollback_tr,
                        version, status, sha256, hmac_sig, success_count,
                        failure_count, consecutive_failures, confidence,
                        provider_origin, os_fingerprint, needs_revalidation,
                        revalidation_reason_tr, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0.85, ?, ?, 0, '', ?, ?)
                    """,
                    (
                        clean_slug, v_title, v_desc, str(skill_path), mode,
                        json.dumps(caps, ensure_ascii=False),
                        json.dumps(parameters_schema or {}, ensure_ascii=False),
                        json.dumps(pre_list, ensure_ascii=False),
                        json.dumps(ver_list, ensure_ascii=False),
                        v_rb, next_ver, status, sha, mac, succ_cnt,
                        provider_origin or "shared", self.store.os_fingerprint, now, now,
                    ),
                )
        return {
            "ok": True,
            "slug": clean_slug,
            "version": next_ver,
            "status": status,
            "sha256": sha,
            "path": str(skill_path),
        }

    def verify_skill_integrity(self, slug: str) -> dict[str, Any]:
        with self.store._lock:
            row = self.store._conn.execute("SELECT * FROM learned_skills WHERE slug = ?", (slug,)).fetchone()
        if row is None:
            return {"ok": False, "reason": "Beceri bulunamadı."}
        p = Path(row["skill_path"])
        if not p.is_file() or p.is_symlink():
            self._mark_tampered(slug, "Beceri dosyası eksik veya simgesel bağlantı.")
            return {"ok": False, "tampered": True, "reason": "Beceri dosyası bulunamadı veya geçersiz."}
        raw = p.read_bytes()
        if not self.store.guard.verify_bytes(raw, row["sha256"], row["hmac_sig"]):
            self._mark_tampered(slug, "SHA-256 / HMAC imza doğrulaması başarısız; yetkisiz değişiklik algılandı.")
            return {"ok": False, "tampered": True, "reason": "Beceri dosyasında yetkisiz değişiklik algılandı ve devre dışı bırakıldı."}
        text = raw.decode("utf-8", errors="replace")
        verdict = self.store.guard.inspect_text(text, max_len=6000)
        if not verdict.allowed:
            self._mark_tampered(slug, verdict.reason)
            return {"ok": False, "tampered": True, "reason": verdict.reason}
        return {"ok": True, "tampered": False, "content_md": text, "row": dict(row)}

    def _mark_tampered(self, slug: str, reason: str) -> None:
        with self.store._lock:
            with self.store._conn:
                self.store._conn.execute(
                    "UPDATE learned_skills SET status='tampered', needs_revalidation=1, revalidation_reason_tr=?, updated_at=? WHERE slug=?",
                    (reason[:240], time.time(), slug),
                )

    def approve_skill(self, slug: str) -> dict[str, Any]:
        chk = self.verify_skill_integrity(slug)
        if not chk.get("ok"):
            return {"ok": False, "reason": chk.get("reason", "Bütünlük doğrulanamadı.")}
        with self.store._lock:
            with self.store._conn:
                self.store._conn.execute(
                    "UPDATE learned_skills SET status='active', needs_revalidation=0, revalidation_reason_tr='', consecutive_failures=0, updated_at=? WHERE slug=?",
                    (time.time(), slug),
                )
        return {"ok": True, "slug": slug, "status": "active"}

    def is_mandatory_core_slug(self, slug: str) -> bool:
        return str(slug or "").strip().lower() in MANDATORY_CORE_SLUGS

    def is_bundled_slug(self, slug: str) -> bool:
        return self.bundled.get_raw(slug) is not None

    def set_skill_enabled(self, slug: str, enabled: bool) -> bool:
        clean = str(slug or "").strip().lower()
        if self.is_mandatory_core_slug(clean):
            return bool(enabled)
        if self.is_bundled_slug(clean):
            ok = self.store.set_bundled_skill_enabled(clean, bool(enabled))
            # Sync any evolved override row if present
            with self.store._lock:
                row = self.store._conn.execute(
                    "SELECT slug, status FROM learned_skills WHERE slug=? AND provider_origin='bundled_evolved'",
                    (clean,),
                ).fetchone()
                if row is not None and row["status"] != "tampered":
                    with self.store._conn:
                        self.store._conn.execute(
                            "UPDATE learned_skills SET status=?, updated_at=? WHERE slug=?",
                            ("active" if enabled else "disabled", time.time(), clean),
                        )
            return ok
        if enabled:
            chk = self.verify_skill_integrity(clean)
            if not chk.get("ok"):
                return False
        new_st = "active" if enabled else "disabled"
        with self.store._lock:
            with self.store._conn:
                cur = self.store._conn.execute(
                    "UPDATE learned_skills SET status=?, updated_at=? WHERE slug=? AND status <> 'tampered'",
                    (new_st, time.time(), clean),
                )
                return cur.rowcount > 0

    def record_skill_outcome(self, slug: str, *, succeeded: bool, reason: str = "") -> dict[str, Any]:
        """Track skill execution success/failure; automatically re-evaluate stale or failing skills."""
        clean = str(slug or "").strip().lower()
        if self.is_bundled_slug(clean):
            res = self.store.record_bundled_skill_outcome(clean, succeeded=succeeded)
            # Also update evolved override row if one exists
            with self.store._lock:
                evo_row = self.store._conn.execute(
                    "SELECT slug FROM learned_skills WHERE slug=? AND provider_origin='bundled_evolved'",
                    (clean,),
                ).fetchone()
            if evo_row is None:
                return res
        with self.store._lock:
            row = self.store._conn.execute("SELECT * FROM learned_skills WHERE slug = ?", (clean,)).fetchone()
            if row is None:
                return {"ok": False, "reason": "Beceri bulunamadı."}
            succ = int(row["success_count"]) + (1 if succeeded else 0)
            fail = int(row["failure_count"]) + (0 if succeeded else 1)
            consec_fail = 0 if succeeded else (int(row["consecutive_failures"]) + 1)
            conf = round(max(0.05, min(0.99, (succ + 1.0) / (succ + fail + 2.0))), 4)
            os_changed = not self.store.os_fingerprint_matches(row["os_fingerprint"])
            needs_reval = bool(os_changed or consec_fail >= 2 or conf < 0.55)
            new_status = row["status"]
            reval_reason = ""
            if consec_fail >= 3 or (fail >= 3 and conf < 0.45):
                new_status = "deprecated"
                reval_reason = reason[:200] or f"Arka arkaya {consec_fail} başarısız deneme nedeniyle güncelliğini yitirdi."
            elif needs_reval:
                reval_reason = reason[:200] or (
                    "Sistem sürümü değiştiği için yeniden doğrulama gerekiyor."
                    if os_changed else "Son denemelerde hata görüldü; yeniden değerlendirilmeli."
                )
            with self.store._conn:
                self.store._conn.execute(
                    """
                    UPDATE learned_skills
                    SET success_count=?, failure_count=?, consecutive_failures=?, confidence=?, last_used_at=?,
                        status=?, needs_revalidation=?, revalidation_reason_tr=?, updated_at=?
                    WHERE slug=?
                    """,
                    (succ, fail, consec_fail, conf, time.time(), new_status, 1 if needs_reval else 0, reval_reason, time.time(), clean),
                )
        return {
            "ok": True,
            "slug": clean,
            "status": new_status,
            "confidence": conf,
            "needs_revalidation": needs_reval,
            "revalidation_reason_tr": reval_reason,
        }

    def evolve_bundled_skill(
        self,
        slug: str,
        *,
        improved_steps_markdown: str,
        reason_tr: str,
        new_capabilities: list[str] | None = None,
        description_tr: str = "",
        rollback_tr: str = "",
        verified_evidence_count: int = 2,
    ) -> dict[str, Any]:
        """Safely evolve a bundled skill from verified user experience or autonomous research.

        Security invariants:
        - NEVER modifies the packaged catalog file on disk.
        - NEVER downgrades `min_mode` (a `root` bundled skill stays `root`).
        - NEVER adds forbidden privilege-escalation capabilities.
        - Passes `LearningSecurityGuard` and signs the evolved `SKILL.md` with SHA-256 + profile HMAC.
        - Always reversible in one click via `reset_bundled_skill(slug)`.
        """
        if not self.store.get_settings()["enabled"]:
            return {"ok": False, "reason": "Öğrenme kapalı."}
        clean = str(slug or "").strip().lower()
        raw = self.bundled.get_raw(clean)
        if raw is None:
            return {"ok": False, "reason": "Geliştirilecek hazır beceri bulunamadı."}
        if int(verified_evidence_count) < 2:
            return {"ok": False, "reason": "Hazır beceriyi geliştirmek için en az 2 doğrulanmış kanıt gerekir."}

        base_caps = list(raw.get("allowed_capabilities") or [])
        merged_caps = list(dict.fromkeys(
            [re.sub(r"[^A-Za-z0-9_.\-]", "", str(c)) for c in (base_caps + list(new_capabilities or [])) if str(c).strip()]
        ))
        if any(tok in c.casefold() for c in merged_caps for tok in _FORBIDDEN_CAP_TOKENS):
            return {"ok": False, "blocked_security": True, "reason": "Yetki genişleten yetenek beceri geliştirmesinde yasaktır."}

        v_reason = self.store.guard.inspect_text(reason_tr, max_len=240)
        if not v_reason.allowed:
            return {"ok": False, "blocked_security": True, "reason": v_reason.reason}

        adapted = self.bundled.adapt_skill(raw)
        final_desc = description_tr.strip() or adapted["description_tr"]
        final_rb = rollback_tr.strip() or adapted["rollback_tr"]
        res = self.create_candidate_skill(
            slug=clean,
            title_tr=adapted["title_tr"],
            description_tr=final_desc,
            steps_markdown=improved_steps_markdown,
            min_mode=adapted["min_mode"],  # Strict: NEVER downgrade bundled min_mode
            allowed_capabilities=merged_caps[:max(8, len(base_caps))],  # a new step never pushes out a packaged one
            preconditions=adapted.get("preconditions") or [],
            verification=adapted.get("verification") or [],
            rollback_tr=final_rb,
            provider_origin="bundled_evolved",
            auto_activate=True,
            verified_success_count=max(3, int(verified_evidence_count) + 1),
        )
        if res.get("ok"):
            self.store.mark_bundled_skill_evolved(clean, reason_tr=v_reason.sanitized_text)
            res["evolved"] = True
            res["evolved_reason_tr"] = v_reason.sanitized_text
        return res

    def reset_bundled_skill(self, slug: str) -> dict[str, Any]:
        """Revert an evolved bundled skill back to its clean packaged default."""
        clean = str(slug or "").strip().lower()
        if not self.is_bundled_slug(clean):
            return {"ok": False, "reason": "Bu beceri hazır kütüphaneye ait değil."}
        self.delete_skill(clean, for_good=False)
        self.store.clear_bundled_skill_evolution(clean)
        self.store.set_bundled_skill_enabled(clean, True)
        return {"ok": True, "slug": clean}

    def delete_skill(self, slug: str, *, for_good: bool = True) -> bool:
        """`for_good`: the user does not want it; the same work done again must not bring it back."""
        clean = str(slug or "").strip().lower()
        if self.is_mandatory_core_slug(clean):
            return False
        with self.store._lock:
            row = self.store._conn.execute("SELECT skill_path FROM learned_skills WHERE slug = ?", (clean,)).fetchone()
            if row is None:
                return False
            with self.store._conn:
                self.store._conn.execute("DELETE FROM learned_skills WHERE slug = ?", (clean,))
                if for_good:
                    self.store._conn.execute("INSERT OR REPLACE INTO deleted_tombstones(content_hash, deleted_at) VALUES (?, ?)",
                                             (f"skill:{clean}", time.time()))
        p = Path(row["skill_path"])
        try:
            if p.parent.is_dir() and p.parent.parent.resolve() == self.skills_root.resolve():
                shutil.rmtree(p.parent, ignore_errors=True)
        except OSError:
            pass
        return True

    def _evolved_bundled_map(self) -> dict[str, dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM learned_skills WHERE provider_origin = 'bundled_evolved'"
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            chk = self.verify_skill_integrity(r["slug"])
            if not chk.get("ok"):
                continue
            out[str(r["slug"])] = {
                "slug": r["slug"],
                "title_tr": r["title_tr"],
                "description_tr": r["description_tr"],
                "allowed_capabilities": json.loads(r["allowed_capabilities_json"] or "[]"),
                "rollback_tr": r["rollback_tr"],
                "version": max(2, int(r["version"]) + 1),
                "status": r["status"],
                "integrity_ok": True,
                "success_count": int(r["success_count"]),
                "failure_count": int(r["failure_count"]),
                "content_md": chk.get("content_md", ""),
                "updated_at": float(r["updated_at"]),
            }
        return out

    def list_bundled_skills(
        self,
        *,
        only_active: bool = False,
        category: str = "",
        profile: EnvironmentProfile | None = None,
    ) -> list[dict[str, Any]]:
        states = self.store.get_bundled_skill_states()
        evolved = self._evolved_bundled_map()
        return self.bundled.list_adapted(
            profile=profile,
            states_by_slug=states,
            evolved_by_slug=evolved,
            only_active=only_active,
            category=category,
        )

    def read_skill_content(self, slug: str, *, allow_candidate: bool = False) -> dict[str, Any]:
        clean = str(slug or "").strip().lower()
        if self.is_bundled_slug(clean):
            raw = self.bundled.get_raw(clean)
            if raw is None:
                return {"ok": False, "reason": "Beceri bulunamadı."}
            states = self.store.get_bundled_skill_states()
            evolved = self._evolved_bundled_map()
            sk = self.bundled.adapt_skill(raw, state=states.get(clean), evolved_override=evolved.get(clean))
            if not allow_candidate and sk["status"] != "active":
                return {"ok": False, "reason": "Hazır beceri şu an kapalı."}
            return {
                "ok": True,
                "slug": clean,
                "title_tr": sk["title_tr"],
                "version": int(sk["version"]),
                "min_mode": sk["min_mode"],
                "origin": "bundled",
                "is_bundled": True,
                "is_evolved": bool(sk["is_evolved"]),
                "category": sk["category"],
                "category_tr": sk["category_tr"],
                "verified_on_current_os": bool(sk["verified_on_current_os"]),
                "verification_badge_tr": sk["verification_badge_tr"],
                "allowed_capabilities": sk["allowed_capabilities"],
                "preconditions": sk["preconditions"],
                "verification": sk["verification"],
                "rollback_tr": sk["rollback_tr"],
                "content_md": sk["content_md"],
            }
        chk = self.verify_skill_integrity(clean)
        if not chk.get("ok"):
            return {"ok": False, "reason": chk.get("reason", "Beceri doğrulanamadı.")}
        row = chk["row"]
        allowed_st = ("active", "candidate", "disabled", "deprecated") if allow_candidate else ("active",)
        if row["status"] not in allowed_st:
            st_map = {
                "active": "Etkin",
                "candidate": "Onay bekliyor",
                "disabled": "Kapalı",
                "deprecated": "Güncelliğini yitirdi",
                "tampered": "Bütünlüğü bozuldu",
            }
            st_tr = st_map.get(str(row["status"]), "Etkin değil")
            return {"ok": False, "reason": f"Beceri şu an etkin değil (durum: {st_tr})."}
        return {
            "ok": True,
            "slug": clean,
            "title_tr": row["title_tr"],
            "version": int(row["version"]),
            "min_mode": row["min_mode"],
            "origin": "learned",
            "is_bundled": False,
            "is_evolved": False,
            "allowed_capabilities": json.loads(row["allowed_capabilities_json"] or "[]"),
            "preconditions": json.loads(row["preconditions_json"] or "[]"),
            "verification": json.loads(row["verification_json"] or "[]"),
            "rollback_tr": row["rollback_tr"],
            "content_md": chk["content_md"],
        }

    def list_skills(self, *, only_active: bool = False, include_bundled: bool = False) -> list[dict[str, Any]]:
        if getattr(self.store, "_closed", False):
            return []
        sql = "SELECT * FROM learned_skills WHERE provider_origin <> 'bundled_evolved'"
        if only_active:
            sql += " AND status = 'active'"
        sql += " ORDER BY updated_at DESC"
        with self.store._lock:
            if getattr(self.store, "_closed", False):
                return []
            rows = self.store._conn.execute(sql).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            chk = self.verify_skill_integrity(r["slug"])
            integrity_ok = bool(chk.get("ok"))
            os_drifted = not self.store.os_fingerprint_matches(r["os_fingerprint"])
            item = {
                "slug": r["slug"],
                "title_tr": r["title_tr"],
                "description_tr": r["description_tr"],
                "skill_path": r["skill_path"],
                "min_mode": r["min_mode"],
                "allowed_capabilities": json.loads(r["allowed_capabilities_json"] or "[]"),
                "parameters_schema": json.loads(r["parameters_schema_json"] or "{}"),
                "preconditions": json.loads(r["preconditions_json"] or "[]"),
                "verification": json.loads(r["verification_json"] or "[]"),
                "rollback_tr": r["rollback_tr"],
                "version": int(r["version"]),
                "status": r["status"] if integrity_ok else "tampered",
                "integrity_ok": integrity_ok,
                "success_count": int(r["success_count"]),
                "failure_count": int(r["failure_count"]),
                "consecutive_failures": int(r["consecutive_failures"]),
                "confidence": float(r["confidence"]),
                "provider_origin": r["provider_origin"],
                "origin": "learned",
                "is_bundled": False,
                "is_evolved": False,
                "category": "learned",
                "category_tr": "Sonradan Öğrenilen",
                "execution_mode": "ai_assisted",
                "execution_mode_tr": "Yapay Zekâ Destekli",
                "verified_on_current_os": not os_drifted,
                "verification_badge_tr": "Gerçek kullanımda öğrenildi",
                "os_fingerprint": r["os_fingerprint"],
                "needs_revalidation": bool(r["needs_revalidation"]) or os_drifted,
                "revalidation_reason_tr": r["revalidation_reason_tr"] or (
                    "Sistem sürümü değişti — yeniden doğrula" if os_drifted else ""
                ),
                "created_at": float(r["created_at"]),
                "updated_at": float(r["updated_at"]),
                "last_used_at": float(r["last_used_at"] or 0.0),
            }
            item.update(build_skill_plain_fields(item))
            out.append(item)
        if include_bundled:
            out.extend(self.list_bundled_skills(only_active=only_active))
        return out

    def list_core_skills(self) -> list[dict[str, Any]]:
        """Return the 10 mandatory core skills (never deletable by automatic or manual cleanup)."""
        return self.bundled.list_core_skills()

    def list_skills_by_category(
        self,
        *,
        only_active: bool = False,
        search_query: str = "",
        bundled: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Group mandatory core + bundled + learned skills into the 6 plain-Turkish user categories."""
        sq = str(search_query or "").strip().casefold()
        all_items: list[dict[str, Any]] = []
        all_items.extend(self.list_core_skills())
        all_items.extend(self.list_bundled_skills(only_active=only_active) if bundled is None else bundled)
        all_items.extend(self.list_skills(only_active=only_active, include_bundled=False))

        buckets: dict[str, list[dict[str, Any]]] = {k: [] for k, _ in USER_SKILL_CATEGORIES}
        for sk in all_items:
            if sq:
                hay = (
                    f"{sk.get('title_tr', '')} {sk.get('plain_summary_tr', '')} "
                    f"{sk.get('example_command_tr', '')} {sk.get('user_category_tr', '')} "
                    f"{sk.get('slug', '')}"
                ).casefold()
                if sq not in hay:
                    continue
            sk["usage_tr"] = usage_line(sk)
            ck = str(sk.get("user_category_key") or "personal_skills")
            if ck not in buckets:
                ck = "personal_skills"
            buckets[ck].append(sk)

        out: list[dict[str, Any]] = []
        for ck, label in USER_SKILL_CATEGORIES:
            items = buckets[ck]
            # QML reads category_key / category_label_tr / items; key/label_tr/skills
            # stay for existing Python callers.
            out.append({
                "key": ck,
                "label_tr": label,
                "count": len(items),
                "skills": items,
                "category_key": ck,
                "category_label_tr": label,
                "items": items,
            })
        return out

    def match_skills_for_query(
        self,
        query: str,
        *,
        limit: int = 3,
        include_bundled: bool = True,
    ) -> list[dict[str, Any]]:
        from .bundled_skills import _distinct_stems, _informative_tokens
        raw_q_toks = _informative_tokens(set(tokenize_turkish(query)))
        if not raw_q_toks:
            return []
        q_toks = {
            t for t in raw_q_toks
            if t not in GENERIC_WORKFLOW_STEMS and turkish_light_stem(t) not in GENERIC_WORKFLOW_STEMS
        }
        q_anchor_pool = raw_q_toks | {turkish_light_stem(t) for t in raw_q_toks}
        learned = self.list_skills(only_active=True, include_bundled=False)
        scored: list[tuple[float, dict[str, Any]]] = []
        seen_slugs: set[str] = set()
        for sk in learned:
            if not sk["integrity_ok"] or obsolete_method(sk["description_tr"]):
                continue
            domain = _learned_skill_domain(sk)
            anchors = _LEARNED_SKILL_DOMAIN_ANCHORS.get(domain)
            if anchors is not None and not (q_anchor_pool & anchors):
                continue
            blob = f"{sk['slug']} {sk['title_tr']} {sk['description_tr']} {' '.join(sk['allowed_capabilities'])}"
            s_toks = {
                t for t in tokenize_turkish(blob)
                if t not in GENERIC_WORKFLOW_STEMS and turkish_light_stem(t) not in GENERIC_WORKFLOW_STEMS
            }
            hits = len(_distinct_stems(q_toks & s_toks))
            if hits >= 2:  # requires >=2 distinct domain topic stems plus domain anchor
                penalty = 0.7 if sk["needs_revalidation"] else 1.0
                # Learned user-specific skills get a mild priority boost over generic bundled skills
                scored.append((hits * sk["confidence"] * penalty * 1.25, sk))
                seen_slugs.add(sk["slug"])
        if include_bundled:
            states = self.store.get_bundled_skill_states()
            evolved = self._evolved_bundled_map()
            bundled_hits = self.bundled.match_for_query(
                query,
                states_by_slug=states,
                evolved_by_slug=evolved,
                limit=max(4, int(limit) + 2),
            )
            for bsk in bundled_hits:
                if bsk["slug"] in seen_slugs:
                    continue
                scored.append((float(bsk.get("_match_score") or 1.0), bsk))
                seen_slugs.add(bsk["slug"])
        scored.sort(key=lambda x: x[0], reverse=True)
        return [x[1] for x in scored[: max(1, min(6, int(limit)))]]
