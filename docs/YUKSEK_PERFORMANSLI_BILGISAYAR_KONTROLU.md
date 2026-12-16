# Yaver Linux — Yüksek Performanslı Computer Use & Gerçek Zamanlı Sesli Kontrol

**Tarih:** 16 Aralık 2026  
**Ortam:** CachyOS Linux · KDE Plasma 6.8.4 (Wayland) · 16 GiB RAM (15,22 GiB kullanılabilir) · 12 iş parçacığı · PipeWire + XDG Desktop Portal (ScreenCast & RemoteDesktop)  
**Kapsam:** Faz 6 kapsamında bilgisayar kontrol hızı, tepki süresi, işlem verimliliği ve gerçek zamanlı sesli kontrol optimizasyonu. Yeni faz başlatılmadı; yeni menü veya arayüz tasarımı eklenmedi; mevcut güvenlik sınırları korundu.

---

## 1. Araştırma ve Birincil Kaynak Doğrulaması

### 1.1 OpenAI Skydive (Resmî Teknik Özet)
- **Yayın:** 14 Aralık 2026 (OpenAI resmî duyurusu; macOS ChatGPT masaüstü uygulaması, ChatGPT Pro [AEA/Birleşik Krallık/İsviçre dışı] ve Business Premium).
- **Mimari fark:** Geleneksel *ekran görüntüsü → model bekleme → tek tıklama → tekrar ekran görüntüsü* döngüsü yerine, canlı video akışı (macOS `ScreenCaptureKit`) + doğrudan ses akışı + GPT-6 ailesiyle eşzamanlı çoklu eylem yürütümü ve gerçek zamanlı kesme/devralma (fare hareketi / çift `Esc`).
- **Yaver için sınır:** Skydive yalnızca macOS ChatGPT masaüstü uygulamasındadır; Linux/Wayland desteği ve mevcut Codex CLI / Antigravity ACP abonelik protokollerinde doğrudan Skydive canlı video/ses API uç noktası yoktur. Desteklenmeyen abonelik veya ücretli API yetenekleri varsayılma­mıştır.

### 1.2 Açık Kaynak Alternatiflerin Doğrulanması (GitHub Birincil Kaynak Denetimi)

| Proje | Doğrulanan Depo | Dil / Lisans | Yıldız (16 Ara 2026) | Gerçek Linux / KDE Wayland Uyumluluğu (Kaynak Kodu Kanıtı) | Yaver ile Karşılaştırma |
|---|---|---|---|---|---|
| **DeskDive** | `lymvista/DeskDive` | Rust · `Apache-2.0` | 353 | `src/desktop/wayland.rs`: Yalnızca **salt-okunur ekran yakalama** (`org.kde.KWin.ScreenShot2` / `Spectacle` / `grim`); Wayland'da genel fare/klavye girdisi **yok** (*"No global input capabilities are assumed in a Wayland session"*). | Yaver'in birleşik XDG RemoteDesktop+ScreenCast + PipeWire + AT-SPI + KWin yığını KDE Wayland girdisinde zaten çok daha ileri; harici Rust aracına geçiş gerekmiyor. |
| **LocalDive** | `EschatiaLabs/localdive` | Python · `Apache-2.0` | 262 | `src/localdive/perception/screen.py` (`mss` / X11) ve `src/localdive/actions/input.py` (`pynput` / X11). Saf Wayland'da `mss` ve `pynput` global ekran/girdi izolasyonuna takılır; yerel VLM+STT+TTS için Ollama ve ağır modeller gerektirir. | 16 GB RAM sınırı ve saf KDE Wayland güvenliği açısından uygun değil; ağır yerel model eklenmedi. |
| **OpenSky** | `saadkamal/opensky` (ana, JS/Electron, `MIT`, 1.729★); `Abhishek764/opensky` (Python, `MIT`, 35★) | JS / Python · `MIT` | 1.729 | `docs/linux.md` & `app/wayland.js`: Linux'ta **X11 (`xdotool`)**, **Hyprland (`wlrctl`/`grim`/`wtype`)**, **GNOME Wayland Portal** ve deneysel niri/Sway destekli; **KDE Plasma Wayland** birincil hedef değil ve Electron yükü getirir. | Yaver halihazırda native PySide6/Qt + KDE Portal + `computer-use-linux` v0.7.68 kullanıyor; Electron veya `wlrctl` eklemek gereksiz ve KDE uyumsuz. |
| **OpenDive** | `BOT-HARI-01/opendive` (TS/Electron, `MIT`, 23★); `zicojiao/opendive` (Swift/macOS, `MIT`, 122★); `sourabhsinha396/opendive` (Rust/Win+macOS, `GPL-3.0`, 18★) | TS / Swift / Rust · `MIT`/`GPL-3.0` | 18–122 | `BOT-HARI-01/opendive`: `src/platform/portal.ts` + GStreamer `pipewiresrc` + AT-SPI (Ubuntu 24.04 GNOME 46 doğrulamalı, KDE değil). `zicojiao` yalnız macOS; `sourabhsinha396` `xcap` + Win/macOS odaklı. | `BOT-HARI-01/opendive`'ın birleşik Portal + PipeWire + AT-SPI yaklaşımı Yaver'in mevcut mimarisiyle örtüşür; Yaver bunu KDE Plasma 6.8 Wayland üzerinde yerel ve Electron'suz uygular. |

**Sonuç:** Yeni ağır çerçeve, Electron veya büyük yerel VLM eklemek yerine, Yaver'in mevcut KDE Wayland-yerel altyapısındaki somut darboğazların doğrudan giderilmesi en yüksek hız, güvenlik ve 16 GB RAM verimliliğini sağlar.

---

## 2. 28 Dakikalık (304 Olaylık) Btrfs/Snapper Forum Görevi Kök Neden Analizi

`.runtime/events.sqlite3` (`id 44759..45062`, `scope-611d480931`, 15 Aralık 2026 20:50:57–21:22:18 UTC) ve `.runtime/agent/authorization.sqlite3` (152 araç çağrısı) üzerinden adli ölçüm:

| Bileşen | Çağrı / Adım | Gerçek Süre | Toplam Pay | Kök Neden |
|---|---:|---:|---:|---|
| **Model seri gidiş-geliş beklemesi** | 140 seri tur (152 çağrı, ort. 1,09 çağrı/tur) | ~1.480 sn | ~%79,9 | `desktop.run_batch` çekirdek araç listesinde (`CORE_TOP_LEVEL_CAPABILITIES`) yoktu; her tıklama/tuş/kaydırma ayrı model turuna gitti. |
| **Görsel yakalama + vizyon beklemesi** | 28× `capture_screen` + 2× `inspect_region` | 455,0 sn | %24,6 | Değişmeyen kareler tekrar gönderildi; 28 ekran görüntüsü bağlamı şişirip geç turları 6 sn → 38 sn'ye yavaşlattı. |
| **Seri görsel üretimi** | `media.generate_image` (3 görsel seri) | 291,0 sn | %15,7 | Görseller paralel değil sırayla üretildi. |
| **Kaydırma + model bekleme** | 10× `desktop.scroll` (8,38 sn icra / 239 sn duvar) | 239,0 sn | %12,9 | 5× art arda tekil `scroll → scroll` turu + 220 ms sabit bekleme + 2 FPS PipeWire akışı. |
| **Fiziksel girdi gerçek icra süresi** | 104 fiziksel/aktarım çağrısı | **65,24 sn** | **%3,5** | `desktop.click` ×49 ort. **601 ms** (6× mükerrer `focused_window` IPC + 150 ms sabit `sleep`), `press_key` ×27 ort. **401 ms**, `type_text` ×10 ort. **749 ms**, `scroll` ×10 ort. **838 ms**. |
| **Toplam** | **304 olay / 152 çağrı / 140 tur** | **1.853 sn (~28–30,9 dk)** | **%100** | Sürenin %96,5'i seri model beklemeleri, yinelenen ekran görüntüleri, seri görsel üretimi ve sabit uyumalardan kaynaklandı. |

---

## 3. Uygulanan Yüksek Performanslı Motor ve Gerçek Zamanlı Ses İyileştirmeleri

1. **Düşük Gecikmeli PipeWire Akışı (`actions/portal.py`):** Aktif akış hızı `2 FPS → 10 FPS`, `max-buffers=2`, `queue max-size-buffers=2 leaky=downstream`; statik ekranda ve boşta (`idle_pause_s=10s`) sıfır yeniden kodlama ve sıfır boşta CPU.
2. **Değişen Bölge Algılama, Dinamik Bekleme ve Akıllı Tekilleştirme (`desktop_backend.py`, `strategy_monitor.py`):**
   - Yeni `desktop.wait_for_change` aracı sabit `sleep` yerine PipeWire kare farkını 35 ms aralıkla izleyip ekran değişip oturduğu anda döner ve küçük değişikliklerde (`<= %35` alan) yalnızca değişen bölge kırpımını iletir.
   - `capture_authorized_screen` artık `changed_region` ve isteğe bağlı `changed_only=True` destekler.
   - `TurnStrategyMonitor.should_deduplicate_frame` algısal olarak değişmeyen (`frame_changed_vs_previous=False`) karelerin tekrar yüklenmesini engeller; sıkıştırma eşiği düşürüldü (`18/8 → 14/5`).
3. **Doğrulanabilir Toplu Yürütme ve Çekirdek Araç Erişimi (`desktop_backend.py`, `codex_runtime.py`, `yaver_core_mcp.py`, `policy.py`):**
   - `desktop.run_batch` (16 adıma kadar, tek atomik `DesktopInputLease`, `wait_for_change`, `perform_action`, `set_value`, `hover`, `pages` kaydırma ve düzeltilmiş `image_data_url` çıktısı), `desktop.wait_for_change`, `desktop.close_app`, `desktop.get_tree_page`, `desktop.perform_action`, `desktop.set_value`, `kde.inspect_desktop`, `media.generate_images_batch`, `browser.open_local_preview` ve `browser.verify_preview_images` doğrudan `CORE_TOP_LEVEL_CAPABILITIES` içine alındı.
4. **Tekil Girdi Sahipliği ve Sabit Bekleme/IPC Temizliği (`computer_use.py`, `portal_input.py`, `desktop_backend.py`, `desktop_control.py`, `actions/desktop.py`):**
   - `DesktopInputLease` hem süreç içi (`threading.Lock`) hem süreçler arası (`fcntl.flock`) tekil fare/klavye sahipliğini garanti eder; salt-okunur gözlem engellenmez.
   - `portal_click` içindeki mükerrer KWin `focused_window` çağrıları ve aşırı uyku süreleri azaltıldı (güvenlik/odak/sınır doğrulaması korunarak).
   - `desktop_control.py` içinde `KdeWindowBridge._ensure_model()`'in arka plan MCP iş parçacığından KDE Wayland GUI iş parçacığını 81,6 sn kilitleyen kök nedeni giderildi (`_bridge_ready()` + GUI iş parçacığı D-Bus quit) ve `DesktopRegistry.discover()` dizin `mtime` doğrulamalı RAM önbelleğine alındı (`81,6 sn → 0,41 sn`).
5. **Paralel Görsel Üretimi ve Güvenli Yerel Önizleme (`media_generation.py`, `browser.py`, `continuation.py`):**
   - Yeni `media.generate_images_batch` aracı 2–4 özgün görseli `ThreadPoolExecutor(max_workers=3)` ile paralel üretir, RapidOCR + kenar taşması QA uygular.
   - `browser.open_local_preview` artık `file://` erişimini açmadan yalnızca çalışma alanındaki doğrulanmış göreli yerel görselleri güvenli `data:` URL'si olarak gömer (symlink/gizli klasör/`..` geçişi kesin reddedilir).
6. **Yerel Modelsiz Hızlı Yollar (`agent/local_fast_path.py`, `controller.py`):**
   - Salt-okunur pencere listesi, aktif pencere, salt-okunur KDE masaüstü incelemesi (Öneri & Tam Yetki) ile Tam Yetki'de tekil uygulama açma/odaklama/kapatma ve etkin ekran paylaşımında hızlı kaydırma 0 LLM çağrısıyla ~60–350 ms'de yürütülür.
7. **Gerçek Zamanlı Sesli Kontrol (`audio/conversation.py`, `controller.py`):**
   - Konuşma başlangıcında salt-okunur güvenli ön hazırlık (`speechPreWarmRequested` → `_on_voice_speculative_prewarm`: `0,63 ms`; işlem başlatmaz, model çağırmaz, boşta ekran analizi yapmaz).
   - Anlık gecikmesiz `"yaver durdur"` / `"dur"` (`4,0 ms`) ve `"yönlendir: ..."` desteği.
   - Düşük güvenli veya yarım kalmış ses transkriptlerinde geri dönüşü olmayan/yıkıcı komutları sıfır yan etkiyle engelleyen `_is_unsafe_uncertain_voice_command` güvenlik kapısı.

---

## 4. Gerçek KDE Plasma 6.8 Wayland Öncesi / Sonrası Karşılaştırması

Tüm testler gerçek KDE Plasma 6.8.4 Wayland oturumunda, gerçek görünür Yaver QML penceresi üzerinden, kişisel veriye dokunmayan ayrı geçici profillerde yürütüldü (yayınlama yok).

| # | Senaryo | Önce | Sonra | İyileşme | Ekran Görüntüsü | Araç Çağrısı | Doğruluk |
|---|---|---:|---:|---:|---:|---:|---|
| 1 | Uygulama aç/doğrula/kapat (`KCalc`) | 90,01 sn *(zaman aşımı)* | **13,71 sn** *(ilk araç 2,90 sn)* | **-%84,8** (başarısız→başarılı) | 0 → 0 | 2 → 4 | Tamam (PID + pencere listesi) |
| 2 | Tarayıcı araştırma & çok adımlı (Playwright) | 35,12 sn *(ilk araç 23,76 sn)* | **12,36 sn** *(ilk araç 3,49 sn)* | **-%64,8** (2,84×) | 0 → 0 | 2 → 2 | Tamam (2 sayfa başlık+link) |
| 3 | KDE masaüstü yönetimi (salt-okunur inceleme) | 25,79 sn *(CPU 6,27 sn)* | **0,312 sn** *(CPU 0,15 sn)* | **-%98,8** (82,7×, 0 LLM) | 0 → 0 | 2 → 0 LLM | Tamam (Plasma 6.8.4, tema, panel, pencereler) |
| 4 | THT + Techolay Btrfs/Snapper rehberi (3 özgün Türkçe görsel + gerçek önizleme, yayın yok) | 1.853 sn *(~28–30,9 dk, 304 olay)* | **338,58 sn (5,64 dk)** *(ilk araç 5,79 sn)* | **-%81,7** (5,47×) | **28 → 0** (-%100) | **152 → 10** (-%93,4) | Tamam (7,4 KB BBCode + 5,9 KB HTML + 3/3 görsel Playwright doğrulamalı) |
| 5 | Sesli komutla bilgisayar kontrolü | Pencere listesi 5,36 sn; `KCalc aç` 20,03 sn; düşük güven engeli **başarısız** | Ön hazırlık **0,63 ms**; `"yaver durdur"` **4,0 ms**; pencere listesi **0,060 sn**; `KCalc aç` **0,345 sn**; `KCalc kapat` **0,301 sn**; düşük güven engeli **geçti** | **18,4×–89,3×** | 0 → 0 | 0 LLM (hızlı yol) | Tamam (fiziksel mikrofon/hoparlör hariç) |

*Not: Fiziksel mikrofon/hoparlör ile canlı konuşma kalitesi ve KDE "Uzaktan Denetim İstendi" penceresine fiziksel kullanıcı tıklaması ajan tarafından yapılamayacağından elle doğrulama kapsamındadır.*
