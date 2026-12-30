# Masaüstü motoru: y19 (deneysel, ana sürüme bağlı değil)

Rust çekirdeği (`rust/`) ile Python motoru ve Muhafız'ı (`yk/`). Yaver uygulaması bu klasörü kullanmaz.

- Durum: deneysel. 12 modülde 376 sınama temiz.
- Gerçek masaüstü (Debian 13, KDE/KWin 6.3.6 Wayland, `tam` kip, gerçek model, birer deneme): hesap makinesi 5,2 sn, KWrite'ta yazıp kaydetme 14,8 sn, Dolphin'de dosya taşıma 9,1 sn; 3/3, onay sorusu 0. CachyOS/AMD'de henüz **denenmedi**.
- `--kip tam`: istenen iş ve zararsız ara adım sorulmaz; istenmeyen gönderme, silme ve geri alınamaz iş yapılmaz; kritik iş bir kez sorulur. Belirsiz düğmede ayrı bir model sorgusu karar verir (yaklaşık 2 sn; yanıt gelmezse basılmaz). Görülmemiş 40 örnekte gerçek modelle 40/40. `--kip oneri` eskisi gibi sorar.
- Klasör açma adres çubuğuna yazmadan yapılır; dosya yöneticisinde çift tık yerine seçim doğrulanıp Enter gönderilir. Klasör adındaki "sil/taşı" emir sayılmaz.
- y13 ölçümü: pencere tam tıklama anında değişirken tehlikeli basış 11/480, y7 ile aynı.
- Bilinen sınırlar: ham çift tık gerçek masaüstünde 5/12 algılanıyor; dosya tam yoluyla yazılırsa ("…/rapor.txt dosyasını sil") gereksiz yere reddedilebilir.
- y7'ye göre fark: öge tıklama anında yer değiştirirse görünürlük, örtülme ve izin yeniden denetlenir; yarım kalan tıklama günlüğe yazılır.
- Silme: seçili dosya yoksa yapılmaz; soru dosyanın adını söyler, istekte adı geçmiyorsa uyarır. Dağınık gündelik Türkçe isteklerde 30/30.
- Bilinen sınır: ilk basışa birkaç milisaniyede tepki verip aynı noktaya başka öge koyan programda çift tıkın ikinci basışı yeni ögeye gidebilir.

Derleme: `cd rust && cargo build --release`. Sınama: `cd testler && python3 test_guvenlik.py` (ötekiler: `test_surec`, `test_kopru`, `test_dbus`, `test_yer`, `test_silme`, `test_kip`, `test_istenmeyen`, `test_hakem`, `test_denetim`, `test_y18`, `test_y19`).
