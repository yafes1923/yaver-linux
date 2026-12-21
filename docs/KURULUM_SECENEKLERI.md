# Yaver Linux — Gelişmiş Kurulum Seçenekleri ve Sistem Paketleri

`./kur.sh` (veya `./install.sh`) tamamen kullanıcı alanında çalışır, `sudo` istemez ve mevcut kişisel verilerinize dokunmaz.

## Kurulum Bayrakları

| Komut | Açıklama |
|---|---|
| `./kur.sh` | Varsayılan eksiksiz kullanıcı kurulumu (Yaver çekirdeği, masaüstü uygulaması, Muhafız, Zamanlayıcı, ses/uyandırma, web, OCR, Computer Use/KDE Wayland köprüsü, yerleşik MCP/ACP, KDE menü ve simgeler) |
| `./kur.sh --no-services` | Önerilen kurulumu yapar; `yaver-muhafiz.service` ve `yaver-zamanlayici.timer` arka plan servislerini şimdilik etkinleştirmez |
| `./kur.sh --minimal` | Yalnızca zorunlu çekirdek ve masaüstü arayüzü (ek özellik ve arka plan servisi olmadan) |
| `./kur.sh --extras all` | İzole tarayıcı (`playwright`) dahil tüm Python bileşenleri |
| `./kur.sh --check` | Hiçbir değişiklik yapmadan Zorunlu / Önerilen / İsteğe Bağlı bileşenleri denetle |
| `./kur.sh --with-pocket` | İsteğe bağlı Pocket TTS motorunu ayrıca kur (Python 3.12 gerektirir) |

## Önerilen Arch / CachyOS Sistem Paketleri

Aşağıdaki sistem paketleri isteğe bağlı olarak kullanıcı tarafından kurulabilir (`kur.sh` `sudo` çalıştırmaz):

```bash
sudo pacman -S --needed xdg-desktop-portal-kde at-spi2-core python-gobject ffmpeg bubblewrap libsecret libnotify openssl
```

## Güncelleme, Geri Alma ve Kaldırma

- **Güncelleme:** `git pull --ff-only && ./kur.sh --guncelle` (kişisel hafıza, konuşmalar ve ayarlar korunur).
- **Geri alma:** `./kur.sh --geri-al`.
- **Kaldırma (kişisel veriler korunur):** `./kaldir.sh` (veya `./uninstall.sh`).
- **Kaldırma (kişisel verileri KDE Çöp'e taşıyarak):** `./kaldir.sh --verileri-cope-tasi` (ayrıca "EVET" onayı ister; varsayılan `./kaldir.sh` verileri korur).
- **Sonradan bileşen ekleme:** `./kur.sh --bilesen ses|tarayici|ocr|web|muhafiz|belgeler`.
