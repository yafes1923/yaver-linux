# Yaver Linux durum raporu, 2 Ocak 2027

Temel: `main` b4fdbd6 (0.4.1). Çalışma dalı: `gelistirme/sahne-20270102`. R4 dalları ve yedekler ellenmedi.

Denemeler Debian 13 dizüstünde (KDE Wayland, 2 çekirdek, 2,7 GB bellek) ekransız yapıldı. Canlı masaüstü ve CachyOS denemesi yapılmadı.

## Düzeltilenler

| Alan | Sorun | Şimdi |
|---|---|---|
| Kurulum | 0.4.1'de sihirbazın Arama ve Özet sayfaları görünmüyordu | Geri geldi; ilk kurulum dört zorunlu adım, atlama yok |
| Kurulum | `pkexec` olmayan Debian'da sistem paketleri kurulamıyordu | Uçbirimde `sudo` ya da `su` yolu veriliyor |
| Onay | Yanıtlanmayan soruda ileti gidebiliyordu | Yanıt yoksa gönderilmez |
| Onay | "Kalıcı olarak sil" düğmesi sorulmadan geçebiliyordu | Her zaman sorulur |
| MK v1 | Başka pencereye yazma, yanlış kısa ad eşleşmesi, görülmeden "tamam" | Hedef denetlenir; kanıtı zayıf sonuç tamam sayılmaz |
| MK v1 | Adıyla istenen site için gereksiz soru | Bilinen sitelerin giriş ve arama sayfası sorulmaz; benzer adlı, yönlendiren ya da bilgi taşıyan adres sorulur |
| Güncelleme | İsteğe bağlı sürüm yeniden soruluyordu | "Bu sürümü istemiyorum" denen sürüm bir daha sorulmaz |
| Öğrenme | Silinen kayıt geri gelebiliyordu; sınır haftada bir uygulanıyordu | Kalıcı hatırlanır; 200 ders ve 100 beceri sınırı her bakımda korunur |
| Arama | Yavaş sağlayıcı bütün aramayı bekletiyordu | 3 saniye sonra yedeğe geçilir |
| Genel Bakış | Donanım ve durum bilgisi yoktu | Canlı göstergeler ve durum satırı var |

## Açık kalanlar

### MK v1
- Aynı pencerede yazarken odak başka alana geçerse fark edilmeyebilir.
- Bazı masaüstü istekleri ("KCalc ile hesapla", "koyu temaya geç") ve sesli istekler sohbet üzerinden gidiyor; bu yavaş.
- Her sohbet turu sıcak motoru kapatıyor; sonraki görev soğuk başlıyor.
- Takip isteği görevi baştan başlatıyor.

### Arama ve yanıt
- Anahtarsız genel web araması güvenilir çalışmıyor: kamu sunucuları isteği sınırlıyor ya da robot denetimi gösteriyor. Vikipedi çalışıyor.
- Karşılaştırma, haber, video, hesap ve harita kartlarını gösteren arayüz var, ama bu kartları üreten bölüm yok.

### Kurulum ve güncelleme
- Geri alma uygulama dosyalarını döndürüyor, Python paketlerini döndürmüyor.
- Arch'ta yetkili yardımcı güncellemesi `pacman -Sy` kullanıyor; kısmi yükseltme riski var. Arch makinesinde denenmeden değiştirilmedi.

### Panel
- Yaver sekmesindeki uçbirim ve tarayıcı görünümü izleme amaçlı; içinden komut yazılan gerçek uçbirim ve canlı tarayıcı yok.

### Rust
- Tam geçiş yapılmadı. Çekirdekte on kaynak dosya var; bu turda yeni modül taşınmadı.
- Sıradaki adaylar: dosya özetleme ve arama (`agent/files.py`), pano, MK v1 ekran okuma (`goz.py`), iş yükü ve koruma tarayıcıları.
- PySide6 arayüzü, ses, OCR ve tarayıcı kitaplıkları Python'a bağlı. Python'u tümüyle kaldırmak yakın vadede gerçekçi değil.

### MK v2
- Bu turda çalışılmadı. V1 ana sistem olarak duruyor.

## Testler

- Bütün modüller 2ed258f sürümünde koştu: 604 modülün 528'i geçti, 76'sı düştü.
- Düşen 76 modül temiz `main` (b4fdbd6) üzerinde aynı koşullarda yeniden koştu. 67'si orada da aynı testlerle düşüyor.
- Farklı görünen 9 modül güncel kodla yeniden koştu: 4'ü geçti, 5'inde yalnız temiz `main`'de de düşen testler kaldı. Yeni gerileme bulunmadı.
- Düşmeye devam eden testlerin bir bölümü bu bilgisayardaki eksiklerden geliyor (ör. `piper` kurulu değil). Her birinin nedeni tek tek incelenmedi.
- MK v1 motorunun dokuz test grubu (334 test) geçti. `test_kopru` ve `test_dbus` bu ortamda eski motorla da çalışmıyor.
- 2ed258f sonrasındaki değişikliklerde yalnız ilgili modüller koştu, bütün liste yeniden koşmadı.
- Canlı masaüstü, CachyOS, gerçek paket kurulumu ve gerçek güncelleme denenmedi.
