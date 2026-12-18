# Computer Use V2 — Aşama 1

Bu dizin yalnızca ölçüm içindir. Üretim kodu buradan hiçbir modül yüklemez.
V1 varsayılan kalır. V2, mevcut Yaver oturumu ve doğrulanmış MCP ikilisini
kullanan bir deneysel bağdaştırıcıdır. Tek bir GTK deneme penceresini destekler.

## Tekrar çalıştırma

Depo kökünde, gerçek KDE Plasma Wayland oturumunda, başka bir masaüstü görevi
çalışmıyorken aşağıdaki komutlar kullanılabilir. Komutlar geçici bir profil açar.
İlk komut odak ve AT-SPI yazma ölçer. İkincisi fiziksel giriş ve görüntü
karşılaştırmasını da yapar. Test pencereleri öne gelir. Portal onayını yalnızca
kullanıcı verir. Portalı durdurmak veya Yaver penceresini kapatmak testi keser.

```sh
.venv/bin/python -m experiments.input_v2.run --rounds 1
.venv/bin/python -m experiments.input_v2.run --physical --rounds 10
.venv/bin/python -m experiments.input_v2.report .dev/input-v2/KOSU_DIZINI
```

Bağımlılıklar mevcut Yaver ortamı, sistem Python'unda GTK 3, PyGObject, Cairo
ve KDE kdialog ile sınırlı. Yeni paket kurulmaz. Ölçümdeki 480×248 mantıksal
pencere ve GTK teması dışındaki düzenlerde deneme iptal olabilir.
Olaylar yerel bir socketpair ile alınır. Tuş veya metin içeriği kaydedilmez.
İzlenen ekran kareleri yalnızca bellekte işlenir.

## Karşılaştırmanın kapsamı

- V1 ve V2 aynı oturumda 1–2–2–1 sırasıyla çalışır. Her turda önce ikinci
  test penceresine geçilir. Bu hazırlık süreye dahil değildir. Ardından
  gerçek odak değişimi, hareket, tık, AT-SPI metin, tek tuş ve panel değişimi
  ölçülür. Fiziksel hareket için V1'in en düşük hover beklemesi 100 ms.
  V2 yalnız hareket gönderir ve uygulama olayını bekler. Tooltip eşdeğerliği yoktur.
- V2, odak okumalarında her seferinde KWin'e sabit salt okunur bir betik
  yükler ve geri kaldırır. Oturuma ait D-Bus bağlantısı yeniden kullanılır.
  Yanıt gönderenin KWin sahibi ve istek kimliği denetlenir. İlk bağlamada MCP
  ile iki KWin gözlemi eşleştirilir. Sonrasında pencere UUID'si, tam kesirli
  geometri, süreç, başlık, sınıf ve görünürlük denetlenir. Odak bilgisi
  önbellekten kullanılamaz. Bu yol genel bir uygulama seçici değildir.
- Politika, Tam Yetki, oyun koruması, DesktopInputLease, Portal ve fiziksel
  tıklama öncesi yeni gözlem korunur. Aynı süreç içindeki V1 yetkilendirme
  geri çağrıları kullanılır. Ayrı bir onay hizmeti açılmaz. Toplu işlemdeki
  tek kilit önerisi, ölçülen adımlar arasındaki belirgin durum değişimleri
  nedeniyle bu deneyde uygulanmadı. Turlar boyunca kullanıcı girdisi kilitlenmez.
- Ekran için iki sürüm de yeni kare ve beklenen renkle doğrulanır. V1 tüm
  ekran değişimini ve durulmasını bekler. V2 ilk eşleşen karede yalnızca
  hedefteki 16×16 alanı sınar. Bu deney hareketli bir sahnenin durulduğunu
  veya keyfi bir uygulama sonucunun doğru olduğunu göstermez.
- `received` GTK olay işleyicisi zamanı, ekran satırında ise çizim geri
  çağrısıdır. `call` çağrının dönüşü, `confirmed` bağımsız kontrolün sonudur.
  Ortak başlangıç monotonic_ns ile ölçülür. `worker` çağrı sırasında ilgili
  iş parçacığının CPU süresidir, yerel kütüphaneler dahildir. p50 medyan,
  p95 en yakın üst sıradır. Hata ilk başarısız adımda koşuyu durdurur.
  Raporda beklenen örnek sayısı kontrol edilmelidir.
- Süreç ağacı Yaver, alt süreçleri ve test pencerelerini içerir. Harici KWin
  ve sistem Portal hizmetleri hariçtir. PSS iki uçtan büyük olanıdır.
  CPU farkları yalnız iki uçta da bulunan süreçlerden hesaplanır. İzleme
  ek yükü nedeniyle iç çağrı süreleri ayrı turlardan gelir, iç içe değerler
  toplanamaz. MCP çağrı sayısı toplam D-Bus mesaj sayısını göstermez.

## 18 Aralık 2026 ölçümü

Kaynak tabanı c1c9e8b, MCP v0.7.68, KDE Plasma Wayland, tek 1920×1080 akış.
Ölçüm kayıtları yerel .dev/v218/complete dizinindedir. Oturum görünür Yaver
QML ekranından başlatıldı. Kullanıcı Portal iznini kendisi verdi. Kod deneyinde
host zaten Codex aboneliğine bağlıydı. Model çağrısı yapılmadı. Deney dizinine
eklenen deney sürücüsü ayrı bir geçici profilde sağlayıcıya bağlanmadan çalışır.
Bu sürücünün odak ve AT-SPI yolu ayrıca doğrulandı. Fiziksel karşılaştırmada
aynı ölçüm fonksiyonu açık QML oturumundaki bir iş parçacığından çağrıldı.

Ana seride V1 19/20, V2 20/20 tam tur bitirdi. V1 son harekette ret aldı.
İlk ret gerekçesi saklanmadı. Ayrı V1 tekrarlarında bir hareket zaman aşımı
ve bir hazırlık penceresi odak hatası oldu. İmlecin aynı noktada kalması
durumunda yeni hareket beklememek için seri başlangıç konumu artık sabit.
Başarılı V1 ek turu dahil her motor için 20 tamamlanmış turun p50/p95
değerleri aşağıda. Tekrar hariç V1 medyanı 2226,6 ms. Hatalar gecikme
yüzdeliklerinin dışında. Ön denemelerdeki GTK ve GDK sürüm uyumsuzluğu,
kesirli KWin geometrisi, hareket bölgesi ve metnin içine tuş eklenmesi
ölçüm sürücüsünde düzeltildi. Bu sonuçlar genelleştirilmiş doğruluk kanıtı sunmaz.

| İşlem (ms) | V1 hedef | V2 hedef | V1 çağrı | V2 çağrı | V1 doğrulama sonu | V2 doğrulama sonu |
|---|---:|---:|---:|---:|---:|---:|
| Pencere odağı | 75,59/76,89 | 74,26/78,73 | 173,79/178,12 | 136,86/140,50 | 173,81/178,14 | 136,89/140,52 |
| Hareket | 228,73/235,59 | 79,63/86,15 | 338,63/345,46 | 89,40/95,93 | 338,66/345,48 | 89,42/95,95 |
| Tıklama | 238,75/244,70 | 53,76/55,76 | 324,05/331,13 | 139,65/142,35 | 383,67/415,94 | 198,60/202,27 |
| Tuş | 231,04/233,62 | 120,65/123,27 | 282,18/285,06 | 134,71/137,21 | 341,19/345,59 | 194,28/197,15 |
| AT-SPI yazma | 89,78/91,19 | 51,53/54,76 | 91,50/93,04 | 53,57/56,58 | 151,26/155,19 | 113,83/118,74 |
| Panel çizimi | 0,39/0,43 | 0,42/0,47 | 382,63/439,70 | 228,93/263,08 | 387,64/443,26 | 228,95/263,10 |

| Tur başına p50/p95 | V1 | V2 |
|---|---:|---:|
| Süre (ms) | 2225,75/2346,93 | 1209,33/1272,15 |
| CPU (sn) | 0,96/1,02 | 0,53/0,58 |
| PSS (MiB) | 799,99/801,27 | 800,34/803,77 |
| Süreç | 10/10 | 10/10 |

Çalışanların değiştiği birer tur var. Bellek aynı süreçte ardışık olarak
örneklendiği için V2'nin kendi bellek maliyeti ayrı ölçülemedi.

İki ek izleme turunun motor başına ortalaması aşağıdadır. Süreler ms cinsinden
ve kapsayıcıdır. Oyun taraması, yedi girdi denetimi ve politika aynı iş akışında
bulunduğundan çift sayılmamalıdır.

| Bileşen | V1 | V2 |
|---|---:|---:|
| MCP çağrı adedi | 31 | 10 |
| MCP odak sorgusu | 23 kez, toplam 919,37 | 3 kez, toplam 118,34 |
| Doğrudan KWin okuması | yok | 21 kez, toplam 42,20 |
| MCP aktivasyonu | 124,35 | 129,58 |
| Dört AT-SPI gözlemi, MCP dahil | 237,07 | 236,02 |
| AT-SPI set_value, MCP dahil | 39,92 | 40,71 |
| Yedi girdi denetimi | 410,08 | 146,80 |
| Politika değerlendirmesi, 37 kez | 0,98 | 0,95 |
| Oyun denetimi, 12 kez | 256,85 | 262,49 |
| Altı Portal D-Bus aktarımı | 1,37 | 1,46 |
| PipeWire tampon bekleme ve okuma | 271,92 | 255,61 |

MCP içindeki salt taşıma süresi ve uzak servislerin kendi CPU maliyetleri
ayrışmadı. libei bağlantısı etkin değildi. D-Bus süreleri hedefe teslimi
içermez. Hareket, tık, tuş, yazma, odak ve panel çağrılarında iş parçacığı
CPU medyanları sırasıyla V1 için 42,39 / 41,55 / 43,84 / 14,28 / 14,76 /
44,23 ms, V2 için 37,57 / 38,12 / 41,12 / 13,10 / 14,11 / 5,67 ms.

## Teknoloji kararı

Önceden çözülmüş altı sayının eşitlik kontrolü için 200 bin kayıt, 21 tur,
her 17. kayıt farklı. Medyan kayıt maliyeti C++ 1,02 ns, Rust 1,86 ns,
Python 21,15 ns. Bu dar deney derleyici optimizasyonlarını da içerir.
Tam bir Rust veya C++ motoru ölçülmedi. Gözlenen gecikmede yaklaşık 40 ms
süren bir MCP odak okumasını yaklaşık 2 ms süren taze yerel okumayla
değiştirmek çok daha etkili. Mevcut Python ve Qt yolu seçildi. İkinci bir
derleme zinciri, yerel servis veya ek paket gerekmiyor.

Kurulu paket lisansları PySide6 LGPL-3.0 veya GPL, Pillow MIT-CMU, psutil
BSD-3-Clause, GTK 3 ve PyGObject LGPL-2.1+, Pycairo LGPL/MPL, kdialog
LGPL-2.0+. Yeni üçüncü taraf kodu dağıtılmıyor. KWin betiği her okumada
oluşturulup kaldırıldığı için toplam IPC veya KWin CPU azalması varsayılamaz.
Bu sınırlı deney V1'in değiştirilmesi için yeterli değildir. Deneyi devre
dışı bırakmak için sürücüyü çalıştırmamak yeterlidir.
