# Yaver Linux — Aşamalı geliştirme planı

Tarih: 2026-11-01. Durum: Faz 1 geliştirmesi sürüyor; bu belge ilk aşamalı planı korur. Güncel sonuçlar [PROGRESS.md](PROGRESS.md) içindedir.

Bu belge komut çalıştırma veya paket kurulum talimatı değildir. Aşağıdaki liste hedef kapsamdır; tamamlananlar yalnızca [PROGRESS.md](PROGRESS.md) içinde işaretlenir. Kapsam [REQUIREMENTS.md](REQUIREMENTS.md), tasarım [ARCHITECTURE.md](ARCHITECTURE.md), güvenlik kapıları [SECURITY.md](SECURITY.md) ile birlikte uygulanır.

## 1. Sıra ve bağımlılıklar

| Faz | Çıktı | Önkoşul | Gereksinimler |
|---|---|---|---|
| 0 | Sistem analizi, resmî destek doğrulaması ve bu beş belge | Kullanıcı kapsamı | Tümü için plan |
| 1 | İlk çalışan sürüm: UI, sohbet, telemetri, güvenlik | Plan onayı | FR-01/02/03/04/05/08, temel FR-13/14 |
| 2 | Tanılama, paket envanteri ve güvenli kullanıcı işlemleri | Faz 1 güvenlik kapısı | FR-05/06/09 |
| 3 | Polkit yardımcısı ve paket yönetimi | Faz 2; VM test ortamı | FR-04/05/06/09 |
| 4 | Snapshot, bağımsız yedek ve kurtarma | Faz 3; seçilmiş yedek hedefi | FR-07 |
| 5 | Türkçe ses ve yerel AI seçenekleri | Faz 1; mikrofon/model tercihleri | FR-02/10 |
| 6 | Araştırma, hava durumu ve izinli konum | Faz 1; ağ/gizlilik temeli | FR-11 |
| 7 | Hafıza, otomasyon, ayrıntılı harcama/geçmiş/bildirim | Faz 2; ilgili işlem adaptörleri | FR-12/13 |
| 8 | Kullanıcıya uygun kurulum ve sürüm dağıtımı | Yayına girecek fazların kabulü | FR-14 |

Önerilen teslim sırası 0→1→2→3→4→5→6→7→8. Faz 5 ve 6 teknik olarak Faz 1 sonrasında başlayabilir, fakat ilk sürüme eklenerek kapsam büyütülmez. Takvim ve süre tahmini Faz 1 protokol/bağımlılık denemesinden sonra yapılır; henüz tarih taahhüdü yoktur.

## 2. Faz 0 — Analiz ve tasarım

Çıktılar: onaylanan sistem analizi; resmî Codex/ChatGPT/API ayrımı; gereksinimler; mimari; güvenlik; aşamalı iş listesi. Bu faz uygulama iskeleti, bağımlılık kurulumu, OAuth girişi, model çağrısı veya sistem değişikliği içermez.

Tamamlanma ölçütü: beş belge mevcut, birbiriyle tutarlı, 14 özellik izlenebilir, desteklenmeyen veya doğrulanmayan entegrasyonlar belirtilmiş. Sonraki adıma geçiş için kullanıcı onayı beklenir.

## 3. Faz 1 — İlk çalışan sürüm (MVP)

### 1A. Bağımlılık ve entegrasyon denemesi

1. Python 3.14.8 ile PySide6, Qt Multimedia, doğrulama ve test paketlerinin uyumunu izole ortamda doğrula. Gerekirse proje için desteklenen ayrı Python sürümü öner; sistem Python'unu değiştirme.
2. PySide6'nin kendi Qt kitaplıkları ile KDE eklentilerinin uyumunu dene; Wayland pencere, HiDPI ve giriş yöntemi kontrolü yap.
3. Yerel Codex 0.166.0 protokolünü resmî belgelerle eşleştir, kullanılacak sürümü ve şemayı kaydet. Deneysel özellik bağımlılıklarını görünür kıl.
4. Codex built-in araçlarını kapatma ve OS izolasyon denemesi yap. Kişisel dizin, kimlik dosyası, D-Bus ve yardımcıya erişim kaçışlarını test et. Başarısızsa Codex etkinleştirilmez; sorun kullanıcıya gösterilir.
5. Başarılı izolasyondan sonra kullanıcı kontrollü resmî giriş ve küçük bir Türkçe sohbet denemesi. Bu planlama aşamasında giriş veya çağrı yapılmaz.

API fallback kullanıcı tarafından seçilirse kendi API projesi/anahtarıyla küçük, bütçeli test yapılır. Sağlayıcı değişimi otomatik değildir. Standart Codex girişini çalıştırmak için SIWC OAuth kayıt akışı veya kullanıcının hesabını yeniden kaydetme zorunluluğu eklenmez.

### 1B. Uygulama temeli ve arayüz

- Modüler proje iskeleti, bağımlılık kilidi, geliştirme giriş noktası; yalnızca onaydan sonra oluşturulur.
- Türkçe koyu tema, merkez küre, sohbet, sistem kartları, mod/sağlayıcı göstergesi.
- Küre durum animasyonları; azaltılmış hareket ve grafik efektleri olmadan yedek görünüm.
- Bağlanıyor, oturum yok, limit dolu, çevrimdışı, iptal ve hata durumları; gerçek olmayan örnek yanıtlar üretim sohbetine karışmaz.
- API sağlayıcısı için sır deposu/oturumluk anahtar; Codex için resmî giriş akışı. Bu iki yöntemin maliyet farkı görünür.

### 1C. İzleme ve güvenlik

- CPU, RAM/swap, disk, amdgpu yük/VRAM, mevcut sıcaklık ve fan RPM okuması.
- Kaynak/zaman damgası, erişim reddi ve sensör yokluğu için doğru durum; disk seri numarası veya süreç komut satırları gereksiz toplanmaz.
- Türlenmiş öneri/plan/sonuç, eylem kataloğu ve mod/risk kontrolü. Bu fazda yalnızca sınırlı salt okunur araçlar var.
- Reddetme/onay UI'sı, maskeli temel işlem geçmişi, bağlantı/kota göstergesi ve API maliyet tahmini altyapısı.
- Kişisel sohbet kalıcılığı varsayılan kapalı; depolama ve veri paylaşımı tercihleri açık.
- Root başlatma reddi; bilinmeyen eylem reddi; API'ye sessiz geçiş yok.

### MVP kabul kapısı

1. Gerçek KDE Wayland oturumunda uygulama normal kullanıcıyla açılır; küre ve sohbet akarken arayüz donmaz.
2. Kullanıcının uygun hesabıyla Codex üzerinden en az bir gerçek Türkçe sohbet tamamlanır; akış iptali, oturum süresi/bağlantı hatası doğru gösterilir. Bu test yapılmadıysa Codex entegrasyonu tamamlandı sayılmaz.
3. API yolu kullanıcının ayrıca yetkilendirdiği testle doğrulanır; anahtar yoksa seçenek açıklamalı pasiftir. Ücretli test izni yoksa API sağlayıcısının canlı kabulü beklemede kalır; bu eksik raporlanır.
4. Telemetri mevcut sistem araçlarıyla makul toleransta karşılaştırılır; veri gelmeyince sıfır veya sahte değer gösterilmez.
5. SECURITY.md'deki MVP'ye uygulanabilir enjeksiyon, mod, root GUI, sır sızıntısı ve Codex kaçış testleri geçer. Yazma işlemi üç modda da çalışmaz.
6. Başlangıç/tepki/animasyon hedefleri ölçülür; ağsız başlatma ve gizli pencere kaynak kullanımı denenir.
7. Kullanıcı demo sonucunu görür; gerçek hesap veya maliyet testleri yapılmadıysa sınırlamalar açık kalır.

MVP dışı: root yardımcısı kurulumu, paket kurma/kaldırma, otomatik düzeltme, snapshot oluşturma/rollback, mikrofon kaydı, konum ve zamanlanmış görevler.

## 4. Faz 2 — Tanılama ve güvenli kullanıcı işlemleri

İşler: paket envanteri/kaynak ayrımı; servis durumları; kullanıcı seçimiyle sınırlı journal okuma ve maskeleme; kanıtla ilişkilendirilmiş Türkçe çözüm önerileri. Modelin “neden” açıklaması ile gözlenen hata ayrılır. Küçük bir R1 eylem kataloğu eklenir; örneğin Yaver'in kendi bildirim/izleme tercihleri ve tanılama raporunu kullanıcının seçtiği hedefe dışa aktarma.

Kabul: logdaki prompt injection eyleme dönüşmez; hassas içerik paylaşılmadan önce önizleme vardır; erişilemeyen log için kendiliğinden yetki yükseltilmez. Temel mod yalnızca tanımlı R1 işleri yürütür; Sadece Öneri plan üretir. Flatpak/AUR yokluğu doğru gösterilir. Geri alma ve başarısızlık durumları sınanır.

## 5. Faz 3 — Polkit ve paket yönetimi

İşler: dar kapsamlı root yardımcı, eylem bazlı polkit, çağıran kimliği kontrolü, bağımsız parametre doğrulama. Pacman işlemleri için plan/bağımlılık önizlemesi, tek işlem kilidi, işlem sonrası doğrulama. Flatpak kullanıcı/sistem kapsamı ve remote izinleri. AUR için kaynak inceleme, sabit içerik/commit, izole normal kullanıcı derlemesi ve ayrı kurulum onayı.

Kabul: önce VM'de başarı/red/iptal/çökme ve yeniden oynatma testleri; R3 her seferinde yeni onay ister. Yardımcı keyfi komut/argüman/dosya yolu kabul etmez. PKGBUILD değişince onay düşer. Paket yöneticisi kilitliyken durur; kısmi yükseltme veya imza kapatma önermez. Yarım işlem “başarılı” sayılmaz.

Risk: kurulan paket scriptleri root yetkisiyle çalışabilir; kaynak güveni ve yedek önemlidir. Faz 4 koruması henüz hazır değilse gerçek ana sistemde paket değiştirme kabulü yapılmaz; Faz 3 yazma testleri VM ile sınırlı kalır. Ana sisteme yardımcının kurulması ayrı, somut kurulum planıyla yetkilendirilir.

## 6. Faz 4 — Snapshot, gerçek yedek ve kurtarma

İşler: root/home Snapper kapsamını izinler dahilinde doğrula; snapshot listesi/koruma zamanı/kapasite; oluşturma ve silme işlemleri. Timeline ayarlarını değiştirmek ayrı kullanıcı kararıdır. Limine, /boot, kernel/initramfs ve paket veritabanı tutarlılığını içeren kurtarma tasarımı.

Bağımsız yedek için kullanıcı hedefi seçer: ayrı fiziksel disk veya uzak depo. Motor seçimi (örneğin Restic/Borg değerlendirmesi), hedef erişimi, şifreleme, saklama, doğrulama ve geri yükleme akışı bu fazda kararlaştırılır; bu plan herhangi bir yedek aracını kurulmuş saymaz.

Kabul: VM/test verisiyle dosya ve sistem geri yükleme tatbikatı; yanlış hedef, alan yetersizliği ve snapshot/yedek başarısızlığı testleri. Arayüz snapshot/harici yedek/test edilmiş kurtarmayı ayrı gösterir. /home ve /boot dışlanmışsa görünür uyarı verir. Disk kaybı senaryosunda aynı diskteki snapshot'ın yedek sayılmadığı doğrulanır.

Rollback veya reboot ana sistemde otomatik denenmez. Kullanıcıya özgü kurtarma yönergesi ve doğrulanmış harici yedek olmadan tam geri dönüş garantisi verilmez.

## 7. Faz 5 — Türkçe ses ve yerel alternatif

İşler: PipeWire/Qt Multimedia aygıt seçimi, bas-konuş, tampon sınırı, mikrofon göstergesi, ses kesme. Önce STT→metin sohbeti→ses yanıt hattı, ardından isteğe bağlı gerçek zamanlı konuşma.

OpenAI yolu için o tarihteki resmî model/uç nokta desteği yeniden kontrol edilir. REQUIREMENTS.md'de kayıtlı `gpt-transcribe`, `gpt-live-transcribe` ve Realtime ses üretimi adayları doğrulanır; eski TTS/transkripsiyon modellerine yeni bağımlılık kurulmaz. Bu yol API gerektirir; abonelik içindeki deneysel Codex voice ayrı araştırma maddesidir.

Yerel STT için [whisper.cpp](https://github.com/ggml-org/whisper.cpp), yerel TTS için [Piper](https://github.com/OHF-Voice/piper1-gpl) değerlendirilir. Motor lisansı ile ses/model lisansı ayrı incelenir. Türkçe model bulunabilirliği, doğruluk, CPU/GPU bellek ve gecikme ölçülür. Yerel sohbet modeli de lisans ve Vulkan/CPU denemesinden sonra seçilir.

Kabul: Türkçe özel ad, sayı, paket adı, kısa komut, gürültü ve söz kesme örnekleri; bulut/yerel yollar ayrı ölçülür. Çevrimdışı STT/TTS testi geçer. Mikrofon kapatılınca toplama durur; ses diske kalıcı yazılmaz. Kritik işlemin sesli yanlış tanımayla onaylanması engellenir. Yerel ses + bulut sohbetin hâlâ metni dışarı gönderdiği açık gösterilir.

## 8. Faz 6 — Araştırma, hava durumu ve konum

İşler: sağlayıcı yeteneğine göre kaynaklı web araştırması; gerekiyorsa ayrı arama API'si. Hava sağlayıcısı kullanım koşulu/maliyet/lisans değerlendirmesi; manuel şehir ve isteğe bağlı portal/GeoClue uyumluluk araştırması. Geçerli önbellek ve veri zamanı görünür.

Kabul: konum reddedilince manuel şehir çalışır; izin süresi/iptali uygulanır; IP konumu sessiz kullanılmaz. Araştırma yanıtında kaynaklar ve tarih vardır. Prompt injection, SSRF, yönlendirme, bozuk cevap ve çevrimdışı durum testleri geçer. Web sayfasından alınan düzeltme komutu doğrudan çalışmaz.

## 9. Faz 7 — Hafıza, otomasyon ve maliyet raporlama

İşler: kullanıcı tarafından kaydedilen görev hafızası; kaynak/tarih, arama, düzenleme, dışa aktarma/silme. Türlenmiş görevlerden systemd kullanıcı timer/servisleri; zaman dilimi, atlanan görev, uyku/oturum ve çakışma politikası. Root işler yalnızca onay bekleyen öneri üretir.

API kullanım olayları, fiyat kataloğu, tahmini/raporlanan maliyet ayrımı, ses/araç ücretleri, bütçe rezervasyonu ve yeni istek durdurma. Abonelik kotası ayrı panelde. Temel geçmiş geliştirilir; hassas içeriksiz KDE bildirimleri ve bildirim tercihleri eklenir.

Doğal dille izleme görevleri kalıcı kayıt olarak oluşturulabilir. Ürün takibi tam model ve varyantı, para birimini, satıcıyı, stok ve kampanya koşullarını doğrulanmış kaynak ve kontrol zamanıyla saklar. Kullanıcı mutlak veya yüzdesel fiyat düşüşü eşiği, stok ya da en ucuz satıcı değişimi ve kontrol aralığı seçebilir. Aynı altyapı ücretsiz oyun kampanyalarını ve uygulama sürümlerini de takip eder. Fiyat geçmişi, son ve sonraki kontrol zamanı, duraklatma, düzenleme, iptal, çevrimdışı toparlanma, sınırlı yeniden deneme ve mükerrer bildirim engeli tasarımın parçasıdır. Ücretsiz kaynaklar ve açık maliyet sınırları önceliklidir. KDE masaüstü bildirimi temel kanaldır. Uzak bildirim ayrı bir isteğe bağlı geliştirmedir. Bilgisayar tamamen kapalıyken ancak ayrıca yapılandırılmış bir uzak yürütme hizmeti kontrol yapabilir.

Kabul: reboot/uyku/saat değişimi ve mükerrer tetikleme testleri; revize edilmiş görev eski onayla çalışmaz. Silinen hafıza yeniden bağlama eklenmez. Yetkisiz otomasyon R2/R3 yürütemez. Bütçe eşzamanlı isteklerde aşırı taahhüt oluşturmaz; bilinmeyen fiyat sıfır olmaz. Kullanıcı oturumu yokken çalışma vaat edilmez; linger açılması ayrı karar olmalıdır.

## 10. Faz 8 — Kurulum, KDE entegrasyonu ve yayın

İşler: Arch/CachyOS paketi, güvenilir bağımlılıklar, jarvis terminal komutu, KDE menü girdisi/ikon, isteğe bağlı otomatik başlatma. API ve yerel model bileşenleri isteğe bağlıdır; büyük model indirmeden önce boyut/lisans gösterilir. Yardımcı ve polkit ayrı incelenebilir kurulum kapsamıdır.

Kabul: temiz CachyOS/KDE Wayland VM'de kurulum, güncelleme, yeniden başlatma ve kaldırma; kullanıcı verisini koruma/silme tercihi. GUI hiçbir yolda root çalışmaz. Çakışan jarvis komutu varsa üzerine yazılmaz. Kalıntı timer/polkit hizmeti kalmaz. Rolling güncelleme sonrası duman testi ve önceki sürüme dönüş yönergesi bulunur.

Dağıtımdan önce PySide6/Qt, Codex, yerel motor/model/ses ve ikon lisansları incelenir. SIWC önizlemesinin yayın koşullarına uygunluk ayrıca kararlaştırılır. Kolay kurulum, kontrolsüz curl-to-shell veya güvenlik denetimlerini kapatma anlamına gelmez.

## 11. Çalışma ve doğrulama yöntemi

- Her faz küçük, incelenebilir teslimlere bölünür; PROGRESS.md yalnızca gerçekten yapılan işlerle güncellenir.
- Birim testleri politika/plan doğrulama ve risk sınırlarına; sözleşme testleri Codex/API/CLI yanıtlarına odaklanır.
- Yerel sahte veri testleri gerçek hesap kabulünün yerine geçmez. Ücretli canlı testler küçük bütçe ve açık yetkiyle yapılır.
- Paket/rollback/polkit testleri önce VM'de. Kullanıcının ana sisteminde yıkıcı test veya izinsiz ayar değişikliği yoktur.
- UI'nin kritik akışları (iptal, root onayı, gizlilik, hata) elle de incelenir. Türkçe metin, klavye erişimi ve HiDPI kontrol edilir.
- Sürüm/protokol değişikliği veya test başarısızlığı varsa ilgili özellik kapalı tutulur; başarı bildiriminde sınırlamalar belirtilir.

## 12. Açık kararlar ve riskler

| Konu | Çözüm zamanı | Karar ölçütü |
|---|---|---|
| Codex araçlarının tam izolasyonu | 1A, yazılım geliştirmesinin ilk işi | Kaçış testleri; başarısızsa Codex kapalı, alternatif için kullanıcı seçimi |
| Python 3.14/PySide6 bağımlılıkları | 1A | Kurulabilir kilitli ortam ve Wayland testi |
| Gerçek hesap/model erişimi | 1A | Resmî giriş ve tamamlanan sınırlı test; hesap sırları okunmaz |
| Harici yedek hedefi ve motoru | 4 | Ayrı hata alanı, maliyet, şifreleme, başarılı geri yükleme |
| Türkçe ses motor/modeli | 5 | Gerçek mikrofon verisi, lisans, gecikme ve bütçe |
| Hava/arama/konum sağlayıcısı | 6 | Gizlilik, API koşulları ve erişilebilirlik |
| Hafıza/geçmiş saklama süresi | 7 | Kullanıcı seçimi; düşük veri toplama varsayılanı |
| Proje lisansı ve SIWC uygunluğu | Yayın/SIWC öncesi | Kullanıcının dağıtım tercihi ve güncel resmî koşullar |

Bu kararlar paket kurma veya kimlik bilgisi isteme yetkisi değildir. İlk teslim beş planlama belgesiydi; kullanıcı talebiyle sürdürülen uygulamanın güncel durumu PROGRESS.md içindedir.

## 2026-11-03 kullanıcı görevine göre gerçekleşen sıra

1. Pocket 3.12 dış işçi, male_1/nötr, modelin sıcak tutulması, iptal ve Piper yedeği: gerçek yerel üretim + hedef testler geçti.
2. Yerel STT bağlam/sessizlik kontrolleri ve izinli opsiyonel API: fixture geçti; sentetik kıyas doğruluk artışı göstermedi, insan kaydı/büyük model kıyası açık.
3. Global Sesi durdur/kısayol, sürekli oturumu koruma ve Qt reset: hedef döngü/iptal testleri geçti; otomatik barge-in kapalı.
4. Brave birincil, SearXNG yapılandırılmış yedek, güvenli anahtar/TTL/hata yönetimi: fixture geçti; gerçek Brave anahtarı bekleniyor.
5. Kaynak/tarih doğrulama ve BTC/ETH/ref döviz/hava: hedef testler + gerçek ücretsiz ağ denetimi geçti.
6. Güvenli görsel işçi/kart/yer tutucu: gerçek küçük public PNG ve QML fixture geçti; gerçek Brave görseli bekleniyor.
7. Türkçe ayarlar, onay ve süreç temizliği: QML ve bütün regresyonlar geçti. Sistem yönetimi fazları açılmadı; Yedekleme menüsü geri gelmedi.

Sonraki kapı: gerçek insan konuşmasıyla beş sürekli/iki bas-konuş + kesme kabulü; kullanıcı anahtarını GUI'den ekledikten sonra tek Brave canlı testi; ardından gerekiyorsa bütçe/boyut/lisansı açıklanmış büyük STT modeli için ayrı onay. Güncel kesin sonuçlar NIGHT_REPORT_2026-11-03.md ve PROGRESS.md içindedir.

## 2026-11-03 — Kararlılık ve yayın hazırlığı görevi

Bu görev sistem yönetimi fazlarını açmaz. Sırasıyla: 20 döngü/ses kurtarma → aynı insan kayıtlarında STT ayarı → gerçek Pocket/Piper kurtarma → anahtarsız Brave ve kalıcı istek bütçesi → kısa/bağımsız yanıt ayarı ve yerel basit hesap → tam regresyon/kaynak-paket gizlilik incelemesi tamamlandı. Büyük indirme, ücretli API, root/sistem ayarı, commit/push yok. Kesin sayılar STABILITY_REPORT_2026-11-03.md ve PROGRESS.md'de.

Sonraki yayın kapısı: kendi mikrofonuyla günlük cümleler ve kesme kabulü; kullanıcı GUI'den Brave anahtarını ekleyince tek canlı bağlantı testi; proje sahibi lisans seçimi; temiz KDE/Wayland ortamında kurulum/güncelleme kabulü. Kaynak incelemeye hazır olması bu kapıların tamamlandığı anlamına gelmez. Yeni model indirme bu görevin kapsamında değildir.

## Yeni görev — güvenli bilgisayar kontrolü

Tamamlanan sıra: (1) kapalı katalog, parametre şeması, risk/RAM onayları; (2) salt okunur işçi, sistem/masaüstü algılama ve ayrı görev kaydı; (3) sohbet ve QML Görevler paneli; (4) gerçek yalnız okuma kabulü ve bütün regresyonlar. Kesin sonuçlar CONTROL_PHASE_REPORT_2026-11-03.md ve PROGRESS.md'de.

R0 işlevleri gerçek sistemde doğrulandı. R1 uygulama/konum açma yalnız simüle edildi; akşam etkin kullanıcı oturumunda tek işlem onayıyla kabul edilecek. R2/R3 yalnız plan; gerçek paket/servis/snapshot/boot otomasyonu kapalı. Önceki polkit/VM/güçlü onay adımları atlanmış sayılmaz. Kullanıcı yokken yönetim işlemi veya otomatik commit/push yok.

## Üç mod / masaüstü genişletmesi — uygulanan ve açık kalan kapılar

Sıra ile test edilenler: mod kısıtları → portal oturumu sözleşmesi → sınırlı adımlı yürütücü → sahte WhatsApp alıcı/metin onayı → yerel Steam metadata/argv → güncelleme ve güç simülasyonu → snapshot/disk ön kontrol kuralları → yazılı/sesli yönlendirme ve gerçek QML sahte sohbet → tam regresyon ve kaynak incelemesi. Tarihî 258 test başlangıcı ve kesin yeni sonuçlar PROGRESS.md / DESKTOP_PHASE_REPORT_2026-11-03.md içindedir. Önceki ses/STT/ağ gelişmeleri tekrarlanmadı.

Açık kalan gerçek entegrasyonlar:

1. KDE portal izniyle gerçek handshake, PipeWire kare çözümü ve güvenilir odak/erişilebilirlik kanıtı. Bunlar tamamlanana kadar fare/klavye ve ekran anlama üretimde kapalı kalır.
2. Canlı WhatsApp/Discord adaptörü, doğru sohbet ve gerçek gönderim makbuzu. Şimdiki onay akışı sahte Qt sohbetinde sınandı; kullanıcı kabulünden önce gerçek gönderim açılmaz.
3. Gerçek Steam/CS2/uygulama açma-kapatma kabulü ve indirme gereksinimi denetimi. Şimdiki başlatma yalnız simüle edildi; oyun çalışıyor kanıtı ayrıdır.
4. Yetkili OS yardımcısı, VM kabulü, güncel paket listesi/tek işlem onayı ve kurtarma planı olmadan R2/R3 açılmaz. Geri yükleme ön kontrol kuralları canlı UI envanterine henüz bağlanmadı.

Sonraki geliştirme önce birinci kapıyı tamamlamalı; yeni yüksek riskli otomasyon eklememelidir. Gerçek kullanıcı kabulü, model/API veya sistem değişikliğiyle karıştırılmayacak.

## Güncel kullanıcı düzeltmesi — R0 / disk / Steam

Öneri'ye ayrı R0 okuma izni verildi; R1/R2/R3 ve adımlı masaüstü engelleri korunur. Disk ölçümü UUID/aygıt bazında tekilleştirilerek QML kartlarına ve tek cümle sese aktarılır. Steam'in beş Türkçe söyleyişi kapalı uygulama hedefine eşlenir; gerçek başlatma ve onay gereksinimi değişmez. Son ölçümler ve regresyon sonucu PROGRESS.md'nin bu görev bölümündedir.

## Genel uygulama altyapısı

XDG keşfi → güvenli Exec/Flatpak metadata → ortak Türkçe intent → asenkron R0 çözümleme → belirsizlikte GUI seçim → R1 planı/tek onay → native başlatma isteği sırası uygulandı ve test edildi. Yeni uygulama için kod ekleme gerekmiyor. Gerçek sistem metadata kabulü ve `/usr/bin/true` süreç testi geçti; kişisel GUI uygulama kabulü kullanıcıya bırakıldı. Genel kapatma yalnız doğrulanmış pencere adaptörüyle mümkündür; mevcut üretim adaptörü yoktur ve hiçbir süreç adıyla kapatma yapılmaz. Sonraki iş KWin/erişilebilirlik odak köprüsünün ayrı izinli kabulüdür; root/snapshot/paket/messaging otomasyonunu açmak değildir.

## 2026-11-04/05 — Mevcut günlük kullanım işlerinin devamı

Yeni faz başlatılmadı. Sıra: mevcut belgeler/farklar ve hata nedenleri → Temel uygulama açma/pencere yeniden kullanımı → Steam genel keşif/AppID yönlendirmesi → kısa/ayrıntılı teşhis → açık konum ve hafıza CRUD/arama → sade ayarlar → onaylı gerçek paket altyapısı → izole testler ve gerçek KDE kabulü. Eski kapalı yönetim simülasyonları regresyon amacıyla korunur; yeni yürütme yolu kapalı şema ve root sahipli yardımcı kullanır.

Paket kabulü gerçek sistem değişikliğiyle yapılmaz. Sentetik paket geçici dosya sistemi kökünde libalpm ile kurulup kaldırılır; kullanıcı hedef sistemine paket, güncelleme veya yedek uygulanmaz. Yardımcının sistem yoluna kurulması ayrı dağıtım adımıdır. CS2 gerçek başlatma ayrıca kullanıcı onayına bağlıdır. Flatpak yerel entegrasyonu yalnız kurulu araç/API olduğunda açılır; AUR inceleme/izole derleme gereksinimleri atlanmaz.

Kesin sonuçlar DAILY_USE_REPORT_2026-11-05.md ve PROGRESS.md'nin son kaydında ayrı otomatik/gerçek kanıtlarla tutulur. Commit/push kullanıcı açıkça istemedikçe yapılmaz.

## 2026-11-08 — Mevcut ekran görme kabul kapısının devamı

Bu görev, “Üç mod / masaüstü genişletmesi — uygulanan ve açık kalan kapılar” bölümündeki KDE portal/PipeWire ve görsel model girişini tamamlama işidir; yeni faz numarası açılmaz. Sıra: yalnız ScreenCast izni → RAM'de güncel tek kare → mevcut modelin image yeteneği ve kullanıcı onayı → gerçek KDE + canlı model kabulü. Fare/klavye kontrolü kapsam dışıdır.

Read-only ScreenCast, ekran/pencere seçimi, asenkron sınırlı PNG okuyucu, sohbet kontrolü ve RAM önizleme kodu eklendi. Otomatik paket 487 test (485 başarılı, 2 atlandı); izole D-Bus 13/13. Gerçek Yaver/KDE portal penceresi açıldı, bekleyen isteğin iptali ve kapalı erişim doğrulandı. Kaynak seçilmediğinden yeni ScreenCast yolu üzerinden gerçek kare ve canlı model cevabı henüz doğrulanmadı; işlevsel tamamlandı kapısı açık kalır. Canlı veri saatleri ek işi, ekran görme işini büyütmemek için sonraki göreve bırakıldı.


## 2026-11-11 — Güncel görev planı (mevcut kapsamın devamı)

Temel kaldırılır; Öneri/Root ve mevcut Root onayları korunur. Hata banner'ı
yalnız sohbette kalır, kimlik alanı yukarı uzanır ve karşılama rahat yerleşir.
Eski 21 soru/63 varyasyon planı iptal. Yerine kullanıcının verdiği 15 doğal
Türkçe soru birer kez gerçek QML/model/Brave hattında sınanır; ilerleme,
kaynaklar ve gerçek çağrı tüketimi kaydedilir, kotada durulur. Sistem
kurulumu, kota sıfırlama veya commit/push yok. Yeni faz başlatılmaz.

## Faz 4 (İlerleyen Faz) — Bilgisayar kontrolü ve sistem yönetimi yol haritası kaydı (2026-11-24)

*Not: Bu madde yalnızca ilerleyen Faz 4 için yol haritasına kaydedilmiştir; mevcut görevde uygulanmaz ve gerçek sistem güncellemesi/riskli komut çalıştırılmaz.*

**Tespit edilen sorun:** Root modunda `"sistemi güncelle"` veya önceki komut önerisine karşılık `"tamam sen çalıştır"` denildiğinde Yaver bağlamı doğru anlamayabiliyor (bazen uygulama açma isteği sanıyor, bazen yalnızca komut önerisinde kalıyor).

**Faz 4 hedefleri:**
- Bağlama bağlı işlem onayı (önceki öneri/plan ile `"tamam sen çalıştır"` ilişkilendirmesi).
- Paket ve sistem güncelleme önizlemesi (etkilenen paketler, risk düzeyi, yeniden başlatma gereksinimi).
- Güncelleme öncesi Snapper snapshot oluşturma ve kapsam doğrulaması.
- Açık ve tek kullanımlık kullanıcı onayı.
- Yetkilendirilmiş (polkit/yardımcı) komut yürütme.
- Canlı işlem ilerlemesi akışı.
- Ayrıntılı hata ve sonuç raporu.
- Paket kurma, kaldırma ve systemd servis yönetimi.
