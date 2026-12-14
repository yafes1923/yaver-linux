<p align="center">
  <img src="assets/yaver-linux.png" alt="Yaver Linux Logosu" width="132" />
</p>

<h1 align="center">Yaver Linux</h1>

<p align="center">
  <strong>KDE Plasma Wayland için geliştirilmiş, tamamen Türkçe, yerel kontrol ve güvenlik odaklı açık kaynak masaüstü asistanı.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img alt="Lisans: GPL-3.0-or-later" src="https://img.shields.io/badge/Lisans-GPL--3.0--or--later-blue.svg" /></a>
  <img alt="Platform: KDE Plasma 6 Wayland" src="https://img.shields.io/badge/Masa%C3%BCst%C3%BC-KDE%20Plasma%206%20%C2%B7%20Wayland-1d99f3.svg" />
  <img alt="Python: 3.12+" src="https://img.shields.io/badge/Python-3.12%2B-3776ab.svg" />
  <img alt="Dil: Türkçe" src="https://img.shields.io/badge/Dil-T%C3%BCrk%C3%A7e-e30a17.svg" />
</p>

---

## Ekran Görüntüleri

<p align="center">
  <img src="docs/screenshots/yaver-orb.png" alt="Yaver Linux — Enerji Küresi Ekranı" width="92%" />
  <br />
  <em>Yaver Enerji Küresi ekranı: GPU hızlandırmalı plazma gölgelendirici, canlı ses dalgaları, 6 gerçek durum rengi ve tema uyumlu Wayland başlık çubuğu</em>
</p>

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/overview-dark.png" alt="Koyu Tema (Obsidyen Siyah)" />
      <br />
      <strong>Koyu Tema (Obsidyen Siyah)</strong>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/overview-light.png" alt="Açık Tema (Kumtaşı)" />
      <br />
      <strong>Açık Tema (Kumtaşı)</strong>
    </td>
  </tr>
</table>

<p align="center">
  <img src="docs/screenshots/setup-wizard.png" alt="İlk Açılış Kurulum Sihirbazı" width="88%" />
  <br />
  <em>İlk açılışta donanımı, ses altyapısını ve güvenlik sınırlarını adım adım tanıyan 6 aşamalı Türkçe Kurulum Sihirbazı</em>
</p>

---

## Doğrulanmış Temel Özellikler

- **Tamamen Türkçe Masaüstü Deneyimi:** Tüm menüler, ayarlar, kurulum sihirbazı, bildirimler, işlem kayıtları ve hata mesajları Türkçedir (*Yaver*, *Muhafız*, *Tam Yetki*, *Yalnız Öneri*, *Çekirdek*).
- **Tema Uyumlu KDE Wayland Pencere Tasarımı:** Koyu (*Obsidyen Siyah*) ve açık (*Kumtaşı*) temalarla bütünleşen sade üst başlık çubuğu; KDE Wayland pencere taşıma, 8 kenarlı yeniden boyutlandırma, kenara yaslama ve tam ekran desteği korunur.
- **Yaver Enerji Küresi ve Holografik Yüz Ekranı:** Qt6 GPU `ShaderEffect` ile düşük kaynak tüketimli enerji küresi ve isteğe bağlı holografik yüz görünümü; sayfa gizlendiğinde animasyon zamanlayıcısı otomatik durur.
- **Yerel Ses ve `"Yaver uyan"` Uyandırma Altyapısı:** Silero VAD + yerel `faster-whisper` ile çevrimdışı uyandırma, Piper TTS ile Türkçe seslendirme, PipeWire akış ayrımı ve konuşma ortasında araya girerek yönlendirme (barge-in). *(Not: Fiziksel mikrofon ve hoparlör performansı kullanıcı donanımına göre değişir.)*
- **Güvenlik Sınırları ve Çalışma Modları:**
  - **Yalnız Öneri:** Salt okunur sistem inceleme, teşhis ve araştırma.
  - **Tam Yetki:** İzin kontrollü yürütme; sistem paket değişiklikleri (Polkit), KDE ekran paylaşımı (xdg-desktop-portal), geri alınamaz veri işlemleri ve dış hesap/mesaj gönderimleri işletim sistemi ve anayasa onay sınırlarıyla korunur.
- **Muhafız (Arka Plan Sistem Sağlığı ve Güvenlik):** YARA-X (YARA-Forge kuralları) ve isteğe bağlı ClamAV desteği, dosya karantina/geri yükleme, başlangıç öğesi/ağ/bütünlük izleme, `yaver-muhafiz.service` arka plan servisi ve "Yaver ile incele" akışı.
- **Zamanlayıcı ve Otomasyon:** Yaver penceresi kapalıyken bile çalışan `yaver-zamanlayici.timer` systemd kullanıcı zamanlayıcısı, masaüstü/sesli bildirimler ve mükerrer bildirim koruması.
- **Akıllı Öğrenme ve Kalıcı Hafıza:** Yerel SQLite tabanlı, HMAC imzalı öğrenme deposu, 67 hazır Linux becerisi, oturumlar ve sağlayıcılar arası ders aktarımı, otomatik bakım/arşivleme ve kontrollü kişisel hafıza yönetimi.
- **Çoklu Sağlayıcı, MCP ve ACP Altyapısı:** Yerleşik `YaverCoreMcpServer`, Computer Use + KDE Wayland erişilebilirlik köprüsü, ChatGPT/Codex, Gemini (Antigravity ACP) ve isteğe bağlı OpenAI API desteği. **Ücretli API anahtarı zorunlu değildir.**
- **Üretkenlik ve Yazılım Yaşam Döngüsü:** Resmî GitHub sürümlerini (AppImage, tar.gz, kaynak kod) SHA-256 doğrulaması ve Bubblewrap kum havuzuyla kullanıcı alanına (`~/.local/opt/yaver-releases/`) kurma, menüye ekleme ve Çöp'e taşıyarak kaldırma; PDF, ODP sunum, altyazılı video, ZIP ve KDE kişiselleştirme + geri alma.

---

## Sistem Gereksinimleri

Yaver Linux, **Arch / CachyOS tabanlı KDE Plasma 6 (Wayland)** sistemlerde geliştirilip doğrulanmıştır. Ücretli API zorunlu değildir.

| Kategori | Bileşenler | Amaç |
|---|---|---|
| **Zorunlu** | Python 3.12+, PySide6, psutil, KDE Plasma 6 (Wayland), `libnotify` (`notify-send`) | Çekirdek uygulama, arayüz, sistem tepsisi ve bildirimler |
| **Önerilen** *(varsayılan kurulumda dahil)* | `faster-whisper`, `piper-tts`, `yara-x`, `trafilatura`, `rapidocr`, `Pillow`, `xdg-desktop-portal-kde`, `at-spi2-core`, `python-gobject`, `bubblewrap`, `ffmpeg`, `libsecret` (`secret-tool`), PipeWire (`pactl`) | Yerel ses/uyandırma, Muhafız, OCR, web araştırma, KWallet ve Computer Use / Wayland denetimi |
| **İsteğe Bağlı** | `playwright` (`--extras all`), `clamav`, Pocket TTS (`--with-pocket`), `codex` / `agy` CLI, Polkit yardımcıları, isteğe bağlı API anahtarları | İzole tarayıcı önizleme, ek antivirüs imzaları, ek ses motoru ve bulut sağlayıcılar |

Önerilen sistem paketlerini Arch / CachyOS üzerinde kurmak için (isteğe bağlı, kullanıcı tarafından çalıştırılır — `kur.sh` `sudo` çalıştırmaz):

```bash
sudo pacman -S --needed xdg-desktop-portal-kde at-spi2-core python-gobject ffmpeg bubblewrap libsecret libnotify
```

---

## Tek Komutla Kurulum

Kurulum tamamen kullanıcı alanında çalışır, `sudo` istemez ve mevcut kişisel verilerinize dokunmaz.

```bash
git clone https://github.com/yafes1923/yaver-linux.git ~/Projects/yaver-linux
cd ~/Projects/yaver-linux
./kur.sh
```

> Alternatif olarak `./install.sh` sarmalayıcısı da aynı kurulumu çalıştırır.

### Kurulum Seçenekleri

| Komut | Açıklama |
|---|---|
| `./kur.sh` | Varsayılan eksiksiz kullanıcı kurulumu (Yaver çekirdeği, masaüstü uygulaması, Muhafız, Zamanlayıcı, ses/uyandırma, web, OCR, Computer Use/KDE Wayland köprüsü, yerleşik MCP/ACP, KDE menü ve simgeler) |
| `./kur.sh --no-services` | Önerilen kurulumu yapar; `yaver-muhafiz.service` ve `yaver-zamanlayici.timer` arka plan servislerini şimdilik etkinleştirmez |
| `./kur.sh --minimal` | Yalnızca zorunlu çekirdek ve masaüstü arayüzü (ek özellik ve arka plan servisi olmadan) |
| `./kur.sh --extras all` | İzole tarayıcı (`playwright`) dahil tüm Python bileşenleri |
| `./kur.sh --check` | Hiçbir değişiklik yapmadan Zorunlu / Önerilen / İsteğe Bağlı bileşenleri denetle |
| `./kur.sh --with-pocket` | İsteğe bağlı Pocket TTS motorunu ayrıca kur (Python 3.12 gerektirir) |

> **Ücretli API zorunlu değildir:** Yerel ses, Muhafız, Zamanlayıcı ve temel masaüstü araçları ücretli API anahtarı olmadan çalışır.
>
> **İsteğe Bağlı Ayrıcalıklı Polkit Yardımcıları:** `kur.sh` hiçbir zaman `sudo` çalıştırmaz ve tüm bileşenleri kullanıcı alanına kurar. Yalnızca Polkit onaylı sistem paketi güncelleme veya sistem servisi yönetimi yapmak isterseniz `packaging/` altındaki Polkit ilke dosyalarını (`org.yaverlinux.*.policy` / `PKGBUILD`) kendi yönetici yetkinizle `/usr/lib/yaver-linux` altına kurabilirsiniz.

### Başlatma

Kurulum tamamlandıktan sonra **KDE Uygulama Menüsü → Yaver Linux** üzerinden veya uçbirimden başlatabilirsiniz:

```bash
yaver
# veya proje klasöründen:
./yaver
```

---

## Güncelleme ve Geri Alma

Güncelleme komutu önce mevcut sanal ortam paket listesinin ve başlatıcı kaydının geri alma yedeğini alır; kişisel verilerinize (hafıza, konuşmalar, öğrenme kayıtları, ayarlar) dokunmaz:

```bash
cd ~/Projects/yaver-linux
git pull --ff-only
./kur.sh --guncelle
```

Önceki kurulum durumuna dönmek için:

```bash
./kur.sh --geri-al
```

---

## Kaldırma

```bash
cd ~/Projects/yaver-linux
./kaldir.sh
```

> Alternatif: `./uninstall.sh`

- Kullanıcı systemd servisleri (`yaver-muhafiz.service`, `yaver-zamanlayici.timer`), KDE menü kaydı, tüm boyutlardaki simgeler ve `~/.local/bin/yaver` bağlantısı temizlenir.
- **Kişisel verileriniz** (`~/.local/share/yaver-linux` ve KWallet kimlik kayıtları) **varsayılan olarak korunur**.
- Kişisel verileri de geri alınabilir biçimde KDE Çöp'e taşımak isterseniz: `./kaldir.sh --verileri-cope-tasi`.

---

## Geliştirici Sürüm Yayınlama Rehberi

Yaver Linux, her `main` commit'ini kullanıcılara otomatik dağıtmaz; yalnızca açıkça hazırlanan, **Semantik Sürüm (`X.Y.Z`)** kurallarına uygun ve **Ed25519 kriptografik imzalı** kararlı GitHub Releases paketleri dağıtılır.

### 1. Tek seferlik imza anahtarı oluşturma (depo dışında)

Özel imza anahtarı **hiçbir zaman Git deposuna eklenmez**:

```bash
python3 tools/prepare_release.py --generate-keypair --key-dir ~/.config/yaver-release-keys
```

- Üretilen **açık anahtarı** (`yaver-release-public.pem`) `src/yaver_linux/release_trust_root.py` içindeki `TRUSTED_RELEASE_PUBLIC_KEYS` güven köküne yerleştirin (güncelleme sunucusundan bağımsız güven kökü).
- Üretilen **özel anahtarı** (`yaver-release-private.pem`, `0600`) yalnız kendi yerel güvenli kasanızda ve isterseniz GitHub Actions sırrı (`YAVER_RELEASE_SIGNING_KEY`) olarak saklayın.

### 2. Tek komutla imzalı sürüm paketi ve CycloneDX SBOM hazırlama

Güncelleme türünü seçerek (`normal`, `important` veya `mandatory`) sürüm paketini yerel olarak hazırlayıp doğrulayın:

```bash
python3 tools/prepare_release.py \
  --version 1.0.0 \
  --level normal \
  --notes-file docs/release-notes-1.0.0.md \
  --private-key ~/.config/yaver-release-keys/yaver-release-private.pem \
  --public-key ~/.config/yaver-release-keys/yaver-release-public.pem
```

Bu komut `.dev/release-staging/v1.0.0/` altında şunları üretir ve imzayı hemen öz-doğrular:
- `yaver-linux-1.0.0.tar.gz` — temiz kaynak paketi (`.git`, `.runtime`, `.dev`, `.venv` ve sırlar hariç)
- `yaver-linux-1.0.0-sbom.cdx.json` — CycloneDX 1.5 yazılım malzeme listesi (SBOM)
- `yaver-release-manifest.json` + `yaver-release-manifest.json.sig` — Türkçe sürüm notları, güncelleme türü, SHA-256 ve Ed25519 imzası
- `SHA256SUMS.txt` — tüm sürüm çıktılarının SHA-256 doğrulama özetleri

> Araç otomatik olarak `git tag` veya gerçek GitHub Release oluşturmaz; çıktıları inceledikten sonra onayınızla yayınlarsınız.

### 3. GitHub Releases veya GitHub Actions ile yayınlama

- **GitHub Actions (önerilen):** `.github/workflows/release.yml` iş akışını **Actions → Yaver Linux Kararlı Sürüm Hazırlama → Run workflow** üzerinden sürüm numarası, güncelleme türü (`normal` / `important` / `mandatory`) ve Türkçe sürüm notlarıyla tetikleyin; iş akışı testleri çalıştırır, SBOM ve imzalı manifestoyu üretir ve incelemeniz için taslak (draft) GitHub Release hazırlar.
- **Manuel `gh` CLI:** Çıktıları doğruladıktan sonra:
  ```bash
  gh release create v1.0.0 .dev/release-staging/v1.0.0/* --title "Yaver Linux v1.0.0" --notes-file docs/release-notes-1.0.0.md
  ```

---

## Güvenlik, Gizlilik ve Mimari Belgeler

- Parolalar, API anahtarları ve erişim belirteçleri düz metin dosyalara veya günlüklere yazılmaz; işletim sisteminin güvenli anahtar deposu (**KWallet / Secret Service**) kullanılır.
- İşletim sistemi güvenlik sınırları (**KDE Portal**, **Polkit**) hiçbir koşulda atlanmaz.
- Ayrıntılı belgeler:
  - [SECURITY.md](SECURITY.md) — Güvenlik modeli ve tehdit sınırları
  - [ARCHITECTURE.md](ARCHITECTURE.md) — Sistem ve modül mimarisi
  - [REQUIREMENTS.md](REQUIREMENTS.md) — İşlevsel ve güvenlik gereksinimleri
  - [CONTRIBUTING.md](CONTRIBUTING.md) — Katkı rehberi
  - [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) — Üçüncü taraf lisans bildirimleri

---

## Lisans

Yaver Linux, **GNU Genel Kamu Lisansı v3.0 veya sonrası (GPL-3.0-or-later)** ile lisanslanmıştır. Ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
