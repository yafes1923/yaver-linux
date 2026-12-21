# Değişiklik Günlüğü (CHANGELOG)

Bu dosya [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/) düzenini ve [Semantik Sürümleme (`vX.Y.Z`)](https://semver.org/lang/tr/) kurallarını izler.

## [Yayınlanmadı]

> `v1.0.0` kararlı sürüm hazırlığı aşamasındadır; Ed25519 güven kökü açık anahtarı yerleştirilip sahip onayıyla etiketlendiğinde sürüm notları yayımlanacaktır.

### Doğrulanan Yeni Geliştirmeler (21 Aralık 2026)
- **Ekran Farkındalığı ve Ortak Uygulama Bağlamı:** `screen_awareness.py` (doğal Türkçe işaret soruları, KWin → `cursor_context` → AT-SPI → taze kare sırası, görmeden iddia etmeme) ve `app_context.py` (6 ekran için ekran görüntüsüz yapılandırılmış ortak bağlam, profil yalıtımı, önbellek tazelik algılama).
- **PipeWire Tekil Tüketici ve Görev Kurtarma:** `portal.py`, `screen_share.py`, `desktop_backend.py` tekil tüketici durum makinesi, deadlock koruması, taze `OpenPipeWireRemote` `fd` yenilemesi ve alternatif yöntem zinciri; `task_context.py`, `strategy_monitor.py`, `continuation.py`, `turn_outcome.py` yan etki idempotency, görev kontrol noktaları ve tekil doğal Türkçe ilerleme göstergesi (`TaskProgressStrip.qml`).
- **Muhafız Sade Kart Tasarımı, Brave v2 / Python Ayrımı ve Gerçek Güvenlik Bildirimleri:** `package_coverage.py` şema v2 (Brave Chromium sürüm doğrulaması), `coverage_scanner.py` Python `etkilenen/toplam` ve `pacman -Qo` ayrımı, aktif/yedek çekirdek ayrımı, ertelenmiş sayfalı `guardian.inspect_report`, 8 durumsal önerili sade kart veri modeli (`guardian_alerts.py`, `HealthSecurityPage.qml`) ve kapalı Yaver'de de çalışan dedup/sessiz-saat uyumlu güvenlik + düzeltme bildirim motoru (`guardian_notifications.py`).
- **Dinamik Sohbet Tasarımı ve Lazy Gömülü Video Oynatıcı:** Saatlik/haftalık hava durumu, karşılaştırma, haber, finans/zaman serisi, harita/rota, güvenli deklaratif hesaplayıcı, açılır teknik ayrıntı ve yalnız tıklanınca yüklenen `offTheRecord` gömülü video oynatıcı (`VideoEmbedCard.qml`).
- **Oyun Modu Telemetrisi ve Öğrenme Merkezi İstatistikleri:** Salt-okunur RAM/CPU/GPU/zram/PSI/Disk I/O ve Yaver/Muhafız/geliştirici ajan ayrı PSS ölçümü; Öğrenme Merkezi'nde uydurmasız gerçek A/B karşılaştırması, eskiyen ders temizliği ve güvenli ders düzenleme/devre dışı bırakma/silme.
- **Proaktif Asistan, Kişisel Sabah Brifingi, Faz 7 Kişisel Bilgi Merkezi, Güvenli Geri Alma ve Gizlilik Merkezi:** 8 sıfır-LLM yerel kontrol (`proactive_assistant.py`), kapalı zamanlayıcı uyumlu sabah brifingi, SQLite FTS5 (`0o600`, gizli/anahtar/çerez hariç, prompt-injection izolasyonlu) yerel bilgi merkezi ve birleşik Türkçe arama (`knowledge_hub.py`, `conversation_search.py`), SHA-256 doğrulamalı sonradan-değişiklik korumalı geri alma (`rollback_manager.py`) ve 7 kategorili dürüst Gizlilik Merkezi (`privacy_center.py`).

### Doğrulanan Temel Özellikler
- KDE Plasma 6 (Wayland) için tamamen Türkçe PySide6 / Qt 6 arayüzü (10 ekran, 3 tema) ve çoklu DPI Lanczos simge/sistem tepsisi desteği (`16×16`–`512×512` + `@2` HiDPI).
- Kullanıcı alanında `sudo` gerektirmeyen `./kur.sh`, geri alma yedekli `--guncelle`, `--geri-al` ve `./kaldir.sh`.
- Muhafız V2 (`yaver-muhafiz.service`) ve Zamanlayıcı (`yaver-zamanlayici.timer`) kullanıcı servisleri; genişletilmiş kapsam tarayıcısı (`extended-coverage.json`), OSV v2 / CISA KEV doğrulaması, tarayıcı yükseltme yanlış-alarm uzlaştırması ve pano gizliliği koruması.
- Bilgisayar Kontrolü V2/V3 (`kwin_native.py`, PipeWire uyarlanabilir akış, fare imleci bağlamı ve etkileşimli ekran öğretimi).
- İsteğe bağlı ücretsiz OpenRouter (`:free`) desteği (`max_price: 0`, `data_collection: "deny"`, risk/görev uygunluk sınırı, döngüsüz güvenilir sağlayıcıya geri dönüş) ve yerel kota/bekleme defteri (`quota_state.py`, `quota_wait.py`).
- Öğrenme Merkezi prosedür öğrenimi (`learning/procedures.py`), oyun modu kaynak koruması (`workload_state.py`, `config_guard.py`), video araştırması, belge dönüştürme ve güncelleme sürüm notu özeti.
- KWallet / Secret Service anahtar saklama, Bubblewrap kum havuzu, Polkit ve Ed25519 sürüm imza doğrulama altyapısı.

### Hazırlanan Finalizasyon Düzeltmeleri
- GitHub Actions `ci.yml` ve `release.yml` Node.js 24 (`@v6`) uyumu, geçerli test listesi ve `Pillow` çekirdek bağımlılığı düzeltmesi.
- `THIRD_PARTY_NOTICES.md` içinde `piper-tts` (`GPL-3.0-or-later`), `tr_TR-dfki-medium` (`CC BY-NC-SA 4.0`), `pocket-tts-turkish` ve `YARA-Forge` lisans bildirimleri.
- `packaging/PKGBUILD` SPDX lisans alanı (`GPL-3.0-or-later`), `pyproject.toml` Python 3.12+ hizalaması ve `--with-pocket` (`pocket-tts-turkish`) paket uyumu düzeltmesi.
