# Yaver Linux — Gelişmiş Kurulum Seçenekleri ve Sistem Paketleri

`./kur.sh` (veya `./install.sh`) tamamen kullanıcı alanında çalışır, `sudo` istemez ve mevcut kişisel verilerinize dokunmaz.

## Kurulum Bayrakları

| Komut | Açıklama |
|---|---|
| `./kur.sh --normal` | **Önerilen.** Çekirdek, masaüstü uygulaması, ses (Whisper base ve Piper modelleriyle), uyandırma, web, OCR, belgeler, masaüstü kontrol motoru (x86_64), Muhafız, Zamanlayıcı, yerleşik MCP/ACP, KDE menü ve simgeler |
| `./kur.sh` | `--normal` ile aynı (tek başına `--no-models` gibi bayraklarla da kullanılabilir) |
| `./kur.sh --no-services` | Normal kurulumu yapar; `yaver-muhafiz.service` ve `yaver-zamanlayici.timer` arka plan servislerini şimdilik etkinleştirmez |
| `./kur.sh --minimal` | Düşük donanım: yalnız zorunlu çekirdek ve masaüstü arayüzü (ek paket, model, masaüstü kontrol motoru ve arka plan servisi olmadan). `--with-muhafiz` veya `--servisler` ile servisler ayrıca istenebilir |
| `./kur.sh --no-models` | Ses modellerini, masaüstü kontrol motorunu ve Chromium'u indirme |
| `./kur.sh --extras all` | İzole tarayıcı (`playwright`) dahil tüm Python bileşenleri |
| `./kur.sh --check` | Hiçbir değişiklik yapmadan Zorunlu / Önerilen / İsteğe Bağlı bileşenleri denetle |
| `./kur.sh --with-pocket` | İsteğe bağlı Pocket TTS motorunu ayrıca kur (Python 3.12 gerektirir) |

İndirilen ses modelleri: Whisper base (MIT, ~148 MB) ve Piper `tr_TR-dfki-medium` (CC BY-NC-SA 4.0, ~63 MB). İkisi de belirli bir yayın sürümüne ve SHA-256 özetine sabittir; geçerli kopya yeniden indirilmez.

## Önerilen Sistem Paketleri

Aşağıdaki sistem paketleri isteğe bağlıdır; `kur.sh` `sudo` çalıştırmaz. Eksik olanları ve bu dağıtımdaki adlarını `./kur.sh --check` yazar, kurulum sihirbazı da onayınızla kurabilir.

Arch / CachyOS:

```bash
sudo pacman -S --needed xdg-desktop-portal-kde at-spi2-core python-gobject ffmpeg bubblewrap xdg-dbus-proxy libsecret libnotify openssl
```

Debian 13:

```bash
sudo apt install python3-venv xdg-desktop-portal-kde at-spi2-core python3-gi ffmpeg bubblewrap xdg-dbus-proxy libsecret-tools libnotify-bin openssl
```

## Güncelleme, Geri Alma ve Kaldırma

- **Güncelleme:** `git pull --ff-only && ./kur.sh --guncelle` (kişisel hafıza, konuşmalar ve ayarlar korunur). Kurulum türü `~/.local/state/yaver-linux/install-profile` dosyasında hatırlanır; minimal kurulum güncellemede minimal kalır. Tür değiştirmek için `./kur.sh --normal` veya `./kur.sh --minimal` çalıştırın.
- **Geri alma:** `./kur.sh --geri-al`.
- **Kaldırma (kişisel veriler korunur):** `./kaldir.sh` (veya `./uninstall.sh`).
- **Kaldırma (kişisel verileri KDE Çöp'e taşıyarak):** `./kaldir.sh --verileri-cope-tasi` (ayrıca "EVET" onayı ister; varsayılan `./kaldir.sh` verileri korur).
- **Sonradan bileşen ekleme:** `./kur.sh --bilesen ses|tarayici|ocr|web|muhafiz|belgeler`.
