"""OpenRouter's ":free" models as an optional service of the existing API provider.

Why only this one (checked on 2026-12-19 against the services' own pages):
* OpenRouter: a ":free" model has a zero price, and a request can also carry max_price 0 and data_collection "deny",
  so neither a charge nor a provider that keeps prompts is possible even when the account has credit.
* NVIDIA API Catalog: its trial terms forbid personal/confidential data and production use.
* Groq: an API key does not say whether its account is on the free or the billed tier.

Nothing here is on by default, and a model without ":free" is refused before any request is made.
"""
from __future__ import annotations

import re

HOST = "openrouter.ai"
BASE = "/api/v1"
KEY_SERVICE = "openrouter-free"
SERVICES = ("openai", "openrouter_free")
MIN_CONTEXT = 64_000  # Yaver's instructions, tools and history do not fit in less
MAX_FREE_NETWORK_RETRIES = 2


def can_retry_free_request(
    attempt: int,
    *,
    status: int = 0,
    error_category: str = "",
) -> tuple[bool, float]:
    """Bounded retry policy for OpenRouter free tier: at most MAX_FREE_NETWORK_RETRIES on 5xx/network only,
    never retrying 401/402/403/404/429 and never triggering paid fallback."""
    try:
        idx = int(attempt)
    except (TypeError, ValueError):
        return False, 0.0
    if idx < 0 or idx >= MAX_FREE_NETWORK_RETRIES:
        return False, 0.0
    cat = str(error_category or "").strip().lower()
    if status in (401, 402, 403, 404, 429) or cat in ("model_auth", "model_quota", "model_access", "model_rate_limit", "invalid_request"):
        return False, 0.0
    if (500 <= int(status or 0) < 600) or cat in ("network", "model_network", "timeout", "model_timeout"):
        return True, round(min(2.0, 0.25 * (2 ** idx)), 3)
    return False, 0.0

_ID_RE = re.compile(r"[a-z0-9~][a-z0-9._~-]{0,60}/[a-z0-9][a-z0-9._-]{0,90}:free")
# General assistants first; narrow helpers (tool-call converters, tiny models) stay selectable but are never the default.
_PREFERRED = ("z-ai/glm", "nvidia/nemotron-3-ultra", "nvidia/nemotron-3.5-super", "google/gemma-4-31b")


def normalize_service(value) -> str:
    return value if value in SERVICES else "openai"


def is_free_model(model_id) -> bool:
    return bool(_ID_RE.fullmatch(str(model_id or "").strip().lower()))


def _zero_price(pricing) -> bool:
    if not isinstance(pricing, dict) or not {"prompt", "completion"} <= set(pricing):
        return False
    try:
        return all(float(v or 0) == 0.0 for v in pricing.values() if not isinstance(v, (dict, list)))
    except (TypeError, ValueError):
        return False


def catalog(rows) -> tuple[list[dict], str]:
    """Free, tool-capable text models with enough context, in the shape of model_catalog_entries()."""
    found: dict[str, dict] = {}
    for row in rows or ():
        if not isinstance(row, dict) or not is_free_model(row.get("id")) or not _zero_price(row.get("pricing")):
            continue
        context = row.get("context_length")
        if ("tools" not in (row.get("supported_parameters") or ()) or isinstance(context, bool)
                or not isinstance(context, int) or context < MIN_CONTEXT):
            continue
        # "~vendor/name-latest" is a moving alias of a model that is listed by its own name as well.
        if not row["id"].startswith("~"):
            found[row["id"]] = row

    def rank(mid: str):
        return next((i for i, p in enumerate(_PREFERRED) if mid.startswith(p)), len(_PREFERRED)), mid

    ids = sorted(found, key=rank)
    best = ids[0] if ids and rank(ids[0])[0] < len(_PREFERRED) else ""
    return [{
        "id": mid,
        "name": mid.removesuffix(":free") + (" · ücretsiz, önerilen" if mid == best else " · ücretsiz"),
        "default": mid == best,
        "inputModalities": ["text", "image"] if "image" in ((found[mid].get("architecture") or {}).get(
            "input_modalities") or ()) else ["text"],
    } for mid in ids], best


def restrict(payload: dict) -> dict:
    """Last gate before the network: free model only, price ceiling zero, no provider that collects prompts."""
    if not is_free_model(payload.get("model")):
        raise ValueError("Ücretsiz serviste yalnız ücretsiz modeller kullanılabilir; istek gönderilmedi.")
    return {**payload, "provider": {"data_collection": "deny", "max_price": {"prompt": 0, "completion": 0},
                                    "require_parameters": True}}


def http_error(status: int) -> tuple[str, str] | None:
    """Plain Turkish for the answers that mean something different here than on the paid service."""
    return {
        401: ("model_auth", "OpenRouter anahtarı geçersiz (HTTP 401). Ayarlar'dan anahtarı yenile."),
        402: ("model_quota", "OpenRouter hesabının bakiyesi ekside olduğu için ücretsiz istek reddedildi (HTTP 402)."),
        403: ("model_access", "OpenRouter bu isteğe izin vermedi (HTTP 403)."),
        404: ("model_access", "Bu ücretsiz model şu an yok ya da yazışmaları saklamayan bir sunucusu bulunmuyor. "
                              "Başka bir ücretsiz model seç."),
        429: ("model_rate_limit", "Ücretsiz kullanım sınırına ulaşıldı (dakikada 20, krediniz yoksa günde 50 istek). "
                                  "Ücretli modele geçilmedi."),
    }.get(status)


_DESKTOP_CONTROL_RE = re.compile(
    r"(?:\b(?:tıkla\w*|tikla\w*|ekran\w*\s*(?:paylaş|kontrol|oku|bak|izle|öğret)|"
    r"fare\w*|imleç\w*|imlec\w*|pencere\w*\s*(?:aç|kapat|taşı|küçült|büyüt|odakla)|"
    r"klavye\w*|kısayol\w*|kisayol\w*|computer\s*use|kwin|wayland\s*kontrol|otomatik\s*tıkla)\b)",
    re.IGNORECASE,
)
_CRITICAL_SYSTEM_RE = re.compile(
    r"(?:\b(?:pacman|paru|yay|flatpak|polkit|pkexec|sudo|systemctl|systemd|grub|limine|btrfs|snapper|"
    r"snapshot|anlık\s*görüntü|çekirdek|cekirdek|kernel|disk\s*(?:bölüm|biçim|sil)|"
    r"paket\w*\s*(?:kur\w*|kaldır\w*|sil\w*|güncelle\w*)|sistem\w*\s*güncelle\w*|"
    r"servis\w*\s*(?:başlat|durdur|yeniden|etkinleştir|devre\s*dışı)|uygulama\s*(?:kur\w*|kaldır\w*))\b)",
    re.IGNORECASE,
)
_SECURITY_DECISION_RE = re.compile(
    r"(?:\b(?:muhafız|muhafiz|guardian|virüs|virus|zararlı|zararli|malware|fidye|ransomware|"
    r"karantina|eicar|cve|zafiyet|güvenlik\s*(?:açığı|uyarısı|kararı|denetimi|taraması)|"
    r"parola\s*deposu|kwallet|keyring|gnupg|gpg|ssh\s*anahtar|yetkisiz\s*erişim|izin\s*ver|yasakla)\b)",
    re.IGNORECASE,
)
_SUMMARIZE_OR_DRAFT_RE = re.compile(
    r"(?:\b(?:özet\w*|ozet\w*|taslak|düzelt\w*|yeniden\s*yaz|çevir\w*|cevir\w*|kısalt\w*|açıkla\w*|anlat\w*)\b)",
    re.IGNORECASE,
)
_RESEARCH_RE = re.compile(
    r"(?:\b(?:araştır\w*|arastir\w*|kaynak\w*|haber\w*|karşılaştır\w*|karsilastir\w*|nedir|nasıl\s*çalışır)\b)",
    re.IGNORECASE,
)

_HIGH_RISK_CAP_PREFIXES = ("desktop.", "kde.", "packages.", "admin.", "guardian.", "clipboard.")


def assess_free_task_suitability(
    prompt: str = "",
    *,
    mutating_actions: list[str] | tuple[str, ...] = (),
    active_capabilities: list[str] | tuple[str, ...] = (),
    has_image: bool = False,
    model_supports_vision: bool = False,
) -> tuple[bool, str, str]:
    """Gate free/unverified models away from high-risk desktop, system, and security tasks.

    Returns `(suitable, category, reason_tr)`.
    """
    if mutating_actions:
        return (
            False,
            "mutating_in_progress",
            "Değişiklik yapan adımlar başladığı için doğrulanmamış ücretsiz modele geçilmedi.",
        )
    if has_image and not model_supports_vision:
        return (
            False,
            "vision_unsupported",
            "Seçili ücretsiz model görsel/ekran anlama desteklemiyor; güvenilir sağlayıcıda kalındı.",
        )
    caps = [str(c or "").strip().lower() for c in (active_capabilities or ())]
    if any(c.startswith(("desktop.", "kde.")) for c in caps):
        return (
            False,
            "desktop_control",
            "Karmaşık masaüstü kontrolü için ücretsiz model yerine güvenilir sağlayıcı kullanılır.",
        )
    if any(c.startswith(("packages.", "admin.")) for c in caps):
        return (
            False,
            "critical_system",
            "Kritik sistem ve paket işlemleri için ücretsiz model yerine güvenilir sağlayıcı kullanılır.",
        )
    if any(c.startswith(("guardian.", "clipboard.")) for c in caps):
        return (
            False,
            "security_decision",
            "Güvenlik ve gizlilik kararları için ücretsiz model yerine güvenilir sağlayıcı kullanılır.",
        )
    text = str(prompt or "").strip()
    if text:
        if _SECURITY_DECISION_RE.search(text):
            return (
                False,
                "security_decision",
                "Güvenlik ve gizlilik kararlarında doğrulanmamış ücretsiz modeller kullanılmaz.",
            )
        if _DESKTOP_CONTROL_RE.search(text):
            return (
                False,
                "desktop_control",
                "Karmaşık bilgisayar/masaüstü kontrolünde doğrulanmamış ücretsiz modeller kullanılmaz.",
            )
        if _CRITICAL_SYSTEM_RE.search(text):
            return (
                False,
                "critical_system",
                "Kritik sistem ve paket işlemlerinde doğrulanmamış ücretsiz modeller kullanılmaz.",
            )
        if _RESEARCH_RE.search(text):
            return True, "research_light", "Hafif bilgi ve araştırma sorusu ücretsiz model için uygun."
        if _SUMMARIZE_OR_DRAFT_RE.search(text):
            return True, "summarize_draft", "Özetleme ve metin düzenleme ücretsiz model için uygun."
    return True, "chat", "Doğal Türkçe sohbet ve açıklama ücretsiz model için uygun."


def free_provider_summary(*, key_saved: bool, connected: bool, active_model: str = "") -> dict[str, str]:
    """Plain-Turkish status, official limits, privacy, and eligible task categories for Settings."""
    conn_state = (
        f"Bağlı ({active_model})" if (connected and active_model)
        else ("Bağlı" if connected else ("Anahtar kayıtlı · bağlı değil" if key_saved else "Anahtar kayıtlı değil"))
    )
    return {
        "provider_name": "OpenRouter (yalnız :free modelleri)",
        "connection_status": conn_state,
        "limits": "Dakikada 20 istek · $0 bakiyede günde 50 istek ($10 tek seferlik kredi varsa günde 1.000 · 00:00 UTC sıfırlanır)",
        "privacy": "Fiyat tavanı $0 ve yazışmaları saklayan sunucular reddedilir (data_collection: deny). Yine de parola ve kimlik bilgisi paylaşmayın.",
        "suitable_tasks": "Doğal Türkçe sohbet, özetleme, metin/taslak düzenleme ve hafif bilgi soruları.",
        "restricted_tasks": "Karmaşık masaüstü kontrolü, kritik sistem/paket işlemleri ve güvenlik kararları güvenilir sağlayıcıda kalır.",
        "excluded_note": "Gemini Free (veriyi eğitimde kullanma), Groq (8K TPM darlığı ve ücret kilidi yokluğu), NVIDIA NIM (kişisel veri/üretim yasağı), Cerebras (geçici deneme kredisi) ve Mistral (varsayılan eğitim) güvenlik/kalite gerekçesiyle eklenmedi.",
    }
