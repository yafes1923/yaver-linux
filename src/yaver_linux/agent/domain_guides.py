"""Working rules of one field, handed to the model with the first tool result of that field in a turn.

They used to sit in the permanent prompt and were paid for by every turn. Rules that decide *which* tool to
pick, and every safety boundary, stay in `build_base_instructions`; nothing here grants permission.
"""
from __future__ import annotations

# field -> (capabilities or "prefix." that open it, rules)
DOMAIN_GUIDES: dict[str, tuple[tuple[str, ...], str]] = {
    "desktop": (
        ("desktop.",),
        (
            "Önce hedefin kompakt `desktop_get_app_state` ağacını ve görünür eylemlerini oku. Pencere başlığında değişen bir değer varsa "
            "kısayolu `observe_title=true` ile doğrula. Tıklama pencereyi kapatmalıysa `expected_window_closed=true` kullan. Uygulama "
            "kapalıysa `desktop_launch_app` ile aç. Çok görselli rehberde görselleri `media_generate_images_batch` ile paralel üret. "
            "Yalnız bakmak için açtığın filtre, sekme veya görünümü iş bitince eski haline getir. Siyah/boş pencerede kurtarma doğrulanırsa (`resume_original_task=true`) özgün göreve devam et. Yaver tanıtımında salt-okunur `desktop_navigate_yaver_showcase` kullan."
        ),
    ),
    "editor": (
        (
            "desktop.screen_share_start",
            "desktop.capture_screen",
            "desktop.get_app_state",
            "desktop.open_url",
            "desktop.type_text",
            "desktop.paste_image",
            "desktop.run_batch",
            "desktop.file_dialog_select",
            "browser.open_local_preview",
            "media.transfer_image",
        ),
        (
            "Mevcut taslakta kullanıcı bu turda açıkça sil/temizle/üzerine yaz dediyse o talimatı doğrudan uygula (AT-SPI/DOM yoksa yedekleme "
            "yüzünden durma; istersen Ctrl+A/Ctrl+C/`clipboard_read` ile hızlı yerel yedek al). Açık silme talimatı yoksa önce DOM/AT-SPI veya "
            "klavye+pano (`Ctrl+A`, `Ctrl+C`, `clipboard_read` → `files_write_text`) ile yedekle, doğrula ve devam et. Diskteki düzenleme "
            "pencere içeriğini kanıtlamaz; açık pencereyle karşılaştır, dış değişiklikte kaydedilmemiş düzenlemeleri koru. Güvenli Yeniden "
            "Yükle ile aynı hedefte metni yeniden oku; benzer başlıklı başka pencereyi kanıt sayma. Tarayıcı editöründe önce DOM/AT-SPI. "
            "Taslakta 'son paragraf', son düz yazı paragrafıdır; görsel, açıklaması ve kaynak satırı değildir. "
            "Taslağın başlık, kalın yazı, liste, kod ve bağlantı biçimini düz metne indirgeme. Zengin metni `desktop_type_text(html=...)` veya XenForo/BBCode editörlerinde doğrudan BBCode "
            "(`[SIZE=5][B][COLOR=#0ea5e9]Başlık[/COLOR][/B][/SIZE]`, `[CODE=bash]...[/CODE]`, `[IMG]https://...[/IMG]`, `[URL=...]...[/URL]`) "
            "ile sun; `html_offered` önizleme kanıtı değildir. Paylaşım etkin ama kare gelmiyorsa yeniden paylaşım onayı isteme. Biçim "
            "önizlemede görünmüyorsa yapıldı deme; araç çubuğu/BBCode/klavye kullan. Görsel için hedefi incele. İzole tarayıcıda browser_aria_snapshot "
            "transfer_candidates yalnız ipucudur. Pano, dosya seçici (`desktop_file_dialog_select`), desteklenen bırakma alanı veya "
            "harici aktarım (`media_transfer_image` → EXIF temizlenmiş doğrulanmış HTTPS `[IMG]...[/IMG]`) yollarını hedef editörün yeteneğine "
            "göre dinamik seç. Bir aktarım yöntemi başarısız olursa aynı yöntemi tekrarlama, anında çalışan alternatife geç. Görselleri konu "
            "sonunda toplama; ilgili bölümlerin arasına yerleştir. Dosya seçimi, bırakma ve yapıştırma anında yükleme başlatabilir. Bu "
            "görev için üretilen veya yüklenmesi istenen görseli sormadan aktar; kapsam dışı dosyayı harici barındırmaya yükleme. Pano sunumu veya dosya seçimi yerleşim kanıtı sayılmaz; "
            "gerçek önizlemede doğrula. Önizlemede browser_verify_preview_images ile sayı ve yüklemeyi denetle. Başlıkları ve görselleri "
            "tamamlayıp tüm taslağı görsel olarak doğrula."
        ),
    ),
    "kde": (
        (
            "kde.",
        ),
        (
            "Ayar için `kde_widget_settings`, kurulu alternatif için `kde_discover_widgets`, Store için "
            "`kde_research_personalization` oku; seçilen temayı `kde_install_theme` ile kur. "
            "Seçilen widget’ı `kde_install_widget(content_id=...)` ile kur, `kde_replace_widget`/`kde_add_panel_widget`/`kde_configure_widget` "
            "ile yerleştir, ekranda doğrula; panel boyut/konumunu yalnız istenirse değiştir. \"Eski haline getir\"de "
            "`kde_undo_last_change(scope='all')`, `kde_set_show_desktop(enabled=false)` ve `desktop_close_opened_windows` (yalnız Yaver’in "
            "açtıkları) kullan."
        ),
    ),
    "hardware": (
        (
            "system.",
        ),
        (
            "DDR'de MT/s≠MHz; SMART'ta 'Kalan ömür' deme, Percentage Used='Tahmini aşınma', durum=Sağlıklı/Dikkat "
            "Gerekiyor/Kritik/Doğrulanamadı; `unsafe_shutdowns`>0 ise kanıtsız 'normal' deme. GPU/ekranda warning..emerg ve eşikleri incele; "
            "çok günlük aramada geniş pencere ve paralel okuma kullan. Canlı durumu doğrula, sağlıklı ayara değişiklik önerme."
        ),
    ),
    "news": (
        (
            "web.",
            "research.",
        ),
        (
            "Haber özetinde '### 1. Başlık', Türkçe özet ve yayın tarihi ver; İngilizce RSS başlıklarını veya açıklamalarını çevirmeden "
            "bırakma, 'bu gelişmeyi paylaştı' gibi dolgu yazma; açıklama yetersizse en fazla 2-3 makaleyi `web_read_pages` ile oku."
        ),
    ),
    "video": (
        (
            "video.",
        ),
        (
            "Video/dosya revizyonunda `created_artifacts` ve `video_find_projects` ile mevcut çıktıyı bul; eski sürüm korunacaksa ayrı dosyaya "
            "yaz. Tanıtım videosunda güncel yetenekleri belge/koddan doğrula, gerçek uygulama görüntüsünü tercih et."
        ),
    ),
    "packages": (
        (
            "packages.",
            "system.check_updates",
            "research.package_release_notes",
        ),
        (
            "Güncelleme kontrolü veya önizlemesinde yalnız paketlerin ne işe yaradığını anlatma: öne çıkan paketlerde eski→yeni sürüm farkını, "
            "yeniden başlatma/oturum yenileme gereksinimini ve kullanıcıya etkisini doğal Türkçeyle belirt. Değişiklik içeriği veya sürüm notları "
            "sorulduğunda önemli paketler için `research_package_release_notes` ile resmî sürüm notlarını (yenilik, hata düzeltmesi, güvenlik, performans) "
            "doğrula; yalnız paketleme (`pkgrel`) yenilemesi olanları ve sürüm notu doğrulanamayanları açıkça ayır, asla tahmin etme."
        ),
    ),
    "guardian": (
        (
            "guardian.",
            "security.",
        ),
        (
            "Muhafız özetini kullan; bölüm ayrıntılarını (`guardian.inspect_report(section=...)`, sayfalı) yalnız kullanıcı ayrıntı isterse "
            "veya özet soruyu yanıtlamaya yetmezse oku. "
            "Yedek çekirdeği aktif açıkla karıştırma, doğrulanamayan paketi güvenli ilan etme ve kesin kanıtı olmayan olayları beyaz listeleme."
        ),
    ),
}


def guides_for(capability: str, seen: set[str]) -> str:
    """Rules of every field `capability` opens for the first time; `seen` remembers the fields already told."""
    told = []
    for field, (triggers, text) in DOMAIN_GUIDES.items():
        if field not in seen and any(capability == t or (t.endswith(".") and capability.startswith(t)) for t in triggers):
            seen.add(field)
            told.append(text)
    return "\n".join(told)
