# Yaver Linux — Mimari

Tarih: 2026-11-01. Durum: hedef mimari; Faz 1 modüllerinin bir bölümü mevcut. Gerçek uygulama ve test durumu [PROGRESS.md](PROGRESS.md) içindedir; bu belgedeki bütün bileşenler uygulanmış değildir.

Son 2026-11-09 kullanıcı kararı ekranı soru beklemeden, değiştikçe otomatik
analiz etmektir; önceki yalnız soru başına gönderim açıklamalarının yerini alır.
ScreenWatch, izinli oturumda yaklaşık 2 saniyede bir mevcut asenkron RAM kare
yolunu kullanır. Küçük RGB imzasıyla değişiklik belirlenir; ilk kare ve anlamlı
değişiklikler mevcut tek Codex bağlantısından en sık 15 saniyede bir gönderilir.
Paralel model oturumu, ayrı ücretli sağlayıcı veya kalıcı görüntü deposu yoktur.
Arka plan yanıtları sohbet/TTS/geçmişe girmez; kısa gözlem yalnız RAM'de ve
son yerel kareyle uyumlu, en fazla 5 saniye önce doğrulanmışken kullanılır.
Kullanıcı sorusu arka planı iptal edip öncelikli çalışır; bu sırada bir soru
RAM'de bekletilir ve yinelenmeden gönderilir. Stop/kilit/hesap/mod/izin kaybı
takibi ve gözlemi temizler. Üç ardışık otomatik hata sonrası yeni paylaşım
başlatılana kadar otomatik denemeler durur; hatalarda gönderim arası uzar.

Kapsam ve resmî sağlayıcı desteği [REQUIREMENTS.md](REQUIREMENTS.md), bağlayıcı güvenlik kuralları [SECURITY.md](SECURITY.md) içindedir. Teknik seçimler mevcut CachyOS/KDE/Wayland sistemine göre yapılmıştır.

2026-11-09 doğal ekran dili düzeltmesi: yazılı sohbet ve son STT metni aynı
Controller.sendMessage yolunda actions.screen_language.vision_intent ile
çözümlenir (portal modülü uyumlu dışa aktarımı korur). Yerel dil katmanı
normalizasyon, cümle ayrımı, görünür referans + inceleme/gözlem isteği ve etkin
paylaşım bağlamını birleştirir; alıntı/olumsuzluk/çeviri ve normal sohbeti
ayırır. Sınıflandırma izin vermez veya görüntü almaz; mevcut portal, mod,
model ve güncel kare denetimleri sonradan aynen uygulanır. Ek model/API çağrısı
yoktur. Kullanıcının bu görevdeki Aşama 1 manuel onayı gelmeden internet
araştırması veya sol alt panel değişikliklerine geçilmez.

## 1. Mimari kararlar

| Karar | Seçim | Gerekçe / sınır |
|---|---|---|
| Masaüstü | Python + PySide6, Qt Quick/QML | Koyu arayüz ve akıcı küre; tarayıcı tabanlı uygulama yükü gerekmez |
| Çekirdek | Tek uygulama içinde modüler servisler; pahalı/güvenilmeyen işler ayrı süreçte | Mikroservis dağıtımı olmadan anlaşılır sınırlar |
| AI | Birincil Codex app-server; alternatif bağımsız OpenAI API; sonraki faz yerel model | Abonelik, API ve yerel kullanım ayrılır |
| Sistem erişimi | D-Bus ve türlenmiş adaptörler; gerektiğinde sabit program/argümanlar | Modelin serbest kabuğa erişmesini önler |
| Yetki | Kullanıcı GUI + ayrı sistem D-Bus/polkit yardımcısı | Root modu ana sürecin UID'sini değiştirmez |
| Veri | SQLite; şema geçişleri; OS gizli bilgi deposu ayrı | Görev/geçmiş erişilebilir; anahtarlar veritabanına girmez |
| Zamanlama | Kullanıcı systemd servis/timer birimleri | Yeniden başlatma, günlük ve görev durumu işletim sistemiyle bütünleşir |
| Paketleme | İlk dağıtım yerel Arch/CachyOS paketi | Sistem araçları ve polkit için doğal kurulum; Flatpak dağıtımı daha sonra değerlendirilebilir |

QML küresi prosedürel geometri/efektlerle çizilecek; bu plan için görsel dosya üretilmez. Grafik efektleri desteklenmezse basit 2B animasyon kullanılacak.

## 2. Bileşenler ve güven sınırları

```mermaid
flowchart TD
    U[Kullanıcı] --> UI[PySide6 / QML arayüz]
    UI --> C[Uygulama denetleyicisi]
    C --> T[Salt okunur telemetri]
    C --> P[AI sağlayıcı adaptörü]
    P --> X[İzole Codex / API / yerel model süreci]
    X --> D[Güvenilmeyen cevap veya eylem önerisi]
    D --> UI
    D --> G[Şema ve politika denetimi]
    G --> A[Risk ve kapsam onayı]
    A --> E[Denetimli işlem yürütücü]
    E --> N[Kullanıcı kapsamındaki adaptörler]
    E --> H[Sistem D-Bus / polkit yardımcısı]
    H --> OS[Sınırlı sistem işlemleri]
    C --> DB[Yerel SQLite ve olay günlüğü]
    E --> DB
    S[systemd kullanıcı zamanlayıcısı] --> G
```

Modelin yardımcıya, systemd yönetimine, kişisel dosyalara veya kabuğa doğrudan yolu yoktur. Diyagramdaki onay, bir uygulama kararıdır; polkit kimlik doğrulaması ayrıca gereklidir. Sadece Öneri modunda etkili işlem yürütücüsüne geçiş kapanır; rutin arayüz telemetrisi çalışmaya devam eder.

## 3. Planlanan modül sorumlulukları

| Mantıksal modül | Sorumluluk |
|---|---|
| ui | Ana pencere, küre, sohbet, sistem kartları, işlem onayı, erişilebilirlik |
| application | Kullanım senaryoları, iptal, mod geçişi, sağlayıcı seçimi |
| domain | ActionProposal, ActionPlan, Approval, ExecutionResult, MetricSample gibi türler |
| policy | Eylem kataloğu, risk, kapsam, izin, bütçe ve otomasyon denetimleri |
| providers | Codex, API ve yerel model adaptörleri; ağ/protokol hata eşlemesi |
| execution | Onaylanmış planı çalıştırma, kilitler, süre/çıktı sınırları, son durum doğrulama |
| adapters | Telemetri, paketler, Snapper, harici yedek, loglar, bildirim, konum/hava durumu |
| audio | Aygıt seçimi, bas-konuş, STT, ses üretimi, kesme ve bellek tamponları |
| persistence | SQLite, veri geçişleri, saklama politikası, dışa aktarma/silme |
| scheduling | Türlenmiş görevler, systemd kullanıcı birimleri, atlanan/çakışan çalışmalar |
| privileged_helper | Ayrı paketlenen, root sahipli dosyalardan çalışan sınırlı D-Bus hizmeti |

UI komut üretmez; domain katmanı Qt'ye bağımlı olmaz. Model yanıtındaki metin çalıştırılabilir kod olarak ele alınmaz. Uzun sistem işleri worker süreçlerinde, UI güncellemeleri Qt sinyal/slot mekanizmasıyla iletilir. QProcess/worker yaşam döngüsü tek yöneticiye bağlıdır; yarım kalan süreçler izlenir.

## 4. Arayüz ve durum modeli

Ana ekranda merkezde küre, yanında/altında Türkçe sohbet; yan panelde CPU/GPU/RAM/disk/sıcaklık. Üst alanda mod ve sağlayıcı, alt alanda bağlantı/işlem durumu. Ayrıntılar paketler, kurtarma, görevler ve geçmiş sayfalarında açılır.

Küre durumları: boşta, bağlanıyor, düşünüyor, yanıtlıyor, onay bekliyor, hata; ses fazında dinliyor ve konuşuyor eklenir. Durum adı metinle de görünür. MVP'de animasyon konuşma durumunu temsil eder; gerçek mikrofon ölçümü değildir. Dinleme ancak mikrofon gerçekten açıldığında gösterilir. Animasyon durdurma ve azaltılmış hareket ayarı bulunur.

Sohbet Markdown'ı temizlenir; uzak resim/HTML otomatik yüklenmez. Bir kod bloğu görüntülenmesi onu yürütme yetkisi vermez. İşlem kartında hedef, değişiklik özeti, risk, veri paylaşımı, maliyet ve geri alma sınırı gösterilir.

## 5. Codex ve API entegrasyonu

Resmî destek/istisna matrisi REQUIREMENTS.md bölüm 2'dedir. Buradaki ayrıntılar Yaver tasarım kararıdır; mevcut çalışan entegrasyon iddiası değildir.

### 5.1 Birincil Codex yolu

Yaver, sürümü kontrol edilen resmî Codex sürecini stdio üzerinden yönetir. Bağlantı başlatılır, uygulama kimliğiyle initialize yapılır; giriş ve thread yaşam döngüsü protokol üzerinden yürütülür. Akış parçaları UI'ya aktarılır; başarısız/kesilmiş tur başarı sayılmaz. Yerel şema sürümüyle sözleşme testi zorunludur. [App-server protokolü](https://learn.chatgpt.com/docs/app-server)

Yaver'e özel durum/çalışma alanı kullanılacak; mevcut kullanıcı Codex yapılandırması, eklentileri, skills veya otomasyonları körlemesine miras alınmayacak. Var olan oturum dosyaları kopyalanmayacak. Giriş, iptal ve çıkış resmî akışla yapılacak; oturum yenilemesini bu yolda Codex yönetecek. [Kimlik doğrulama](https://learn.chatgpt.com/docs/auth)

Model listesi UI seçim kaynağıdır; erişim garantisi değildir. Yetki/limit hataları ilgili sağlayıcı içinde açıklanır. API'ye veya başka ücretli modele sessiz geçiş yapılmaz.

### 5.2 Araçların denetimi: ilk fazın zorunlu araştırması

Codex bir ajan çalışma ortamıdır ve kendi komut/dosya/MCP araçları olabilir. Bu nedenle yalnızca “komut çalıştırma” prompt'u veya salt okunur sandbox yeterli güvenlik sayılmaz: salt okunur erişim de sır sızdırabilir.

Faz 1'de sürüme bağlı yetenek araştırması yapılacak: yerleşik komut, dosya değiştirme, alt ajan, kullanıcı eklentisi ve dış MCP yolları devre dışı bırakılacak; model yalnızca Yaver'in hazırladığı bağlamı alacak. Gerekli araçlar sonraki fazda sınırlı uygulama araçları olarak sunulacak. Deneysel dynamic tool alanlarına bağımlılık varsa açıkça sürüm kapısına bağlanacak. [Araç protokolü](https://learn.chatgpt.com/docs/app-server)

OS izolasyonu kişisel ev dizinini, kullanıcı bus'ını, cihazları ve root yardımcıya erişimi kapatmalı; yalnızca çalışması için gereken kitaplıklar, Yaver'e özel durum alanı ve izinli ağ yolu açılmalı. Kimlik doğrulama gereksinimleri model araçlarına sır okuma hakkı vermez. İzolasyon mekanizması Faz 1 denemesinde seçilip olumsuz testlerle doğrulanacak. Aracı kapatma veya erişim sınırları doğrulanamazsa Codex adaptörü etkinleştirilmez; ücretli API ancak kullanıcının açık seçimiyle kullanılabilir. Codex kabul testi geçmeden “Codex MVP tamamlandı” denmez.

### 5.3 İkincil SIWC yolu

İleride ürünün yayın koşulları uygunsa, Yaver'in kendi OAuth kaydı ve plan kullanım izniyle resmî SIWC app-server yolu ayrıca uygulanabilir. Bu, standart Codex oturumunun token'ını çıkarıp yeniden kullanmak değildir. Önizlemedeki token yenileme ve app-server yeniden başlatma sorumluluğu bu yolda uygulamadadır. [SIWC app-server](https://developers.openai.com/siwc/token-sharing-open-source/codex-app-server)

### 5.4 API ve yerel model

API sağlayıcısı metin için resmî Responses arayüzüne bağlanır; ses ayrı adaptördür. Anahtar yalnızca sağlayıcı sürecinin ihtiyaç duyduğu süre boyunca erişilebilir. Masaüstü uygulaması kullanıcının kendi anahtarını kullanır; dağıtılan geliştirici anahtarı bulunmaz. Harici servis olarak sunulursa sırlar istemciye gömülmez, ayrı sunucu güven modeli gerekir.

Yerel model ayrı, yalnızca yerel IPC üzerinden erişilen süreç olacaktır. Mevcut AMD/Vulkan için llama.cpp değerlendirme adayıdır; seçilecek modelin lisansı, Türkçe başarımı, bellek ve gecikmesi ölçülmeden varsayılan yapılmaz. CPU yedeği değerlendirilir; GPU hızlandırması garanti edilmez. [llama.cpp](https://github.com/ggml-org/llama.cpp)

## 6. İşlem ve yetki hattı

Model yalnızca eylem kimliği, türlenmiş parametreler ve açıklama içeren ActionProposal üretir. Risk ve gereken yetkiyi model belirleyemez. Politika motoru katalogdan ActionPlan oluşturur: kapsam, hedef/sürüm, önkoşullar, etki, risk, plan özeti karması, son geçerlilik zamanı ve geri dönüş bilgisi.

Akış: öneri → doğrulama → önizleme → gerekiyorsa onay → gerekiyorsa polkit → önkoşulları yeniden kontrol → çalıştırma → sonucu okuma → kayıt. Değişen hedef/parametre onayı geçersiz kılar. Hata, red, iptal, kısmi başarı ve sonucun bilinmemesi ayrı durumlardır.

Yürütücü keyfi terminal değildir. Program yolu sabittir, argümanlar ayrı aktarılır; kabuk genişletmesi, eval, modelden gelen script ve serbest D-Bus metodu yoktur. Terminal paneli, güvenli işlemlerin maskelenmiş çıktısını ve kullanıcıya yönelik açıklamayı gösterir.

Yetkili yardımcı yalnızca onaylı katalog işlemlerini kabul eder; polkit her talebin çağıran kimliğini değerlendirir. Kullanıcıdan gönderilen “risk düşük” veya “onaylandı” alanlarına güvenmez. Ayrıntılı onay ve yerel kötü amaçlı yazılım sınırları SECURITY.md içindedir.

## 7. Sistem adaptörleri

| Alan | Okuma / işlem stratejisi | Risk ve geri dönüş |
|---|---|---|
| İzleme | psutil, /proc, izinli /sys hwmon/DRM; gerektiğinde sensors çıktısı | Sensör kimliği, birim ve tazelik; bilinmeyenler sıfır yapılmaz |
| GPU/fan | Mevcut amdgpu VRAM/yük ve hwmon değerleri | Fan kontrolü yok; tek ölçümden arıza kararı verilmez |
| Disk | Kapasite ve Btrfs kapsamı; SMART sonradan izinli erişim | Sürücü seri numarası varsayılan toplanmaz |
| Paketler | Pacman/Flatpak/AUR ayrı adaptör; kullanıcı/sistem kapsamı ayrı | Tek işlem kilidi; paket kaynağı, hook ve script etkileri gösterilir |
| Snapper | Yapılandırma/snapshot metaverisi; yetkili yazma işlemleri yardımcıda | Başarı ve kapsam doğrulanmadan koruma etiketi yok |
| Harici yedek | Kullanıcının seçtiği ayrı hedefe doğrulanan yedek motoru | Ayrı fiziksel hedef/uzak depo; şifreleme ve geri yükleme tatbikatı |
| Tanılama | Seçili birim/zaman aralığı logları ve servis durumları | Ham log dışarı gönderilmez; kanıt, hipotez ve öneri ayrılır |
| Web/hava | Yeteneğe göre araştırma adaptörü ve ayrı hava veri sağlayıcısı | Kaynak/tarih; konum rızası; dış içerik talimat değil veridir |

Wayland kısayol/konum/ekran gibi masaüstü ihtiyaçlarında mevcut portal ve KDE desteği yetenek kontrolüyle kullanılır; eksiklikte izin aşılmaz. [XDG Desktop Portal](https://flatpak.github.io/xdg-desktop-portal/docs/)

## 8. Ses, hafıza ve otomasyon

Ses yolu: açık mikrofon izni → sınırlı RAM tamponu → yerel veya API STT → normal sohbet/politika hattı → yerel ya da API ses üretimi → PipeWire çıkışı. Sesli bir “evet” kritik işlemin tek onayı olamaz. Gerçek zamanlı ses motorunun araç çağrıları da aynı politika motoruna bağlanır. Yerel STT için whisper.cpp, yerel TTS için Türkçe modeli bulunan Piper uyumlu motor değerlendirilecek; sürüm/lisans/kalite seçimi Faz 5 işidir.

Görev hafızası; kullanıcının kaydettiği hedefler, tercihler ve tamamlanma durumudur. Kaynak, tarih ve düzenleme/silme bilgisi tutulur; eski hafıza yeni işlem yetkisi sayılmaz. Kalıcı sohbet tercihi, görev hafızası ve işlem denetim kaydı ayrı ayarlardır.

Zamanlanmış görevler kabuk metni değil kayıtlı eylem ve parametrelerdir. Otomasyon ilk sürümünde yalnızca önceden yetkilendirilmiş düşük riskli kullanıcı işleri çalışır. Root ve kritik işlemler kullanıcı bekleyen taslağa dönüşür. Zaman dilimi, kaçırılan tetikleme, uyku/kapalı makine, oturum yokluğu ve yinelenen çalışma politikası görev kaydında bulunur.

## 9. Veri ve maliyet

Planlanan depolar: XDG config altında ayarlar, XDG data altında SQLite, XDG state altında sınırlı olay kayıtları, XDG cache altında silinebilir önbellek. Bunlar bu aşamada oluşturulmaz. Gizli bilgiler KWallet/Secret Service uyumlu depoda; erişim yoksa kalıcı kaydetme kapalı ve oturumluk kullanım seçeneği.

SQLite kavramları: conversations/messages (isteğe bağlı), tasks, schedules, action_plans, approvals, executions, permission_grants, usage_events, schema_version. API anahtarı/OAuth token'ı veya tam ham ses içermez. Yerel dosya izinleri şifreleme yerine geçmez; cihaz/hesap ele geçirilmesine karşı mutlak koruma iddia edilmez.

“Sohbeti kaydetme” tercihi yalnızca SQLite'a uygulanmaz: Codex thread/rollout dosyaları, sağlayıcı önbelleği ve hata kayıtları da kapsam içindedir. Geçici konuşma desteği ve kapanış temizliği Faz 1'de doğrulanır. Sağlayıcıda yerel kalıcılık kapatılamıyorsa kullanıcıya kaydetmeme garantisi verilmez; tercih karşılanana kadar o yol etkinleştirilmez. Bulut sağlayıcısının saklama politikası ayrıca açıklanır.

Abonelik kota görünümü, Yaver API kullanım tahmini ve sağlayıcı fatura bilgisi ayrı gösterilir. Fiyat kataloğu tarihli/sürümlüdür; metin, cache, ses ve araç maliyetleri ayrı sayılır. Bilinmeyen fiyat “hesaplanamadı”dır. Yerel bütçe yalnızca Yaver'in başlattığı istekleri sınırlar; diğer istemcileri veya sağlayıcının sonradan raporladığı maliyeti kontrol etmez.

## 10. Dağıtım ve geri dönüş

Faz 1'de geliştirici ortamında çalıştırma giriş noktası; Faz 8'de jarvis komutu, KDE .desktop kaydı, ikon ve isteğe bağlı kullanıcı servisi. GUI root başlatılmaz. Yardımcı, kullanıcı tarafından değiştirilemeyen kod/bağımlılık yollarına kurulur; kullanıcının venv'inden root Python modülü yüklenmez.

Kaldırma; uygulama, yardımcı/polkit, timer, menü kaydı ve kullanıcı verisini ayrı ele alır. Kullanıcı verisini silme ayrıca seçilir. Şema geçişinden önce uygulama veri yedeği alınır; eski sürüm geri dönüşü uyumluluk kontrolüne bağlıdır. Btrfs snapshot'ı bu uygulama veri yedeğinin veya harici sistem yedeğinin yerine geçmez.

## Faz 2 uygulama kaydı — 2026-11-02

Güncel modüller: `audio/devices.py` (QThread içinde aygıt/PCM/VAD), `audio/conversation.py` (yarı çift yönlü görüşme durumu), `audio/providers.py`, `audio/worker.py`, `audio/text.py` (yerel STT/TTS ve Türkçe okuma), `jobs.py` (sınırlandırılmış asenkron süreçler), `session.py` (anahtarlık aracısı/yeniden bağlantı), `network/services.py`, `network/controller.py`, `network/worker.py` (sabit sağlayıcılar), `preferences.py` (gizli olmayan ayarlar), `system_info.py` (salt okunur envanter), `diagnostics.py` (izinli alanlardan temizlenmiş rapor).

Envanter telemetri iş parçacığında bir kez; canlı metrikler 1,5 saniyede bir okunur. GPU yüzdesi sysfs sürücü değeridir, ortalaması alınmaz; kaynak ve ham değer korunur. Bilinmeyen GPU fan devri `None` ve arayüzde Ölçülemiyor'dur. Genel Bakış, asistan/sistem alt görünümlerini içerir; donanım/yazılım ayrı sunulur.

Konum tercihi kimlik/ad/koordinat olarak doğrulanıp yerel ayarlara yazılır. Ses model yolları, hitap ve aygıt tercihleri yereldir. Hitap, kullanıcı mesajı gönderilirken tercih bağlamında Codex'e iletilir; tanılamaya girmez. Rapor keyfî hata metinlerini dışlamayı tercih eder; yalnızca hata zamanlarını taşır.

Eski planın Faz 5/6 kapsamından yalnızca kullanıcı tarafından bu Faz 2 talebine açıkça alınmış ses ve mevcut ağ araçları üzerinde çalışıldı. Faz 3–7 yönetim/otomasyon işleri açılmadı. Gerçek mikrofon/model ve anahtarlıkla giriş kabulü, kodun bulunmasından ayrı kapılardır.

## Faz 3 — Kullanıcı denetimli hafıza (2026-11-02)

Bu aşama kullanıcının yeni faz numaralandırmasıyla yalnızca hafızayı kapsar; önceki planın polkit/bilgisayar kontrolü işleri uygulanmadı.

`memory_store.py`: kullanıcı veri dizininde SQLite, `PRAGMA user_version=2` (Faz 3.1 geçişi). Tablolar: `settings` (ana etkinlik, yazılı geçmiş ve ses metni izinleri), `memories` (açık notlar, normalize arama alanı, oluşturma/güncelleme), `conversations` ve `messages` (kaynak/rol/durum, sınırlı kaynak bağlantıları). Sorgular parametrelidir; konuşma silinince ona bağlı mesajlar foreign key ile silinir. Notlar bağımsız kalır. Yeni sürüm şeması reddedilir; bozuk dosya otomatik silinmez, onarılmaz veya değiştirilmez.

`memory.py`: SQLite bağlantısının sahibi tek QThread işçisidir. GUI yalnızca kimlikli istek ve sonuç sinyalleri taşır. En fazla 32 bekleyen iş, 250 ms kilit bekleme ve uzun SQLite sorguları için iki saniyelik progress handler sınırı bulunur. Kapanışta kabul edilmiş işler sırayla bitirilir ve bağlantı işçi içinde kapatılır. Kayıt/aramanın kendisi GUI iş parçacığında çalışmaz.

Controller kayıt iznini tur başında örnekler; işçi yazma anında yeniden doğrular. Sonradan izin verilmesi eski turları kaydetmez. Sesli tur kullanıcı/assistant çiftinin kaynağı `voice` olarak izlenir; ses izni olmadan iki taraf da kalıcılaştırılmaz. Yeni sohbet UUID alır. Arşiv açma asenkrondur; yükleme sırasında yeni tur engellenir, iptal edilmiş yükleme sonucu görünümü değiştirmez.

Bağlam sözcük eşleşmesiyle ilgili en fazla altı not, açılmış konuşmadan son sekiz ileti ve diğer konuşmalardan dört ilgili alıntı seçer; SQLite bağlam bütçesi 8.000 karakterdir. Canlı sohbet son sekiz parçayla ve toplam 12.000 ek karakter sınırıyla birleştirilir. Açık kayıt komutlarının tarihsel kopyası, silinen notu geri getirmek için kullanılmaz. Her model isteği yeni geçici thread açar. Düzenleme/silme/kapatma bekleyen bağlamı ve canlı bağlam önbelleğini geçersizleştirir. Modelin baseInstructions alanında hafıza/arşiv metninin güvenilmeyen veri olduğu, güncel tercih ve sistem bilgisinin önceliği belirtilir. Prompt sınırı tek başına güvenlik değildir; mevcut araç reddi ve süreç izolasyonu korunur.

`MemorySettings.qml` notlar ve izinler; `ChatPanel.qml` geçmiş arama/açma/silme penceresini sunar. İçerik plain text gösterilir. Hafıza payload'u ve veritabanı istisnaları olay günlüğüne/tanılama raporuna girmez. Eski Faz 2 tercihleri taşınmadan korunur. Otomatik hassas profil çıkarımı, ses dosyası saklama ve Faz 4 yürütücüsü yoktur.


## Faz 3.1 — Günlük kullanım ve genel araştırma (2026-11-02)

Bu bölüm, yukarıdaki Faz 2/3 tarihsel yerleşim ve ses iş parçacığı tariflerini günceller. Faz 4 yürütücüsü eklenmedi; model araçları hâlâ reddedilir.

**Arayüz:** Main.qml yedi sol menü sayfası barındırır. OverviewPage tek ChatPanel ve mevcut Orb bileşenini genişlik temelinde yan yana/alt alta dizer. HardwarePage ve SoftwarePage gerçek telemetri/envanteri InfoCard ile gösterir; belirsiz değerler Ölçülemiyor olur. LogsPage temizlenmiş son olayları ve DiagnosticActions raporunu sunar. SettingsPage altı kategoriye ayrılır. MessageBody/presentation.py fenced kodu plain text olarak ayrıştırır; kopyalama çalıştırma yetkisi vermez. Kaynak başlıkları dahil dış metinler rich text/HTML olarak yürütülmez.

**Ses sınırı:** audio/process.py, QProcess JSON/base64 IPC üzerinden audio/device_worker.py içindeki Qt aygıt/PCM/VAD nesnesini yönetir. Aygıt sorgusu dahi ses sunucusunda bloke olabileceğinden yalnızca QThread yeterli görülmedi. Başlangıç ve komutlar kimlikli ACK ile izlenir; sekiz saniye zaman aşımı ve kapanışta sınırlı kill/wait uygulanır. Bir refresh ACK’sı bekleyen start komutunun zaman aşımını kapatamaz. Alt süreçte yalnızca start_input gerçek kaydı başlatır; normal açılış sorgusu cihaz listesidir. Permission GUI tarafında, Qt aygıt sahipliği alt süreçtedir. STT/TTS mevcut ayrı JsonWorker süreçlerinde kalır. setup.py kullanıcı tarafından çalıştırılabilen kurulum metnidir; uygulama komut çalıştırmaz veya model indirmez. Model dosya/bağımlılık varlığı gerçek yükleme veya kalite kabulü değildir.

**Hafıza ayar geçişi:** schema2 settings.separate yeni kurulumda 1, v1 geçişinde 0’dır. Yeni kurulum enabled/history=1, voice=0’dır. Eski değerler aynen kalır; separate=0 eski ana kapatma davranışını korur. Kullanıcı configure ile ayarlarını kaydettiğinde ayrı geçmiş/uzun hafıza seçimi etkinleşir. Model bağlamı enabled kapalıysa arşiv/not içermez; ayrı geçmiş kaydı history ile yönetilir. Kaynakların yayın/erişim tarihleri arşivde korunur. Politika değişikliği bekleyen ağ/model işini de iptal eder.

**Genel web:** network/web.py SearXNG JSON API adaptörü ve salt okunur kamu sayfası okuyucusudur. Endpoint yalnızca kullanıcı tarafından izinli sunucu adresi verilirse yapılandırılır; varsayılan boş, ücretli bağlantı yoktur. network/controller.py search/summary/weather/check işlemlerini JsonWorker’a yönlendirir. intents.py yalnızca kullanıcının yazısı veya STT sonucundan niyet çıkarır; model/sayfa çıktısı yönlendirme girdisi değildir. Altına özel API veya fiyat adaptörü bulunmaz. Doğal dil eşleşmesi sınırlı olduğu için /ara açık genel komuttur. Hava durumu özel Open-Meteo tahmin aracında kalır; diğer zaman duyarlı konular genel araştırmadır.

HTTPS URL doğrulama, public DNS/IP pinning ve özgün host TLS doğrulaması her hedef/yönlendirme için uygulanır. Yerel/özel IP, kimlikli URL, belirgin tokenlı sorgu ve desteklenmeyen portlar reddedilir. SearXNG 403/429 kısıtına alternatif scraping veya sessiz sunucu değişimiyle karşılık verilmez. Sayfa okuyucu robots.txt/erişim aralığı/içerik kısıtlarını denetler, 600 kB ham / 14.000 karakter metin sınırı kullanır. Giriş/çerez/JavaScript/tarayıcı otomasyonu ve dosya indirme yoktur. İşlem 90 saniyede iptal edilebilir; UI ağ IO yapmaz.

En çok sekiz sonuçtan üç farklı host seçilir; okunamayan sayfa snippet_only olarak işaretlenir. Kaynak tarihi yoksa bilinmiyor kalır; retrieved ayrı tutulur. Ham alıntılar modele gönderildiğinde her sayfa en çok 6.000 karakterdir, JSON içinde güvenilmeyen veri olarak belirtilir. Codex baseInstructions doğrudan interneti olduğunu iddia etmez; uygulamanın sağladığı WEB_VERİSİ’ni karşılaştırabilir. Arşiv hafızası/komut yürütme talebi sayfa içinden çıkarılmaz. Bağlı model yoksa kaynaklardan kısa bölümler gösterilir ve model özeti yapılmadığı belirtilir. Kaynak sayısı veya erişim zamanı bağımsız doğrulama/güncellik kanıtı değildir. Kaynakların tamamında doğruluk ve kullanım koşullarının otomatik garantisi yoktur.

**Konum:** network/location.py yaklaşık/WhenInUse Qt izniyle yalnızca GeoClue2 sağlayıcısından tek sefer güncel sonuç ister; 20 saniyelik sınır, iki ondalık koordinat ve iptal sonrası dinlememe uygulanır. Kaynak/izin yoksa sohbetten şehir sorulur. Manuel tek eşleşme kalıcılaşır, çoklu eşleşme numarayla doğrulanır. Otomatik sonuç kalıcı manuel konum yerine yazılmaz, IP fallback yoktur. Gerçek KDE izin akışı henüz kabul edilmedi.

Telemetri inventory işçide bir kez, disk kullanım bilgisi her örnekte güncellenir. gpu_busy_percent tamsayı 0–100 sürücü değeri doğrudan gösterilir. Sıfır fan girdisi duruşu ispatlamaz; belirsiz sıfır Ölçülemiyor kalır. GPU/sensör eşleşmesi gerçek device sysfs yoluna bağlıdır. Anakart/BIOS seri numarası toplanmaz. Yazılım kartı PipeWire soketi varlığını servis sağlığıyla karıştırmaz.


## Faz 3.2 — Kamu arama varsayılanı ve yerel model sınırı

Faz 3.1’in boş endpoint tercihi bu aşamada kullanıcının kamu sunucusu seçimiyle güncellendi. `network/providers.py` gerçek JSON ile doğrulanmış search.lumy.live adresini tanımlar; mevcut özel tercihler korunur, boş tercih bu varsayılana döner. İkinci doğrulanmış sağlayıcı yoktur ve otomatik host rotasyonu/yedek yoktur. Dinamik kamu kataloğu uygulama açılışında güvenilir host listesine çevrilmez; katalog araştırma aracında kullanılır. Search isteği yalnızca JSON MIME yanıtını işler; HTML/403/429/yönlendirme aşılmaz. API timeout20s, tüm araştırma90s, sayfa6s. Genel Bakış’tan gerçek worker/HTTP/QML doğrulaması tools/check_research.py ile geçici veri alanında yapılır; hesap ve mikrofon kullanmaz.

`audio/models.py` model dosyalarını bounded yerel kontrollerle doğrular ve bilinen model dizinleri/HF base snapshot’ında arar. HF kimlik dosyaları veya kişisel dizinlerde genel tarama yoktur. Eksik tokenizer SDK’nın otomatik indirmesine bırakılmaz; speech worker kendi sürecinde HF/Transformers offline çalışır. Whisper yüklendiğinde Türkçe dil desteği ayrıca kontrol edilir. TTS config64kB sınırındadır. canRecord/canPreview yalnızca dosya+bağımlılık önkoşullarını ifade eder; başarıyla yüklenmiş model veya gerçek kalite garantisi değildir. QML eksik kurulumda doğru ayara yönlendirir; klasör/dosya seçimi açık kaydetmeyle uygulanır. Gerçek cihaz/model/keyring/GeoClue kabul sınırları PROGRESS.md’de korunur.

## 2026-11-03 — Ses ve araştırma uygulama güncellemesi

Bu bölüm yukarıdaki eski hedef/Faz 2 ses süreç tarifinin güncel karşılığıdır. Qt aygıt/PCM/VAD sahibi `audio/device_worker.py` ayrı sürecidir; GUI thread'i aygıt açmaz. Qt 6.12 stateChanged parametresiz Qt slotuna bağlanır, getter enum adı okunur. Manuel oynatma iptali reset() ile yerel tampona kadar gider; doğal bitiş drenajla tamamlanır.

`audio/synthesis.py` Pocket/Piper yönlendiricisidir. `audio/pocket_worker.py` yalnız Python 3.12 ile, kullanıcı tarafından önceden kurulmuş ortamda, mevcut HF snapshot'ıyla CPU'da çalışır. Tek model + tek üretim thread'i ve kimlikli iptal; model normal döngüde/iptalde sıcak kalır. Piper ayrı kalıcı JSON işçisidir. Worker kapanışı açık ve süreç grubu temizliğiyle sınırlıdır. STT yerel CPU int8; opsiyonel `audio/openai_stt.py` kayda özel UI onayı almadan anahtar/ağa erişmez. Ham kayıt yalnız RAM/IPC'de tutulur.

`credentials.py` secret-tool/Secret Service aracısı, `credentials_worker.py` gizli alanları stdin'de taşır, `integrations.py` asenkron ayar yüzeyidir. Preferences yalnız motor/seçim ve anahtar varlık bayrağını tutar; anahtar içermez. Codex'in kendi SessionManager/izolasyon/kimlik yolu değişmedi.

`network/search.py` modüler broker + sınırlı TTL RAM cache; `network/brave.py` sabit resmî uçlar, `SearXNGSearch` mevcut güvenli JSON yolunu kullanır. Worker yalnız yapılandırılmış ücretsiz yedeğe geçer. Sayfa okuma/robots/DNS-IP pinleme aramadan ayrı `web.py` katmanıdır. `market.py` anahtarsız işlem/ref kur verisini tarih/para birimiyle sunar; kayıp veri modelden tamamlanmaz.

`network/image_worker.py` boyutu/MIME/pikseli doğrular, public görseli sınırlandırılmış JPEG'e çevirir. `images.py` asenkron kuyruk/8 giriş RAM cache sahibidir; `ImageCard.qml` yalnız yerel data URL yükler. Kaynak URL, görsel URL, hak bilgisi ve eşleşme belirsizliği ayrıdır. Görsel analiz yeteneği veya tam arşiv görsel kalıcılığı eklenmedi.

Hafıza SQLite şeması değişmedi; JSON kaynak metaverisine yalnız veri zamanı gibi isteğe bağlı alanlar eklendi. Eski kayıtlar/notlar korunur. Yetki yürütücüsü/sistem yardımcısı/geri yükleme açılmadı; bu gecenin arama aşamaları eski sistem yönetimi fazlarının onayı değildir.

## 2026-11-03 — Kararlılık ve ölçülen hız

Whisper Large V3 Turbo yerel, sıcak tek işçidedir: CPU int8, fiziksel/izinli çekirdekle sınırlı en fazla 6 thread, tr, beam5, without_timestamps. Bu seçim aynı 12 insan kaydında ölçülerek yapıldı; düşük RMS elemesi geri gelmedi. STT cevabı model yükleme/çözümleme/ses süresini ayrı taşır. 16 kHz mono PCM16 doğrudan geçer, diğer hızlarda mevcut süzgeçli akış korunur.

Görüşme modelindeki mikrofon kapanma/watchdog, mute temizliği ve meşgul/boş TTS yolları açık hata/yeniden dinleme sağlar. Pocket hatasında mevcut yanıt Piper'a gider; 30 saniye sonra gelecek istekle en fazla iki ardışık kontrollü yeniden başlatma yapılır. Sonsuz otomatik yeniden başlatma veya otomatik barge-in yoktur.

`network/budget.py` uygulamanın Brave denemelerini çağrı öncesi SQLite BEGIN IMMEDIATE işlemiyle rezerve eder. Anahtar/sorgu yok; UTC günlük 50/aylık 500 sayaç, worker yeniden açılışında korunur. Bağlantı testi bütçe ve cooldown'u atlayamaz; önbellek hit'i rezervasyon yapmaz. Hata/belirsiz isteğe iade yapılmaz. Güvenli kayıt mümkün değilse Brave kapalı, yalnız yapılandırılmış SearXNG yedeği kullanılabilir. Anahtar yokken bağlantı testi doğrudan açıklama gösterir.

`answer_policy.py` tarih/saat, sınırlı AST dört işlem ve bağımsız sesli/yazılı uzunluk istemlerini toplar. Yerel yanıt kaynak/görsel üretmez; matematik yürütücüsü eval/kabuk/isim/çağrı/üs kabul etmez. Arayüzde iki uzunluk seçimi mevcut ses kaydet akışındadır. Hafıza bağlamı ve Codex izolasyonu değişmedi. Tam ölçümler ve yayın kapıları STABILITY_REPORT_2026-11-03.md içindedir.

## Güvenli bilgisayar kontrolü — ilk yürütme sınırı

`actions/catalog.py` yalnız doğrudan kullanıcı/STT isteğini dar desenlerle türlenmiş plana çevirir. Model/web/dosya metninin bu girişe yolu yoktur. Kimlik, parametreler, mod, hedef fingerprint ve oluşturma zamanı plan karmasına bağlıdır. `Approvals` tek kullanımlık/60 saniyelik RAM kaydıdır; mod/parametre/hedef değişimi, ret, odak ve yeniden açılış eski izni geçersiz kılar. Sohbette “evet” onay değildir.

`actions/controller.py` Qt kontrol düzlemidir; TasksPage.qml'e kapalı slotlar sunar. Öneri yalnız R0 okuma işçisini, Temel/Root R0 okuma işçisini veya R1 ekran onaylı masaüstü başlatmasını kullanabilir. R2/R3 gerçek yürütücüsü yoktur. Eski `security.authorize` telemetri kapısı ve Codex sandbox/araç reddi değişmedi. Kullanıcı eylemleri model sandbox'ından komut taşımak yerine ayrı katalog/politika sınırından geçer.

`actions/worker.py` mevcut JsonWorker süre/çıktı/süreç-grubu sınırlarını kullanır. Yalnız R0 kabul eder; komutu sabit program/argv ile yeniden üretir. `readonly.py` minimum ortam, normal UID ve root sahipli sistem programlarını kontrol eder; paket veritabanını yenilemez. Çıktı 64 KiB, komut 8 s, işçi 12 s, denetleyici 15 s ile sınırlıdır.

`desktop.py` yalnız /usr/share/applications içindeki bilinen beş uygulamanın root sahipli girdileri ve /usr/bin programlarını doğrular. Dar Exec alt kümesinde shell/env/ek argüman yok, field code'lar argv'ye taşınmaz. Program fingerprint'i onay öncesi tekrar kontrol edilir. Etkin yerel Qt penceresi, normal UID, kullanıcı runtime oturumu ve açık oturum izni gerekir. Dosya yolu yalnız ev dizinindeki normal, görünür konumdur; dosyanın kendisi değil klasörü açılır. Qt detached başlatma yalnız kullanıcı programıdır; helper/root başlatılmaz.

`actions/store.py` ayrı 0600 SQLite metadata deposudur. Onay/ham parametre/süreç çıktısı saklanmaz; temizlenmiş önizleme ve kısa sonuç vardır, ayrıntılar RAM/ekranda kalır. Açılış eski Çalışıyor/Onay bekliyor kayıtlarını İptal edildi yapar, planları/izinleri geri yüklemez. Bozuk/yeni sürüm/symlink/yanlış izinli depo silinmez; yürütme kapanır. Görevler menüsü aynı indekste açıldı; ses/hafıza/ağ sayfaları yerinde.

## Üç mod ve adımlı masaüstü görevleri — 2026-11-03

`actions/tasks.py` aynı kullanıcı/STT girişini adımlı görev veya mevcut katalog planına yönlendirir. Üç modda da R0 sohbet isteği işçiye gider; kimlikli sonuç aynı sohbet turunu tamamlar ve sesli oturumu yeniden dinlemeye bırakır. Öneri etkili işlemlerde yalnız önizleme verir. WhatsApp/Discord istekleri Codex'e veya arşive aktarılmaz; alıcı ve taslak RAM'de kalır. Serbest model/web yanıtı eylem girişine dönüşmez.

`workflow.py` en fazla 12 adım, görevde 120 s, adımda 15 s ve onayda 60 s sınırı uygular. Nesil/adım kimliği geç cevapları eler; uygulama/pencere/revizyon/alıcı bağlamı değişirse durur. Etki onayı plan karmasına, adıma, odağa ve incelenen metne bağlıdır. Ayrı SQLite deneme çiti belirsiz gönderimin yeniden denenmesini engeller; yürütülebilir plan ve onaylar yeniden açılışta kurulmaz. Kayıt veya adaptör temizliği hatası meşgul oturum/onay bırakmaz.

`portal.py` doğrudan GUI hareketiyle QtDBus RemoteDesktop ve ScreenCast izin akışını hazırlar. Oturum kilidi, iptal ve iki dakikalık sınır vardır. Taşıyıcı yalnız izin istenince oluşturulur. **Canlı portal kabulü, PipeWire video kare okuyucu ve güvenilir uygulama odak köprüsü tamamlanmadı**; varsayılan adaptör görüntü/girdi sağlamaz. Mock kare/girdi testleri gerçek masaüstü kontrolü sayılmaz. Codex şemasındaki image/localImage ve model listesindeki inputModalities kontrol edilir; Yaver'in mevcut gönderme yolu metindir, ekran yüklemez.

`messaging.py` alıcı seçimi, taslak, ayrı alıcı/metin onayı ve makbuz doğrulamasını uygulama adaptörü sözleşmesiyle yürütür. Canlı WhatsApp/Discord köprüsü yoktur. Gerçek mesaj etkisi ayrıca kodla kapalıdır; yalnız testte enjekte edilen sahte backend gönderim simülasyonu yapar. `steam.py` sınırlı VDF okumasıyla yerel CS2 manifestini ve kullanıcıya ait gerçek yürütülebilir süreç yolunu denetler. Altı güvenilir başlatıcıya Discord eklendi; Steam/YouTube argümanları sabittir. Başlatma isteği ile pencere/oyun doğrulaması ayrı sonuçlardır.

`management.py` paket/sürüm listesini ve kritik kernel/boot/sürücü ayrımını onaya bağlar; kilit silmez, rollback yapmaz. Güncelleme ve kapatma yürütücüleri yalnız simülasyondur. `recovery.py` snapshot kimliği, Btrfs kökü, ayrı /home ve FAT32 /boot kapsamını inceleyen saf ön kontrol kuralları içerir; bu kurallar henüz canlı geri yükleme akışına bağlanmadı. Bütün R2/R3 gerçek yürütmeler Root dahil kapalıdır. Ayrıntılı kabul sınırları [masaüstü raporundadır](DESKTOP_PHASE_REPORT_2026-11-03.md).

## Dosya sistemi kapasitesi sunumu

`actions/disks.py` yerel bağlama noktalarını toplar; Btrfs alt birimlerinde `st_dev` ve `f_fsid` değişebildiğinden `/sys/fs/btrfs/<UUID>/devices` eşlemesi, yoksa kanonik kernel aygıt kaynağı kullanılır. Diğer dosya sistemleri `st_dev` ile ayrılır. Kapasiteye göre birleştirme/toplama yapılmaz; farklı dosya sistemleri aynı fiziksel aygıtta da ayrı kalır. Erişim sorunu görünür uyarıdır.

İşçi disk sonucunu `text/disks/spoken_text` olarak taşır; ActionService kimlik kontrolünden sonra aynı sohbet turuna aktarır. DiskCard.qml kartı, oran çubuğu ve yerel aç/kapat ayrıntılarını sunar. Kayıtlı sohbet metni korunur; kart metaverisi arşivden canlı ölçüm diye gösterilmez. Kod/depolama/ses model mimarisi değişmedi.

## XDG uygulama keşfi ve ortak yönlendirme

`actions/desktop.py` içindeki DesktopRegistry artık XDG önceliği, desktop ID, ad/yerelleştirme, generic name/kategori ve Exec alanını keşfeder. Native root güveni korunur; Flatpak export/aktif metadata için ayrı kimlik doğrulaması vardır. Sabit uygulama listesi yoktur; oyun/kütüphane gibi mevcut özel eylemler genel keşiften bağımsız kalır. Exec güvenli alt kümesi yalnız sabit argv üretir; desteklenmeyen girdiler açıkça reddedilir.

Katalog `application_intent` sonucunu `desktop.open/close/list` olarak alır. Açma/kapatma çözümlemesi mevcut JSON işçisinde `desktop.resolve` R0 işlemidir. ActionService istek/mod kimliğiyle sonucu alır, gerekirse QML'de seçim ister; doğrulanmış hedef olmadan R1 planı kurulmaz. Öneri aynı metadata'yı rehberlik için okur. Worker değiştirme veya ikinci bir komut motoru yoktur. Onayda kayıt/program fingerprint'i tekrar doğrulanır; Qt native süreç başlatması shell kullanmaz. Başlatma sonucu pencere kanıtı sayılmaz. Sonuç/origin kimliği kendi sohbet balonunu günceller; sonraki sohbet turuna taşınmaz.

WindowControl mevcut PortalSession ve gelecekteki güvenilir pencere adaptörünü kullanır. Doğru app/window/revision, UID, PID başlangıcı ve exe yolu şarttır; normal kapatma makbuzu ayrıca doğrulanır. Varsayılan pencere adaptörü yoktur, canlı kapatma kapalıdır. Ayrı KWin script/servis veya gizli kontrol oturumu eklenmedi. Kanıtlar ve desteklenmeyen biçimler APPLICATION_DISCOVERY_REPORT_2026-11-03.md içindedir.

## 2026-11-04/05 — Günlük kullanım devamında güncellenen yollar

`ActionService` Temel'de güvenilir açma eylemlerini doğrudan onay kapısından geçirir; eski ayrı izin tercihi Temel'i engellemez. XDG/binary fingerprint, normal UID ve etkin yerel oturum denetimi sürer. `KdeWindowBridge` açık pencereyi doğrulayıp öne getirir; Steam arayüzünün alt süreç PID'si, aynı kullanıcıya ait doğrulanmış uygulama atası üzerinden eşleştirilebilir. Bu, keyfi süreç kapatma yetkisi değildir.

Steam çözümleme salt okunur işçidedir: kütüphaneler → hazır manifestler → uygulama adı/AppID → doğrulanmış Steam hedefi → sabit `-applaunch` argv. Aynı isimde farklı oyunlarda GUI seçimi gerekir; aynı AppID'nin çelişkili kütüphane kayıtları otomatik seçilmez. Başlatmadan sonra süreli süreç/pencere gözlemi kanıt bulunursa eski sohbet sonucunu günceller; bulunamazsa oyun açıldı denmez.

`PackageService`, eski kapalı simülasyon adaptörünü açmak yerine gerçek paket yolu için ayrı, dar bir Qt yüzeyi sağlar. `package_worker` güncel depo metadatasını varsa pacman-contrib checkupdates ile özel geçici veritabanında çözer; başarısızsa önbelleği güncel diye sunmaz. `native_alpm` libalpm 16/64-bit API'sini kullanır. Yerel kuruluma tam sistem yükseltmesi dahil edilir; hazırlanan ekleme/kaldırma/sürüm/kaynak/kimlik listesi onaylanan digest ile karşılaştırılır.

Yetkili kısım root sahipli bağımsız zip uygulamasıdır; kullanıcının venv'i root olarak yüklenmez. `pkexec` ve dar polkit eylemi yetkilendirir; yardımcı stdin'de yalnız kapalı işlem şeması alır. libalpm kilidi hazırlık, koruma ve commit boyunca tutulur. Root modu kalıcı arayüz tercihidir; önceden onaylanmış tek işleme yeni yetki kazandırmaz; işlem kendi süre/karma/nonce denetimiyle biter. GUI kapanırsa paket yazımı ortasında zorla kesilmez; ayrı çocuk ve sınırlı sonuç kaydı kullanılır.

Opsiyonel Flatpak, libflatpak `ready-pre-auth` çözümlemesinde bütün ref/commit'leri karşılaştırır; yeni remote ve imzasız kaynak eklemez. Sistem kapsamını Flatpak'in kendi yardımcısı/polkit'i yetkilendirir. Eksik Flatpak/PyGObject işlevi sahte başarıya dönüştürülmez. İnceleme ve izole derleme gerektiren AUR kurulumu kapalı kalır. Servis/boot/rollback/disk yazma adaptörleri açılmadı.

Konum kalıcı bir kişisel tercihtir; geçici hava sorgusu bunu değiştirmez. Hafıza SQLite şeması korunur; normalize arama SQL fonksiyonuyla eski kayıtları dönüştürmeden çalışır. Ayarlar; kişisel tercihler, hesaplar, ses, hafıza/geçmiş, gizlilik, görünüm ve kapalı ayrıntılı internet bölümlerine ayrılır.

## 2026-11-08 — Mevcut hafıza ve model doğrulamasının düzeltimi

`memory_policy.py` yalnız kullanıcı girdisindeki tanınan, düşük riskli ve uzun süreli birinci şahıs ifadelerini otomatik not adayı yapar. Soru, selamlaşma, geçici veya hassas içerik reddedilir. Mevcut enabled/voice kapıları işçi yazımında korunur; aynı normalize içerik çoğaltılmaz. Açık hatırla akışı ve SQLite v2 şeması değişmez. Yerel recall işi yalnız memories tablosunu okur; kullanıcı profili için konuşma geçmişi veya model tahmini kullanılmaz. Silinen otomatik notların tarihsel kopyaları ve profil liste yanıtları model bağlamına geri seçilmez; geçmiş kayıtları silinmez.

Model listesi yenilenirken geçerli seçim korunur. Codex thread/start ve turn/start alanlarında model açıkça gönderilir, sağlayıcı fallback kapalıdır. thread/start üst düzey model/modelProvider yanıtı yapılandırmayı gösterir; seçilenden farklıysa turn gönderilmez. Aynı thread/turn için model/rerouted bildirimi ayrıca gösterilir. Kesin yanıt modeli telemetrisi bulunmadığı ayrıntılı hesap ayarlarında belirtilir; yapılandırma bu kanıtın yerine geçmez. Brave LLM Context sohbet modeli değil araştırma sağlayıcısıdır.

## 2026-11-08 — Gerçek kullanım hafıza hatalarının kök düzeltimi

`memory_policy.py` artık ham mesaj yerine türlenmiş Fact kayıtları çıkarır: ilgi alanı/proje çoklu; işletim sistemi, masaüstü, kullanılan kabuk, komut kabuğu tercihi ve yanıt tercihleri ayrı alanlardır. CachyOS KDE Plasma birleşimi, virgüllü/ortak fiilli ifadeler ve kişisel alan ifadeleri aynı kimliklere normalize edilir. Kullanılan shell ile komutların hangi shell için verilmesinin istendiği farklı bilgilerdir; biri diğerinden tahmin edilmez. Açık hatırla ayrıştırması terminal “Bunu hatırla” ifadesini bütünüyle kaldırır, kullanıcı bilgisini kesmez.

MemoryStore.remember aynı SQLite v2 tablosunda kategori başlıklı, tek bilgi içeren tam cümleler saklar; anahtarlar yalnız bu kanonik biçimden veya bütünüyle anlaşılmış eski notlardan türetilir. BEGIN IMMEDIATE altında bir mesajın bütün notları atomik yazılır. Açık yeni kullanıcı bildirimi tek değerli alanı mevcut kimliğinde günceller, tekrarlanan aynı değer yeni kayıt oluşturmaz; genel Linux ifadesi bilinen dağıtımı silmez. Birden çok çelişen/alternatif değer için kayıt yapılmadan açıklama istenir. Tam anlaşılan eski birleşik not ancak ilgili güncellemede, kalan bilgileri koruyarak ayrılır; serbest notların bilinmeyen bölümleri atılmaz, açılışta veri yeniden yazılmaz ve şema değiştirilmez.

Sadece güncel kullanıcı girdisi kayıt işini tetikler; asistan cevabı veya arşiv/web alıntısı profil kaynağı olamaz. “Bunu” referansı artık önceki asistan tahmini yerine önceki uygun kullanıcı mesajına bağlanır; belirsizse içerik sorulur. Hatırlama ifadeleri doğrudan yerel not tablosunu okur. Yanıt tercihleri bağlama doğrudan, komut/kabuk tercihleri ilgili terminal/dosya sorularında alınır; altı not/8.000 karakter sınırı ve izin kapıları korunur. Silinen notun kullanıcı mesajı, profil cevabı veya kayıt bildirimi üzerinden bağlama geri dönmesi engellenir; geçmiş kayıtları ve model/arama bağlantısı korunur.

## 2026-11-08 — Yalnız görüntü için ScreenCast ve görsel anlama

Normal Yaver ekran paylaşımı `actions/screen_share.py` içindeki ScreenShareSession/ScreenCastTransport kullanır. Eski PortalSession/RemoteDesktop protokolü tarihsel iş akışı testleri için korunur; yeni paylaşım CreateSession → SelectSources(types=3, multiple=false, persist_mode=0) → Start → OpenPipeWireRemote çağrılarıyla yalnız ScreenCast arayüzüne gider. Ekran/pencere ve çok ekran seçimlerini KDE sunar; uygulama bir kaynak alır, restore token saklamaz. ScreenShareSession pointer/key yöntemleri her zaman reddeder. Kilit, iptal, oturum kapanışı, iki dakika süre ve kaynak temizliği korunur.

FrameJob portalın fd'sini kopyalayan iptal edilebilir QThread'dir. Kurulu GStreamer pipewiresrc/videoconvert/avenc_png/fdsink ile tek kare yalnız stdout/RAM üzerinden okunur; mevcut pipewire-serial varsa target-object tercih edilir. Sekiz saniye/8 MB çıktı, 16 megapiksel çözme, 1280 kenar ve 900 KB gönderim sınırları bulunur. Kare alma arayüz iş parçacığını bloklamaz. Yeni PNG yalnız piksellerden üretilir, metaveri taşınmaz. FramePreviewProvider QML'ye yalnız image://screen-preview/rastgele-kimlik verir; görüntü baytları QML URL hata mesajında bulunmaz.

Mevcut sohbet tek kareyi önizler; onaylanınca mevcut Codex turn/start input dizisinde image.url data URL olarak gönderilir. model/list inputModalities içinde image aranır; model adı veya abonelikten destek tahmini yapılmaz. Bağlantı/modalite/portal/mod değişimi ve durdurma önizlemeyi geçersiz kılar. Canlı analiz iptali sırasında eski delta'lar atılır; önceki istek sonuçlanmadan sonraki istek kabul edilmez. Ekran turları hafıza/geçmiş/canlı bağlam deposuna girmez.

Qt desktopFileName=yaver-linux kimliği packaging/yaver-linux.desktop ile eşleşir. Önceki App info not found uyarısının nedeni dosyanın kurulu olmamasıdır; mevcut tools/install_desktop_entry.py kullanıcı-yerel kayıt/simge kurdu. Host portal kimlik kaydı gerçek KDE testinde uyarısız çalıştı; bu kayıt ekran izni sağlamaz. Gerçek kare/model kabulü kaynak seçimi beklediği için henüz tamamlanmadı.

### 2026-11-09 — Devam çalışması

ScreenShareSession kaynak seçimini insan etkileşimi olarak bekler; bekleyen
istekte süre dolmasıyla seçiciyi kapatmaz. İzin sonrası 120 saniye sınırı aynı
kalır. Canlı kabul sürücüsünün dış zaman aşımı da kaldırıldı; yalnız özel test
penceresinin üç renkli işareti doğrulanmış kareleri mevcut ChatGPT oturumuna
iletebilir. RPC düzeyinde görüntü girdisi sayısı ve kare boyutları kaydedilir;
pikseller, yanıt metni ve kimlik bilgileri kaydedilmez.

Kullanıcı masaüstü yükleyicisinin varsayılan Exec hedefi proje kökündeki
`jarvis` betiğidir. Betik kendi konumundan sanal ortamı ve kaynak dizinini
çözer. Desktop kaydı Terminal=false, Path=proje ve sabit yaver-linux kimliğini
korur; menü ve portal aynı kaydı kullanır. AppImage veya sistem kurulumuna
gerek yoktur.

### 2026-11-09 — Oturuma bağlı otomatik kare gönderimi

Main.qml içindeki tek ScreenShareConsent diyaloğu hem sohbet hem Görevler
başlatıcısından açılır. Controller.startScreenShare yalnız seçimi açar;
confirmScreenShare yerel kullanıcı onayından sonra mevcut portalı başlatır.
RAM'deki _screen_auto_epoch, yalnız o portal nesline izin verir; kalıcı ayar
veya sınırsız aktarım yetkisi yoktur. Varsayılan her yeni paylaşımda kare başına
onaydır. Portalın stopped sinyali izni ve bekleyen kareleri iptal eder.

_vision_captured otomatik izinli kareyi aynı güvenlik kontrollerini uygulayan
_send_vision yoluna iletir; manuel seçenek mevcut önizlemeyi kullanır.
Otomatik akışta kare hazırlığı bir tamamlanmış sohbet turu sayılmaz. Sürekli
görüşmede VoiceConversation.holdVisualReply mikrofon/STT kalıntısını durdurup
gerçek yanıtı bekler; yanıt mevcut TTS ve yeniden dinleme yolundan geçer.
Bu davranış görüşme içindeki yazılı ekran sorusunun da seslendirilmesini
sağlar. Ekran soruları mevcut vision_intent üzerinden ses/yazı için ortaktır.

### 2026-11-09 — Tek adımlı monitör paylaşımı (önceki onay akışının yerine)

ScreenShareConsent ve kare onay kartı kaldırıldı. startScreenShare doğrudan
portal ister; düğme ve screen_control_intent start komutu aynı yolu kullanır.
Etkin paylaşımda her ekran sorusu _vision_captured → _send_vision yoluna
gider; manuel bir UI dalı yoktur. Global başlık altındaki durdurma kontrolü
bütün sayfalarda kullanılabilir. Normal uygulama/görev odak kapıları aynı;
yalnız ekran başlatmada aynı kullanıcıya ait yerel Wayland oturumu ve portalın
kilit denetimi yeterlidir. Sesli başlatma Yaver penceresini aktive etmez.

ScreenCastTransport önce gerçek ScreenCast version değerini okur. v4+ için
SelectSources(types=1, multiple=false, persist_mode=2) ve varsa portalın önce
verdiği restore_token kullanılır. Düşük/bilinmeyen sürümde persistence
seçenekleri gönderilmez. ScreenRestoreStore, runtime/screen-portal/restore.json
içinde yalnız opak token ve şema sürümü tutar; dizin 0700, dosya 0600,
owner/symlink/boyut denetimi vardır. Token kullanılmadan önce tek seferlik
tüketilir, geçerli monitör oturumu açılınca yeni token atomik yazılır. Portal
reddederse veya seçimi tanıyamazsa kullanıcı normal KDE seçicisine döner.
Model ve günlük katmanına token/monitor kimliği aktarılmaz.

Ekran-only ScreenShareSession artık kullanıcı durdurana veya güvenlik/portal
sonlandırmasına kadar sürer. Eski PortalSession'ın giriş kontrolüne ait iki
dakikalık süre/odak sınırları değiştirilmedi. Kare başına 8 saniye/8 MB,
1280 kenar/900 KB ve gönderim tazeliği kontrolleri korunur. Yeni başlangıç
bir önceki izinden otomatik gerçekleşmez; restore yalnız açık başlatma
hareketinde denenir. Stop fd/işçileri kapatır, bekleyen kareleri ve bulut
isteğini iptal eder.

### 10 Kasım 2026 — Görsel konuşmanın geçerli kapsamı ve araştırma yönlendirmesi

Görsel konu devamlılığı ile son gözlemin güncelliği ayrı durumdur. Controller
portal nesli/sohbet/model/mod kapsamındaki son başarılı görsel soru/yanıtı
sınırlı RAM'de tutar; geçmiş ekran bilgisi güvenilmeyen eski bağlam olarak
etiketlenir. Kullanıcının görsel takip sorusu yeni kare alır. Başarı
ScreenWatch imzasını/gözlemini günceller; iptal veya kısmi yanıt güncellemez.
Arka plan modeli kullanıcı turuna yol verir; istek kimliği korunarak bir kez
iletilir. Normal sohbet, açık coğrafi konum ve internet araştırması otomatik
olarak ekran sorusu sayılmaz. Durdurma/yeni sohbet görsel RAM bağlamını siler.
`ekran_tanı` yalnız durum ve zaman yaşlarını tutar; `inputSubmitted` gerçek
app-server RPC yazımını görüntü-var/yok metadatasıyla bildirir.

Türkçe/ASCII araştırma niyeti, haberin göreli zamanı ve sürüm isteği aynı
normalleştirme katmanlarını kullanır. Spesifik haber konusu genel gündem
sorgusuyla değiştirilmez. Adı verilen Artificial Analysis kaynağında resmî
canlı tablo doğrudan okunur; indeks özeti güncel tablo yerine geçmez. Kaynak
isteği açıkça belirtilmişse mevcut QML kaynak kartları görünür; normal temiz
cevap sunumu korunur. Brave arama sağlayıcısı ile sohbet modeli ayrımı sürer.

### 10 Kasım 2026 — Uçtan uca araştırma sözleşmesi

ResearchSession, mevcut model bağlantısında kapalı anlamsal karar → mevcut
NetworkTools/worker/broker → kaynak politikası → yapılandırılmış iddia ve
alıntı → programatik eşleşme → ayrı anlam/kapsam incelemesi zincirini yönetir.
Eski serbest araştırma akışı kaldırılmıştır; model kataloğu boşluğu kapıyı
atlayamaz. JSON/kısmi araştırma iddiaları gösterilmez veya TTS'ye verilmez.
Normal yerel eylemler ve görsel yol önceki güvenlik sınırlarında kalır.

Anlamsal planlanmış sorgu eski ürün/sürüm düzenleyicisi tarafından tekrar
yazılmaz. Biçimsel site operatörleri doğrulanır; anlam ve hedef korunur.
Bir kullanıcı turu toplam üç Brave girişimi ve iki hedefli sorguyla sınırlıdır;
karar/taslak/inceleme en çok beş model çağrısı ve 180 saniye genel bütçe
kullanır. İptal tamamlanmadan yeni tur açılmaz; ek beş saniyede yalnız ilgili
sağlayıcı kapanabilir. Kalıcı günlük/aylık SearchBudget ayrıca uygulanır.

Araştırma konusu ve desteklenmiş iddialar konuşmaya bağlı RAM'dedir. Yeni
araştırma başladığında önceki iddialar yeni konuya güncel kanıt taşınmaz.
Yeni sohbet/açılış/kapanışta bağlam temizlenir. Kalıcı geçmişteki kaynak
bağlantıları mevcut mesaja bağlı depolama sözleşmesiyle korunur. Araştırma
kaynakları mevcut QML kartlarında görünür; sırf kaynak takip isteği yeni
arama gerektirmez. Yeni sekme/sağlayıcı veya model aracı açılmamıştır.

PageParser aside içindeki olgusal tabloları saklar; gezinme, script ve aktif
HTML çalıştırılmaz. Kaynak politikası snippet ile içerik alıntısını, canlı
okuma ile provider_extract'i, yayın ile tarama/erişim tarihini ayırır.
Kaynak içerik kopyaları sınırlı şingıl karşılaştırmasıyla gruplanır. Kimlik,
alıntı, sayı/tarih eşleşmesi ve anlam incelemesi yayımdan önce gerekir;
bunlar bir iddianın dünyada kesin doğru olduğunun biçimsel ispatı değildir.
AFAD/ekonomik olay zamanı gibi kapsanmayan kaynak türleri kabul edilmiş
sayılmaz. Gerçek eksikler RESEARCH_AUDIT_REPORT_2026-11-10.md içindedir.

## Kalıcı arayüz tasarım referansı — 2026-11-10

Kullanıcı tarafından sağlanan [design/jarvis-ui-reference.png](design/jarvis-ui-reference.png)
Yaver Linux'un kalıcı görsel referansıdır. Sol navigasyon, ayrı küre alanı,
koyu lacivert/cyan palet ve sağ sohbet yerleşimi bu görseli izler. Görseldeki
örnek kişi, saat, kota sayıları ve yenilenme tarihleri gerçek veri değildir;
arayüze sabit değer olarak taşınmaz. Sahte ataç/oylama gibi işlevsiz kontroller
eklenmez. Dar pencerede küre üstte küçülür; sohbet ve giriş alanı kullanılabilir
kalır. Portal/ses/mod izinleri tasarımdan bağımsız güvenlik sınırlarıdır.


## Referans görünümün bileşenleri — 2026-11-10

Theme.qml ortak görsel ölçüleri, LineIcon.qml yerel vektör ikonlarını yönetir.
OverviewPage mevcut Orb motorunu kullanır; kimlik dalgaları statiktir ve
ses çubukları yalnız gerçek giriş/çıkış seviyesine bağlıdır. ResearchStatus
model bağlantısını Controller'dan, Brave kullanımını BudgetStatus üzerinden
mevcut yerel sayaçtan okur. Okuma QThread'de salt okunur yapılır;
QFileSystemWatcher ve tek seferlik gün sınırı zamanlayıcısı kullanılır, ağ
sorgusu/polling veya kota rezervasyonu yapılmaz. Bilinmeyen durum uydurulmaz.
Arama hatası diğer ağ işlemlerinden ayrılarak gösterilir; mevcut araştırma
ve güvenlik kararları değişmez. Kaynaklar kapanışta temizlenir.


## 2026-11-11 — İki mod ve sohbetle sınırlı üst alan

Mode yalnız ADVICE/ROOT içerir. Preferences eski Temel seçimini Öneri'ye
aktarır ve bu geçişte otomatik açma iznini taşımadan kapatır. Mevcut Root
onayları ve kapalı yürütücüler değişmez. ConversationHeader, Genel Bakış'ta
ChatPanel içinde, diğer sayfalarda ortak Loader ile kullanılır; tek Root
onay penceresi korunur. Hata banner'ı yalnız ChatPanel sınırlarında çizilir.
Böylece orta kimlik sütunu üst kenara kadar uzanır; hata veya karşılama
metni küre üstüne taşmaz. Eski üç mod açıklamaları tarihsel bağlamdır.


## 2026-11-27 — Yerel Codex ajan çalışma zamanı (`dynamicTools` + `item/tool/call`)

Önceki özel çok turlu JSON ajan döngüsü (`agent/adaptive_loop.py`, `agent/planner.py`,
`agent/intent_context.py`, `agent/context_condenser.py`, `agent/loop_guard.py`) ve
ayrı araştırma orkestrasyonu (`network/research_session.py`, `network/research_pipeline.py`,
`network/evidence_gain.py`, `network/research_strategy.py`, `network/source_router.py`,
`network/shopping_research.py`, `network/publisher_references.py`) kaldırıldı.

Aktif mimari iki ince katmandan oluşur:

1. **İzole Codex Taşıyıcı (`providers/sandbox.py`, `providers/codex.py`):**
   - Tek kanonik `CodexProvider`, resmî `codex app-server` sürecini mevcut Bubblewrap
     kafesi içinde (`--unshare-all --cap-drop ALL --clearenv --setenv PATH /nonexistent`,
     29 yerleşik tehlikeli Codex özelliği kapalı) çalıştırır.
   - `dynamicTools` etkinleştirildiğinde yalnızca doğrulanmış kardeş statik ELF
     `codex-code-mode-host` `/codex-bin/` altına salt-okunur (`--ro-bind`) bağlanır.
   - Sunucudan gelen tüm istekler arasında **yalnızca** aktif `dynamicTools` thread'ine
     ait `item/tool/call` çağrıları Yaver ana makinesine iletilir; diğer tüm yerleşik
     onay/komut/dosya/MCP istekleri koşulsuz `-32601` ile reddedilir ve tur iptal edilir.
2. **Sağlayıcıdan Bağımsız Çalışma Zamanı ve Ana Makine Güvenlik Hattı (`agent/runtime.py`, `agent/codex_runtime.py`, `agent/service.py`, `controller.py`):**
   - `CodexAppServerRuntime`, `CapabilityRegistry` (`120` yetenek) üzerinden çekirdek
     araçları üst düzey, ikincil grupları ise ertelenmiş (`deferLoading: true`) ad alanları
     (`files_extra`, `system_extra`, `desktop_extra`, `documents`, `media`, `packages`,
     `kde`, `mcp`) olarak sunar. `Mode.ADVICE` altında tüm mutasyon araçları hem gizlenir
     hem yürütme anında reddedilir.
   - Her `item/tool/call` isteği 9 adımlı ana makine hattından geçer: (1) izin listesi,
     (2) aktif thread/tur sahipliği + monoton `turn_token` iptal yarış koruması,
     (3) JSON şema doğrulaması, (4) Kalıcı Güvenlik Anayasası, (5) `PermissionGate`,
     (6) karma/mod/sohbet/tur kilitli tek kullanımlık asenkron QML onay kartı,
     (7) sınırlı işçi havuzu yürütmesi, (8) `IndependentOutcomeVerifier`,
     (9) `UntrustedContent` karantinası + doğrulanmış `inputImage` dönüşü ve `TaskContextStore`
     kaynak/bulgu kaydı.
   - Doğal sohbet, canlı internet araştırması (`web_search="live"` + Yaver `web.*`/`research.*`
     araçları) ve çok adımlı yerel/masaüstü/tarayıcı görevleri tek `Controller.sendMessage()` →
     `CodexAppServerRuntime` akışında yürütülür; deterministik oturum kontrolleri, açık `/ara`
     komutu, hafıza rızası, ek dosya gizlilik kapısı, canlı ekran görme ve `#632` Polkit paket
     yönetimi kendi güvenlik sınırlarında korunur.


## 2026-11-27 — Faz 4.1–4.5 Mimari Sertleştirme ve Sağlayıcı Bağımsızlığı Hedef Mimarisi

Yaver Linux, tek muhakeme motoru ilkesini korurken tek sağlayıcıya bağımlılığı kaldıran ince bir çoklu-sağlayıcı çalışma zamanı katmanı uygular:

```mermaid
flowchart TD
    UI["Yaver PySide6 / QML Arayüzü"] --> CTRL["Controller (Tek Sohbet ve Onay Yüzeyi)"]
    CTRL --> RT["Ortak AgentRuntime Soyutlaması"]
    RT --> CODEX["Codex App Server Adaptörü (Bubblewrap + dynamicTools / koşullu MCP)"]
    RT --> ACP["Antigravity ACP Adaptörü (Resmî agy acp --stdio)"]
    CODEX --> SEC["Ortak Ana Makine Güvenlik Hattı (CapabilityRegistry, SafetyConstitution, PermissionGate, Tek Kullanımlık QML Onayı, IndependentOutcomeVerifier)"]
    ACP --> SEC
    SEC --> TOOLS["120 Kayıtlı Yetenek (D-Bus/CLI → Playwright → AT-SPI/computer-use-linux → Görsel Yedek)"]
    SEC --> MEM["Sertleştirilmiş SQLite Hafıza (WAL + FTS5 + Zamansal Geçerlilik + Güven Katmanları)"]
```

Temel değişmezler:
1. **Tek muhakeme motoru:** Aktif bir konuşmada ikinci bir özel ajan döngüsü veya rakip araştırma orkestratörü oluşturulmaz.
2. **Ortak güvenlik ve araç katmanı:** Hem Codex hem Antigravity ACP adaptörleri aynı `CapabilityRegistry`, `PermissionGate`, `SafetyConstitution`, Bubblewrap, Polkit, `IndependentOutcomeVerifier`, `Öneri`/`Root` modları ve tek kullanımlık QML onay kartlarını kullanır.
3. **Gizlilik-güvenli yerleşik arama ayrımı:** Bubblewrap ağ yalıtımı sağlayıcı tarafındaki yerleşik web aramasını (`web_search`) kontrol edemez. Hassas yerel bağlam, ek dosya veya gizlilik kısıtı içeren turlarda yerleşik `web_search` protokol düzeyinde `disabled` yapılır; karma yerel+web araştırması yalnızca `sanitize_external_query()` ile temizlenmiş ana makine araçları üzerinden yürütülür.
4. **Kullanıcı onaylı sağlayıcı geçişi:** Sağlayıcı kimlik bilgileri birbirinden yalıtılır, kimlik dosyaları okunmaz, sessiz sağlayıcı/hesap geçişi, otomatik hesap döndürme veya ücretli API fallback yapılmaz. Yarıda kesilen mutasyon işlemi gerçek sistem durumu doğrulanmadan tekrarlanmaz.
5. **Sabit çalışma zamanı sözleşmesi:** Kurulu Codex CLI sürümünün gerçek JSON şeması üzerinden uyumluluk/sözleşme testi yapılır ve SHA-256 doğrulamalı çalışma zamanı sürüm yöneticisi tasarımı korunur; kullanıcının küresel CLI kurulumu değiştirilmez.
6. **Yol haritası sınırı:** Faz 5 (`SKILL.md` + `systemd --user` otomasyonu + hibrit hafıza), Faz 6 (olay-güdümlü ekran anlama + belge + ileri ses), Faz 7 (Tailscale + Android PWA uzaktan erişim) ve Dağıtım yalnızca [ROADMAP.md](ROADMAP.md) içinde planlanmıştır; Faz 4 fiziksel ve VM kabulü tamamlanmadan uygulanmaz.


## 2026-11-27 — Faz 4.6 Genel Yetenek Kalitesi, Araç Zekâsı ve Sağlayıcı Paritesi Güncellemesi

- **Ortak Ayrıcalıksız Sistem İçgözlemi (`system_info.py` + `system.hardware_inventory`):** UI (`HardwarePage.qml`) ile sohbet araçları aynı `read_dmi_identity()` ve `collect_hardware_and_system_inventory()` toplayıcısını paylaşır. Ayrıcalıksız `/sys/class/dmi/id/` (anakart modeli+revizyonu, BIOS üretici/sürüm/tarih/UEFI), `/proc/cpuinfo` + `lscpu`, `lspci -nnk` + DRM, `psutil`, `lsblk`, `ip`, `wpctl`/`pactl`, `lsusb` ve temel sürücü paketleri alan bazlı kaynak/tazelik/belirsizlik bilgisiyle sunulur; `*_serial`, `product_uuid` ve `/etc/machine-id` asla okunmaz. Fiziksel RAM DIMM hızı/modülü gibi root gerektiren alanlar başarısızlık değil `requires_privileged_dmi` olarak dürüstçe raporlanır.
- **Genel Yazılım Envanteri ve Süreç Sahipliği (`packages.software_inventory`, `system.processes_inspect`):** `pacman -Qn/-Qm`, `flatpak` (yoksa dürüstçe taranamadı), XDG `.desktop` kategorileri (`pacman -Qo` çapraz eşleşmeli), sınırlı kullanıcı-yerel/AppImage kapsamı (`~/.local/bin`, `~/Applications`) ve çalışan yürütülebilirler birleştirilir; Arch `[epoch:]pkgver[-pkgrel]` sürümleri ham veriyi kaybetmeden üst akış sürümünden ayrıştırılır. Süreç incelemesi `PSS`/`USS`/`RSS`, `/proc/<pid>/cgroup` uygulama kapsamı, üst süreç ağacı, `.desktop` eşleşmesi ve sır-temizlenmiş komut satırıyla `python`/`node`/`java`/`webkit` süreçlerinin uygulama sahipliğini çıkarır.
- **Bubblewrap Yalıtımlı Antigravity ACP + Sıkı Telemetri Yalıtımı (`antigravity_acp.py`, `acp_runtime.py`, `jarvis_core_mcp.py`, `controller.py`):** `AntigravityAcpProvider`, `agy acp`'yi Bubblewrap (`--die-with-parent --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --bind <acp_cwd>`) içinde başlatarak ACP'nin dahili dosya/kabuk araçlarının kullanıcı çalışma alanını atlatmasını çekirdek montaj düzeyinde imkânsız kılar; tüm çalışma alanı okumaları ve onaylı mutasyonlar `jarvis-core-mcp` → `PermissionGate` → QML onay kartı → `IndependentOutcomeVerifier` hattından geçer. `YaverCoreMcpServer` kayıtları `(conversation_id, turn_id)` çiftine kilitlidir; `Controller._use_native_runtime()` hem `codex` hem `antigravity_acp` için ortak `AgentRuntime` hattını zorlar; `_conversation_had_sensitive_context` dolaylı takip turlarında yerleşik bulut aramasını kapalı tutar.
- **Kanıta Dayalı Araştırma ve Yapısal Hata Kurtarma (`web_research.py`, `codex_runtime.py`):** `research.ai_benchmarks` (mevcut `ArtificialAnalysisAdapter.fetch_snapshot` yeniden kullanımıyla) kesin model adları, adlandırılmış benchmark puanları (Artificial Analysis + Terminal-Bench 2.0), tarihler ve metodoloji ayrımı sunar; `classify_tool_error()` tüm araç hatalarını yapısal kategori ve güvenli alternatiflerle döner (`123` kayıtlı yetenek).


## 2026-11-27 — Faz 4.7 Genel Yetenek Tamlığı, Güvenli Metadata Erişimi, Sağlayıcı Yaşam Döngüsü ve Masaüstü Kararlılığı

- **Tek-Kaynaklı Sağlayıcı Durumu ve Süreç-Arası Yaşam Döngüsü (`controller.py`, `preferences.py`, `antigravity_acp.py`, `Main.qml`, `OverviewPage.qml`, `SettingsPage.qml`):** Tüm arayüz rozetleri `Controller.providerBadgeText` ve `providerConnectionState` tek kaynağına bağlanır (`ChatGPT bağlı`, `Gemini bağlı`, `OpenAI API bağlı`, `Bağlanıyor...`, `Bağlantı kapalı`). Sağlayıcı kimliği, model, akıl yürütme eforu (`codexEffort`/`acpEffort`/`openaiApiEffort`) ve `manualDisconnect` durumu kalıcı tutulur; yeni açılışta manuel olarak kesilmemiş son sağlayıcıya otomatik yeniden bağlanılır ve geçici ağ hatalarında en fazla 2 kez sınırlı yeniden deneme yapılır (kimlik/kota/ücretli API hatalarında döngüye girilmez).
- **Ayrıcalıksız Aygıt/Sürücü, SMART ve Metadata-Only Uygulama Depolama Katmanı (`system_info.py`, `agent/system_ops.py`, `agent/codex_runtime.py`):**
  - Ses ve USB aygıtlarında `/proc/asound/cards` + `/sys/class/sound/card*/device/driver` + `lsusb -t` ile gerçek çekirdek sürücü bağlamaları (`snd_hda_intel`, `snd-usb-audio`, `usbhid`) doğrulanır.
  - `system.storage_health` (`R0`) ayrıcalıksız UDisks2 D-Bus ve sysfs hwmon üzerinden NVMe/ATA sağlık verilerini seri numarası/WWN/NQN okumadan döner ve yalnızca root gerektiren sayaçları açıkça ayırır.
  - `system.app_storage_usage` (`R0`) çalışma alanı dışındaki uygulama dizinlerinin boyutunu dosya içeriği okumadan (`os.scandir`/`lstat`, `follow_symlinks=False`, hassas dizinler sert engelli) tek geçişte ölçer (`125` kayıtlı yetenek).
- **ACP Bubblewrap Kimlik Gizleme ve Test İzolasyonu (`providers/antigravity_acp.py`, `tests/test_phase44_desktop_consolidation.py`):** Bubblewrap kafesi `--ro-bind / /` ve `--tmpfs /tmp` yanında `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.kube`, `~/.codex`, `~/.pki`, `keyrings` ve `kwalletd` dizinlerini `--tmpfs` ile gizler ve hassas ortam değişkenlerini temizler. Sanal KWin masaüstü testleri canlı KDE oturum D-Bus'ına erişememesi için `dbus-run-session -- kwin_wayland --virtual --no-lockscreen --no-global-shortcuts --no-kactivities` içinde yürütülür.
- **Yol Haritası Genişletmesi ([ROADMAP.md](ROADMAP.md)):** Faz 5 Harici MCP Sunucu Yönetimi (Bölüm 3.4) ve Faz 8 Otonom Öğrenme ve Kendini Geliştirme (Bölüm 6, A–P) yalnızca planlı mimari olarak kaydedildi; Faz 4 fiziksel sahip kabulü tamamlanmadan uygulanmaz.

## 29 Kasım 2026 — Üç sağlayıcılı araç yürütme

OpenAI API sohbeti de ortak AgentRuntime üzerinden çalışır. Chat Completions işlev şemaları ve araç sonuçları süreç içinde Yaver Core'a bağlanır. Antigravity ACP aynı araç kapısını yetkili loopback MCP üzerinden, Codex kendi dinamik araç protokolü üzerinden kullanır. Ayrı bir araç yürütücüsü veya ikinci bir muhakeme modeli eklenmedi. Kayıtlı yeteneklerin moda göre erişimi aynı. Protokole özgü önbellek, akış ve barındırılan arama davranışları sağlayıcıya göre değişir.

Haber sunumu tarihli makale kanıtını kaynak kartıyla eşler. RSS ve doğrudan sayfa okuması, arama ipucundan farklı kaynak türleri olarak kaydedilir. Kaynak zamanı Europe/Istanbul ile sunulur. Tanınan genel gündem isteğinde mevcut haber aracı konu ve adet bilgisiyle yönlendirilir. Yöntem kısıtları ve doğrulanmış görev bağlamı takip turlarında korunur. Ölçümler ve açık üretim kabul adımları [Evren denetiminde](EVREN_AUDIT_REPORT.md).

### 29 Kasım 2026 · Yerel yönlendirme ve sonuca bağlı yürütme

Sohbet ve ses aynı ön yönlendirmeyi kullanır. Eski yerel eylem kataloğundaki salt okunur işlemler, sınırlı hesaplama ve tarih işlemleri sağlayıcıdan önce işlenir. Açık `/yerel yetenek.adı {"parametre":"değer"}` komutu kayıtlı yerel salt okunur yeteneği ortak şema, mod ve yürütücü üzerinden çalıştırır. Çok adımlı ve semantik görevler ortak model hattını kullanmaya devam eder. Gizli beklemeden sonra bağlantı gerektiren ilk komut ayrılmış oturumu yeniden açar.

Bağımsız RSS toplayıcı pencere gizliyken de etkin ayarlarına göre çalışır. Doğrudan genel gündem isteği aynı SQLite deposundan sunulur. Kayıt yoksa izinli kamu akışlarının mevcut okuyucusu kullanılır. Kaynaklar ve zaman aralıkları ortak sunum yolunda biçimlenir. Analiz, belirli makale araştırması ve belge talepleri ayrı araştırma yürütmesinde kalır.

Paket önizlemesi ve tamamlanma sinyali işlem kimliğiyle eşleştirilir. Model aracına başarı ancak terminal paket sonucu ve güncel kurulum sorgusu ikisi de doğrulandığında döner. PDF hedef dizininde geçici dosya olarak oluşturulur, tekrar okunur ve doğrulanınca yayımlanır. Uyandırma sözü yerel ses yolunu etkinleştirir. Ses çıkışında elle seçilmiş hedef önceliklidir, otomatik seçimde güncel PipeWire varsayılanı okunur.

### 30 Kasım 2026 · Özel masaüstü uygulaması

Root modunda güvenli Python testi her seferinde ayrı onay istemez. Ana betik ve açıkça seçilmiş yardımcı kaynaklar SHA-256 ile sabitlenir. Geliştirme sırasında yalnız aynı konuşmanın yeni ve değişmemiş dosyası karmaya bağlı atomik revizyon aracıyla düzeltilebilir. `desktop.open_path`, çalışma alanı içindeki Python betiğini veya tek Python dosyası gösteren başlatıcıyı Xwayland ile özel bir pencere olarak sunar. Uygulamanın gördüğü X11 yuvası özel oturuma aittir. Ana Wayland yuvasına yalnız eşlik eden Xwayland süreci bağlanır. Veri kontrollü kapanışta ayrı dizine kaydedilir. Açık pencere, GUI davranışı ve veri kalıcılığı ayrı sonuçlardır.
