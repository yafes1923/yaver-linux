# Geliştirmeye başka bilgisayarda devam etme

Dizüstü gibi ikinci bir bilgisayarda Yaver Linux'u kurmak ve geliştirmeyi sürdürmek için.

> 22 Aralık 2026 itibarıyla bu adımlar fiziksel bir ikinci bilgisayarda denenmedi. Temiz klon ve yalıtılmış ev dizininde kurulum, güncelleme ve kaldırma denendi.

## 1. Kurulum

```bash
git clone https://github.com/yafes1923/yaver-linux.git
cd yaver-linux
./kur.sh --check
./kur.sh
./yaver
```

Seçenekler: [KURULUM_SECENEKLERI.md](KURULUM_SECENEKLERI.md).

## 2. GitHub'da olmayanlar

Bunlar bilerek git dışında tutulur; gerekiyorsa kendin taşı.

| Dosya veya dizin | İçerik | Taşınmalı mı |
|---|---|---|
| `AGENTS.md`, `CLAUDE.md`, `.claude/`, `.agents/`, `.codex/` | Ajan kuralları ve uzman tanımları | Ajanlarla çalışacaksan evet |
| `PROGRESS.md`, `SON_RAPOR.md`, `DEVIR_DURUMU.md`, `IMPLEMENTATION_PLAN.md` | Geçmiş ve sıradaki iş | Evet |
| `.runtime/` | Hafıza, sohbetler, ayarlar | Yalnız aynı kişisel verilerle devam edeceksen; şifreli bir ortamla taşı, Yaver kapalıyken kopyala |
| `.dev/` | Test kanıtları | Hayır |
| `.venv/`, `.models/`, `.tools/` | Kurulan bileşenler | Hayır, `kur.sh` yeniden kurar |

Hesap oturumları ve API anahtarları sistem anahtarlığındadır; taşınmaz, yeni bilgisayarda yeniden giriş yapılır. KDE ekran paylaşımı izni de o bilgisayarda bir kez yeniden verilir.

## 3. Aynı anda iki bilgisayar

- Her işe kendi dalında başla; `main` üzerinde doğrudan çalışma.
- Bilgisayar değiştirmeden önce dalı gönder, geçince `git pull --ff-only` ile al.
- `.runtime/` dizinini eşitleme hizmetine koyma: SQLite dosyaları aynı anda iki yerden yazılırsa bozulur.

## 4. Dizüstüne özgü denetimler

- Pil ve ekran ölçeği (%125, %150): pencere, küre ve onay kartı kesilmeden görünmeli.
- Kapağı kapatıp açtıktan sonra ekran paylaşımı ve ses yeniden başlamalı.
- Dahili mikrofonla "Yaver uyan" ve sesli yanıt.
- Harici ekran takılıp çıkarıldığında küre görünür bir ekranda kalmalı.

Sonra [REGRESYON.md](REGRESYON.md) sırasını izle.
