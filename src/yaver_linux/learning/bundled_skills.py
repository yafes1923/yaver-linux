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
import threading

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
from .store import PROTECTION_LABELS_TR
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

# 6 plain-Turkish user-facing skill categories (shared with Learning Center UI)
USER_SKILL_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("core_system", "Temel sistem becerileri"),
    ("desktop_browser", "Masaüstü ve tarayıcı"),
    ("research_news", "Araştırma ve haberler"),
    ("files_documents", "Dosya ve belge işlemleri"),
    ("system_security", "Sistem ve güvenlik"),
    ("personal_skills", "Kişisel beceriler"),
)

USER_SKILL_CATEGORY_MAP: dict[str, str] = dict(USER_SKILL_CATEGORIES)

# 10 Mandatory Core Skills — NEVER deletable by automatic or manual cleanup.
# Separate from learned app method records (a faulty learned app method can be disabled/fixed
# while the mandatory core capability itself remains intact).
MANDATORY_CORE_SKILLS: tuple[dict[str, Any], ...] = (
    {
        "slug": "core_fast_keyboard",
        "title_tr": "Hızlı klavye kontrolü",
        "plain_summary_tr": "Açık pencerelere metin yazma, kısayol tuşu gönderme ve hızlı form doldurma işlemlerini güvenli izin sınırında yürütür.",
        "example_command_tr": "KWrite penceresine toplantı notlarını yaz ve Ctrl+S ile kaydet",
        "allowed_capabilities": ["desktop.type_text", "desktop.press_key"],
        "min_mode": "root",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
    {
        "slug": "core_fast_mouse",
        "title_tr": "Hızlı fare kontrolü",
        "plain_summary_tr": "Erişilebilirlik ağacı veya hedefli koordinatla tıklama, kaydırma ve sürükleme işlemlerini akıcı biçimde yapar.",
        "example_command_tr": "Açık pencerede Kaydet düğmesine tıkla ve sayfayı aşağı kaydır",
        "allowed_capabilities": ["desktop.click", "desktop.scroll", "desktop.drag"],
        "min_mode": "root",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
    {
        "slug": "core_screen_ocr",
        "title_tr": "Ekran analizi ve OCR",
        "plain_summary_tr": "Ekrandaki pencere yapısını erişilebilirlik ağacıyla okur; gerektiğinde ekran görüntüsü ve metin tanıma (OCR) ile doğrular.",
        "example_command_tr": "Ekrandaki hata mesajını oku ve ne anlama geldiğini açıkla",
        "allowed_capabilities": ["desktop.get_app_state", "desktop.screenshot"],
        "min_mode": "advice",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
    {
        "slug": "core_cursor_tracking",
        "title_tr": "İmleç takibi ve odak koruması",
        "plain_summary_tr": "Fiziksel girdi öncesinde ve sırasında doğru pencerenin odakta kalmasını ve imleç konumunun kullanıcıyı bölmemesini sağlar.",
        "example_command_tr": "Odaktaki pencereyi kontrol et ve yalnız hedef uygulamada işlem yap",
        "allowed_capabilities": ["desktop.focused_window", "desktop.activate_window"],
        "min_mode": "advice",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
    {
        "slug": "core_kde_wayland_windows",
        "title_tr": "KDE Wayland pencere yönetimi",
        "plain_summary_tr": "KDE Plasma Wayland oturumunda pencereleri listeler, öne getirir, taşır ve yeniden boyutlandırır.",
        "example_command_tr": "Açık pencereleri listele ve tarayıcıyı öne getir",
        "allowed_capabilities": ["desktop.list_windows", "desktop.activate_window", "desktop.move_window", "desktop.resize_window"],
        "min_mode": "advice",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
    {
        "slug": "core_files_terminal",
        "title_tr": "Dosya ve terminal işlemleri",
        "plain_summary_tr": "Klasörleri inceler, belgeleri okur/yazar ve güvenli izin sınırında salt okunur veya onaylı sistem komutlarını çalıştırır.",
        "example_command_tr": "Belgeler klasöründeki en büyük dosyaları listele",
        "allowed_capabilities": ["files.list_dir", "files.read_text", "system.run_command"],
        "min_mode": "advice",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
    {
        "slug": "core_voice_barge_in",
        "title_tr": "Sesli iletişim ve söz kesme",
        "plain_summary_tr": "Türkçe konuşmayı algılar, yanıtları seslendirir ve kullanıcı konuşmaya başladığında oynatmayı anında durdurur.",
        "example_command_tr": "Sesli modda konuşurken sözümü kesmeden yeni komutumu dinle",
        "allowed_capabilities": ["audio.stt", "audio.tts", "audio.barge_in"],
        "min_mode": "advice",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
    {
        "slug": "core_safe_execution",
        "title_tr": "Güvenli işlem yürütme",
        "plain_summary_tr": "Sadece Öneri ve Root izin sınırlarını, Polkit ve KDE Portal onaylarını ve kişisel veri korumasını her işlemde zorunlu tutar.",
        "example_command_tr": "Bu paketi kurmadan önce bağımlılık önizlemesini göster ve onayım olmadan başlatma",
        "allowed_capabilities": ["security.permission_gate"],
        "min_mode": "advice",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
    {
        "slug": "core_task_verification",
        "title_tr": "Görev sonucu doğrulama",
        "plain_summary_tr": "Tamamlandığı söylenen her işlemin dosya, sistem durumu veya pencere içeriğiyle gerçekten gerçekleştiğini kontrol eder.",
        "example_command_tr": "Değişikliği uyguladıktan sonra gerçekten kaydedildiğini doğrula",
        "allowed_capabilities": ["desktop.get_app_state", "files.read_text"],
        "min_mode": "advice",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
    {
        "slug": "core_error_recovery_security",
        "title_tr": "Hata kurtarma ve güvenlik mekanizmaları",
        "plain_summary_tr": "Başarısız adımlarda güvenli alternatiflere geçer, geri alma yedeği korur ve Muhafız güvenlik izlemesini kesintisiz sürdürür.",
        "example_command_tr": "Hata veren adımı güvenli yoldan tekrar dene ve değişiklikten önce yedek al",
        "allowed_capabilities": ["guardian.status", "security.rollback"],
        "min_mode": "advice",
        "user_category_key": "core_system",
        "user_category_tr": "Temel sistem becerileri",
    },
)

MANDATORY_CORE_SLUGS: frozenset[str] = frozenset(item["slug"] for item in MANDATORY_CORE_SKILLS)

_VALUABLE_SKILL_SLUGS: frozenset[str] = frozenset({
    "sys_failed_services_check",
    "sys_crash_coredump_analyze",
    "sys_performance_bottleneck",
    "sys_ssd_smart_health",
    "net_dns_connectivity_diag",
    "audio_pipewire_output_diag",
    "audio_microphone_input_check",
    "desk_wayland_xwayland_troubleshoot",
    "desk_undo_customization",
    "game_launch_troubleshooting",
    "game_proton_compatibility_guide",
    "dev_dependency_audit",
})

_VALUABLE_SKILL_CATEGORIES: frozenset[str] = frozenset({
    "security_backup_recovery",
    "package_troubleshoot",
    "documents_files_code",
})

_EXAMPLE_COMMANDS_BY_SLUG: dict[str, str] = {
    "linux_install_program": "VLC uygulamasını güvenli kaynaktan kurmak için önizleme hazırla",
    "linux_uninstall_program": "Kurulu GIMP programını bağımlılıklarını göstererek kaldır",
    "linux_system_update_preview": "Sistemde bekleyen güncellemeleri kontrol et",
    "linux_check_app_installed": "Sistemimde LibreOffice kurulu mu kontrol et",
    "linux_list_installed_apps": "Bilgisayarımda kurulu uygulamaları listele",
    "linux_flatpak_vs_native_choice": "OBS Studio için resmî depo mu Flatpak mi daha uygun?",
    "linux_appimage_portable_usage": "İndirdiğim AppImage dosyasını güvenle nasıl çalıştırırım?",
    "linux_launch_or_switch_app": "Dolphin dosya yöneticisini aç veya öne getir",
    "win_alt_office_suite": "Microsoft Office yerine Linux'ta hangi programları kullanabilirim?",
    "win_alt_photo_graphics": "Photoshop yerine Linux'ta hangi uygulamayı önerirsin?",
    "win_alt_video_audio_edit": "Premiere Pro yerine Linux'ta video düzenleme alternatifi nedir?",
    "win_alt_media_players": "Linux'ta en iyi video ve müzik oynatıcıları hangileri?",
    "win_alt_archive_pdf": "WinRAR ve Adobe Acrobat yerine Linux'ta ne kullanabilirim?",
    "win_alt_browser_comms": "Linux'ta telefon eşleştirme ve mesajlaşma alternatifleri neler?",
    "win_alt_dev_notepad": "Notepad++ yerine Linux'ta hangi kod editörünü kullanmalıyım?",
    "win_alt_run_windows_apps": "Zorunlu bir Windows programını Linux'ta nasıl çalıştırabilirim?",
    "pkg_diagnose_update_errors": "Sistem güncellemesi hata veriyor, nedenini incele",
    "pkg_lock_file_troubleshoot": "Paket yöneticisi kilitli hatası veriyor, durumu kontrol et",
    "pkg_dependency_conflict_guide": "Paket bağımlılık çakışması hatasını nasıl çözerim?",
    "pkg_keyring_signature_fix": "Paket imza ve anahtarlık hatasını tanılama adımlarını göster",
    "pkg_mirror_slow_download": "Paket indirmeleri çok yavaş, depo yansılarını kontrol et",
    "pkg_missing_shared_library": "Uygulama eksik kitaplık hatasıyla açılmıyor, kontrol et",
    "pkg_orphan_packages_review": "Artık kullanılmayan yetim paketleri listele",
    "pkg_integrity_verify": "Kurulu paketlerin dosya bütünlüğünü doğrula",
    "sys_cleanup_inspect": "Gereksiz önbellek ve disk temizliği için nelerin temizlenebileceğini incele",
    "sys_disk_space_hogs": "Diskte en çok yer kaplayan klasörleri bul",
    "sys_ssd_smart_health": "SSD disk sağlığını ve SMART durumunu kontrol et",
    "sys_high_cpu_ram_processes": "En çok CPU ve RAM kullanan programları göster",
    "sys_performance_bottleneck": "Bilgisayarım yavaşladı, performans darboğazını incele",
    "sys_power_profile_manage": "Mevcut güç profilini kontrol et",
    "sys_failed_services_check": "Hata veren sistem servislerini listele",
    "sys_crash_coredump_analyze": "Son uygulama çökme günlüklerini incele",
    "net_dns_connectivity_diag": "İnternet bağlantısı ve DNS gecikmesini kontrol et",
    "net_wifi_interface_inspect": "Wi-Fi ve aktif ağ bağlantısı durumumu göster",
    "audio_pipewire_output_diag": "Hoparlörden ses gelmiyor, ses çıkışını kontrol et",
    "audio_microphone_input_check": "Mikrofonum algılanmıyor, ses giriş aygıtlarını denetle",
    "hw_bluetooth_troubleshoot": "Bluetooth servisi ve bağlı aygıtların durumunu kontrol et",
    "hw_usb_peripheral_inspect": "Bilgisayara bağlı USB aygıtlarını listele",
    "hw_display_refresh_scaling": "Monitör çözünürlüğü, yenileme hızı ve ölçekleme durumunu göster",
    "hw_full_inventory_inspect": "Bilgisayarımın işlemci, ekran kartı ve bellek donanım bilgilerini göster",
    "desk_inspect_current_setup": "Mevcut KDE masaüstü tema ve panel ayarlarımı incele",
    "desk_dark_light_theme": "Masaüstünü koyu temaya geçir ve vurgu rengini mavi yap",
    "desk_panel_position_height": "Görev çubuğunun yüksekliğini ve konumunu ayarla",
    "desk_pin_unpin_taskbar": "Brave tarayıcıyı görev çubuğuna sabitle",
    "desk_widgets_manage": "Panele sistem izleyici widget'ı ekle",
    "desk_wallpaper_and_splash": "Masaüstü duvar kâğıdını değiştir",
    "desk_animations_effects": "Masaüstü pencere animasyonlarını biraz hızlandır",
    "desk_kwin_window_rules_decoration": "Pencere dekorasyonu ve KWin kurallarını incele",
    "desk_kwin_screen_edges_corners": "KDE ekran köşesi ve kenar döşeme ayarlarını kontrol et",
    "desk_wayland_xwayland_troubleshoot": "Wayland pencere ölçekleme ve bulanıklık sorununu incele",
    "desk_undo_customization": "Son yaptığım masaüstü tema değişikliğini geri al",
    "game_gpu_driver_vulkan_check": "Ekran kartı sürücüm ve Vulkan desteği düzgün çalışıyor mu?",
    "game_steam_library_check": "Steam kurulumumu ve oyun kütüphanemi kontrol et",
    "game_proton_compatibility_guide": "Bu Windows oyunu Steam Proton ile Linux'ta çalışır mı?",
    "game_launch_troubleshooting": "Açılmayan veya çöken oyunun nedenini incele",
    "game_fps_performance_tools": "Oyunlarda FPS göstergesi ve GameMode durumunu kontrol et",
    "game_non_steam_launchers": "Epic Games ve GOG oyunlarını Linux'ta nasıl oynarım?",
    "game_controller_gamepad_check": "Bağlı oyun kolu algılanıyor mu kontrol et",
    "game_wayland_fullscreen_hdr": "Wayland tam ekran oyun ve VRR/Hz durumunu incele",
    "sec_guardian_status_check": "Muhafız güvenlik ve koruma durumunu kontrol et",
    "sec_malware_file_scan": "İndirilenler klasöründeki bu dosyayı güvenle tara",
    "sec_snapshot_backup_status": "Sistem anlık görüntü ve yedekleme durumumu kontrol et",
    "sec_external_backup_guide": "Kişisel dosyalarım için güvenli harici yedekleme planı hazırla",
    "sec_system_recovery_guide": "Açılmayan Linux sistemini snapshot ile nasıl kurtarırım?",
    "sec_permissions_sudo_safety": "İnternetten bulduğum bu komutun güvenlik riskini değerlendir",
    "sec_firewall_network_ports": "Güvenlik duvarı durumunu ve açık yerel ağ portlarını kontrol et",
    "sec_portal_wayland_health": "Wayland masaüstü izinleri ve XDG Portal sağlığını kontrol et",
    "doc_compare_two": "Bu iki belge arasındaki farkları karşılaştır",
    "doc_meeting_notes": "Bu toplantı notundan özet tutanak ve yapılacaklar listesi çıkar",
    "doc_translate_preserve": "Bu belgeyi biçimini bozmadan İngilizceye çevir",
    "data_table_analyze": "Bu CSV tablosundaki temel istatistikleri ve hataları incele",
    "files_duplicate_report": "Belgeler klasöründeki yinelenen dosyaları raporla",
    "files_organize_folder": "İndirilenler klasörünü dosya türlerine göre düzenleme planı hazırla",
    "code_review_file": "Bu kod dosyasını hata ve güvenlik açısından gözden geçir",
    "code_write_tests": "Bu Python modülü için birim testleri yaz",
    "dev_dependency_audit": "Proje bağımlılıklarındaki güvenlik açıklarını denetle",
}


def classify_skill_user_category(skill: dict[str, Any]) -> tuple[str, str]:
    """Map any skill (mandatory core, bundled, or learned) to one of the 6 plain-Turkish user categories."""
    slug = str(skill.get("slug") or "").strip().lower()
    if skill.get("is_mandatory_core") or skill.get("origin") == "mandatory_core" or slug in MANDATORY_CORE_SLUGS:
        return "core_system", USER_SKILL_CATEGORY_MAP["core_system"]

    explicit_key = str(skill.get("user_category_key") or "").strip().lower()
    if explicit_key in USER_SKILL_CATEGORY_MAP:
        return explicit_key, USER_SKILL_CATEGORY_MAP[explicit_key]

    cat = str(skill.get("category") or "").strip().lower()
    caps = {str(c).strip().lower() for c in (skill.get("allowed_capabilities") or [])}
    tags = {str(t).strip().lower() for t in (skill.get("domain_tags") or [])}
    blob = normalize_turkish_text(f"{slug} {skill.get('title_tr', '')} {skill.get('description_tr', '')}")

    # 1. Araştırma ve haberler
    if (
        slug in ("game_proton_compatibility_guide", "dev_dependency_audit")
        or any(c.startswith(("web.", "news.", "research.")) for c in caps)
        or bool(tags & {"research", "news", "web", "haber"})
        or slug.startswith(("research_", "news_", "web_"))
        or re.search(r"\b(?:haber|arastirma|kaynak\s+dogrula|internet\s+arastirma)\b", blob)
    ):
        return "research_news", USER_SKILL_CATEGORY_MAP["research_news"]

    # 2. Masaüstü ve tarayıcı
    if (
        cat == "desktop_customization"
        or slug in ("linux_launch_or_switch_app", "win_alt_browser_comms", "game_wayland_fullscreen_hdr", "hw_display_refresh_scaling")
        or slug.startswith(("kde_", "desktop_", "browser_", "desk_", "clipboard_", "interaction_"))
        or any(c.startswith(("desktop.", "browser.")) for c in caps)
    ):
        return "desktop_browser", USER_SKILL_CATEGORY_MAP["desktop_browser"]

    # 3. Dosya ve belge işlemleri
    if (
        cat == "documents_files_code"
        or slug in (
            "win_alt_office_suite", "win_alt_archive_pdf", "win_alt_photo_graphics",
            "win_alt_video_audio_edit", "win_alt_media_players", "win_alt_dev_notepad",
        )
        or slug.startswith(("doc_", "office_", "files_", "data_", "code_"))
        or any(c.startswith(("office.", "files.")) for c in caps)
    ):
        return "files_documents", USER_SKILL_CATEGORY_MAP["files_documents"]

    # 4. Sistem ve güvenlik
    if (
        cat in ("security_backup_recovery", "packages_apps", "package_troubleshoot", "system_health_perf", "gaming_drivers")
        or slug == "win_alt_run_windows_apps"
        or slug.startswith(("sec_", "pkg_", "sys_", "packages_", "guardian_", "game_"))
        or any(c.startswith(("packages.", "guardian.", "system.")) for c in caps)
    ):
        return "system_security", USER_SKILL_CATEGORY_MAP["system_security"]

    # 5. Temel sistem becerileri (donanım, ses, ağ tanılaması)
    if cat == "network_audio_hw" or slug.startswith(("net_", "audio_", "hw_")):
        return "core_system", USER_SKILL_CATEGORY_MAP["core_system"]

    # 6. Kişisel beceriler (sonradan öğrenilen kişisel iş akışları)
    return "personal_skills", USER_SKILL_CATEGORY_MAP["personal_skills"]


def classify_skill_protection(skill: dict[str, Any]) -> tuple[str, str]:
    """Classify a skill into `mandatory_core`, `protected_valuable`, or `cleanable`."""
    slug = str(skill.get("slug") or "").strip().lower()
    if skill.get("is_mandatory_core") or skill.get("origin") == "mandatory_core" or slug in MANDATORY_CORE_SLUGS:
        return "mandatory_core", PROTECTION_LABELS_TR["mandatory_core"]

    if bool(skill.get("pinned")) or bool(skill.get("protected")):
        return "protected_valuable", PROTECTION_LABELS_TR["protected_valuable"]

    cat = str(skill.get("category") or "").strip().lower()
    if (
        slug in _VALUABLE_SKILL_SLUGS
        or cat in _VALUABLE_SKILL_CATEGORIES
        or bool(skill.get("is_bundled"))
    ):
        return "protected_valuable", PROTECTION_LABELS_TR["protected_valuable"]

    # Learned skills in valuable domains stay protected_valuable while healthy
    status = str(skill.get("status") or "active").strip().lower()
    if status not in ("deprecated", "tampered", "archived"):
        u_key, _ = classify_skill_user_category(skill)
        blob = normalize_turkish_text(f"{slug} {skill.get('title_tr', '')} {skill.get('description_tr', '')}")
        if u_key in ("research_news", "system_security", "files_documents") or re.search(
            r"\b(?:kurtarma|guvenlik|hata\s+coz|belge|haber|arastirma)\b", blob
        ):
            return "protected_valuable", PROTECTION_LABELS_TR["protected_valuable"]

    return "cleanable", PROTECTION_LABELS_TR["cleanable"]


def generate_skill_example_command(skill: dict[str, Any]) -> str:
    """Return a natural plain-Turkish example user command for a skill."""
    explicit = str(skill.get("example_command_tr") or "").strip()
    if explicit:
        return explicit
    slug = str(skill.get("slug") or "").strip().lower()
    if slug in _EXAMPLE_COMMANDS_BY_SLUG:
        return _EXAMPLE_COMMANDS_BY_SLUG[slug]
    title = str(skill.get("title_tr") or "").strip()
    if title:
        low_title = title[0].lower() + title[1:]
        return f"«{low_title}» işlemini benim için uygula"
    return "Bu beceriyi uygun görevde uygula"


def build_skill_plain_fields(skill: dict[str, Any]) -> dict[str, Any]:
    """Build user-friendly category, plain summary, example command, and 3-tier protection metadata."""
    u_key, u_label = classify_skill_user_category(skill)
    prot_tier, prot_label = classify_skill_protection(skill)
    plain_sum = str(skill.get("plain_summary_tr") or skill.get("description_tr") or "").strip()
    # Clean any stray markdown backticks for crisp UI readability
    plain_sum = re.sub(r"`([^`]+)`", r"\1", plain_sum)
    example_cmd = generate_skill_example_command(skill)
    is_core = prot_tier == "mandatory_core"
    is_bundled = bool(skill.get("is_bundled"))
    can_perm_delete = bool(
        not is_core
        and not is_bundled
        and not bool(skill.get("pinned"))
        and not bool(skill.get("protected"))
    )
    return {
        "user_category_key": u_key,
        "user_category_tr": u_label,
        "plain_summary_tr": plain_sum,
        "example_command_tr": example_cmd,
        "protection_tier": prot_tier,
        "protection_label_tr": prot_label,
        "is_mandatory_core": is_core,
        "can_disable": not is_core,
        "can_permanently_delete": can_perm_delete,
    }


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


_CATALOG_CACHE: dict[tuple[str, str], tuple[int, str, dict[str, str], list[dict[str, Any]], dict[str, dict[str, Any]]]] = {}
_REFUSED: dict[str, frozenset[int]] = {}  # catalogue SHA-256 -> refused entry indices
_FROM_CATALOGUE = frozenset({"schema_version", "catalog_version", "catalog_sha256", "categories", "_raw_skills", "_by_slug"})
_LOADING = threading.RLock()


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
        self._custom_guard = guard is not None
        self._guard = guard or LearningSecurityGuard()

    def __getattr__(self, name: str) -> Any:
        """Read and security-check the catalog lazily when first accessed, not at startup."""
        if name not in _FROM_CATALOGUE:
            raise AttributeError(name)
        with _LOADING:
            if name not in self.__dict__:
                self.__dict__.update(self._load_catalog())
        return self.__dict__[name]

    def _load_catalog(self) -> dict[str, Any]:
        read: dict[str, Any] = {
            "schema_version": 1,
            "catalog_version": "6.8.0",
            "catalog_sha256": "",
            "categories": {},
            "_raw_skills": [],
            "_by_slug": {},
        }
        if not self.catalog_path.is_file() or self.catalog_path.is_symlink():
            return read
        raw_bytes = self.catalog_path.read_bytes()
        digest = hashlib.sha256(raw_bytes).hexdigest()
        read["catalog_sha256"] = digest
        cache_key = (str(self.catalog_path.resolve()), digest)
        default_guard = type(self._guard) is LearningSecurityGuard
        if not self._custom_guard and (not default_guard or digest in _REFUSED):
            cached = _CATALOG_CACHE.get(cache_key)
            if cached is not None:
                sc_ver, cat_ver, cats, loaded_c, by_slug_c = cached
                return {
                    "schema_version": sc_ver,
                    "catalog_version": cat_ver,
                    "catalog_sha256": digest,
                    "categories": dict(cats),
                    "_raw_skills": [dict(x) for x in loaded_c],
                    "_by_slug": {k: dict(v) for k, v in by_slug_c.items()},
                }
        data = json.loads(raw_bytes.decode("utf-8"))
        read["schema_version"] = int(data.get("schema_version") or 1)
        read["catalog_version"] = str(data.get("catalog_version") or "6.8.0")
        read["categories"] = {str(k): str(v) for k, v in (data.get("categories") or {}).items()}

        loaded: list[dict[str, Any]] = []
        by_slug: dict[str, dict[str, Any]] = {}
        known = _REFUSED.get(digest) if default_guard else None
        refused: set[int] = set()
        for number, item in enumerate(data.get("skills") or []):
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
            if number in known if known is not None else not self._guard.inspect_text(" ".join(text_parts), max_len=6000).allowed:
                refused.add(number)
                continue

            entry = dict(item)
            entry["slug"] = slug
            entry["min_mode"] = mode
            entry["allowed_capabilities"] = caps
            loaded.append(entry)
            by_slug[slug] = entry

        if known is None and default_guard:
            if len(_REFUSED) >= 16:
                _REFUSED.clear()
            _REFUSED[digest] = frozenset(refused)

        if not self._custom_guard:
            if len(_CATALOG_CACHE) >= 8:
                _CATALOG_CACHE.clear()
            _CATALOG_CACHE[cache_key] = (
                read["schema_version"],
                read["catalog_version"],
                dict(read["categories"]),
                [dict(x) for x in loaded],
                {k: dict(v) for k, v in by_slug.items()},
            )

        read["_raw_skills"] = loaded
        read["_by_slug"] = by_slug
        return read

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
        adapted.update(build_skill_plain_fields(adapted))
        return adapted

    def list_core_skills(self) -> list[dict[str, Any]]:
        """Return the 10 mandatory core skills (never deletable by automatic or manual cleanup)."""
        out: list[dict[str, Any]] = []
        for item in MANDATORY_CORE_SKILLS:
            entry = {
                "slug": item["slug"],
                "category": "core_system",
                "category_tr": "Temel sistem becerileri",
                "title_tr": item["title_tr"],
                "description_tr": item["plain_summary_tr"],
                "plain_summary_tr": item["plain_summary_tr"],
                "example_command_tr": item["example_command_tr"],
                "min_mode": item["min_mode"],
                "allowed_capabilities": list(item["allowed_capabilities"]),
                "preconditions": ["Yaver çalışma ortamı etkin olmalı."],
                "verification": ["İşlem sonucu sistem veya arayüz durumuyla doğrulanır."],
                "rollback_tr": "Zorunlu temel beceridir; devre dışı bırakılamaz ve silinemez.",
                "execution_mode": "core_builtin",
                "execution_mode_tr": "Zorunlu Çekirdek Yetenek",
                "verified_on_current_os": True,
                "verification_tier": "verified",
                "verification_badge_tr": "Zorunlu temel beceri (korunur)",
                "origin": "mandatory_core",
                "origin_badge_tr": "Zorunlu Temel Beceri",
                "is_mandatory_core": True,
                "is_bundled": False,
                "is_evolved": False,
                "version": 1,
                "status": "active",
                "integrity_ok": True,
                "success_count": 0,
                "failure_count": 0,
                "consecutive_failures": 0,
                "confidence": 0.99,
                "provider_origin": "core",
                "needs_revalidation": False,
                "revalidation_reason_tr": "",
                "updated_at": 0.0,
                "created_at": 0.0,
            }
            entry.update(build_skill_plain_fields(entry))
            out.append(entry)
        return out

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
