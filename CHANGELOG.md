# Değişiklik Günlüğü (CHANGELOG)

Bu dosya [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/) düzenini ve [Semantik Sürümleme (`vX.Y.Z`)](https://semver.org/lang/tr/) kurallarını izler.

## [Yayınlanmadı]

### Yenilikler
- **Yaver sekmesi:** Kürenin yerini canlı sahne aldı; açılan uygulama, arama, sonuç ve görev adımları sahnede görünür.
- **İlk kurulum:** Yalnız zorunlu dört adım (Kur, Yapay zekâ, Arama, Hazır). İlk kurulumda "Atla" ve "Sonra devam et" yok; Ayarlar'dan açılan tam sihirbazda duruyor.
- **Genel Bakış:** İşlemci, ekran kartı, bellek, disk ve sıcaklık canlı; güvenlik, sistem, görev, sürüm ve öğrenme durumu tek satırda. Ölçülemeyen değer "—" görünür.
- **Yanıt kartları:** Karşılaştırma, haber, video, hesap ve yol tarifi soruları kendi kartıyla yanıtlanır. Sohbette gerçek adımlar ve geçen süre görünür; yanıtlar önce sonucu söyler.
- **Anahtarsız arama:** Genel bilgi, yazılım hatası, deprem, Debian sürümü ve makale soruları doğrudan açık resmî kaynaklara sorulur. Bütün web taranmaz.
- **Rust:** Dosya adı arama, dosya içinde arama ve Türkçe sözcük ayırma Rust'a taşındı; ev klasöründe dosya arama bu dizüstünde 3,9 saniyeden 0,5 saniyeye indi. Python yedeği duruyor.
- **Güncelleme bildirimi:** Zorunlu sürüm eski sürümü kilitler; istenmeyen isteğe bağlı sürüm bir daha sorulmaz.

### Güvenlik ve Düzeltmeler
- **Onay:** Yanıtlanmayan soruda ileti gönderilmez. "Kalıcı olarak sil" artık her zaman sorulur.
- **Kurulum sihirbazı:** 0.4.1'de görünmeyen Arama ve Özet sayfaları geri geldi. Eksik sistem paketleri tek seferde kurulur; `pkexec` olmayan Debian'da uçbirim yolu verilir.
- **MK v1:** Başka pencereye yazılmaz, öne gelmeyen pencere hazır sayılmaz, görülmeyen sonuç "tamam" diye bildirilmez, aynı hata üç kez olursa görev durur. Adıyla istenen bilinen sitelerin giriş ve arama sayfası ile hücre biçimlendirme gereksiz yere sorulmaz; başka her adres sorulur. Yanıt vermeyen onay denetçisi görev sonuna kadar ret sayılmaz. Yazarken odak başka alana kayarsa durur; adıyla istenen betik ve harfi harfine yazılan komut sorulmaz; bir komuta verilen onay başka komuta geçmez.
- **Yanıt:** Yanıtın içindeki resim adresi kendiliğinden istenmez.
- **Geri alma:** Önceki sürüme dönülürken Python paketleri de döner.
- **Arch:** Yetkili yardımcı güncellemesi dağıtımın paket listelerini yenilemez; kısmi yükseltme olmaz.
- **Arama:** Yavaş sağlayıcı beklenmeden yedeğe geçilir. Bilgisayar incelemesi yanıtı sonuç bölümünü korur.
- **Öğrenme:** Silinen ya da kapatılan kayıt geri gelmez; 200 ders ve 100 beceri sınırı her bakımda korunur. Kartta başarı oranı, son kullanım ve kaynak görünür.
- **Ayarlar:** "Hakkında" en sonda; sesli karşılama ve ses motoru tek yerde.
- **Güncelleme:** `openssl` yoksa "bozuk imza" yerine gerçek neden söylenir.

## [0.4.1] - 2026-12-31

### Güvenlik ve Düzeltmeler
- **MK v1 başlamıyordu (çıkış kodu 1):** KWin betik numarası çakışınca “KWin pencere listesini vermedi” hatası oluyordu; yanıtsız betik artık yeni adla yeniden yüklenir.
- **Pencereyi kapatma:** “Sistem tepsisine al” kapalıyken X uygulamayı tamamen sonlandırır.
- **Google girişi:** `xdg-dbus-proxy` eksikse `agy` başlatılmaz ve kurulum komutu gösterilir; önerilen kurulum paketi kurar.

## [0.4.0] - 2026-12-31

### Yenilikler
- **Kurulum sihirbazı (M8):** Koyu lacivert/antrasit KDE Plasma estetiğinde sadeleştirilmiş tasarım. Küre ve animasyonlu orb olmadan karşılama ekranı, varsayılan Önerilen kurulum, Minimal kurulum ve ayrı Gelişmiş ayarlar; en az bir desteklenen yapay zekâ hesabı bağlantısı adımı ve isteğe bağlı hitap tercihi.
- **Rust çekirdek geçişi (M2):** `yaver_core` yerel hızlandırma katmanı (`src/yaver_linux/_native/x86_64/libyaver_core.so`) genişletildi ve ekran parça eşleştirme (`image_match.py`) Rust'a taşındı (`YAVER_DISABLE_RUST=1` ile Python geri dönüşü korunur).
- **Genel performans (M4):** Ekran algılama/OCR hızlandırmaları ve tembel modül yükleme iyileştirmeleri; ölçüm aracı (`tools/olc_performans.py`) eklendi.
- **İnternet arama sistemi (M6):** Arama hızlandırma, bekleme/tekilleştirme (cooldown/singleflight), sağlayıcı hatasında otomatik yedek geçişi, kota ve güvenli anahtar yönetimi; API anahtarsız ücretsiz arama seçeneği korundu.
- **Birleşik 15 günlük geliştirmeler (M1):** Bölünmüş Ayarlar ve Sağlık sayfaları, Ctrl+K komut paleti, yazılı karşılama ana sayfası, az bellekli ses iyileştirmeleri, `dbus_wait.py`, parola karartma (`secret_areas.py`), pano güvenliği, görev hafızası ve adım günlüğü.

### Güvenlik ve Düzeltmeler
- **Güvenlik ve görev yönetimi (M7):** Muhafız, kalıcı yasaklar, görev sürekliliği, geri alma, doğrudan ham `(x, y)` tıklama kapısı ve `strategy_monitor.py` `missing_note` düzeltmesi doğrulandı.
- **Sistem temizliği (M3):** Kullanılmayan eski değerlendirme betikleri ve kalıntılar temizlendi; eski V1/V2 motorları ana ürüne alınmadı.
- **Birleştirme düzeltmeleri (M1):** Dağıtım/güncelleme güvenliği, ön-sürüm sıralaması, uygulama menüsü kısayol davranışı ve birleştirme regresyonları giderildi.

### Bilinen sınırlar
- MK v1 için hazırlanan R4 iyileştirmeleri doğrulama ve canlı masaüstü kabul testleri tamamlanmadığı için bu sürümde ayrı `r4-dogrulama-20261231` dalında tutulmaktadır (`0.4.0` içinde `0.3.0` tabanlı MK v1 ikilisi korunur).
- Canlı KDE Plasma Wayland masaüstü kabul testleri, ana CachyOS/AMD bilgisayardaki gerçek mikrofon/hoparlör ses testleri ve API anahtarlı canlı Tavily/Serper doğrulaması henüz yapılmamıştır.
- 0.3.0 kurulumundan 0.4.0'a ilk uygulama içi güncellemede hazır Rust/MK v1 ikilileri (`src/yaver_linux/_native/` ve `tools/mk1/ikili/`) taşınır; `rust/` kaynak ağacı 0.3.0 güncelleyicisinin yönetim listesinde yer almadığı için bir sonraki güncellemede eklenir (çalışma zamanını etkilemez).

### Güvenlik ve Düzeltmeler
- **MK v1, yazarken odak denetimi:** Bir alan doldurulurken seçme ve silme tuşlarından hemen önce odağın hâlâ o alanda olduğu denetlenir. Yazı yarıda kalırsa kaç harfin yazıldığı bildirilir.
- **Google girişi:** `agy` 1.6.7 anahtarlıktaki giriş kaydının adını değiştirdi; Yaver artık eski ve yeni adı tanır. Anahtarlıktaki başka kayıtlar kapalı kalır.
- **MK v1 başlamıyordu:** Açık ama boşta duran sohbet bağlantısı artık "meşgul" sayılmaz; masaüstü görevi başlar.
- **MK v1, temiz oturum:** Her görevden sonra aynı `agy` sürecinde yeni oturum açılır; önceki görevin metni ve ekranı sonrakine geçmez. Oturum yenilenemezse MK v1 kapanır ve sonraki görevde temiz açılır.
- **MK v1, sıcak bekleme:** Boşta kapanma süresi 2 dakikadan 10 dakikaya çıktı. Bellek azalırsa MK v1 beklemeden kapanır.
- **MK v1, başlama süresi:** `agy` yavaş açıldığında görev 15 yerine 30 saniyeye kadar bekler.
- **MK v1, Qt çökme önlemi:** Yerel programlarda etiket, başlık ve düz yazıların içi sorulmaz; Qt 6.8 bağlantılı yazılarda bu soruda çökebiliyor. Web sayfalarının okunması değişmedi.

## [0.3.0] - 2026-12-30

### Yenilikler
- **MK v1, yeni fare ve klavye motoru:** "hesap makinesini aç, 3846 çarpı 57 kaç eder", "KWrite'a şunu yaz ve kaydet" gibi işleri programların içinde kendisi yapar. Tam Yetki modunda istediğin iş için ayrıca onay sormaz; silme, dışarı gönderme gibi kritik ve istemediğin adımlar korunur. "Dur" yazınca durur.
- **MK v1'i açmak için:** Ayarlar'da "MK v1 · Masaüstü kontrolü" iznini bir kez aç. Hazır gelir, ek program kurman gerekmez (64 bit Intel/AMD).
- **Yazım hatası hoşgörüsü:** "hesap makiesini aç", "fierfox aç" gibi küçük yanlışlarda doğru uygulamayı bulur.

### Düzeltmeler
- Paket adı aranırken pencere artık donmuyor; arama sürerken "dur" diyebilirsin.
- "kate'te belgeyi kapat" gibi bir istek artık programın tamamını kapatmıyor.

### Bilinen sınırlar
- MK v1 gerçek kullanımda yalnız Debian 13 + KDE Plasma (Wayland) üzerinde denendi. CachyOS/Arch ve başka masaüstleri henüz denenmedi.
- Bir masaüstü işi yavaş bilgisayarda yaklaşık 20 saniye sürebilir. Çift tıklama bazı programlarda tutmayabilir.
- Yanlış yazılmış paket adları ("krulr kur") henüz kendiliğinden düzeltilmiyor.

## [0.2.0] - 2026-12-30

Bu güncelleme **zorunludur**. Sen kurana kadar Yaver uyarıyı gösterir ve değişiklik yapan işlerde her seferinde onay ister. Hesapların, ayarların, hafızan ve dosyaların korunur; internet yokken kısıtlama uygulanmaz.

### Yenilikler
- **Uygulama kurma ve kaldırma (Debian/Ubuntu):** "kruler kur", "kruler kaldır" yazman yeterli. Yaver paketi bulur, parolanı sistemin kendi penceresi sorar, sonuç denetlenir.
- **Tam Yetki'de gereksiz onay yok:** Açıkça istediğin uygulama açma, kurma, dosya taşıma ve düzenleme gibi işler ayrıca sorulmaz. Kalıcı silme, sistem dosyası ve gizlilik gibi önemli işler bir kez sorulur. İstemediğin bir işi Yaver kendiliğinden yapmaz.
- **Enter gönderir:** Sohbette Enter mesajı gönderir, Shift+Enter alt satıra geçer.
- **Uygulama simgesi:** Yaver her kurulumda uygulama menüsünde kendi simgesiyle yer alır. Simge eksikse ya da eski klasörü gösteriyorsa Yaver açılışta kendisi tamamlar; terminal gerekmez.
- **Yenilenen kurulum sihirbazı:** Dağıtımını tanır, eksikleri Türkçe anlatır. Normal ve minimal kurulum seçilebilir; ses modelleri kendiliğinden hazırlanır.

### Düzeltmeler
- Güncelleme yarıda kesilirse önceki sürüme güvenle dönülür.
- Bozulan kayıtların onarımında veri kaybı olmaz; Yaver kendi sesini komut sanmaz.
- Yazılı "dur" görevi hemen durdurur; görev sürerken yazdığın yeni talimat kaybolmaz.
- Yaver yalnız kendi açtığı tarayıcı sekmesini okur ve kapatır; öteki sekmelerine dokunmaz.
- Ekran okuma ve sayfa açma hızlandı; "tamamlandı" yalnız sonuç doğrulanınca yazılır.

### Bilinen sınırlar
- Uygulama kurma ve kaldırma gerçek bilgisayarda Debian 13 üzerinde denendi. Bu sürümün yenilikleri CachyOS/Arch üzerinde gerçek bilgisayarda henüz denenmedi.
- Debian/Ubuntu'da paket adını tam yazmazsan arama sırasında pencere yavaş bilgisayarda birkaç saniye donabilir; sonraki sürümde düzelecek.
- Fare ve klavye için geliştirilen yeni motor bu sürümde yok; hazırlanıyor.

### Teknik ayrıntılar

#### Debian/Ubuntu Uygulama Yönetimi, Pano ve Yerel İstekler (30 Aralık 2026)
- **Tam Yetki modunda kapsamlı onaysız işlem ve tek onay haritası (`catalog.py`, `package_policy.py`, `apt_worker.py`, `packages.py`, `actions/controller.py`, `actions/tasks.py`, `agent/boundaries.py`, `PackageReview.qml`, `TaskActionCard.qml`, `docs/onay-haritasi.md`):** Kararı tek `evaluate_approval_policy` işlevi verir. Tam Yetki'de kullanıcının kendi mesajıyla açıkça istediği sıradan işlemler (uygulama aç/kapat, ev klasöründe geri alma kayıtlı dosya işlemleri, adı verilen hassas olmayan dosyayı siteye yükleme, sıradan masaüstü ayarı, tam adla istenen tek paket kurma/kaldırma) onaysız yürür; kritik/hassas/belirsiz/kaynağı kullanıcı dışı işlemler ve >20 dosyalık toplu işler ikinci ek pencere olmadan tek onayda kalır (yalnız yedek hatası ayrı onayını korur).
- **Debian/Ubuntu `apt` / PackageKit akışı (`apt_worker.py`, `packages.py`, `package_worker.py`, `app_install.py`, `controller.py`):** Debian/Ubuntu ailesinde uygulama arama, değişiklik yapmayan önizleme (`ONLY_TRUSTED | SIMULATE`), Yaver onayı, sistemin Polkit yetkilendirmesi (`ONLY_TRUSTED`) ve kurulum/kaldırma sonrası sürüm doğrulaması eklendi. Kabuk komutu, `apt-get`, `sudo` veya `pkexec` kullanılmaz. Kaldırmada temel sistem ve masaüstü meta paketleri korunur; kurulum planı kaldırma/düşürme içerirse reddedilir. Arch/pacman davranışı korundu. *(Debian 13'te gerçek kurma ve kaldırma denendi (kruler).)*
- **Sohbet kutusunda Enter davranışı (`ChatPanel.qml`):** Ana Enter (`Key_Return`) ve sayısal bölüm Enter'ı (`Key_Enter`) ortak bir işlevle mesajı gönderiyor; Shift ile ikisi de yeni satır ekliyor. Girdi yöntemi harf birleştirirken ve gönderim reddedildiğinde yazı silinmeden korunuyor.
- **Paket işlemlerinde tek onay adımı (`PackageReview.qml`):** Sıradan paket kurma ve kaldırmada ikinci onay penceresi kaldırıldı; kart paket ayrıntısını gösterip doğrudan "Onayla ve kur" / "Onayla ve kaldır" ile `approve()` çağırıyor. Plan değişirse düğme en az 1 sn kapalı kalıp "Plan değişti" gösterir; yedek hatası, çoklu/ek kaldırma, kritik paket ve sistem güncellemesinde ikinci pencere korunur.
- **Tam Yetki modunda tek onay (`package_policy.py`, `packages.py`, `apt_worker.py`, `app_install.py`, `catalog.py`, `TaskActionCard.qml`):** Tam Yetki modunda sıradan `apt` kurma ve tek hedef kaldırmada doğrudan sistemin Polkit parola penceresi açılıyor; parola hatırlanıyorsa veya etkileşimsiz Polkit denetimi başarısızsa işlem başlatılmadan kartta tek düğmeyle onay isteniyor. `TaskActionCard.qml` sıradan işlemlerde tek düğmeyle onaylarken kritik ve belirsiz işlemlerde ikinci onay penceresini koruyor.
- **Türkçe uygulama arama (`app_install.py`, `system_ops.py`):** `run_safe_argv(language=)` desteğiyle Debian'da arama sırası tam ad → Türkçe AppStream → `apt-cache` olarak güncellendi; belirsiz eşleşmelerde tahmin yapılmayıp aday listesi gösterilir.
- **Kurulum sihirbazı, pano ve yerel istek düzeltmeleri (`setup_info.py`, `setup_wizard.py`, `clipboard_owner.py`):** Dağıtıma göre paket/portal tespiti, pano sahipliği ve yerel istek ayrımı iyileştirildi.
- **Güncelleyici (`venv_updater.py`):** `packaging` paketi kurulu değilken Python sürüm uyumu denetlenmeden "uygun" sayılıyordu; artık bu durumda da denetlenir.

#### Kurulum ve Gizlilik (22 Aralık 2026)
- **Normal ve minimal kurulum (`kur.sh`, `setup_wizard.py`):** `./kur.sh --normal` ses modelleri ve masaüstü kontrol motoru dahil her standart özelliği hazırlıyor; `./kur.sh --minimal` yalnız çekirdeği kuruyor. Güncelleme seçilen türü koruyor. Sihirbazda aynı iki seçenek var; bir bileşen inmezse diğerleri yine kuruluyor.
- **Ses modelleri (`model_assets.py`):** Konuşma tanıma modelini hiçbir kurulum adımı indirmiyordu. Türkçe Piper sesi de üst proje dosyayı 11 Aralık'ta değiştirdiği için temiz kurulumda inmiyordu. İki model artık sabit sürümden ve SHA-256 denetimiyle iniyor.
- **Doğal ses belleği (`pocket_worker.py`):** Pocket TTS dil bölümünü 8 bit ağırlıklarla çalıştırıyor. Konuşma sonrası bellek 856 MB yerine 662 MB, ilk ses yaklaşık iki kat erken. Whisper ile geri yazdırmada anlaşılırlık aynı kaldı.
- **Görev dışı sekmeler (`tab_ownership.py`, `desktop_backend.py`):** Yaver bir görev için sayfa açtıktan sonra kullanıcının diğer sekmeleri okunmuyor, görüntüsü alınmıyor, oraya girdi gitmiyor. Sekme şeridine tıklanmıyor. Yanda duran kullanıcı tarayıcısı ekran görüntüsünde boyanıyor. Yaver yalnız kendi açtığı sekmeyi kapatıyor.

#### Bilgisayar Kontrolü ve Sağlayıcı Geçişi (22 Aralık 2026)
- **Enter güvenliği (`boundaries.py`, `desktop_backend.py`):** Tarayıcıda Enter, imlecin bulunduğu alana göre gönderiliyor. Arama ve adres kutusunda serbest; konu başlığında ya da yayımlama düğmesi olan sayfada tanınmayan bir alanda basılmıyor. Sohbet uygulamalarında Enter mesaj göndermek sayılıyor.
- **Yalnız arama isteyen işler (`preference_contract.py`, `authorization.py`):** "Şunu ara, adını yaz" gibi isteklere rehber biçimi kuralları eklenmiyor ve yeni konu başlığına metin yazılmıyor.
- **Hız (`quick_tasks.py`, `desktop_control.py`):** Adı yazılmış dosyayı bulma ve açma modelsiz yapılıyor. Sayfa açmada sabit 8 saniyelik bekleme kalktı. Açılan sayfanın ekranı istenirse aynı yanıtta geliyor.
- **Doğrulama duvarı (`continuation.py`, `playwright_worker.py`):** Sayfa kullanıcının kendi tarayıcısında istendiyse, ayrı tarayıcı engellenince iş kullanıcının tarayıcısında sürüyor.
- **Dosya penceresi (`desktop_backend.py`, `boundaries.py`):** Dosya seçme penceresine serbest metin, tuş veya tıklama gönderilmiyor; yalnız denetimli dosya seçimi kullanılıyor. Birden fazla dosya seçilebiliyor ve her biri ayrı denetleniyor.
- **Yanlış "Kısmen tamamlandı" (`continuation.py`):** Editöre yerleştiği doğrulanan yerel görseller sayılıyor.
- **Öğrenme (`places.py`, `procedures.py`, `store.py`):** Aynı sitede benzer iş istendiğinde daha önce çalışılan sayfanın adresi modele öneriliyor. Yalnız olağan ekran adımlarını sayan dersler üretilmiyor; eskileri silinmeden arşivleniyor. Kullanıcının araya girmesi yöntem hatası sayılmıyor. Deneme kayıtları silinmeden ayrılıp geri alınabiliyor.
- **Tıklama ve bekleme sonrası kare (`desktop_backend.py`, `screen_share.py`):** Yanıta eklenmesi gereken güncel ekran, bir imza uyuşmazlığı yüzünden hiç gelmiyordu. Artık geliyor. Ekran tepki vermediyse yanıt bunu söylüyor; süren hareket "duruldu" sayılmıyor.
- **KWin betik numarası çakışması (`kwin_native.py`, `status_orb.py`):** Başka bir programın betiği aynı numarayı aldığında pencere okuması ve küre betiği sonraki numaraya geçiyor. Geçici hata, yavaş yedek yolu oturum sonuna kadar değil 15 saniye kullandırıyor.
- **Yinelenen izin ekranı (`screen_restore.py`, `screen_share.py`, `portal_input.py`):** KDE portal hizmeti çöktüğünde veya yeniden başladığında kayıtlı izin silinmiyor. İzni sahibi geri alırsa siliniyor.
- **Yanlış "Tamamlandı" (`turn_outcome.py`, `continuation.py`):** Tıklamanın sonucu ayrıca okunmadan görev tamamlanmış sayılmıyor. Web araması veya paylaşım durumu gibi ekranı görmeyen okumalar kanıt sayılmıyor; eksik okuma önce modelden isteniyor.
- **Durum küresi (`status_orb.py`):** Bırakıldığı yer kaydediliyor ve yeniden açılışta uygulanıyor.
- **Önce abonelik (`fallback.py`, `controller.py`, `SettingsPage.qml`):** Ücretli API, kayıtlı sıra ne olursa olsun yalnız kullanılabilir aboneliklerin tamamı tükenince seçiliyor. Herhangi bir abonelik yenilenince ücretli API bırakılıyor. Bütçe sınırı ve ayrı izin değişmedi.
- **Ekran sorusunda donma (`desktop_backend.py`):** İmleç altındaki öğenin taraması yavaş pencerelerde arayüzü saniyelerce donduruyordu. Tarama 0,6 saniyede bırakılıyor; aynı yavaş pencere iki dakika yeniden taranmıyor.
- **Açılıştan sonraki ilk soru (`controller.py`):** Kayıtlı sağlayıcının kotası doluysa kullanılabilir abonelik açılışta hazırlanıyor. Ücretli API önceden açılmıyor. Bağlantı kurulurken yazılan ikinci mesaj ilkine ekleniyor.
- **Onay beklerken yazılan talimat (`controller.py`, `codex_runtime.py`, `runtime.py`):** Onay kartı açıkken yazılan değişiklik artık kaybolmuyor: bekleyen işlem çalıştırılmadan geri çekiliyor, değişiklik uygulanıyor ve yeniden onay isteniyor. Yazılı "evet" onay sayılmıyor; onay yalnız karttaki düğmeyle veriliyor.
- **Süren işte düzeltme (`continuation.py`):** "Son cümleyi sil" gibi istekler yeni görev sayılıp süren işi iptal etmiyor.
- **Gereksiz onay kartı (`desktop_backend.py`):** "Konu aç" adlı bir tarayıcı sekmesine geçmek yayınlama sayılmıyor. Sayfadaki yayınlama düğmesi hâlâ onay istiyor.
- **Yanlış yönlendirme (`local_system.py`):** Forum, taslak veya sekme üzerinde iş isteyen metinler yerel sistem yanıtına düşmüyor.
- **Güvenlik yanıtları (`app_context.py`):** Yalnız gerçekten eski olan veri eski diye anılıyor. İlk üç uyarının kanıtı, olası nedeni ve zamanı modele iletiliyor.
- **Kısa işler modelsiz (`quick_tasks.py`, `media_control.py`):** Hesap makinesi, uygulama açma/kapatma, sekmeye geçme, pencere büyütme ve video denetimi modele sorulmadan 0,2–4 saniyede yapılıyor. Tanınmayan her istek modele gidiyor.
- **Süren işe konuşarak karışma (`continuation.py`, `controller.py`, `control_presence.py`):** Araya giren ilgisiz soru görevi kapatmıyor. "Ne yapıyorsun" hemen yanıtlanıyor. Yaver'e yazmak "kontrolü devraldın" sayılmıyor. Başka bir iş istenirse yarım görev saklanıyor; "önceki işine devam et" ile sürüyor.
- **Görsel yapıştırma (`image_match.py`, `clipboard_owner.py`, `portal_input.py`):** Metin, hedef uygulama okumadan panodan kaldırılmıyor. Yapıştırılan görselin ekranda göründüğü yerel olarak doğrulanıyor.
- **İzin kuralı değişikliği (`boundaries.py`):** Tam erişimde, isteğinde klasörünü açıkça yazdığın görseller için ayrıca onay istenmiyor. Gizli dosya, sembolik bağlantı, görsel olmayan dosya ve adı geçmeyen klasör için onay sürüyor.
- **Görev sürerken yazılan talimat (`authorization.py`, `control_presence.py`):** Yazdığın sınır ("dosyaları değiştirme") görevin geri kalanında geçerli. Sen yazarken bekleyen tıklama veya tuş, yeni talimatından sonra artık gönderilmiyor.
- **Yanıtsız kalan istek (`providers/codex.py`):** ChatGPT isteği kabul edip 25 saniye hiçbir belirti vermezse istek bir kez yeniden gönderiliyor. Bir araç çalıştıysa veya düşünme başladıysa yinelenmiyor.
- **Dosya arama (`files.py`):** Arama 6.000 ögede kesilip "yok" demiyor. Türkçe harf ve tire farkı aramayı etkilemiyor.
- **Video (`media_control.py`, `video_research.py`):** "30 saniye ileri sar" istenen kadar sarıyor. Oynatıcı daha az atladıysa yapıldı denmiyor. Türkçe video aramasında önce konu, sonra dil eşleniyor.
- **Muhafız açıklamaları (`app_context.py`, `local_skill_router.py`):** Kimliği belirlenemeyen bir erişimde, aynı saniyede başlayan sistem servisi olası kaynak olarak gösteriliyor. Uyarı ve önem düzeyi değişmiyor. "Neden" sorusu hazır özetle geçiştirilmiyor.
- **Öğrenme istatistiği (`learning/store.py`, `distiller.py`):** Farklı büyüklükteki işler artık eşdeğer sayılıp karşılaştırılmıyor. Yeterli veri yoksa hız yüzdesi yazılmıyor.
- **Küçük ekran bölgesi okuma (`ocr_worker.py`):** 430 ms yerine 12 ms sürüyor.
- **Yazılı "dur" (`continuation.py`, `controller.py`):** Süren görev modele sorulmadan hemen duruyor. Onay kartı açıkken "iptal" yalnız kartı reddediyor.
- **Bir iletide iki istek (`local_system.py`, `local_router.py`, `catalog.py`):** "Diskte ne kadar yer kaldı ve belleği en çok hangi uygulama kullanıyor" sorusunda ikinci soru sessizce düşüyordu. İki bağımsız istek varsa ileti modele gidiyor.
- **Tek dosyaya konan yasak (`boundaries.py`):** "Test dosyasını değiştirme" yalnız o dosyayı koruyor, istenen düzenlemeyi durdurmuyor. Birden çok şey sayıldığında veya iş bütün klasörü kapsadığında yasak genel sayılıyor.
- **Başka yolla üretilen dosya (`turn_outcome.py`, `video_studio.py`):** İstenen dosya ikinci bir yöntemle üretildiyse görev "Kısmen tamamlandı" görünmüyor.
- **Yazıyla tıklama (`desktop_backend.py`):** Model koordinat aramak yerine düğmenin yazısını söylüyor; yerini Yaver o anki ekranda buluyor. Yazı henüz yoksa bekliyor, birden çok yerdeyse hiçbirine basmıyor. Yanıtlar ekrandaki yazıları ve son işlemden sonra değişenleri taşıyor. Okuma bilgisayarda yapılıyor, görüntü kaydedilmiyor.
- **Tek çağrıda ardışık adımlar (`desktop_backend.py`):** Dizi, önceki adımın ekrandaki tepkisini bekliyor. Kullanıcı yeni bir şey yazınca içinde bulunduğu adımdan sonra duruyor.
- **Sayfa açma (`desktop_control.py`):** Başlığında site adı geçmeyen sayfada 7,5 saniye boşuna beklenmiyor. Aynı sitenin eski sekmesi yeni sayfa sanılmıyor.
- **Ekran okuma (`ocr_worker.py`):** Değişmeyen satırlar yeniden okunmuyor; ilk okuma da yaklaşık üçte bir kısaldı.
- **Yerel sunucu sayfası (`local_devices.py`):** İletide yazılan `127.0.0.1:port` adresi kullanıcının tarayıcısında açılabiliyor. Yazılmayan yerel adresler kapalı.
- **Öğrenilen sayfa (`places.py`):** İşe yarayan sıra düğme adlarıyla saklanıyor. Koordinat ve yazılan metin saklanmıyor.
- **Güvenlik (`safety_constitution.py`, `authorization.py`, `clipboard.py`, `sensitive_text.py`, `admin_policy.py`):** Erişilebilirlik araçları da yayımlama, pano ve tehlikeli tuş denetiminden geçiyor. `rm -fr`, `find -delete`, "indir ve çalıştır" gibi biçimler yakalanıyor. Bütün araç çıktıları gömülü talimat için taranıyor; şüphe aynı görevin sonraki iletisinde de sürüyor. Daha çok anahtar biçimi gizleniyor. udev ve systemd ayarlarında yalnız izin verilen anahtarlar yazılabiliyor.
- **İkinci güvenlik incelemesi:** Yazıyla verilen "Gönder", "Satın al" ve "Sil" düğmeleri tıklamadan önce adıyla da denetleniyor; yazı sonradan başka bir düğmede belirirse basılmıyor. Parola ve ödeme pencerelerinde yazı aranmıyor. Sistem korumasını kapatan ayar dosyaları onay istiyor; udev yorum satırıyla kural gizlenemiyor. Şüpheli sayfa uyarısı mod değişince kaybolmuyor. Onay kartı seçilen bütün dosyaları yazıyor. Yan yana duran "Değiştir" ve "Güvenlik" düğmeleri artık saldırı sanılmıyor.
- **PDF düzeni (`documents.py`):** Kenar boşluğu 2 cm. Tablo hücrelerinde iç boşluk var. Görsel sayfa sınırında bölünmüyor.
- **Öğrenme Merkezi (`presenter.py`, `store.py`):** Toplam token önbelleği de içeriyor. Farklı büyüklükteki işler için hız karşılaştırması gösterilmiyor.
- **Araçlar:** `tools/tam_regresyon.sh`, `docs/REGRESYON.md` ve gerçek forumlara dokunmadan deneme için `tools/yerel_forum/`.

## [0.1.0] - 2026-12-21

### Gerçek Kullanım Hataları ve Sesli İletişim Düzeltmeleri (21 Aralık 2026)
- **Onay, kullanıcı müdahalesi ve görev kartı tutarlılığı (`authorization.py`, `yaver_core_mcp.py`, `service.py`, `controller.py`, `control_presence.py`, `strategy_monitor.py`, `continuation.py`, `task_context.py`):** Onay kartı açılırken ve onay/`Devam Et` tıklanınca `ControlPresence` durdurularak Yaver'in kendi düğmelerinin `user_takeover` sanılması ve kilidin takılı kalması giderildi; normal fare/klavye müdahalesi koruması korundu. `boundary:data_transfer` onayı yalnızca aynı görev kapsamı, dosya ve doğrulanmış hedef host için saklandı; hedefi bilinmeyen onaylar fail-closed olarak başka sitelere taşınmıyor. Sonradan başarıyla tamamlanan adımlar `failed_methods` / açık kriterlerden düşürülüyor; eski görev kartlarında `Devam Et` kapatılıp reddediliyor; çelişkili devam metinleri sadeleştirildi.
- **Hedef doğrulaması ve kare tekilleştirme (`hybrid_loop.py`, `turn_outcome.py`, `task_context.py`, `desktop_backend.py`, `strategy_monitor.py`, `codex_runtime.py`):** Gerçek araç kayıtlarından (`RuntimeToolRecord`) üretilip SQLite kontrol noktasında saklanan `goal_targets` ile `IndependentOutcomeVerifier.verify_goal_outcomes` görev özeti ve kalıcı `completed`/`partial` durumuna bağlandı; kaynaksız model beyanları ve editör URL'leri yayın kanıtı sayılmıyor, önceki/denenmemiş hedefler birleştirme sırasında korunuyor, yan etkili doğrulanamayan hedeflerde kör tekrar engelleniyor. Kartlarda ham araç/durum adları Türkçeleştirildi. `portal_run_batch` içinde `wait_for_change` sonrası çift `capture_screen` yakalaması ve tüm `desktop.*` araçları arasında aynı `frame_signature` karesinin tekrar modele gönderilmesi önlendi.
- **Güvenli sesli onay ve ret (`controller.py`, `actions/packages.py`, `audio/conversation.py`, `codex_runtime.py`, `yaver_core_mcp.py`):** Bekleyen sistem güncellemesi, paket işlemi ve ajan araç onayları için doğal Türkçe sesli onay/ret (`"Evet, onaylıyorum"`, `"Güncellemeyi onaylıyorum"`, `"Tamam, devam et"`, `"Hayır, iptal et"`, `"Vazgeçtim"`) erken onay yönlendiricisine bağlandı; `PackageService.hasReview` ve 120 sn otomatik süre dolumu zamanlayıcısı eklendi; hoparlör TTS yankı koruması (`is_likely_tts_echo`), olumsuz kalıp önceliği (`"onaylamıyorum"`), birden fazla bekleyen işlemde belirsiz onay reddi, Btrfs yedek/Polkit ve pencere odak sınırları korundu.
- **Bağımsız görev yaşam döngüsü (`continuation.py`, `task_context.py`, `authorization.py`, `turn_outcome.py`, `controller.py`, `agent/service.py`, `codex_runtime.py`, `acp_runtime.py`):** Genel Türkçe `classify_turn_relation()` ile iptal, onay yanıtı, gerçek takip/canlı yönlendirme ve bağımsız yeni görev ayrıştırıldı; tamamlanan görev kapatılıp arşivlenerek eski adımların, checkpoint'lerin, sözleşme kriterlerinin ve Root yetki kapsamının yeni bağımsız göreve taşınması engellendi.
- **Tekil onay kartı ve durum makinesi (`turn_outcome.py`, `continuation.py`, `app_install.py`, `controller.py`, `ChatPanel.qml`, `PackageReview.qml`):** `awaiting_approval` (`Onay bekliyor`) ve `awaiting_authorization` (`Yetkilendirme bekleniyor`) durumları eklendi; onay bekleyen işlemler artık `"Kısmen tamamlandı"` sayılmıyor ve ikinci bir `Kısmi sonuç / Devam Et / İptal Et` kartı oluşturulmuyor; `PackageReview.qml` sadeleştirilip Türkçe virgüllü özet ve sesli onay notuyla güncellendi.
- **`"Yaver uyan"` ve PipeWire AEC düzeltmeleri (`wake_word.py`, `providers.py`, `devices.py`, `conversation.py`, `VoiceSettings.qml`):** Wake 1. geçişinde `beam_size=3` ve sadeleştirilmiş VAD, Türkçe Whisper-base varyantları + 2. tarafsız doğrulama, `_noise_floor` üst sınırı (`0.008`), `704 ms` burst sessizlik penceresi, standby→aktif geçişte PipeWire AEC korunumu (`keep_aec=True`), eşleşmeyen wake sonrası `PostWakeCarry` temizliği ve `VoiceSettings.qml` `"Hassasiyet"` etiketi düzeltildi.
- **Sesli yanıt hızı (`pocket_worker.py`, `synthesis.py`, `worker.py`, `providers.py`, `devices.py`, `conversation.py`, `local_router.py`, `local_system.py`, `rich_content.py`):** Aktif sürekli sesli oturumda STT/TTS işçileri 180 sn sıcak tutularak tur ortası cold-load kaldırıldı; Pocket TTS `model.stream()` ilk ~350 ms akışlı parçayla medyan TTFA `667,4 ms → 235,3 ms` (`-%64,7`) seviyesine indi; STT/Pocket bellek kırpmaları yanıt sonrasına taşındı; STT çift-decode eşiği `-0.48` (`<4 sn` için `-0.55`) olarak güncellendi; NumPy vektörize `output_pcm` (`0,43 ms`), 2 sn `_system_sink` önbelleği ve sıfır-LLM yerel saat/tarih yönlendirmesi (`0,03 ms`) eklendi.

### Sürüm Öncesi Kurulum, Paketleme ve Dağıtım Hazırlığı (21 Aralık 2026, öğleden sonra)
- **Kurulum kökü çözümleyicisi (`paths.py`):** Kaynak deposunda veriler `<depo>/.runtime` içinde kalır (mevcut kullanıcı verisi taşınmaz); wheel/pip kurulumunda kök `$XDG_DATA_HOME/yaver-linux` olur ve servislerin çağırdığı `yaver` başlatıcısı otomatik yazılır. 28 modülde dosya derinliğinden türetilen depo kökü (`parents[2]/[3]`) kaldırıldı; wheel kurulumunun verilerini `site-packages` yanına yazması kök nedeninden düzeltildi.
- **Paket içi logo ve masaüstü kaydı:** Onaylı PNG/SVG logolar bayt bayt pakete eklendi, QML logo yolları paket içine alındı; `.desktop` dosyası tema simge adını (`Icon=yaver-linux`) kullanıyor. Masaüstü kaydı kurucusu pakete taşındı (`python -m yaver_linux.desktop_entry`); sihirbazın menü kaydı adımı wheel kurulumunda da çalışıyor.
- **Bağımlılıklar:** `pypdf` yeni `documents`, `opencv-python-headless` `ocr` ekstrasına eklendi; ağır paketler zorunlu değil. Lisans meta verisi PEP 639 biçimine geçti (`LICENSE` ve `THIRD_PARTY_NOTICES.md` wheel'de).
- **PKGBUILD:** Eksik `org.yaverlinux.muhafiz.policy`, `guardian-helper` (yeni `tools/build_guardian_helper.py`), `guardian-access-monitor` ve etkinleştirilmeyen `yaver-muhafiz-erisim.service` pakete eklendi; `check()` dört yardımcının protokolünü doğruluyor.
- **`kur.sh` / `kaldir.sh`:** Dağıtım/masaüstü algılama ve doğrulanmış/doğrulanmamış uyarısı, kesintiye dayanıklı devam, Türkçe hata ve çözüm, yeniden indirmeme, `--bilesen` ile sonradan bileşen ekleme, Chromium'u yalnız seçildiğinde indirme; kaldırmada Yaver süreçlerinin sonlandırılması, wheel başlatıcısı temizliği ve veri silmede ayrı açık onay. `yaver-bilgisayar-denetimi` sabit `.venv` yolu kaldırıldı.
- **İlk açılış sihirbazı 8 adım:** Hoş geldiniz, Uyumluluk, Sağlayıcı, Bağlantı, Ses, Ekran ve kontrol, Muhafız, Özet. Bağlantı yalnız gerçek testten sonra "doğrulandı" görünür; abonelik/API farkı ve OpenRouter ücretsiz seçeneği açıklandı; geçmişi olan profilde sihirbaz dayatılmaz; ses bileşeni kurulu değilse özet bunu söyler.
- **Uygulama güncelleyicisi:** Kurulumdan hemen önce imzalı manifesto yeniden doğrulanıyor (sürüm, dosya adı, SHA-256, boyut); yarım indirme `.part` ile yakalanıyor; kısmi kurulum hatasında geri dönüş; wheel kurulumunda güvenli ret ve Türkçe yönlendirme; geri alma ve zorunlu kısıt göstergelerinin metot yerine her zaman doğru sayılması düzeltildi.
- **Dağıtım denetimi:** `tools/audit_distribution.py` sdist/wheel/git içeriğinde sır, kişisel yol, veritabanı, çerez, ekran görüntüsü, anahtar, izin, lisans, SBOM ve logo özetini denetliyor; CI'ya derleme + denetim adımı eklendi.

### Doğrulanan Yeni Geliştirmeler (21 Aralık 2026)
- **Muhafız Kapalı Uygulama D-Bus Bildirim Aktivasyonu:** `desktop_notifications.py` (`HeadlessDbusNotificationRouter`, `validate_activation_route`, `activate_or_launch_yaver_route`), `guardian_daemon.py` ve `app.py` (`--open-page`, `--focus-detail`, `QLocalSocket` rota iletimi) ile Yaver tamamen kapalıyken KDE güvenlik bildirimine tıklanınca Yaver açılıp doğrudan ilgili güvenlik kartına yönlendiriliyor; açıkken ikinci örnek açılmadan mevcut sohbet korunuyor ve kötü niyetli/sahte aktivasyonlar reddediliyor.
- **Ekran Anlama Gecikmesi ve Doğal İletişim İyileştirmeleri:** `desktop_backend.py` (içerik-imzalı RAM-only bölge OCR LRU önbelleği + 2,5 sn taze ekran bağlamı yeniden kullanımı ve deterministik geçersiz kılma), `screen_awareness.py` (multimodal `error_fix` için soğuk tam ekran OCR atlama, taze kare eklendi direktifi, kısa zamirli takip soruları), `controller.py` (boş varsayılan effort indirgemesi + görsel bağlam korunumu), `rich_content.py` / `codex_runtime.py` / `antigravity_acp.py` / `ChatPanel.qml` / `TaskProgressStrip.qml` (tekil canlı durum şeridi ve 0 teknik araç/`(ACP)` sızıntısı). Hata teşhisi medyan TTFT `12,64 sn → 2,59 sn` (`-%79,5`), nesne/ayar açıklaması medyan `2,87 sn`, basit sorular `2,59 sn` (en iyi `1,07 sn`).
- **Boşta RAM Optimizasyonu, İzole Video Kontrolleri ve Kurulum Hazırlığı:** `Main.qml` içinde 9 gizli sayfanın deklaratif tembel `Loader` yapısına alınmasıyla açık pencere başlangıç RAM'i `395,9 → 239,4 MiB` (`-%39,5`, `0` QML uyarısı; güvenlik aktivasyon açılışı `181,5 MiB`) seviyesine indi; izole video oynatıcıya Tam Ekran (`F11`) ve Tarayıcıda Aç düğmeleri eklendi; `kur.sh` (kırık `install_systemd_timer` importu, video modül doğrulaması, `packaging/` yolu), `kaldir.sh`, `pyproject.toml` (`onnxruntime`), `setup_wizard.py` (`./yaver`, `./kur.sh`) ve `SetupWizard.qml` düzeltildi.
- **Hızlı Ekran Farkındalığı ve Çoklu Uygulama İletişimi:** `controller.py` içinde gerçek `desktop_backend` bağlaması, tek geçişli `get_cursor_context` + AT-SPI çift çağrı elemesi (`229 ms → ~89 ms`), hızlı 320×200 imleç kırpımı (`kwin_cursor_crop`), 7 doğal Türkçe senaryo kapsamı (`cursor_point`, `how_to_guide`, `error_fix`, `delegate_action`, `next_step`) ve basit ekran sorularında gereksiz araç/muhakeme azaltımı (`1,78–3,09 sn` basit ekran tepki süresi).
- **İzole Video Oynatıcı Süreci (Sıfır Bellek Birikimi):** Ana süreçten `QtWebEngineQuick.initialize()` kaldırıldı; `video_player_worker.py` + `video_player_host.py` ile yalnız "Oynat"a basıldığında başlatılan, `offTheRecord` gizli oturumlu, tekil ve kapatma/sohbet değişimi/tepsiye gizlemede süreç grubuyla (`os.killpg` + `PR_SET_PDEATHSIG`) tamamen sonlanan oynatıcı eklendi (5 ardışık KDE Wayland döngüsünde `105,4 → ~459 → 112,1 MiB`, `5 → 1` süreç, `+0,1 MiB` birikim).
- **Doğal Sesli İletişim ve Düşük Bekleme Tüketimi:** `vad.py` barge-in kısa `"Dur!"` komutu Silero sayacı başlatma, post-TTS hoparlör yankı sönümü, kısa Türkçe komut eşiği ve vektörize `rms()` (`3,9–4,1×` hızlanma); `wake_word.py` >3,2 sn tek-nefes uyandırma penceresi + uyarlanabilir fan gürültü tabanı (`0` boşa Silero çağrısı); `providers.py` kısa kayıtlarda 2× decode elemesi + tekilleştirilmiş kod/tablo özeti; `text.py` Türkçe sayı aralığı okunuşu (`12-15` → `"on iki ile on beş"`); `conversation.py` barge-in sonrası `_mute_reply` sıfırlama ve `StreamingSpeechSegmenter` erken ilk cümle akışı.
- **Muhafız Bildirimleri, Görev Güvenilirliği ve Öğrenme Bakımı:** `HealthSecurityPage.qml` `"Güncellemeyi takip et"` bağlantısı + `vuln:`/`python:` bildirim odak vurgusu, `automation_bridge.py` durum ve `replace_key` düzeltmesi, `guardian.py` 4 önekli geri çekme ve çift bildirim elemesi, `guardian_notifications.py` `pacman_package` tekilleştirme; `continuation.py` + `task_context.py` + `controller.py` `"Devam Et"` kontrol noktası `CompletionLedger` + `seed_failed_methods` + `Sadece Öneri` mod koruması; `learning/{auto_curator,distiller,shared_runtime,maintenance,store}.py` aday kapısı, anlamsız salt-okunur alternatif elemesi ve 8 bozuk prosedürün yedekli arşivlenmesi.
- **Maksimize Pencere Köşe Hizalaması ve Tepsi Durum Koruması:** `Main.qml`, `controller.py`, `tray_indicator.py` ile sağ üst pencere düğmeleri kesirli DPI ölçeklerinde sıfır piksel boşlukla hizalandı ve tepsiden geri açılışta maksimize/tam ekran durumu korundu.
- **Ekran Farkındalığı ve Ortak Uygulama Bağlamı:** `screen_awareness.py` (doğal Türkçe işaret soruları, KWin → `cursor_context` → AT-SPI → taze kare sırası, görmeden iddia etmeme) ve `app_context.py` (6 ekran için ekran görüntüsüz yapılandırılmış ortak bağlam, profil yalıtımı, önbellek tazelik algılama).
- **PipeWire Tekil Tüketici ve Görev Kurtarma:** `portal.py`, `screen_share.py`, `desktop_backend.py` tekil tüketici durum makinesi, deadlock koruması, taze `OpenPipeWireRemote` `fd` yenilemesi ve alternatif yöntem zinciri; `task_context.py`, `strategy_monitor.py`, `continuation.py`, `turn_outcome.py` yan etki idempotency, görev kontrol noktaları ve tekil doğal Türkçe ilerleme göstergesi (`TaskProgressStrip.qml`).
- **Muhafız Sade Kart Tasarımı, Brave v2 / Python Ayrımı ve Gerçek Güvenlik Bildirimleri:** `package_coverage.py` şema v2 (Brave Chromium sürüm doğrulaması), `coverage_scanner.py` Python `etkilenen/toplam` ve `pacman -Qo` ayrımı, aktif/yedek çekirdek ayrımı, ertelenmiş sayfalı `guardian.inspect_report`, 8 durumsal önerili sade kart veri modeli (`guardian_alerts.py`, `HealthSecurityPage.qml`) ve kapalı Yaver'de de çalışan dedup/sessiz-saat uyumlu güvenlik + düzeltme bildirim motoru (`guardian_notifications.py`).
- **Dinamik Sohbet Tasarımı ve Lazy Gömülü Video Oynatıcı:** Saatlik/haftalık hava durumu, karşılaştırma, haber, finans/zaman serisi, harita/rota, güvenli deklaratif hesaplayıcı, açılır teknik ayrıntı ve yalnız tıklanınca yüklenen `offTheRecord` gömülü video oynatıcı (`VideoEmbedCard.qml`).
- **Oyun Modu Telemetrisi ve Öğrenme Merkezi İstatistikleri:** Salt-okunur RAM/CPU/GPU/zram/PSI/Disk I/O ve Yaver/Muhafız/geliştirici ajan ayrı PSS ölçümü; Öğrenme Merkezi'nde uydurmasız gerçek A/B karşılaştırması, eskiyen ders temizliği ve güvenli ders düzenleme/devre dışı bırakma/silme.
- **Proaktif Asistan, Kişisel Sabah Brifingi, Faz 7 Kişisel Bilgi Merkezi, Güvenli Geri Alma ve Gizlilik Merkezi:** 8 sıfır-LLM yerel kontrol (`proactive_assistant.py`), kapalı zamanlayıcı uyumlu sabah brifingi, SQLite FTS5 (`0o600`, gizli/anahtar/çerez hariç, prompt-injection izolasyonlu) yerel bilgi merkezi ve birleşik Türkçe arama (`knowledge_hub.py`, `conversation_search.py`), SHA-256 doğrulamalı sonradan-değişiklik korumalı geri alma (`rollback_manager.py`) ve 7 kategorili dürüst Gizlilik Merkezi (`privacy_center.py`).

### Doğrulanan Temel Özellikler
- KDE Plasma 6 (Wayland) için tamamen Türkçe PySide6 / Qt 6 arayüzü (10 ekran, 3 tema) ve çoklu DPI Lanczos simge/sistem tepsisi desteği (`16×16`–`512×512` + `@2` HiDPI).
- Kullanıcı alanında `sudo` gerektirmeyen `./kur.sh`, geri alma yedekli `--guncelle`, `--geri-al` ve `./kaldir.sh`.
- Muhafız V2 (`yaver-muhafiz.service`) ve Zamanlayıcı (`yaver-zamanlayici.timer`) kullanıcı servisleri; genişletilmiş kapsam tarayıcısı (`extended-coverage.json`), OSV v2 / CISA KEV doğrulaması, tarayıcı yükseltme yanlış-alarm uzlaştırması ve pano gizliliği koruması.
- Bilgisayar Kontrolü V2/V3 (`kwin_native.py`, PipeWire uyarlanabilir akış, fare imleci bağlamı ve etkileşimli ekran öğretimi).
- İsteğe bağlı ücretsiz OpenRouter (`:free`) desteği (`max_price: 0`, `data_collection: "deny"`, risk/görev uygunluk sınırı, döngüsüz güvenilir sağlayıcıya geri dönüş) ve yerel kota/bekleme defteri (`quota_state.py`, `quota_wait.py`).
- Öğrenme Merkezi prosedür öğrenimi (`learning/procedures.py`), oyun modu kaynak koruması (`workload_state.py`, `config_guard.py`), video araştırması, belge dönüştürme ve güncelleme sürüm notu özeti.
- KWallet / Secret Service anahtar saklama, Bubblewrap kum havuzu, Polkit ve Ed25519 sürüm imza doğrulama altyapısı.

### Hazırlanan Finalizasyon Düzeltmeleri
- GitHub Actions `ci.yml` ve `release.yml` Node.js 24 (`@v6`) uyumu, geçerli test listesi ve `Pillow` çekirdek bağımlılığı düzeltmesi.
- `THIRD_PARTY_NOTICES.md` içinde `piper-tts` (`GPL-3.0-or-later`), `tr_TR-dfki-medium` (`CC BY-NC-SA 4.0`), `pocket-tts-turkish` ve `YARA-Forge` lisans bildirimleri.
- `packaging/PKGBUILD` SPDX lisans alanı (`GPL-3.0-or-later`), `pyproject.toml` Python 3.12+ hizalaması ve `--with-pocket` (`pocket-tts-turkish`) paket uyumu düzeltmesi.
