# Computer Use V2 · KDE Plasma Wayland

19 Aralık 2026 itibarıyla yerel KDE Plasma Wayland varsayılanı V3'tür (bkz. `COMPUTER_USE_V3.md`); V2 `YAVER_INPUT_ENGINE=v2` ile yedek olarak kalır. Bu belge V2'nin 18 Aralık durumunu anlatır. Önceden: Yerel KDE Plasma Wayland arayüzünde V2 varsayılandı. Diğer oturumlarda ve tanınmayan ayar değerlerinde V1 seçilir. Yaver başlarken `YAVER_INPUT_ENGINE=v2 yaver` ile KWin üzerinden yeniden doğrulamayı, `YAVER_INPUT_ENGINE=v1 yaver` ile önceki yolu seçebilirsiniz. Değişken yalnızca başlatılan sürece uygulanır. Motor seçimi kullanıcıya izin vermez ve Portal kaydı oluşturmaz.

## İşleyiş

* Girdi çağrısı mevcut `DesktopInputLease` kilidi altında çalışır. V2 ilk odak okumasında MCP sonucunu KWin gözlemiyle eşleştirir. Pencere kimliği, süreç, sınıf, başlık, görünürlük ve geometri denetlenir. Pencere kodu veya başlığı KWin betiğine eklenmez.
* Her ek denetimde KWin’den yeni yanıt gerekir. Yanıtın göndericisi, istek kimliği, pencere UUID’si ve kesirli geometri denetlenir. KWin betiği okuma sonunda kaldırılır. Bağlantı ve gözlem yalnız aynı girdi işlemi boyunca yaşar.
* KWin betik hizmeti kullanılamazsa hedef bağlanmadan önce V1 güncel odak okuması yapar. Bağlandıktan sonra hedef değişirse işlem durur. Gönderilmiş girdi başka motorla tekrarlanmaz. Kilit, iptal, hassas pencere ve yetki sınırları korunur.
* Aynı uygulamanın birden çok penceresi varsa `desktop.hover` ve `desktop.press_key` artık `window_id` alır. Toplu işlemler de aynı seçiciyi kullanır.
* `desktop.wait_for_change` isteğe bağlı `region` alanında paylaşımın mantıksal koordinatlarıyla `[x, y, genişlik, yükseklik]` alır. Bu çağrı yalnız değişim bilgisini döndürür. Bölge belirtilmediğinde mevcut tam ekran davranışı geçerlidir. Ekran değişimi tek başına istenen işlemin gerçekleştiğini kanıtlamaz.
* V1 ve V2 aynı merkezi yetkilendirme, Portal, AT-SPI ve fiziksel girdi yolunu kullanır. Yeni bağımlılık veya sürekli KWin eklentisi yoktur. (Eski `experiments/input_v2` GTK laboratuvar deneyi R2 sistem temizliğinde kaldırıldı.)

## Karşılaştırma yöntemi

18 Aralık 2026 tarihinde, görünür Yaver penceresi ve yalıtılmış test profiliyle aynı izinli KDE oturumunda motorlar dönüşümlü çalıştırıldı. Brave yerel test sayfası ayrı profilde, Dolphin boş test klasöründe, Kate geçici belgede çalıştı. Steam’de yalnız ana pencerenin Görünüm menüsü kullanıldı. Oyun başlatılmadı.

Her turda başka bir pencereden hedefe geçildi. Odak kimliği yeniden okundu ve fare 100 ms beklemeli hover ile taşındı. KWin imleç konumu denetlendi. Steam’de sol tıkla, diğerlerinde sağ tıkla menü açıldı. Her iki motorda da aynı bölge izleme ve açık pencere seçimi kullanıldı. Menü alanında önceki kareye göre değişim ve Escape sonrasında ilk görünüme dönüş ayrı karelerden doğrulandı.

Süreler üretim işleyicilerinin çağrı süreleridir. Model kararı ve uygulamanın iç olay işleyicisi ölçülmedi. Tur süresine ek gözlem ve test beklemeleri dahildir. CPU, Yaver süreç ağacının kullanıcı ve sistem CPU saniyeleri toplamındaki farktır. PSS tur sonunda ölçüldü. Harici KWin, PipeWire ve hedef uygulama süreçlerinin yükü dahil değildir. p50 medyan, p95 en yakın üst sıradır.

## Sonuçlar

Her motor dört uygulamada beşer tur tamamladı. Her iki motor için 20/20 tur başarılı oldu.

| Ölçüm | V1 p50 / p95 | V2 p50 / p95 |
|---|---:|---:|
| Odak (ms) | 171,91 / 175,46 | 171,30 / 174,46 |
| Fare hareketi (ms) | 303,25 / 307,17 | 186,48 / 188,58 |
| Tıklama (ms) | 379,74 / 387,53 | 180,93 / 186,93 |
| Escape (ms) | 248,59 / 253,03 | 131,32 / 162,70 |
| Ekran değişimi (ms) | 120,97 / 210,01 | 116,59 / 158,70 |
| Beş çağrının toplamı (ms) | 1230,15 / 1305,78 | 785,09 / 856,65 |
| Doğrulamalı tur (ms) | 3785,70 / 4093,70 | 3452,15 / 3614,80 |
| CPU (sn) | 1,15 / 1,24 | 0,94 / 1,10 |
| PSS (MiB) | 719,65 / 736,60 | 719,80 / 736,00 |

Uygulama başına beş çağrının toplamı aşağıdadır. Her grupta beş örnek bulunduğu için p95 o gruptaki en uzun süredir.

| Uygulama | V1 p50 / p95 (ms) | V2 p50 / p95 (ms) |
|---|---:|---:|
| Brave | 1229,52 / 1253,33 | 784,52 / 787,63 |
| Steam | 1225,26 / 1244,72 | 799,39 / 856,65 |
| Dolphin | 1231,92 / 1305,78 | 814,08 / 982,01 |
| Kate | 1236,78 / 1313,23 | 783,61 / 784,51 |

## Karar ve sınırlar

Karşılaştırma aynı sürümün iki motorunu kapsıyor. Pencere kimliği ve bölge seçimi ikisinde de kullanıldı. Beş çağrının medyan toplamı %36,2, ek doğrulamalı tur medyanı %8,8 azaldı. En büyük kazanç fiziksel girdiden önceki tekrarlı odak denetimlerinde görüldü. Bellek tüketiminde anlamlı bir kazanç ölçülmedi.

Varsayılan seçimle yeni uygulama sürecinde dört ek tur da geçti. Bu sonuç menü etkileşimleri ve tek ekranla sınırlı. Çoklu ekran geçişi, oyun içi girdi ve her uygulamanın tüm denetimleri için sonuç çıkarılamaz. KWin desteği eksik olduğunda V1 geri dönüşü ve hedef değişimi sonrası durdurma otomatik testlerle sınandı.

İlk denemelerde geçersiz Steam pencere kimliği ve aynı uygulamaya ait birden fazla Brave penceresi güvenli biçimde reddedildi. Güncel pencere kimlikleriyle tekrarlandı. Küçük Kate menüsünde tam ekran farkı bir kez eşiğin altında kaldı. Bölgesel karşılaştırma bu işlemi algıladı. Gerçek Codex sohbetinde Kate bul çubuğunun açılıp kapandığı ilk olarak yalnız görüntüde doğrulandı. Erişilebilirlik yalnızca yalıtılmış Kate sürecinde etkinleştirildikten sonra iki işlem AT-SPI üzerinden de doğrulandı.

Varsayılan V2 ile gerçek sohbetten Brave test alanına sol tıklama ve tek tuş gönderildi. AT-SPI alanı okuyamadığı için ilk yanıt kısmi kaldı. İkinci turda yalnız test alanının 130 × 50 mantıksal piksellik bölgesi incelendi ve küçük `k` harfi doğrulandı. Gönderilen tuş tekrarlanmadı.
