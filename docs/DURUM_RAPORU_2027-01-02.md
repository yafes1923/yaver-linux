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
| Yanıt | Yanıttaki resim adresi tıklamadan istenebiliyordu (bilgi sızıntısı) | Hiç istenmez; resimler yalnız bilinen üç siteden gelir |
| Yanıt | Adım ve ilerleme alanlarını dolduran kod yoktu | Gerçek görev adımları ve süre görünür |
| MK v1 | Yazarken odak başka alana kayınca yazı sürüyordu | En çok 24 harf sonra durur ve ne kadarının girdiğini söyler |
| MK v1 | `rm a.txt` için verilen onay sonraki `rm` komutlarına da geçiyordu | Onay yalnız o komut içindir |
| Arama | Anahtarsız 8 denemenin 5'i sonuç veriyordu | 8'i de veriyor; kaynaklar açık ve resmî |
| Güncelleme | Geri almada Python paketleri dönmüyordu | Paketler de döner, her adımda kesilebilir |
| Kurulum | 0.4.1'de kurulumu yarım bırakan kullanıcı ilk kurulumda kilitlenirdi | Eski sihirbaz "Sonra devam et" ile açılır |
| Genel Bakış | Donanım ve durum bilgisi yoktu | Canlı göstergeler ve durum satırı var |

## Açık kalanlar

### MK v1
- Gerçek masaüstünde denenmedi: odak kayması, adıyla istenen betiğin kaydı, ilk görevin bekleme süresi.
- Her sohbet turu sıcak motoru kapatıyor; sonraki görev soğuk başlıyor. Takip isteği görevi baştan başlatıyor.
- "KCalc ile hesapla" gibi bazı istekler ve sesli istekler sohbet üzerinden gidiyor.

### Arama ve yanıt
- Anahtarsız arama bütün webi taramaz: mağaza, yer, yorum ve çoğu fiyat sorusu sonuç vermez.
- Google Haberler ve Bing haber akışlarının koşulları bu kullanıma izin vermiyor görünüyor; kaldırılması karar bekliyor.
- Modelin yeni kart biçimlerine ve uzunluk kuralına uyduğu gerçek modelle denenmedi.
- Kod tarafından kurulan haber ve video kartları geçmişten açılan sohbette düz metin olarak döner.

### Kurulum ve güncelleme
- İlk kurulumda internet yoksa yapay zekâ adımı geçilemez. Yönetici yetkisi ve `secret-tool` yoksa da kurulum bitmez; nedeni ekranda yazar.
- 0.4.1'den ilk güncellemeyi 0.4.1 yapar; bu geçişte paket yedeği olmaz.
- Arch değişikliği yalnız sahte `pacman` ile denendi ve kullanıcıya ancak yeni imzalı yardımcı paketle ulaşır.

### Panel
- Yaver sekmesindeki uçbirim ve tarayıcı görünümü izleme amaçlı; içinden komut yazılan gerçek uçbirim ve canlı tarayıcı yok.

### Rust
- Geçiş kısmi. `src` içinde yaklaşık 248 bin satır Python, çekirdekte 5,9 bin satır Rust var. Ölçüm ve kalan modüller: `docs/RUST_GECIS_PLANI.md`.
- PySide6 arayüzü, ses, OCR ve tarayıcı kitaplıkları Python'a bağlı; Python'u tümüyle kaldırmak yakın vadede gerçekçi değil.
- Bellek kullanımı değişmedi.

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
