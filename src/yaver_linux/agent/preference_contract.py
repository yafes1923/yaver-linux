"""Yaver Linux — Birleşik Etkin Tercih Katmanı ve Kalıcı Görev Sözleşmesi (Genel Ajan Mimarisi).

Genel ilkeler (tüm görev türleri için ortak: belge, PDF, sunum, görsel, masaüstü, web/forum, geliştirme):
- İki veritabanındaki (`memory.sqlite3` + `learning.sqlite3`) ilgili kullanıcı tercihlerini tek bir
  etkin tercih katmanında birleştirir; mevcut kayıtları asla silmez veya bozmaz.
- Kişisel tercihler (`personal_preference`), öğrenilmiş yöntemler (`working_method`) ve doğrulanmış
  beceriler (`verified_skill`) kesin biçimde ayrılır.
- Çelişkili ve tekrarlanan kayıtlar yönetilir; güncel kullanıcı talimatı çelişen eski tercihe bu turda
  üstün gelir (eski kayıt veritabanından silinmez).
- Etkin kişisel tercihler, `CompletionLedger` tarafından izlenen somut kabul kriterlerine dönüştürülür
  ve konuşma bazında diskte (`0600`) saklanır; böylece kısa devam turları, sağlayıcı geçişi
  (Codex ↔ Gemini ACP), bağlam sıkışması ve yeniden başlatmada kriterler kaybolmaz.
- Güvenlik ve yetkilendirme sınırlarını asla genişletmez (yalnız kalite ve tercih uyumu).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any


@dataclass(frozen=True)
class ActivePreference:
    id: str
    source_db: str  # "memory" | "learning"
    category: str   # "personal_preference" | "working_method" | "verified_skill"
    text: str
    domain_tags: tuple[str, ...] = ()
    updated_at: float = 0.0
    overridden_by_current_turn: bool = False
    override_reason: str = ""


@dataclass(frozen=True)
class TaskContractCriterion:
    criterion_id: str
    kind: str  # "visual_language" | "heading_color" | "no_emoji" | "visual_layout" | "shell_preference" | "general_preference"
    description_tr: str
    source_pref_id: str = ""
    satisfied: bool = False
    evidence_tr: str = ""


@dataclass
class TaskContract:
    conversation_id: str
    goal_summary: str
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    personal_preferences: list[ActivePreference] = field(default_factory=list)
    working_methods: list[ActivePreference] = field(default_factory=list)
    verified_skills: list[ActivePreference] = field(default_factory=list)
    criteria: list[TaskContractCriterion] = field(default_factory=list)
    overridden_notes: list[str] = field(default_factory=list)

    def to_prompt_block(self, *, max_chars: int = 1400) -> str:
        """Build a concise, strictly separated, general-purpose pre-execution contract block."""
        lines: list[str] = []
        active_prefs = [p for p in self.personal_preferences if not p.overridden_by_current_turn]
        if not active_prefs and not self.working_methods and not self.verified_skills and not self.criteria:
            return ""

        lines.append(
            '<YAVER_TASK_CONTRACT trust="user_preferences_and_methods" '
            'note="Kişisel tercihler zorunlu kalite kriteridir; güncel talimat çelişen eski tercihe üstündür. '
            'Yetki sınırlarını genişletmez.">'
        )
        if active_prefs or any(c.kind in ("visual_coverage", "explicit_replace_draft", "target_preview") for c in self.criteria):
            lines.append("[ETKİN KULLANICI TERCİHLERİ VE İÇERİK KRİTERLERİ — GÖREV BAŞINDA PLANLA VE DOĞRULA]")
            for c in self.criteria:
                if c.kind in ("explicit_replace_draft", "target_preview"):
                    lines.append(f"- [açık-talimat] {c.description_tr[:260]}")
            for p in active_prefs[:5]:
                lines.append(f"- [tercih:{p.source_db}] {p.text[:220]}")
            for c in self.criteria:
                if c.kind == "visual_coverage":
                    lines.append(f"- [kapsam] {c.description_tr[:240]}")
            if any(c.kind.startswith("visual_") for c in self.criteria):
                lines.append(
                    "[GÖRSEL PLANLAMA VE AKTARIM] Kapsamlı teknik rehberlerde yüzeysel kısa taslak yazma; "
                    "her ana bölüm için derinlikli açıklama, gerçek komutlar ve doğrulanmış kaynak bağlantıları ekle. "
                    "Başlıkları forum/editörün desteklediği renkli ve kalın biçimle (XenForo/BBCode'da `[SIZE=5][B][COLOR=#0ea5e9]...[/COLOR][/B][/SIZE]`, emojisiz) yaz. "
                    "Üretmeden önce konunun kapsamına uygun görsel planı yap (1 bilgilendirici kapak + her ana teknik sütun için farklı stil/palet/türde bölüm görselleri); "
                    "tek tip şablonu tekrarlama, tüm görselleri konu sonunda toplama — ilgili bölümlerin arasına yerleştir. "
                    "Yerel dosya yükleme veya pano yapıştırma hedef editörde çalışmazsa aynı yöntemi tekrarlama; `media_transfer_image(path=..., mode='external_host')` ile "
                    "EXIF temizlenmiş doğrulanmış HTTPS `[IMG]...[/IMG]` üret ve gerçek önizlemede tüm görsellerin yüklendiğini doğrula."
                )
        if self.overridden_notes:
            lines.append("[BU TURDA GÜNCEL TALİMATLA GEÇERSİZ KILINAN ESKİ TERCİHLER]")
            for note in self.overridden_notes[:2]:
                lines.append(f"- {note[:160]}")
        head, lines = lines, []
        if self.working_methods:
            lines.append("[ÖĞRENİLMİŞ YÖNTEMLER]")
            for m in self.working_methods[:3]:
                lines.append(f"- [yöntem] {m.text[:200]}")
        if self.verified_skills:
            lines.append("[DOĞRULANMIŞ BECERİLER]")
            for sk in self.verified_skills[:3]:
                lines.append(f"- [beceri] {sk.text[:160]}")
        lines.append("</YAVER_TASK_CONTRACT>")

        # What the user taught comes last in the block; the long built-in guidance gives way first, never these lines.
        tail = "\n".join(lines)
        room = max_chars - len(tail) - 1
        body = "\n".join(head)
        if len(body) > room:
            body = body[: max(len(head[0]), room - 1)].rstrip() + "…"
        return f"{body}\n{tail}"


# General domain/attribute classifiers (NOT forum-only: applies to docs, PDF, slides, visuals, desktop, shell, etc.)
_VISUAL_OR_CONTENT_QUERY_RE = re.compile(
    r"(?i)\b(?:forum\w*|konu\w*|rehber\w*|makale\w*|belge\w*|rapor\w*|sunum\w*|slayt\w*|pdf\w*|"
    r"g[öo]rsel\w*|resim\w*|infografik\w*|[sş]ema\w*|diyagram\w*|poster\w*|kapak\w*|yaz[ıi]\w*|"
    r"taslak\w*|d[üu]zenle\w*|olu[sş]tur\w*|haz[ıi]rla\w*|yay[ıi]nla\w*|payla[sş]\w*|tht|turkhackteam)\b"
)
_LOOKS_UP_RE = re.compile(
    r"(?i)\b(?:ara|arat|arat[ıi]p|aray[ıi]p|bul|bulup|s[öo]yle\w*|listele\w*|g[öo]ster\w*|oku|okuyup|say|bak\w*|a[çc]|a[çc][ıi]p|"
    r"kontrol\s+et|incele\w*|hangi\w*|ka[çc]|nedir|neler|var\s+m[ıi])\b")
# "başlığını yaz" asks to be told something.
_TELLS_RE = re.compile(
    r"(?i)\b(?:ad[ıi]n[ıi]|adlar[ıi]n[ıi]|ismini|isimlerini|ba[sş]l[ıi][ğg][ıi]n[ıi]|ba[sş]l[ıi]klar[ıi]n[ıi]|say[ıi]s[ıi]n[ıi]|linkini|adresini|tarihini)\s+yaz\b")
# Anything that produces or changes content keeps the content preferences; a wish not to publish is not production.
_MAKES_CONTENT_RE = re.compile(
    r"(?i)\b(?:haz[ıi]rla\w*|olu[sş]tur\w*|[üu]ret\w*|tasarla\w*|d[üu]zenle\w*|d[üu]zelt\w*|ekle\w*|yerle[sş]tir\w*|[çc]iz\w*|"
    r"geni[sş]let\w*|g[üu]ncelle\w*|geli[sş]tir\w*|d[öo]n[üu][sş]t[üu]r\w*|[çc]evir\w*|yenile\w*|tamamla\w*|de[ğg]i[sş]tir\w*|"
    r"[öo]zetle\w*|payla[sş]|yay[ıi]nla|devam|yaz|yaz[ıi]p|yazar|yazal[ıi]m|yapal[ıi]m|yap|yap[ıi]p|"
    r"(?:konu|ba[sş]l[ıi]k|g[öo]nderi|rehber)(?:su|yu|[ıiuü]|y[ıi])?\s+a[çc]\w*|(?:rehber|rapor|sunum|pdf|makale|taslak)\s+(?:istiyorum|laz[ıi]m))\b")
_NAMES_PREFERENCES_RE = re.compile(r"(?i)\b(?:tercih\w*|hat[ıi]rl[ıi]yor\w*|haf[ıi]za\w*)\b")


def looks_up_only(query: str) -> bool:
    """The user wants something found, opened or read out, not written: how a guide should look does not matter here.

    2026-12-22: "konunun adını yaz" brought the whole guide layout into a forum search, which then went wrong."""
    q = str(query or "")
    if _NAMES_PREFERENCES_RE.search(q) or not (_LOOKS_UP_RE.search(q) or _TELLS_RE.search(q)):
        return False
    return not _MAKES_CONTENT_RE.search(_TELLS_RE.sub(" ", q))


_SHELL_OR_CMD_QUERY_RE = re.compile(
    r"(?i)\b(?:komut\w*|terminal\w*|kabuk|shell|bash|fish|zsh|paket\w*|pacman|systemd|script|betik)\b"
)
_PREF_VISUAL_LANG_TR_RE = re.compile(
    r"(?i)(?:t[üu]rk[çc]e.{0,45}(?:g[öo]rsel|resim|[sş]ema|diyagram|infografik)|"
    r"(?:g[öo]rsel|resim|[sş]ema|diyagram|infografik).{0,60}t[üu]rk[çc]e)"
)
_PREF_HEADING_COLOR_RE = re.compile(
    r"(?i)(?:ba[şs]l[ıi]k\w*.{0,35}ren[kg]\w*|renkli\s+ba[şs]l[ıi]k\w*)"
)
_PREF_NO_EMOJI_RE = re.compile(r"(?i)\b(?:emojisiz|emoji\s+kullanma\w*|emoji\s+olma\w*)\b")
_PREF_VISUAL_LAYOUT_RE = re.compile(
    r"(?i)(?:g[öo]rsel\w*.{0,45}(?:ayn[ıi]\s+boyut|dengeli|aralar[ıi]na|b[öo]l[üu]m)|"
    r"dengeli\s+yerle[sş]im|tutarl[ıi]\s+boyut|ilgili\s+b[öo]l[üu]mler)"
)
_PREF_VISUAL_DIVERSITY_RE = re.compile(
    r"(?i)(?:ilk\s+g[öo]rsel.{0,80}(?:kapsaml[ıi]|genel\s+bak[ıi][sş]|kapak)|"
    r"(?:sonraki|alt)\s+g[öo]rsel\w*.{0,80}(?:b[öo]l[üu]m|a[çc][ıi]klay[ıi]c[ıi]|benzer\s+olma|tek\s+tip)|"
    r"tek\s+tip\s+tasar[ıi]m\w*\s+olma|birbirine.{0,30}benzer\w*\s+olma)"
)
_PREF_SHELL_RE = re.compile(r"(?i)\b(?:fish\s+(?:kabu[ğk]\w*|shell)|komut\s+tercihi.{0,50}fish)\b")

# Explicit current-turn override detectors (current user instruction always wins over older standing preference)
_OVERRIDE_ENGLISH_VISUAL_RE = re.compile(
    r"(?i)\b(?:ingilizce\s+(?:g[öo]rsel|resim|[sş]ema|infografik|olsun)|english\s+(?:image|diagram|infographic|only))\b"
)
_OVERRIDE_NO_COLOR_RE = re.compile(
    r"(?i)\b(?:renksiz\s+(?:ba[şs]l[ıi]k|olsun)|siyah\s+beyaz\s+olsun|renk\s+kullanma\w*)\b"
)
_OVERRIDE_ALLOW_EMOJI_RE = re.compile(r"(?i)\b(?:bol\s+emoji|emoji\s+(?:ekle|kullan|olsun))\b")
_OVERRIDE_BASH_SHELL_RE = re.compile(r"(?i)\b(?:bash\s+(?:olarak|uyumlu|komutu|sözdizimi\w*)|posix\s+sh)\b")


def _norm_dedup_key(text: str) -> str:
    s = re.sub(r"[^a-z0-9çğıöşü]+", " ", str(text or "").casefold()).strip()
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:16]


def shares_topic(left: str, right: str) -> bool:
    """Use distinct domain concepts, ignoring generic workflow verbs and inflections."""
    from ..learning.store import GENERIC_WORKFLOW_STEMS
    from ..learning.turkish_nlp import _TR_STOPWORDS, tokenize_turkish, turkish_light_stem, expand_turkish_query_synonyms

    def concepts(text):
        out = set()
        for t in tokenize_turkish(text):
            if len(t) < 3 or t in _TR_STOPWORDS or t in GENERIC_WORKFLOW_STEMS:
                continue
            st = turkish_light_stem(t)
            if len(st) >= 3 and st not in _TR_STOPWORDS and st not in GENERIC_WORKFLOW_STEMS:
                out.add(st)
        return out

    left_terms = concepts(left)
    right_terms = concepts(right)
    direct = left_terms & right_terms
    # Also match mild Turkish vowel-suffix variants ("ozet" <-> "ozeti") as one shared concept.
    if len(direct) < 2:
        for lt in left_terms:
            if lt in direct or len(lt) < 4:
                continue
            for rt in right_terms:
                if rt in direct or len(rt) < 4:
                    continue
                if abs(len(lt) - len(rt)) <= 2 and (lt.startswith(rt) or rt.startswith(lt)):
                    direct.add(lt if len(lt) <= len(rt) else rt)
                    break
    if not direct:
        return False
    # A single cluster of synonyms does not constitute two distinct topics.
    related = {
        turkish_light_stem(t)
        for t in expand_turkish_query_synonyms(" ".join(sorted(right_terms - direct)))
        if turkish_light_stem(t) not in GENERIC_WORKFLOW_STEMS
    }
    return len(direct | (left_terms & related)) >= 2


def _preference_applies_to_query(pref_text: str, user_query: str) -> bool:
    """General relevance filter so personal preferences apply across matching domains without bloating greetings."""
    q = str(user_query or "").strip()
    if len(q) < 4:
        return False
    p = str(pref_text or "").strip()
    if not p:
        return False
    if _PREF_SHELL_RE.search(p):
        return bool(_SHELL_OR_CMD_QUERY_RE.search(q)) or shares_topic(p, q)
    if (
        _PREF_VISUAL_LANG_TR_RE.search(p)
        or _PREF_HEADING_COLOR_RE.search(p)
        or _PREF_NO_EMOJI_RE.search(p)
        or _PREF_VISUAL_LAYOUT_RE.search(p)
        or re.search(r"(?i)\b(?:forum\w*|rehber\w*|g[öo]rsel\w*|resim\w*|[sş]ema\w*|sunum\w*|pdf\w*|belge\w*)\b", p)
    ):
        return not looks_up_only(q) and (bool(_VISUAL_OR_CONTENT_QUERY_RE.search(q)) or shares_topic(p, q))
    # Factual personal facts (OS, DE, car) are not workflow formatting contracts
    if re.search(r"(?i)^(?:arabam|i[sş]letim\s+sistemi|masa[üu]st[üu]\s+ortam[ıi])\b", p):
        return False
    return False


def _check_current_turn_override(pref_text: str, user_query: str) -> str:
    if _PREF_VISUAL_LANG_TR_RE.search(pref_text) and _OVERRIDE_ENGLISH_VISUAL_RE.search(user_query):
        return "Güncel talimat İngilizce görsel istediği için Türkçe görsel tercihi bu turda devre dışı."
    if _PREF_HEADING_COLOR_RE.search(pref_text) and _OVERRIDE_NO_COLOR_RE.search(user_query):
        return "Güncel talimat renksiz biçim istediği için renkli başlık tercihi bu turda devre dışı."
    if _PREF_NO_EMOJI_RE.search(pref_text) and _OVERRIDE_ALLOW_EMOJI_RE.search(user_query):
        return "Güncel talimat emoji istediği için emojisiz tercihi bu turda devre dışı."
    if _PREF_SHELL_RE.search(pref_text) and _OVERRIDE_BASH_SHELL_RE.search(user_query):
        return "Güncel talimat bash/POSIX istediği için fish kabuğu tercihi bu turda devre dışı."
    return ""


_MULTI_SECTION_VISUAL_QUERY_RE = re.compile(
    r"(?i)(?:"
    r"(?:bölüm\w*\s+ara\w*|konu\s+boyunca|ilgili\s+bölüm\w*|açıklayıcı\s+görsel\w*|teknik\s+şema\w*|"
    r"ekran\s+görüntü\w*|slayt\w*|sunum\w*|"
    r"(?:kapsamlı|detaylı|profesyonel|derinlemesine)(?:[^.\n]{0,45})\b(?:rehber\w*|rapor\w*|belge\w*|pdf\w*|makale\w*|konu\w*|video\w*))|"
    r"(?:görsel\w*.*(?:şema|ekran|gif|kapak|yerleştir)|kapak.*(?:şema|görsel|ekran))"
    r")"
)

# General explicit current-turn directive: user explicitly authorizes clearing/deleting/replacing an existing draft
_EXPLICIT_CLEAR_DRAFT_RE = re.compile(
    r"(?i)(?:"
    r"(?:tasla[kğ]\w*|mevcut\s+(?:tasla[kğ]\w*|konu\w*|içeri[kğ]\w*)|eski\s+(?:tasla[kğ]\w*|konu\w*|içeri[kğ]\w*))[^.\n]{0,45}"
    r"\b(?:sil\b|temizle\b|kaldır\b|at\b|üzerine\s+yaz\b|değiştir\b)|"
    r"\b(?:sil|temizle|üzerine\s+yaz)\b[^.\n]{0,35}(?:tasla[kğ]\w*|eski\s+konu\w*)"
    r")"
)

# General explicit current-turn directive: user explicitly asks to verify a live/real preview in a target app/editor
_EXPLICIT_TARGET_PREVIEW_RE = re.compile(
    r"(?i)(?:"
    r"(?:gerçek|canlı|forumda\w*|editörde\w*|tarayıcıda\w*)[^.\n]{0,35}önizleme\w*[^.\n]{0,30}(?:doğrula\w*|kontrol\s+et\w*|bak\w*|incele\w*|gör\w*)|"
    r"önizleme\w*[^.\n]{0,30}(?:gerçek\w*|canlı\w*)[^.\n]{0,30}(?:doğrula\w*|kontrol\s+et\w*)"
    r")"
)


def _build_criteria_from_query(user_query: str) -> list[TaskContractCriterion]:
    """Derive general, non-fixed-count visual/media coverage and explicit current-turn directives
    directly from the user's request across all content types (forum, PDF, presentation, video, documents)."""
    q = str(user_query or "").strip()
    if len(q) < 12:
        return []
    out: list[TaskContractCriterion] = []
    if (_EXPLICIT_CLEAR_DRAFT_RE.search(q)
            and not re.search(r"(?i)\b(?:silme|koru|dokunma|değiştirme|temizleme|kaldırma|yazma)\w*|[?]", q)):
        out.append(
            TaskContractCriterion(
                criterion_id="query:explicit_replace_draft",
                kind="explicit_replace_draft",
                description_tr=(
                    "Taslağı değiştirmeden önce güncel talimatta açıkça sil/temizle/üzerine yaz isteği ve "
                    "hedefin kesinliğini doğrula. Alıntı, olumsuzluk veya belirsizlik yetki vermez. "
                    "Güvenlik ve onay sınırlarını koru."
                ),
                source_pref_id="query:current",
            )
        )
    if _EXPLICIT_TARGET_PREVIEW_RE.search(q):
        out.append(
            TaskContractCriterion(
                criterion_id="query:target_preview",
                kind="target_preview",
                description_tr=(
                    "Kullanıcı hedef ortamda gerçek önizlemenin doğrulanmasını açıkça istedi: "
                    "yalnız yerel dosya yazmakla yetinme; içeriği ve görselleri hedef editöre yerleştir, "
                    "gerçek önizlemeyi aç ve görsel olarak doğrula (yayınlama/gönderme yapma)."
                ),
                source_pref_id="query:current",
            )
        )
    if _VISUAL_OR_CONTENT_QUERY_RE.search(q) and _MULTI_SECTION_VISUAL_QUERY_RE.search(q):
        out.append(
            TaskContractCriterion(
                criterion_id="query:visual_coverage",
                kind="visual_coverage",
                description_tr=(
                    "İçeriğin kapsamına ve bölüm yapısına göre hangi bölümlerde özgün görsel/şema "
                    "(`media.generate_image`), gerçek ekran görüntüsü, güvenilir kaynak görseli (`web.search_images`) "
                    "veya uygunsa GIF gerektiğini kendin planla; yalnızca metin/ASCII veya tek şemayla yetinme ve "
                    "son çıktıda eksik görselli bölümleri bütünsel olarak tamamla."
                ),
                source_pref_id="query:current",
            )
        )
    return out


def _build_criteria_from_preferences(prefs: list[ActivePreference]) -> list[TaskContractCriterion]:
    criteria: list[TaskContractCriterion] = []
    seen_kinds: set[str] = set()
    for p in prefs:
        if p.overridden_by_current_turn:
            continue
        t = p.text
        if _PREF_VISUAL_LANG_TR_RE.search(t) and "visual_language" not in seen_kinds:
            seen_kinds.add("visual_language")
            criteria.append(
                TaskContractCriterion(
                    criterion_id="pref:visual_language_tr",
                    kind="visual_language",
                    description_tr="Şema ve yazılı görseller Türkçe olmalı (hazır İngilizce görsel yerine Türkçe üretim/kaynak kullan).",
                    source_pref_id=p.id,
                )
            )
        if _PREF_HEADING_COLOR_RE.search(t) and "heading_color" not in seen_kinds:
            seen_kinds.add("heading_color")
            criteria.append(
                TaskContractCriterion(
                    criterion_id="pref:heading_color",
                    kind="heading_color",
                    description_tr="Başlıklar hedef belgede/editörde gerçekten renkli ve gövde metninden ayrışır olmalı.",
                    source_pref_id=p.id,
                )
            )
        if _PREF_NO_EMOJI_RE.search(t) and "no_emoji" not in seen_kinds:
            seen_kinds.add("no_emoji")
            criteria.append(
                TaskContractCriterion(
                    criterion_id="pref:no_emoji",
                    kind="no_emoji",
                    description_tr="Anlatım emojisiz ve profesyonel olmalı.",
                    source_pref_id=p.id,
                )
            )
        if _PREF_VISUAL_LAYOUT_RE.search(t) and "visual_layout" not in seen_kinds:
            seen_kinds.add("visual_layout")
            criteria.append(
                TaskContractCriterion(
                    criterion_id="pref:visual_layout",
                    kind="visual_layout",
                    description_tr="Görseller tutarlı boyutta ve metnin ilgili bölümleri arasına dengeli yerleştirilmeli (sona yığılmamalı).",
                    source_pref_id=p.id,
                )
            )
        if _PREF_VISUAL_DIVERSITY_RE.search(t) and "visual_diversity" not in seen_kinds:
            seen_kinds.add("visual_diversity")
            criteria.append(
                TaskContractCriterion(
                    criterion_id="pref:visual_diversity",
                    kind="visual_diversity",
                    description_tr=(
                        "İlk görsel konuyu kısa bilgilerle kapsamlı tanıtan özgün kapak olmalı; "
                        "alt görseller ilgili bölümleri açıklamalı ve önceki görsellerle benzer tek tip tasarımlar üretilmemeli."
                    ),
                    source_pref_id=p.id,
                )
            )
        if _PREF_SHELL_RE.search(t) and "shell_preference" not in seen_kinds:
            seen_kinds.add("shell_preference")
            criteria.append(
                TaskContractCriterion(
                    criterion_id="pref:shell_fish",
                    kind="shell_preference",
                    description_tr="Linux komutları fish kabuğu sözdizimine uygun verilmeli.",
                    source_pref_id=p.id,
                )
            )
    return criteria


def _active_personal_note(row: dict[str, Any], conversation_id: str) -> bool:
    """Handle both UI and storage representations. Research cannot set preferences."""
    from ..memory_trust import scan_prompt_injection
    tier = row.get("trustTier", row.get("trust_tier"))
    scope = row.get("scopeType", row.get("scope_type")) or "global"
    if scope != "global" and not (scope == "conversation" and conversation_id
                                  and row.get("scopeId", row.get("scope_id")) == conversation_id):
        return False
    if (row.get("quarantined") or row.get("supersededBy") or row.get("superseded_by")
            or tier not in (None, "user_confirmed", "auto_extracted")):
        return False
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    start = row.get("validFrom") or row.get("valid_from")
    end = row.get("validUntil") or row.get("valid_until")
    if (start and str(start) > now) or (end and str(end) <= now):
        return False
    return not scan_prompt_injection(str(row.get("text") or "")).should_quarantine


def resolve_active_preferences(
    *,
    conversation_id: str,
    user_query: str,
    memory_notes: list[dict[str, Any]] | None = None,
    learning_lessons: list[dict[str, Any]] | None = None,
    skills: list[dict[str, Any]] | None = None,
) -> TaskContract:
    """Merge relevant active preferences from memory.sqlite3 + learning.sqlite3 cleanly without mutating DBs."""
    personal_raw: list[ActivePreference] = []
    methods_raw: list[ActivePreference] = []
    skills_raw: list[ActivePreference] = []
    overridden_notes: list[str] = []

    # 1. Personal preferences from memory.sqlite3
    for row in (memory_notes or []):
        txt = str(row.get("text") or "").strip()
        if not _active_personal_note(row, conversation_id):
            continue
        if not txt or not _preference_applies_to_query(txt, user_query):
            continue
        ov = _check_current_turn_override(txt, user_query)
        if ov:
            overridden_notes.append(ov)
        personal_raw.append(
            ActivePreference(
                id=f"mem:{row.get('id', '')}",
                source_db="memory",
                category="personal_preference",
                text=txt,
                updated_at=float(row.get("updated_ts") or 0.0),
                overridden_by_current_turn=bool(ov),
                override_reason=ov,
            )
        )

    # 2. User corrections & working methods from learning.sqlite3
    for les in (learning_lessons or []):
        kind = str(les.get("kind") or "working_method")
        txt = str(les.get("lesson_tr") or "").strip()
        if not txt:
            continue
        if kind == "user_correction":
            if not _preference_applies_to_query(txt, user_query):
                continue
            ov = _check_current_turn_override(txt, user_query)
            if ov:
                overridden_notes.append(ov)
            personal_raw.append(
                ActivePreference(
                    id=f"les:{les.get('id', '')}",
                    source_db="learning",
                    category="personal_preference",
                    text=txt,
                    updated_at=float(les.get("updated_at") or les.get("created_at") or 0.0),
                    overridden_by_current_turn=bool(ov),
                    override_reason=ov,
                )
            )
        elif not _check_current_turn_override(txt, user_query):
            methods_raw.append(
                ActivePreference(
                    id=f"les:{les.get('id', '')}",
                    source_db="learning",
                    category="working_method",
                    text=txt,
                    updated_at=float(les.get("updated_at") or les.get("created_at") or 0.0),
                )
            )

    # 3. Verified skills
    for sk in (skills or []):
        title = str(sk.get("title_tr") or sk.get("slug") or "").strip()
        desc = str(sk.get("description_tr") or "").strip()
        if title:
            skills_raw.append(
                ActivePreference(
                    id=f"skill:{sk.get('slug', '')}",
                    source_db="learning",
                    category="verified_skill",
                    text=f"{title}: {desc}" if desc else title,
                )
            )

    # Deduplicate personal preferences (prefer newest / most specific)
    dedup_personal: list[ActivePreference] = []
    seen_keys: set[str] = set()
    for p in sorted(personal_raw, key=lambda x: x.updated_at, reverse=True):
        k = _norm_dedup_key(p.text)
        if k in seen_keys:
            continue
        seen_keys.add(k)
        dedup_personal.append(p)

    criteria = _build_criteria_from_query(user_query)
    existing_kinds = {c.kind for c in criteria}
    for qc in _build_criteria_from_preferences(dedup_personal):
        if qc.kind not in existing_kinds:
            criteria.append(qc)
            existing_kinds.add(qc.kind)
    # Also promote verifiable visual/heading requirements from active working methods (e.g. les-5ddd493a5b)
    # only if the user's query explicitly requests a content/visual creation task and no override exists.
    if _VISUAL_OR_CONTENT_QUERY_RE.search(user_query) and not looks_up_only(user_query):
        method_criteria = _build_criteria_from_preferences(methods_raw)
        for mc in method_criteria:
            if mc.kind not in existing_kinds and not _check_current_turn_override(mc.description_tr, user_query):
                criteria.append(mc)
                existing_kinds.add(mc.kind)

    return TaskContract(
        conversation_id=str(conversation_id or ""),
        goal_summary=str(user_query or "").strip()[:240],
        personal_preferences=dedup_personal,
        working_methods=methods_raw[:4],
        verified_skills=skills_raw[:3],
        criteria=criteria,
        overridden_notes=overridden_notes,
    )


class TaskContractStore:
    """Lightweight 0600 JSON persistence so active TaskContract criteria survive continuation turns,
    provider switches (Codex <-> Gemini ACP), context compaction, and app restarts."""

    MAX_CONVERSATIONS = 40

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self._lock = threading.RLock()
        self._cache: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if self.path is None or not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._cache = raw
        except (OSError, json.JSONDecodeError):
            self._cache = {}

    def _save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Retain only the newest MAX_CONVERSATIONS entries
        if len(self._cache) > self.MAX_CONVERSATIONS:
            ordered = sorted(
                self._cache.items(),
                key=lambda kv: float((kv[1] or {}).get("updated_at") or 0.0),
                reverse=True,
            )[: self.MAX_CONVERSATIONS]
            self._cache = dict(ordered)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._cache, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
            os.chmod(self.path, 0o600)
        except OSError:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def save_contract(self, contract: TaskContract) -> None:
        cid = str(contract.conversation_id or "").strip()
        if not cid or not contract.criteria:
            return
        with self._lock:
            self._cache[cid] = {
                "conversation_id": cid,
                "goal_summary": contract.goal_summary,
                "created_at": contract.created_at,
                "updated_at": time.time(),
                "criteria": [asdict(c) for c in contract.criteria],
            }
            self._save()

    def continuing_criteria(self, conversation_id: str, query: str) -> list[TaskContractCriterion]:
        """Only retain quality constraints, never carry authority across user turns."""
        from .task_context import is_task_continuation
        with self._lock:
            previous = self._cache.get(conversation_id) or {}
            goal = str(previous.get("goal_summary") or "")
        if not goal or not (is_task_continuation(query) or shares_topic(goal, query)
                            or re.match(r"(?i)^\s*(?:e\s+)?(?:doğrula|kontrol et|incele)\b", query)):
            return []
        return [c for c in self.load_criteria(conversation_id)
                if c.kind != "explicit_replace_draft" and not _check_current_turn_override(c.description_tr, query)]

    def load_criteria(self, conversation_id: str) -> list[TaskContractCriterion]:
        cid = str(conversation_id or "").strip()
        if not cid:
            return []
        with self._lock:
            rec = self._cache.get(cid)
            if not isinstance(rec, dict):
                return []
            out: list[TaskContractCriterion] = []
            for item in (rec.get("criteria") or []):
                if isinstance(item, dict) and item.get("criterion_id"):
                    out.append(
                        TaskContractCriterion(
                            criterion_id=str(item["criterion_id"]),
                            kind=str(item.get("kind") or "general_preference"),
                            description_tr=str(item.get("description_tr") or ""),
                            source_pref_id=str(item.get("source_pref_id") or ""),
                            satisfied=bool(item.get("satisfied", False)),
                            evidence_tr=str(item.get("evidence_tr") or ""),
                        )
                    )
            return out

    def clear_conversation(self, conversation_id: str) -> None:
        cid = str(conversation_id or "").strip()
        if not cid:
            return
        with self._lock:
            if cid in self._cache:
                self._cache.pop(cid, None)
                self._save()
