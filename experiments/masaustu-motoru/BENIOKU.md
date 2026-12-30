# Masaüstü motoru: y12 (deneysel, ana sürüme bağlı değil)

Rust çekirdeği (`rust/`) ile Python motoru ve Muhafız'ı (`yk/`). Yaver uygulaması bu klasörü kullanmaz.

- Durum: laboratuvar adayı. Güvenlik sınamaları geçti; yalıtılmış oturumda, gerçek modelle 12 görev × 3 turda 36/36.
- Gerçek masaüstünde ve CachyOS/AMD'de henüz **denenmedi**.
- y7'ye göre fark: öge tıklama anında yer değiştirirse görünürlük, örtülme ve izin yeniden denetlenir; yarım kalan tıklama günlüğe yazılır.
- Bilinen sınır: ilk basışa birkaç milisaniyede tepki verip aynı noktaya başka öge koyan programda çift tıkın ikinci basışı yeni ögeye gidebilir.

Derleme: `cd rust && cargo build --release`. Sınama: `cd testler && python3 test_guvenlik.py` (ötekiler: `test_surec`, `test_kopru`, `test_dbus`, `test_yer`).
