# Yaver Linux — Teknik Geçiş Araştırması ve Plan

**Durum:** Uygulandı (14 Aralık 2026, AGY). Bağımsız `~/Projects/yaver-linux` projesi ve açık kaynak `yafes1923/yaver-linux` (GPL-3.0) deposu oluşturuldu; kullanıcı verileri güvenle kopyalanıp doğrulandı; eski `~/Projects/jarvis-linux` geri dönüş için korundu. Ayrıntılar: `SON_RAPOR.md` ve `DEVIR_DURUMU.md`.
**Tarih:** 13 Aralık 2026.
**Kaynak:** `local/phase6-handoff-20261213` dalındaki çalışma ağacının taraması (src, tools, packaging, kullanıcı birimleri, istemci kayıtları).

**Kesin kararlar (sahip):**
- Ad: **Yaver Linux**.
- Uyandırma komutu: **"Yaver uyan"**.
- Görünen bütün adlar, menüler, bildirimler ve mesajlar Türkçe olacak.
- Marka ve lisans uygunluğu araştırması sahip tarafından yapıldı; burada tekrarlanmadı.
- Kapsam dışı (ayrı görev): animasyonlu Yaver küresi ve özel sesli asistan arayüzü.

---

## 1. Önerilen yöntem (özet)

**Yöntem 3 öneriliyor: Yeni bağımsız depo, temiz Git geçmişi.** Eski Jarvis Linux projesi, deposu, `.runtime` verisi ve servisleri olduğu gibi kalır. Yaver Linux ayrı bir klasörde, ayrı kimliklerle kurulur. Veriler, sahibin onayıyla ve **kopyalanarak** aktarılır; taşınmaz.

Bu öneri, sahibin önceliğiyle (eski projeyi koruyup bağımsız proje oluşturmak) kaynak kod incelemesinde çıkan teknik gerekçelerle aynı yöne işaret ediyor:

1. **Yerel geçmiş özel iz taşıyor.** Yerel geçmişte (17 commit) kişisel iz bırakan kanıt ve devir kayıtları var. Önceki talimat da açık: "Özgün özel geçmişi GitHub'a taşıma." Yöntem 2 bu geçmişi taşır, Yöntem 1 ise uzak depodaki mevcut geçmişi aynen sürdürür.
2. **Yollar ve kimlikler sabit kodlanmış.** Birçok kimlik çalışma klasörüne ve `jarvis-linux` kimliğine bağlı:
   - Codex, Claude ve AGY MCP kayıtları `~/Projects/jarvis-linux/tools/jarvis-computer-use` yolunu gösteriyor.
   - systemd birimleri `.../jarvis-linux/jarvis` yolunu çalıştırıyor.
   - KDE Portal izinleri `jarvis-linux` uygulama kimliğine bağlı.

   Yerinde yeniden adlandırma (Yöntem 1) bu bağların hepsini aynı anda kırar. Eski sürüme geri dönmek de zorlaşır.
3. **Geri dönüş en basit bu yöntemde.** İki uygulama ayrı kimlik, klasör ve birimlerle yan yana durabilir. Yaver'de sorun çıkarsa Jarvis hiç değişmeden çalışmaya devam eder.

### Üç yöntemin karşılaştırması

| Ölçüt | 1. Depoyu yeniden adlandırma | 2. Yeni depo + geçmiş aktarımı | 3. Yeni depo + temiz geçmiş (**öneri**) |
|---|---|---|---|
| Eski Jarvis korunur mu | Hayır, aynı depo dönüşür | Evet | **Evet** |
| Özel geçmiş GitHub'a gider mi | Uzak geçmiş aynen kalır | **Evet (kabul edilemez)** | **Hayır** |
| GitHub yönlendirmesi | Var; eski bağlantılar çalışır | Yok | Yok (gerekmez) |
| Yerel yol ve kimlik kırılması | Yüksek: tek seferde her şey değişir | Düşük (ayrı klasör) | **Düşük (ayrı klasör)** |
| Geri dönüş | Zor (isim ve kimlik geri alma) | Kolay | **Kolay** |
| Kaybedilen | — | — | Commit tarihçesi (yerel yedekte ve eski depoda kalır) |
| Risk | Orta–yüksek | Gizlilik riski | **Düşük** |

Temiz geçmişin ilk commit'i, `release/phase6-clean` dalındaki temizlenmiş içerikten üretilir:
- `.dev/`, `.runtime/`, kişisel raporlar ve `/home/<kullanıcı>` yolları hariç tutulur.
- Gönderimden önce sır, e-posta ve yol taraması yeniden yapılır.
- Force push, tag ve release yapılmaz.

> **Not — git izni:** Commit ve push, `.claude/settings.local.json` içindeki `Bash(git commit:*)` ve `Bash(git push:*)` yasak kurallarıyla şu an engelli. Yeni depoya ilk gönderim de aynı izni gerektirir. Kural dolanılmayacak; sahibin bu izni düzenlemesi beklenir.

---

## 2. İsim bağımlılıkları envanteri

Kod taraması: `src/` altında 1.874 satırda "jarvis" geçiyor (187 Python, 18 QML, 1 desktop dosyası).

**Sütun anlamları:**
- **Değişmeli mi:**
  - **E** = evet, değişmeli.
  - **H** = hayır; harici veya teknik zorunluluk olduğu için kalır.
  - **İç** = kullanıcıya görünmez; değiştirmek isteğe bağlıdır, uyumluluk için eski adın okunması sürdürülür.
- **Yeniden izin/oturum:** Değişiklikten sonra sahibin onayı veya yeniden giriş gerekip gerekmediği.

| Alan | Şu an | Yaver önerisi | Değişmeli mi | Yeniden izin/oturum |
|---|---|---|---|---|
| Python paketi / import | `jarvis_linux` (`src/jarvis_linux`) | `yaver_linux` | E (yeni depoda bir kez, otomatik yeniden adlandırma + test) | — |
| Dağıtım adı / komut | `jarvis-linux`, `jarvis` betiği, `[project.scripts] jarvis` | `yaver-linux`, `yaver` | E | — |
| Ortam değişkenleri | 24 adet `JARVIS_*` (ör. `JARVIS_VENV`, `JARVIS_TOOL_TRACE`) | `YAVER_*`; geçiş döneminde `JARVIS_*` okunur | İç | — |
| Qt uygulama adı / masaüstü kimliği | `setApplicationName("Jarvis Linux")`, `setDesktopFileName("jarvis-linux")`, `APP_ID='jarvis-linux'` | `Yaver Linux`, `yaver-linux` | E | **Evet: KDE Portal ekran ve uzaktan denetim izni** (aşağıda) |
| QML bileşenleri | Görünür metinde "Jarvis" ×19, "Jarvis paneli" | "Yaver", "Yaver paneli" | E | — |
| KDE menü kaydı | `packaging/jarvis-linux.desktop`, `Icon=jarvis-linux`, `StartupWMClass=jarvis-linux` | `yaver-linux.desktop`, simge `yaver-linux`, `Keywords=asistan;yaver;linux;kde;` | E | — |
| Kurulan sürüm başlatıcıları | `jarvis-release-<repo>.desktop`, `X-Jarvis-Release`, `~/.local/opt/jarvis-releases` | `yaver-release-…`, `X-Yaver-Release`, `~/.local/opt/yaver-releases`; eski kayıtlar okunur | E (eski kayıtlar korunur) | — |
| MCP sunucuları | `jarvis-core-mcp` (dinamik loopback port), `jarvis-computer-use` (stdio, `tools/jarvis-computer-use`) | `yaver-cekirdek-mcp`, `yaver-bilgisayar-denetimi` | E | Claude, Codex ve AGY kayıtları yeni yola eklenir (eski kayıtlar silinmez) |
| MCP araç kimlikleri | `jarvis_call_deferred_tool`, `jarvis_discover_tools` | `yaver_call_deferred_tool`, `yaver_discover_tools` | E (model istem metniyle birlikte) | — |
| ACP / sağlayıcı bağlantıları | AGY/Gemini ACP, Codex app-server, OpenAI API | Değişmez (`agy`, `codex` adları harici) | H | **Hayır:** `~/.codex` ve `~/.gemini` girişleri istemciye aittir, korunur |
| systemd kullanıcı birimleri | `jarvis-guardian.service`, `jarvis-scheduler.service/.timer`, `jarvis-component-discovery.enabled` | `yaver-muhafiz.service`, `yaver-zamanlayici.service/.timer` | E | — (ama aynı anda tek Muhafız, §5) |
| Polkit eylemleri | `org.jarvislinux.admin`, `.guardian`, `.packages` | `org.yaverlinux.yonetim`, `.muhafiz`, `.paketler` | E | **Evet: kurulum sahibin Polkit parolasıyla** |
| Ayrıcalıklı yardımcılar | `/usr/lib/jarvis-linux/{admin-helper,management-helper,guardian-helper,guardian-access-monitor}`, imzalı yardımcı depo | `/usr/lib/yaver-linux/...` | E | **Evet: sahip yetkisiyle kurulum** |
| D-Bus adı | `org.jarvis.PortalNumbers` | `org.yaverlinux.PortalNumbers` | E | — |
| XDG Portal izinleri | `~/.local/share/flatpak/db/{screencast,remote-desktop}` içinde `jarvis-linux` kaydı; geri yükleme anahtarı `.runtime/screen-portal/remote-desktop.json` | Yeni uygulama kimliğiyle yeni kayıt | **Aktarılamaz** | **Evet: ilk açılışta KDE "Uzaktan Denetim İstendi" onayı bir kez** |
| KWallet / Secret Service | `credentials.py`: `application=jarvis-linux`, etiket `Jarvis Linux <hizmet>` | `application=yaver-linux`; ilk açılışta eski nitelikten **okuma**, sahip onayıyla yeni nitelikle kaydetme | E | KWallet kilitliyse kilit açma (sahip); API anahtarı yeniden **girilmez** |
| KWin pencere kuralları | `~/.config/kwinrulesrc` içinde `jarvis` geçen kural | Kural `yaver-linux` sınıfıyla kopyalanır | E | — |
| SQLite / öğrenme | `.runtime/learning/learning.sqlite3` + `.hmac_key`, `events`, `tasks`, `operational-memory.db`, `task-context.db`, `kde-undo.db` | Aynı şema; yeni profil klasörüne kopya | Veri adı H | — (HMAC anahtarı veritabanıyla **birlikte** kopyalanmalı, yoksa imzalı ders ve beceriler reddedilir) |
| Kişisel hafıza | `~/.local/share/jarvis-linux/memory.sqlite3` | `~/.local/share/yaver-linux/memory.sqlite3` | E (yol) | — |
| Ayarlar | `.runtime/preferences.json` (sağlayıcı, model, mod, ses modeli yolları) | Kopya; mutlak yollar yeni köke çevrilir | E (yol) | — |
| Otomasyonlar / bildirimler | `tasks.sqlite3` (otomasyon), `notify-send 'Jarvis Hatırlatıcı'`, `app_name="Jarvis Linux"` | "Yaver Hatırlatıcı", `Yaver Linux` | E | — |
| Bileşen güncelleme | `component-updates.json`, `managed-components`, `JARVIS_HELPER_REPO` | Kopya + `YAVER_*` | İç | — |
| Uyandırma modeli | `hey_jarvis_v0.1.onnx` (openWakeWord, **CC BY-NC-SA 4.0**), `hotwords='Jarvis'`, `_WAKE_PHRASE_PATTERNS` | "Yaver uyan" (§6) | E | Mikrofonla yeni deneme (sahip) |
| Telaffuz sözlüğü | `audio/pronunciation.py` içinde "Jarvis" | "Yaver" | E | — |
| Güvenlik Anayasası | `JARVIS_SAFETY_CONST` ve anayasa metninde ad | Ad değişir, kurallar **aynen** korunur | E (yalnız ad) | — |
| Claude / Codex / AGY yapılandırmaları | `~/.claude.json` (`jarvis-computer-use`), `~/.codex/config.toml` (`projects."~/Projects/jarvis-linux"`, MCP komutu), `~/.gemini/config/mcp_config.json` | Yeni kayıtlar **eklenir**; eski kayıtlar Jarvis için kalır | E (ekleme) | Claude Code'da kalıcı RemoteDesktop izni istemci başına ayrıdır → yeni kayıt için ayrı onay |
| Proje belgeleri | `AGENTS.md`, `CLAUDE.md`, raporlar | Yeni depoda yalnız güncel belgeler (Türkçe); eski raporlar taşınmaz | E | — |

**Harici ve teknik adlar korunur.** Bunlar değiştirilmez:
- `org.freedesktop.portal.*`, `xdg-desktop-portal-kde`, AT-SPI, KWin, PipeWire, Polkit API adları;
- Codex, Gemini/AGY, Claude, OpenAI, Piper, faster-whisper, openWakeWord, YARA-X, Playwright, Bubblewrap;
- Python ve PyPI bağımlılık adları; `computer-use` ikilisi (v0.7.67, SHA-256 denetimiyle).

---

## 3. Görünen İngilizce bileşen adları ve Türkçe karşılıkları

| Şu an (görünen) | Geçtiği yer | Öneri | Not |
|---|---|---|---|
| **Guardian** | Python mesajlarında 86, QML'de 6 | **Muhafız** | Uygun: tek kelime, "koruyan, bekleyen" anlamı açık, Türkçe ses sentezinde doğru okunuyor. Alternatif "Bekçi" daha gündelik ama "Muhafız" güvenlik bağlamına daha uygun. Birim: `yaver-muhafiz`. "Guardian tarama motoru (YARA-X)" → "Muhafız tarama motoru (YARA-X)". |
| **Root** modu | QML'de 4, Python'da 6 | **Tam Yetki** | Mod seçicide "Tam Yetki"; teknik belgede "(root)" parantezde kalabilir. |
| **Advice** modu | Python'da 3 | **Yalnız Öneri** | Mevcut "Sadece Öneri (Advice)" metni sadeleşir. |
| **Jarvis paneli** | Üst çubuk | **Yaver paneli** | — |
| **Portal** | QML'de 2 ("Portal izni") | **Ekran izni** / **KDE ekran izni** | Teknik ad belgede kalır. |
| **Pocket** (TTS) | QML'de 1 | **Doğal ses (Pocket TTS)** | Ürün adı parantezde kalır (harici). |
| Scheduler (birim, günlük) | systemd açıklaması | **Zamanlayıcı** | `Description=Yaver Linux zamanlanmış görevler` |
| "Jarvis Hatırlatıcı" | Bildirim | **Yaver Hatırlatıcı** | — |
| Sağlayıcı adları (Codex, Gemini, Claude, OpenAI) | Ayarlar | **Korunur** | Marka/hizmet adı; çevrilmez. |

Uygulama adımında, görünen metinlerdeki İngilizce kelimeleri (Guardian, Root, Advice, Portal, Panel, Dashboard ve benzerleri) yakalayan bir otomatik test eklenecek; böylece yeni İngilizce ad sızmaz.

---

## 4. Kullanıcı verilerinin güvenli aktarımı ve geri dönüş

**İlke:** Aktarım **kopyalamadır**. Jarvis'in verisi silinmez, taşınmaz, yerinde değiştirilmez. Aktarım, Yaver'in Türkçe ilk kurulum sihirbazında sahibin açık onayıyla ve **Jarvis kapalıyken** yapılır.

1. **Ön koşul:** Jarvis süreçleri kapalı olmalı (`app.lock` serbest).
   - `jarvis-scheduler.timer` ve `jarvis-guardian.service` geçici olarak **durdurulur**, silinmez.
   - Böylece SQLite WAL dosyaları tutarlı olur.
2. **Anlık görüntü:** Her veritabanı, SQLite yedekleme API'si (`sqlite3 .backup`) ile kopyalanır; ham dosya kopyası yapılmaz. Kopya sonrası `PRAGMA integrity_check` çalıştırılır.
   - Dosyalar: `learning.sqlite3` (`.hmac_key` ile birlikte, `0600`), `events`, `tasks` (3 adet), `operational-memory.db`, `task-context.db`, `kde-undo.db`, `memory.sqlite3`.
3. **Ayarlar:** `preferences.json` kopyalanır. Mutlak model yolları (`.models/...`) yeni köke göre yeniden yazılır. Büyük ses modelleri (`.models`) kopyalanmaz; **sabit bağlantı** veya ortak klasör önerilir, böylece gereksiz disk ve indirme olmaz.
4. **Doğrulanmayacak ve aktarılmayacak veriler:**
   - Portal geri yükleme anahtarı (`screen-portal/remote-desktop.json`): uygulama kimliğine bağlıdır, aktarılamaz.
   - Kilit dosyaları, `qml-cache`.
   - Sağlayıcı istemci girişleri (`~/.codex`, `~/.gemini`): bunlar zaten ortaktır.
5. **Doğrulama:** Yaver yeni profille açılır ve şunlar denetlenir:
   - ders, beceri ve hafıza sayıları kaynağa eşit olmalı;
   - HMAC imzası doğrulanmalı (67 hazır beceri ve öğrenilmiş dersler aktif listede görünmeli);
   - otomasyon listesi aynı olmalı;
   - bir gerçek sohbet turu tamamlanmalı.
6. **Geri dönüş:**
   - Yaver birimlerini durdur, Jarvis birimlerini yeniden etkinleştir. Jarvis verisine hiç dokunulmadığı için başka adım gerekmez.
   - Yaver'de oluşan yeni veriler istenirse ayrıca yedeklenir.
   - Aktarım öncesi bütün Jarvis verisinin sürümlü yedeği alınır ve doğrulanır. Kod yedeği bu oturumda alındı: `~/Yedekler/jarvis-linux/2026-12-13-faz6-2321` (git paketi + yama + izlenmeyen dosyalar + SHA256SUMS; geri yükleme birebir doğrulandı).

---

## 5. Kimlik değişimi nedeniyle yeniden izin veya oturum gereken noktalar

| Nokta | Neden | Kim yapar |
|---|---|---|
| KDE "Uzaktan Denetim İstendi" (ekran + girdi) | Portal izni uygulama kimliğine (`jarvis-linux`) bağlı; `yaver-linux` için yeni kayıt gerekir | **Sahip**, ilk ekran paylaşımında bir kez ("bir daha sorma") |
| Polkit yardımcıları (yönetim, paketler, Muhafız erişim izleyicisi) | Yeni eylem kimlikleri ve `/usr/lib/yaver-linux` | **Sahip**, kurulumda Polkit parolasıyla |
| KWallet erişimi | Yeni `application=yaver-linux` niteliği; ilk okumada KWallet kilidi açılabilir | **Sahip** (parola gerekirse); API anahtarları yeniden yazılmaz |
| Claude Code'un kalıcı RemoteDesktop izni (geliştirme) | İstemci başına ayrı geri yükleme anahtarı; aktarılmaz | **Sahip**, yeni MCP kaydı için bir kez |
| Mikrofon (uyandırma) | Yeni uyandırma ifadesi ve model | **Sahip**, sesli deneme |
| Codex / Gemini / Claude girişleri | Değişmez (istemci düzeyi) | — |

## 6. Eski ve yeni uygulamanın çakışmasını önleme

- **Servisler ve zamanlayıcılar:**
  - Birim adları farklıdır: `jarvis-*` ve `yaver-*`.
  - **Aynı anda tek Muhafız** çalışır. İki gerçek zamanlı koruma aynı dosyaları ve erişim olaylarını işler; çift tarama ve çift bildirim olur.
  - Geçişte `jarvis-guardian.service` devre dışı bırakılır (silinmez); geri dönüşte yeniden etkinleştirilir.
  - Zamanlayıcıda da aynı otomasyonun iki kez çalışmaması için tek zamanlayıcı etkin tutulur.
- **Portlar:**
  - Çekirdek MCP rastgele loopback portu (`127.0.0.1:0`) ve oturuma özel erişim anahtarı kullanır; çakışmaz.
  - Computer-use stdio'dur, port açmaz.
  - LocalSend gibi kullanıcı uygulamaları bu kapsamda değildir.
- **Dosyalar:**
  - Profil klasörleri ayrıdır (`<proje>/.runtime` ve `~/.local/share/yaver-linux`); `app.lock`, `scheduler.lock` ve `owner.lock` dosyaları da ayrıdır.
  - Sürüm kurulum kökleri ayrıdır (`jarvis-releases` ve `yaver-releases`). Yaver, eski kökteki kurulumları **salt okunur tanır**; güncelleme veya kaldırma isterse yeni köke alır.
- **D-Bus, Polkit, uygulama kimliği:** Hepsi farklı ad alanında.
- **KDE Portal:** Aynı anda iki uygulamanın fiziksel girdisi tek girdi kilidiyle sınırlıdır. İki asistan aynı anda kullanılmamalı; sihirbaz bunu uyarır.

## 7. Lisans ve üçüncü taraf bildirimleri

- **Bulgu:** Depoda bir `LICENSE` veya `NOTICE` dosyası **bulunamadı**. Yeni depo herkese açık olacaksa sahibin seçeceği lisans metni ilk commit'e eklenmeli. Kod tarafında bir seçim yapılmadı.
- **Üçüncü taraf bileşenler ve lisansları** (`THIRD_PARTY_NOTICES.md` olarak yeni depoya taşınacak):
  - openWakeWord modelleri: CC BY-NC-SA 4.0, ticari olmayan kullanım. `hey_jarvis` modeli Yaver'de kullanılmayacak.
  - Piper ses modelleri;
  - faster-whisper;
  - YARA-X;
  - Playwright/Chromium;
  - computer-use ikilisi;
  - Python bağımlılıkları (`pip-licenses` çıktısı).
- Mevcut bileşen lisans açıklamaları (`WAKEWORD_MODEL_SPECS` lisans alanları, bileşen güncelleme kayıtları) aynen korunur.

## 8. "Yaver uyan" uyandırma seçenekleri

| Seçenek | Nasıl | Artı | Eksi |
|---|---|---|---|
| A. STT tabanlı doğrulama (**ilk aşama önerisi**) | Mevcut Silero VAD → kısa ses parçası → yerel faster-whisper (base) → `_WAKE_PHRASE_PATTERNS` içinde "yaver uyan" telaffuz varyantları (ör. "yaver uyan", "yaver uyansana", "yaverim uyan") | Eğitim gerekmez, tamamen yerel, mevcut altyapı (`match_wake_phrase`, `transcribe(wake=True)`) | Sürekli dinlemede CPU tüketimi model tabanlıdan yüksek; ölçülmeli |
| B. Özel openWakeWord modeli | Türkçe Piper sesleriyle sentetik "Yaver uyan" örnekleri + gürültü artırma ile özel ONNX modeli eğitimi; doğrulama yine kısa STT ile | Çok düşük CPU, sahibe ait model ve lisans | Eğitim süresi ve veri hazırlığı; yanlış uyanma ölçümü gerekir |

**Öneri:** A ile başlanır ve gerçek mikrofonla yanlış uyanma ve kaçırma oranları ölçülür; ardından B'ye geçilir. Her iki seçenekte de Yaver'in kendi sesiyle uyanmaması kuralı (mevcut yankı ve konuşma bastırma) korunur.

---

## 9. Yeni kurulum planı (Yaver Linux)

1. **Tek komutla kurulum:** `curl … | bash` önerilmez. Bunun yerine:
   ```
   git clone <yeni-depo> ~/Projeler/yaver-linux && ~/Projeler/yaver-linux/kur.sh
   ```
   `kur.sh` şunları yapar:
   - ön koşul denetimi: KDE Plasma 6 Wayland, `xdg-desktop-portal-kde`, `at-spi2-core`, `bubblewrap`, `secret-tool`;
   - sanal ortam ve bağımlılıklar;
   - KDE menü kaydı;
   - kullanıcı birimleri;
   - isteğe bağlı bileşenler için açık sorular.

   Sudo gerektiren yardımcılar ayrı ve açık bir adımdır (`--yardimcilar`); sahibin Polkit veya sudo onayı olmadan çalışmaz.
2. **Türkçe ilk kurulum sihirbazı:** Mevcut `setup_wizard.py` temel alınır. Adımlar:
   - hoş geldin;
   - mod seçimi (Yalnız Öneri / Tam Yetki);
   - Jarvis verisi bulunursa "Verilerimi aktar" (§4);
   - sağlayıcı bağlantıları;
   - ses;
   - ekran izni;
   - Muhafız;
   - özet.
3. **Bileşenler:**
   - *Zorunlu:* çekirdek uygulama, en az bir sağlayıcı, AT-SPI, KDE Portal, Bubblewrap, SQLite.
   - *Önerilen:* faster-whisper (STT), Piper Türkçe ses, Muhafız (YARA-X), Playwright (izole tarayıcı).
   - *İsteğe bağlı:* Pocket TTS (~1 GB), OpenAI API (ücretli; varsayılan kapalı).
4. **Sağlayıcı hesap bağlantıları:**
   - Codex: ChatGPT girişi, istemcinin kendi akışıyla.
   - Gemini: AGY/ACP girişi.
   - OpenAI API: anahtar yalnız KWallet'a yazılır, sohbet ve günlüğe asla yazılmaz.
   - Sihirbaz anahtar istemez; istemcinin kendi giriş penceresini açar.
5. **Ses kurulumu ve testi:**
   - mikrofon ve hoparlör seçimi, seviye göstergesi;
   - "Yaver uyan" deneme kaydı;
   - Türkçe yanıt seslendirme ve kesme komutu denemesi.
6. **KDE menü entegrasyonu:**
   - `yaver-linux.desktop` (Türkçe `Name`/`Comment`), simge, `StartupWMClass=yaver-linux`;
   - `desktop-file-validate` ve ksycoca denetimi.
7. **Güvenli güncelleme ve geri alma:**
   - Mevcut bileşen güncelleme sistemi (sürümlü `managed-components`, `current` seçimi, SHA-256, işlem geçmişi) ve uygulama sürümleri için git etiketsiz, sürümlü klasör (`surumler/<sürüm>`) ve `current` bağlantısı.
   - Güncellemeden önce veritabanı yedeği; sağlık testi başarısız olursa otomatik geri alma.
8. **Temiz kaldırma (`kaldir.sh`):**
   - Birimleri durdurur ve kaldırır, KDE menü kaydını ve başlatıcıları kaldırır.
   - Polkit yardımcılarını kaldırmak için sahibin onayını ister.
   - Kişisel veriyi **varsayılan olarak korur**; silme ayrı ve açık bir seçimdir ve Çöp'e taşır.
   - KWallet girdilerini ve Portal iznini listeler, sahibe gösterir.

## 10. Uygulama adımları (onaydan sonra)

1. Sahip onayı: yöntem, adlar (Muhafız, Tam Yetki, Yalnız Öneri), lisans seçimi ve git izni.
2. Yeni yerel klasörde temiz içerikten Yaver iskeleti:
   - paket adı ve kimlikleri yeniden adlandırma betiği;
   - harici adlar için hariç tutma listesi;
   - görünen metinlerde İngilizce ad testi.
3. Tam regresyon (yeni adlarla).
4. Gerçek KDE Wayland GUI kabulü, Jarvis'ten ayrı profille.
5. Sahibin onayıyla veri aktarımı (§4) ve doğrulama.
6. Yeniden izin noktaları (§5): sahip, ekran başında.
7. Muhafız ve zamanlayıcı devri (§6).
8. Sır, e-posta ve yol taraması → yetkili ilk commit/push (force/tag/release yok).

**Riskler ve önlemler:**

| Risk | Önlem |
|---|---|
| Toplu yeniden adlandırmada harici ad bozulması | Açık hariç tutma listesi + tam regresyon + GUI kabulü |
| HMAC anahtarı unutulursa öğrenmeler reddedilir | Anahtar ve veritabanı tek işlemde kopyalanır, imza denetimi zorunlu |
| İki Muhafız aynı anda çalışırsa çift tarama | Sihirbaz tek etkin Muhafız kuralını uygular |
| Portal izninin tekrar istenmesi | Beklenen, tek seferlik; sahibe önceden bildirilir |
