# Masaüstü Durum Küresi — Bağlantı Sözleşmesi ve Birleştirme Notları

Durum: `feature/masaustu-durum-kuresi` dalında hazır. Ortak dosyalara (app.py, preferences.py,
controller.py, Main.qml, ayar sayfaları) **henüz dokunulmadı**. AGY'nin sesli onay ve görev yaşam döngüsü
çalışması bittikten sonra aşağıdaki küçük değişikliklerle birleştirilir.

## Dosyalar (yeni, bağımsız)
- `src/yaver_linux/status_orb.py` — durum makinesi, denetleyici uyarlayıcısı, KWin konumlandırma, pencere yönetimi.
- `src/yaver_linux/ui/StatusOrb.qml` — şeffaf, çerçevesiz pencere + tıklama/sürükleme.
- `src/yaver_linux/ui/StatusOrbVisual.qml` — yalnız küre ve kısa durum yazısı.
- `src/yaver_linux/ui/StatusOrbSettings.qml` — Ayarlar bölümü (açık/kapalı, boyut, oyunda gizle, konumu sıfırla).
- `src/yaver_linux/ui/shaders/yaver_status_orb.frag(.qsb)` — hafif holografik küre gölgelendiricisi.
- `tests/test_status_orb_dec21.py`

## Görsel tasarım
Sahibin 21 Aralık 2026 referans görseline göre: parlak renkli cam kenarlı holografik küre, sol üst yansıma,
alttan ışık, ince iç dalga telleri ve duruma özgü iç simge (bekleme: yumuşak dalga; dinliyor: gerçek mikrofon
seviyesine bağlı dikey ses çubukları; konuşuyor: gerçek ses çıkışına bağlı yatay enerji dalgaları; düşünüyor: yörünge halkası; işlem: bölümlü dönen halka; onay: parlak S dalgası;
tamamlandı: onay işareti; hata: ünlem; mikrofon kapalı: üstü çizili mikrofon) ve yazının önünde durum renginde
nokta. Son ince ayar (sahip onaylı tasarım üzerinde): dış ışıma ~%28 azaltıldı, açık zeminde koyu gölge yok
(ışıma rengi koyulaşmadan çizilir), cam derinliği ve holografik renk kayması artırıldı, bekleme beyazı kısıldı,
yazı konturu inceltildi. Tümü tek gölgelendiricide (`glyph` değişkeni) çizilir; ek görüntü dosyası yoktur. Bekleme ve mikrofon
kapalı durumlarında kare çizilmez; düşünme/işlem/onay/hata 20 FPS, dinleme/konuşma 30 FPS üst sınırlıdır.

## Durum seçimi (öncelik sırası)
1. **Onay bekliyor** — her zaman önce gelir; dinleme/düşünme/konuşma tarafından bastırılmaz.
2. **Konuşuyor** — `voice.state == "speaking"` (gerçek ses çıkışı; dalga `voice.outputLevel`).
3. **Hata oluştu** — yeni `errorMessage`, sesli görüşme hatası veya `Tamamlanamadı` biten tur; 10 sn gösterilir
   (ilk 4 sn hafif animasyon), yeni etkinlik başlayınca temizlenir.
4. **İşlem yapıyor** — meşgulken çalışma zamanı bir araç başlattığında (Codex/ACP `statusChanged` araç metni),
   `toolExecuted` veya `Yanıt hazırlanıyor…` ile biter.
5. **Düşünüyor** — `busy` ya da ses durumu `transcribing/thinking/synthesizing/stt_permission`.
6. **Dinliyor** — `voice.microphoneActive` ve `listening/relistening` (dalga `voice.inputLevel`; ikinci mikrofon akışı yok).
7. **Tamamlandı** — tur boş durumla ve yanıt metniyle bittiğinde 1,6 sn; ardından bekleme.
8. **Mikrofon kapalı** — ses kapalı ya da mikrofon yok/izin reddi/aygıt hatası.
9. **Beklemede**.

`Durduruldu` / `Kısmen tamamlandı` turları ne başarı ne hata olarak gösterilir.

## Onay kaynakları (bugünkü yedek okuma)
`runtime.pending_approvals`, `agent.plan["awaitingApproval"]`, `agent._awaiting_approval`, `packages.review`,
`visionPending`, `visionOfferPending`, `screenPending` (KDE Portal bekliyor), `screenNeedsMonitorChoice`.
Tıklama onay vermez: bekleyen onay varsa `openNotificationRoute("overview")` (paket önizlemesi için
`"software"`), yoksa tepsi `show_window()` çağrılır.

## AGY ile önerilen yapılandırılmış sözleşme (birleştirmede eklenirse yedeklerin yerine geçer)
Controller'a, AGY'nin yeni yaşam döngüsünden beslenen üç öğe:
```python
statusOrbApprovalPending: bool   # @Property(bool, notify=stateChanged) — sesli onay dahil tüm bekleyen onay/yetki
statusOrbTurnPhase: str          # @Property(str, notify=stateChanged) — "" | "thinking" | "tool"
turnFinished = Signal(str)       # "completed" | "failed" | "interrupted" — doğrulanmış tur sonucu
```
`ControllerOrbSource` bunları varsa kullanır (`CONTRACT` sabiti); yoksa yukarıdaki yedek okumalara döner.
Sesli onay akışı onay beklerken sesi "dinliyor"a çevirse bile küre turuncu kalır (öncelik 1).

## Birleştirme yaması (AGY bittikten sonra)
`preferences.py` — `DEFAULTS` tanımından hemen sonra:
```python
from .status_orb import PREFERENCE_DEFAULTS as _STATUS_ORB_DEFAULTS
DEFAULTS.update(_STATUS_ORB_DEFAULTS)
```
`app.py` — `controller.attachWindow(window)` satırından sonra:
```python
from .status_orb import install_status_orb
status_orb_ref[0] = install_status_orb(engine, controller, window)
if status_orb_ref[0] is not None:
    engine.rootContext().setContextProperty("statusOrb", status_orb_ref[0])
```
ve `shutdown()` içinde `delete(engine)` satırından **önce** (`status_orb_ref = [None]`, `shutdown` tanımından önce):
```python
if status_orb_ref[0] is not None:
    status_orb_ref[0].close()
```
Ayarlar → Genel sayfasına: `StatusOrbSettings { orb: statusOrb; visible: typeof statusOrb !== "undefined" && statusOrb }`.

Birleştirmeden önce sınama: `.dev/kure/yaver_kureli.py` aynı iki değişikliği çalışma anında uygular.

## KDE Plasma Wayland notları
- Wayland istemcisi kendi konumunu belirleyemez ve `WindowStaysOnTopHint`/`WindowDoesNotAcceptFocus`
  KWin'de etkisizdir. Bu yüzden geçici bir KWin betiği kürenin **yalnız kendi penceresinde** (pid + başlık)
  üstte kalma, görev çubuğu/geçiş listesinde görünmeme ve konumu ayarlar; ikinci, pencere ömrü boyunca yüklü
  betik odağı önceki pencereye geri verir ve sürükleme bitince konumu bildirir. KWin yapılandırması ve kullanıcı
  pencere kuralları değiştirilmez; betikler kapanışta kaldırılır.
- Konum çalışma alanına (panel hariç) göre oransal saklanır (`fx, fy, output`); çözünürlük/ölçek/ekran değişince
  yeniden yerleştirilir ve ekran içine sıkıştırılır.
- Tam ekran pencereler KWin'de üstte tutulan pencerelerin de üstündedir; ayrıca oyun algılanınca (mevcut
  `workload_state` süreç listesi) küre penceresi tamamen kaldırılır, oyun bitince geri gelir.
- KDE dışı Wayland'de konum/üstte kalma desteklenmez (X11'de yalnız ilk konum ayarlanır; doğrulanmadı).
