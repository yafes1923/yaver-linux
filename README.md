<p align="center">
  <img src="assets/yaver-linux.png" alt="Yaver Linux Logosu" width="128" />
</p>

<h1 align="center">Yaver Linux</h1>

<p align="center">
  <strong>KDE Plasma 6 Wayland için geliştirilmiş, tamamen Türkçe, yerel kontrol ve güvenlik odaklı açık kaynak masaüstü asistanı.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img alt="Lisans: GPL-3.0-or-later" src="https://img.shields.io/badge/Lisans-GPL--3.0--or--later-22D3EE?style=flat-square&labelColor=111111" /></a>
  <img alt="Platform: KDE Plasma 6 Wayland" src="https://img.shields.io/badge/Masa%C3%BCst%C3%BC-KDE%20Plasma%206%20%C2%B7%20Wayland-34D399?style=flat-square&labelColor=111111" />
  <img alt="Python: 3.12+" src="https://img.shields.io/badge/Python-3.12%2B-67E8F9?style=flat-square&labelColor=111111" />
  <img alt="Dil: Türkçe" src="https://img.shields.io/badge/Dil-T%C3%BCrk%C3%A7e-E30A17?style=flat-square&labelColor=111111" />
</p>

<p align="center">
  <a href="#ekran-görüntüleri">Ekran Görüntüleri</a> ·
  <a href="#öne-çıkan-özellikler">Özellikler</a> ·
  <a href="#sistem-gereksinimleri-ve-desteklenen-ortam">Gereksinimler</a> ·
  <a href="#kurulum">Kurulum</a> ·
  <a href="#yapay-zekâ-sağlayıcıları">Sağlayıcılar</a> ·
  <a href="#güvenlik-ve-gizlilik">Güvenlik</a> ·
  <a href="#sürüm-indirme">Sürümler</a>
</p>

---

> **Geliştirme Durumu:** Yaver Linux aktif olarak geliştirilmektedir ve ilk kararlı sürüm (`v1.0.0`) hazırlık aşamasındadır. Tüm doğrulanan özellikler **Arch / CachyOS + KDE Plasma 6 (Wayland)** üzerinde sınanmıştır.

---

## Ekran Görüntüleri

<p align="center">
  <img src="docs/screenshots/yaver-orb.png" alt="Yaver Linux — Enerji Küresi Ekranı" width="92%" />
  <br />
  <em>Yaver Enerji Küresi: GPU hızlandırmalı plazma küresi, Türkçe durum göstergesi ve koyu/açık tema uyumlu KDE Wayland arayüzü.</em>
</p>

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/overview-dark.png" alt="Yaver Linux — Koyu Tema (Obsidyen Siyah)" />
      <br />
      <strong>Koyu Tema (Obsidyen Siyah)</strong>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/overview-light.png" alt="Yaver Linux — Açık Tema (Kumtaşı)" />
      <br />
      <strong>Açık Tema (Kumtaşı)</strong>
    </td>
  </tr>
</table>

<p align="center">
  <img src="docs/screenshots/setup-wizard.png" alt="Yaver Linux — Türkçe İlk Açılış Kurulum Sihirbazı" width="88%" />
  <br />
  <em>İlk açılışta bileşenleri, ses altyapısını, Muhafız servisini ve güvenlik sınırlarını adım adım tanıtan 6 adımlı Türkçe Kurulum Sihirbazı.</em>
</p>

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/security-muhafiz.png" alt="Yaver Linux — Muhafız Güvenlik Ekranı" />
      <br />
      <strong>Muhafız Güvenlik ve Sistem Bütünlüğü</strong>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/settings-providers.png" alt="Yaver Linux — Ayarlar ve Sistem Tepsisi" />
      <br />
      <strong>Ayarlar, Sağlayıcılar ve Gizlilik Kontrolü</strong>
    </td>
  </tr>
</table>

---

## Öne Çıkan Özellikler

- **Tamamen Türkçe Masaüstü Deneyimi:** Tüm menüler, kurulum sihirbazı, bildirimler, işlem kayıtları ve sesli etkileşimler sade Türkçeyle çalışır (*Yaver*, *Muhafız*, *Yalnız Öneri*, *Tam Yetki*).
- **Yaver Enerji Küresi ve Üç Tema:** *Obsidyen Siyah* (varsayılan), *Klasik Mavi* ve açık *Kumtaşı* temalarıyla uyumlu PySide6 / Qt 6 arayüzü; GPU hızlandırmalı Enerji Küresi ve prosedürel Holografik Yüz görünümü.
- **Yerel Türkçe Ses ve Konuşma:** `faster-whisper`, Silero VAD v6 ve Piper TTS (`tr_TR-dfki-medium`) ile yerel konuşma tanıma ve seslendirme; ticari olmayan `openWakeWord` modeli yerine MIT lisanslı Silero VAD + yerel Whisper kısa doğrulamalı `"Yaver uyan"` mimarisi.
- **Açık Güvenlik Sınırları:** *Yalnız Öneri* (salt okunur) ve *Tam Yetki* (izin kontrollü) modları; pano okuma/yapıştırma koruması (yalnız kullanıcı istediğinde veya Yaver'in kendi kopyasında), KWallet/Secret Service anahtar saklama, Bubblewrap kum havuzu, KDE Portal ve Polkit yetki denetimi.
- **Muhafız ve Zamanlayıcı:** Arka plan sistem sağlığı/güvenlik servisi (`yaver-muhafiz.service`), YARA-X (ve isteğe bağlı ClamAV) taraması, karantina kasası, Arch/CachyOS/OSV/CISA KEV güvenlik denetimi, genişletilmiş kapsam tarayıcısı (`extended-coverage.json`) ve kapalı pencere otomasyonları (`yaver-zamanlayici.timer`).
- **Öğrenme Merkezi ve Kalıcı Hafıza:** Yerel SQLite tabanlı hafıza ve öğrenme deposu, Türkçe hazır beceri kataloğu, doğrulanan çalışma yöntemlerinden prosedür öğrenimi (`learning/procedures.py`) ve sağlayıcılar arasında korunan öğrenilmiş kurallar.
- **Masaüstü Kontrolü, Çoklu DPI Simgeler ve Üretkenlik:** Yerleşik MCP çekirdek sunucusu (`YaverCoreMcpServer`), AT-SPI/KDE Wayland masaüstü denetimi (Computer Use V2/V3 + KWin yerel odak/imleç bağlamı), etkileşimli görsel ekran öğretimi (`desktop.show_step`), çoklu DPI Lanczos uygulama/sistem tepsisi simgeleri (`16×16`–`512×512` + `@2`), yerel OCR (RapidOCR), web ve video araştırması, PDF/DOCX/ODP belge dönüştürme, otomasyon/zamanlayıcı bildirimleri ve KDE kişiselleştirme.
- **Muhafız Sade Arayüzü, Ortak Bağlam ve Gerçek Güvenlik Bildirimleri:** Ana ekranda 6 net güvenlik alanı, her bulgu için tek bakışlık sade kart (kısa ad, önem, etki, "Ne yapmalısın?", tek ana düğme, varsayılan kapalı `Teknik ayrıntılar`), aktif/yedek çekirdek ve Python `etkilenen/toplam` ayrımı, ertelenmiş sayfalı `guardian.inspect_report` erişimi, uygulama geneli ortak yapılandırılmış bağlam (`app_context.py`) ve yeni açık/düzeltme yayını için kapalı pencerede de çalışan KDE güvenlik bildirimleri (`guardian_notifications.py`).
- **Ekran Farkındalığı, Dinamik Sohbet ve Gömülü Video:** KWin + imleç bağlamı + AT-SPI + taze PipeWire tekil tüketici sırası (`screen_awareness.py`, `portal.py`, `screen_share.py`), tekil sade sohbet ilerleme göstergesi, görev kontrol noktası kurtarma (`task_context.py`), tip güvenli dinamik kartlar (saatlik/günlük hava, karşılaştırma, finans/grafik, güvenli hesaplayıcı, açılır teknik ayrıntı) ve yalnız kullanıcı oynat dediğinde yüklenen gizli oturumlu gömülü video oynatıcı (`VideoEmbedCard.qml`).
- **Kişisel Bilgi Merkezi (Faz 7), Proaktif Asistan, Geri Alma ve Gizlilik Merkezi:** Kullanıcı seçimli klasörler için yerel SQLite FTS5 indeksleme (`0o600`, gizli/anahtar/çerez hariç, prompt-injection izolasyonlu) ve birleşik Türkçe sohbet/belge/görev araması (`knowledge_hub.py`, `conversation_search.py`); sıfır-LLM Proaktif Asistan ve isteğe bağlı Sabah Brifingi (`proactive_assistant.py`, `startup_briefing.py`); SHA-256 doğrulamalı Güvenli Geri Alma ve dürüst veri akışlı Gizlilik Merkezi (`rollback_manager.py`, `privacy_center.py`).
- **Oyun Modu ve Kaynak Koruması:** Oyun çalışırken ağır tarama (`clamscan`), OCR ve arka plan bakımlarını güvenli biçimde erteleyip oyun bitiminde kademeli devam ettirir; kritik güvenlik izlemesini açık tutar, Yaver/Muhafız/geliştirici ajan tüketimini ayrı ölçer ve kullanıcı yapılandırmalarını (`config_guard`) korur.

---

## Sistem Gereksinimleri ve Desteklenen Ortam

Yaver Linux, **Arch / CachyOS tabanlı KDE Plasma 6 (Wayland)** sistemlerde geliştirilip doğrulanmaktadır. Diğer Linux dağıtımları henüz kapsamlı olarak doğrulanmamıştır.

| Seviye | Gereksinimler |
|---|---|
| **Zorunlu** | Python **3.12+**, KDE Plasma 6 (Wayland), PySide6 (`>=6.8,<7`), `psutil`, `Pillow`, `numpy` (`>=2.0`), `packaging`, `openssl`, `libnotify` (`notify-send`) |
| **Önerilen** | `xdg-desktop-portal-kde`, `at-spi2-core`, `python-gobject`, `ffmpeg`, `bubblewrap`, `libsecret` (KWallet), PipeWire/PulseAudio (`pactl`) |
| **İsteğe Bağlı** | `clamav` (ek virüs imza motoru), `codex` CLI, `agy` (Antigravity ACP), `yaver-linux-helpers` (Polkit sistem yardımcıları), Pocket TTS (`pocket-tts-turkish`, Python 3.12) |

Önerilen Arch / CachyOS sistem paketleri (`kur.sh` hiçbir zaman `sudo` çalıştırmaz):

```bash
sudo pacman -S --needed xdg-desktop-portal-kde at-spi2-core python-gobject ffmpeg bubblewrap libsecret libnotify openssl
```

---

## Kurulum

Kurulum **tamamen kullanıcı alanında** çalışır, `sudo` istemez ve mevcut kişisel verilerinize dokunmaz:

```bash
git clone https://github.com/yafes1923/yaver-linux.git ~/Projects/yaver-linux
cd ~/Projects/yaver-linux
./kur.sh
```

Kurulumdan sonra **KDE Uygulama Menüsü → Yaver Linux** üzerinden veya uçbirimden `yaver` komutuyla başlatabilirsiniz.

**Diğer kurulum modları:**
```bash
./kur.sh --check          # Hiçbir şey kurmadan sistemi ve PATH/OpenSSL durumunu denetle
./kur.sh --no-services    # Arka plan servislerini etkinleştirmeden kur
./kur.sh --minimal        # Yalnız zorunlu çekirdek ve masaüstü arayüzü
./kur.sh --with-pocket    # Ayrı Python 3.12 ortamında isteğe bağlı Pocket TTS kur
./kur.sh --extras all     # İzole tarayıcı (Playwright) dahil tüm Python bileşenleri
```

---

## Güncelleme, Geri Alma ve Kaldırma

```bash
# Güvenli güncelleme (önce geri alma yedeği alır, seçili ekstralar ve kişisel veriler korunur)
cd ~/Projects/yaver-linux && git pull --ff-only && ./kur.sh --guncelle

# Önceki paket ve başlatıcı durumuna geri dönme
./kur.sh --geri-al

# Kaldırma (kişisel veriler varsayılan olarak korunur)
./kaldir.sh

# Kişisel verileri de geri alınabilir biçimde KDE Çöp'e taşıyarak kaldırma
./kaldir.sh --verileri-cope-tasi
```

> KWallet içindeki `yaver-linux` kimlik kayıtları güvenlik gereği otomatik silinmez.

---

## Yapay Zekâ Sağlayıcıları

**Ücretli API anahtarı zorunlu değildir.** Yaver Linux'ta yerel ses ve sistem araçları çevrimdışı çalışabilir; sohbet ve ajan yeteneği için mevcut aboneliğinizi veya isteğe bağlı API anahtarınızı kullanabilirsiniz:

| Sağlayıcı | Maliyet / Erişim | Durum |
|---|---|---|
| **OpenAI Codex CLI** | Mevcut ChatGPT aboneliği ile | Desteklenen ana sağlayıcı |
| **Google Antigravity ACP (`agy`)** | Mevcut Google AI Pro erişimi ile | Desteklenen ana sağlayıcı |
| **OpenAI API** *(isteğe bağlı)* | Kendi API anahtarınız, yerel USD bütçe tavanı ile | İsteğe bağlı |
| **OpenRouter (`:free` modeller)** *(isteğe bağlı)* | Yalnız sıfır fiyatlı (`max_price: 0`) ve veri toplamayan (`data_collection: deny`) modeller; 20 RPM, 50 RPD ($0 bakiyede) | İsteğe bağlı (anahtar KWallet'ta saklanır; kritik masaüstü/sistem/güvenlik işlemlerinde kullanılmaz) |
| **Yerel Ses (STT + TTS)** | `faster-whisper` + Silero VAD v6 + Piper TTS (`tr_TR-dfki-medium`) | Yerel çalışır *(model lisansı: CC BY-NC-SA 4.0)* |
| **Pocket TTS Turkish** *(isteğe bağlı)* | `./kur.sh --with-pocket` (`pocket-tts-turkish`, Python 3.12) | İsteğe bağlı yerel alternatif |
| **Google Cloud Chirp 3 HD TTS** *(isteğe bağlı)* | Kendi Cloud hizmet hesabınız, aylık yerel karakter sınırı ile | İsteğe bağlı |

> **Ücretsiz OpenRouter kullanımı:** Ayarlar → Yapay Zekâ Sağlayıcıları bölümünden KWallet'a kaydedilen ücretsiz anahtarla kullanılabilir. Otomatik kota tasarrufu varsayılan olarak kapalıdır; açıldığında yalnızca hafif sohbet, özetleme, metin düzenleme ve temel araştırma görevlerinde sıfır fiyat + veri toplama reddi korumasıyla çalışır ve gerektiğinde güvenilir birincil/ikincil sağlayıcıya döngüsüz geçiş yapar.

---

## Güvenlik ve Gizlilik

- **Kullanıcı alanında kurulum:** `kur.sh` hiçbir zaman `sudo` çalıştırmaz; root yetkisi gereken sistem işlemleri yalnızca isteğe bağlı `yaver-linux-helpers` ve zorunlu **Polkit** onayı ile yapılır.
- **Sırların korunması:** API anahtarları ve kimlik bilgileri yalnızca **KWallet / Secret Service** içinde saklanır; günlüklere ve Git deposuna yazılmaz.
- **İmzalı kararlı sürümler:** Güncelleme manifestoları **Ed25519** ile imzalanır ve güncelleme sunucusundan bağımsız güven köküyle doğrulanır.
- **Pano ve gizlilik koruması:** Muhafız tarayıcı çerez/giriş veritabanı erişimlerini izler; merkezi yetkilendirme motoru kullanıcı açıkça istemedikçe pano içeriğini okumayı ve yapıştırmayı reddeder.

Ayrıntılar için [SECURITY.md](SECURITY.md) dosyasına bakın.

---

## Sürüm İndirme

İlk kararlı sürüm (`v1.0.0`) henüz yayınlanmamıştır. Hazırlandığında **Ed25519 imzalı kararlı sürümler**, **CycloneDX 1.5 SBOM** ve **SHA-256 doğrulama özetleri** [GitHub Releases](https://github.com/yafes1923/yaver-linux/releases) sayfasında paylaşılacaktır.

Şimdilik yukarıdaki [Kurulum](#kurulum) adımlarını kullanabilirsiniz.

---

## Belgeler ve Bağlantılar

- [Kurulum Seçenekleri ve Sistem Paketleri](docs/KURULUM_SECENEKLERI.md)
- [Bilgisayar Kontrolü V2](docs/COMPUTER_USE_V2.md) · [V3 Yerel Wayland Mimarisi](docs/COMPUTER_USE_V3.md)
- [İmzalı Yetkili Yardımcılar (`yaver-local`)](docs/YETKILI_YARDIMCILAR.md)
- [Geliştirici Sürüm Yayınlama Rehberi](docs/SURUM_YAYINLAMA.md)
- [Destek ve Sorun Giderme](SUPPORT.md)
- [Değişiklik Günlüğü](CHANGELOG.md)
- [Güvenlik Modeli](SECURITY.md)
- [Sistem Mimarisi](ARCHITECTURE.md)
- [Gereksinimler](REQUIREMENTS.md)
- [Katkı Rehberi](CONTRIBUTING.md)
- [Üçüncü Taraf Lisanslar](THIRD_PARTY_NOTICES.md)

---

## Lisans

Yaver Linux, **GNU Genel Kamu Lisansı v3.0 veya sonrası (GPL-3.0-or-later)** ile lisanslanmıştır. Ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.

> Çalışma zamanında indirilen isteğe bağlı üçüncü taraf ses modelleri (ör. `tr_TR-dfki-medium`, `CC BY-NC-SA 4.0`) depoya dahil değildir ve kendi lisanslarına tabidir; bkz. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
