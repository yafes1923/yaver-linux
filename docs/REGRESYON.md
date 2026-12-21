# Regresyon testleri

## Sıra

1. **Odaklı test:** Değişen kodun modülünü çalıştır.
   `PYTHONPATH=src:tests QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest test_change_wait_dec22`
2. **Gerçek KDE Plasma Wayland kabulü:** Görünür Yaver penceresinden dene. Testlerin geçmesi bunun yerine geçmez.
3. **Tam regresyon:** Kabulden sonra bir kez.
   `tools/tam_regresyon.sh`

## Tam regresyon

- Her modül ayrı süreçte ve ekransız çalışır. Tek süreçli `unittest discover` 21 Aralık 2026'da 9 dakikada bitmeyip durduruldu; kullanma.
- Fiziksel girdi kilidini alan modüller birbirini reddettirdiği için tek kolda sırayla koşar. Ötekiler paralel çalışır (`YAVER_TEST_KOL`, varsayılan çekirdek sayısının yarısı).
- Düşen modül tek başına bir kez daha koşar. Özet iki sonucu da yazar: "tek başına GEÇTİ" sıra veya yük bağımlılığı demektir, düzelmiş demek değildir.
- Günlükler ve `OZET.txt`, `.dev/regresyon/<tarih-saat>/` altındadır. Bu dizin git dışındadır.
- Çıkış kodu, tekrarında da düşen modül varsa 1 olur.

Koşu sırasında canlı hız ölçümü veya masaüstü kabulü yapma; ikisi de sonucu bozar.

## Yalnız gerçek masaüstünde görülebilenler

| Konu | Nasıl denenir |
|---|---|
| Tıklama ve bekleme sonrası kare | Yaver'de paylaşım açıkken bir pencereye tıklat; yanıttaki kare güncel mi bak. 22 Aralık 2026'da yakalama yolu sahteyle değiştirildiği için testler geçerken canlıda hiç kare dönmüyordu. |
| İzin penceresinin yinelenmemesi | Yaver'i kapat, aç, "Ekran paylaş"a bas. KDE izin penceresi çıkmamalı. |
| Durum küresi | Sürükle, Yaver'i kapat ve aç; küre bırakılan yerde olmalı. |
| Forumda konu açma | `tools/yerel_forum/sunucu.py` ile yerel forumu başlat, isteği Yaver sohbetinden yaz. Sonucu `/api/durum` ile Yaver'den bağımsız doğrula. |
| Ses, Portal ve Polkit pencereleri | Yalnız bilgisayarın sahibi deneyebilir. |

## Ölçüm

Hız karşılaştırmasında aynı pencereyi, aynı bekleme süresini ve aynı görüntü boyutunu kullan. Öncesi ve sonrası farklı koşullardaysa bunu sonucun yanına yaz.
