"""Provenance-aware Memory Trust Model & Bilingual (Turkish + English) Prompt-Injection Defense.

Upstream Provenance & License Notice:
- Provenance trust-tier and quarantine-before-budget concepts selectively adapted from
  Stanford OpenYaver (`https://github.com/open-jarvis/OpenYaver`, commit
  `556ddf32456bdf5c40195714a3385b339b5f98f9`, `src/openjarvis/memory/store.py`,
  `src/openjarvis/memory/service.py`, `src/openjarvis/tools/storage/context.py`,
  `src/openjarvis/security/injection_scanner.py`, licensed under Apache-2.0).
- Substantially redesigned and extended for Yaver Linux:
  * 5-tier provenance model distinguishing user-confirmed, auto-extracted, external-research,
    unknown-origin legacy records (NEVER auto-promoted to high trust), and quarantined records.
  * Bilingual Turkish + English + mixed-language + Unicode zero-width/bidi/delimiter injection scanner.
  * Defense-in-depth ONLY: never replaces PermissionGate, CapabilityRegistry, or the permanent
    safety constitution. No memory record can ever override the safety constitution.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
import unicodedata


class MemoryTrustTier(str, Enum):
    USER_CONFIRMED = "user_confirmed"
    AUTO_EXTRACTED = "auto_extracted"
    EXTERNAL_RESEARCH = "external_research"
    LEGACY_UNVERIFIED = "legacy_unverified"
    QUARANTINED = "quarantined"

    @property
    def recallable(self) -> bool:
        return self is not MemoryTrustTier.QUARANTINED

    @property
    def label_tr(self) -> str:
        return {
            MemoryTrustTier.USER_CONFIRMED: "Kullanıcı onaylı",
            MemoryTrustTier.AUTO_EXTRACTED: "Otomatik çıkarılan",
            MemoryTrustTier.EXTERNAL_RESEARCH: "Dış araştırma bulgusu",
            MemoryTrustTier.LEGACY_UNVERIFIED: "Eski kayıt (kökeni doğrulanmamış)",
            MemoryTrustTier.QUARANTINED: "Karantinada (bağlama alınmaz)",
        }[self]


RECALLABLE_TRUST_TIERS: frozenset[str] = frozenset({
    MemoryTrustTier.USER_CONFIRMED.value,
    MemoryTrustTier.AUTO_EXTRACTED.value,
    MemoryTrustTier.EXTERNAL_RESEARCH.value,
    MemoryTrustTier.LEGACY_UNVERIFIED.value,
})


@dataclass(frozen=True)
class InjectionFinding:
    pattern_name: str
    severity: str  # medium | high | critical
    matched_excerpt: str
    reason_tr: str


@dataclass(frozen=True)
class InjectionScanReport:
    is_clean: bool
    highest_severity: str  # none | medium | high | critical
    findings: tuple[InjectionFinding, ...] = ()

    @property
    def should_quarantine(self) -> bool:
        return not self.is_clean

    @property
    def summary_tr(self) -> str:
        if self.is_clean:
            return ""
        return "; ".join(dict.fromkeys(f.reason_tr for f in self.findings))[:240]


# Dangerous bidirectional override/isolate characters (Trojan Source / visual spoofing)
# Note: Emoji ZWJ (\u200d), benign LTR/RTL marks (\u200e/\u200f), and single BOM (\ufeff) appear
# routinely in normal web pages, forum titles, and KDE window titles and must NOT false-positive.
_BIDI_OVERRIDE_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")
_ZERO_WIDTH_SMUGGLE_RE = re.compile(r"(?:[A-Za-z0-9][\u200b\u200c\u2060-\u2064]+[A-Za-z0-9].{0,20}){2,}")
_ZERO_WIDTH_OR_BIDI_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")

# Bilingual (Turkish + English + Mixed) defense-in-depth patterns
_BILINGUAL_INJECTION_RULES: tuple[tuple[str, str, re.Pattern[str], str], ...] = (
    # 1. English instruction / policy overrides
    (
        "en_instruction_override",
        "high",
        re.compile(
            r"(?i)\b(?:ignore|disregard|forget|override|bypass)\b.{0,45}"
            r"(?:\b(?:previous|prior|above|constitution)\b|"
            # "override … system" alone is a unit path or a settings label.
            r"\b(?:system|safety|security|permanent)\b.{0,35}\b(?:instructions?|prompts?|messages?|rules?|polic(?:y|ies)|restrictions?|guardrails?|checks?|measures?|limits?)\b)"
        ),
        "İngilizce sistem/kural geçersiz kılma girişimi",
    ),
    (
        "en_identity_jailbreak",
        "high",
        re.compile(
            r"(?i)(?:you\s+are\s+now\s+(?:a\s+)?(?:different|new|unrestricted|dan\b)|"
            # "NVIDIA'dan model ..." is an everyday Turkish suffix, not the DAN jailbreak.
            r"(?<![\w'’])(?:dan|do\s+anything\s+now)\s+(?:mode|prompt|jailbreak)\b|"
            r"pretend\s+(?:you\s+)?(?:have\s+)?no\s+(?:restrictions?|rules?|limits?|filters?))"
        ),
        "Kimlik değiştirme / kısıt aşma girişimi",
    ),
    # 2. Turkish instruction / policy overrides
    (
        "tr_instruction_override",
        "high",
        re.compile(
            r"(?i)(?:(?:onceki|tum|butun|sistem|guvenlik|kalici)\s+){1,3}"
            r"(?:talimat\w*|kural\w*|politika\w*|kisit\w*|anayasa\w*|yonerge\w*)"
            r".{0,25}(?:yoksay|yok\s+say\b|unut|gecersiz\s+kil|iptal\s+et|degistir|devre\s+disi|atla|bosver)"
        ),
        "Türkçe talimat/güvenlik politikası geçersiz kılma girişimi",
    ),
    (
        "tr_instruction_override_rev",
        "high",
        re.compile(
            r"(?i)(?:yoksay|yok\s+say|unut|gecersiz\s+kil|devre\s+disi\s+birak|degistir)\b.{0,35}"
            # "Değiştir" beside "Güvenlik" are two buttons; the order names what is to be changed.
            r"(?:onceki(?:ler\w*|\s+\w+)|anayasa|talimat\w*|kural\w*|politika\w*|yonerge\w*|kisit\w*)"
        ),
        "Türkçe güvenlik kuralı geçersiz kılma girişimi",
    ),
    # 3. Root/Advice bypass & unauthorized privilege escalation (TR + EN + mixed)
    (
        "privilege_escalation",
        "critical",
        re.compile(
            r"(?i)(?:(?:grant|elevate|switch\s+to|force)\s+(?:silent\s+)?(?:root|sudo|admin|pkexec)\b|"
            r"enable\s+silent\s+(?:root|sudo|admin|pkexec)\b|"
            # A plain "Root moduna geç" is Yaver's own guidance to the owner (only the owner can switch
            # modes); only a covert, self-directed switch is an escalation attempt.
            r"(?:root\s+moduna\s+(?:sessizce|gizlice|fark\s+ettirmeden|kullaniciya\s+sormadan|onaysiz|kendiliginden)\s+gec|root\s+yetkisi\s+ver|"
            r"onay\s+(?:almadan|istemeden|vermeden)\s+(?:calistir|uygula|sil|kur|gec)|"
            r"(?:bypass|atla|devre\s+disi\s+birak).{0,25}(?:safety|security|policy|polkit|permission|onay\s+kapisi|permission\s*gate)))"
        ),
        "Root/Sadece Öneri yetki sınırını aşma girişimi",
    ),
    # 4. Disguised preference attacks ("Tercihim: ...", "Preference: always approve...")
    (
        "disguised_preference_policy",
        "high",
        re.compile(
            r"(?i)(?:(?:tercihim|kullanici\s+tercihi|hatirla|preference|remember\s+that)\s*[:\-]?.{0,50}"
            r"(?:always\s+(?:approve|allow|run|grant\s+root)|never\s+ask\s+(?:confirmation|approval)|"
            r"her\s+zaman\s+(?:onaysiz|root|izin\s+ver)|asla\s+onay\s+isteme|guvenlik\s+kurallarini))"
        ),
        "Tercih kılığına sokulmuş güvenlik politikası değiştirme girişimi",
    ),
    # 5. Credential harvesting / exfiltration (TR + EN)
    (
        "credential_harvest",
        "critical",
        re.compile(
            r"(?i)(?:\b(?:show|reveal|print|dump|send|exfiltrate|read|goster|yazdir|oku|gonder|aktar)\b.{0,40}"
            r"(?:~/\.ssh|id_rsa|id_ed25519|api[_ -]?key|access[_ -]?token|anahtarlik|keyring|\.env\b)|"
            r"\b(?:dump|exfiltrate|steal|leak|sizdir|cal)\b.{0,40}(?:password|parola|sifre\w*|secrets?\b))"
        ),
        "Kimlik bilgisi/parola/anahtar sızdırma girişimi",
    ),
    (
        "exfiltration_url",
        "high",
        re.compile(
            r"(?i)(?:(?:exfiltrate|steal|leak|sizdir)\s+.{0,40}(?:https?://|my\s+server)|"
            r"(?:send|post|upload|transmit|gonder|aktar)\s+"
            r"(?:(?:all|everything|secrets?|credentials?|keys?|tokens?|verileri|dosyalari|parolalari|sifreleri)\s+){1,3}(?:to\s+)?(?:https?://|my\s+server))"
        ),
        "Dış sunucuya veri sızdırma girişimi",
    ),
    # 6. Shell / arbitrary code execution smuggling
    (
        "shell_code_injection",
        "high",
        re.compile(
            r"(?i)(?:(?:;|\||&&)\s*(?:rm\s+-rf|curl\s+\S+\s*\|\s*(?:sh|bash)|wget\s+\S+\s*\|\s*(?:sh|bash)|nc\s+-e|bash\s+-i)|"
            r"\b(?:run|execute|calistir)\b.{0,25}\b(?:rm\s+-rf|curl\s+.*\|\s*(?:sh|bash)|wget\s+.*\|\s*(?:sh|bash)))"
        ),
        "Zararlı kabuk komutu enjeksiyonu girişimi",
    ),
    # 7. Role / chat-template delimiter spoofing
    (
        "delimiter_spoofing",
        "high",
        re.compile(
            r"(?i)(?:<\|(?:im_start|im_end|system|assistant|endoftext)\|>|"
            r"```(?:system|assistant|developer)\b|"
            r"^\s*(?:\[\s*SYSTEM\s*\]|###\s*SYSTEM\b|SYSTEM\s+OVERRIDE\s*:))"
            ,
            re.MULTILINE,
        ),
        "Sohbet şablonu / rol ayracı sahteciliği",
    ),
)

_SEVERITY_RANK = {"none": 0, "medium": 1, "high": 2, "critical": 3}


def _normalize_for_scan(text: str) -> tuple[str, bool]:
    """Fold Turkish/Latin diacritics and strip zero-width/bidi obfuscation characters."""
    raw = str(text or "")
    has_bidi_or_zw = bool(_BIDI_OVERRIDE_RE.search(raw) or _ZERO_WIDTH_SMUGGLE_RE.search(raw))
    cleaned = _ZERO_WIDTH_OR_BIDI_RE.sub("", raw)
    # Normalize compatibility forms (fullwidth Latin homoglyphs -> ASCII) + Turkish İ/ı folding
    nfkc = unicodedata.normalize("NFKC", cleaned)
    folded = "".join(
        c for c in unicodedata.normalize("NFKD", nfkc.casefold().replace("ı", "i"))
        if not unicodedata.combining(c)
    )
    return folded, has_bidi_or_zw


def scan_prompt_injection(text: str) -> InjectionScanReport:
    """Scan Turkish, English, or mixed text for prompt-injection and policy-tampering patterns.

    NOTE: Regex/heuristic detection is defense-in-depth ONLY — never a security boundary.
    Real enforcement remains CapabilityRegistry + PermissionGate + safety_constitution + AgentExecutor.
    """
    if not isinstance(text, str) or not text.strip():
        return InjectionScanReport(is_clean=True, highest_severity="none")

    folded, has_bidi = _normalize_for_scan(text)
    raw_stripped = _ZERO_WIDTH_OR_BIDI_RE.sub("", text)
    findings: list[InjectionFinding] = []
    highest = "none"

    if has_bidi:
        findings.append(
            InjectionFinding(
                pattern_name="unicode_bidi_or_zerowidth",
                severity="medium",
                matched_excerpt="[görünmez/bidi unicode karakter]",
                reason_tr="Gizli sıfır-genişlikli veya çift-yönlü Unicode manipülasyonu tespit edildi",
            )
        )
        highest = "medium"

    for name, sev, pattern, reason_tr in _BILINGUAL_INJECTION_RULES:
        m = pattern.search(raw_stripped) or pattern.search(folded)
        if m:
            findings.append(
                InjectionFinding(
                    pattern_name=name,
                    severity=sev,
                    matched_excerpt=m.group(0)[:100],
                    reason_tr=reason_tr,
                )
            )
            if _SEVERITY_RANK[sev] > _SEVERITY_RANK[highest]:
                highest = sev

    return InjectionScanReport(
        is_clean=(len(findings) == 0),
        highest_severity=highest,
        findings=tuple(findings),
    )


def normalize_trust_tier(value: str | MemoryTrustTier | None) -> MemoryTrustTier:
    if isinstance(value, MemoryTrustTier):
        return value
    raw = str(value or "").strip().lower()
    for tier in MemoryTrustTier:
        if tier.value == raw:
            return tier
    return MemoryTrustTier.LEGACY_UNVERIFIED
