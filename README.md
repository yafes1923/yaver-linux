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
  <em>Yaver Enerji Küresi ekranı: GPU hızlandırmalı plazma küresi, canlı ses dalgaları ve tema uyumlu KDE Wayland pencere tasarımı</em>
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
  <em>İlk açılışta donanımı, ses altyapısını ve güvenlik sınırlarını adım adım tanıyan Türkçe Kurulum Sihirbazı</em>
</p>

---

## Temel Özellikler

- **Tamamen Türkçe Masaüstü Deneyimi:** Arayüz, kurulum sihirbazı, bildirimler, işlem kayıtları ve sesli etkileşimler Türkçedir (*Yaver*, *Muhafız*, *Tam Yetki*, *Yalnız Öneri*).
- **Yaver Enerji Küresi ve Holografik Yüz:** Koyu (*Obsidyen Siyah*) ve açık (*Kumtaşı*) temalarla uyumlu GPU hızlandırmalı sesli asistan ekranı.
- **Yerel Türkçe Ses ve `"Yaver uyan"`:** Silero VAD, `faster-whisper` ve Piper TTS ile yerel konuşma, PipeWire akış ayrımı ve konuşma ortasında araya girerek yönlendirme (barge-in).
- **Açık Güvenlik Sınırları:** *Yalnız Öneri* (salt okunur) ve *Tam Yetki* (izin kontrollü) çalışma modları; Polkit, KDE Portal, veri kaybı ve gizlilik sınırları korunur.
- **Muhafız ve Zamanlayıcı:** Arka planda çalışan sistem sağlığı/güvenlik koruması (`yaver-muhafiz.service`), YARA-X/ClamAV tarama, karantina, Arch/CachyOS güvenlik denetimi ve kapalı pencere otomasyonları (`yaver-zamanlayici.timer`).
- **Akıllı Öğrenme, Hafıza ve Çoklu Sağlayıcı:** Yerel SQLite öğrenme/hafıza deposu, yerleşik MCP/ACP altyapısı, ChatGPT/Codex, Gemini (Antigravity ACP) ve isteğe bağlı OpenAI API desteği. **Ücretli API anahtarı zorunlu değildir.**
- **Üretkenlik ve Masaüstü Araçları:** Özgün görsel üretimi, PDF/ODP sunum/video oluşturma, KDE kişiselleştirme ve geri alma, kullanıcı alanında SHA-256 doğrulamalı GitHub uygulama kurulumu.

---

## Doğrulanmış Dağıtım Desteği ve Sistem Gereksinimleri

Yaver Linux, **Arch / CachyOS tabanlı KDE Plasma 6 (Wayland)** sistemlerde geliştirilip doğrulanmıştır.

- **Zorunlu:** Python 3.12+, PySide6, KDE Plasma 6 (Wayland), `libnotify` (`notify-send`).
- **Varsayılan Kurulumda Dahil:** Yaver çekirdeği, masaüstü arayüzü, Muhafız (`yaver-muhafiz.service`), Zamanlayıcı (`yaver-zamanlayici.timer`), yerel ses (Piper + Faster-Whisper), OCR, web araştırma ve KDE Wayland/MCP köprüsü.
- Ayrıntılı sistem paketleri ve gelişmiş kurulum bayrakları için: [Kurulum Seçenekleri](docs/KURULUM_SECENEKLERI.md).

---

## Tek Komutla Kurulum

Kurulum tamamen kullanıcı alanında çalışır, `sudo` istemez ve mevcut kişisel verilerinize dokunmaz:

```bash
git clone https://github.com/yafes1923/yaver-linux.git ~/Projects/yaver-linux && cd ~/Projects/yaver-linux && ./kur.sh
```

Kurulum sonrasında **KDE Uygulama Menüsü → Yaver Linux** üzerinden veya uçbirimden `yaver` komutuyla başlatabilirsiniz.

---

## Güncelleme ve Kaldırma

```bash
# Güncelleme (kişisel veriler korunur)
cd ~/Projects/yaver-linux && git pull --ff-only && ./kur.sh --guncelle

# Önceki kurulum durumuna geri dönme
./kur.sh --geri-al

# Kaldırma (kişisel veriler varsayılan olarak korunur)
./kaldir.sh
```

---

## Sürüm İndirme

İlk kararlı sürüm paketi hazırlık aşamasındadır. Yayımlandığında Ed25519 imzalı kararlı sürümler ve doğrulama özetleri [GitHub Releases](https://github.com/yafes1923/yaver-linux/releases) sayfasında paylaşılacaktır; şimdilik yukarıdaki tek komutla kurulum yöntemini kullanabilirsiniz.

---

## Belgeler ve Bağlantılar

- [Kurulum Seçenekleri ve Sistem Paketleri](docs/KURULUM_SECENEKLERI.md)
- [İmzalı Yetkili Yardımcılar ve `yaver-local` Deposu](docs/YETKILI_YARDIMCILAR.md)
- [Geliştirici Sürüm Yayınlama Rehberi](docs/SURUM_YAYINLAMA.md)
- [Güvenlik Modeli (`SECURITY.md`)](SECURITY.md)
- [Sistem Mimarisi (`ARCHITECTURE.md`)](ARCHITECTURE.md)
- [Gereksinimler (`REQUIREMENTS.md`)](REQUIREMENTS.md)
- [Katkı Rehberi (`CONTRIBUTING.md`)](CONTRIBUTING.md)
- [Üçüncü Taraf Lisanslar (`THIRD_PARTY_NOTICES.md`)](THIRD_PARTY_NOTICES.md)

---

## Lisans

Yaver Linux, **GNU Genel Kamu Lisansı v3.0 veya sonrası (GPL-3.0-or-later)** ile lisanslanmıştır. Ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
