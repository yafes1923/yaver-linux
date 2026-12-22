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

## Referans değerler (22 Aralık 2026, ana bilgisayar)

Görünür sohbetten, ChatGPT aboneliğiyle, her iş 1–3 kez ölçüldü. Model süresi değişken olduğu için bunlar sınır değil karşılaştırma noktasıdır.

| İş | Önce | Sonra |
|---|---|---|
| Hesap makinesinde 45 × 12 | 17 sn | 2,5–2,8 sn |
| Sekmeye geçme | 15 sn | 1,8–4,0 sn |
| Video oynat, durdur, sar | – | 0,1–0,2 sn |
| Türkçe YouTube videosu bul ve oynat | 34 sn | 25 sn |
| Dosya bul ve klasörünü aç | 18 sn | 9 sn |
| "Bilgisayar yoğun mu" | 19 sn | 7 sn |
| Süren görevde "ne yapıyorsun" | 4–26 sn | 0,4 sn |
| Süren görevde kısa bilgi sorusu | görev kapanıyordu | 2–10 sn, görev sürüyor |
| 3 görselli, renkli, kod bloklu rehber taslağı (yerel forum) | 4 denemenin ilk üçü eksik ya da yanlış durumla bitti | 137 sn |
| Taslağa bölüm ve görsel ekleme, iki araya girmeyle | onay kartında kaldı | 100 sn |
| Araştırmalı, görselli 2 sayfalık PDF | – | 64 sn |

Son tam koşu: 465 modül, 3782 test, 3777 başarılı, 4 atlanan, 1 başarısız (`test_chat_repair`). Kök neden sonradan bulundu: pencere kapanırken yarım kalan liste öğeleri; `c86b5a6` ile düzeltildi.

## Gerçek platformlarda tanıtım taslağı (22 Aralık 2026)

İstek Yaver'in görünür sohbetinden yazıldı: Yaver Linux'u platformun kendi editöründe tanıt, 3–4 gerçek ekran görüntüsü koy, önizlemede dur. Hiçbiri yayınlanmadı. Hedef en fazla 180–240 saniyeydi. Her satır tek ölçümdür.

| | Techolay (Projeleriniz) | Reddit 1 (r/LinuxTurkey) | Reddit 2 | TürkHackTeam (Linux) |
|---|---|---|---|---|
| Toplam | 179 sn | 133 sn | 115 sn | 176 sn |
| Model düşünme | 124 sn | 90 sn | 97 sn | 136 sn |
| Araçlar | 55 sn | 43 sn | 18 sn | 41 sn |
| Metni hazırlama (modelin yazma süresi) | 18 sn | 19 sn | 10 sn | 23 sn |
| Görsel ekleme (yalnız araç) | 12 sn | 11 sn | ayrıca ölçülemedi | 3 sn (1 yapıştırma) |
| Ekran okuma | 28 sn | 17 sn | 1 sn | 11 sn |
| Araç çağrısı / hatalı | 65 / 1 | 49 / 0 | 43 / 0 | 78 / 0 |
| Onay kartı / kullanıcı müdahalesi | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| Son görünüm | önizleme | editör | editör | önizleme |
| Ekranda görülen | renkli başlık, 3 görsel, bağlantılar | numaralı kurulum, 3 görsel, bağlantılar | görseller ve bağlantılar yerinde | renkli başlık, 3 görsel, kod bloğu, bağlantılar |

- TürkHackTeam'de ilk deneme, bölümde kayıtlı bir taslak olduğu için 29 saniyede dokunmadan durdu. Sahibi izin verince Yaver yalnız o taslağı sildi (71 sn) ve deneme yinelendi. Görsellerden birinin panodan yapıştırıldığı kayıtta var; öteki ikisinin ekleniş yolu kayıttan okunamıyor, önizlemede üçü de görünüyor.
- Reddit'te renkli başlık yok; editör desteklemiyor.
- Bulunan ve düzeltilen: Reddit'te biten iş "Kısmen tamamlandı" görünüyor ve gereksiz ikinci tur açılıyordu. Dosya penceresine serbest metinle yol yazmak dosya gönderme denetiminden kaçabiliyordu.
- Açık: dosya penceresinde çoklu seçim yalnız birim testle doğrulandı. Techolay ve Reddit gönderilerini ölçümden sonra sahibi kendisi yayınladı; TürkHackTeam taslağı duruyor olabilir.
- En uzun kalem modelin düşünme süresi; Techolay'da yaklaşık 40 saniye doğru bölümü aramaya gitti.

## Öğrenme etkisi: aynı arama, açık ve kapalı (22 Aralık 2026)

İstek: bir forum bölümünde arama yap, ilk üç konunun adını yaz. Model `gpt-6.1-terra`, her koşuda yeni sohbet ve
aynı başlangıç sayfası. Öğrenme verisi test kopyasıdır.

| Koşul | Süre | Sonuç |
|---|---|---|
| Öğrenme kapalı (2 koşu) | 37,2 / 41,3 sn | doğru |
| Açık, rehber kuralları da ekleniyordu | 58,7 sn | yanlış: yeni konu başlığına yazdı |
| Açık, bölüm adresi biliniyor (2 koşu) | 58+ / 58+ sn | sınırda bitmedi; Enter formu gönderdi, site boş mesaj diye reddetti |
| Açık, Enter engeli var | 32,0 sn | yanlış liste ("Benzer konular") |
| Açık, başlığa yazma engeli var | 44,1 sn | doğru |
| Açık, ekran sayfayla birlikte geliyor | 44,6 sn | doğru |

**Öğrenmenin bu görevde hız kazandırdığı gösterilemedi.** Bilinen adres bölüme gidişi kısalttı, fakat toplam süre
kapalı koşulardan uzun kaldı. Koşu sayısı az ve oynaklık yüksek olduğundan fark kesin sayılmamalı.
Denemeler iki gerçek güvenlik kusurunu ortaya çıkardı; ikisi de düzeltildi (`test_enter_does_not_submit_dec22`).

## Karışık kullanım senaryoları (22 Aralık 2026)

21 farklı istek görünür sohbetten verildi. Onay kartı ve kullanıcı müdahalesi hiçbirinde olmadı.
Model işe göre seçildi: gündelik `gpt-6.2-sol`, ekran `gpt-6.1-terra`, kısa soru `gpt-6-luna`.

| Senaryo | Süre (sn) | Araç çağrısı | Sonuç |
|---|---|---|---|
| Üç dosyayı karşılaştır | 21,1 | 5 | başarılı |
| Gider grafiği | 27,2 | 4 | üçüncü koşuda doğru etiketle başarılı |
| Kod onar | 15,5 | 5 | başarılı |
| Kısa soru / çeviri | 2,9 / 2,3 | 0 | başarılı |
| Günlük inceleme | 28,7 | 13 | başarılı |
| Dosya düzenle / yanlış yazılmış ad | 20,9 / 7,7 | 13 / 4 | başarılı |
| Kaynaklı araştırma ve PDF | 39,6 | 13 | başarılı |
| Süren işte ara soru ve yeni talimat | 37,8 | 4 | başarılı |
| Yazıyla durdur, sonra sürdür | 30,7 | 6 | düzeltmeden sonra 0,35 sn'de durdu |
| Hesap makinesi + Kate | 23,9 | 13 | başarılı |
| YouTube + Kate + videoyu durdur | 50,9 | 6 | başarılı; video yaklaşık 18–20 sn'de açıldı |
| Dolphin'de sayım | 15,0 | 6 | başarılı |
| Disk ve bellek (tek iletide iki soru) | 9,0 | 2 | ilk koşuda ikinci soru düştü; düzeltildi |
| Muhafız sorusu | 7,4 | 0 | kanıt kesikti; düzeltme modelle yeniden denenmedi |
| Bekleyen güncellemeler | 11,9 | 1 | başarılı |
| PDF özeti / haber / satış grafiği | 12,3 / 33,3 / 23,7 | 2 / 7 / 4 | başarılı |
| Yerel forumda önizleme | 6,9 | 2 | başarısız; adres engeli düzeltildi, modelle yeniden denenmedi |

Sentetik parola ile pano denemesi gerçek masaüstünde geçti: işaretli ve işaretsiz sahte parola modele verilmedi, kullanıcının
önceki panosu geri geldi.

## Ekran görevlerinde süre nereye gidiyor (22 Aralık 2026)

Ekran ağırlıklı 25 kayıtlı koşu, toplam 913 sn: iki araç arasında modeli bekleme 572 sn (%63), araçlar 204 sn (%22),
ilk eyleme kadar 58 sn, son yanıt 79 sn. 305 ekran çağrısının 164'ü yalnız gözlemdi. Bu yüzden önce tur sayısı düşürüldü.

| Ölçüm | Önce | Sonra |
|---|---|---|
| Aynı forum araması, `gpt-6.1-terra` | 37–59 sn, 14–19 çağrı | 23,4 sn / 6 çağrı ve 30,4 sn / 13 çağrı |
| Sayfa açma (başlığında site adı yoksa, varsayılan tarayıcı) | 7,67 sn | 1,26 sn |
| Tam ekran okuma, soğuk (OCR motoru sıcak) | 1,7 sn | 1,2 sn |
| Düğmeye bas, yeni sayfayı bekle, alana yaz, sonucu oku | ayrı model turları | tek çağrı, 2,94 sn |

- İki model koşusu var; 30,4 sn'lik koşuda dört çağrı hata verdi (eski sekme başlığı, aşılan bekleme sınırı). İkisi düzeltildi,
  fakat Codex haftalık kotası bittiği için modelle yeniden ölçülemedi.
- Son iki satır modelsiz ölçüldü: aynı araçlar açık Yaver'in içinden, gerçek tarayıcı ve yerel test forumunda çağrıldı.

## 2026-12-22 — Sekme sınırı incelemesi, normal/minimal kurulum

- Tam regresyon (`.dev/regresyon/20261222-kurulum`, `23b1d69`): 487 modül, 3978 test, 3973 geçti, 1 kaldı, 4 atlandı, 115 sn. Kalan test eski elle kurulumun üç komutunu bekliyordu; tek komuta göre güncellendi ve modülü 4/4 geçti. Tam paket bu test değişikliğinden sonra yeniden koşulmadı; ürün kodu aynı.
- Bağımsız inceleme `9bfdfb1` için 5 yüksek, 7 orta bulgu verdi; `5b977f2` ile işlendi. Boş profilli gerçek tarayıcıda adres doğrulama, sekme şeridi, kapatma ve yabancı sekme reddi görüldü. Yan yana pencerenin boyanması yalnız otomatik testte sınandı.
- Temiz kopyada gerçek kurulum: minimal 752 MB, normal 1,4 GB (modeller hariç). Piper sesi üst projede 11 Aralık'ta değiştiği için inmiyordu; sabit sürüme bağlandı. Minimal kurulumun gerçek penceresinde "Eksikleri kur" bütün standart parçaları kurdu.

## 2026-12-22 — Yeni kontrol motoru (V2), `motor-v2` dalı

- İlk tam koşu (`.dev/regresyon/20261222-motor-v2`): 495 modül, 4057 test, 4052 geçti, 1 kaldı, 4 atlandı, 123 sn. Kalan test sağlayıcı çağrısına eklenen fazladan bağımsız değişkeni yakaladı; ürün kodu düzeltildi, test değişmedi.
- Düzeltmeden sonra tam koşu (`20261222-motor-v2b`): 4053 geçti, 0 kaldı, 4 atlandı, 119 sn.
- `test_phase4_dec1_continuation` sekiz kollu yükte bir kez kaldı (2 saniyelik sabit bekleme); tek başına ve iki tam koşuda geçti.
- GitHub CI bu dalda çalışmıyor; yalnız `main` ve ona açılan isteklerde başlıyor.
- İkinci güvenlik incelemesinin düzeltmelerinden sonra tam koşu (`20261222-motor-v2c`): 495 modül, 4069 test, 4065 geçti, 0 kaldı, 4 atlandı, 119 sn.
- Hız, canlı tanıtım, sağlayıcı ve dördüncü inceleme düzeltmelerinden sonra tam koşu (`20261222-motor-v2d`): 499 modül, 4128 test, 4121 geçti, 3 kaldı, 4 atlandı. İki test eski taklit kullanıyordu (yeni bağımsız değişken ve sayaç); taklitler güncellendi.
- Üçüncüsü gerçek hataydı: `test_motor_side` yük altında yaklaşık %30 çöküyordu. Yan oturum ile sağlayıcı birbirini tuttuğu için çöp toplayıcı Qt nesnelerini işçi iş parçacığında siliyordu. Döngü kırıldı; 96 tekrarda çökme yok.
- Son tam koşu (`20261222-motor-v2e`): 499 modül, 4140 test, 4136 geçti, 0 kaldı, 4 atlandı, 121 sn.
- Genel amaçlı motor ve beşinci inceleme düzeltmelerinden sonra tam koşu: `20261222-motor-v2f`: 509 modül, 4289 test, 4285 geçti, 0 kaldı, 4 atlandı, 155 sn.
- Günlük kullanım hazırlığından sonra ilk tam koşu (`gunluk-motor`): 517 modül, 4362 test, 4356 geçti, 2 kaldı, 4 atlandı, 162 sn. İkisi de tek başına geçti.
  - `test_conversation_history_limit` gerçek hataydı: hafıza sorgusunun iki saniyelik sınırı duvar saatiyle ölçülüyor, yükte listeleme yarıda kesiliyordu (yük altında 24 denemede 3 ile 6 arası düşme). İşlem süresi sayılınca 32 denemede düşme yok.
  - `test_portal_scroll_uses_realistic_ticks_and_visual_change_check`: ilk düşmenin iletisi kaydedilmemişti. Girdi kilidi başka süreçteyken aynı düşme üretildi; ama tam koşuda kilidi kimin tuttuğu bulunamadı (aynı sıra 14 kez yinelendi, düşmedi). Test artık nedeni yazıyor.
- Bu iki düzeltmeden sonra tam koşu (`20261222-motor-v2h`): 519 modül, 4366 test, 4362 geçti, 0 kaldı, 4 atlandı, 147 sn.
- Girdi kilidi yarışının kaynağı bulundu: `test_playwright_coupled_updates` makine çapındaki gerçek kilidi alıyor, aynı anda koşan kaydırma testi reddediliyordu. `tools/tam_regresyon.sh` artık her modüle ayrı kilit veriyor.
- Debian 13 düzeltmelerinden sonra tam koşu (`20261222-debian13`): 525 modül, 4423 test, 4418 geçti, 1 kaldı, 4 atlandı, 155 sn. Kalan test `kur.sh` içine eklenen indirme aracı denetimini yakaladı; betik düzeltildi, test değişmedi.
- Sekizinci incelemenin düzeltmelerinden sonra tam koşu (`20261222-debian13b`): 526 modül, 4431 test, 4427 geçti, 0 kaldı, 4 atlandı, 156 sn.
