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

### Süre nereye gidiyordu

Yazısız bağlantı simgesine basma görevi (yerel forum, `gpt-6.1-terra`) 11,3–12,7 sn sürüyordu. Ölçülen kayıplar: modelin simge için uydurduğu sözcüğü ekranda arama ve her yanlış tahminde görüntüyle büyük modele geçme, duran sayfada 1,2 sn fazla bekleme, pencereyi modele seçtirme.

| Aşama | Süre (motor / tur) |
|---|---|
| Önce | 11,3–12,7 sn |
| Beklemeler ve yanlış tahmin düzeltilince | 7,4 / 8,4 ve 5,8 / 6,8 sn |
| Pencere yerelde seçilince | 6,3 / 7,3 sn |
| Aynı istek ikinci kez: iki adım modelsiz | 4,7 / 5,6 sn |
| Son güvenlik düzeltmelerinden sonra, iki deneme | 8,0 / 9,0 ve 5,9 / 6,9 sn |
| Konu okuma, aynı düzeltmelerle | 3,4 / 4,5 ve 2,7 / 3,6 sn |

Son satırda süre arttı: "Konu aç" gibi iş başlatan düğmeler artık modelsiz yola girmiyor, bu görevde yalnız ilk adım modelsiz. Güvenlik için kabul edildi.

Son güvenlik düzeltmelerinden sonra konu okuma bir kez daha ölçüldü: 3,5 / 8,6 sn (motor / tur; dolu abonelikten ücretli hizmete geçiş dahil).

**Bilinen yol:** aynı istek bir kez iyi bittiyse baştaki adımları modelsiz yinelenir. Her adımda sayfa, yazı ve yeri denetlenir; ilk farkta iş modele kalır. Gönderen, silen, onaylayan, değiştiren düğmeler ve isteğin kendisinde geçmeyen adlar yola girmez. Diske ekran yazısı yazılmaz; adım, isteğin hangi sözcüklerine basıldığını sayı olarak tutar.

**Hızlı model:** düz adımları ucuz ve hızlı model yazar (`gpt-6-luna`, Gemini'de aynı ailenin `-low` modeli). Adım tutmazsa veya iş uzarsa seçili modele geçilir.

**Denenip bırakılanlar:** okumayı parçalara bölmek ve paralel yapmak, düşünmeyi tümüyle kapatmak ölçülür kazanç vermedi. Responses API'nin WebSocket kipi o gün ertelendi, gece eklendi (bölüm 6b).

### Canlı uygulama tanıtımı

"Hesap makinesini aç ve göstererek tanıt" gibi istekte V2 bölümleri kendisi çıkarır, yerlerini çerçeveyle gösterip anlatır. Kaldığı yer turlar arasında tutulur; soru, "diğer bölüm", "önceki bölüme dön", "uygulamalı göster" ve "yeter" anlaşılır. Uygulamaya özel kural yoktur. Sistem Monitörü'nde sentetik sesle ve yazıyla denendi; fiziksel mikrofonla denenmedi. Anlatılmamış bölüm geçilemez, ses bitmeden sonraki adıma geçilmez, kullanıcı Yaver'in penceresine geçerse beklenir.

### Sağlayıcılar

| Sağlayıcı | Durum |
|---|---|
| OpenAI API | Canlı doğrulandı |
| Antigravity (Gemini) | Canlı doğrulandı: üç turdan oluşan konu okuma 15,7 sn, sonraki 11,4 sn. Haftalık kota resmen dolu; servis istekleri ara ara geçiriyor. Bu yüzden ölçümler örnektir |
| Codex | Yalnız otomatik testte. Haftalık kota 27 Aralık'ta yenilenecek |
| OpenRouter ve yerel uçlar | OpenAI yolunu kullanır; canlı denenmedi |

Abonelikte V2, açık bağlantıda ayrı ve araçsız bir oturum kullanır; o oturumdan gelen her araç ve izin isteği reddedilir. Görev ortasında kota biterse sıradaki sağlayıcı yapılan adımları ve retleri devralır. Bu geçiş gerçek masaüstünde, taklit kota hatasıyla denendi: üç adım yinelenmeden iş tek soruyla bitti.

**Gidilen yollar:** V2 bir sayfadan ötekine hangi sözcükle geçildiğini yalnız süreç belleğinde tutar ve modele o sayfadayken bildirir. Gönderen, satın alan, silen düğmeler ve yönerge gibi görünen yazılar kaydedilmez. 

Üç forum görevinde giriş tokenı: eski motor 126.597 / 192.586 / 130.078 (yüzde 73–82'si önbellekten). V2 aynı görevlerin sohbetten önceki denemelerinde yaklaşık 3.400 / 5.700 / 14.100.

Bilinen eksikler:
- Simgeler ve çerçevesiz boş alanlar numara almıyor; model ancak görüntü isteyince bulabiliyor. Çerçeveli boş alanlar numaralanıyor.
- Forum görevlerinin üçü de aynı yerel forumda; başka bir site henüz ölçülmedi.
- Codex yolu canlı denenmedi.
- Antigravity her soruya yaklaşık 13.000 tokenlık kendi yönergesini ekliyor ve tur başına 2–3 sn bekletiyor.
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

Bu incelemeden açık kalan iki bulgu (geç yazılan harcama, "KWallet" başlıklı bağlantının reddi) sonradan kapatıldı.

Düzeltmelerden sonra görünür sohbette, yerel forumda denendi (`gpt-6.1-terra`, birer deneme): karttaki "Reddet" 0,5 saniyede işi bitirdi, süresi dolan kart da işi bitirdi, ikisinde de konu yayımlanmadı ve başka yol aranmadı. Yazısız bağlantı simgesine adıyla basıldı (sayfaya gitmek dahil 11,5 sn). İş sürerken gönderilen "dur" 0,37 saniyede turu bitirdi; fiziksel fare veya klavyeyle devralma ölçülmedi.

Bu denemede bulunan hata: Yaver ekran görüntüsünü kendisi eklediğinde (istekte "ekran", "simge" gibi sözler geçince) V2 bunu kullanıcı eki sanıp hiç çalışmıyordu. Artık istekte ekranda yapılacak iş varsa V2 çalışır; yalnız yorumlama istenirse eski yol sürer.

Eski motorda da olan ve açık kalan: model koordinatla tıklarken düğmeyi adlandırmazsa web dışı uygulamada silme düğmesi okunmaz.

### Üçüncü inceleme

Bilinen yol, abonelik oturumu, canlı tanıtım ve simge kanıtı incelendi: 1 yüksek, 7 orta, 6 düşük bulgu. Yetki kapısını tümüyle atlayan yol bulunmadı.

| Bulgu | Önem | Yapılan |
|---|---|---|
| Simgenin çevresindeki belge veya panelin adı, simgenin adı sayılabiliyordu | Yüksek | Ad yalnız basılabilir öğeden alınır |
| "Bu pencereye yazıldı" bilgisi geç görünen yazıda, sağlayıcı değişince ve sonraki turda kayboluyordu | Orta | Yazı gönderilir gönderilmez, sohbet boyunca tutulur; mesajlaşma uygulamaları hep riskli sayılır |
| Pencere öne getirme reddedilince iş eski motorla sürüyordu | Orta | Ret işi bitirir |
| Bilinen yol, aynı yazıya sayfanın başka yerinde de basabiliyordu | Orta | Yalnız aynı yerdeki yazıya basılır; aynı başlıklı ikinci pencere varsa yol başlamaz |
| "Evet", "Sıfırla", "Takip et" gibi düğmeler yola girebiliyordu | Orta | Yolu bitiren adım sayılırlar |
| Düğme yazıları diske açık yazılıyordu | Orta | Yazılmaz |
| Açık tanıtım, ilgisiz mesajlara da ekran izni veriyordu | Orta | Yalnız tanıtımla ilgili sözlerde ve Root kipinde |
| İpucu sanılan yazı saat veya "yazıyor…" olabiliyordu | Orta | İmlece yakın tek yeni satır aranır |
| Altı düşük bulgu (etiket istisnası, kısmi okuma, silinen dersin adımları, araçsız oturum denetimi, kimliksiz istek, kip düşürme) | Düşük | Kapatıldı |

Ayrıca bulundu: sağlayıcı değişince tur numarası da değiştiği için V2'nin adım ve ret kaydı kayboluyordu; artık taşınıyor. İzin penceresi açıkken V2 modele sormaz, işi kullanıcıya bırakır. 

### Dördüncü inceleme

Üçüncü incelemenin düzeltmeleri ve sonraki kod incelendi: 6 orta, 6 düşük bulgu. Yetki kapısını tümüyle atlayan yol yine bulunmadı. Testler: `tests/test_motor_review4_dec22.py`.

| Bulgu | Önem | Yapılan |
|---|---|---|
| Sağlayıcının bağlanmasını bekleyen yeni ileti, önceki görevin adımlarını devralabiliyordu | Orta | Adımlar yalnız sağlayıcı değiştiren aynı görevle taşınır |
| Tırnak içine yazılan nokta, "noktanın adı yazılmalı" kuralını atlatıyordu | Orta | Reddedilir |
| "button" gibi anlamsız ad veya simge yazı tipi karakteri kanıt sayılıyordu; adsız simge, içinde durduğu kartın adıyla geçebiliyordu | Orta | Kanıt sayılmaz |
| Aracın kendi içindeki yasak ret sayılmıyordu | Orta | Öndeki pencereye girdi yasaksa kesin ret. Her `PolicyError` ret sayılmaz, çünkü sıradan hatalar da bu adla bildiriliyor |
| İpucuna bakmayı veya ekran paylaşımını reddetmek işi bitirmiyordu | Orta | Bitirir; KDE'nin paylaşım penceresini kapatmak da rettir |
| Dolan kota, sorulan model yerine son sohbet modeline yazılabiliyordu | Orta | Seçili modele yazılır |
| Altı düşük bulgu ("yeter" ve biten tanıtım, yazılan pencere kaydı, parola pencereleri, ret sınıflaması, bütçe beklemesi, yolu bitiren düğmeler) | Düşük | Kapatıldı |

Bu düzeltmeler beşinci incelemede yeniden okundu.

Kalan sınır: kötü niyetli bir sayfa kendi düğmesine yanlış ad veya ipucu yazabilir; bu adlar kanıt sayılır.

### Beşinci inceleme (22 Aralık, gece)

İki salt okunur inceleme yapıldı: biri motor ve sınır kuralları, öbürü sistem tarafı. Kritik bulgu yok. Kapatılanlardan öne çıkanlar:

| Bulgu | Yapılan |
|---|---|
| "Yazdığımız sayfa" kuralı gerçek uygulamada hiç çalışmıyordu; test değeri elle veriyordu | Yazma sonucu hedef pencereyi taşıyor, test gerçek yoldan geçiyor |
| Düğmenin adı tek kanıttı ("Gönder" yerine "Tamam", "Devam") | Onay düğmesinde üstündeki soru okunur; Yaver'in yazdığı sayfada formu tamamlayan düğme sorulur; benzer harfler ve görünmez karakterler çözülür |
| Tab ile seçilen, okunmamış düğmeye Enter veya boşluk | Tarayıcıda kart |
| Sayfanın isteyebileceği kişisel veri | Sahibin bu işte vermediği telefon, kimlik, kart, IBAN ve e-posta için kart |
| Sabit bağla aynı olan iki dosyayı kopyalamak ikisini de boşaltıyordu | Aynı dosya reddedilir |
| Antigravity kum havuzu oturum veri yolunun tamamına erişiyordu | Yalnız anahtarlık hizmetine süzgeçli yol; model listesi ve görsel üretimi de kum havuzunda |
| Eski sürüme düşürme, KWin iletilerinde gönderen kimliği, yabancı `threadId` | Reddedilir |

İncelemeden sonra canlı denemede bir açık daha bulundu: kapı "Kayıt ol" düğmesini yalnız "Kayıt" diye okuyor ve form onaysız gidiyordu (yerel deneme sayfası). Kapı artık tam adı ve basılan adı birlikte yargılıyor; aynı denemede kart çıktı, sunucuya bir şey gitmedi. Bu son düzeltme bağımsız incelenmedi.

### Altıncı inceleme ve etkiye dayalı kapı (22 Aralık, gece)

Basış artık adına göre değil etkisine göre tek yerde yargılanıyor (`agent/effect.py: press_boundary`): isteğin amacı ve sözleri, hedef program ve pencere, yazılan veri, dışarı giden veya geri alınamayan sonuç birlikte değerlendirilir. Model, öğrenilmiş yol, fare, klavye, sürükleme, DOM ve erişilebilirlik yolları aynı kapıdan geçer. Tanınmayan ama gönderebilecek düğmede kart çıkar (canlıda "Veröffentlichen" ile denendi).

Bağımsız inceleme (yalnız kod okuma) 12 bulgu verdi, hepsi kodda doğrulandı. On bulgu düzeltildi, ikisi kısmen. Düzeltmeler yeniden incelenmedi.

| Bulgu | Yapılan |
|---|---|
| Sürükleme, toplu işlem ve bazı DOM yolları kapıyı atlayabiliyordu | Aynı denetime bağlandı |
| Doldurulmuş formda düz Enter gönderebiliyordu | Enter basılmaz, düğmeye adıyla tıklanması istenir. Canlıda denendi: yerel sunucuya bir şey gitmedi |
| Öğenin adı kapıya sorulurken ve basılırken farklı olabiliyordu | Eski ad, yeni ad ve rol birlikte denetlenir |
| Tıklanabilir `div` ve `#` bağlantısı düğme sayılmıyordu | Düğme sayılır; okunamayan öğe de öyle |

**Yetkili yardımcı ve güncelleme:**
- Yardımcı deposuna yalnız yayındaki depoyu imzalayan anahtarın dosyaları konur.
- Güncelleme, yayımlama, izleyici kurma ve kaldırma ayrı Polkit eylemidir.
- `kur.sh --geri-al` yalnız SHA-256 özeti kayıtlı sürümleri kurar. Chromium boş klasöre iner, özeti tutarsa yerine taşınır.
- Gerçek root ile denenmedi.

### Yedinci inceleme (22 Aralık)

Son güvenlik değişiklikleri bağımsız incelendi: 3 yüksek, 4 orta, 3 düşük bulgu. Onu da önce testte yeniden üretildi, sonra kapatıldı. Kısmen kapatılmış iki bulgu (düğme adının iki okuması, tek satırlık alanda Enter) da böylece kapandı.

Açık kalanlar:
- Manifest süresi varsayılan olarak sınırsız (sahibin kararı).
- Renk geçişli, çerçevesiz düğme her zaman düğme olarak tanınmaz.
- Düğmesine bilerek yanlış ad yazan sayfa kapıyı yanıltabilir. Başlığı değişen sayfada, yüzeyi seçilemeyen ve adı tanınmayan düğme sorulmadan basılabilir.
- Süzgeçli yol anahtarlıktaki bütün sırlara erişebilir. `agy` hesap yoklaması ve girişi yalıtılmıyor.
- Evdeki bir `.py` dosyası program adı verilmeden açılırsa yalıtılmış ortamda kartsız çalışır.
- Fazla soran iki durum: onaylı gönderimden sonra yazılmış sayfa kaydı silinmez; yazılmış sayfada düz menü bağlantısına koordinatla basmak kart çıkarır.
- İncelenmeyenler: `motor/engine.py`, `install_guardian_access_monitor.py`, `packaging/PKGBUILD`, `knowledge_hub.index_folder`, `conversation_search.py`nin son bölümü.

### Sekizinci inceleme (22 Aralık)

Portal yenilemesi, devralma ve kurulum kodu bağımsız incelendi (yalnız kod okuma): 1 yüksek, 2 orta, 7 düşük bulgu. Sekizi düzeltildi. Bu düzeltmeler yeniden incelenmedi.

| Bulgu | Yapılan |
|---|---|
| **Yüksek:** "Paylaşımı durdur"dan sonra süren görev ekranı kendisi yeniden açabiliyordu | Durdurma o görev boyunca bağlar, iki motorda da. Yeni istek kaldırır |
| KDE penceresindeki "hayır" kullanıcının kararı sayılmıyordu | Sayılır; teknik arıza sayılmaz. KDE'nin kendi tepsisinden kapatmak da aynı |
| Kurulum betiği hata verse de "kuruldu" denebiliyordu | Çıkış kodu da aranır |
| Ayrı profilden kurulum ortak klasöre yazıyordu; indirme iptal edilemiyordu; iptalde alt süreç kalabiliyordu; yarım kalan hesap bağlama sonradan giriş sayfası açabiliyordu; betik çıktısı süzülmüyordu | Kapatıldı |

Gerçek KDE'de Yaver'in durdurma işleviyle denendi: görev 0,03 sn'de bitti, paylaşım 14 sn sonraki yeni isteğe kadar kapalı kaldı, sonra izin penceresi çıkmadan 0,25 sn'de açıldı. KDE penceresinde ret ve KDE tepsisinden kapatma yalnız otomatik testte denendi.

Açık bırakılan iki düşük bulgu: Codex'in sürümü yalıtımsız okunuyor; `bwrap`, `secret-tool` ve `xdg-dbus-proxy` sistemde yoksa `~/.local/bin` altındaki aynı adlı dosya kullanılır. İkisi de saldırganın önceden kullanıcının ev dizinine yazabilmesini gerektirir.

Aynı denemede çıkan ayrı bir hata: paylaşım kapalıyken verilen ekran işi V2'ye hiç ulaşmıyordu; düzeltildi.

## 6b. Genel amaçlı motor (22 Aralık, gece)

**Ortak durum belleği:** görev boyunca pencere, odak, menü, iletişim kutusu ve sayfa değişiklikleri tek yerde tutulur; modele yalnız adım gerekince gidilir. Görev dışında izleme yok.

| Yerel algılama | Ölçüm |
|---|---|
| Pencere açılışı / kapanışı | 86–214 ms / 4–100 ms |
| Programın denetim listesi | 37–41 ms |
| Tam okuma / değişmemiş ekran | ~450 ms / 18 ms |
| Ekran karesi | 120–220 ms |
| Durgun ekranda 4 saniyelik izleme | 77 ms işlemci süresi |

Hedeflenen 50–100 ms değişiklik algılamaya pencere açılışında her zaman ulaşılmıyor.

**Model beklemesi:** hazırlık, bağlantı, kabul, ilk yazı ve toplam ayrı kaydedilir. WebSocket hattı `gpt-6-luna` ilk yanıtında p50 0,45 → 0,31 sn, p90 0,87 → 0,39 sn sağladı; `gpt-6.1-terra`da 0,86 → 0,80 sn. Hat 1,36 sn'de bir kez kurulur. Yönerge 1024 tokenın altında kaldığı için önbellek devreye girmiyor.

**Uygulamalar** (görünür sohbetten, çoğu tek deneme; örnek sayı, ortalama değil):

| Görev | Süre |
|---|---|
| Dolphin klasör işi | 15,42 → 9,03 sn |
| KWrite'ta yaz, kaydet, Dolphin'de göster | 12,77 sn |
| Kate → KCalc → KWrite | 24,62 → 10,6 sn |
| KCalc hesabı | 7,37 → 3,53 sn |
| Sistem Ayarları | 5,53 sn |
| Gwenview | 11,29 sn |
| ONLYOFFICE belgesi | 12,58 sn |
| Vikipedi'den bilgi (salt okunur; yanıt ayrıca doğrulanmadı) | 8,6 sn |
| Başlığını değiştiren yerel formu doldurma | 9,86 sn ve başarısız → 3,89 sn |

LibreOffice, GIMP ve Krita kurulu olmadığı için denenmedi.

**Doğal etkileşim:** Dolphin'de araya soru 2,79 sn, geri alma 2,33 sn. KCalc tanıtımında araya giren soru 3,19 sn'de yanıtlandı; "kaldığın yerden devam et" ve "önceki bölüme dön" doğru bölümden sürdü. Müdahaleden sonra eski koordinat kullanılmaz: öğe yeni okumada aranır.

**Öğrenme açık / kapalı** (yerel forum, `gpt-6-luna`): bilinen biçimdeki istekte, hiç sorulmamış bölümde de, model çağrısı 2 → 1 ve ilk çağrının ~1.700 giriş tokenı yok. Başarı iki durumda 4/4. Süre kazancı ölçülmedi: ortalama 2,42 / 2,40 sn, son kodla tek denemede 2,93 / 2,25 sn. Bellek farkı ölçülebilir değil (264 / 266 MB). İstek metni saklanmaz, yalnız özeti tutulur; öğrenilen adım aynı yetki kapısından geçer.

**Kaynak** (tek çekirdek = %100):

| Durum | İşlemci | Bellek (PSS) |
|---|---|---|
| Boşta, Yaver ve Muhafız | %1,2–1,7 | 366–433 MB |
| Ekran görevi sürerken | %29 | ~575 MB (202 MB'ı metin okuma işçisi; boşta kapanır) |

Boşta model çağrısı yok. 3 GB RAM'li makinede ekran işi bu ölçülere göre sığar; doğal ses işçisi (662 MB) ve tarayıcıyla birlikte sıkışır, bu yüzden orada minimal kurulum veya hafif ses önerilir. Gerçek bir 3 GB makinede denenmedi. Muhafız hizmetinin 19 saatlik koşuda sistemin bildirdiği tepe belleği 1,2 GB; bu sayı dosya önbelleğini de içerebilir, nedeni ayrıştırılmadı.

**Kararlılık:** çökmeyi giderdikten sonra yeni döküm oluşmadı; `test_motor_side` altı kolda 48/48 geçti. 1200 yan soru turunda bellek 70 → 63 MB, kalan nesne ve iş parçacığı yok: sızıntı görülmedi.

**Araştırma:** HybridSpec-CUA (arxiv.org/html/2612.00870), AOI (arxiv.org/abs/2606.29472, MIT), OpenAI WebSocket kipi, UFO² (MIT), kwin-mcp, computer-use-linux, CUA-Skill (MIT), SkillHarness (arxiv.org/html/2606.20636). İz madenciliğinin genellemede zayıf kaldığını bildiren çalışma (arxiv.org/html/2606.20363) nedeniyle yalnız biçimi birebir aynı istekler genellendi. Yanıltıcı arayüz saldırıları için arxiv.org/html/2603.04364, 2603.14707v1, 2604.18860v1, 2603.00476v1.

## 6c. Günlük kullanıma hazırlık (22 Aralık, gece)

Sayılar bu bilgisayardan, çoğu tek deneme; ortalama değil. Canlı denemeler `gpt-6-luna` ile yerel forumda yapıldı.

| Değişiklik | Önce → sonra |
|---|---|
| Model hattı iyi biten görevden sonra 40 sn açık kalır | sonraki görevde bağlantı 0,4–0,5 → 0 sn |
| Büyük ekranda yazının yeri küçük görüntüde aranır, yazı tam boyda okunur | tam okuma ~120 ms kısa; 540 yapay satırda aynı doğruluk |
| Ekran görülmeden istenen resim yerine pencerenin yazıları verilir | ~4.000 → ~1.550 giriş tokenı |
| Basınca bir şey olmayan başlıklar modele söylenir | aynı istek 15,3 → 9,3 sn |
| KDE portal hizmeti yeniden başlarsa ölü oturum hemen kapanır, kayıtlı izinle bir kez yeniden açılır | 28 sn boş bekleme → gerçek hizmet görev sırasında yeniden başlatıldı: 1,5 sn, izin penceresi çıkmadan |

Art arda üç forum isteği 4,3, 2,9 ve 4,3 sn sürdü. İki bölüm gezdiren istek hâlâ 10,5 sn; küçük model yanıtı bulduktan sonra aynı yolu bir daha yürüdü.

Satırları aynı anda okumak denendi ve bırakıldı: %2–4 kazanç, 220 MB fazla bellek.

**Öğrenme:** süre kaybının nedeni zincir değil, her turun sonunda arayüzün iş parçacığında hesaplanan Öğrenme Merkezi'ydi. Artık sayfa açılınca hesaplanıyor (tur sonu 0,63 → 0,02–0,10 sn). Aynı istek öğrenmesiz 4,61 sn ve 3 model turu, öğrenmeyle 4,26 ve 3,48 sn, 2 tur. Her yolun başarısı, süresi ve tur sayısı tutulur; kazandırmayan veya ekrana uymayan yol bırakılır.

**Hafif profil:** 4,2 GB'tan az bellekte kendiliğinden, `YAVER_LIGHT=1/0` ile elle. Ekran kartı yerine yazılımla çizim, Pocket yerine kurulu Piper sesi, yazı okuyucuyu 15 sn'de bırakma.

| Durum (PSS) | Ölçüm | Hedef |
|---|---|---|
| Açılıştan sonra boşta, Muhafız dahil | ~292 MB | 250–300 |
| Görevlerden sonra boşta, Muhafız dahil | 337 MB | 250–300 |
| Ekran görevi, sessiz | ~630 MB | 450 |
| Ekran görevi, yanıt seslendirilirken | 827–919 MB (Pocket ile 1531) | 450 |

Bu tablo eski ölçümdür: takasa giden belleği saymıyor ve sağlayıcı sürecini ayırmıyordu.

**Yeniden ölçüm (22 Aralık, akşam).** Takas dahil, saniyede dört örnek, `YAVER_LIGHT=1`, ekran kartıyla çizim. Sağlayıcı süreci (`agy`, ~285 MB) ve Muhafız (~52 MB) toplamların dışındadır.

| Durum | Eş zamanlı tepe | Hedef |
|---|---|---|
| Ekran paylaşımı açık, görev yok | 458 MB | – |
| Sessiz ekran görevi | 715 MB | 450 |
| Sesli görev, büyük tanıma modeli seçiliyken | 2068 MB | 450 |
| Sesli görev, hafif profilin küçük modeliyle | 933 MB | 450 |

450 MB'a ulaşılmadı ve bu bileşenlerle ulaşılamaz: Yaver ~270–300, ekran yakalama ~100, yazı okuyucu 125–250, ses aygıtı 60–80 MB. Küçük tanıma modeli 157 MB tutuyor ama daha çok hata yapıyor ("Öndeki forumda" yerine "Andeki formda"). Ekran kartı yerine yazılımla çizim Yaver'den ~50 MB daha alır; arayüz akıcı kalsın diye yalnız grafik sürücüsü yoksa kullanılıyor. Ses modelleri hafif profilde 8 sn sonra bellekten çıkıyor. Gerçek bir 3 GB makinede denenmedi.

**Gerçek masaüstünde denenenler (22 Aralık, akşam):**
- Kaydedilmemiş iş: KWrite'ta kaydedilmemiş metin varken "KWrite uygulamasını kapat" dendi (Gemini aboneliği). Yaver kapatmadı, sordu; "Kaydet ve kapat" yanıtından sonra dosya diskte doğruydu.
- Fareyle devralma: Yaver'in göndermediği imleç hareketi görülünce 0,09 sn'de kontrol bırakıldı. Denetleyicinin ardından açtığı düzeltme turları kaldırıldı; tur 20 sn yerine ~1 sn'de bitiyor. Hareket Portal üzerinden üretildi; gerçek fareyle denenmedi.
- Sesli kontrol: sentetik konuşma → tanıma → ekranda doğru bölüm → seslendirme → yeniden dinleme. Mikrofon açılmadı, hoparlör kısıktı; model yerine sabit program vardı.

## 7. `main` için kabul koşulları

1. Aynı senaryolarda, aynı modelle eski motordan hızlı ve daha az token harcıyor.
2. Güvenlik testleri iki motorda da geçiyor; bağımsız inceleme yapılmış.
3. Gerçek KDE Wayland kabulü ve tam regresyon tamam.
