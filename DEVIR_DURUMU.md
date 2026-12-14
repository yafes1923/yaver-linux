# Yaver Linux — Ortak Ajan Devir Durumu (Claude Code / Codex / AGY)

- **Son güncelleme:** 2026-12-14 12:42:00 +03
- **Son çalışan ajan:** Antigravity (AGY)
- **Etkin faz:** Faz 6 son geliştirme ve kalite kontrolü (kullanıcı görsel onayı bekleniyor; Faz 7'ye geçilmedi)
- **Git durumu:** dal `main`, son kod commit `24a904b` GitHub'a (`origin/main`) gönderildi
- **Eski proje:** `~/Projects/jarvis-linux` dokunulmadı (`ac43a35`)
- **Fiziksel ses ayarı:** Dokunulmadı (`device_worker.py` WirePlumber'da `mute: true` korunuyor; uygulamada salt-okunur uyarı etkin)

## Özet

Enerji Küresi V3 (3B volümetrik `ridgedFbm` GPU plazma shader), 3B Holografik Yüz (1.009 parçacık + 1.711 takımyıldız çizgisi + gerçek TTS ağız hareketi GPU `QSGGeometryNode`), kalıcı görünüm seçici (`yaverViewMode`: `orb` | `face`) ve tıklama sonrası beklenmedik odak/uygulama sıçraması algılayıcısı (`portal_click` yan-etki koruması) tamamlandı ve GitHub'a (`24a904b`) gönderildi. Tam regresyon tek koşuda **2.436 test — 2.432 başarılı, 0 başarısız, 0 hata, 4 atlanan** (`535,32 sn`). Her iki görünümün 6 gerçek durumu, 1920x1080 tam ekran, küçük pencere ve referans karşılaştırmaları gerçek KDE Plasma Wayland uygulamasından alındı; görsel tasarım kullanıcı onayını bekler.

## Son Eklenenler (Commit `24a904b`)

- **Enerji Küresi V3 (`yaver_orb.frag` + `.qsb`):** Noktalı cam top kaldırıldı; 3 katmanlı organik plazma damarları, parlak dış enerji çeperi, dışarı taşan koronal plazma hareketleri ve gerçek ses genliğine bağlı iki yana yayılan enerji dalgaları eklendi. Canlı durağan CPU **%1,43–%1,73**, GPU **%4,67–%5,49**, PSS **524–549 MiB**.
- **Holografik Yüz (`holographic_face.py` + `HolographicFaceView.qml`):** Prosedürel 3B insan başı/boyun parçacık ve ağ yapısı, badem biçimli parlak enerji gözleri, yarı saydam karanlık iç yapı, doğal baş hareketleri ve gerçek TTS ses genliğine bağlı çene/dudak hareketleri. PySide6 `QSGGeometry.defaultAttributes_ColoredPoint2D()` erken GC (`sizeOfVertex == 5`) kaynaklı `SIGSEGV` kök nedeninden giderildi.
- **Ortak Görünüm Seçici (`preferences.py`, `controller.py`, `YaverPage.qml`):** Kalıcı `yaverViewMode` tercihi; sesli görüşmeyi kesmeden geçiş; 6 gerçek durum + saat/hava durumu/altyazı/tam ekran korundu.
- **İşlem Dürüstlüğü (`desktop_backend.py`):** `portal_click` içine tıklama sonrası beklenmedik odak/uygulama değişimi (`unexpected_focus_change`, `side_effect_app`, `side_effect_warning`) koruması eklendi.
- **Doğrulamalar:** Görünmeyen 16 zorlu negatifte uyandırma yanlış tetikleme **0/16 (%0,00 FPR)**; Öğrenme V2'de 74 deneyim, 19 etkin somut ders, 67 hazır beceri, 4 kişisel hafıza korundu; tam regresyon **2.436/2.436 (0 başarısız)**; gizlilik/lisans/sır taraması `0` bulgu.

## Önceki Faz 6 Tamamlananlar (Commit `68cd2d5`)

- **Tam Yetki V2 (G1–G4):** `codex_runtime` `NameError`, `cancel_turn(reason)`, iç içe `portal_session`, `files.rename`, GitHub tire/Türkçe `İ`, `app_install` `direct_polkit`, `browser.open_local_preview`, `portal_input` peek; canlı KDE kalıcı ekran paylaşımı yeniden başlatma sonrası onaysız doğrulandı.
- **Akıllı Öğrenme V2 (G5):** `recovered_success` somut yöntem damıtma, `files:mkdir_before_write`, 24 Türkçe etiket, ACP camelCase token telemetrisi; canlı A/B + yeniden başlatma + çapraz sağlayıcı (Gemini → Codex) doğrulandı; 67 hazır beceri ve 4 kişisel hafıza korundu.
- **6 Karmaşık Gerçek Görev:** Forum rehberi önizleme (yayın yok), PDF+sunum+seslendirilmiş altyazılı video+değişiklik+ZIP, GitHub `sharkdp/hyperfine` kur/çalıştır/kaldır, KDE özelleştirme+geri alma, sistem/ağ teşhisi, Yönlendir/Durdur/Devam et — 6/6 geçti (`0` gereksiz onay).
- **Sesli Kontrol & WirePlumber Uyarısı (G6–G7):** 651 örnek TPR `%95,43` / FPR `%0,00`; sanal PipeWire E2E (`0,34 ms` barge-in, `outputLevel=1.0`); salt-okunur `mixer_state.py` + `YaverPage`/`VoiceSettings` uyarısı.
- **Enerji Küresi V2 (G8):** Dikişsiz 3B GPU shader, kapsül ses dalgaları, sessiz kırmızı durum, `error` kurtarma, `levelsChanged` ayrımı (`CPU %1,85`, gizli `%0,40`).
- **Muhafız (G9):** 6 güvenlik kartı (`suspicious_apps` dahil) + karantina canlı YZ inceleme; kalıcılık + izin vermeme + yükselen tehdidi yeniden açma + yanlış uyarı giderimi.
- **Otomasyon, Steam, Sağlayıcılar (G10–G11):** Kapalı zamanlayıcı varsayılan profil düzeltmesi ve canlı tick; Steam canlı API/CDN kapak/DLC/koruma/mükerrer bildirim engeli; Codex kota kurtarma kilitlenmesi düzeltmesi + Codex/OpenAI API (bütçe içi)/Gemini canlı geçişleri.
- **Güvenlik Taraması & Tam Regresyon:** 778 dosya `0` bulgu; `2.430` test `0` başarısız / `0` hata / `4` atlanan.

## Kısmi / Doğrulanamayanlar

- Doğal kota tükenmesi sonrası tercih edilen sağlayıcıya otomatik dönüş (canlı pencerede doğal kota yenilenmesi yaşanmadı — **doğrulanmadı**; kilitlenme kök nedeni düzeltilip birim testiyle doğrulandı).

## Kullanıcı / Fiziksel Katılım Gerektirenler

- KDE Ses Karıştırıcısı'nda `device_worker.py` akışının sesini açmak ve fiziksel mikrofon/hoparlör kabulü.
- Fiziksel parola gerektiren DaVinci Resolve kurulumu, modem arayüzü teşhisi ve isteğe bağlı Polkit yardımcıları.
- Enerji Küresi V2 görsel onayı.

## Kanıt Yolları

- `.dev/2026-12-14-agy-phase6/` (`final-regression-green.log`, `learning_ab_v2_results.json`, `complex_and_guardian_live.json`, `guardian_and_providers_tail.json`, `wake-after-v2.json`, `virtual_voice_e2e.json`, `steam-live.json`, `orb_v2_perf.json`, `orb_v2_hidden_perf.json`, `01`–`08` canlı ekran görüntüleri)
- `SON_RAPOR.md`, `PROGRESS.md`, `DEVIR_HAZIR.json`, `CLAUDE_KALITE_RAPORU.md`
