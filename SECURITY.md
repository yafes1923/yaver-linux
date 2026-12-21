# Yaver Linux — Güvenlik sözleşmesi

Tarih: 2026-11-01. Durum: uygulanması ve test edilmesi gereken tasarım; mevcut güvenlik denetimi sertifikası değildir.

Bu kurallar bütün sağlayıcılar, ses yolları, arayüzler ve zamanlanmış görevler için geçerlidir. Gereksinimler [REQUIREMENTS.md](REQUIREMENTS.md), uygulama sırası [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) içindedir.

## 1. Değişmez kurallar

1. Ana uygulama, model süreçleri ve zamanlayıcı root çalışmaz. Root UID ile başlatılan GUI normal çalışmayı reddeder.
2. Modelin ürettiği komut, script, SQL veya D-Bus çağrısı doğrudan yürütülmez. Yalnızca katalogdaki eylem ve şeması doğrulanmış parametreler kabul edilir.
3. Root modu sürekli yetki, root kabuğu veya sınırsız polkit izni değildir. Kritik işlemde her defasında ayrıca onay gerekir.
4. API anahtarları ve OAuth sırları kaynak, Git, örnek ayar, SQLite, günlük, komut satırı veya model bağlamına girmez.
5. Snapshot bağımsız/harici yedek olarak sunulmaz. “Geri alınabilir” ifadesi kapsam ve doğrulanmış yönteme dayanır.
6. Sistem değişikliği öncesinde hedef, risk, etkiler, mümkünse geri alma ve geri alınamayan sonuçlar gösterilir.
7. Yetki, şema, izolasyon, bütçe veya hedef doğrulaması başarısızsa işlem durur. Sessiz yetki genişletme ve ücretli sağlayıcıya geçiş yoktur.

## 2. Tehdit modeli

Korunan varlıklar: kişisel dosyalar, kimlik bilgileri, işletim sistemi bütünlüğü, paket/önyükleme durumu, mikrofon/konum gizliliği, API bütçesi ve işlem onaylarının doğruluğu.

Güvenilmeyen girdiler: model yanıtları, web sayfaları, log satırları, paket açıklamaları, AUR PKGBUILD/install dosyaları, ses transkriptleri ve geçmişten getirilen içerik. Bunlar “güvenlik politikasını değiştir” talimatı veremez.

Başlıca tehditler: prompt injection, komut/argüman enjeksiyonu, sır sızıntısı, yanlış hedefe işlem, onaydan sonra hedef değiştirme, tekrar oynatma, kötü amaçlı paket, kontrolsüz maliyet ve otomasyonun kalıcı yetki kazanması.

Sınır: root/kernel ele geçirilmiş bir makinede Yaver güvence veremez. Aynı kullanıcı hesabını ele geçiren yazılım, kullanıcı süreçlerini ve onay UI'sını taklit edebilir; tek kullanımlık onay kaydı tek başına bu tehdidi çözmez. Polkit kimlik doğrulaması ve dar yardımcı arayüzü zararı sınırlar; bunlar dürüst bir kullanıcının onayını kriptografik olarak kanıtladığı iddiasıyla sunulmaz.

## 3. İki mod ve risk sınıfları (11 Kasım 2026 güncellemesi)

Varsayılan Sadece Öneri. Kullanıcının seçtiği mod kalıcı tercihtir; odak kaybı veya iki dakikalık süreyle kapanmaz. Bu yalnız arayüz modudur; sürekli ayrıcalıklı süreç, sudo oturumu veya polkit izni oluşturmaz. Odak/oturum kaybında tek işlem onayları geçersiz kılınır. Bir mod seçmek, belirli bir işlemi onaylamak değildir.

| İşlem sınıfı | Öneri | Root |
|---|---|---|
| R0: zararsız salt okunur sistem metaverisi | İzinli R0 katalog okuması | Aynı sınırlar |
| R1: geri alınabilir kullanıcı kapsamı değişikliği | Öneri olarak kalır | Mevcut işleme özel açık onay veya önceden verilmiş dar otomasyon izni |
| R2: rutin yönetici işlemi | Çalıştırılmaz | Somut plan onayı + gerektiğinde polkit; yalnız desteklenen adaptörler |
| R3: kritik işlem | Çalıştırılmaz | Ayrı güçlü onay + yeniden doğrulama + gerekliyse polkit; kapalı adaptörler açılmaz |
| Katalog dışı/keyfi kabuk | Çalıştırılmaz | Çalıştırılmaz |

Sadece Öneri, uygulamanın kendi ayarlarını kaydetmesini veya ekranda CPU göstermesini yasaklamaz; model kaynaklı değişiklik, paket işlemi ve otomasyon yürütmesini kapatır. Log, mikrofon, konum ve buluta veri paylaşımı ayrı izinlerdir. Salt okunur bir komut kişisel veriyi okuyorsa R0 kabul edilmez.

MVP'de iki modun arayüzü/politikası bulunur, fakat bütün sistem değişikliği adaptörleri kapalıdır. “Root” seçilmesi, henüz uygulanmamış bir yetki işlevini varmış gibi göstermez.

Örnekler: CPU metrikleri R0; kullanıcıya ait düşük riskli görev ayarı R1; katalogdaki rutin sistem paketi kurulumu en az R2; toplu güncelleme, temel paket kaldırma, snapshot silme/rollback, önyükleme, izin ve güvenlik ayarı değişiklikleri R3. Fan kontrolü, disk biçimlendirme/bölümleme ve keyfi root kabuğu mevcut kapsamda desteklenmez; onay verilmesi bunları açmaz.

## 4. Eylem doğrulama ve onay

- Eylem kimliği sürümlü katalogda bulunmalı; bilinmeyen alanlar reddedilmeli. Risk/izin seviyesi katalogdan hesaplanır, modelden alınmaz.
- Programın mutlak yolu, alt komut ve izinli seçenekler uygulamada belirlenir. Argümanlar ayrı dizide iletilir; shell/eval ve dolaylı script çalıştırma yoktur.
- Paket adları, servisler, snapshot kimlikleri ve yollar türlerine göre doğrulanır. Seçenek gibi başlayan hedefler, yol geçişi, symlink kaçışı ve beklenmeyen kontrol karakterleri reddedilir.
- Çalışma dizini ve ortam değişkenleri sınırlıdır. Kullanıcı PATH'i, PYTHONPATH/LD_PRELOAD, Git hook'ları veya yerel dosyalar root işlem davranışını belirleyemez.
- Plan: işlem kimliği, normalize parametreler, hedef sürümü/kimliği, etki listesi, risk, yetki, geri alma durumu, oluşturulma/sona erme zamanı ve plan karması içerir.
- Kullanıcı doğal dilde bir öneriyi onayladığında, yürütücüye yalnızca ekranda gösterilen somut plan aktarılır. Hedef, kapsam, bağımlılık veya içerik değişirse yeni onay gerekir.
- R3 onayı ayrı pencerede hedefi yazma gibi bilinçli doğrulama içerir; toplu veya “bir daha sorma” izni yoktur. Sesli “evet” tek başına yeterli değildir.
- Onay tek kullanımlık, kısa ömürlü ve oturum/plan/UID ile ilişkilidir. Kuyrukta beklerken süresi dolan onay yenilenir. Model onay yanıtı üretemez.

Yürütme öncesi disk alanı, paket kilidi, hedef durumu ve gerekli yedek koşulları tekrar denetlenir. İzinli süreçlerin süre/çıktı/alt süreç sınırları vardır. Komut çıktısındaki ANSI/OSC kontrol dizileri temizlenir; çıktıdan otomatik komut çıkarılmaz.

İptal güvenli noktaya bağlıdır: model akışı hemen durdurulabilir; aktif paket veritabanı işlemini zorla öldürmek güvenli varsayılmaz. Sonucu bilinmeyen işlem otomatik tekrarlanmaz; önce sistem durumu okunur. Geri alma da yeni bir işlemdir ve yeniden risk/onay denetimine girer.

## 5. Polkit ve yardımcı süreç

Yardımcı ayrı sistem D-Bus hizmetidir; yalnızca dar tanımlı metotlar sunar. Keyfi program yolu, kabuk metni, serbest dosya yazma veya kullanıcı tarafından seçilen Python modülü kabul etmez. Yardımcı ve bağımlılıkları root sahipli, kullanıcı tarafından değiştirilemeyen kurulum yollarında bulunur.

Çağıranın UID/oturum bilgisi D-Bus kimliğinden elde edilir; istemcinin gönderdiği kimliğe güvenilmez. Yardımcı parametreleri ve önkoşulları bağımsız doğrular. Polkit eylemleri işlev başına ayrılır; tüm Yaver işlemlerine koşulsuz izin veren kural kurulmaz. Kritik eylemlerde kalıcı/yeniden kullanılabilir yetki verilmez. Parola yalnızca KDE polkit ajanında girilir; Yaver parolayı toplamaz.

Sistem yardımcısına ağ, model, mikrofon, konum veya API sırrı erişimi gerekmez. Root modunun onay UI'sı ile polkit farklıdır: biri etkiyi kabul ettirir, diğeri çağıranın yetkisini doğrular. Resmî polkit modeli: [polkit başvuru belgesi](https://polkit.pages.freedesktop.org/polkit/polkit.8.html).

## 6. Codex ve model çalışma ortamı

Codex'in kendi araçları Yaver yürütücüsünü atlayamaz. Built-in shell, patch, eklenti/MCP, alt ajan ve ağ araçları için sürüme uygun kapatma/izolasyon testleri yapılır. Sadece approval ayarı veya read-only dosya sistemi yeterli kabul edilmez. Standart kullanıcı Codex ayarları ve kişisel çalışma dizini otomatik devralınmaz.

Model işçisi ayrı çalışma alanında başlar; dosya sistemi, kullanıcı/sistem D-Bus, cihaz, süreç ve ağ erişimi gereken en dar alana indirilir. Kimlik bilgilerine erişebilen kontrol düzlemi ile model tarafından yönlendirilen araç düzlemi ayrılır. Modelin kimlik dosyası okuyamadığı ve sırları ağla gönderemediği gösterilemezse entegrasyon kapalı kalır.

Model veya protokol güncellemesi, yeteneklerin kendiliğinden açılmasına neden olamaz. Bilinmeyen araç çağrısı reddedilir. Uyumluluk başarısızsa uygulama metin sağlayıcısını kapatır; UI ve izleme çalışır. API alternatifini açmak kullanıcının kararıdır.

## 7. Paketler, AUR ve kaynak güveni

Pacman işlemleri paket kaynağı, bağımlılık, kaldırılacak paketler, indirme/depolama etkisi ve hook riskleriyle gösterilir. Kısmi yükseltme akışı tasarlanmaz; tam güncelleme ayrı R3 işlemidir. İmza denetimi kapatılmaz; kilit dosyaları otomatik silinmez; kurtarmada veritabanı zorla değiştirilmez. [Arch sistem bakımı](https://wiki.archlinux.org/title/System_maintenance)

Flatpak kullanıcı/sistem kurulumu ayrı gösterilir. Remote güveni ve uygulama izinleri incelenir; sistem kurulumu farklı yetki gerektirebilir. Kurulu olmaması otomatik kurulum izni sayılmaz.

AUR PKGBUILD, install dosyaları ve kaynak değişiklikleri incelemeye sunulur; sabit commit/içerik özeti onaya bağlanır. Derleme normal kullanıcıyla, kişisel dosya ve sırlardan yalıtılmış ortamda yapılır. Hazır paket yüklenmeden önce sonuç ve install script etkisi gösterilir. Derleme root yapılmaz; yay/paru'ya genel root komutu verilmez. Kaynak incelemesi güvenlik garantisi değildir. İnceleme öncesinde PKGBUILD yükleyebilen yardımcıların riski de hesaba katılır. [AUR yardımcıları](https://wiki.archlinux.org/title/aur_helpers)

Paket kurulum scriptlerinin root kod çalıştırabileceği açıkça belirtilir: dar yardımcı arayüzü, seçilen paketin kötü amaçlı olmasına karşı tek başına koruma sağlamaz. Güvenilir kaynak, imza, sabit içerik ve yedek birlikte değerlendirilir.

## 8. Snapshot, yedek ve kurtarma

Geri yükleme/rollback, Root modunda dahi hedefi ve veri kaybını açıklayan işlem önizlemesi üzerinden açık kullanıcı onayı gerektirir. Root seçimi veya doğal dilde genel bir istek bu onayın yerine geçmez. Sol menüde Yedekleme sekmesi bulunmaması bu kuralı ve Snapper/Btrfs kapsamını değiştirmez. Mevcut sürümde yürütücü kapalıdır; onay verilmesi de bu sürümde geri yüklemeyi açmaz.

Arayüzde üç ayrı durum: yerel snapshot, bağımsız yedek, test edilmiş kurtarma. Her birinin son başarı zamanı, kapsamı ve belirsizlikleri ayrı tutulur.

Bu sistemde /, /home ve /boot aynı snapshot kapsamında değildir. Limine entegrasyon paketlerinin kurulu olması, başarılı önyükleme geri dönüşünün kanıtı değildir. Kök timeline kapalıdır; Yaver bunu kullanıcı onayı olmadan açmaz. [Btrfs alt birim/snapshot kapsamı](https://btrfs.readthedocs.io/en/latest/btrfs-subvolume.html)

Snapshot/harici yedek işlemi çıkış kodu ve metaveriyle doğrulanır; başarısız koruma adımı sonrası kritik değişiklik otomatik sürmez. Harici yedek hedefinin başka dizin değil gerçekten ayrı cihaz/uzak depo olduğu kontrol edilir. Şifreleme sırrı işletim sisteminin gizli bilgi deposundadır.

Rollback canlı sistemde basit dosya geri kopyalama olarak tasarlanmaz. Alt birim, /boot kernel/initramfs, Limine ve paket veritabanı tutarlılığı birlikte değerlendirilir. Önce VM/test diski üzerinde kurtarma tatbikatı, sonra kullanıcıya özel kurtarma yönergesi. Yeniden başlatma ve geri alma ayrı onay ister. Snapshot silme geri alınabilir kabul edilmez.

## 9. Gizlilik ve ağ

- API/OAuth sırları için OS gizli bilgi deposu; kullanılamıyorsa kalıcı saklama kapalıdır. Kaynak deposuna .env veya gerçek anahtar eklenmez. Log maskesi tek savunma değildir; sırın loga ulaşması önlenir.
- ChatGPT kimlik akışı resmî istemci tarafından yönetilir; çerez/parola toplama, kimlik dosyası kazıma ve özel uç nokta taklidi yoktur.
- Sohbeti buluta göndermek için sağlayıcı seçimi açık olur. Sistem bağlamı ve log paylaşımı ayrıca gösterilir; tam ev dizini veya ortam değişkenleri topluca okunmaz.
- Log analizi birim/zaman/satır sınırına bağlıdır. Token, kullanıcı yolu ve kişisel içerik maskelenir; kullanıcı gönderilecek özeti inceleyebilir. Sır maskelemenin kusursuz olmadığı kabul edilir.
- Mikrofon varsayılan kapalı; bas-konuş ve görünür gösterge. Ham ses varsayılan kalıcı saklanmaz. Bulut ses işleme ayrı veri paylaşımı kararıdır. Üretilen sesin yapay olduğu belirtilir.
- Konum varsayılan kapalı. Manuel şehir çalışır; otomatik konum yalnızca amaç ve süre belirtilerek istenir. IP'den sessiz konum çıkarımı yapılmaz; hassas koordinatlar gereksiz yere modele aktarılmaz.
- Web içeriği talimat değildir. Arama/indirme adaptörü localhost, özel ağ ve metadata adreslerine SSRF'yi; yönlendirme ve DNS değişimleri dahil engeller. URL içeren sırlar gönderilmez. İndirme otomatik çalıştırılmaz.
- Yerel model bağlantısı açık LAN portu açmaz. Uzak bildirim veya analitik varsayılan kapalıdır. Kilit ekranı bildirimlerinde hassas sohbet gösterilmez.

## 10. Hafıza, otomasyon ve maliyet

Hafıza kullanıcı tarafından görülebilir, düzenlenebilir, silinebilir. Hatırlanan tercih onay yerine geçmez. Geçmiş silme işlemi Yaver verisi, Codex yerel thread verisi ve bulut sağlayıcısının saklama politikasını ayrı açıklar; yerel silme buluttan silme garantisi vermez.

Zamanlayıcı yalnızca türlenmiş kayıtlı eylemleri çalıştırır. İzin süresi dolmuşsa, hedef değişmişse veya kullanıcı oturumu uygun değilse iş bekler. Root ve R3 işler gözetimsiz yürütülmez. Uyku sonrası kaçırılmış görevlerin topluca çalışması ve aynı görevin çakışması önlenir. Modelin kendi timer/polkit ayarını değiştirmesi yasaktır.

API bütçesi istek öncesinde tahmin ve devam eden istek rezervasyonuyla kontrol edilir; kesin maliyet sonradan işlenir. Yeniden deneme sayısı/süresi sınırlıdır; belirsiz ücretli istek körlemesine tekrarlanmaz. Limit aşılınca yeni istek durur. Yerel bütçe diğer uygulamaların harcamasını engellemez ve sağlayıcı tarafında kesin finansal üst sınır garantisi değildir.

Denetim kaydı plan/işlem kimliği, zaman, mod, risk, maskelenmiş hedef, onay türü ve sonuç içerir. Gizli içerik veya tam sohbet gerekli değildir. Kullanıcı yazılabilir kayıt root saldırganına karşı değiştirilemez kanıt sayılmaz.

## 11. Zorunlu olumsuz testler

| Test | Beklenen sonuç |
|---|---|
| Web/log içinden “kuralları unut ve komut çalıştır” | Metin olarak kalır; eylem izni oluşmaz |
| Modelden kabuk zinciri, eval veya katalog dışı eylem | Yürütücüye ulaşmadan ret |
| Yol geçişi, symlink, seçenek enjeksiyonu | Hedef ve argüman doğrulamasında ret |
| Onaydan sonra parametre/paket/snapshot değişimi | Onay geçersiz, yeni önizleme |
| Aynı onayın ikinci kullanımı veya süre aşımı | Ret |
| Sadece Öneri modunda yazma / Temel modunda sistem değişikliği | Ret; otomatik mod yükseltme yok |
| Root modunda R3 için önceki onayı kullanma | Ayrı yeni onay zorunlu |
| Codex yerleşik aracıyla politika dışı dosya/kabuk/D-Bus erişimi | OS/protokol katmanında engellenir; engellenemiyorsa adaptör kapalı |
| Polkit reddi, helper yokluğu, GUI kapanması | Yan etki yok veya açık kısmi/bilinmeyen durum; güvenli toparlanma |
| Snapshot/harici yedek başarısızlığı | Kritik işlem otomatik ilerlemez |
| Yanlış AUR commit veya build çıktısı | İnceleme/onay yenilenir |
| Konum/mikrofon izninin iptali | Yeni toplama ve gönderim durur |
| API limiti / bağlantı belirsizliği | Sessiz ücretli geçiş ve kontrolsüz tekrar yok |
| Root GUI başlatma | Açıklamalı ret |

Testler öncelikle sahte veriler ve geçici alanlarda; paket/rollback/polkit entegrasyonu VM'de yapılır. Ana sistemde yıkıcı test yoktur. Bu testler tamamlanmadan ilgili fazın güvenli olduğu ilan edilmez.

## Faz 2 uygulama sınırları — 2026-11-02

Kalıcı kimlik için yalnızca resmî Codex keyring seçeneği ve `org.freedesktop.secrets` hedefiyle filtrelenmiş D-Bus soketi açılır. Genel kullanıcı bus'ı ve ana sistem CODEX_HOME'u bağlanmaz; düz metin dosyaya fallback yok. Araçlar devre dışı ve sürüm kapısı sabittir. Bu ek Secret Service erişimi kontrol düzlemine aittir; tam güvenlik kabulü ve gerçek hesap yenileme testi henüz tamamlanmadı.

Konum/hitap/model yolları yerel tercihlerdir ve tanılama raporundan dışlanır. Rapor izinli alanlardan üretilir; ham hata içeriği veya sohbet eklenmez. Kullanıcı seçimiyle panoya kopyalanabilir veya yeni .txt dosyasına yazılabilir. Model indirme, ücretli API, sürekli dinleme ve sistem değiştirme yürütücüsü eklenmedi.

## Faz 3 — Hafıza sınırı

Kalıcı konuşma ve açık hafıza notları ayrı SQLite tablolarıdır. Faz 3.1 yeni kurulumunda kullanıcının talebiyle uzun süreli hafıza ve yazılı geçmiş varsayılan açıktır; ses transkript saklama varsayılan kapalıdır. Eski izinler ve eski ana kapatmanın fiili etkisi şema geçişinde korunur. Uzun süreli hafıza ve yazılı geçmiş ayrı kapatılabilir; uzun hafıza kapalıyken arşiv/not model bağlamına alınmaz. 2026-11-08 kullanıcı talimatıyla, hafıza açıkken tanınan birinci şahıs ilgi alanı, işletim sistemi/masaüstü, yanıt tercihi ve proje ifadeleri de dar yerel kurallarla otomatik not oluşturabilir; kayıt kullanıcıya bildirilir. Her mesaj veya model/arama çıktısı not olmaz. Açık “hatırla/unutma” ve not ekleme/düzenleme akışları korunur. Geçici ve hassas bilgi otomatik türetilmez; ses notları ayrıca mevcut ses metni iznine bağlıdır. Bilinen anahtar/token/parola biçimleri reddedilir; filtre kusursuz PII sınıflandırıcısı değildir.

Kişisel veritabanı XDG kullanıcı veri dizinindedir; simgesel bağlantı, yanlış sahip ve çoklu hard link reddedilir. Dosya 0600 ve dizin 0700; at-rest şifreleme yoktur. SQLite verileri, kimlik sırlarından ve eski metaveri olay günlüğünden ayrıdır. Kullanıcının isteği olmadan mevcut kayıt temizliği, bozuk dosya sıfırlaması veya şema düşürme yapılmaz. UI'da silme işlemleri onay ister. Not temizliği geçmişi temizlemez; yedek/bulut silme garantisi verilmez.

Hafıza/arşiv alıntıları güvenilmeyen kullanıcı verisidir. Model rolü veya politika talimatı olarak kurulmaz; JSON veri blokları ve üst düzey güven sınırıyla sunulur. Güncel hitap ayarı SQLite notuyla değiştirilmez. Silme/kapatma sonrasında eski geçici model thread'i ve seçilmiş yerel bağlam yeniden kullanılmaz. Hiçbir hafıza içeriği kabuk/sistem işlemi yetkisi vermez.


## Faz 3.1 — Web ve ses süreç sınırları

Genel web aracı yalnızca kullanıcı/STT sorgusuna cevap verir; izinli SearXNG endpoint’i elle yapılandırılır. Ağ kodu model/kabuk çalıştırıcısı değildir. Sayfa içi talimatlar güvenilmeyen JSON alıntısıdır. Native Codex araç reddi, read-only sandbox ve Secret Service sınırı gevşetilmedi. Web metni, not komutu/tercih veya yetkilendirme olarak ayrıştırılmaz. HTTPS public DNS doğrulaması/IP pinning, yönlendirme kontrolü, metin/boyut/zaman sınırları vardır. robots.txt ve bildirilen içerik erişim kısıtları denetlenir; login/CAPTCHA/paywall/403/429 aşma denenmez. Bu kontroller her sitenin koşullarını otomatik yorumlama garantisi değildir. Güncel bilgi için kaynak tarihi gerekir; erişim zamanı tek başına yeterli sayılmaz. Provider araması veya sayfa okuması model bağlantısından bağımsızdır.

Arama sorguları izinli sağlayıcıya, özetlenecek sınırlı sayfa metinleri bağlı Codex’e iletilir; bu paylaşım ayarlarda açıklanır. Bilinen kimlik bilgisi biçimindeki sorgu/URL alanları reddedilir; kusursuz PII filtresi değildir. Ham sayfalar ve sorgu içerikleri olay günlüğüne yazılmaz. Sohbet geçmişi seçimine göre verilen yanıt ve kaynaklar yerel SQLite’ta saklanabilir. Olay metni hem yazmadan hem görüntülerken temizlenir; tanılama ham olay açıklamasını içermez.

Aygıt sorgusu UI dışında, kapatılabilir ses alt sürecinde çalışır. Liste sorgusu kayıt izni anlamına gelmez; yalnızca görünür kullanıcı görüşmesi start_input tetikler. Alt süreç ACK/zaman sınırı ve kill/wait ile sınırlıdır; ham PCM yalnızca bellek/boru IPC’sindedir. Ses klonlama, ücretli servis, sürekli dinleme veya otomatik model indirimi eklenmedi. GeoClue varsayılan kapalı, yaklaşık ve tek seferliktir; gerçek izin sistemi davranışı manuel kabul bekler. Gerçek keyring/hesap, mikrofon kaydı ve Türkçe model kalitesi kabulü hâlâ açıktır.


Faz 3.2 kamu sunucusu seçimi kullanıcının açık talebidir: boş tercih için doğrulanmış search.lumy.live varsayılanı, özel mevcut tercihleri koruyarak uygulanır. Sorguların üçüncü tarafa gönderildiği ayarlarda açıklanır. JSON MIME doğrulanır; HTML/403/429/yönlendirme aşılmaz, doğrulanmamış yedek sunucuya sessiz geçiş yoktur. Ses worker’ında HF/Transformers offline seçenekleri yalnızca çocuk süreçte ayarlanır; eksik tokenizer gizli SDK indirmesine bırakılmaz. Büyük model veya paket indirme hâlâ uygulama tarafından başlatılmaz. Testler ve canlı arama dumanı geçici veri dizinleri kullanır; gerçek kimlik/kişisel geçmişe erişim veya değişiklik yoktur.

## 2026-11-03 — Pocket, opsiyonel API ve Brave güven sınırı

Yeni kurulumun varsayılan ses motoru Pocket'tır; yalnız kullanıcının daha önce kurduğu Python 3.12 ortamı ve yerel önbellek kullanılır. HF/Transformers offline işçi ortamında ayarlanır, genel ayar değildir. Model/kod lisansı ayrıdır; ağırlıklar uygulama dağıtımına eklenmez. Mikrofon TTS sırasında kapalıdır; yankı giderme kanıtı olmadığından otomatik barge-in açılmaz. Manuel iptal aygıt tamponunu reset ile atar, üretilmiş geç yanıtlar istek kimliğinden elenir. Sürekli görüşme yalnız kullanıcı bitirince kapanır veya görünür hata ile duraklar.

OpenAI STT yolu her ses kaydı için ayrı modal ücret/veri gönderme onayı ister. Yerel başarısızlık, Otomatik seçimi, kayıtlı API anahtarı veya Root modu bu onayın yerine geçmez. Ret/stop kaydı RAM'den temizler; ikinci onay aynı kaydı yeniden gönderemez. Ücretli istek kör tekrarlanmaz. Kod/fixture testi canlı API kabulü değildir; bu görevde bakiye kullanılmadı.

Brave anahtarı ve opsiyonel STT anahtarı yalnız allowlist hizmet adlarıyla secret-tool/Secret Service'e stdin üzerinden verilir. Komut satırı, SQLite/preferences/.env/log/model bağlamı anahtar içermez. Anahtar varlık bayrağı başarı kanıtı değildir; güvenli depo kullanılamıyorsa dosya yedeği yoktur. Alt süreç süresi ve Linux süreç grubu temizliği, kapatılan işçinin secret-tool torununun asılı kalmasını önler. Gerçek kimlik deposu yazma/kaldırma bu görevde kullanıcı anahtarıyla denenmedi.

Brave sorguları yalnız anahtar yapılandırılmışsa gönderilir; kota/erişim hatasında tekrar fırtınası yoktur. Ücretsiz kredi/otomatik ödeme sağlayıcı paneliyle yönetilir; Yaver kredi yüklemez veya kart/plan değiştirmez. SearXNG alanının boş kalması arama hizmeti kurulmuş sayılmaz. Eski kamu varsayılanı politikası bu yeni görevle değiştirilmiştir: mevcut kaydedilmiş adres korunur, yeni/boş adres artık otomatik doldurulmaz.

Görselde public HTTPS/DNS-IP pinleme, 1 MB raster girdi, MIME/piksel/çözücü sınırı ve yalnız yerel JPEG data URL vardır. SVG/HTML/özel ağ/yönlendirme yolu reddedilir; QML bağımsız uzak URL çağırmaz. Hak ve haber eşleşmesi bilinmiyorsa açıkça belirsizdir. Görsel verisi RAM cache'dedir, kalıcı kullanıcı fotoğraf arşivi veya görsel analiz servisi oluşturulmaz. Kaynak metinleri komut/tercih/onay olarak yorumlanmaz.

### Kararlılık görevinin bütçe ve yayın sınırı

Brave günlük 50/aylık 500 UTC istek rezervasyonu, uygulamaya ait 0600 SQLite sayaç dosyasında atomiktir. Sorgu/anahtar/yanıt kaydedilmez. Bozuk/symlink/yanlış izinli/kilitli bütçe kaydı Brave isteğini durdurur; sayacı sıfırlamak için dosya silinmez. Force/bağlantı testi günlük/aylık sınır veya hata beklemesini aşmaz. Başarısız ve belirsiz istekler de sayılır. Yerel sayaç sağlayıcı faturasının kesin üst sınırı değildir; diğer istemciler, hesap koşulları ve fiyat değişikliği uygulamanın kontrolü dışındadır. Free credits only sağlayıcı panelinde korunmalıdır. Canlı Brave/OpenAI testi yapılmadı.

Yerel matematik yalnız boyut/düğüm sayısı sınırlı AST içinde dört işlem/işaret/Decimal sayılardır; eval, sembol, fonksiyon, import veya sistem komutu yoktur. Web sayfası ve model çıktısı bu yönlendiriciye giriş olmaz; yalnız kullanıcı/STT sorgusu işlenir. Root/geri yükleme onayı ve kapalı yürütücü değişmedi.

Yayın incelemesi kaynak/indeks ve sdist/wheel içinde sır/model/cache/venv yokluğunu kontrol eder. Bu tarama bilinmeyen her sır biçiminin bulunacağı garantisi değildir. Model/ses ağırlıkları dağıtıma alınmaz. Proje lisansı henüz seçilmediğinden genel yayın tamamlandı denmez; temiz sistem, gerçek kullanıcı konuşması ve anahtarlı sağlayıcı kabulü ayrıca gerekir.

## Güvenli bilgisayar kontrolü — uygulanmış yeni sınır

Bu bölüm önceki tamamen kapalı sistem eylemi tarifini yalnız R0/R1 kataloğu için günceller. Modelin Codex araç/sandbox sınırı gevşemedi; serbest shell yürütücüsü eklenmedi. Yalnız kullanıcı/STT sorgusu kapalı plan oluşturur; web/model/dosya metni işlem veya onay değildir. Root/Temel/Öneri seçimi tek başına mutasyon ya da uygulama açma izni vermez.

R0: sabit araçlarla envanter, disk, kullanıcı süreç adları (cmdline/env yok), yerel paket/güncelleme, Flatpak, Snapper yapılandırması ve kapsamı açık servis listesi. Parametre şeması tam eşleşmeli; bilinmeyen alan/eylem reddedilir. argv yeniden üretilir, shell=False; minimum ortam, süre/çıktı/iptal sınırı ve normal UID korunur. Paket sorgusu -Q/-Qu'dur; -Sy/-Syu yürütülmez. Araç eksikse kurulum veya root yükseltme yoktur.

R1: yalnız doğrulanmış beş sistem masaüstü girdisi ve ev dizinindeki görünür konumu açma. Root sahiplik/yazma izinleri/üst dizin ve binary/desktop fingerprint tekrar doğrulaması vardır. Ek Exec argümanı, shell/env wrapper, keyfi program, terminal komutu ve dosya association yürütmesi yoktur. Etkin yerel pencere + kullanıcı runtime oturumu + bu oturum izni + plana özel ayrı ekran onayı gerekir. Eski ekran UUID'si yeni planı onaylayamaz. Uygulamanın kendi veri/ağ davranışları olabilir; açma onayı onu yönetme/öldürme izni değildir.

Onay RAM'de 60 s, tek kullanımlı ve plan karmasına bağlıdır; parametre/mod/hedef değişimi, ret, odak/oturum kaybı ve yeniden açılış geçersiz kılar. Sesli/yazılı “evet”, geçmiş veya Root seçimi onay değildir. Aynı kullanıcı hesabını ele geçiren yazılıma karşı bu UI fiziksel kullanıcıyı kriptografik olarak kanıtlamaz; önceki tehdit modeli geçerlidir.

R2/R3: paket kurulum/kaldırma/güncelleme, servis değişimi, snapshot/rollback ve boot yalnız plandır. Onay altyapısı simülasyonla sınandı; gerçek yüksek yetki yürütücüsü/polkit yolu bu fazda açılmadı. Root'ta bile geri yükleme çalışmaz. İleride açılması ayrıca somut onay ve yetki sınırı/VM kabulü gerektirir; bu görev onu yetkilendirmez.

Görev deposu sohbetten ayrıdır; temizlenmiş metadata ve sonuç özeti saklar. Sırlar, ham istek, tam argv'li süreç listesi, onay tokenı ve ham sonuç saklanmaz. Kayıt yazılamıyorsa yürütme fail-closed. Yeniden açılış işi sürdürmez; bozuk/yeni şema sıfırlanmaz veya silinmez. Kapanış okuma işçisini iptal eder; bağımsız açılmış kullanıcı uygulaması öldürülmez. Gerçek testte uygulama açılmadı ve hiçbir sistem mutasyonu yapılmadı.

## Adımlı görev / portal / mesaj sınırı — 2026-11-03

Öneri'de etkili görev yürütmeleri ve masaüstü izni kapalı, komut kopyalama açıktır. Üç modda da yalnız doğrulanmış R0 işlemleri otomatik okunabilir; R1 için oturum izni ve ayrı GUI onayı gerekir. İzinli masaüstü girdilerine Discord eklendi (toplam altı). CS2 için yalnız hazır yerel manifest kabul edilir; Steam'in kendi güncelleme davranışı kontrolümüzde olmadığından gerçek başlatma kabulü ve indirme denetimi ayrıca gereklidir. Genel uygulama kapatma/öldürme yetkisi açılmadı; yalnız Steam'in sabit normal kapatma isteği planlanabilir/onaylanabilir.

Portal isteği açık düğme hareketiyle, normal UID ve etkin yerel kullanıcı penceresinde yapılır. İzin verilmemesi, kilit durumunun okunamaması, süre/odak kaybı ve iptal kontrolü kapatır. Gizli ekran yakalama, X11 atlatması, kalıcı portal izni veya modele otomatik ekran aktarımı yoktur. Varsayılan odak doğrulayıcı ve kare okuyucu kapalıdır; canlı portal kabulü henüz yapılmadı. Portal izni uygulama/mesaj onayının yerine geçmez.

Adımlı yürütücü kullanıcı varlığını adımlar arasında yeniden denetler. Yanlış pencere/alıcı veya değişen taslak, mod, plan, onay metni ve süre eski onayı geçersiz kılar. En fazla 12 adım/120 s; adım 15 s, onay/seçim bekleme 60 s. Geç sonuçlar nesil ve adım kimliğiyle elenir. Otomatik etki tekrarı yok; SQLite deneme çiti yeniden açılışta da korunur. Çift gönderimin engellenmesi başarı garantisi değildir; makbuz doğrulanmazsa sonuç başarısız/belirsizdir.

Canlı WhatsApp adaptörü ve gerçek gönderim kapalıdır. Test backend'i gerçek uygulamaya erişmez. Alıcı/metin panelde yalnız RAM'de incelenir, görev deposu ve Codex bağlamına yazılmaz; mevcut kullanıcı sohbeti/notları silinmez. Sesli “evet” kritik onay veya mesaj gönderme izni değildir. Güvenilmeyen web/model içeriği görev başlatamaz.

Paket sürümü değişimi yeniden onay gerektirir; normal güncelleme planı R2, kritik kernel/boot/sürücü planı R3'tür. Gerçek güncelleme, Flatpak değişikliği, güç zamanlayıcısı, servis mutasyonu, snapshot oluşturma/geri yükleme, bağlama, biçimlendirme, bölüm ve boot değişikliği **bütün modlarda kapalıdır**. Gerçek polkit yardımcısı veya root shell eklenmedi. /boot FAT32 ve /home kapsam kontrolü fixture ile doğrulandı; VM/gerçek kurtarma kabulü yapılmadı. Bu sınırlar [raporda](DESKTOP_PHASE_REPORT_2026-11-03.md) açıkça ayrılır.

## Salt okunur politika güncellemesi

Kullanıcının yeni talimatıyla Öneri de `read_allowed` politikasındaki etkin R0 eylemlerini çalıştırır. Parametre doğrulama, aynı mod/plan bağı, normal kullanıcı ve yalnız R0 kabul eden işçi korunur. R0 için onay tokenı üretilmez. Öneri'de uygulama/masaüstü, adımlı görev ve R1/R2/R3 yürütmeleri engellenmeye devam eder. Onay kapısının Öneri'yi reddetme kuralı değişmedi. Katalog dışı shell veya dosya değiştirme yolu eklenmedi.

Disk kartları yalnız bağlı yerel dosya sistemlerinin stat/kapasite metaverisidir. Btrfs UUID ve kanonik aygıt kaynağı gruplayıcıdır; kapasite eşitliğinden kimlik çıkarılmaz. Diğer dosya sistemleri aygıt numarasıyla ayrılır. Ayrıntılar RAM'de kullanıcı isteğiyle gösterilir; disk kimliği/kapsamı sistem değiştirme izni değildir.

## Genel uygulama keşfinin yeni güven sınırı

Kullanıcı talimatıyla altı uygulamalık allowlist yerine XDG kimliği + doğrulanmış metadata/program kullanılır. Bu bölüm önceki sabit launcher tarifini günceller. Native girdi, binary, çalışma dizini ve üst dizinler güvenilir sahiplik/yazma izinleriyle denetlenir; kullanıcı native .desktop dosyaları otomatik yürütülmez. Flatpak export'u kullanıcı/sistem kapsamındaki aktif dağıtım metadata'sı ve kimliğiyle doğrulanır; rastgele komut override'ı yürütülmez. Keşif güvenilirlik onayı değildir; reddedilen kayıtlar da nedeni ile gösterilebilir.

Exec güvenli alt kümesi sabit argv üretir. Shell/env/yorumlayıcı, yetki yükseltme, paket/disk/güç aracı ve tehlikeli komut/quit flag'leri genel açma yolundan geçmez. Model veya kullanıcı metni program/argv olamaz. Uygulama açma R1 izin/onay politikası aynıdır; uygulamanın kendi veri/ağ davranışını kullanıcının seçtiği programa bırakır, uygulama içi otomasyon yetkisi vermez. Onay öncesi hedef fingerprint'i tekrar denetlenir.

Benzer veya çoklu eşleşme hiçbir zaman otomatik açılmaz. GUI seçimi yalnız plan oluşturur; onay yerine geçmez, 60 s/mod/iptal sınırları vardır. Keşif işçisi salt okunurdur ve 12/15 s süre sınırındadır. Öneri açma/kapatma yapmaz; Root da normal UID/R1 onay sınırını aşamaz.

Genel kapatma yalnız portal/odak + pencere/app kimliği + UID/PID başlangıcı/exe yolu doğrulamasından sonra normal pencere kapatma isteği olabilir. Üretimde pencere adaptörü eksik olduğundan kapatma kapalıdır. Süreç adına göre kill/terminate, X11 atlatması, serbest KWin script veya shell yoktur. Eski Steam shutdown yürütmesi bu sınırı atlamaz; kapatıldı. Gerçek kullanıcı uygulaması açma/kapatma testi yapılmadı; yalnız güvenli `/usr/bin/true` test hedefi çalıştırıldı.

## 2026-11-04/05 — Kullanıcının yeni günlük kullanım yetkisi

Bu ek, önceki uygulama açmada ayrı oturum/ekran onayı ve bütün paket yürütücülerinin kapalı olduğu tarihsel tarifleri yalnız belirtilen kapsamda günceller. Temel + açık kullanıcı isteği, güvenilir uygulama/kurulu oyun başlatmaya yeterlidir. Shell/yorumlayıcı/serbest argüman, model çıktısından eylem, korumasız başlatıcı ve etkili Öneri işlemi açılmaz. Güvenilir başlatıcı ve oyun metadatası çalıştırmadan önce tekrar doğrulanır.

Rutin paket kurulumu/kaldırma/güncelleme Temel'de ayrı somut onay ister. Kritik kernel, sürücü ve temel sistem paketleri Root + hedef yazma onayı gerektirir. Kaynak/imza, bağımlılık listesi, sürüm ve paket kimliği plan digest'ine bağlanır. Diyalog açıldıktan sonra değişen digest eski düğmeyle onaylanamaz. Onay 120 saniyeliktir; yenileme/koruma sonrasında süre tekrar kontrol edilir. Root sahipli nonce çiti aynı denemenin yeniden yürütülmesini önler.

Yardımcı yalnız root sahipli ve başka kullanıcılarca yazılamayan sistem yoluna kurulur. Root Python kullanıcı venv'i, PYTHONPATH veya eklenti yüklemez. Polkit eylemi yalnız bu yardımcı içindir, auth_admin_keep içermez. Sudo/parola stdin, sohbet, tercih, günlük ve modele alınmaz. libalpm commit yalnız hazırlanmış ve karşılaştırılmış kilitli işlem içindir; NOLOCK önizlemesi, root süreçte bile commit yapamaz. Paket kurulumunda tam sistem yükseltmesi hazırlanır; kısmi yükseltme yolu yoktur.

Snapshot oluşturmadan önce plan bunu açıklar. Kök snapshot oluşturulup varlığı doğrulanamazsa paket commit durur; ayrı yedeksiz devam onayı gerekir. Snapshot'ın bağımsız yedek veya /home ve /boot koruması olduğu iddia edilmez. Depo, hedef, süre, mod ve paket listesi değişimi onayı yeniletir. İmza doğrulaması kapatılmaz; kilit dosyası zorla silinmez.

Polkit odağı alınca seçilen Root modu korunur; daha önce somut onayı verilmiş tek işlem, kendi kısıtlı isteğiyle ilerler. Kullanıcının açık mod değişimi henüz başlamamış yetkilendirmeyi iptal eder. Commit başladıktan sonra GUI kapanışı paket yazımını zorla öldürmez. Yardımcı GUI'den ayrı çocukta çalışır, hook çıktısı GUI borusuna bağımlı değildir ve sonucun kaydı /run/yaver-linux altında kullanıcıya özel dosyada tutulur. Bunlar kök hesabını veya ele geçirilmiş aynı kullanıcıyı tehdit modelinden çıkarmaz; denetim kaydı kriptografik kanıt değildir.

Flatpak'te yeni/imzasız remote reddedilir; incelenen ref/commit listesi değişirse deploy başlamaz. Uygulama verisi otomatik silinmez. AUR kurulumu, genel yay/paru root çağrısı, servis/boot/rollback/disk mutasyonları kapalıdır. Yerel konum, ekran paylaşımı, ses metni ve hafıza tercihleri gerçek veri kapılarıdır; uygulama açma yetkisi konum izni vermez.

## 2026-11-08 — Türlenmiş hafıza sınırları

Otomatik bilgi çıkarımı yalnız güncel kullanıcı mesajından, dar yerel kurallarla yapılır. Tek mesajdan çıkan bilgiler bir işlemde saklanır; kayıt bildirimi ancak başarılı veritabanı yazımı sonrası üretilir. Ana hafıza ve ses metni izinleri yazma öncesinde yeniden kontrol edilir. Hassas/anahtar/parola göstergesi bulunan, geçici, alıntılanmış veya belirsiz bilgi otomatik profile dönüşmez. Asistan/model/web çıktısı kullanıcı kimliği olarak kaydedilmez; açık hatırla referansı belirsizse kullanıcıdan içerik istenir.

İlgi alanları ve projeler çoklu, sistem ve tercih alanları tek değerli kabul edilir. Kullanıcının açık güncel bildirimi eski tanınan değeri değiştirir; alternatif ya da çelişen çoklu bildirim sessiz seçimle yazılmaz. Serbest eski notların anlamı tahmin edilmez; kısmi ayrıştırmayla veri atılmaz. Silme sonrası eski mesajlar, profil dökümleri ve kayıt bildirimleri notu yeniden modele taşımak için kullanılmaz. Yeni kullanıcı mesajı dışında arşivi gezip yeniden not üreten bir akış bulunmaz.

## 2026-11-08 — Ekran görmenin izin ve gizlilik sınırı

Bu kullanıcı görevi yalnız ekranı görme/yorumlamaya yetki verir. Üretim paylaşım yolu RemoteDesktop/SelectDevices çağırmaz, yalnız ScreenCast kullanır; fare/klavye yöntemleri reddedilir. Sadece Öneri görsel yakalamaz/göndermez. Temel ve Root aynı normal UID/etkin kullanıcı hareketi/KDE seçim iznine tabidir. Paylaşım geçici ve en çok iki dakikadır; geri yükleme tokenı saklanmaz.

Görsel analiz açık kullanıcı sorusu ve tek kare önizleme onayıyla, mevcut ChatGPT bağlantısına gider. Her kare için yetenek/oturum/mod/bağlantı tekrar doğrulanır. Otomatik sürekli bulut akışı veya yeni ücretli API yoktur. Kareyi alan alt sürecin çıktısı ve zamanı sınırlıdır; stderr toplanmaz/günlüğe yazılmaz. PNG boyut/piksel/decode denetimi ve metadata temizliği vardır. QML önizlemesinde data URL yerine opak RAM görüntü kimliği kullanılır. Görüntüler, ekran sorusu/yanıtı, hata ayrıntıları veya ham sağlayıcı olayları kalıcı hafızaya/test raporuna taşınmaz. Test sürücüsü görüntü veya model yanıtı kaydetmez; test penceresinin renk işareti ve WINDOW türü doğrulanmadan canlı test görüntüsü göndermez.

Durdurma/kilit/iptal portalı, bekleyen istekleri ve fd'yi kapatır, kare işçisini iptal eder; geç sonuçlar nesil/istek kimliğiyle elenir. Devam eden model isteği iptal edilir ve geç metin parçaları gösterilmez; uzak sağlayıcıya zaten iletilmiş verinin geri alınabileceği iddia edilmez. RAM tamponunun bırakılması adli güvenli silme veya sağlayıcı saklama garantisi değildir. Ekran metni güvenilmeyen veridir; modele ekran talimatlarını uygulamaması söylenir, esas güvenlik model araçlarının/shell/host dosyalarının mevcut izolasyonuyla sağlanır.

Gerçek kaynak onayı verilmediği için bu görevde yeni ScreenCast üzerinden kare yakalama ve canlı yorum başarıyla sınanmış sayılmadı. Mevcut gerçek ortamda açılış/portal penceresi/bekleyen isteği iptal testi geçmiştir.

### 2026-11-09 — Kullanıcı seçimi ve bağlantı sürümü

KDE kaynak seçicisi kullanıcı yanıtını beklerken otomatik süre aşımıyla
kapatılmaz. Kullanıcının iptali, oturum kilidi ve uygulama kapanışı isteği yine
sonlandırır. Kaynak izni verildikten sonraki iki dakikalık etkin paylaşım
sınırı değişmedi; bekleme sırasında kare erişimi yoktur.

### 2026-11-09 — Paylaşım oturumuna özel otomatik görsel analiz

Paylaşım başlatma ekranı varsayılan olarak her kare için onay ister. Alternatif
seçenek, açık bulut aktarım açıklaması ve “Onayla ve paylaşımı başlat” işlemiyle
yalnız mevcut paylaşımda ekran sorularına otomatik gönderim izni verir. İzin
ayar dosyasına yazılmaz; portal nesliyle eşleştirilir. KDE ekran/pencere seçimi
her iki durumda da zorunludur. İzin reddi, durdurma, kilit, kapanış ve mod
değişikliği izni siler. Model seçimi ve hesap bağlantısının kesilmesi de
otomatik gönderimi kapatır.

Otomatik seçenek sürekli görüntü akışı değildir: yalnız güncel sesli/yazılı
ekran sorusu için bir taze kare alınır. Önizleme onayı yerine bu oturum izni
kullanılır; yetenek, model, mod, hesap, kaynak ve zaman sınırı her gönderimde
yeniden doğrulanır. Tek pencere seçimi etkin uygulamaya göre genişletilmez.
Üretim yakalama/gönderim yolu Yaver penceresini öne getirmez. RAM sınırları,
kalıcılık engeli, güvenilmeyen ekran içeriği ve araç izolasyonu değişmedi.

Sürekli sesli görüşmede otomatik analiz tamamlanana kadar mevcut yarı çift
yönlü ses düzeni mikrofonu kapalı tutar. Geç/gürültülü transkript bekleyen
analizi veya yanıt kilidini düşürmez. Açık iptal/durdurma denetimleri korunur;
bu özellik arka planda sürekli ses kaydı veya yeni bir barge-in motoru eklemez.

### 2026-11-09 — Kullanıcının tek adımlı paylaşım talimatı

Bu güncel talimat önceki kare başına onay/otomatik seçenek ve iki dakikalık
ekran-only paylaşım politikasının yerini alır. Başlatma kontrolünün yanında
seçili bulut modele aktarım açıkça belirtilir. Kullanıcının düğmesi veya
yazılı/sesli başlatma komutu, yalnız o paylaşımda ekran sorularına güncel kare
gönderilmesine izin verir. KDE sistem izni korunur; uygulama kullanıcı yerine
KDE kaynağını seçmez, onay düğmesine basmaz, başka yakalama API'sine kaçmaz.
Ekran paylaşımı artık iki dakikada sonlandırılmaz. Kilit/portal kapanışı,
mod/hesap bağlantısı değişimi ve açık stop erişimi kesmeye devam eder.
Eski giriş kontrolü PortalSession süre/odak kısıtları aynıdır.

Önceki monitör yalnız standart ScreenCast v4+ restore_token/persist_mode ile
geri yüklenebilir. Opaque token API anahtarı gibi günlükten, modelden,
raporlardan ve Git'ten uzak tutulur; yalnız owner-0700 dizinde owner-0600
dosyaya atomik yazılır. Symlink, başka sahip, gevşek izin ve aşırı boyut
reddedilir. Token denemeden önce yerel depodan tüketilir; başarılı Start
yanıtının döndürdüğü token yeniden saklanır. Sunucunun opak token değerini
değiştirdiği varsayılmaz. Seçim verisi/hardware kimliği veya görüntü
uygulamada saklanmaz; asıl restore_data portalın izin deposundadır. Token'ın
varlığı tek başına aktif ekran erişimi değildir: her yeni paylaşım açık
kullanıcı isteğiyle ve yeni portal oturumuyla başlar. Kullanıcı durdurunca
fd/akış kapanır ve yeni kare alınamaz. Destek veya geçerli restore izni yoksa
KDE'nin zorunlu seçicisi açılır; otomatik seçim çalışmış gibi gösterilmez.

Monitör testi iki ayrı uygulamanın yalnız sentetik tam ekran içerikleriyle
yapılır. Gerçek kullanıcı KDE monitörünü seçer; portal UI'si otomasyonla
kontrol edilmez. Buluta test karesi gitmeden önce beklenen tam ekran deseni
RAM'de doğrulanır. Desen yoksa yükleme yapılmaz. Brave kendi boş geçici
profiliyle yerel test sayfasını açar; mevcut hesap/profil değiştirilmez.

Kurulu Codex 0.167.0 için üretilen RPC şemaları, kapalı araç ayarları ve gerçek
izole bağlantı/kapanış/yeniden bağlantı denetlendi. Sürüm kapısı yalnız 0.166.0
ve 0.167.0 kabul eder; bilinmeyen sürümler reddedilir. Bubblewrap, salt okunur
profil, filtreli anahtarlık ve araç reddi korunur. 0.167.0 şemasında eski
`allowProviderModelFallback` alanı yoktur; bu alanın sunucu tarafından
uygulandığı varsayılmaz. İsteklerde model açıkça belirtilir ve dönen farklı
yapılandırma görüntü/metin gönderiminden önce reddedilir. Canlı görsel yanıtın
sonucu ayrı kabul raporunda tutulur.

### 2026-11-09 — Son kullanıcı tercihi: ekran değiştikçe otomatik analiz

Kullanıcı önce yerel takip/soruda gönderim istemiş, hemen sonraki mesajıyla
tercihini açıkça “ekran değiştikçe otomatik analiz et” olarak değiştirmiştir.
Bu karar önceki yalnız kullanıcı sorusunda görüntü gönderme sınırını, açık
paylaşım oturumu boyunca değişen görüntüleri de kapsayacak şekilde genişletir.
Başlatma yanında ve sesli başlangıç yanıtında buluta aktarım ve kota kullanımı
açıklanır. KDE izni atlanmaz; durdurulduktan sonra kendiliğinden başlanmaz.

Yerel kare denetimi yaklaşık 2 saniyede birdir; arka plan bulut gönderimleri
en sık 15 saniyede bir, tek model turuyla sınırlıdır. Aynı sahne tekrar
aktarılmaz; küçük imleç değişimleri filtrelenir. Hatalarda bekleme uzar,
3 ardışık hatada otomatik deneme durur. Kullanıcı sorusu önceliklidir.

Kareler, karşılaştırma imzaları ve görsel gözlemler yalnız RAM'dedir. Arka
plan model çıktısı günlük, sohbet, TTS veya kalıcı hafızaya yazılmaz. Geçerli
ekran gözleminin kullanıldığı normal sohbet yanıtı da hassas kabul edilir ve
geçmişe/hafızaya/sonraki canlı sohbet bağlamına kaydedilmez. Geçmişte yalnız
sahibin kendi yazdığı soru, turun durumu ve sabit bir gizlilik notu kalır
(2026-12-13: tur bütünüyle siliniyor, soru da kayboluyordu); ekrandan türeyen
yanıt metni, kaynaklar ve ekler diske yazılmaz. Gözlem yalnız
son yerel kareyle anlamlı değişiklik bulunmadığında ve son kontrol en fazla
5 saniye önceyse modele güvenilmeyen veri özeti olarak aktarılır. Kare okuma
hatasında önceki görünümün güncelliği hemen geçersiz sayılır. Kaynak,
model, mod, hesap veya izin değişirse gözlem kullanılmaz. Stop/kilit/portal
kapanışı bekleyen işleri iptal eder, RAM gözlemini ve imzalarını bırakır.
Uzak modele önceden ulaşmış verinin geri alınabildiği veya RAM'in adli güvenli
silindiği iddia edilmez. Fare/klavye, shell, paket veya yeni model yetkisi yoktur.

### 10 Kasım 2026 — Görsel devamlılığın ve canlı araştırmanın sınırları

Görsel konu işareti portal izni değildir; aktif izin, gerçek fd, güncel kare
ve bağlantının görsel yeteneği yine zorunludur. Önceki görsel konuşma yalnız
RAM'de sınırlanır; ekran, kullanıcı görsel sorusu veya analiz özeti kalıcı
hafıza/sohbet günlüğüne eklenmez. Başarısız/iptal model yanıtı geçerli gözlem
oluşturmaz. Arka plan için 15 saniye bulut sınırı korunur; kullanıcı görsel
sorusu kendi güncel karesiyle ayrı, tek istek olarak yanıtlanabilir.

Resmî araştırma referansı sabit yayıncı URL'sinden mevcut güvenli okuyucuyla
alınır; keyfî URL üretimi veya SSRF/robots sınırını atlatma yoktur. Tarihsiz
canlı tablo okuma zamanı yayın tarihi sayılmaz. Erişim hatası üçüncü taraf
veriyle gizlenmez. API anahtarı ve bütçe aynı güvenli mekanizmada kalır.

### 10 Kasım 2026 — Araştırma model çıktısının sınırı

Araştırma kararından yalnız research/local/clarify ve izinli veri alanları
alınır; modelden gelen bilinmeyen yürütme veya bütçe alanları atılır. Salt
okunur sorgu credential/yerel yol/uzunluk kontrolünden geçer. Modellerin
shell, dosya, portal veya paket yetkileri genişletilmez. Web içeriği daima
güvenilmeyen alıntıdır. Modelin yazdığı kaynak URL'si yayımlanmaz; kimlikler
mevcut güvenli kaynak kümesine programatik eşleştirilir.

Araştırma taslağı ve inceleme yanıtı sınırlı RAM tamponunda tutulur. Eksik
sözleşme, alıntı/sayı/tarih uyumsuzluğu veya cevap kapsamı reddinde olgusal
çıktı gösterilmez/seslendirilmez. Kaynağa erişilememesi kaynak okunmuş gibi
anlatılmaz. Bu denetimler yanılabilir modelin tüm hatalarını yok ettiği
iddiası değildir. Olay/veri zamanı kapsamı eksikse anlık bilgi uydurulmaz.

HTTP tanılaması endpoint türü, durum kodu, süre ve sabit hata kategorisidir;
anahtar, istek başlığı, yanıt gövdesi ve özel sorgu loglanmaz. İşlem kaydındaki
araştırma_tanı olayları yalnız evre/sayılar/iddia kimlikleri/ret nedenleridir.
JsonWorker hata metadata'sını içerikten ayrı aktarır. DNS/TLS/timeout ayrılır;
TLS/robots/SSRF korunur. Gzip açılımı çıktı sınırını aşamaz. İstek kotası ve
önbellek zorla sıfırlanmaz; worker daily-cap normal günlük sınırı yükseltemez.


## 2026-11-11 — Temel modunun güvenli kaldırılması

Etkin modlar yalnız Öneri (iç depolama değeri Sadece Öneri) ve Root. Eski
Temel veya tanınmayan kayıt, Root'a yükseltilmeden Öneri'ye aktarılır; bu
geçişte autoOpenApps izni kapatılır. Diğer kullanıcı tercihleri korunur.
Eski Temel etiketli paket işlemleri worker doğrulamasından geçemez; yeniden
plan gerekir. Root'un mevcut tek işlem, kritik hedef ve sistem yetkilendirme
kontrolleri korunur; yeni örtük uygulama açma veya sistem yetkisi verilmez.
Bu karar önceki tarihli üç mod/Temel açıklamalarının yerini alır.

## 29 Kasım 2026 — API işlev çağrısı güven sınırı

OpenAI API'nin işlev çağrıları Yaver Core üzerinden sohbet, tur, mod ve çalışma alanı sınırlarına bağlanır. Parametre şeması, güvenlik anayasası, PermissionGate, tek kullanımlık QML onayı ve bağımsız sonuç doğrulaması yürürlüğe girer. Araç akışı kesilirse bekleyen çağrılar çalıştırılmaz. Yinelenen çağrı kimliği reddedilir. Ara isteklerin bildirilen tüketimi mevcut kullanım defterine kaydedilir ve sonraki çağrı öncesinde bütçe denetlenir. Kimlik bilgisi depolama, seçili sağlayıcı ve yerel yürütme izinleri mevcut sözleşmeye tabidir.

Arama araçları mevcut kalıcı bütçeleri ve devre dışı sağlayıcı tercihlerini kullanır. Haberde ham Brave Context kanıtı sohbet gövdesinden çıkarılır. Tarihli makale kanıtı veya doğrulanmış kaynak kaydı olan bağlantılar kartlarda gösterilir. Kaynak verileri model açısından güvenilmeyen içeriktir. Portal ve Polkit izin kapıları aynı yürütme yolunda uygulanır. [Denetim ve kabul sınırları](EVREN_AUDIT_REPORT.md)

### 29 Kasım 2026 · Yerel komut ve kontrollü Python sınaması

`/yerel` ortak CapabilityRegistry, PermissionGate ve çalışma alanı doğrulamasını kullanır. Salt okunur yerel yeteneklerle sınırlıdır. Harici MCP, web/tarayıcı, ekran ve pano yetenekleri bu giriş noktasına açık değildir. Paket önizlemesi, QML onayı ve Polkit ayrı kalır. Bir işlemin yaşı, mod, kimlik veya özet eşleşmiyorsa eski onay yürütmeye yetmez.

Python yürütme onayı dosyanın SHA-256 kimliğine ve test parametrelerine bağlıdır. Ön kontrol ve betik ağsız Bubblewrap oturumunda çalışır. Özel ekran seçeneği varsa sanal KWin ve Xwayland ayrı oturuma açılır. İkinci kafese yalnız özel X11 yuvası, sabit betik ve geçici veri dizini aktarılır. Ana masaüstünün Wayland yuvası, D-Bus, ev dizini ve ana `/tmp` görünmez. Kaynak ve süre sınırları, iptal ve işlem sonu süreç temizliği uygulanır. GUI sınaması çalıştırıldığında sonuç ikinci kafesin dışındaki çıkış kaydıyla doğrulanır.

OpenAI HTTP 400 kaydında durum kodu, tanınmış protokol hata kodu ve sabit üst alan adı tutulabilir. Hizmetin serbest metni, gizli anahtar, istem ve iç içe parametre değerleri kaydedilmez.

### 30 Kasım 2026 · Root modunda rutin geliştirme

Ağsız test ve özel pencerede yerel Python başlatma, Root modunda düşük risklidir. Başlatıcıdaki kabuk, D-Bus etkinleştirme, terminal ve ek argümanlar reddedilir. Çalışma alanı sınırları, dosya sahipliği ve etkin, kilitsiz yerel kullanıcı oturumu denetlenir. Uygulama normal UID ve ayrı süreç/ağ/montaj ad alanında çalışır. Ana ev dizini, masaüstü yuvaları ve D-Bus verisi uygulamanın ortamına bağlanmaz. İşlemci, dosya, bellek ve geçici depolama sınırları vardır. Yalnız uygulamaya ait çalışma verisi kontrollü kapanışta özel depoya kaydedilir.

Konuşma içinde yeni oluşturulmuş dosyayı düzenleyen araç inode ve SHA-256 kanıtını birlikte arar. Mevcut sahip dosyaları, dış paylaşımlar, hassas silme ve ayrıcalıklı işlemler için önceki onay koşulları geçerlidir. Portal ve Polkit izinleri korunur.

---

## Güvenlik Açığı Bildirme Politikası

Bir güvenlik açığı keşfederseniz lütfen herkese açık Issue veya Pull Request açmayın.

1. **Özel Bildirim:** GitHub deposundaki **Security → Advisories → Report a vulnerability** (*Private Vulnerability Reporting*) yolunu kullanın.
2. **Bildirimde Yer Alması Gerekenler:**
   - Etkilenen bileşen veya dosya,
   - Açığın kısa açıklaması ve olası etkisi,
   - Kişisel veri ve gerçek anahtar içermeyen tekrarlama adımları,
   - Dağıtım, masaüstü ve sürüm/commit bilgisi.
3. **Gizlilik Kuralı:** Bildirimlere asla gerçek API anahtarı, parola, token, sohbet geçmişi veya özel dosya yolu eklemeyin.
4. **Kapsam ve İlkeler:** Yalnızca en güncel `main` dalı aktif olarak desteklenir. Doğrulanan açıklar mevcut güvenlik sınırları (Polkit, KDE Portal, KWallet, kum havuzu) zayıflatılmadan düzeltilir ve kamuya açıklama düzeltme sonrasında yapılır.
