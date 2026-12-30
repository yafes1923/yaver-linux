# Masaüstü motoru: y13 (deneysel, ana sürüme bağlı değil)

Rust çekirdeği (`rust/`) ile Python motoru ve Muhafız'ı (`yk/`). Yaver uygulaması bu klasörü kullanmaz.

- Durum: deneysel. Güvenlik sınamaları 270/270; yalıtılmış oturumda, gerçek modelle 12 görev × 3 turda 36/36. En kötü durum pencere deneyinde tehlikeli basış 4/120 (y7 3/120); ek ölçüm sürüyor.
- Gerçek masaüstünde ve CachyOS/AMD'de henüz **denenmedi**.
- y7'ye göre fark: öge tıklama anında yer değiştirirse görünürlük, örtülme ve izin yeniden denetlenir; yarım kalan tıklama günlüğe yazılır.
- Silme: seçili dosya yoksa yapılmaz; soru dosyanın adını söyler, istekte adı geçmiyorsa uyarır. Dağınık gündelik Türkçe isteklerde 30/30.
- Bilinen sınır: ilk basışa birkaç milisaniyede tepki verip aynı noktaya başka öge koyan programda çift tıkın ikinci basışı yeni ögeye gidebilir.

Derleme: `cd rust && cargo build --release`. Sınama: `cd testler && python3 test_guvenlik.py` (ötekiler: `test_surec`, `test_kopru`, `test_dbus`, `test_yer`, `test_silme`).
