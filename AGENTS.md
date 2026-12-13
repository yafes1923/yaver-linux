# Yaver Linux — Kalıcı geliştirici talimatları

Bu kurallar bütün Yaver Linux geliştirmeleri için geçerlidir. Kullanıcının
2026-11-08 tarihli gerçek uygulama testi talimatlarını sonraki oturumlara taşır.

## Çalışmaya başlama ve verileri koruma

- Önce REQUIREMENTS.md, ARCHITECTURE.md, SECURITY.md, IMPLEMENTATION_PLAN.md,
  PROGRESS.md, `git status` ve ilgili `git diff` değişikliklerini incele.
- Mevcut geliştirme kapsamını sürdür; kullanıcı istemeden yeni faz başlatma.
- Başka araçların değişikliklerini silme, sıfırlama veya üzerlerine yazma.
- Testler için ayrı geçici profil kullan. Mevcut kişisel hafızayı, konuşmaları,
  ayarları ve bağlantıları test amacıyla değiştirme veya silme.
- Güvenlik modlarını, izinleri ve sistem yetkilendirmesini koru. Şifre, API
  anahtarı ve erişim belirteçlerini sohbetten isteme veya günlüğe yazma.
- Kullanıcı açıkça yetkilendirmedikçe commit/push, bilgisayarı kapatma veya
  yeniden başlatma yapma.

## Büyük veya kritik entegrasyonlar

- Teknoloji seçmeden önce bakımı devam eden açık kaynak seçenekleri ve mevcut altyapıyı karşılaştır. Birincil dokümantasyon ve güvenlik kayıtlarına dayan. İzinler, veri işleme, tehdit yüzeyi, lisans, KDE Wayland ve sağlayıcı uyumu, bakım ömrü ile CPU, bellek ve ağ maliyetlerini değerlendir. Uygunsa ölçüm ve geri alma planını ekle.
- Seçenekleri ve gerekçeli öneriyi proje kaydına yaz. Büyük veya kritik entegrasyonu eklemeden önce sahibin açık onayını al.

## Zorunlu gerçek uygulama testi (Kalıcı Geliştirme Kuralı — 2026-12-02)

Otomatik testlerin geçmesi **hiçbir zaman tek başına** bir özelliğin veya düzeltmenin tamamlandığını kanıtlamaz. Her görevde aşağıdaki gerçek son kullanıcı kabul akışı zorunludur:

1. **Gerçek KDE Plasma Wayland başlatma:** Yaver Linux uygulamasını gerçek KDE Plasma Wayland oturumunda başlat; yalnızca doğrudan `Controller` çağrıları, yalıtılmış fonksiyonlar veya ekransız (`offscreen`) koşularla yetinme.
2. **Görünür arayüzden doğal kullanıcı etkileşimi:** Normal bir kullanıcı gibi görünür QML sohbet kutusu, gönderme düğmesi, kartlar, onay/ayar/hafıza ekranları üzerinden doğal Türkçe ve daha önce görülmemiş (unseen) çok turlu isteklerle etkileşime geç. Test ifadelerini üretim koduna sabitleme veya geçiş için doğrulamaları zayıflatma.
3. **Görsel ve sonuç gözlemi:** Gerçek pencere ekran görüntülerini (`.dev/` altında), ekranda çizilen yanıtları, ilerleme/onay kartlarını, yetkilendirme pencerelerini, yanıt gecikmelerini ve gerçek sistem/SQLite/dosya çıktılarıyla bağımsız doğrulamayı incele.
4. **Anlamsal ve işlevsel değerlendirme:** Yalnızca hata çıkmamasını değil; yanıtın anlamsal kalitesini, bağlam sürekliliğini, doğru araç seçimini, olgusal doğruluğu (tarihler, kaynak bağlantıları, donanım kimliği, termal eşikler) ve görev tamamlamayı değerlendir.
5. **Otonom hata keşfi ve yineleme:** Gerçek arayüz denemesinde tespit edilen her kusuru bağımsız biçimde kök nedeninden araştır, düzelt ve gerçek KDE Wayland GUI testini başarı sağlanana kadar tekrarla.
6. **Sağlayıcı ve profil kapsamı:** Etkilenen sağlayıcı yollarını (Codex, Antigravity ACP, yetkiliyse OpenAI API) ve güvenle yetkilendirildiğinde mevcut sahip profili davranışlarını (kişisel veriyi değiştirmeden/silmeden, kimlik bilgisi çıkarmadan ve OS yetkilendirmesini atlatmadan) doğrula.
7. **Hafıza, internet, paket ve arayüz özel kuralları:**
   - **Hafıza:** Gerçek sohbetten kayıt oluştur, listele, güncelle/düzelt ve onayla/sohbetten tekil sil; Hafıza ekranı senkronunu ve ayrı yeni uygulama sürecinde yeniden başlatma kalıcılığını doğrula; silinen veya güncellenen eski bilginin konuşma geçmişinden sessizce geri gelmediğini denetle. Kişisel veri üzerinde silme testi yapma.
   - **İnternet/haber:** Gerçek sohbetten sor; gerçek tıklanabilir kaynak URL'lerini, yayın tarihlerini ve ilgililiği denetle. Sahte ağ verisini gerçek internet testi gibi raporlama.
   - **Paket/yetkilendirme:** Gerçek arayüzde önizleme, onay ve Polkit sınırını denetle; test amacıyla gerçek ana sistem paket değişikliği veya sistem güncellemesi yapma.
8. **Engellenen fiziksel/etkileşimli adımlar:** Fiziksel mikrofon/hoparlör, etkileşimli KDE Portal veya Polkit parola girişi gibi ajan tarafından tamamlanamayan adımlarda kesin engeli dürüstçe raporla; başarı iddia etme ve bağımsız işine devam et.
9. **Regresyon sırası:** Geliştirme sırasında odaklı otomatik regresyonları çalıştır; **tam regresyon paketini yalnızca gerçek KDE Wayland GUI kabul testleri tamamlandıktan sonra** bir kez koş.

Örnek güvenli hafıza kabul sürücüsü: `tests/fixtures/memory_real_usage_ui.py`.
Bu örnek diğer özellikler için gerekli gerçek ağ/veri/etkileşim testinin yerine
geçmez. Kanıtları `.dev/` altında sakla; kullanıcı verisi veya sır ekleme.

## AGY + Computer Use MCP ile gerçek Yaver GUI geliştirme ve kabul akışı (2026-12-03)

Antigravity (`agy`), kurulu Computer Use MCP sunucusu (`~/.gemini/config/mcp_config.json`, `agy mcp list`) ile gerçek KDE Plasma Wayland oturumunda görünür Yaver GUI kabul testlerini yürütebilir:

1. **Bağlantı ve yalıtım:** Sürüm ve SHA-256 özetini, `agy mcp list` ve `codex mcp list` kayıtlarını karşılaştır. CLI istemcilerini `tools/yaver-bilgisayar-denetimi` üzerinden ayrı stdio süreçlerinde başlat. Yaver'in kendi izin kapsamı ve stdio süreci aynı sürümlü ikiliyi kullanır. Sürüm seçimi `.tools/computer-use/current` dosyasında tutulur. Otomatik `agy acp` için gerekiyorsa tek çalışma sürecine ayrılmış, oturuma özel erişim anahtarlı geçici döngü adresi uç noktası kullan. v0.7.67'nin aynı HTTP sürecindeki MCP oturum kimlikleri AT-SPI anlık görüntülerini yalıtmaz.
2. **Önce erişilebilirlik (accessibility-first):** Kör piksel tıklamaları yerine önce `list_windows`, `focused_window` ve kompakt `get_app_state` (`interactive_only=true`, `tree_detail="compact"`) / `get_tree_page` ile pencere ve kontrol yapısını oku.
3. **Verimli ekran görüntüleri:** Aşırı token tüketimini önlemek için tam çözünürlüklü tekrarlı ekran görüntüleri yerine kompakt boyut (`max_width=1280`, `quality=70`) ve yalnız durum değiştiğinde veya görsel doğrulama gerektiğinde yakalama kullan; kanıtları `.dev/` altında sakla.
4. **Otonom düzelt/tekrar-test döngüsü:** Gerçek GUI denemesinde tespit edilen her kusuru kök nedeninden düzelt, odaklı testi geçir ve gerçek Yaver GUI penceresinde tekrar doğrula; bağımsız MCP başarısını asla Yaver GUI kabulü yerine sayma.
5. **Gerçek çıktı doğrulaması ve güvenlik sınırları:** Yanıt metnine ek olarak dosya sistemi, SQLite, açık pencere/editör içeriği ve ekran görüntüsüyle bağımsız doğrula. KDE Portal onayını, Polkit parolasını, CAPTCHA'yı veya yayınlama/gönderme onay sınırını asla aşma.
6. **Toplu işlem ve ölçüm:** Fiziksel girdi içerebilen bir Yaver toplu çağrısı da Root onay sınırına tabidir. Girdi sonrası hedefli arayüz durumunu ve gerçek yan etkiyi doğrula. Sürüm karşılaştırmasında aynı AGY modeli ve eşdeğer senaryolarla süreyi, çağrıları, önbellekli ve önbelleksiz giriş tokenlarını, CPU'yu ve süreç ağacı PSS'sini kaydet. Kayıt, ikili veya hizmet kaldırmadan önce sürümlü yedeği doğrula ve KDE Portal, iptal, istemci yalıtımı ve tekil girdi sahipliği testlerini tamamla.
7. **Fiziksel kabul:** KDE “Uzaktan Denetim İstendi” penceresi gerçekten açılınca sahibinden ekranda kendisinin onay vermesini iste. İzin yoksa testi bekleyen olarak kaydet ve bağımsız kabul maddelerine devam et. Aynı anda ikinci CLI ve Yaver için girdi kilidinin sonucu ile salt okunur gözlemin devam ettiğini kontrol et.
8. **Bileşen güncelleme kabulü:** Geri dönüş ve hata senaryolarında `--profile` ile ayrı profil ve bu profilin altında sürümlü ikililer içeren `managed-components` dizini kullan. Etkin proje ve paket yöneticisi kurulumuna dokunmadan görünür Ayarlar işlemlerini, `current` seçimini, yedek özetini ve işlem geçmişini bağımsız doğrula.
9. **Codex araç keşfi:** Kaydın görünmesi araçların yüklendiğini doğrulamaz. Gerçek `codex app-server` ile `mcpServerStatus/list` sonucunda v0.7.67 ve araç listesini doğrula. Standart stdio kaydında KDE oturumuna ait `XDG_SESSION_TYPE`, `XDG_CURRENT_DESKTOP`, `XDG_RUNTIME_DIR`, `WAYLAND_DISPLAY`, `DBUS_SESSION_BUS_ADDRESS`, `XDG_SESSION_ID` ve `XDG_CONFIG_HOME` adlarını `env_vars` ile geçir. Araç onaylarını koru. Kota uygunsa tek hedefli bir canlı salt okuma çağrısının araç sonucunu kaydet.
10. **Kalıcı Portal izni:** Gözlem ve birleşik RemoteDesktop anahtarlarını ayrı tut. Mevcut bir kaydı geri yüklerken Portalın tanıdığı uygulama kimliği, aygıt ve ekran kapsamıyla devam et. Ayrı istemcilere veya farklı aygıt kapsamlarına anahtar aktarma. Kullanıcı ekrana erişemiyorsa yeni izin isteğini tekrarlama. Kanıtlarda yalnız kapsamı ve sonucu kaydet.

## Her görev sonunda Türkçe sonuç raporu

Aşağıdakileri ayrı ayrı belirt:

- Otomatik testlerde başarılı, başarısız ve atlanan test sayıları.
- Gerçek Yaver uygulamasının açılıp açılmadığı ve masaüstü ortamı.
- Gerçek sohbet arayüzünden denenen mesajlar/işlemler.
- Ekranda görülen gerçek sonuçlar.
- Doğrulanan özellikler.
- Doğrulanamayan özellikler ve nedenleri; kullanılan mock/simülasyon sınırları.
- Kullanıcının elle test etmesi gereken bir şey kalıp kalmadığı.

Başarısız koşuları gizleme; son geçen koşuyu ve önceki hatanın düzeltimini açıkla.
Kodun testlerden geçmesi ile gerçek uygulama davranışının doğrulanmasını ayrı tut.

## Kota kesintisine dayanıklı ortak ajan devri (Claude Code / Codex / AGY)

- Her çalışma grubu sonunda veya doğrulanmış kota bilgisi tükenme sınırına yaklaştığında `tools/handoff_checkpoint.py` ile kalıcı Türkçe ara kayıt oluştur (`DEVIR_DURUMU.md` ve `.dev/handoff/checkpoints.jsonl`), ayrıca `PROGRESS.md` ve `SON_RAPOR.md` dosyalarını güncelle.
- Güvenilir canlı kota verisi yoksa yüzde veya kalan süre uydurma; yalnızca doğrulanmış veriyi yaz veya düzenli ara kayıt kullandığını belirt.
- Devir dosyalarına sır, erişim belirteci, kişisel e-posta veya `/home/<kullanıcı>` yolu yazma.
- Yeni bir oturum devralırken önce `DEVIR_DURUMU.md`, `SON_RAPOR.md` ve `PROGRESS.md` son girdilerini okuyarak tamamlanmış işleri tekrarlamadan devam et.
