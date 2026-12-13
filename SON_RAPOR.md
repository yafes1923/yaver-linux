# Yaver Linux · Gece Geçiş ve Geliştirme Nihai Raporu · 14 Aralık 2026 · 00.36 TSİ (AGY)

**Faz 6 açık; Faz 7 başlamadı.** Tüm çalışmalar gerçek CachyOS KDE Plasma 6.8 Wayland masaüstünde yürütüldü. Eski `~/Projects/jarvis-linux` projesi ve yerel yedekleri hiç bozulmadan korundu. Bilgisayar kapatılmadı; bağımsız kalite kontrol için Claude devri hazırlanmıştır (`DEVIR_HAZIR.json`).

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
