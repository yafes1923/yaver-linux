# Computer Use V3 · KDE Plasma Wayland

Yerel KDE Plasma Wayland arayüzünde V3 varsayılandır (19 Aralık 2026). Diğer oturumlarda ve
tanınmayan ayar değerlerinde V1 seçilir. Önceki motorlar yedek olarak korunur:
`YAVER_INPUT_ENGINE=v2 yaver` ve `YAVER_INPUT_ENGINE=v1 yaver`. Motor seçimi izin vermez ve
Portal kaydı oluşturmaz.

## Darboğaz denetimi

Codex'in V2 ölçümleri (18 Aralık) ve bağımsız denetim aynı tabloyu gösterdi: Portal girdisinin
kendisi hızlıydı (hareket ~11 ms, tıklama ~17 ms, tuş ~2 ms), ama tek bir araç çağrısı 60–340 ms
sürüyordu.

| Darboğaz | Ölçülen | Kök neden |
|---|---:|---|
| MCP `focused_window` | ~39 ms × girdi başına 5–6 kez | computer-use-linux her çağrıda geçici KWin betiği yükleyip yanıtı 20 ms aralıklı yoklama döngüsüyle bekliyor |
| MCP `activate_window` | ~124 ms | Aynı yoklama, ardından üç ayrı MCP odak doğrulaması |
| Hareket sonrası sabit bekleme | 10 ms | Wayland aynı aygıtta hareketi düğmeden önce teslim ettiği için gereksiz |
| Oyun koruması | ~6 ms × 2 | Aynı girdi kilidi içinde iki kez tam süreç taraması |
| Ekran değişimi | 150–630 ms, kaçırılan değişimler | Canlı akış 4 fps MJPEG; `videorate drop-only` hasar odaklı akışta en yeni kareyi bir sonraki kare gelene kadar tutuyor, ekran durduğunda son kare hiç gelmiyor |

## Mimari

* **Yerel KWin pencere modeli** (`agent/kwin_native.py`): tek, uzun ömürlü bir iş parçacığı
  özel bir oturum veriyolu bağlantısının sahibidir. Her okuma, tüm yönetilen pencereleri ve
  etkin pencereyi veren kısa ömürlü bir KWin betiği yükler: önbellek yok, her okuma taze
  bir bileşimci gözlemidir (p50 ~1 ms). Pencere kimlikleri computer-use-linux ile aynıdır
  (normalleştirilmiş UUID'nin 53 bitlik FNV-1a özeti), bu yüzden iki yolun kimlikleri
  birbirinin yerine geçer. Betiğe başlık, sınıf veya araç argümanı hiç eklenmez; yalnız
  JSON ile kodlanmış aktarım alanları ve doğrulanmış bir UUID.
* **Odak, liste, odaklama:** V3'te `_read_focus`, iç pencere listesi ve `activate_window`
  yerel modeli kullanır. Bütün koruma katmanları (hassas/finansal pencere, Polkit/KWallet,
  kendi penceresine girdi yasağı, onay kartı, sekme kayması, koordinat tazeliği, Portal
  oturumu, Root modu, merkezi yetkilendirme) değişmeden aynı sırayla çalışır; yalnız alttaki
  temel işlemler hızlandı. Kilitli oturum veya tekil olmayan etkin pencere kapalı başarısız
  olur. KWin üç kez yanıt vermezse motor MCP yoluna kalıcı olarak geri döner.
* **Yalnız üretim bileşim kökü** (`AgentService`) yerel KWin okumasını açar
  (`native_kwin=True`). Başka yerde kurulan adaptörler, motor adı ne olursa olsun MCP
  yolunu kullanır.
* **PipeWire değişim kanalı** (`actions/portal.py`): mevcut tek `pipewiresrc` tüketicisine
  bir `tee` dalı eklendi. Bu dal hasar odaklı, 480×270 GRAY8 ham kareleri ayrı bir boruya
  yazar. `videorate` kullanılmaz (bkz. darboğaz tablosu). Durağan ekranda maliyet yoktur.
  JPEG dalı aynen kalır; `keepalive-time=250` + `resend-last` son karenin düşmesini önler.
* **Olay temelli bekleme:** girdi gönderilmeden hemen önce değişim kanalının karesi taban
  olarak kaydedilir. `wait_for_screen_change` (bölgeli veya kırpımsız tam ekran) bu tabana
  göre algılar. Oturma, sabit uyku yerine "~40 ms boyunca yeni hasar yok ya da art arda iki
  kare aynı" olayıdır. Sonuç `detected_ms` ve `settled_ms` alanlarını döndürür. Kırpım
  istenen beklemeler JPEG yolunda kalır.
* Değişmeyenler: tıklama basılı tutma süresi (16 ms), çoklu tık aralığı, tuş bileşimi sırası,
  pencere kapanma doğrulaması, girdi kilidi, iptal.

## Python, Rust ve C++ değerlendirmesi

Ölçülen kalan maliyetler: KWin turu ~1 ms (çoğu D-Bus ve KWin tarafında), Portal çağrısı
~1 ms, 480×270 kare farkı (numpy) <1 ms, MJPEG kodlama GStreamer içinde (C). En yavaş eski
bileşen (computer-use-linux) zaten Rust ile yazılmıştı; yavaşlığı dilden değil, çağrı başına
bağlantı ve 20 ms'lik yoklama tasarımından geliyordu. Python sürecini Rust/C++ ile
değiştirmek eylem başına 1 ms'nin altında kazanç sağlar; yeni bağımlılık, derleme ve
paketleme yükü getirir. Karar: dil değişikliği yok, mimari değişikliği var. Yeni bağımlılık
eklenmedi (numpy ve GStreamer öğeleri zaten kuruluydu).

## Karşılaştırma yöntemi

19 Aralık 2026, gerçek KDE Plasma Wayland oturumu, görünür Yaver QML penceresi, yalıtılmış
test profili, Codex aboneliği. Sahip KDE "Uzaktan Denetim" iznini bir kez verdi. Sonraki
açılışlar test profilinin kayıtlı izniyle açıldı ve test sonunda bu kayıt silindi. Brave
(ayrı profil, yerel test sayfası), Dolphin (boş test klasörü) ve Kate (geçici belge).
Motorlar aynı süreçte, 5 tur boyunca dönüşümlü sırayla koştu. Her turda: başka pencereden
hedefe odaklama, 100 ms beklemeli hover ve KWin imleç denetimi, bağlam menüsü tıklaması,
bölgesel ekran değişimi, Escape. Menünün açıldığı ve kapandığı bağımsız karelerle
doğrulandı. Brave form görevi: odakla, alana tıkla, değişimi bekle, metin yaz, bekle,
Ctrl+A, BackSpace, bekle, Tab. Her adım ekran farkıyla doğrulandı. CPU ve PSS, Yaver süreç
ağacını kapsar; KWin, PipeWire ve hedef uygulamaların yükü dahil değildir. p95 en yakın üst
sıradır.

## Sonuçlar (p50 / p95, 15 tur ve 5 görev / motor)

| Ölçüm | V1 | V2 | V3 |
|---|---:|---:|---:|
| Odaklama (ms) | 162,8 / 165,1 | 162,7 / 165,1 | 15,2 / 17,0 |
| Hover, istenen 100 ms bekleme dahil (ms) | 276,0 / 285,3 | 168,8 / 171,0 | 121,7 / 122,9 |
| Tıklama, 16 ms basılı tutma dahil (ms) | 341,2 / 374,9 | 89,7 / 90,5 | 32,7 / 36,4 |
| Escape (ms) | 218,9 / 221,6 | 60,8 / 63,3 | 13,4 / 16,3 |
| Ekran değişimi bekleme (ms) | 151,6 / 401,5 | 206,3 / 402,2 | 73,2 / 106,8 |
| Beş çağrı toplamı (ms) | 1149,3 / 1401,6 | 687,5 / 883,1 | 259,1 / 288,9 |
| Doğrulamalı tur (ms) | 3835,0 / 4182,4 | 3307,5 / 3659,8 | 2365,4 / 2650,6 |
| Tur CPU (sn) | 0,9 / 1,1 | 0,7 / 0,7 | 0,3 / 0,4 |
| PSS (MiB) | 732,6 / 746,3 | 732,2 / 746,4 | 732,4 / 746,4 |
| Tur başarısı | 15/15 | 15/15 | 15/15 |
| Form görevi araç süresi (ms) | 2986,7 / 6673,7 | 3124,2 / 4104,7 | 435,9 / 438,2 |
| Form görevi toplam (ms) | 4733,1 / 8548,4 | 4643,7 / 5974,6 | 1681,7 / 1876,0 |
| Form görevi başarısı | 4/5 | 1/5 | 5/5 |

V1/V2 form görevi hataları, JPEG bekleme yolunun 1,5 sn içinde gerçekleşmiş değişimi
kaçırmasıdır (ekran farkı ~34 olmasına rağmen `changed=false`). Bileşen izi: V1'de 770, V2'de
400 MCP odak okuması (~39 ms); V3'te 0 MCP çağrısı ve 830 yerel KWin okuması (p50 1,6 ms).

Değişim kanalı gecikme deneyi (Kate, tuş gönderimi → kanalda görünür değişim, 8 ölçüm):
`videorate` ile 59–506 ms, `videorate` olmadan 21–23 ms (13 ms tuş gönderimi dahil).

**Gerçek sohbet** (görünür QML, Codex): Dolphin bağlam menüsü ve Kate arama çubuğu
istekleri onay kartı gerektirmeden tamamlandı ve ekrandan doğrulandı. Aynı istek V2'de
23,45 sn, V3'te 19,76 sn sürdü (ikisinde de 13 araç çağrısı). Uçtan uca sürede artık model
karar süresi baskındır (çağrılar arası 2–5 sn).

## Sınırlar

* İnsan hızındaki girdi hedefi (10–30 ms) tuşlarda ve odaklamada sağlandı; tıklama 33 ms'dir
  ve 16 ms'si bilinçli basılı tutma süresidir. Hover süresi çağıranın istediği bekleme
  kadardır.
* Model karar süresi ve araç çağrısı sayısı bu çalışmada azaltılmadı; araçların hızlanması
  uçtan uca süreyi yaklaşık %16 kısalttı.
* Kırpım isteyen ekran beklemeleri JPEG yolunda kalır (12 fps, 2026-12-20).
* Çoklu monitör, oyun içi girdi, GNOME ve X11 bu ölçümde yoktur; oralarda V1 seçilir.
