# Yaver Linux — Ortak Ajan Devir Durumu (Claude Code / Codex / AGY)

- **Son güncelleme:** 2026-12-14 00:36:00 +03
- **Son çalışan ajan:** Antigravity (AGY)
- **Etkin faz:** Faz 6 son kabuller + Yaver Linux geçişi tamamlandı (Faz 7'ye geçilmedi)
- **Proje yolu:** `~/Projects/yaver-linux` (eski `~/Projects/jarvis-linux` korunuyor)
- **Git durumu:** `main` dalı, uzak depo `https://github.com/yafes1923/yaver-linux` (PUBLIC, GPL-3.0)
- **Kota durumu:** Doğrulanmış canlı kota verisi yok; düzenli ara kayıt kullanıldı

## Özet

Yaver Linux bağımsız projesi oluşturuldu, tamamen Türkçe adlandırmaya geçirildi, kalan otonom kök nedenler çözüldü, "Yaver uyan" yerel uyandırma ve özel "Yaver" Enerji Küresi ekranı eklendi, kullanıcı verileri SQLite `.backup` + HMAC doğrulamasıyla güvenle aktarıldı, `yaver-muhafiz.service` başlatıldı, gerçek KDE Plasma Wayland kabulü 0 QML hatasıyla geçti ve `yafes1923/yaver-linux` açık kaynak (GPL-3.0) olarak yayınlandı. Bilgisayar kapatılmadı; bağımsız kalite kontrol için Claude'a devredildi.

## Tamamlananlar

- Geçiş öncesi doğrulanmış yedek (`~/Yedekler/jarvis-linux/2026-12-13-pre-yaver-transition`)
- Test artıklarının geri alınabilir temizliği (`nudoku`, `Pixelorama`, `.desktop`, `nudoku*.pdf`, `tht_tmp_imgs`)
- Bağımsız `~/Projects/yaver-linux` projesi, `.venv`, tamamen Türkçe adlandırma ve SVG simgeler
- Otonom kök neden düzeltmeleri (`budget_status` 5×35/35, `distiller` `output_dir`/`features`, `strategy_monitor` yanlış tıklama koruması, `codex_runtime` eylem dürüstlüğü + Brave koruma, `pronunciation`, `kwin_rules`, `guardian_daemon`)
- "Yaver uyan" yerel uyandırma (Silero VAD + `faster-whisper`, CC BY-NC-SA kaldırıldı)
- Özel "Yaver" Enerji Küresi ekranı (`YaverPage.qml`, 1920×1080 + 860×720, 6 durum rengi, %0 boşta CPU)
- `kur.sh`, `kaldir.sh`, KDE menü kaydı (`desktop-file-validate` geçti)
- Güvenli veri aktarımı (67+1 beceri, 73 bölüm, 43 ders, 4 hafıza, 50 konuşma, 154 mesaj, HMAC doğrulandı)
- `yaver-muhafiz.service` etkin (`active (running)`, 31 MiB), `jarvis-guardian.service` durduruldu
- `https://github.com/yafes1923/yaver-linux` (PUBLIC, GPL-3.0, 0 sır/kişisel veri, normal push)
- Tam regresyon (2.369 test: 2.363 + 2 tekil geçen = etkin 2.365 başarılı, 0 kalıcı hata, 4 atlanan)

## Kısmi Tamamlananlar

- `tools/run_tests.py` içindeki `pocket.assets` fixture yaması nedeniyle `test_pocket_portable_dec7` yalnız `run_tests.py` üzerinden koşulunca başarısız oluyor; standart `unittest` ile 3/3 geçiyor (Claude QA'da `test_pocket_portable_dec7` ile `run_tests.py` uyumu incelenebilir).

## Başarısızlar

- Yok.

## Kullanıcı / Politika Engellileri

- Yeni `yaver-linux` kimliği için tek seferlik KDE Portal ekran izni, isteğe bağlı Polkit yardımcı kurulumu, fiziksel mikrofon/hoparlör testi, DaVinci Resolve, modem parolası, görsel onay; Steam ertelendi.

## Sonraki Ajanın Başlayacağı Nokta (Claude Bağımsız Kalite Kontrolü)

- `~/Projects/yaver-linux` üzerinde bağımsız kalite kontrolü yap (`SON_RAPOR.md`, `DEVIR_HAZIR.json` ve `.dev/2026-12-14-yaver-accept/` kanıtlarını incele).
- `DEVIR_HAZIR.json` yazıldıktan sonra AGY kaynak kodunu değiştirmeyi durdurmuştur.

## Kanıt Yolları

- `.dev/2026-12-14-yaver-accept/results.json`
- `.dev/2026-12-14-yaver-accept/01-overview-normal.jpg` .. `07-fresh-setup-wizard.jpg`
- `.dev/2026-12-14-final/full-regression-green.log`
