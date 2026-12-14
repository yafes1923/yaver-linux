# Yaver Linux — Geliştirme İlerleme Günlüğü

**Etkin faz:** Faz 6 son geliştirme ve kalite kontrolü (kullanıcı görsel onayı bekleniyor; Faz 7'ye geçilmedi).

## 14 Aralık 2026 · 12.40 TSİ — Antigravity (AGY): Enerji Küresi V3, 3B Holografik Yüz, görünüm seçici, tıklama yan-etki koruması ve tam regresyon (`24a904b`)

- **Enerji Küresi V3 (Referansa sadık GPU shader — `yaver_orb.frag` + `.qsb`):** Noktalı cam top görünümü tamamen kaldırıldı; 3 derinlik katmanlı `ridgedFbm` organik plazma damarları, karanlık hacimli iç yapı, parlak dış enerji çeperi, yüzeyden dışarı taşan koronal plazma hareketleri ve konuşma/dinleme anında gerçek ses genliğine bağlı iki yana yayılan enerji dalgaları özgün GLSL shader ile oluşturuldu.
- **Holografik Yüz (İkinci görünüm — `holographic_face.py` + `HolographicFaceView.qml`):** 1.009 prosedürel 3B yüz/boyun parçacığı, 1.711 ince takımyıldız bağlantı çizgisi, 110 çevre parçacığı, badem biçimli parlak enerji gözleri, yarı saydam karanlık iç yapı, doğal baş hareketleri ve gerçek TTS ses genliğine bağlı çene/dudak hareketleri doğrudan Qt6 `QSGGeometryNode` ile GPU üzerinde çizildi.
  - **Çözülen kritik kök neden (`SIGSEGV`):** PySide6'da `QSGGeometry.defaultAttributes_ColoredPoint2D()` geçici nesnesinin erken GC'ye düşmesi nedeniyle `sizeOfVertex() == 5` (12 bayt yerine) dönüp `QSGBatchRenderer::uploadBatch` içinde bellek taşmasına yol açan hata, `self._sg_attr` kalıcı referansı ve `sizeOfVertex() == 12` korumasıyla kök nedeninden giderildi.
- **Ortak görünüm ve kalıcılık (`preferences.py`, `controller.py`, `YaverPage.qml`):** `yaverViewMode` (`orb` | `face`) kalıcı tercihi ve erişilebilir üst çubuk seçicisi eklendi; görünüm değişimi sesli görüşmeyi kesmez; 6 gerçek durum (`idle`, `listening`, `thinking`, `speaking`, `muted`, `error`), saat, hava durumu, altyazı, mikrofon/sustur/durdur ve 1920x1080 tam ekran korundu.
- **İşlem dürüstlüğü ve masaüstü kontrolü (`desktop_backend.py`):** `portal_click` içine tıklama sonrası beklenmedik odak/uygulama sıçraması algılayıcısı (`unexpected_focus_change`, `side_effect_app`, `side_effect_warning`) eklendi (Pixelorama tarzı yanlış bağlantı/tarayıcı açılma yan etkisini yakalar).
- **Görsel kalite, performans ve doğrulamalar:**
  - Gerçek KDE Plasma Wayland uygulamasında her iki görünüm için 6 durum, 1920x1080 tam ekran, küçük pencere (880x700) ekran görüntüleri ve konuşma/dinleme klipleri alındı; referans görsellerle yan yana karşılaştırıldı (görsel tasarım kullanıcı onayını bekler).
  - Canlı Enerji Küresi V3 uzun süreli ölçüm (kullanıcı 9. dakikada pencereyi kapatana dek 540 sn): durağan CPU **%1,43–%1,73** (ort. `%2,98`), GPU **%4,67–%5,49**, PSS **525–549 MiB** (sızıntı yok, 33 iş parçacığı, 48 FD); yeniden açılan canlı Yaver sürecinde (`PID 926168`): PSS **524,4 MiB**, GPU **%5**.
  - Görünmeyen 16 zorlu negatif Türkçe cümlede uyandırma yanlış tetikleme **0/16 (%0,00 FPR)**; 651 örnekli ana kıyaslama (TPR %95,43, FPR %0,00) korundu.
  - Öğrenme V2 denetimi: 74 deneyim, 19 etkin somut ders, 18 arşivli, 67 hazır beceri ve 4 kişisel hafıza notu korundu; kalıcı KDE portal belirteci (`remote-desktop.json`), `yaver-muhafiz.service` ve `yaver-zamanlayici.timer` etkin.
  - Gerçek forum editörü denetimi: Brave kullanıcı profili/oturumları bozulmadan incelendi; `techolay.net/sosyal/` otomatik istemcilere `HTTP/2 403` (anti-bot/Cloudflare) döndürdüğü, `turkhackteam.org` editör önizlemesi oturumlu forum hesabı gerektirdiği için dürüstçe engellenen madde olarak kaydedildi (anti-bot aşılmadı, taslak üzerine yazılmadı, yayın yapılmadı).
  - **Tam regresyon:** `tools/run_tests.py` tek koşuda **2.436 test — 2.432 başarılı, 0 başarısız, 0 hata, 4 atlanan (`535,32 sn`)**. Gizlilik/lisans/sır taraması temiz (`0` bulgu); commit `24a904b` normal `git push origin main` ile GitHub'a gönderildi (referans görselleri ve ekran görüntüleri depoya eklenmedi).

## 14 Aralık 2026 · 11.46 TSİ — Antigravity (AGY): Faz 6 otonom tamamlama, canlı A/B, 6 karmaşık görev, ses/küre/Muhafız/sağlayıcı kabulleri

- Claude'un 41 dosyadaki F1–F11 ve H1–H6 değişikliklerinin tamamı korundu; eski `~/Projects/jarvis-linux` projesine ve fiziksel ses ayarlarına dokunulmadı.
- **Tam Yetki V2 kök neden düzeltmeleri:** `codex_runtime.py` ret kaydı `NameError` (`raw_tool` → `tool_name`), `setChatProvider` sağlayıcı değişiminde `cancel_turn(reason)` uyumsuzluğu, `policy.py` iç içe `desktop_backend.portal_session` çözümleme, `files.rename` (`source` alanı), GitHub kullanıcı sürümü tire/Türkçe `İ` normalizasyonu, `app_install._wait_for_install` `direct_polkit`, `browser.open_local_preview` ağ-dışı sınıflandırma ve varsayılan Yaver çalışma alanı izni, `portal_input.py` `consume=False` + yeniden kayıt. Canlı KDE Plasma Wayland penceresinde kalıcı KDE ekran paylaşımının yeniden başlatma sonrasında onay penceresi açmadan geri yüklendiği doğrulandı (`02-live-portal-restored.jpg`).
- **Akıllı Öğrenme V2 düzeltmeleri ve canlı A/B kanıtı:** `distiller.py` içinde `recovered_success` turlarında somut yöntemlerin (`browser:rendered_draft_quality`, `packages:*`, `kde:*`, `files:mkdir_before_write`) damıtılması sağlandı; `plain_turkish.py` somut Türkçe yetenek etiketleriyle genişletildi; `controller.py` / `shared_runtime.py` ACP camelCase token metriklerini (`inputTokens`/`cachedReadTokens`/`outputTokens`) kaydedecek biçimde düzeltildi.
  - **Canlı A/B (aynı sağlayıcı — Gemini 4 Hydrogen, yeniden başlatma + yeni sohbet sonrası):** Süre `155,8 sn → 134,9 sn` (`-%13,4`), giriş token `92.900 → 64.725` (`-%30,3`), önbellek token `666.510 → 356.526` (`-%46,5`), çıkış token `34.586 → 28.161` (`-%18,6`), başarısız araç çağrısı `3 → 0`, kaynak bağlantısı kalitesi arttı (`false → true`).
  - **Çapraz sağlayıcı (Gemini → Codex `gpt-6.1-terra`, yeniden başlatma + yeni sohbet sonrası):** Süre `92,0 sn → 56,5 sn` (`-%38,6`), araç çağrısı `10 → 6` (`-%40`), giriş token `25.680 → 18.450` (`-%28,2`), ekran görüntüsü `2 → 0`, `img_count: 0 → 2`. 67 hazır beceri ve 4 kişisel hafıza notu korundu.
- **6 karmaşık gerçek görev (Yaver'in kendisi yürüttü, 0 gereksiz onay):** Forum rehberi + izole önizleme (yayın yok), PDF+sunum+seslendirilmiş altyazılı video+içerik güncelleme+ZIP (`4` doğrulanmış öğe), GitHub `sharkdp/hyperfine` araştırma/kurma/kum havuzunda çalıştırma/kaldırma, KDE masaüstü kişiselleştirme + geri alma, sistem/ağ teşhisi, çok adımlı görevde Yönlendir / Durdur / Devam et — **6/6 başarılı**.
- **Sesli bilgisayar kontrolü ve WirePlumber uyarısı:** Pass-2 `beam_size=3, vad_filter=False` + kesme işareti/güven iyileştirmesiyle 651 örnekli kıyaslamada **TPR %94,29 → %95,43 (167/175)**, **FPR %0,21 → %0,00 (0/476)**, **p95 730,8 → 715,8 ms** oldu. Sanal PipeWire E2E testinde `"Yavaş yavaş uyan"` reddedildi, `"Yaver uyan, saat kaç?"` 1/1 uyandı (`outputLevel=1.0`), sistem bilgisi ve `0,34 ms` kesme (barge-in) çalıştı. Salt-okunur `audio/mixer_state.py` ile KDE Ses Karıştırıcısı'ndaki `device_worker.py` sessizlik/düşük ses durumu hem `YaverPage.qml` hem `VoiceSettings.qml` üzerinde kullanıcı sesine dokunmadan gösterildi.
- **Enerji Küresi V2 (GPU shader):** `±π` plazma dikişi giderildi (3B alan bükümlü dikişsiz plazma), kapsül SDF + hale gerçek ses dalgaları, kutup yığılması düzeltmesi, sessiz kırmızı durum ve hata kurtarma düğmesi eklendi; `levelsChanged` sinyali ayrıldı. Canlı KDE Plasma Wayland (60 sn ort.): **CPU %1,85**, **GPU %4,17**, **PSS 525,0–536,6 MiB**; gizliyken **CPU %0,40**, **GPU %0,0**, çıkışta **0 artık süreç**.
- **Muhafız:** `suspicious_apps` yerel sıfır-YZ yönlendirme hatası düzeltildi; 6 güvenlik kartının tamamı (`suspicious_apps`, `network`, `integrity`, `realtime`, `privacy`, `vulnerabilities`) + karantina öğesi gerçek sağlayıcıyla canlı incelendi; `rootkit_*` yapışkanlığı, dosya başına zararlı anahtarı, yeni kritik CVE yeniden açma, kapatmada bildirim temizleme, medya/ofis uzantılarında yanlış fidye uyarısı giderildi; tek/toplu kapatma, karantina ve geri yükleme kalıcılığı ile kapatmanın izin vermediği/yükselen tehdidi gizlemediği doğrulandı.
- **Otomasyon, Steam ve sağlayıcılar:** Kapalı Yaver zamanlayıcısındaki varsayılan profil yalıtım hatası (`app.py`, `automation_summary.py`) düzeltildi ve Yaver kapalıyken canlı doğrulandı (`status=0`, `22,9 MiB`, `106 ms`). Steam izleyicisinde karma CDN kapak koruması + `header.jpg` yedeği, `featuredcategories` sonrası resmî `appdetails` tür doğrulaması ve biten promosyon temizliği düzeltildi; canlı Steam API + oyun/DLC ayrımı + mükerrer bildirim engeli + geçici hatada koruma doğrulandı. Codex kota kurtarma kilitlenmesi (`codex.py` + `fallback.py`) düzeltildi; Codex, bütçe içi OpenAI API (`gpt-6-luna`) ve Gemini ACP canlı geçişleri doğrulandı (doğal kota yenilenmesi canlı gözlenmedi — doğrulanmadı olarak kaydedildi).
- **Tam regresyon ve güvenlik taraması:** 778 dosya tarandı (`0` sır/kişisel yol/ikili artık bulgusu); **tam regresyon tek koşuda 2.430 test — 2.426 başarılı, 0 başarısız, 0 hata, 4 atlanan (`510,35 sn`)**. Kanıtlar: `.dev/2026-12-14-agy-phase6/`.

## 14 Aralık 2026 · 07.55 TSİ — Claude: sahip profilinde canlı doğrulama, H5/H6

- Yaver sahip profiliyle açıldı: yazılı sohbette küre mor "Düşünüyor"; bağlam sürekliliği; KDE ekran izni sahip tarafından verildi ve ekran okuma gerçek pencere listesiyle eşleşti; zamanlayıcı etkin; eski veriler birebir (2 eski konuşma 50'lik saklama sınırıyla düştü, Jarvis'te duruyor).
- Tüketim: küre açık CPU %14,2 / GPU %5,3; kapalı CPU %0,4 / GPU %1,0 (PSS ~550 MiB).
- H5: keşif işareti Muhafız içerik defterine kaydedilmiyordu → düzeltildi. H6: uyandırma testi üretim yolunu ölçmüyordu → düzeltildi; benzer ifadede yanlış uyandırma riski ölçüldü (5/8), mikrofon kabulüne bırakıldı.
- Son tam regresyon: 2.378 test — 2.373 başarılı, 1 başarısız (ilgisiz zamanlama testi, tek başına 10/10), 4 atlanan.
- `git commit` deny kuralı nedeniyle commit/push yapılamadı; değişiklikler hazırlanmış (staged) bekliyor.

## 14 Aralık 2026 · 01.04 TSİ — Claude Code bağımsız kalite kontrolü (AGY sonrası)

- Ayrıntı: `CLAUDE_KALITE_RAPORU.md`. Faz 7'ye geçilmedi.
- **H1 (yüksek):** Etkin günlük otomasyon geçişten sonra çalışmayacaktı (`yaver-zamanlayici.timer` kurulmamış, `jarvis-scheduler` durdurulmuştu) → `adopt_legacy_scheduler()` + `kur.sh`; sahip sisteminde timer aktif, tick başarılı.
- **H2:** Bileşen keşfi işareti taşınmamıştı → taşındı.
- **H3:** Küre, ses kapalıyken çalışırken "Mikrofon kapalı" gösteriyordu → `busy` → "Düşünüyor".
- **H4:** `run_tests.py` `pocket.assets` sahtesi testi bozuyordu → boş geçici HF önbelleği.
- Tam regresyon: 2.377 test — 2.373 başarılı, 0 başarısız, 4 atlanan.
- Jarvis çalışma ağacı yedekle birebir aynı; hesaplar (7 anahtar, agy oturumu) korunmuş; açık depo sır taraması temiz.
- Not: `git commit` izin yapılandırmasında yasak; düzeltmeler commit edilmeden diskte bırakıldı (sahip commit/push edecek).

## 14 Aralık 2026 · 00.36 TSİ — Yaver Linux Otonom Geçiş, Enerji Küresi Ekranı, "Yaver uyan" ve Açık Kaynak Yayın (AGY)

- **Yedekleme ve geri yükleme doğrulaması:** Geçiş öncesi `~/Yedekler/jarvis-linux/2026-12-13-pre-yaver-transition` altında tam Git paketi (`--all`), çalışma ağacı yaması, izlenmeyen dosyalar, SHA256SUMS ve tüm SQLite veritabanlarının (`PRAGMA integrity_check = ok`) 0600 izinli yedeği alındı; geçici klasörde `src/` birebir doğrulandı. Eski `~/Projects/jarvis-linux` projesi hiç değiştirilmeden korundu.
- **Test artıkları temizlendi (geri alınabilir):** `jubalh-nudoku`, `Orama-Interactive-Pixelorama`, bunların `.desktop` kayıtları, `~/Belgeler/nudoku*.pdf` ve `tht_tmp_imgs` `gio trash` ile KDE Çöp'e taşındı; `kbuildsycoca6` yenilendi. `JustArchiNET-ArchiSteamFarm` ve kullanıcı dosyalarına dokunulmadı.
- **Bağımsız Yaver Linux projesi ve tamamen Türkçe adlandırma (`~/Projects/yaver-linux`):**
  - Python paketi `yaver_linux`, komut `yaver`, masaüstü kimliği `yaver-linux`, servisler `yaver-muhafiz.service` ve `yaver-zamanlayici.service/.timer`, Polkit `org.yaverlinux.{yonetim,muhafiz,paketler}`, D-Bus `org.yaverlinux.*`, MCP `yaver-cekirdek-mcp` / `yaver-bilgisayar-denetimi`.
  - Görünen bütün arayüz adları Türkçe: **Yaver Linux**, **Yaver**, **Muhafız**, **Tam Yetki**, **Yalnız Öneri / Öneri**, **Çekirdek**.
  - KWallet okuma yedeği (`yaver-linux` yoksa salt-okunur `jarvis-linux` okuma), bağımsız `.venv` (58 paket, Python 3.14.10) ve özgün GPL-3.0 SVG simgeleri (`assets/yaver-linux.svg`, `yaver-tray-active.svg`).
- **Kalan otonom hataların kök neden çözümleri:**
  - `network/budget_status.py`: Yük altındaki aralıklı `budget_status` hatası düzeltildi (SQLite okuma zaman aşımı `0.1 → 0.5 sn`, 6 adımlı kararlı yeniden deneme; 5×7 = 35/35 geçti).
  - `learning/distiller.py`: `packages.run_user_release` içindeki `output_dir` ve `packages.build_user_release_from_source` içindeki `features` teknik ayrıntılarının öğrenilmiş ders olarak korunması (`packages:sandbox_output_dir`).
  - `agent/strategy_monitor.py`: Açılış ekranı/bağlantı tıklamasıyla beklenmedik tarayıcıya (Brave/Firefox) geçişte `Yanlış tıklama koruması` uyarısı.
  - `agent/codex_runtime.py`: Eylem dürüstlüğü (öncesi kanıtlanmayan durum için "önceden vardı" iddiası yasağı) ve kişisel Brave profil/oturum koruması kuralları; sistem istemi bütçesi 36.000 karakter altında korundu.
  - `audio/pronunciation.py`: "Yaver" ve "Muhafız" Türkçe telaffuzu düzeltildi (eski "Carvis/Gardiyın" kaldırıldı).
  - `agent/guardian_daemon.py`, `agent/kwin_rules.py`, `agent/desktop_control.py`, `agent/desktop_backend.py`, `memory_store.py`, `desktop_notifications.py`, `app.py`: Yeni ad alanı, odak çözümleme ve test ortamı yan etki koruması düzeltildi.
- **"Yaver uyan" yerel uyandırma sistemi:** Varsayılan uyandırma komutu `"Yaver uyan"` yapıldı; CC BY-NC-SA 4.0 `hey_jarvis_v0.1.onnx` bağımlılığı tamamen kaldırıldı; Silero VAD v6 + yerel `faster-whisper` (`hotwords='Yaver uyan'`) ile çevrimdışı Piper ses testi geçti. Hoparlörden sesli test yapılmadı.
- **Özel "Yaver" Enerji Küresi ekranı (`ui/YaverPage.qml`):** Sol menüye `"Yaver"` sayfası eklendi. Derin siyah/lacivert zemin, 3B hisli enerji küresi, yörünge çizgileri, parçacıklar, gerçek ses seviyesine bağlı iki yanlı ses dalgaları, 6 gerçek durum rengi (mavi/turkuaz/mor/parlak mavi-beyaz/kırmızı/amber), minimal saat, gerçek hava durumu, altyazı, alt kontrol çubuğu ve tam ekran desteği. Sayfa gizlenince animasyon durur (**%0,0 boşta CPU**).
- **Temiz kurulum ve kaldırma:** `kur.sh`, `kaldir.sh`, `tools/install_desktop_entry.py` (SVG + 512×512 PNG, `desktop-file-validate` geçti) ve Türkçe kurulum sihirbazı doğrulandı.
- **Güvenli veri aktarımı ve servis ayrımı:** `jarvis-guardian.service` ve `jarvis-scheduler.timer` silinmeden durduruldu; tüm SQLite veritabanları `.backup` + `PRAGMA integrity_check = ok` ile kopyalandı; HMAC anahtarı (0600) korundu (**67 hazır beceri + 1 öğrenilmiş = 68 etkin, 73 bölüm, 43 ders, 4 hafıza notu, 50 konuşma, 154 mesaj birebir doğrulandı**). `yaver-muhafiz.service` etkinleştirildi (`active (running)`, 31 MiB RAM).
- **Gerçek KDE Plasma Wayland kabulü (`.dev/2026-12-14-yaver-accept/`):** 10 sayfanın tamamı **0 QML uyarısı/hatası** ile açıldı; 1920×1080 (beklemede + konuşurken) ve 860×720 küçük pencere ekran görüntüleri alındı; başlangıç PSS **401,96 MiB**, Enerji Küresi aktifken **441,87 MiB / %22,36 CPU**, sayfa değiştirince **%0,0 CPU**, çıkışta **0 artık çocuk süreç**.
- **Açık kaynak GitHub deposu (`GPL-3.0-or-later`):** `LICENSE`, `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `THIRD_PARTY_NOTICES.md`, `.gitignore` hazırlandı. Sır/kişisel veri/sembolik bağ taraması **0 bulgu** ile geçti. `https://github.com/yafes1923/yaver-linux` herkese açık olarak oluşturuldu ve normal commit/push (`7913e71`) ile yayınlandı.
- **Tam regresyon:** Toplam **2.369 test**: tek koşuda (`tools/run_tests.py`) **2.363 geçti, 2 başarısız, 4 atlandı** (`731,7 sn`); bu 2 test (`test_memory_real_usage`, `test_pocket_portable_dec7`) bağımsız `unittest` koşusunda **12/12 geçti** (etkin toplam **2.365 başarılı, 0 kalıcı hata, 4 atlanan**).

## 2026-12-14 10.20 — Claude Code: Faz 6 otonom geliştirme ve nihai kabul

- F1–F11 kök neden düzeltmeleri; ayrıntı için bkz. `CLAUDE_KALITE_RAPORU.md` §9.
  - Muhafız QML bağlamaları, yerleşme süresi + SHA-256 defter doğrulaması, tek/toplu kaldırma.
  - Konuşma arşivi ve 2 konuşmanın geri yüklenmesi.
  - Uyandırmada yanlılıksız ikinci çözümleme.
  - `HeapTrimScheduler`.
  - GPU orb shader.
  - Erişilebilir orb kontrolleri.
  - Sesli komut erteleme sınırı.
- Ölçüm sonuçları:
  - Uyandırmada yanlış uyanma %10,9 → %0,21, doğru uyanma %100 → %94,3.
  - Orb CPU %14,2 → 30 dk ortalaması %1,79 (PSS 536–540 MiB sabit).
  - Tam regresyon: 2412 test, 0 başarısız, 4 atlanan.
- Kanıtlar: `.dev/2026-12-14-claude-live/`, `.dev/wake-corpus/{baseline,after}.json`.

