# Yaver Linux — Gereksinimler

Tarih: 2026-11-01. Durum: hedef kapsam ve kabul koşulları; Faz 1 uygulaması kısmen mevcut. Güncel uygulama/test durumu [PROGRESS.md](PROGRESS.md) içindedir.

Bu belge kapsam ve kabul koşullarının kaynağıdır. Tasarım [ARCHITECTURE.md](ARCHITECTURE.md), güvenlik sözleşmesi [SECURITY.md](SECURITY.md), aşamalar [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md), gerçekleşen işler [PROGRESS.md](PROGRESS.md) içinde tutulur. Aşağıdaki gelecek zamanlı ifadeler uygulanmış özellik anlamına gelmez.

## 1. Amaç ve hedef sistem

Türkçe iletişim kuran, sistem durumunu açıklayan, kullanıcının yetkilendirdiği işlemleri denetimli gerçekleştiren KDE masaüstü asistanı. İlk hedef CachyOS x86_64 ve KDE Wayland; diğer dağıtımlar sonraki uyumluluk çalışmasıdır.

2026-11-01 tarihli, kullanıcı tarafından onaylanan salt okunur analizin özeti:

| Alan | Doğrulanan durum | Tasarım etkisi |
|---|---|---|
| Platform | CachyOS rolling; kernel 7.3.1-1-cachyos; Plasma 6.8.2; Qt 6.12.0; Wayland | Portal uyumluluğu ve rolling sürüm testleri |
| CPU / bellek | Ryzen 5 7500F, 6C/12T; yaklaşık 15 GiB RAM; 15,2 GiB zram | Yerel model ve ses işlerine bellek sınırı |
| GPU | Navi 44; PCI adı RX 9050 / 9060 XT; amdgpu; yaklaşık 15,9 GiB VRAM; Mesa/Vulkan | Kesin ticari model veya ROCm desteği varsayılmaz; Vulkan değerlendirilir |
| Disk | Kingston NVMe 931,5 GiB; Btrfs 927,5 GiB; yaklaşık 702 GiB boş; /boot FAT32 | Kapasite anlık ölçümdür; işlem öncesi yeniden okunur |
| Snapshot | @ ve @home ayrı; Snapper, snap-pac, Btrfs Assistant, Limine entegrasyon paketleri kurulu | Snapshot kapsamı ve önyükleme kurtarması ayrı doğrulanır |
| Snapshot politikası | root için TIMELINE_CREATE=no; timeline/cleanup zamanlayıcıları mevcut | Zamanlayıcı varlığı koruma garantisi değildir |
| Yedek belirsizliği | home Snapper ayarları okunamadı; snapshot sayısı, harici yedek ve geri dönüş doğrulanmadı | “Yedek var” veya “geri alınabilir” iddiası üretilemez |
| Paketler | Pacman 7.1; Flatpak/yay/paru yok; pacman -Qm boş | Eksik entegrasyonlar devre dışı görünür, kendiliğinden kurulmaz |
| Python | 3.14.8; psutil ve pydantic var; PySide6/Shiboken6/pip/uv yok; venv dosyaları var | İzole geliştirme ortamı ve uyumluluk denemesi gerekir |
| Araçlar | Git, GCC, Clang, Make, base-devel var; CMake/Ninja yok | Derleme araçları yalnızca ihtiyaç doğarsa eklenir |
| Ses | PipeWire/Pulse ve WirePlumber çalışıyor; varsayılan C-Media USB mono mikrofon ve stereo çıkış | Kayıt kalitesi ve Türkçe motorlar henüz test edilmedi |
| Yetki/görevler | systemd 262.1, çalışan polkit/D-Bus; kullanıcı timer listesi boş | Kullanıcı servisleri ve dar kapsamlı polkit yardımcı süreci |
| İzleme | psutil, lm_sensors, btop, Plasma System Monitor, smartmontools var | SMART erişimi ve bütün sensörlerin doğruluğu garanti edilmez |
| Codex ek kontrolü | Bu planlama sırasında CLI 0.166.0 ve app-server komutu görüldü; yardımda experimental etiketi var | Sabitlenen sürümle protokol ve izolasyon doğrulanmalı |

Kişisel dizinler, kimlik bilgileri ve hesap aboneliği incelenmedi. Mevcut Codex hesabının uygunluğu veya seçilecek model erişimi test edilmiş değildir.

## 2. Resmî ChatGPT/Codex desteğinin sınırları

Doğrulama tarihi 2026-11-01; aşağıdaki bağlantılar açılıp incelendi. Ürün erişimi hesap, bölge, yönetici politikası ve sürüme bağlı olabilir. Başarılı giriş, her model ve özelliğe erişim anlamına gelmez.

### 2.1 Entegrasyon kararı

Birincil yol, yerel resmî Codex app-server ve onun yönettiği ChatGPT girişidir. API anahtarıyla çalışan bağımsız OpenAI API sağlayıcısı alternatif olacaktır. Kullanıcıdan ChatGPT parolası, tarayıcı çerezi veya başka uygulamanın token dosyası istenmez. [Resmî kimlik doğrulama](https://learn.chatgpt.com/docs/auth)

App-server; giriş, konuşma başlatma/sürdürme, akış, iptal, onay istekleri ve kullanılabilir kota bilgileri için belgelenmiş protokol sunar. Bunun Yaver'e güvenli bağlanması ayrıca geliştirilip test edilecektir. Deneysel yüzeyler ürün garantisi sayılmaz. [App-server](https://learn.chatgpt.com/docs/app-server)

Ayrı bir resmî seçenek, açık kaynak ve yerelde barındırılan uygulamalar için Sign in with ChatGPT (SIWC) plan kullanım önizlemesidir. Kimlik girişi ile planı kullanma izni farklıdır; ChatGPT sohbet geçmişini vermez. Yaver'in lisansı/yayın biçimi kararlaştırılmadığından bu yol MVP'nin önkoşulu değildir. [SIWC kapsamı](https://developers.openai.com/siwc/token-sharing-open-source)

### 2.2 Özellik matrisi

| Özellik | ChatGPT hesabı + standart Codex | SIWC plan önizlemesi | Yaver kararı |
|---|---|---|---|
| Türkçe metin sohbeti / sistem açıklaması | Erişilebilen modelle mümkün; kalite testi gerekir | Uygun Responses istekleriyle mümkün | Codex birincil, API isteğe bağlı |
| Yerel konuşma sürekliliği | App-server thread yönetimi | Yerel app-server geçmişi kullanılabilir | Yaver geçmişi ayrı sahiplenilir |
| Model araç çağrıları | Harness araçları var; güvenlik kısıtlanmalı | Function/custom araçlar koşullu | Yalnızca Yaver politika kapısından geçer |
| İnternet araştırması | Yapılandırma/hesap yeteneği doğrulanır | Web araması model/hesap politikasına bağlı | Kullanılabiliyorsa açılır; gerekirse ayrı arama sağlayıcısı/API |
| OpenAI STT, ses üretimi ve Realtime | Genel ses API erişimi bu girişten çıkarılamaz | Ses girdisi/transkripsiyon bu akışta desteklenmiyor | Planlanan OpenAI ses yolu API gerektirir; yerel alternatif sunulur |
| Codex'in deneysel ses deneyimi | Desteklenen yapılarda deneysel voice duyurulmuş | Bu özellik SIWC ses desteği anlamına gelmez | Yaver'te desteklenen, kararlı üçüncü taraf ses sözleşmesi doğrulanmadı; taahhüt edilmez |
| ChatGPT sohbetleri, kişisel hafıza ve görevler | Yaver'e otomatik aktarım varsayılmaz | Sohbetlere/hesap bağlamına erişim sağlamaz | Yerel Yaver hafızası ve systemd zamanlaması |
| Hava durumu / konum | Giriş bunları otomatik sağlamaz | Giriş bunları otomatik sağlamaz | Ayrı veri sağlayıcısı ve ayrı konum izni |
| Görsel üretimi, hosted file search/Code Interpreter | Genel API yetkisi varsayılmaz | Bu hosted araçlar desteklenmiyor | Mevcut kapsamın dışında; eklenirse uygun API gerekir |
| Maliyet / limit | Abonelik kotası; erişilebilen kullanım bilgisi | Plan kullanım limiti | API faturasıyla birleştirilmez |

SIWC sınırlamaları yalnızca ilgili önizleme yoluna aittir; standart Codex özelliklerinin tamamı için yasak listesi değildir. Önizlemede HTTP akışı ve istemcinin bağlam taşıması gibi özel gereksinimler vardır. Yerel MCP ile hosted connector desteği de farklıdır. [Önizleme sınırları](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)

Codex'in deneysel voice duyurusu, üçüncü taraf uygulamaya sınırsız ses API hakkı sağlamaz. Ürün planında bu yol araştırma maddesi olarak kalır. [Resmî değişiklik günlüğü](https://learn.chatgpt.com/docs/changelog)

### 2.3 API, ses modelleri ve ücretlendirme

API alternatifinde ayrı API projesi/kimlik bilgisi ve kullanım hesabı gerekir. “ChatGPT aboneliği tüm API çağrılarını ücretsiz yapar” denmeyecektir. Bununla birlikte resmî belgede uygun Pro/Business hesapları için ayrıca etkinleştirilebilen API kredisi avantajı bulunuyor. Kullanıcının uygunluğu bilinmiyor; krediler otomatik varsayılmaz, abonelik kotasıyla karıştırılmaz. Belgede Codex'in API anahtarlı kullanımı bu avantajın dışında belirtiliyor. [API kredileri](https://developers.openai.com/api/docs/guides/chatgpt-api-credits)

Ses fazının başlangıç adayları: kayıt transkripsiyonu için `gpt-transcribe`, canlı transkripsiyon için `gpt-live-transcribe`. Türkçe doğruluğu bu mikrofonla ölçülecek. [Transkripsiyon rehberi](https://developers.openai.com/api/docs/guides/transcription)

Ses üretiminde resmî rehber, eski TTS modellerinden Realtime `gpt-realtime-2.1-mini` yoluna geçiş öneriyor; yalnızca model adını eski speech uç noktasında değiştirmek geçerli değil. Model ve uç nokta seçimi Faz 5 başında yeniden doğrulanacak; uygulama kaldırılacak modellere sabitlenmeyecek. [Ses üretimi](https://developers.openai.com/api/docs/guides/text-to-speech), [kaldırılma takvimi](https://developers.openai.com/api/docs/deprecations)

### 2.4 Doğrulanmayanlar

Bu çalışma sırasında giriş, model çağrısı, ücretli istek, ses kaydı, token okuma veya canlı hesap testi yapılmadı. Dokümantasyon desteği ile bu bilgisayarda çalışan entegrasyon farklıdır. SIWC kayıt koşulları, deneysel voice, model erişimi ve Codex araçlarının tam kapatılabilirliği ilgili fazın geçiş testidir.

## 3. İzlenebilir işlev gereksinimleri

Faz numaraları IMPLEMENTATION_PLAN.md ile ortaktır. “MVP” Faz 1'in çıktısıdır.

| Kimlik | Özellik ve kapsam | Faz | Kabul koşulu |
|---|---|---|---|
| FR-01 | Modern koyu PySide6/Qt Quick arayüz, uyarlanabilir paneller | 1 | Wayland, HiDPI, klavye gezinme, okunur hata/boş durumlar |
| FR-02 | Ortada animasyonlu Yaver küresi, Türkçe sohbet | 1, 5 | MVP'de durum animasyonu; ses fazında gerçek seviye tepkisi; mikrofon kapalıyken dinliyor izlenimi verilmez |
| FR-03 | ChatGPT ile Codex; alternatif OpenAI API | 1 | Akış, iptal, bağlantı/limit hatası; sağlayıcı değişimi açık onaylı; sahte cevap yok |
| FR-04 | Öneri ve Root modları | 1–3 | 11 Kasım 2026 kararı: Temel kaldırıldı; eski Temel tercihleri izinleri genişletmeden Öneri’ye aktarılır. Root mevcut işlem onayı ve polkit sınırlarını korur; seçim sürekli root yetkisi değildir |
| FR-05 | Güvenli terminal işlemleri ve polkit | 1–3 | Şemalı eylem, sabit argüman derleme, risk/geri alma kartı; kritik işlemde ayrı onay |
| FR-06 | Pacman, Flatpak, AUR yönetimi | 2–3 | Kaynak/kapsam/sürüm gösterimi; bağımlılık önizlemesi; AUR içerik incelemesi; eksik araç otomatik kurulmaz |
| FR-07 | Snapper/Btrfs, bağımsız yedekleme ve kurtarma | 4 | Snapshot ile harici yedek ayrı etiketli; /home ve /boot kapsamı görünür; test geri yüklemesi |
| FR-08 | CPU/GPU/RAM/disk/sıcaklık/fan izleme | 1 | Birim, kaynak, zaman damgası; erişilemeyen değer “bilinmiyor”; MVP fanı yalnızca okur |
| FR-09 | Sistem hatalarını analiz ve çözüm önerisi | 2, 3 | Seçili logların maskelenmiş özeti; kanıt/hipotez ayrımı; otomatik düzeltme yok |
| FR-10 | Türkçe ses, OpenAI ve yerel alternatif | 5 | Bas-konuş, açık mikrofon göstergesi, kesme/susturma, çevrimdışı yerel test; buluta aktarım izni |
| FR-11 | İnternet araştırması, hava durumu, izinli konum | 6 | Kaynak/tarih, manuel şehir, süreli konum izni ve iptal; konum olmadan sohbet çalışır |
| FR-12 | Görev hafızası, zamanlama, otomasyon | 7 | Düzenlenebilir/silinebilir hafıza; zaman dilimi, çakışma ve yeniden başlatma davranışı; gözetimsiz kritik işlem yok |
| FR-13 | API harcaması, geçmiş, bildirimler | 1, 7 | MVP'de temel kayıt/kota ve API maliyet tahmini; sonrasında bütçe ve raporlama; bilinmeyen tutar sıfır gösterilmez |
| FR-14 | Kolay kurulum, KDE menüsü, jarvis komutu | 1, 8 | MVP geliştirici giriş noktası; Faz 8 temiz kurulum/kaldırma, menü, komut, isteğe bağlı otomatik başlatma |

Fan hızı değiştirme, disk biçimlendirme/bölümleme, keyfi root kabuğu, uzaktan yönetim portu ve ChatGPT web arayüzünü otomatik kullanma planlanan ilk ürün kapsamının dışındadır.

## 4. İşlevsel olmayan gereksinimler

- NFR-01: GUI, AI/ses süreçleri ve zamanlayıcı normal kullanıcıyla çalışır. Root başlatılan GUI açıklama vererek kapanır; yalnızca ayrı yardımcı sınırlı yetki alabilir.
- NFR-02: Model çıktısı veri kabul edilir. Güvenlik, prompt talimatına veya yalnızca onay penceresine dayanmaz; SECURITY.md kuralları yürütücüde uygulanır.
- NFR-03: Ağ kesilince izleme ve yerel ekranlar çalışır. Çevrimdışıyken bulut cevabı üretilmiş gibi gösterilmez; yerel model yoksa açıkça belirtilir.
- NFR-04: UI iş parçacığında ağ, disk taraması veya uzun işlem yok. Başlangıç hedefi yerel arayüz için 3 saniye, telemetri örneklemesi 1–2 saniye; ölçülerek doğrulanacak hedeflerdir.
- NFR-05: Küre görünürken hedef 30 FPS; pencere gizlenince animasyon durur/yavaşlar. Azaltılmış hareket seçeneği bulunur. Yük altında UI tepkisi test edilir.
- NFR-06: Günlük/veritabanı boyutları sınırlı; kişisel sohbet kalıcılığı açık seçimli. Gizli bilgiler kaynak, SQLite, log veya modele aktarılmaz.
- NFR-07: Python/Qt bağımlılıkları izole ve kilitli; sistem Python'u pip ile değiştirilmez. PySide6 wheel Qt kitaplıkları ile sistem Qt eklentileri bilinçsiz karıştırılmaz.
- NFR-08: Kurulum ve güncelleme imzalı/güvenilir kaynak, sürüm kaydı, bağımlılık bildirimi ve geri dönüş yönergesi içerir. Lisanslar dağıtımdan önce incelenir.
- NFR-09: Türkçe tarih/sayı ve Europe/Istanbul varsayılanı; saat dilimi değiştirilebilir. Güvenlik durumu yalnızca renkle anlatılmaz.
- NFR-10: Telemetri testleri ölçüm doğruluğunu, yürütücü testleri reddetmeyi, entegrasyon testleri gerçek protokolü sınar; yalnızca mock ile MVP tamamlandı denmez.

## 5. MVP sınırı ve yayın kapısı

MVP: FR-01/02/03/08, FR-04/05 güvenlik temeli ve FR-13 temel görünürlük. Gerçek bir yetkili hesapla metin sohbeti ve gerçek sensör okuması doğrulanmalı. Root yardımcı, paket değişiklikleri, rollback, ses kaydı, konum erişimi ve zamanlanmış otomasyon MVP'ye dahil değildir.

Geliştirmeden önce gereken kullanıcı kararı bu belgelerin onayıdır. Lisans/yayın modeli, harici yedek hedefi, ses tercihi ve isteğe bağlı ücretli sağlayıcılar kendi fazlarında somut seçeneklerle kararlaştırılır; bu belge bu işlemlere peşin izin vermez.

## 2026-11-03 — Kullanıcı tarafından yetkilendirilen ses/araştırma kapsamı

Bu görev önceki fazların kullanıcı izinlerini genişleten yeni talimattır; root/paket/boot/disk yazma yetkisi içermez. Pocket Turkish Python 3.12 süreci, male_1/nötr ve Piper yedeği varsayılan gereksinimdir. Main Python 3.14 korunur, büyük indirme yoktur. STT teknik ipuçları doğruluk kanıtı değildir: mevcut base kalır, Turbo/Large/Türkçe fine-tune adayları insan verisiyle karşılaştırılmadan daha iyi kabul edilmez. OpenAI transkripsiyon her kayıt için açık maliyet/veri onayı gerektirir; Otomatik bu kapıyı aşamaz.

Brave birincil arama sağlayıcısı; anahtar varlığı/Secret Service yoksa gerçek istek yoktur. Ücretsiz kredi limiti sağlayıcı panelindedir; Yaver ödeme/kredi yüklemesi yapmaz. Yalnız kayıtlı SearXNG JSON yedeği kullanılabilir; boş adres başarı sayılmaz. Kaynak sayfaları/görseller güvenilmeyen veridir; kaynakların tarihi ve canlı sayıların işlem/ref zamanı ayrılır. Görsel kartı görüntünün analiz edildiği anlamına gelmez. Kaynaklar kullanıcı isteyince açılır. Sesli yanıt kısa, metin ayrıntıları korunur.

Kabul kanıtı dört ayrı sınıftır: otomatik regresyon, gerçek yerel model, gerçek ücretsiz ağ, gerçek insan mikrofonu/anahtarlı API. İlk üçünün geçmesi sonuncuyu doğrulanmış yapmaz. Bu ayrım gece raporunda korunur.

## 2026-11-04/05 — Günlük kullanım taleplerinin devamı

Yeni faz açılmadı. Kullanıcının son talimatı eski uygulama başlatma izin kartını kaldırır: Temel modu ve açık uygulama/oyun isteği, doğrulanmış düşük riskli başlatıcı için yeterlidir. Öneri uygulama, oyun ve paket değişikliği yapmaz; mevcut güvenli R0 okuma davranışı korunur. Root kritik paket değişikliklerinde ayrıca hedef yazma onayı ister.

Steam keşfi native/Flatpak kökleri, dış disk kütüphaneleri, ad/AppID, belirsizlik seçimi ve hazır kurulum denetimini kapsar. Kayıt bulunması, Steam'e başlatma isteği ve çalışan oyun kanıtı ayrı sonuçlardır. Gerçek oyun testi ayrıca kullanıcı onayına bağlıdır.

Sistem teşhisinin varsayılanı kısa, anlık ve Türkçedir; PID/yük/günlük ayrıntıları açılır raporda veya Detaylı analiz isteğinde kalır. Karşılaştırmalı ölçüm üç ayrı örnek alır. Konum yalnız açık Kaydet isteğiyle kalıcıdır ve uygulama izninden bağımsızdır. Hafıza notları geçmişten ayrıdır; kısa teknik terimler ve Türkçe karakterlerle aranabilir. Ses önizlemesi yerel üretim/çıkış hattını kullanır; motorun desteklemediği hız/perde kontrolü etkin gösterilmez.

Paket yönetimi kaynak/bağımlılık/sürüm listesi, kilit altında yeniden doğrulama, değişen listede yeniden onay, Snapper koruma adımı ve başarısız yedekte ayrı istisna onayı gerektirir. Parola yalnız sistem yetkilendirmesindedir. Gerçek ana sistem paket değişikliği kabul testi yapılmaz; sentetik geçici kök ve simülasyonlar kullanılır.

## 2026-11-08 — Hafıza ve seçili model doğrulaması

Mevcut günlük kullanım çalışması devam eder; yeni faz açılmaz. Hafıza açıkken uygun, düşük riskli kalıcı kişisel bilgiler yerel kurallarla otomatik kaydedilir ve kayıt bildirilir. Açık hatırla komutu, gerçek notların listelenmesi/düzenlenmesi/silinmesi ve yeniden açılışta kalıcılık korunur; selamlaşma, geçici bilgi, anahtar/parola ve hassas içerik otomatik not olmaz. Hakkımda ne biliyorsun yanıtı yalnız kayıtlı notlardan üretilir. Model seçimi ile gönderilen model, sağlayıcının bildirdiği yapılandırma/yönlendirme ve doğrulanamayan kesin yanıt modeli ayrı gösterilir. Brave araştırma sağlayıcısı ile sohbet modeli karıştırılmaz.

## 2026-11-08 — Gerçek hafıza kabul ölçütü

“Teknolojiyle ilgileniyorum ve CachyOS KDE Plasma kullanıyorum.” üç anlaşılır ayrı not oluşturmalı. “Benim hakkımda neler hatırlıyorsun?” yalnız gerçek kayıtlara cevap vermeli. “Bundan sonra Linux komutlarını fish kabuğuna uygun ver. Bunu hatırla.” tercihi tam saklamalı; Bunu sözcüğü bilgiye eklenmemeli. Zorunlu üç mesaj gerçek KDE Wayland sohbet ekranından, geçici verilerle gönderilmeli; kapanan uygulama sürecinden farklı yeni süreçte kayıtlar korunmalı ve gerçek arayüzden düzenleme/silme doğrulanmalı. Tek bilgi tek kayıt, türüne göre güncelleme ve belirsizlikte soru esastır.

## 2026-12-02 — Kalıcı Çekirdek Gereksinim: Otonom Kanıta Dayalı Sorun Çözme (FR-15)

Yaver Linux'un tüm sohbet sağlayıcıları (Codex, Antigravity ACP ve OpenAI API) için **otonom, kanıta dayalı sorun çözme** kalıcı çekirdek gereksinimdir:

- **Kanıt Koruyan Çıktı Yönetimi:** Uzun tanılama çıktıları (günlük, coredump, yapılandırma, dosya okuma) üst sınırı aştığında tüm veri çöpe atılmaz; hata, uyarı, baş/son bağlamı ve atlanan kanıta daraltılmış erişim bilgisi korunur.
- **Hipotez, Plan Revizyonu ve Alternatif Kurtarma:** Bilinmeyen veya çok adımlı sorunlarda önce salt okunur canlı kanıt toplanır, çalışma planı ve hipotezler izlenir, aynı başarısız çağrı körü körüne yinelenmez; başarısızlık sonrası güvenli alternatif strateji denenir.
- **Güvenli Paralel Okuma:** Bağımsız ve iş parçacığı-güvenli salt okunur (`read_only=True`) araçlar en fazla 4 eşzamanlı çağrıyla paralel yürütülebilir; durum değiştiren işlemler her zaman seri, onay kapılı ve güvenlik sınırları içinde kalır.
- **Görev Düzeyinde Bağımsız Tamamlanma Doğrulaması:** Modelin "tamamlandı" iddiasına kör güvenilmez; çözümlenmemiş başarısız adımlar, bekleyen/engelli plan öğeleri veya doğrulanmamış değişiklikler açıkça raporlanır, sahte başarı veya erken tamamlama engellenir.
- **Genel İlke (Sabit Kodlama Yasağı):** Sorun çözme dar senaryo/anahtar-kelime reçeteleriyle değil, genel kanıt toplama, kök neden analizi, minimal değişiklik ve bağımsız doğrulama ilkeleriyle sağlanır.

## 2026-12-02 — Kalıcı Kabul Kuralı: Gerçek KDE Wayland Son Kullanıcı Kabul Testi (NFR-11)

Otomatik birim veya entegrasyon testlerinin geçmesi hiçbir zaman tek başına bir özelliğin tamamlandığını kanıtlamaz:

- **Gerçek Uygulama ve Görünür Arayüz Zorunluluğu:** Her özellik ve hata düzeltmesi KDE Plasma Wayland üzerinde gerçek Yaver uygulaması başlatılarak görünür QML arayüzü üzerinden normal son kullanıcı gibi doğal Türkçe, daha önce görülmemiş ve çok turlu isteklerle doğrulanır; yalnızca doğrudan `Controller` çağrıları veya yalıtılmış fonksiyonlar yeterli sayılmaz.
- **Çok Boyutlu Bağımsız Gözlem:** Ekran görüntüleri, ekranda çizilen yanıtlar, ilerleme/onay kartları, yetkilendirme akışları, yanıt süreleri, anlamsal kalite, bağlam sürekliliği, araç seçimi, olgusal doğruluk ve gerçek sistem/veritabanı sonuçları bağımsız doğrulanır.
- **Otonom Keşif ve Tekrar:** Gerçek arayüzde tespit edilen kusurlar kök nedeninden düzeltilip gerçek GUI kabulü geçene dek tekrarlanır; test ifadeleri sabit kodlanmaz ve iddialar zayıflatılmaz.
- **Sağlayıcı/Profil Güvenliği ve Dürüst Engel Raporu:** Etkilenen sağlayıcı yolları ve güvenli biçimde yetkilendirildiğinde sahip profili davranışı kimlik bilgisi çıkarılmadan, kişisel veri değiştirilmeden ve OS yetkilendirmesi atlatılmadan doğrulanır. Fiziksel veya etkileşimli OS yetkilendirmesi gerektiren adımlar başarı gibi raporlanmaz; kesin engel bildirilir.
- **Regresyon Sırası:** Geliştirme sırasında odaklı regresyonlar çalıştırılır; tam regresyon paketi gerçek KDE Wayland kabulü tamamlandıktan sonra koşulur.
