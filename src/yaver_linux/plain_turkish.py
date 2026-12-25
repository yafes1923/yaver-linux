"""Shared plain-Turkish error & UI text sanitizer for all Yaver pages and notifications.

Design rules:
- Zero LLM calls, deterministic and fast.
- Translates raw Python exceptions, tracebacks, HTTP/exit codes, and internal tool/status tokens
  into natural, honest Turkish for default user-facing surfaces.
- Never fabricates success or hides real failure; callers preserve full raw technical details
  in expandable technical drawers or diagnostic logs.
"""
from __future__ import annotations

import re

_TRACEBACK_RE = re.compile(
    r"(?:Traceback\s*\(most recent call last\):[\s\S]*|"
    r"File\s+\"[^\"]+\",\s*line\s+\d+[\s\S]*|"
    r"\b(?:RuntimeError|ValueError|TypeError|KeyError|AttributeError|OSError|"
    r"PermissionError|FileNotFoundError|TimeoutError|ConnectionError|URLError|"
    r"HTTPError|SSLError|JSONDecodeError|BlockingIOError|CalledProcessError)\s*:)",
    re.I,
)

_EXIT_CODE_RE = re.compile(r"(?:·\s*)?(?:Çıkış kodu|exit\s+code|returncode)\s*[:=]?\s*-?\d+\.?", re.I)
_HTTP_STATUS_RE = re.compile(r"\bHTTP(?:\s+Error)?\s*([45]\d\d)\b", re.I)
_CAPABILITY_RE = re.compile(
    r"`?(?:desktop|files|system|browser|office|packages|web|guardian|video|learning|agent|network|audio|media|kde|steam|reminder)\.[a-z0-9_.\-]+`?",
    re.I,
)
_ENGLISH_WORKLOAD_RE = re.compile(r"\(\s*(gaming|compile|render|idle|browser|normal)\s*\)", re.I)

WORKLOAD_LABELS_TR: dict[str, str] = {
    "idle": "Boşta",
    "gaming": "Oyun",
    "compile": "Derleme",
    "render": "Video / görsel işleme",
    "browser": "Tarayıcı",
    "normal": "Olağan kullanım",
    "unknown": "Belirlenemedi",
}

WORKLOAD_PAUSE_PHRASES_TR: dict[str, str] = {
    "gaming": "Oyun oynandığı için",
    "compile": "Yoğun derleme işlemi sürdüğü için",
    "render": "Video veya görsel işleme sürdüğü için",
    "browser": "Yoğun tarayıcı kullanımı nedeniyle",
    "normal": "Bilgisayar aktif kullanıldığı için",
    "idle": "Sistem koşulları uygun olmadığı için",
    "unknown": "Sistem durumu doğrulanamadığı için",
}

# Titles of registered tools, filled by the registry; used where no shorter label is written below.
CAPABILITY_TITLES_TR: dict[str, str] = {}

CAPABILITY_LABELS_TR: dict[str, str] = {
    "desktop.open_url": "sayfa açma",
    "desktop.open_path": "dosya veya klasör açma",
    "desktop.focus_app": "uygulamayı öne getirme",
    "desktop.focused_window": "öndeki pencereye bakma",
    "desktop.screen_share_status": "ekran paylaşımını denetleme",
    "desktop.wait_for_change": "ekranın değişmesini bekleme",
    "desktop.paste_image": "görsel yapıştırma",
    "desktop.file_dialog_select": "dosya seçme",
    "desktop.drag": "sürükleme",
    "desktop.set_value": "alana değer yazma",
    "files.find": "dosya arama",
    "files.search_text": "dosyalarda metin arama",
    "media.control": "medya denetimi",
    "media.status": "oynatılan medyaya bakma",
    "task.update_plan": "iş planını güncelleme",
    "web.download_file": "dosya indirme",
    "desktop.hover": "imleçle önizleme",
    "desktop.list_inspection.hover": "listelerde imleçle hızlı önizleme",
    "desktop.press_key": "klavye kısayolu gönderme",
    "desktop.click": "ekranda tıklama",
    "desktop.type_text": "metin yazma",
    "desktop.scroll": "ekran kaydırma",
    "desktop.discover_apps": "kurulu uygulamaları bulma",
    "desktop.get_app_state": "pencere içeriğini okuma",
    "desktop.list_windows": "açık pencereleri listeleme",
    "desktop.run_batch": "toplu ekran adımı",
    "desktop.focus_window": "pencereye odaklanma",
    "desktop.activate_window": "hedef pencereyi öne getirip odaklama",
    "desktop.set_window_state": "pencere durumunu ayarlama",
    "desktop.launch_app": "uygulamayı başlatma",
    "desktop.close_window": "pencereyi kapatma",
    "desktop.close_app": "uygulamayı kapatma",
    "desktop.move_window": "pencereyi taşıma",
    "desktop.resize_window": "pencereyi boyutlandırma",
    "desktop.screen_share_start": "ekran paylaşımını başlatma",
    "desktop.capture_screen": "ekran görüntüsü alma",
    "desktop.inspect_region": "ekran bölgesini yakınlaştırıp okuma",
    "desktop.perform_action": "erişilebilir arayüz öğesini tetikleme",
    "desktop.screenshot": "ekran görüntüsü alma",
    "desktop.show_step": "ekranda adım gösterip yönlendirme",
    "files.read_text": "dosya içeriğini okuma",
    "files.write_text": "dosya yazma",
    "files.patch_text": "dosya güncelleme",
    "files.list_dir": "klasör içeriğini listeleme",
    "files.search": "dosya arama",
    "files.delete": "dosya silme",
    "files.move": "dosya taşıma",
    "files.restore_trashed": "çöpten geri getirme",
    "files.copy": "dosya kopyalama",
    "files.scan_threats": "dosya ve klasör güvenlik taraması",
    "files.checksum": "dosya özeti (SHA-256) hesaplama",
    "files.analyze_cleanup": "gereksiz dosya ve yinelenen içerik analizi",
    "files.trash_batch": "seçili dosyaları çöp kutusuna taşıma",
    "files.organize": "dosyaları türlerine göre klasörleme",
    "convert.files": "dosya biçimi dönüştürme",
    "documents.combine_pdf": "PDF birleştirme",
    "convert.formats": "dönüştürme biçimlerini listeleme",
    "archive.create": "arşiv oluşturma",
    "archive.extract": "arşivden çıkarma",
    "archive.list": "arşiv içeriğini denetleme",
    "files.rename": "dosya adını değiştirme",
    "files.trash": "dosyayı çöp kutusuna taşıma",
    "documents.read_document": "belge içeriğini okuma",
    "system.verify_python_script": "Python betiği doğrulama",
    "system.info": "sistem bilgisi okuma",
    "system.metrics": "sistem ölçümü okuma",
    "system.inspect_display_modes": "ekran ve çözünürlük kontrolü",
    "system.inspect_storage_health": "disk sağlığı kontrolü",
    "system.diagnose_network_dns": "DNS ve bağlantı teşhisi",
    "system.diagnose_performance": "sistem performansını tanılama",
    "system.coredump_inspect": "uygulama çökme kayıtlarını inceleme",
    "system.journal_query": "sistem günlüklerini sorgulama",
    "system.run_command": "kabuk komutu çalıştırma",
    "packages.discover_sources": "kurulu paketleri kontrol etme",
    "packages.find_for_format": "dosya türünü açan programı arama",
    "packages.discover_external_sources": "AUR ve resmî sürüm kaynaklarını araştırma",
    "system.network_quality": "ağ gecikmesini, paket kaybını ve hızı ölçme",
    "system.process_network_usage": "programların ağ kullanımını ölçme",
    "desktop.open_local_device": "modem arayüzünü tarayıcıda açma",
    "packages.install_user_release": "resmî sürümü doğrulayıp kullanıcı alanına kurma",
    "packages.run_user_release": "kullanıcı alanındaki resmî sürümü çevrimdışı kum havuzunda çalıştırma",
    "packages.remove_user_release": "kullanıcı alanındaki resmî sürümü çöpe taşıyarak kaldırma",
    "packages.build_user_release_from_source": "GitHub projesini kaynaktan kum havuzunda derleyip kullanıcı alanına kurma",
    "packages.update_user_release": "kullanıcı alanındaki GitHub kurulumunu güncelleme",
    "packages.repair_user_release_launcher": "GitHub kurulumunun menü başlatıcısını onarma",
    "packages.check": "paket güncellemelerini kontrol etme",
    "office.export_pdf": "belgeyi PDF olarak dışa aktarma",
    "office.create_spreadsheet": "hesap tablosu oluşturma",
    "office.create_presentation": "sunum oluşturma",
    "office.create_document": "belge oluşturma",
    "office.create_archive": "ZIP arşivi oluşturma",
    "browser.navigate": "tarayıcıda sayfa açma",
    "browser.open_local_preview": "yerel taslak önizlemesini açma",
    "browser.upload_file": "editöre dosya veya görsel yükleme",
    "browser.verify_preview_images": "taslak önizlemesinde görselleri doğrulama",
    "browser.fill": "web form alanını doldurma",
    "browser.click": "web sayfasında tıklama",
    "browser.read_page": "web sayfasını okuma",
    "kde.inspect_desktop": "KDE masaüstü ayarlarını okuma",
    "kde.set_theme": "KDE temasını değiştirme",
    "kde.set_wallpaper": "KDE duvar kağıdını değiştirme",
    "kde.apply_window_rule": "KWin pencere kuralı uygulama",
    "web.search": "internet araması",
    "web.search_images": "internetten görsel arama",
    "web.search_videos": "internetten video arama",
    "web.inspect_video_transcript": "video altyazısını inceleme",
    "web.read_page": "web sayfasını okuma",
    "web.read_pages": "birden çok web sayfasını okuma",
    "web.fetch": "web sayfası okuma",
    "web.fetch_news": "haber kaynağı okuma",
    "media.generate_image": "özgün görsel üretme",
    "media.generate_images_batch": "paralel görsel üretme",
    "agent.delegate_subtasks": "görevi alt ajanlara dağıtma",
    "guardian.scan": "güvenlik ve sağlık taraması",
    "guardian.configure": "koruma ayarı değişikliği",
    "video.render_slides": "video oluşturma",
    "learning.search_lessons": "öğrenilmiş derslerde arama",
    "learning.list_skills": "öğrenilmiş becerileri listeleme",
    "learning.get_skill": "beceri yönergesini okuma",
}

_DOMAIN_LABELS_TR: dict[str, str] = {
    "desktop": "masaüstü işlemi",
    "files": "dosya işlemi",
    "system": "sistem kontrolü",
    "browser": "tarayıcı işlemi",
    "office": "belge işlemi",
    "packages": "paket kontrolü",
    "web": "internet araştırması",
    "guardian": "güvenlik kontrolü",
    "video": "video işlemi",
    "learning": "öğrenme işlemi",
    "agent": "asistan işlemi",
    "network": "ağ kontrolü",
    "audio": "ses işlemi",
    "media": "medya kontrolü",
    "kde": "masaüstü ayarı",
    "steam": "oyun kütüphanesi işlemi",
    "reminder": "hatırlatıcı işlemi",
}

ERROR_CATEGORY_TR: dict[str, str] = {
    "missing_dependency": "eksik paket veya bileşen",
    "unsupported_capability": "desteklenmeyen işlem veya kısayol",
    "infrastructure_defect": "geçici altyapı veya hedef eksikliği",
    "insufficient_permissions": "yetki veya izin gereksinimi",
    "tool_error": "işlem hatası",
    "timeout": "zaman aşımı",
    "network_error": "bağlantı sorunu",
    "invalid_input": "geçersiz girdi",
}


def capitalize_tr(text: str) -> str:
    """Upper-case the first letter with the Turkish dotted i ("internet" -> "İnternet")."""
    return text[:1].replace("i", "İ").upper() + text[1:]


def humanize_capability(cap: str) -> str:
    """Convert an internal capability/tool identifier like `files.read_text` to natural Turkish."""
    raw = str(cap or "").strip().strip("`")
    if not raw:
        return "ilgili işlem"
    low = raw.lower()
    if low in CAPABILITY_LABELS_TR:
        return CAPABILITY_LABELS_TR[low]
    # Handle `scope:cap` or `cap:error_cat`
    if ":" in low:
        parts = [p.strip() for p in low.split(":") if p.strip()]
        for p in parts:
            if p in CAPABILITY_LABELS_TR:
                return CAPABILITY_LABELS_TR[p]
    prefix = low.split(".", 1)[0]
    if prefix in _DOMAIN_LABELS_TR:
        return _DOMAIN_LABELS_TR[prefix]
    return "ilgili işlem"


def humanize_error_category(cat: str) -> str:
    raw = str(cat or "").strip().lower()
    return ERROR_CATEGORY_TR.get(raw, "beklenmeyen işlem hatası")


def humanize_workload(workload: str) -> str:
    raw = str(workload or "").strip().lower()
    return WORKLOAD_LABELS_TR.get(raw, "Olağan kullanım")


def humanize_error(
    raw: str | BaseException | None,
    *,
    fallback: str = "İşlem tamamlanamadı. Ayrıntıları teknik kayıtlarda inceleyebilirsiniz.",
    max_len: int = 220,
) -> str:
    """Convert an exception or raw technical error string into clear, honest Turkish."""
    if raw is None:
        return fallback
    if isinstance(raw, FileNotFoundError):
        return "Gerekli dosya veya konum bulunamadı."
    if isinstance(raw, PermissionError):
        return "Dosya veya sistem izinleri bu işleme izin vermedi."
    if isinstance(raw, TimeoutError):
        return "İşlem zaman aşımına uğradı; biraz sonra tekrar deneyebilirsiniz."
    if isinstance(raw, BlockingIOError):
        return "Başka bir işlem şu an sürüyor; bittikten sonra tekrar deneyin."
    if isinstance(raw, ConnectionError):
        return "Ağ bağlantısı kurulamadı; internet bağlantınızı kontrol edin."

    text = str(raw).strip()
    if not text:
        return fallback

    low = text.casefold()

    # Detect HTTP errors
    m_http = _HTTP_STATUS_RE.search(text)
    if m_http:
        code = int(m_http.group(1))
        if code == 429:
            return "Kaynak şu an çok fazla istek aldığı için yanıt vermedi; daha sonra tekrar deneyin."
        if code in (401, 403):
            return "Kaynağa erişim izni reddedildi."
        if code == 404:
            return "Aranan kaynak adresi bulunamadı."
        return "Uzak sunucu şu an yanıt veremiyor; daha sonra tekrar deneyin."

    # Detect tracebacks / raw Python or system exception dumps
    if _TRACEBACK_RE.search(text) or "errno " in low or "calledprocesserror" in low:
        if any(k in low for k in ("no module named", "modulenotfounderror", "not found", "eksik")):
            return "Gerekli bir bileşen veya paket sistemde bulunamadı."
        if any(k in low for k in ("permission denied", "operation not permitted", "yetki")):
            return "İzin yetersiz olduğu için işlem tamamlanamadı."
        if any(k in low for k in ("timed out", "timeout", "zaman aşımı")):
            return "İşlem zaman aşımına uğradı."
        if any(k in low for k in ("name or service not known", "temporary failure in name resolution", "connection refused", "network is unreachable", "ssl")):
            return "İnternet veya sunucu bağlantısı kurulamadı."
        if any(k in low for k in ("already exists", "patch does not apply", "does not apply", "merge conflict")):
            return "Değişiklik mevcut dosyalarla uyuşmadığı için uygulanamadı."
        if any(k in low for k in ("secret-tool", "kwallet", "keyring", "unlocked")):
            return "Güvenli parola kasasına (KWallet) şu an erişilemedi."
        return fallback

    # Clean minor technical artifacts from otherwise readable Turkish messages
    cleaned = _EXIT_CODE_RE.sub("", text)
    cleaned = _ENGLISH_WORKLOAD_RE.sub(
        lambda m: f"({humanize_workload(m.group(1)).lower()})",
        cleaned,
    )
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ·:-")

    # If the remaining text has no Turkish characters and looks like raw English stderr
    has_tr = any(ch in cleaned for ch in "çğıöşüÇĞİÖŞÜ")
    if not has_tr and re.search(r"\b(?:error|failed|cannot|unable|invalid|denied|refused|unexpected|fatal|warning)\b", cleaned, re.I):
        if "timeout" in cleaned.lower():
            return "İşlem zaman aşımına uğradı."
        if "permission" in cleaned.lower() or "denied" in cleaned.lower():
            return "Erişim izni reddedildi."
        if "not found" in cleaned.lower() or "no such file" in cleaned.lower():
            return "Gerekli dosya veya araç bulunamadı."
        if "connection" in cleaned.lower() or "network" in cleaned.lower() or "resolve" in cleaned.lower():
            return "Ağ bağlantısı kurulamadı."
        return fallback

    # Replace backticked or raw tool identifiers in user-facing error sentences
    cleaned = _CAPABILITY_RE.sub(lambda m: humanize_capability(m.group(0)), cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip(" ·,;-:") + "…"
    return cleaned or fallback


_ID_NOTE_RE = re.compile(r"[ \t]*\((?=[^()\n]*(?:\bPID\b|\d\s*ms\b|\bapp_id\b|\bwindow_id\b))[^()\n]*\)")
_CHECK_NOTE_RE = re.compile(r"\s+ve\s+(?:(?:Wayland\s+)?penceresi|kaybolduğu)\s+(?:bağımsız\s+)?doğrulandı", re.I)


def without_invisible(text: str) -> str:
    """The answer without zero-width spaces a model sometimes leaves inside words and file names (emoji joiners stay)."""
    return re.sub("[\u200b\u2060\ufeff]", "", str(text or ""))


def conversational(text: str) -> str:
    """A local tool result as a person would say it; the full record stays in İşlem Kayıtları."""
    out = _CHECK_NOTE_RE.sub("", _ID_NOTE_RE.sub("", str(text or "")))
    return re.sub(r"\s+penceresi\s+güvenli\s+biçimde\s+kapatıldı", " kapatıldı", out)


def strip_technical_jargon(text: str, *, max_len: int = 360) -> str:
    """Remove raw tracebacks, exit codes, English workload tags, and raw tool IDs from prose."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    # Truncate before raw Python tracebacks
    tb_idx = raw.find("Traceback (most recent call last):")
    if tb_idx >= 0:
        raw = raw[:tb_idx].strip()
    raw = _EXIT_CODE_RE.sub("", raw)
    raw = _ENGLISH_WORKLOAD_RE.sub(
        lambda m: f"({humanize_workload(m.group(1)).lower()})",
        raw,
    )
    raw = _CAPABILITY_RE.sub(lambda m: humanize_capability(m.group(0)), raw)
    raw = raw.replace("`", "")
    raw = re.sub(r"\s{2,}", " ", raw).strip(" ·:-")
    if len(raw) > max_len:
        raw = raw[: max_len - 1].rstrip(" ·,;-:") + "…"
    return raw
