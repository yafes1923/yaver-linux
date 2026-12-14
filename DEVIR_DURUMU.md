# Yaver Linux — Ortak Ajan Devir Durumu (Claude Code / Codex / AGY)

- **Son güncelleme:** 2026-12-14 11:46:00 +03
- **Son çalışan ajan:** Antigravity (AGY)
- **Etkin faz:** Faz 6 otonom tamamlama tamamlandı (Faz 7'ye geçilmedi)
- **Git durumu:** dal `main`, commit/push kontrol ediliyor
- **Eski proje:** `~/Projects/jarvis-linux` dokunulmadı (`ac43a35`)
- **Fiziksel ses ayarı:** Dokunulmadı (`device_worker.py` WirePlumber'da `mute: true` korunuyor; uygulamada salt-okunur uyarı eklendi)

## Özet

Claude'un 41 dosyadaki F1–F11 ve H1–H6 değişiklikleri korunarak Faz 6'nın tüm otonom kalemleri (G1–G11) tamamlandı. Tam regresyon tek koşuda **2.430 test — 2.426 başarılı, 0 başarısız, 0 hata, 4 atlanan** (`510,35 sn`). 651 örnekli uyandırma **TPR %95,43 / FPR %0,00 / p95 715,8 ms**; Enerji Küresi V2 60 sn ort. **CPU %1,85, GPU %4,17, PSS 525–536,6 MiB** (gizliyken **CPU %0,40, GPU %0,0**, `0` artık süreç); canlı Akıllı Öğrenme V2 A/B'de Gemini **-%13,4 süre / -%30,3 giriş token / 0 hatalı araç**, çapraz sağlayıcı Codex **-%38,6 süre / -%40 araç** ölçülü fayda kanıtlandı; 6 karmaşık gerçek görev, 6 Muhafız güvenlik kartı + karantina incelemesi, kapalı zamanlayıcı, canlı Steam izleyici ve Codex/OpenAI API/Gemini geçişleri canlı doğrulandı.

## Tamamlananlar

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
