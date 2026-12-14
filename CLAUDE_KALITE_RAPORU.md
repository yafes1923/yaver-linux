# Claude Code — Yaver Linux Bağımsız Kalite Kontrol Raporu (2026-12-14)

Bu rapor AGY'nin `SON_RAPOR.md` raporundan ayrıdır. AGY'nin iddiaları doğrudan kabul edilmedi; her madde
yeniden ölçüldü veya gerçek uygulamada denendi. Faz 7'ye geçilmedi.

## 1. Devir

- AGY `DEVIR_HAZIR.json` dosyasını 2026-12-14 00:38'de yazdı (`kaynak_kod_degisimi_durduruldu: true`).
- Bekleme yerel kabuk döngüsüyle yapıldı (model çağrısı yok); dosya çıktıktan sonra 5 dakika boyunca
  hiçbir `.py/.qml/.sh/.toml` değişmediği doğrulandı. AGY süreçleri sonlandırılmadı (boşta bekliyorlar).

## 2. Bulunan ve düzeltilen hatalar (AGY raporunda yer almayanlar)

| # | Önem | Hata | Kök neden | Düzeltme | Doğrulama |
|---|---|---|---|---|---|
| H1 | **Yüksek (sessiz işlev kaybı)** | Sahibin etkin günlük otomasyonu (her akşam) geçişten sonra hiç çalışmayacaktı. | Görev verisi Yaver profiline aktarıldı, `jarvis-scheduler.timer` durduruldu, ancak `yaver-zamanlayici.timer` hiç kurulmadı. `kur.sh` Muhafız'ı devrediyor ama zamanlayıcıyı devretmiyordu; `migrate_systemd_units` birim yoksa hiçbir şey yapmıyor. | `automation.adopt_legacy_scheduler()` eklendi: eski birim varsa ve profilde etkin görev varsa yeni zamanlayıcıyı kurar, eskisini durdurur (dosyaları geri dönüş için korunur), mevcut yeni birime dokunmaz. `kur.sh` bunu her kurulumda çağırır. | 5 yeni test (`test_legacy_scheduler_adoption_dec14`). Sahip profilinde uygulandı: `yaver-zamanlayici.timer` **active**, ilk tick `Result=success`, `ExecMainStatus=0`. |
| H2 | Orta | Bileşen güncelleme keşfi (Jarvis'te açık) Yaver'de kapalı kaldı (`components: not-configured`). | `jarvis-component-discovery.enabled` işareti `yaver-component-discovery.enabled` olarak taşınmadı. | Aynı devralma işlevi işareti Yaver profil köküyle yazar (eski işaret korunur). | Test + sahip profilinde işaret `…/yaver-linux/.runtime` olarak yazıldı. |
| H3 | Orta | Yaver Enerji Küresi, ses kapalıyken yazılı sohbette Yaver çalışırken "Düşünüyor" yerine kırmızı "Mikrofon kapalı" durumunda kalıyordu. | `YaverPage.qml` `assistantState` eşlemesi `!micEnabled` kontrolünü `isBusy` kontrolünden önce yapıyordu. | `muted` yalnız boşta gösterilir; ses kapalıyken `busy` → `thinking`. | Gerçek `YaverPage.qml` dosyasını QML motorunda yükleyen 3 yeni test (önce başarısız → düzeltme → geçti). |
| H4 | Düşük (test altyapısı) | `tools/run_tests.py` altında `test_pocket_portable_dec7` başarısızdı (AGY bunu "bağımsız koşuda geçti" diye kapatmıştı). | Çalıştırıcı `pocket.assets` işlevini sahte bir işlevle değiştiriyordu; gerçek "Piper yedeği" iletisini doğrulayan test bu yüzden kırılıyordu. | Sahte işlev kaldırıldı; kişisel önbelleği korumak için `HF_HUB_CACHE/HF_HOME` boş geçici dizine yönlendirildi (gerçek kod çalışır, kişisel önbellek okunmaz). | Modül çalıştırıcı altında 3/3 geçti. |

## 3. Denetim sonuçları (öncelik sırasıyla)

1. **Eski Jarvis projesi korunmuş:** `git diff` SHA'sı yedekteki `working-tree.patch` ile birebir aynı
   (`050fa025e248d690`); yedekten sonra `src/` ve `tests/` altında değişen dosya yok; HEAD `ac43a35` aynı.
   Yedek `SHA256SUMS` doğrulaması geçti. Jarvis'e bu oturumda dokunulmadı ve Jarvis commit'lenmedi.
2. **Geçiş:** 244 Yaver modülü hatasız içe aktarıldı (`__main__` hariç; o modül uygulamayı başlatır).
   Otomasyon/Muhafız SQLite tabloları satır satır eşleşiyor (88 görev, 17 çalıştırma, 37 bulgu,
   1 etkin otomasyon). Eksik zamanlayıcı ve keşif devri H1/H2 olarak düzeltildi.
3. **Kişisel veri ve hesaplar:** KWallet/Secret Service'te Jarvis ve Yaver aynı 7 anahtarı görüyor
   (değerler okunmadı veya yazdırılmadı). Sahibin Antigravity oturumu açık (0 token harcayan `statusLine`
   yoklaması; e-posta yazdırılmadı; 4 kota grubu). Codex anahtarlık adı (`CODEX_HOME=/state`) değişmedi.
   Ayrı `--profile` için oturumun kapalı görünmesi bilinçli yalıtımdır, hata değildir.
4. **Açık kaynak GitHub deposu:** Bütün geçmişte (`git log -p --all`) gerçek sır, kişisel e-posta veya
   `/home/<kullanıcı>` yolu yok; bütün `sk-…`, `github_pat_`, `BEGIN … PRIVATE KEY` eşleşmeleri sahte test
   verisi. Commit kimliği `users.noreply.github.com`. `.gitignore` `.runtime`, `.dev`, `.models`, `.tools`,
   veritabanları ve anahtarları dışlıyor. Lisans GPL-3.0-or-later; `THIRD_PARTY_NOTICES.md` bağımlılıkları
   uyumlu; CC BY-NC-SA `hey_jarvis` modeli depoda yok.
   *Düşük riskli notlar (değiştirilmedi):* testlerde sahibin ilk adı birkaç yerde örnek olarak
   geçiyor; `tests/fixtures/research_quality_evidence.json` (~1 MB) haber sitelerinden alınmış metin
   parçaları içeriyor. İsterseniz sonraki sürümde anonimleştirilip kısaltılabilir (geçmiş yeniden yazılmadı).
5. **Import/servis/MCP/Portal/KWallet:** `yaver-muhafiz.service` etkin ve `yaver` başlatıcısını kullanıyor;
   `jarvis-guardian` ve `jarvis-scheduler` durdurulmuş, dosyaları korunuyor. Computer Use `current=v0.7.67`.
   Portal: Yaver kendi uygulama kimliğiyle ilk açılışta yeni Portal onayı ister (sahip onayı bekliyor).
6. **"Yaver uyan" ve Türkçe adlandırma:** Eşleştirici 5 doğal varyantı kabul etti ("Yaver, uyan saat kaç?"
   → komut "saat kaç"); "Hey Jarvis", "yavaş uyan", "uyan Yaver" ve cümle içindeki geçişi reddetti.
   Görünür arayüz Türkçe; kalan `jarvis` adları iç nesne adları, geriye dönük uyumluluk ve eski pencereleri
   tanıma kurallarıdır (kullanıcıya görünmez).
7. **Enerji Küresi gerçek KDE Plasma Wayland'da** (ayrı, sesi kapalı test profili; 1420×968 pencere):
   küre, saat/tarih, durum etiketi, alt denetimler ve ses kapalı durumu doğru çizildi.
   Kanıt: `.dev/2026-12-14-claude-qa/01-orb-muted.jpg`.
8. **Durum ve ses seviyesi bağlantısı:** QML `backend.voice.state/enabled/microphoneActive/inputLevel/
   outputLevel` ve `backend.busy` Python tarafında gerçekten tanımlı; dinlerken giriş, konuşurken çıkış
   seviyesi kullanılıyor (sahte animasyon yok). Ses kapalıyken çalışma durumu hatası H3 olarak düzeltildi.
9. **Kaynak tüketimi (Claude ölçümü, 10 sn ortalama):** küre görünür: **PSS 446,5 MiB, CPU %14,0,
   GPU %5,5**; küre sayfası gizli: **PSS 445,2 MiB, CPU %1,2, GPU %1,0**; 1 alt süreç (`notify-send`).
10. **Root V2 + Akıllı Öğrenme V2:** root/learning/distill/automation/guardian/policy/constitution/wake/yaver
    adlı 49 modül, 293 test: 292 geçti; 1 hata yalnız çağırma biçiminden (`tests/` yolu) kaynaklandı ve
    `discover` ile geçti.

## 4. Testler

- **Tam regresyon** (`tools/run_tests.py`, 715,6 sn, `.dev/2026-12-14-claude-qa/full-regression.log`):
  **2.377 test — 2.373 başarılı, 0 başarısız, 4 atlanan** (AGY'nin son koşusu: 2.369 test, 2 başarısız).
  Atlananlar AGY'ninkilerle aynı: 2 isteğe bağlı canlı test + 2 eski tarihî kanıt testi.
- **Canlı testten sonraki tam koşular** (`.dev/2026-12-14-claude-live/`):
  - 07.29 (H5 dahil): 2.378 test — 2.373 başarılı, **1 başarısız** (H6 uyandırma testi), 4 atlanan.
  - 07.41 (H6 düzeltmesi dahil, **son koşu**): 2.378 test — **2.373 başarılı, 1 başarısız, 4 atlanan**.
    Düşen test `test_budget_status…test_missing_start_then_file_creation_updates_without_polling`
    (5 sn içinde inotify olayı bekleyen zamanlama testi): değişikliklerle ilgisiz, tek başına **10/10**
    geçti, önceki iki tam koşuda geçmişti; inotify sınırı dolu değil (80/1024). Kararsız test olarak
    kaydedildi, kod değiştirilmedi.
- Yeni testler: `test_legacy_scheduler_adoption_dec14` (6), `test_yaver_orb_state_dec14` (3);
  `test_strategic_improvements` uyandırma testi üretim çağrısına eşitlendi (H6).
- Hedefli koşu (49 modül): 293 test, 292 geçti, 1 çağırma biçimi hatası `discover` ile geçti.
- Otomatik testlerin geçmesi ile gerçek uygulama davranışı ayrı tutuldu: H1/H2 sahip sisteminde gerçek
  systemd tick'iyle, küre gerçek KDE Wayland penceresinde doğrulandı; H3 sahip profilinde canlı doğrulandı (bölüm 5).

## 5. Sahip profilinde canlı doğrulama (2026-12-14 07.13–07.28)

Sahibin isteğiyle Yaver gerçek kullanıcı profiliyle (KDE Plasma Wayland, `Tam Yetki`, ses açık) açıldı.
Eski Jarvis'e dokunulmadı. Kanıtlar: `.dev/2026-12-14-claude-live/` (kişisel konum bilgisi içerdiği için
depoya eklenmez).

| Denetim | Sonuç |
|---|---|
| Hesap bağlantısı | Sol alt "Gemini bağlı · Gemini 4 Hydrogen"; `Gemini ACP oturumu doğrulandı` olayı. |
| Küre, yazılı sohbet sırasında | Yeni bir soru gönderilip küre sayfasına geçildi: küre **mor, "Düşünüyor"**, alt çubukta "Yanıt hazırlanıyor…" (`01-owner-orb-thinking.jpg`). |
| Bağlam sürekliliği | Uygulama yeniden başlatıldıktan sonra "Az önce sorduğum bitki sorusunu özetler misin?" sorusuna doğru yanıt (`02-…`). |
| Ekran erişimi | "Ekran paylaş" → KDE "Uzaktan Denetim İstendi" penceresi açıldı → **sahip kendisi onayladı** → "Ekran paylaşımı aktif · HDMI-A-1 · Fiziksel kontrol açık · Kalıcı KDE izni kaydedildi". "Ekranıma bakıp görünen pencereleri say, hiçbir şeye tıklama" isteğine verilen yanıt, gerçek KWin pencere listesiyle birebir eşleşti (2 görünür, 2 arkada); tıklama yapılmadı. Test sonunda paylaşım ve kontrol durduruldu. |
| Zamanlayıcı | `yaver-zamanlayici.timer` **active**; son 10 dakikada 7 başarılı tick (`Result=success`). |
| Eski veriler | Hafıza 4/4, öğrenme (73 bölüm, 43 ders, 9 öğrenilmiş + 29 hazır beceri), 4 işletim dersi, otomasyon ve Muhafız tabloları Jarvis ile birebir. Konuşmalar: 48 ortak konuşmanın mesajları birebir aynı (bkz. not). |
| Tüketim (sahip profili, 15 sn) | Küre **açık**: PSS 549,5 MiB, CPU **%14,2**, GPU (sistem geneli) **%5,3**. Küre **kapalı** (başka sayfa): PSS 549,8 MiB, CPU **%0,4**, GPU **%1,0**. |

**Not — konuşma saklama sınırı:** Canlı testte açılan 2 yeni sohbet, 50 konuşmalık tasarım gereği
saklama sınırı (`MemoryStore.MAX_CONVERSATIONS = 50`, Jarvis'te de aynı) nedeniyle Yaver'deki en eski
2 konuşmanın (7 Aralık, 8 mesaj) düşmesine yol açtı. Bu bir geçiş hatası değil. O konuşmalar Jarvis
veritabanında ve geçiş yedeğinde hâlâ duruyor; istenirse geri alınabilir.

**Not — ilk kapanış:** İlk canlı denemede Yaver yanıttan 3 sn sonra "güvenli biçimde kapatıldı". Kök
neden: uygulama ajanın kabuk süreç grubundan başlatılmıştı ve kabuk temizliği `SIGTERM` gönderdi
(Yaver'in `SIGTERM → app.quit()` yolu). Bağımsız systemd kapsamında başlatılınca aynı akış (yanıt ve
seslendirme) sorunsuz tamamlandı. Yaver hatası değil.

### H5 (canlı testte bulundu ve düzeltildi)

Muhafız, Claude'un taşıdığı `yaver-component-discovery.enabled` işaretini "Başlangıç öğesi eklendi;
kaynağı doğrulanamadı" diye bildirdi. Kök neden: işaret hem devralma işlevinde hem de mevcut
`set_systemd_timer_enabled(discovery_only=True)` yolunda Yaver'in içerik defterine
(`record_yaver_managed_file`) kaydedilmeden yazılıyordu. İki yolda da kayıt eklendi; 2 yeni test
(önce başarısız → düzeltme → geçti); sahibin mevcut işareti deftere kaydedildi. Var olan eski bulgu
kaydı silinmedi.

### H6 (tam regresyonda bulundu ve düzeltildi) — uyandırma testi üretim yolunu ölçmüyordu

07.29 tam regresyonunda `test_wake_word_real_piper_audio_fixture_with_silero_vad_and_local_stt`
düştü (base model "Ya da rüya." çözdü). Tek başına 6 denemede 4 düşme. Kök neden: test
`transcribe(..., wake=False)` çağırıyordu; üretim ise (`conversation._on_wake_word_burst`) `wake=True`
ile `beam_size=1` + `hotwords='Yaver uyan'` kullanır. Aynı Piper sesleriyle ölçüm (8 örnek):
üretim yolu **8/8** eşleşti, ipuçsuz yol 6/8. Test üretim çağrısına eşitlendi; sonrasında **27/28**
geçti (tek düşmenin ayrıntısı sonraki 22 denemede yeniden üretilemedi).

**Yeni risk (düzeltilmedi, ölçüldü):** Aynı `hotwords` ipucu benzer sesli ifadeleri "Yaver uyan"a
çekebiliyor: "Yavaş yavaş uyan" Piper sesi üretim yolunda **5/8** kez "Yaver uyan" olarak çözüldü
(ipuçsuz yolda 0/8). "Merhaba bugün hava güzel" 0/8 (doğru). Bu, gerçek ortamda yanlış uyandırma
olabilir. İpucunu kısmak geri çağırmayı düşürebileceği için gerçek mikrofonla ölçülmeden
değiştirilmedi.

## 6. 16 maddelik ana kabul listesi (Claude güncellemesi, 07.30)

| # | Kabul | Durum | Claude notu |
|---|---|---|---|
| 1 | Karmaşık görevler | Kısmi | DaVinci Resolve sahip onayı bekliyor |
| 2 | Öğrenme V2 | Tamam | Hedefli testler geçti; öğrenme verisi Jarvis ile birebir |
| 3 | Forum rehberleri | Tamam (yayın yok) | Forumlarda yayın yapılmadı |
| 4 | PDF/sunum/video/ZIP | Tamam | Tam regresyon; bu oturumda canlı yeniden denenmedi |
| 5 | Modem ve internet | Kısmi | Sahip modem parolası gerekli |
| 6 | Steam ve bilgisayar kontrolü | Kısmi (ertelendi) | Ekran okuma canlı doğrulandı; Steam davetlerine dokunulmadı |
| 7 | KDE özelleştirme | Tamam | — |
| 8 | Yazılım kurulumu | Kısmi | DaVinci bekliyor |
| 9 | Otomasyon | **Tamam (H1/H2 düzeltildi)** | Zamanlayıcı etkin, tick'ler başarılı; sesli bildirim fiziksel kabulü bekliyor |
| 10 | Muhafız | Tamam (H5 düzeltildi) | Polkit yardımcı kurulumu isteğe bağlı |
| 11 | Sağlayıcı geçişleri | Kısmi | Gemini oturumu canlı doğrulandı; kota yenilenme gözlemi bekliyor |
| 12 | Bileşen güncellemeleri | **Tamam (H2/H5 düzeltildi)** | Keşif işareti taşındı ve kaynağı kayıtlı |
| 13 | Arayüz + Enerji Küresi | **Tamam (H3 düzeltildi, canlı doğrulandı)** | Sahip profilinde mor "Düşünüyor"; genel görsel beğeni sahibin kararı |
| 14 | "Yaver uyan" | Kısmi | Üretim doğrulama yolu Piper sesinde 8/8; H6 test düzeltildi; benzer ifadede yanlış uyandırma riski (5/8) ve fiziksel mikrofon testi bekliyor |
| 15 | Performans | Tamam | Küre açık %14 CPU / %5 GPU, kapalı %0,4 CPU / %1 GPU |
| 16 | GitHub açık kaynak deposu | Kısmi | Tarama temiz; **düzeltmeler commit/push bekliyor** (bölüm 8) |

## 7. NELER KALDI

1. **Commit/push:** `git commit` izin yapılandırmasında yasak (bölüm 8). Değişiklikler hazırlandı, sahibin
   commit/push etmesi ya da izni açması gerekiyor.
2. Fiziksel mikrofon/hoparlörle "Yaver uyan", konuşma kesme ve ses kalitesi; aynı oturumda
   "yavaş uyan" gibi benzer ifadelerle yanlış uyandırma oranının ölçülmesi ve gerekirse
   `hotwords` ipucunun ayarlanması (H6 riski).
3. Günlük otomasyonun bu akşam Yaver zamanlayıcısıyla çalıştığını `Otomasyon ve Görevler` ekranında görmek.
4. İsteğe bağlı: düşen 2 eski konuşmanın Jarvis'ten geri alınması (saklama sınırı yine uygulanır).
5. İsteğe bağlı Polkit yardımcı kurulumu; DaVinci Resolve; modem teşhisi; Steam kabulü; kota yenilenme
   gözlemi.
6. Düşük öncelik: testlerdeki sahibin ilk adını ve büyük haber metni fixture'ını anonimleştirmek/kısaltmak.

## 8. Kayıt (commit) durumu

Sahip 07.13'te commit/push yetkisi verdi, ancak `git commit` komutu Claude Code izin yapılandırmasındaki
deny kuralıyla (`Bash(git commit:*)`) yine reddedildi; yasak dolanılmadı. Değişiklikler `main` dalında
**hazırlanmış (staged)** ve son düzeltmeyle güncel. GitHub `main` hâlâ `17aebb0`. Sahip ister terminalde
kendisi commit/push eder, ister bu kuralı kaldırıp Claude'dan tekrar ister. Jarvis deposuna dokunulmadı.

## 9. Faz 6 otonom geliştirme ve nihai kabul — Claude Code (2026-12-14 08.20–10.20)

### 9.1 Kök nedeni bulunup düzeltilen hatalar

| # | Hata | Kök neden | Düzeltme | Canlı / bağımsız kanıt |
|---|---|---|---|---|
| F1 | Muhafız "Uyarıyı kaldır" ve 35 QML çağrısı sessizce çalışmıyordu | Guardian→Muhafız yeniden adlandırması QML yöntem adlarına sızmış (`dismissMuhafızIssue` vb., 50 tanımlayıcı) | ASCII yöntem adları geri getirildi; tüm QML `backend.*` çağrılarını Python'da arayan bağlama testi | Sahip profilinde 4→3 uyarı, yeniden başlatmada 3 |
| F2 | Açılışta 4 yanlış "başlangıç öğesi" uyarısı | Anlık izleyici, Yaver kendi birimini yazıp içerik defterine kaydetmeden önce IN_CREATE olayını değerlendiriyordu | 2,5 sn yerleşme süresi + SHA-256 defter doğrulaması (`.wants` yalnız tüm bağlantılar doğrulanmışsa) | 6 test; yabancı/kurcalanmış birim hâlâ uyarı veriyor |
| F3 | Karantinadan geri yüklenen dosya için çift kart | Anlık ve periyodik denetim aynı yol için ayrı sorun açıyordu | Periyodik denetim, son 24 sa anlık bildirilen yolları atlar | 2 test |
| F4 | "Tümünü kaldır" yoktu | — | Sekme başına toplu kapatma: izin vermez, dosya silmez, yeni/kötüleşen olay yeniden görünür | Canlı: "3 uyarı kapatıldı (izin verilmedi, dosya silinmedi)" |
| F5 | 50 konuşma sınırında en eski konuşma siliniyordu; 2 konuşma kaybolmuştu | Budama DELETE yapıyordu | `archived` sütunu; budama arşive alır, arama arşivi de bulur, yeni mesaj yeniden etkinleştirir; ilgili-geçmiş en az 2 ortak kelime ister | 2 konuşma Jarvis kopyasından özet eşleşmesiyle geri yüklendi (yedek önce alındı); arşivdeki konuşma Ayarlar'dan bulunup açıldı |
| F6 | "Yaver uyan" benzer ifadelerle uyanıyordu (FPR %10,9) | Uyandırma çözümlemesi `hotwords='Yaver uyan'` + istemle "Yavaş uyan", "Yeter uyan" gibi sesleri hedef ifadeye çekiyordu | Eşleşen kısa ses yanlılıksız ikinci kez çözülür; ilk kelime "Yaver" ses biçimine, sonraki "uyan"a uymalı | Bkz. 9.2 |
| F7 | `test_budget_status` aralıklı hatası | `Controller` her sohbet değişiminde sahipsiz `QTimer.singleShot(N, trim_native_heap)` kuruyordu; kapatılınca iptal olmuyor, kuyruktaki 54 tam `gc.collect()`+`malloc_trim` tek `qWait(10)` içinde 5,4 sn arayüzü kilitliyordu | `HeapTrimScheduler`: Controller başına tek, sahipli, birleştiren zamanlayıcı; `close()` durdurur | Yük altında önce 4/4 hata, sonra 2/2 geçti; kuyruktaki trim 179→34. Zaman aşımı artırılmadı, test atlanmadı |
| F8 | Orb %14,2 CPU | Canvas 2D: her karede 320 parçacık + gradyanlar JS ile CPU'da çiziliyordu | Tek geçişli GPU `ShaderEffect` (Canvas yalnız yedek) | Bkz. 9.3 |
| F9 | Yaver sayfasında tam ekran, Mikrofon, Sustur, Durdur, Altyazı, Ses ayarları erişilebilirlik ağacında yoktu | `Rectangle`+`MouseArea` düğmeleri `Accessible` rolü taşımıyordu | `Accessible.Button` + `onPressAction` | AT-SPI ile canlı basıldı (tam ekran, Sustur/Sesi Aç) |
| F10 | Sağlayıcı oturumu kapalıyken sesli komut sonsuza dek "düşünüyor"da kalıyordu | Komut görünmez biçimde ertelendi; `_retry_auto_reconnect()` hiçbir bağlantı başlatmadı (giriş zaten başarısızdı, ACP `server` aşamasında kaldı) | Erteleme yalnız gerçekten süren bağlantıyı bekler; yoksa bağlantı gerektiği seslendirilir; ertelemeye 20 sn üst sınır | Sanal PipeWire E2E: `thinking → speaking → listening` (önce 60+ sn takılı) |
| F11 | Durdur düğmesi var olmayan `cancelTurn` çağırıyordu | Yanlış yöntem adı | `cancelResponse` / `cancelCurrentResponse` | Bağlama testi |

### 9.2 "Yaver uyan" — 651 örnek (6 Pocket sesi + Piper; temiz/hızlı/yavaş/sessiz/gürültülü)

| Ölçüt | Önce (üretim yolu) | Sonra (üretim yolu, `worker.stt_request`) |
|---|---|---|
| Doğru uyanma | 175/175 = %100 | 165/175 = **%94,3** |
| Yanlış uyanma | 52/476 = %10,9 | 1/476 = **%0,21** |
| Doğrulama gecikmesi p50 / p95 | 348 / 394 ms | 367 / 731 ms |

Kaçırılan 10 örneğin 4'ü, Piper `dfki` sesinin yanlılıksız çözümde gerçekten "Yavaş uyan" olarak duyulan tek cümlesi. Kural derleme göre daha fazla zorlanmadı. Derlem sentetik TTS'tir; fiziksel mikrofon doğrulanmadı.

**Sanal PipeWire uçtan uca (fiziksel hoparlör sessizde, varsayılan aygıtlar değiştirilmedi):**
- Sanal mikrofondan "Yavaş yavaş uyan" reddedildi.
- "Yaver uyan, saat kaç?" ile 4/4 uyandı; satır içi komutla ekranda "Saat 09:26 (TSİ)." gösterildi.
- Seslendirme `synthesizing → speaking → listening` sırasıyla ilerledi.
- AEC `sink_master` sanal hoparlöre bağlıydı.
- Konuşma sırasında gelen sesle **barge-in** "TTS anında kesildi" olarak gözlendi.

**Bulgu (sahip ayarı, değiştirilmedi):** WirePlumber `stream-properties`, Yaver'in ses çıkış akışını (`media.name=device_worker.py`) **sessiz ve %0,0064 düzeyinde** hatırlıyor. Bu yüzden Yaver konuşsa da ses duyulmayabilir. Sanal hoparlör kaydında da ses yoktu, kontrollü ton ise geçti. Sahip KDE Ses Karıştırıcısı'nda bu akışı açmalı.

### 9.3 Enerji Küresi (GPU shader) — sahip profili, RX 9060 XT

| Durum | CPU | GPU meşgul | PSS |
|---|---|---|---|
| Önce (Canvas, 1420×968) | %14,2 | %5,3 | ~550 MiB |
| Sonra, 1420×968 | %3,4–3,9 | %4,5 | 505–537 MiB |
| Sonra, 1920×1080 tam ekran | %3,4 | %4,5 | 503 MiB |
| Sonra, 820×600 | %4,1 | %4,8 | 531 MiB |
| Orb sayfası gizli | %2,2 | %1,0 | 538 MiB |

Kısa ölçümler (20–30 sn) etkileşimin hemen ardından alındı.

**30 dakikalık kararlılık** (orb sayfası açık, 1420×968, 09.38–10.06, dakikalık 29 örnek):
- CPU ortalaması **%1,79** (en düşük %1,50, en yüksek %2,88): hedeflenen %1–3 aralığında.
- PSS 495 MiB'tan ısınmayla 536 MiB'a çıktı, sonra 536–540 MiB'da sabit kaldı; sızıntı yok.
- İş parçacığı sayısı sabit 23.

Kayıt: `.dev/2026-12-14-claude-live/orb-stability-30min.log`.

Ekran görüntüleri: `.dev/2026-12-14-claude-live/09` (pencere), `10` (1920×1080), `11` (820×600), `12` (mikrofon kapalı, kırmızı). Durum renkleri canlı denendi: boşta mavi, mikrofon kapalıyken kırmızı. Mor "düşünüyor" ilk QC'de canlı doğrulanmıştı.

### 9.4 Testler

- Odaklı: ses/uyandırma/orb/bütçe 165 OK; sağlayıcı/ses 195 OK (1 eski atlanan).
- **Tam regresyon (son kaynak, tek koşu): 2412 test, 0 başarısız, 4 atlanan** — `.dev/2026-12-14-claude-live/final-regression.log`.
- Test hijyeni: QML yükleyen orb testi, aynı süreçte düz `QCoreApplication` varsa ayrı süreçte koşar. `QQuickShortcut` olmayan bir `QGuiApplication`'da segfault veriyordu.

## 10. 16 maddelik ana kabul listesi (Claude, 10.20)

| # | Kabul | Durum | Kök neden / düzeltme / kalan |
|---|---|---|---|
| 1 | Karmaşık görevler | Kısmi | Bu oturumda §10 görevleri (GitHub uygulaması, forum rehberi, PDF/slayt/video/ZIP zinciri) canlı yeniden koşulmadı |
| 2 | Öğrenme V2 | Kısmi | Hedefli testler ve regresyon geçti; §7 aynı sağlayıcıyla açık/kapalı A/B ölçümü yapılmadı |
| 3 | Forum rehberleri | Tamam (yayın yok) | Yayın yapılmadı |
| 4 | PDF/sunum/video/ZIP | Tamam (regresyon) | Canlı içerik değişikliği yayılımı bu oturumda denenmedi |
| 5 | Modem ve internet | Kısmi | Modem parolası sahipte |
| 6 | Steam ve bilgisayar kontrolü | Kısmi | Steam davetlerine dokunulmadı; Tam Yetki V2 canlı testi yapılmadı |
| 7 | KDE özelleştirme | Tamam (önceki kabul) | Bu oturumda yeniden denenmedi |
| 8 | Yazılım kurulumu | Kısmi | DaVinci sahip onayı bekliyor |
| 9 | Otomasyon | Tamam | Zamanlayıcı Yaver kapalıyken systemd ile çalışıyor; Steam izleyici canlı yeniden denenmedi |
| 10 | Muhafız | **Tamam (F1–F4)** | "Yaver ile incele" canlı sağlayıcı çağrısı denenmedi |
| 11 | Sağlayıcı geçişleri | Kısmi (F10) | Oturumsuz sağlayıcıda sesli komut artık takılmıyor; Codex→Gemini→API geri dönüşü canlı denenmedi |
| 12 | Bileşen güncellemeleri | Tamam | — |
| 13 | Arayüz + Enerji Küresi | **Tamam (F8, F9)** | GPU shader; görsel beğeni sahibin kararı |
| 14 | "Yaver uyan" | **Büyük ölçüde tamam (F6)** | FPR %0,21, TPR %94,3, sanal E2E 4/4; fiziksel mikrofon ve WirePlumber sessiz akışı sahipte |
| 15 | Performans | **Tamam (F7, F8)** | Orb CPU %14,2→30 dk ortalaması %1,79; PSS 536–540 MiB'da sabit; gizliyken %2,2 / GPU %1 |
| 16 | GitHub açık kaynak deposu | Kısmi | Gizlilik taraması temiz, GPL-3.0-or-later; **commit/push deny kuralı nedeniyle yapılmadı** |

## 11. NELER KALDI (10.20)

1. **Commit/push:** `Bash(git commit:*)` yasak; dolanılmadı. Önceki staged değişiklikler ve bu oturumun değişiklikleri çalışma ağacında.
2. **Sahip:** KDE Ses Karıştırıcısı'nda `device_worker.py` (Yaver sesi) akışının sesini açmak. Ardından fiziksel mikrofon ve hoparlörle "Yaver uyan", kesme ve ses kalitesi denetimi.
3. Bu oturumda yapılmayanlar:
   - §6 Tam Yetki V2 (GitHub kur/güncelle/kaldır, KDE izni kalıcılığı, Tam Yetki kapatınca fiziksel denetimin kesilmesi).
   - §7 Öğrenme A/B.
   - §9 Steam ücretsiz oyun izleyici ve sağlayıcı geri dönüş zinciri.
   - §10 karmaşık gerçek görevler.
   - "Yaver ile incele" canlı.
4. Orb gizliyken süreç CPU'su %2,2. Bu yük orb'dan değil, arka plan işlerinden geliyor; ayrıca incelenebilir.
5. Kişisel veri notu:
   - Karantina kartı "Özgün konum" alanında tam ev yolunu gösteriyor (yalnız yerel arayüz).
   - Test profilindeki "Merhaba Enes" başlığı önceki testlerden kalmış.
