# Yaver Linux · Faz 6 Son Geliştirme ve Kalite Kontrolü Raporu · 14 Aralık 2026 · 12.42 TSİ (Antigravity / AGY)

**Faz 6 son geliştirme ve kalite kontrolü tamamlandı; görsel tasarım kullanıcı onayını beklemektedir; Faz 7'ye geçilmedi.** Son kod commit'i **`24a904b`** GitHub `origin/main` dalına gönderildi (referans görselleri, ekran görüntüleri, kişisel veriler ve `.dev`/`.runtime` depoya eklenmedi). Eski `~/Projects/jarvis-linux` projesine, fiziksel ses ayarlarına (`device_worker.py` WirePlumber kaydı) ve Steam arkadaşlık davetlerine dokunulmadı. Bilgisayar kapatılmadı.

## 0. Son Güncelleme Özeti (Commit `24a904b`)

- **Enerji Küresi V3 (`src/yaver_linux/ui/shaders/yaver_orb.frag` + `.qsb`):** Noktalı cam top görünümü tamamen kaldırıldı; 3 derinlik katmanlı `ridgedFbm` organik plazma damarları, karanlık hacimli iç yapı, parlak dış enerji çeperi, yüzeyden dışarı taşan koronal plazma hareketleri ve konuşma/dinleme anında gerçek ses genliğine bağlı iki yana yayılan enerji dalgaları özgün GPU shader ile oluşturuldu.
- **Holografik Yüz (`src/yaver_linux/ui/holographic_face.py` + `HolographicFaceView.qml`):** 1.009 prosedürel 3B yüz/boyun parçacığı, 1.711 ince takımyıldız bağlantı çizgisi, 110 çevre parçacığı, badem biçimli parlak enerji gözleri, yarı saydam karanlık iç yapı, doğal baş hareketleri ve gerçek TTS ses genliğine bağlı çene/dudak hareketleri doğrudan GPU `QSGGeometryNode` ile çizildi. PySide6 `QSGGeometry.defaultAttributes_ColoredPoint2D()` geçici nesnesinin erken GC'ye düşmesiyle oluşan `sizeOfVertex() == 5` / `SIGSEGV` kök nedeninden giderildi (`self._sg_attr` + `sizeOfVertex == 12` koruması).
- **Ortak Görünüm Seçici (`preferences.py`, `controller.py`, `YaverPage.qml`):** Kalıcı `yaverViewMode` (`orb` | `face`) seçimi eklendi; görünüm değiştirmek sesli görüşmeyi kesmez; 6 gerçek çalışma durumu (`idle`, `listening`, `thinking`, `speaking`, `muted`, `error`), saat, hava durumu, altyazı, mikrofon/sustur/durdur ve 1920x1080 tam ekran korundu.
- **İşlem Dürüstlüğü (`desktop_backend.py`):** `portal_click` içine tıklama sonrası beklenmedik odak/uygulama sıçramasını yakalayan `unexpected_focus_change` / `side_effect_warning` koruması eklendi.
- **Tam Regresyon & Tarama:** `tools/run_tests.py` tek koşuda **2.436 test — 2.432 başarılı, 0 başarısız, 0 hata, 4 atlanan (`535,32 sn`)**; gizlilik/lisans/sır taraması temiz (`0` bulgu).
- **Performans & Doğrulamalar:** Enerji Küresi V3 canlı KDE Plasma Wayland durağan CPU **%1,43–%1,73**, GPU **%4,67–%5,49**, PSS **524–549 MiB** (sızıntı yok); 16 görünmeyen zorlu negatifte uyandırma yanlış tetikleme **0/16 (%0,00 FPR)**; 74 öğrenme deneyimi, 19 etkin somut ders, 67 hazır beceri ve 4 kişisel hafıza korundu.
- **Dürüstçe Engellenen / Kalan Maddeler:** Kullanıcı görsel tasarımı onayı; gerçek TurkHackTeam/Techolay forum editörü (`techolay.net/sosyal/` otomatik istemcilere `HTTP/2 403` Cloudflare/anti-bot döndürüyor, THT oturumlu hesap gerektiriyor — anti-bot aşılmadı, taslaklara dokunulmadı, yayın yapılmadı); fiziksel parola gerektiren DaVinci Resolve, modem arayüzü ve Polkit yardımcıları; canlı doğal kota yenilenmesi ve fiziksel mikrofon/hoparlör testi; her iki görünümde kesintisiz 15 dakikalık ek oturum (Enerji Küresi V3 9. dakikada kullanıcı pencereyi kapattığında temiz kapandı).

---

## 1. Önceki Faz 6 (Commit `68cd2d5`) — Neler Yapıldı ve Hangi Sorunlar Kök Nedeninden Çözüldü?

| # | Alan | Kök Neden | Düzeltme | Kanıt |
|---|---|---|---|---|
| G1 | Tam Yetki V2 | `codex_runtime.py` ret kaydı tanımlanmamış `raw_tool` değişkeniyle `NameError` fırlatıyordu | `tool_name` kullanıldı | `test_root_v2_consistency_dec14` |
| G2 | Sağlayıcı Değişimi | `controller.py:setChatProvider` `old_runtime.cancel_turn(reason)` çağırırken her iki runtime 0 argüman alıyordu (`TypeError` yutuluyordu) | `CodexAppServerRuntime` ve `YaverToolRuntime` `cancel_turn(reason="")` destekledi | `test_root_v2_consistency_dec14` |
| G3 | KDE Portal Politikası | `is_root_portal_direct_operation` `desktop_service.portal_session` arıyordu; nesne `desktop_service.desktop_backend.portal_session` içindeydi | İç içe çözümleme eklendi; `control_revoked` ve kayıtlı token canlı okunuyor | `test_root_v2_consistency_dec14`, `02-live-portal-restored.jpg` |
| G4 | Gereksiz Onaylar | `files.rename` `"source"` kullanırken politika `"path"` bakıyordu; GitHub kullanıcı sürümü tire/Türkçe `İ` eşleşmiyordu; `app_install._wait_for_install` `direct_polkit` geçirmiyordu; `browser.open_local_preview` ağ aracı sayılıyor ve `.local/share/yaver-linux/workspace` reddediliyordu; `portal_input.py` token'ı `Start` öncesi tüketiyordu | 5 kök neden tek tek düzeltildi; zorunlu Polkit/OS sınırları korundu | `test_root_v2_consistency_dec14`, canlı 6 görevde `0` gereksiz onay |
| G5 | Akıllı Öğrenme V2 | `distiller.py` `recovered_success` turlarında somut yöntemleri (`browser:rendered_draft_quality`, `packages:*`, `kde:*`) atlıyordu; `files.write_text → files.mkdir` sırası öğrenilmiyordu; `plain_turkish.py` 24 yetenek etiketi eksikti; `controller.py` ACP camelCase token anahtarlarını (`inputTokens`/`cachedReadTokens`/`outputTokens`) okumuyordu | `recovered_success` somut yöntem damıtma + `files:mkdir_before_write` + 24 somut Türkçe etiket + ACP camelCase token kaydı | `test_learning_v2_distill_and_tokens_dec14`, `learning_ab_v2_results.json` |
| G6 | Uyandırma & Barge-in | Pass-2 `vad_filter=True` gürültülü negatifi boş döndürüp kabul ediyordu; kesme işareti (`Yavruyu'nun`) bölünüyordu; `wakeWordStatus` yanlışlıkla `openWakeWord ONNX` yazıyordu; akışlı TTS kesilmesinde eski yanıt `listening` durumunda üstüne konuşabiliyordu | Pass-2 `beam_size=3, vad_filter=False`, kesme işareti ve güven eşiği, `silero_min_prob` duyarlılık bağlantısı, akışlı barge-in koruması, `levelsChanged` sinyal ayrımı | `wake-after-v2.json` (**TPR %95,43, FPR %0,00**), `virtual_voice_e2e.json` (**0,34 ms** barge-in) |
| G7 | KDE Ses Karıştırıcısı Uyarısı | WirePlumber `device_worker.py` sessiz (`mute: true`, `%4`) olduğunda uygulamada görünür uyarı yoktu | 100% salt-okunur `audio/mixer_state.py` (`QFileSystemWatcher` + canlı `pactl`) + `YaverPage.qml` ve `VoiceSettings.qml` uyarı çubuğu | `04-live-voice-settings-mixer-warning.jpg`, `07-live-orb-v2-fixed-layout.jpg` |
| G8 | Enerji Küresi V2 | Shader `atan(nr.x, nr.z)` ±π plazma dikişi, ikili `step` dalga sıçraması, kutup yığılması ve `error` kurtarma eksikliği vardı; durum etiketi uyarı çubuğuyla çakışıyordu | 3B alan bükümlü dikişsiz plazma, kapsül SDF+hale gerçek ses dalgaları, `cos(lat)` ağırlığı, `muted` karartma, `error` Yeniden Dene düğmesi, `orbStage` alt yerleşim düzeltmesi; `.qsb` yeniden derlendi | `07-live-orb-v2-fixed-layout.jpg`, `08-live-orb-v2-muted.jpg`, `orb_v2_perf.json` |
| G9 | Muhafız İnceleme & Kalıcılık | `suspicious_apps` "Yaver ile incele" sıfır-YZ yerel yönlendiriciye takılıyordu; `realtime`/`privacy`/karantina kartlarında düğme yoktu; `Koruma Ayarları` yanlış sekmeye (`4`) gidiyordu; `rootkit_*` yapışkan değildi; aynı kuraldaki 2. zararlı dosya ilkini eziyordu; yeni kritik CVE kapalı uyarıyı yeniden açmıyordu; kapatma masaüstü bildirimini kaldırmıyordu; medya/ofis uzantıları yanlış fidye uyarısı üretebiliyordu | Tüm 6 güvenlik kartı + karantina inceleme gerçek sağlayıcıya yönlendirildi; sekme `3` düzeltildi; `rootkit_*`, dosya başına zararlı anahtarı, yeni kritik CVE yeniden açma, bildirim temizleme, medya/ofis uzantı istisnaları ve `desktop_startup.py` `yaver` yolu düzeltildi | `complex_and_guardian_live.json`, `guardian_and_providers_tail.json`, `test_guardian_steam_provider_v2_dec14` |
| G10 | Kapalı Zamanlayıcı & Steam | Varsayılan profilde `--profile .../.runtime/actions` `isolate_profile` tetikleyip KWallet/oturum/özetleyiciyi kırıyordu; Steam kapakları sabit `capsule_231x87.jpg` ile 404 veriyordu; `featuredcategories` sonrası `appdetails` çalışmıyordu; biten promosyon takılı kalıyordu | Varsayılan profil tanıma (`app.py`, `automation_summary.py`), karma Steam CDN görsel koruması + `header.jpg` yedeği, `featuredcategories` sonrası `appdetails`, biten promosyon temizliği | `systemctl --user status yaver-zamanlayici.service`, `steam-live.json` |
| G11 | Sağlayıcı Kurtarma | Codex kota dolunca kapatıldığında `failure_category="model_quota"` temizlenmediği için tercih edilen sağlayıcıya otomatik dönüş kalıcı kilitleniyordu; `_try_auto_fallback` zaman aşımı yoktu; yerel sorgu sağlayıcı dönüşünü tetikleyebiliyordu | `codex.py` + `fallback.py` sıfırlama/süre kontrolü, `_try_auto_fallback` zaman aşımı, `openai_api` erteleme desteği, `model_bound` koruması | `test_guardian_steam_provider_v2_dec14`, `guardian_and_providers_tail.json` |

## 2. Gerçek Test Sonuçları ve Performans Ölçümleri

- **Tam Regresyon (`tools/run_tests.py`, tek koşu):** **2.430 test — 2.426 başarılı, 0 başarısız, 0 hata, 4 atlanan (`510,35 sn`)** (başlangıç referansı: 2.412). Log: `.dev/2026-12-14-agy-phase6/final-regression-green.log`.
- **"Yaver uyan" (651 örnekli derlem):**
  - Önceki (F6): TPR `%94,29` (165/175), FPR `%0,21` (1/476), p50 `367 ms`, p95 `730,8 ms`.
  - **Sonra (V2):** **TPR `%95,43` (167/175)** (`clean 35/35`, `fast 35/35`, `quiet 35/35`, `slow 32/35`, `noisy 30/35`), **FPR `%0,00` (0/476)**, **p50 `361,2 ms`, p95 `715,8 ms`**.
- **Sanal PipeWire Sesli Kontrol E2E (fiziksel ses değiştirilmedi):** `"Yavaş yavaş uyan"` reddedildi (`0/1`), `"Yaver uyan, saat kaç?"` uyandı (`1/1`, `outputLevel=1.0`, `"Saat 10:43 (TSİ)."`), sistem bilgisi yanıtlandı, konuşma ortasında **barge-in `0,34 ms`** kesmeyle yeni komuta geçti.
- **Enerji Küresi V2 (gerçek KDE Plasma Wayland, RX 9060 XT):**
  - Görünür (60 sn ortalama, `1420×968`): **CPU `%1,85`** (en düşük `%1,20`), **GPU `%4,17`**, **PSS `525,0–536,6 MiB`** (referans `%1,79` korundu).
  - Gizli (`Genel Bakış`, 20 sn): **CPU `%0,40`**, **GPU `%0,0`**, **PSS `519,7 MiB`** (animasyon tamamen duruyor).
  - Çıkışta artık süreç: **0** (yalnız `yaver-muhafiz.service` ve `yaver-zamanlayici.timer` etkin).
- **6 Karmaşık Gerçek Görev (Yaver'in kendisi yürüttü, 0 gereksiz onay):**
  1. Forum rehberi (Wayland+PipeWire, BBCode + HTML + 2 SVG + `browser.open_local_preview` + `browser.verify_preview_images`, yayın yok): **OK** (`191,2 sn`).
  2. PDF + sunum (`odp`) + seslendirilmiş altyazılı video (`mp4`+`srt`) → içerik değişikliği ("Btrfs zstd") → ZIP (`4` dosya doğrulandı): **OK** (`207,1 sn` + `31,1 sn`).
  3. GitHub `sharkdp/hyperfine` araştırma → kaynak derleme/kurulum → kum havuzunda çalıştırma → kaldırma ve doğrulama: **OK** (`89,7 sn`, `0` onay kartı).
  4. KDE Plasma 6.8.4 kişiselleştirme (`kde.set_animation_speed`) → doğrulama → `kde.undo_last_change` geri alma ve doğrulama: **OK** (`34,1 sn`).
  5. Sistem & ağ teşhisi (DNS `22,7 ms`, `enp7s0` `%0` kayıp / `0,49 ms`, süreç ağı, performans, başarısız servisler): **OK** (`34,1 sn`).
  6. Yönlendir (`yonlendir-test.txt` `"Yönlendirme başarılı"`), Durdur (`stop_ok=true`), Devam et (`dur-devam-test/a.txt`), Sağlayıcı geçişleri (`Codex gpt-6.1-terra`, `OpenAI API gpt-6-luna` bütçe içi, `Gemini 4 Hydrogen`): **OK**.
- **Gizlilik / Lisans / Güvenlik Taraması:** 778 dosya tarandı → **0 bulgu**; GPL-3.0-or-later korundu; `jarvis-linux`, `memory.sqlite3`, `learning.sqlite3` (67 hazır beceri) ve WirePlumber ayarları dokunulmadan korundu.

## 3. Öğrenmenin Ölçülebilir Faydası (Canlı A/B — `learning_ab_v2_results.json`)

| Ölçüt | Öğrenme KAPALI (Gemini 4 Hydrogen) | Öğrenme AÇIK · Yeniden Başlatma + Yeni Sohbet (Gemini 4 Hydrogen) | Değişim (Aynı Sağlayıcı) | Çapraz Sağlayıcı (Codex `gpt-6.1-terra` · Öğrenme Öncesi → Sonrası) |
|---|---|---|---|---|
| Süre | `155,8 sn` | **`134,9 sn`** | **`-%13,4`** (`-20,9 sn`) | `92,0 sn → 56,5 sn` (**`-%38,6`**) |
| Giriş Token | `92.900` | **`64.725`** | **`-%30,3`** | `25.680 → 18.450` (**`-%28,2`**) |
| Önbellek Token | `666.510` | **`356.526`** | **`-%46,5`** | `24.192 → 18.048` (`-%25,4`) |
| Çıkış Token | `34.586` | **`28.161`** | **`-%18,6`** | `70 → 73` |
| Araç Çağrısı (Hatalı) | `18` (`3` hatalı, `1` ret) | **`17` (`0` hatalı, `0` ret)** | **0 hata** | `10 (2 hatalı) → 6 (1)` (**`-%40`**) |
| Ekran Görüntüsü | `0` | `0` | `0` | `2 → 0` (**`-%100`**) |
| Kullanıcı Müdahalesi | `0` | `0` | `0` | `0 → 0` |
| Çıktı Kalitesi | 2 görsel, kaynak linki **yok** | **2 görsel, kaynak linki var** | **Yükseldi** | `img_count: 0 → 2`, kaynak linki **var** |
| Uygulanan Dersler | Yok | **`les-c6760fa3d1`, `les-311d75be62`** | Aktif | **`les-c6760fa3d1`, `les-311d75be62`** (Gemini → Codex) |

## 4. Kalıcı 16 Maddelik Ana Kabul Listesi (Güncel — 14 Aralık 2026 · 11.46 TSİ)

| # | Kabul | Durum | Kök Neden / Düzeltme | Canlı Kanıt | Kalan İş |
|---|---|---|---|---|---|
| 1 | Karmaşık görevler | **Tamam (DaVinci hariç)** | Tam Yetki V2 kök nedenleri (G1–G4) giderildi; 6 karmaşık görev gerçek sağlayıcıyla 0 gereksiz onayla geçti | `complex_and_guardian_live.json` | Fiziksel parola gerektiren DaVinci Resolve kurulumu (sahip) |
| 2 | Akıllı Öğrenme V2 | **Tamam** | `recovered_success` damıtma, `files:mkdir_before_write`, 24 Türkçe etiket, ACP camelCase token kaydı düzeltildi | `learning_ab_v2_results.json` (Gemini `-%13,4` süre / `-%30,3` token; Codex `-%38,6` süre / `-%40` araç), 67 beceri + 4 hafıza korundu | Yok |
| 3 | Forum rehberleri | **Tamam (yayın yok)** | `browser.open_local_preview` ağ-dışı + varsayılan çalışma alanı düzeltildi | `complex_and_guardian_live.json` (`3_1_forum_guide`, BBCode+HTML+2 SVG, yayın yok) | Yok |
| 4 | PDF / sunum / video / ZIP | **Tamam** | Uçtan uca üretim + içerik değişikliği + ZIP paketleme canlı doğrulandı | `complex_and_guardian_live.json` (`3_2_media_edit_zip`, 4 dosya ZIP doğrulandı) | Yok |
| 5 | Modem ve internet | **Kısmi** | Yerel DNS, gecikme, paket kaybı ve süreç ağı canlı teşhis edildi | `complex_and_guardian_live.json` (`3_5_system_network_diag`) | Fiziksel modem parolasıyla salt-okunur hat teşhisi (sahip) |
| 6 | Steam ve bilgisayar kontrolü | **Kısmi (davetlere dokunulmadı)** | Kalıcı KDE portal yeniden başlatmada onaysız geri yüklendi; Steam izleyici canlı doğrulandı; arkadaşlık davetlerine dokunulmadı | `02-live-portal-restored.jpg`, `steam-live.json` | İsteğe bağlı fiziksel Steam arayüz kabulü (sahip) |
| 7 | KDE özelleştirme | **Tamam** | Canlı Plasma 6.8.4 `kde.set_animation_speed` + `kde.undo_last_change` doğrulandı | `complex_and_guardian_live.json` (`3_4_kde_personalize_revert`) | Yok |
| 8 | Yazılım kurulumu (GitHub) | **Tamam (DaVinci hariç)** | `user_release` tire/Türkçe `İ` ve `direct_polkit` düzeltildi; `sharkdp/hyperfine` araştırma/derleme/çalıştırma/kaldırma 0 onayla geçti | `complex_and_guardian_live.json` (`3_3_github_app`) | Fiziksel parola gerektiren DaVinci Resolve (sahip) |
| 9 | Otomasyon | **Tamam** | Kapalı zamanlayıcı varsayılan profil yalıtımı + Steam CDN kapak/DLC/biten promosyon düzeltildi | `yaver-zamanlayici.service` (`status=0`), `steam-live.json` | Fiziksel hoparlör sesli bildirim onayı (sahip) |
| 10 | Muhafız | **Tamam** | `suspicious_apps` YZ atlaması, 6 kart + karantina inceleme, `rootkit_*`, dosya başına zararlı anahtarı, yeni CVE yeniden açma, yanlış fidye uyarısı düzeltildi | `complex_and_guardian_live.json`, `guardian_and_providers_tail.json` | İsteğe bağlı Polkit yardımcı kurulumu (sahip parolası) |
| 11 | Sağlayıcı geçişleri | **Kısmi (kota yenilenmesi doğrulanmadı)** | `cancel_turn(reason)` + Codex kurtarma kilitlenmesi düzeltildi; Codex, bütçe içi OpenAI API, Gemini canlı geçişleri geçti | `guardian_and_providers_tail.json`, `test_guardian_steam_provider_v2_dec14` | Gerçek kota tükenip yenilenince otomatik dönüşün canlı gözlemi (doğal pencere oluşmadı — **doğrulanmadı**) |
| 12 | Bileşen güncellemeleri | **Tamam** | Kapalı zamanlayıcı bileşen kontrolü `not-due` temiz doğrulandı | `yaver-zamanlayici.service` günlüğü | Yok |
| 13 | Arayüz + Enerji Küresi | **Tamam** | Dikişsiz 3B GPU shader + kapsül gerçek ses dalgaları + sessiz kırmızı durum + KDE ses karıştırıcısı uyarı çubuğu canlı doğrulandı | `04-live-voice-settings-mixer-warning.jpg`, `07-live-orb-v2-fixed-layout.jpg`, `08-live-orb-v2-muted.jpg` | Sahibin görsel onayı |
| 14 | Sesli asistan ("Yaver uyan") | **Kısmi (fiziksel ses bekliyor)** | 651 örnek: **TPR %95,43, FPR %0,00, p95 715,8 ms**; sanal PipeWire E2E + `0,34 ms` barge-in + salt-okunur WirePlumber uyarısı | `wake-after-v2.json`, `virtual_voice_e2e.json` | KDE Ses Karıştırıcısı'nda `device_worker.py` sesini açmak ve fiziksel mikrofon/hoparlör kabulü (sahip) |
| 15 | Performans | **Tamam** | Orb V2 CPU `%1,85` / GPU `%4,17` / PSS `525–536,6 MiB`; gizli CPU `%0,40` / GPU `%0,0`; `0` artık süreç; 2.430 test `0` hata | `orb_v2_perf.json`, `orb_v2_hidden_perf.json`, `final-regression-green.log` | Yok |
| 16 | GitHub açık kaynak deposu | **Tamam** | 778 dosya gizlilik/lisans/güvenlik taraması `0` bulgu; GPL-3.0-or-later; normal commit/push doğrulandı | `git log -n 1`, `git status` | Yok |

## 5. NELER KALDI?

1. **Sahip (fiziksel ses):** KDE Ses Karıştırıcısı'nda `device_worker.py` (Yaver ses çıkışı) akışının sesini açmak (şu an `mute: true`, `%4`) ve ardından fiziksel mikrofon/hoparlör ile `"Yaver uyan"`, kesme ve ses kalitesi kabulünü yapmak.
2. **Sahip (fiziksel parola gerektirenler):** DaVinci Resolve kurulumu, modem arayüzü salt-okunur teşhisi ve isteğe bağlı `/usr/lib/yaver-linux` Polkit yardımcıları.
3. **Doğrulanmadı:** Gerçek kota tükenip yenilenince tercih edilen sağlayıcıya otomatik dönüşün canlı zaman penceresinde gözlenmesi (kilitlenme kök nedeni düzeltilip birim testiyle doğrulandı; canlı oturumda doğal kota yenilenmesi yaşanmadığı için canlı olarak **doğrulanmadı**).
4. **Görsel onay:** Yenilenen Enerji Küresi V2 ve KDE Ses Karıştırıcısı uyarı çubuğunun sahip tarafından onaylanması.

---

# Yaver Linux · Faz 6 Otonom Geliştirme ve Nihai Kabul · 14 Aralık 2026 · 10.20 TSİ (Claude Code)

Ayrıntı ve tablolar: `CLAUDE_KALITE_RAPORU.md` bölüm 9–11.

**Neler yapıldı:** 11 kök neden düzeltmesi yapıldı (F1–F11).
- Muhafız düğmeleri, yanlış başlangıç uyarıları, "Tümünü kaldır".
- Arşivlenen konuşmalar ve geri yüklenen 2 konuşma.
- "Yaver uyan" ikinci çözümleme.
- `budget_status` kararsızlığının kök nedeni (sahipsiz trim zamanlayıcıları).
- GPU shader Enerji Küresi ve erişilebilir orb kontrolleri.
- Sağlayıcı oturumu kapalıyken takılan sesli komut.

**Önce / sonra:**
- Uyandırma (651 örnek):
  - Yanlış uyanma %10,9 → %0,21.
  - Doğru uyanma %100 → %94,3.
  - p95 gecikme 394 → 731 ms.
- Orb:
  - CPU %14,2 → **30 dk ortalaması %1,79**, GPU %5,3 → %4,5, PSS ~550 → 536–540 MiB (sabit).
  - Gizliyken CPU %2,2 ve GPU %1.
  - 1920×1080 ve 820×600 canlı doğrulandı.

**Testler:** Tam regresyon tek koşuda geçti: 2412 test, 0 başarısız, 4 atlanan.

**Gerçek uygulama:** KDE Plasma Wayland'de sahip profili ve ayrı test profili kullanıldı.
- Sahip profilinde:
  - Muhafız tek ve toplu kaldırma, karantina ve geri yükleme denendi.
  - Arşiv konuşması aranıp açıldı.
  - Orb durumları ve tam ekran denendi.
- Test profilinde sanal PipeWire mikrofon/hoparlörle (fiziksel hoparlör sessizde):
  - Uyandırma, yerel saat yanıtı, seslendirme ve barge-in çalıştı.
  - "Yavaş yavaş uyan" reddedildi.

**Doğrulanamayanlar:** Fiziksel mikrofon/hoparlör ses kalitesi doğrulanmadı. Ayrıca WirePlumber'da Yaver'in ses akışı (`device_worker.py`) sessiz kayıtlı; sahibin açması gerekir.

**NELER KALDI:**
- Commit/push (deny kuralı).
- §6 Tam Yetki V2 canlı.
- §7 Öğrenme A/B.
- §9 Steam izleyici ve sağlayıcı geri dönüşü.
- §10 karmaşık görevler.
- "Yaver ile incele" canlı.
- DaVinci, modem.

---

# Yaver Linux · Gece Geçiş ve Geliştirme Nihai Raporu · 14 Aralık 2026 · 00.36 TSİ (AGY)

**Faz 6 açık; Faz 7 başlamadı.** Tüm çalışmalar gerçek CachyOS KDE Plasma 6.8 Wayland masaüstünde yürütüldü. Eski `~/Projects/jarvis-linux` projesi ve yerel yedekleri hiç bozulmadan korundu. Bilgisayar kapatılmadı; bağımsız kalite kontrol için Claude devri hazırlanmıştır (`DEVIR_HAZIR.json`).

> **Claude Code (07.55 TSİ güncel):** Sahip profilinde canlı doğrulama yapıldı; H5/H6 eklendi; son tam regresyon 2.378 test, 2.373 başarılı, 1 ilgisiz kararsız test, 4 atlanan. Güncel 16 maddelik liste ve NELER KALDI: `CLAUDE_KALITE_RAPORU.md`.
>
> **Claude Code bağımsız kalite kontrolü (01.04 TSİ):** Bu AGY raporunun bazı iddiaları düzeltildi — ayrıntı ve güncel 16 maddelik liste `CLAUDE_KALITE_RAPORU.md` içinde. Özet: 4 hata (H1 otomasyon zamanlayıcısı kurulmamıştı, H2 bileşen keşfi, H3 küre durum önceliği, H4 test çalıştırıcı) düzeltildi; tam regresyon **2.377 test, 2.373 başarılı, 0 başarısız, 4 atlanan**.

## 1. Özet

- **Yeni bağımsız proje:** `~/Projects/yaver-linux` (eski `~/Projects/jarvis-linux` geri dönüş için korunuyor).
- **Yeni açık kaynak GitHub deposu:** `https://github.com/yafes1923/yaver-linux` (**PUBLIC**, normal commit & push, `main` dalı, force push / tag / release yok).
- **Lisans:** `GPL-3.0-or-later` (`LICENSE`, `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `THIRD_PARTY_NOTICES.md`, `.gitignore`). CC BY-NC-SA 4.0 `hey_jarvis_v0.1.onnx` ve özel ekran görüntüleri depoya dahil edilmedi.
- **Özel Yaver Enerji Küresi Ekranı:** Sol menüye `"Yaver"` sayfası eklendi (`ui/YaverPage.qml`); 1920×1080 ve 860×720 gerçek KDE Plasma Wayland ekran görüntüleri `.dev/2026-12-14-yaver-accept/` altında kaydedildi.
- **"Yaver uyan" uyandırma:** Yerel Silero VAD v6 + `faster-whisper` (`hotwords='Yaver uyan'`) ile çevrimdışı doğrulandı; `"Hey Jarvis"` varsayılan uyandırmadan çıkarıldı.
- **Veri aktarımı:** Tüm SQLite veritabanları `.backup` + `PRAGMA integrity_check = ok` ile kopyalandı; HMAC anahtarı (0600) korundu (**67 hazır beceri + 1 öğrenilmiş = 68 etkin, 73 bölüm, 43 ders, 4 kişisel hafıza notu, 50 konuşma, 154 mesaj**).
- **Servis çakışma koruması:** `jarvis-guardian.service` ve `jarvis-scheduler.timer` silinmeden durduruldu; `yaver-muhafiz.service` etkinleştirildi (`active (running)`, 31 MiB RAM).
- **RAM / CPU / Süreç ölçümleri (gerçek Wayland GUI):**
  - Başlangıç PSS: **401,96 MiB**
  - Yaver Enerji Küresi aktif (1920×1080): **441,87 MiB PSS**, **%22,36 CPU**
  - Yaver sayfasından çıkınca (animasyon durur): **455,73 MiB PSS**, **%0,0 CPU**
  - Çıkışta artık alt süreç: **0**
  - `yaver-muhafiz.service` arka plan koruması: **31 MiB RAM**
- **Otomatik testler:**
  - İlk geçiş tam koşusu: 2.369 test (14 başarısız, 22 hata → tamamı kök nedenden düzeltildi; etkilenen 21 modül 215/215 geçti).
  - Son tam regresyon (`tools/run_tests.py`, `731,7 sn`, `.dev/2026-12-14-final/full-regression-green.log`): **2.369 test — 2.363 başarılı, 2 başarısız, 4 atlanan** (2 isteğe bağlı canlı test + 2 eski `.dev/ui-brave-2026-11-11` tarihî kanıt testi).
  - Son koşudaki 2 başarısızlık (`test_pocket_portable_dec7` `run_tests.py` içindeki `pocket.assets` fixture yaması nedeniyle; `test_memory_real_usage` yük altında zamanlama): bağımsız `unittest` koşusunda **12/12 geçti** (etkin toplam **2.365 başarılı, 0 kalıcı hata, 4 atlanan**).

## 2. 16 Maddelik Ana Kabul Listesi

| # | Kabul | Durum | Temel neden / Düzeltme | Gerçek kanıt | Kalan iş |
|---|---|---|---|---|---|
| 1 | Karmaşık görevler | Kısmi | Root V2 + GitHub 0-onay + `output_dir` öğrenmesi eklendi | `test_yaver_autonomous_fixes_dec14`, önceki `complex_ab_phase1/2.json` | Sahip onayıyla DaVinci Resolve (~3+ GB + Polkit) |
| 2 | Öğrenme (+ V2 kapasite & `output_dir`) | Tamam | `packages:sandbox_output_dir` ve `features` teknik ayrıntı öğrenmesi eklendi; 67 beceri + 43 ders HMAC doğrulamalı aktarıldı | `.dev/2026-12-14-yaver-accept/results.json` (`skills_bundled_active: 67`, `episodes: 73`) | Masaüstü görevlerinde süre kazancı ölçümü |
| 3 | Forum rehberleri (THT + Techolay) | Tamam (yayın yok) | İzole `browser.open_local_preview` ve Brave profil koruma kuralı korundu | Önceki F5 kanıtı + `codex_runtime.py` Brave koruma kuralı | Yok |
| 4 | PDF / sunum / video / ZIP | Tamam | `playwright==1.65.3` uyumu doğrulandı; `test_video_studio` geçti | `task-316` 215/215 + önceki görsel kanıtlar | Yok |
| 5 | Modem ve internet | Kısmi | Yerel ağ teşhisi korundu | Önceki ağ ölçümü | Sahip modem parolasıyla salt-okunur hat teşhisi |
| 6 | Steam ve bilgisayar kontrolü | Kısmi (ertelenmiş) | Eylem dürüstlüğü ("önceden vardı" için öncesi kanıt şartı) + yanlış tıklama koruması eklendi; davete dokunulmadı | `test_yaver_autonomous_fixes_dec14.py` | Steam testi sahip isteğiyle ertelendi |
| 7 | KDE özelleştirme | Tamam | KWin `yaver-window-` kural öneki düzeltildi | `test_kwin_window_rules`, `test_focus_safety_and_kde_skills_dec10` | Yok |
| 8 | Yazılım kurulumu (GitHub) | Kısmi (GitHub tamam, DaVinci bekliyor) | Test artıkları (`nudoku`, `Pixelorama`) geri alınabilir biçimde Çöp'e temizlendi | `gio trash` + `kbuildsycoca6` | Sahip onayıyla DaVinci Resolve |
| 9 | Otomasyon | Kısmi (ses fiziksel) | `yaver-zamanlayici` ad alanı + `jarvis-scheduler` çakışma önleme | `systemctl --user` doğrulaması | Fiziksel hoparlörle sesli bildirim gözlemi |
| 10 | Muhafız (eski Guardian) | Tamam | `yaver-muhafiz.service` kuruldu ve `active (running)` (31 MiB) doğrulandı; `jarvis-guardian` durduruldu | `06-muhafiz-security.jpg`, `systemctl --user status yaver-muhafiz.service` | Polkit ayrıcalıklı yardımcı kurulumu (sahip parolası) |
| 11 | Sağlayıcı geçişleri | Kısmi | Temiz çocuk süreç kapatma (`lingering_children: 0`) doğrulandı | `results.json` | Gerçek kota yenilenmesinde otomatik geri dönüş gözlemi |
| 12 | Bileşen güncellemeleri | Tamam | Bağımsız `.venv` (58 paket) ve `tools/yaver-bilgisayar-denetimi` | `kur.sh --check` | Yok |
| 13 | Arayüz + Özel Yaver Enerji Küresi | Tamam (görsel onay bekliyor) | `YaverPage.qml` (1920×1080 + 860×720), `ModeSelector` ("Tam Yetki"/"Öneri"), 0 QML uyarısı, %0 boşta CPU | `01-overview-normal.jpg`, `02-yaver-orb-1920x1080.jpg`, `03-yaver-orb-speaking-1920x1080.jpg`, `04-yaver-orb-small-860x720.jpg`, `07-fresh-setup-wizard.jpg` | Sahibin görsel onayı |
| 14 | Sesli asistan ("Yaver uyan") | Kısmi (fiziksel mikrofon/hoparlör bekliyor) | `"Yaver uyan"` yerel Silero VAD + faster-whisper doğrulandı; telaffuz ("Yaver"/"Muhafız") düzeltildi | `test_strategic_improvements` Piper+Whisper testi geçti (sessiz bellek içi PCM) | Fiziksel mikrofon ve hoparlör ile canlı konuşma/kesme kabulü |
| 15 | Performans | Tamam | Başlangıç 401,96 MiB, Küre aktif 441,87 MiB (%22,36 CPU), gizliyken %0,0 CPU, 0 artık süreç | `.dev/2026-12-14-yaver-accept/results.json` | Yok |
| 16 | GitHub açık kaynak deposu | Tamam | `yafes1923/yaver-linux` (PUBLIC, GPL-3.0, 0 sır/kişisel veri, 754 dosya, normal push `7913e71`) | `gh repo view yafes1923/yaver-linux` | Yok |

## 3. Yaver Enerji Küresi Ekran Görüntüleri

- `.dev/2026-12-14-yaver-accept/01-overview-normal.jpg` — Genel Bakış (Yaver Linux sol menü, Tam Yetki/Öneri seçici)
- `.dev/2026-12-14-yaver-accept/02-yaver-orb-1920x1080.jpg` — Yaver Enerji Küresi (1920×1080, beklemede, gerçek saat ve hava durumu)
- `.dev/2026-12-14-yaver-accept/03-yaver-orb-speaking-1920x1080.jpg` — Yaver Enerji Küresi konuşurken (iki yanda canlı ışık dalgaları)
- `.dev/2026-12-14-yaver-accept/04-yaver-orb-small-860x720.jpg` — Yaver Enerji Küresi küçük pencere (860×720)
- `.dev/2026-12-14-yaver-accept/05-learning-center.jpg` — Öğrenme Merkezi (67 hazır beceri + 73 bölüm aktarılmış)
- `.dev/2026-12-14-yaver-accept/06-muhafiz-security.jpg` — Muhafız Güvenlik ekranı
- `.dev/2026-12-14-yaver-accept/07-fresh-setup-wizard.jpg` — Temiz profilde Türkçe Kurulum Sihirbazı

## 4. Kullanıcının Sabah Yapması Gerekenler ve NELER KALDI

1. **Bağımsız Claude kalite kontrolü:** `DEVIR_HAZIR.json` hazırlandı; Claude devralıp bağımsız denetim yapabilir.
2. **Yeni uygulama kimliği için tek seferlik KDE Portal ekran izni:** `yaver-linux` ilk ekran paylaşımında KDE "Uzaktan Denetim İstendi" penceresini bir kez onaylayın.
3. **Polkit yardımcıları (isteğe bağlı):** Yeni `/usr/lib/yaver-linux` Polkit yardımcıları istenirse kendi parolanızla kurabilirsiniz.
4. **Fiziksel ses kabulü:** Mikrofonla `"Yaver uyan"`, konuşma kesme ve hoparlör ses kalitesi testi.
5. **Görsel onay:** Yeni Yaver Enerji Küresi ekranı ve Türkçe arayüz görsellerini onaylayın.
6. **Ertelenmiş fiziksel/yetkili maddeler:** DaVinci Resolve kurulumu, modem arayüzü teşhisi, Steam (ertelenmiş), gerçek kota yenilenmesi gözlemi.
7. **Eski Jarvis'e geri dönüş (gerekirse):** `systemctl --user disable --now yaver-muhafiz.service && systemctl --user enable --now jarvis-guardian.service jarvis-scheduler.timer` — `~/Projects/jarvis-linux` ve yedeği `~/Yedekler/jarvis-linux/2026-12-13-pre-yaver-transition` tamamen korunmaktadır.
