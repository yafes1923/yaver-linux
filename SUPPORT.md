# Destek ve Sorun Giderme

Yaver Linux hakkında yardım almadan önce lütfen aşağıdaki hızlı kontrolleri deneyin:

## 1. Hızlı Sistem Denetimi

```bash
cd ~/Projects/yaver-linux
./kur.sh --check
```

Eksik paket varsa betik size çalıştırabileceğiniz `sudo pacman -S --needed ...` komutunu gösterir (`kur.sh` hiçbir zaman `sudo` çalıştırmaz).

## 2. Sık Sorulan Durumlar

- **`yaver: command not found`**: `~/.local/bin` dizini `$PATH` değişkeninizde değildir. `~/.bashrc` veya `~/.zshrc` dosyanıza `export PATH="$HOME/.local/bin:$PATH"` ekleyin veya `~/Projects/yaver-linux/yaver` ile çalıştırın.
- **Wayland uyarısı**: Yaver Linux, **Arch / CachyOS + KDE Plasma 6 (Wayland)** üzerinde doğrulanmıştır. X11 ve diğer dağıtımlar deneysel/doğrulanmamıştır.
- **Güncelleme sonrası Muhafız eski sürüm gibi davranıyor**: `systemctl --user restart yaver-muhafiz.service` çalıştırın.
- **Çevrimdışı çalışma / model indirme hatası**: `./kur.sh --no-models` ile kurulumu tamamlayıp ağ bağlantısı geldiğinde yeniden çalıştırabilirsiniz.
- **İsteğe bağlı Pocket TTS (`--with-pocket`)**: Python `3.12` ve ayrı sanal ortamda `pocket-tts-turkish` (`pocket_tts_turkish` + `pocket-tts<3.4,>=3.1`) ile `wite-tech/pocket-tts-turkish` model önbelleğini gerektirir; mevcut değilse Yaver otomatik olarak Piper Türkçe ses motoruna düşer.

## 3. Hata Bildirimi Açma

- [GitHub Issues](https://github.com/yafes1923/yaver-linux/issues) üzerinden **Hata Bildirimi** şablonunu seçin.
- Paylaşmadan önce **API anahtarı, parola, `/home/<kullanıcı>`, e-posta ve kişisel dosya adlarını** temizlediğinizden emin olun.
- Güvenlik açıklarını herkese açık Issue olarak değil, `SECURITY.md` yönergelerine uygun biçimde bildirin.
