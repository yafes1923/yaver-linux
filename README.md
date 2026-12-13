# Yaver Linux

**Yaver Linux**, KDE Plasma (Wayland) masaüstü ortamı için geliştirilmiş, tamamen Türkçe, yerel kontrol ve güvenlik odaklı açık kaynak masaüstü asistanıdır.

## Temel Özellikler

- **Tamamen Türkçe Deneyim:** Tüm menüler, bildirimler, hata mesajları, kurulum sihirbazı ve bileşen adları Türkçedir (*Yaver*, *Muhafız*, *Tam Yetki*, *Yalnız Öneri*, *Çekirdek*).
- **Özel Yaver Enerji Küresi Ekranı:** Derin siyah/lacivert temada gerçek ses seviyesine tepki veren üç boyutlu hisli enerji küresi, iki yanda canlı ses dalgaları, gerçek asistan durum renkleri (beklemede mavi, dinliyor turkuaz, düşünüyor mor, konuşuyor parlak mavi/beyaz, mikrofon kapalı kırmızı, hata amber), saat, gerçek hava durumu, isteğe bağlı altyazı ve tam ekran desteği.
- **"Yaver uyan" Yerel Uyandırma:** Silero VAD v6 + yerel `faster-whisper` kısa doğrulama ile tamamen çevrimdışı uyandırma (bulut maliyeti veya ticari olmayan üçüncü taraf model bağımlılığı yoktur).
- **Güvenlik Sınırları ve Modlar:**
  - **Yalnız Öneri:** Salt okunur inceleme ve araştırma.
  - **Tam Yetki:** İzin kontrollü yürütme; geri alınamaz veri kaybı, sistem/Polkit yetkilendirmesi, KDE ekran izni ve dış gönderimler açık onay sınırıyla korunur.
- **Muhafız (Kesintisiz Koruma):** YARA-X ve isteğe bağlı ClamAV ile yerel dosya ve sistem güvenliği izleme.
- **Akıllı Öğrenme V2 & Kalıcı Hafıza:** Yerel SQLite tabanlı, HMAC imzalı öğrenme veritabanı, otomatik bakım ve 67 hazır Linux becerisi.
- **Çoklu Sağlayıcı Desteği:** ChatGPT/Codex, Gemini (Antigravity ACP) ve isteğe bağlı OpenAI API (ücretli API zorunlu değildir; anahtarlar yalnızca KWallet / Secret Service üzerinde tutulur).
- **Otomasyon, Belge ve Medya Üretimi:** Zamanlanmış görevler, PDF, ODP sunum, video oluşturma ve yerel HTML önizleme.

## Kurulum

Sistem gereksinimleri: Python 3.12+, KDE Plasma 6 (Wayland), `xdg-desktop-portal-kde`, `at-spi2-core`, `bubblewrap`, `libsecret` (`secret-tool`), `ffmpeg`.

```bash
git clone https://github.com/yafes1923/yaver-linux.git ~/Projects/yaver-linux
cd ~/Projects/yaver-linux
./kur.sh
```

Kurulum seçenekleri:
- `./kur.sh --check` — Kurulum yapmadan sistem gereksinimlerini denetler.
- `./kur.sh --minimal` — Yalnızca çekirdek arayüz ve sohbeti kurar.
- `./kur.sh --muhafiz-servisi` — Arka plan Muhafız kullanıcı servisini etkinleştirir.

Başlatmak için KDE uygulama menüsünden **Yaver Linux** seçilebilir veya uçbirimden `./yaver` çalıştırılabilir.

## Kaldırma

```bash
./kaldir.sh
```

Kişisel veriler (hafıza, öğrenme kayıtları, ayarlar) varsayılan olarak korunur. Verileri de geri alınabilir biçimde KDE Çöp'e taşımak için `./kaldir.sh --verileri-cope-tasi` kullanılabilir.

## Gizlilik ve Güvenlik

- API anahtarları ve erişim belirteçleri düz metin dosyalara veya günlüklere yazılmaz; yalnızca işletim sisteminin güvenli kimlik deposu (`KWallet` / `Secret Service`) kullanılır.
- İşletim sistemi güvenlik onayları (KDE Portal, Polkit) hiçbir koşulda atlanmaz.
- Ayrıntılar için [SECURITY.md](SECURITY.md) belgesine bakın.

## Lisans

Yaver Linux, **GNU Genel Kamu Lisansı v3.0 veya sonrası (GPL-3.0-or-later)** ile lisanslanmıştır. Ayrıntılar için [LICENSE](LICENSE) ve üçüncü taraf bileşen bildirimleri için [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) dosyalarına bakın.
