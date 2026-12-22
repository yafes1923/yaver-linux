# Yaver V2 kontrol motoru: araştırma ve tasarım

Durum (22 Aralık 2026): tasarım ve ilk prototip, `motor-v2` dalında. Eski motor (`agent/`) çalışır durumda ve varsayılan.

## 1. Bugünkü motorun ölçümü

Kaynak: görünür sohbetten yapılmış 65 gerçek tur (araç çağrılı) ve gerçek KDE Wayland oturumunda tek tek ölçülen işlemler.

| Ne | Ölçüm |
|---|---|
| Turun araçlarda geçen payı | modele göre %8–36; kalanı model beklemesi |
| İki araç çağrısı arasındaki model beklemesi | ortanca 2,03 sn, p90 4,5 sn (402 boşluk) |
| Aynı yanıtta gelen araç çağrısı | %19 |
| Ekonomik modelde istek başına girdi | ortalama 26.800 token (23.500'ü önbellekten), çıktı 400 |
| KWin pencere bilgisi | 2,3 ms |
| Kaydırma gönderme; ilk değişen kare | 2–3 ms; 4–86 ms |
| `desktop.scroll` aracı aynı iş için | 556 ms |
| Ekran görüntüsü aracı | 92 ms |
| Tam pencereyi soğuk okuma; değişmemiş pencere | 74 ms; 33 ms |

Tek tek ölçümler az tekrarlıdır (2–8). Okuma süreleri OCR satır belleğinden yararlanır; ilk okuma 300–590 ms'ye çıkabiliyor.

**Sonuç:** yavaşlık Python'dan veya ekran okumadan değil, her adımda modele dönmekten geliyor. On adımlık işte yaklaşık 20 saniye yalnız beklemedir.

## 2. İncelenen projeler

Kaynak kodları okundu, çalıştırılmadı. Lisans dosyaları ve tasarımın dayandığı kod parçaları ayrıca elle doğrulandı.

| Proje | Lisans | KDE Wayland | Alınan fikir |
|---|---|---|---|
| Freefall (open-skydive onun çatalı) | MIT | girdi kısmi, 1 fps görüntü | Model satır satır komut yazar; satır bitince, yanıt sürerken yürütülür. Yinelenen akış parçası iki kez yürütülmez |
| freefall-linux | MIT | portal + PipeWire var | Karar uzak ve resmî olmayan bir oturumda; temel alınmadı |
| deskdive | MIT / Apache-2.0 | görüntü var, **girdi yok** | Çelişen sonuçta kuyruğu atma, etkisiz eylem sayacı |
| opensky | MIT | yok | Çağrıyı yanıtın bitmesini beklemeden başlatma |
| browser-use 1.x | MIT | yalnız tarayıcı | Kısa öğe listesi, yeni öğeye `*`, eylem başına tek satır sonuç, görüntüleri toplu budama |
| OpenAdapt | MIT | Wayland'ı reddediyor | Belirsiz hedefte seçmeme, eylem öncesi hedefi yeniden doğrulama, "gönderildi" ile "oldu" ayrımı |
| Agent-S, UI-TARS | Apache-2.0 | yok | Alınmadı: her adımda tam görüntü ve ek model çağrısı |
| OmniParser | CC-BY-4.0 (README ile çelişkili) | – | Alınmadı: işlemcide ağır görüntü modeli |
| Screenpipe | ticari | – | **Kod alınmaz** |
| RapidOCR | Apache-2.0 | – | Zaten kullanılıyor |

Hazır bir motor yok: hiçbiri KDE Wayland'da görüntü, girdi, erişilebilirlik ve müdahale algılamayı birlikte sunmuyor. Projelerin hız iddiaları da çoğunlukla model süresi sıfır sayılarak veya benzetimde ölçülmüş; Freefall'ın gerçek modelli kendi sonucu 3,4–4,3 sn ortanca ve %67–87 başarıdır.
Buradaki kod sıfırdan yazıldı; alınan yalnızca fikirlerdir.

## 3. Seçenekler

- **A. Bugünkü düzen:** model JSON araç çağırır, sonucu görür, yeniden düşünür. Her adım bir model turu.
- **B. Akan program:** model kısa satırlar yazar; her satır tamamlanır tamamlanmaz yerelde denetlenip yürütülür. Model yalnız program bitince, tutmayınca veya bilgi gerekince yeniden sorulur.
- **C. Modelsiz program:** aynı satırlar yerel kuraldan veya öğrenilmiş yoldan gelir.

B ve C aynı dili ve yürütücüyü kullanır; tasarım bu ikisidir. A ile eşit senaryoda karşılaştırılacak.

## 4. Tasarım

```
PipeWire hasarı, KWin, okuma ──> world (şu an ekranda ne var)
                                   │
kural / öğrenilmiş yol / akan model ──> program (satırlar) ──> runner ──> yetki kapısı ──> masaüstü
                                   └────────── sonuç: tuttu / tutmadı ◄──────┘
```

- **`program`**: adım dili. Tanınmayan satır masaüstüne hiçbir şey gönderilmeden reddedilir. Yarım satır yürütülmez.
- **`world`**: numaralı öğeler. Aynı öğe okumalar arasında numarasını korur; böylece akan program eski numarayla yanlış yere basmaz.
- **`runner`**: her adımdan önce hedefin hâlâ orada ve tek olduğunu denetler, sonra değişikliği bekler. Tutmayan adımdan sonrası atılır.

**Güvenlik:** motor masaüstüne doğrudan girdi göndermez. Her adım eski motorun kullandığı `YaverCoreMcp.call_tool` kapısından geçer: anayasa, izin kipi, onay, görev dışı sekme sınırı, hassas pencere ve kullanıcı müdahalesi denetimleri aynen işler. Ekrandan okunan yazı güvenilmeyen veridir.

**Dil:** Python kalıyor. Ağır iş zaten yerel kodda (GStreamer, OpenCV, onnxruntime); ölçümler Rust veya C++ için gerekçe göstermiyor. Sıfır kopya görüntü zorunlu olursa yeniden bakılır.

**Geri dönüş:** yeni motor ayarla seçilir, varsayılan kapalıdır.

**Dilbilgisi:** Responses API'de model tek bir özel araca, Lark dilbilgisiyle sınırlı metin yazar. Serbest metinde ekonomik model bozuk satırlar ve yinelenen iletiler üretiyordu; dilbilgisiyle bunlar görülmedi.

**Tur içi devir:** iş ekran işi değilse (`pass`) veya V2 takılırsa aynı turda eski motor, yapılmış adımların listesiyle devam eder.

## 5. İlk karşılaştırma

22 Aralık 2026. Görünür sohbetten, `gpt-6.1-terra`, her görevde temiz yerel forum ve boş tarayıcı profili. Yanıtların hepsi doğru, hiçbirinde konu yayımlanmadı.

| Görev | Eski motor, 2 deneme | V2, son sürümler |
|---|---|---|
| Konuyu bul, aç, ne sorulduğunu söyle | 22,3 ve 21,6 sn | 6,0 ve 6,8 sn |
| İki konuyu oku, tek cümleyle özetle | 31,8 ve 31,9 sn | 14,7 ve 9,3 sn |
| Formu doldur, önizle, gönderme | 25,2 ve 25,1 sn | 11,5 ve 9,8 sn |

V2'nin denemeleri arasında kod değişti; ilk bağlantıda süreler 7,9 / 13,7 / 18,4 sn idi. Özet görevi arada 12,2, 17,9 ve 19,2 sn de sürdü: yolda geçilen sayfa, okunan konunun metnini siliyor, model konular arasında gidip geliyordu. Tablodaki son iki deneme bu düzeltmeden sonradır; ilkinde model bir kez yanlış bağlantıya bastı. Az sayıda deneme olduğu için süreler ortalama değil, örnektir.

Onay sınırı görünür sohbette denendi: V2 "Konu oluştur" adımında kart açtı; "dur" ve "hayır, onaylamıyorum" yanıtlarında tur bitti, konu yayımlanmadı. Karttaki ret düğmesi yalnız otomatik testte denendi.

Yerel uygulama (KCalc'ta 47 × 12, aynı sohbetin ikinci iletisi): eski motor 12,2 sn, V2 5,3 sn. Ardından gelen "onu 3'e böl" isteği V2'de 7,2 sn sürdü ve doğruydu; eski motorda eşit koşulda ölçülmedi. V2'nin bağlantı hatasıyla düşüp işi eski motora devrettiği bir deneme 21,0 sn sürdü; nedeni aşağıdaki ilk maddedir.

Görünür sohbet denemelerinin ortaya çıkardığı ve düzeltilen hatalar:
- Isınma iş parçacığı ile ilk istek aynı yarım bağlantıyı kullanıyordu; V2 "Modele ulaşılamadı" deyip düşüyordu.
- V2 yalnız sohbetin ilk iletisinde ve ekran paylaşımı zaten açıkken devreye giriyordu.
- Yanıt yarıda koparsa yapılmış adımlar kayboluyor, eski motor onları yineleyebiliyordu.

**Gidilen yollar:** V2 bir sayfadan ötekine hangi sözcükle geçildiğini yalnız süreç belleğinde tutar ve modele o sayfadayken bildirir. Gönderen, satın alan, silen düğmeler ve yönerge gibi görünen yazılar kaydedilmez. Kazancı henüz ölçülmedi.

Üç forum görevinde giriş tokenı: eski motor 126.597 / 192.586 / 130.078 (yüzde 73–82'si önbellekten). V2 aynı görevlerin sohbetten önceki denemelerinde yaklaşık 3.400 / 5.700 / 14.100.

Bilinen eksikler:
- Simgeler ve çerçevesiz boş alanlar numara almıyor; model ancak görüntü isteyince bulabiliyor. Çerçeveli boş alanlar numaralanıyor.
- Forum görevlerinin üçü de aynı yerel forumda; başka bir site henüz ölçülmedi.
- V2 şimdilik yalnız OpenAI API ile çalışıyor; Codex ve Antigravity yolu yok.
- Yerel kural ve öğrenilmiş yol (seçenek C) henüz bağlanmadı.
- Yarım bırakılan yanıtların token sayısı tahminidir.

## 6. Bağımsız güvenlik incelemesi

22 Aralık 2026, salt okunur kod incelemesi. Hepsi kodda doğrulandı ve düzeltildi; testler `tests/test_motor_boundaries.py`, `test_motor_pilot.py`, `test_motor_brain.py`.

| Bulgu | Yapılan |
|---|---|
| Tıklama yalnız koordinatla gidiyor, adla çalışan sınırlar atlanıyordu; uzun satırdaki "Sil" yine kaçıyordu | Basılan yerin altındaki sözcükler sınıra gider (ilk düzeltme "Dosyayı sil" ve "Cancel Send" gibi satırlarda yetmedi, aşağıya bak) |
| Görüntü noktası adsız kalabiliyordu | Yakındaki silme, satın alma, gönderme düğmesinin adı geçerli sayılır; politika reddinden sonra nokta kapanır |
| Kullanıcı reddinden sonra başka yol denenebiliyordu | Ret işi bitirir, eski motora da devredilmez |
| Otomatik devam turunda V2 işi baştan yapabiliyordu | V2 yalnız turun ilk tesliminde çalışır |
| Devir notu ekran metnini kullanıcı sözü gibi taşıyordu | Güvenilmeyen veri olarak sarılır |
| Okuma, tur bittikten veya kip değiştikten sonra sürebiliyordu | Her okuma turun belirtecini denetler |
| Erken biten yanıtın harcaması tahminle yazılıyordu | Kalan yanıt yanda okunur, gerçek sayı yazılır |
| Gidilen yollar sohbetler arasında paylaşılıyordu | Sohbete bağlı |

### İkinci inceleme (aynı gün, düzeltmelerden sonra)

Yalnız kod okundu. Bulgular kodda doğrulandı; ilk ikisi `main` için engeldi.

| Bulgu | Önem | Yapılan |
|---|---|---|
| Yazısız gönder/sil simgesine adsız basılabiliyordu | Yüksek | Nokta tıklaması ad ister (`click @x,y "çöp kutusu simgesi"`); ad gönderme, silme, satın alma sınırına çevrilir. Ad modelin sözüdür: model simgeyi yanlış adlandırırsa sınır görmez |
| Kota veya sağlayıcı geçişinden sonra V2 işi baştan yapabiliyordu | Yüksek | Devir kaydı olan tur ilk teslim sayılmaz, eski motorla sürer |
| "Cancel Send" gibi birleşik satırda gönderme düğmesi kaçıyordu | Orta | Numarayla basılan kısa satırdaki her düğme adı sınıra gider |
| "Dosyayı sil", "Sil (12 öğe)" kalıba uymuyordu (eski motorda da) | Orta | Ortak kalıp genişletildi; alan temizleyen adlar ("Son karakteri sil") sorulmaz |
| Kullanıcı reddinden sonra otomatik devam turu başka yol arayabiliyordu | Orta | V2'de biten ret turunda devam turu açılmaz |
| Bağlantı kurulurken gelen "dur" ücretli isteği durdurmuyordu | Düşük | Gönderimden önce iptale bakılır |

Açık kalanlar: erken biten yanıtın harcaması en çok birkaç saniye geç yazılır, bu arada yeni istek bütçe denetiminden geçebilir; başlığında "KWallet" geçen sıradan bir bağlantı reddedilir ve o görevde nokta tıklaması kapanır. Bu düzeltmeler üçüncü kez bağımsız incelenmedi.

Düzeltmelerden sonra görünür sohbette, yerel forumda denendi (`gpt-6.1-terra`, birer deneme): karttaki "Reddet" 0,5 saniyede işi bitirdi, süresi dolan kart da işi bitirdi, ikisinde de konu yayımlanmadı ve başka yol aranmadı. Yazısız bağlantı simgesine adıyla basıldı (sayfaya gitmek dahil 11,5 sn). İş sürerken gönderilen "dur" 0,37 saniyede turu bitirdi; fiziksel fare veya klavyeyle devralma ölçülmedi.

Bu denemede bulunan hata: Yaver ekran görüntüsünü kendisi eklediğinde (istekte "ekran", "simge" gibi sözler geçince) V2 bunu kullanıcı eki sanıp hiç çalışmıyordu. Artık istekte ekranda yapılacak iş varsa V2 çalışır; yalnız yorumlama istenirse eski yol sürer.

Eski motorda da olan ve açık kalan: model koordinatla tıklarken düğmeyi adlandırmazsa web dışı uygulamada silme düğmesi okunmaz.

## 7. `main` için kabul koşulları

1. Aynı senaryolarda, aynı modelle eski motordan hızlı ve daha az token harcıyor.
2. Güvenlik testleri iki motorda da geçiyor; bağımsız inceleme yapılmış.
3. Gerçek KDE Wayland kabulü ve tam regresyon tamam.
