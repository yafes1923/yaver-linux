# Yaver Linux'a Katkıda Bulunma

Yaver Linux açık kaynaklı ve GPL-3.0 lisanslı bir projedir. Katkılarınızı bekliyoruz.

## Geliştirme Ortamı

```bash
git clone https://github.com/yafes1923/yaver-linux.git
cd yaver-linux
./kur.sh
```

## Temel İlkeler

1. **Tamamen Türkçe Arayüz:** Kullanıcıya görünen bütün menüler, bildirimler, uyarılar ve belgeler sade ve doğru Türkçe olmalıdır (*Yaver*, *Muhafız*, *Tam Yetki*, *Yalnız Öneri*, *Çekirdek*).
2. **Güvenlik ve Gizlilik:**
   - Asla API anahtarı, parola, token, kişisel veri, yerel çalışma zamanı (`.runtime/`), veritabanı (`.sqlite*`) veya kişisel ekran görüntüsü eklemeyin.
   - Polkit, KDE Portal, KWallet ve kum havuzu güvenlik sınırlarını zayıflatmayın.
   - Güvenlik açıklarını herkese açık Issue yerine [SECURITY.md](SECURITY.md) yönergelerine göre bildirin.
3. **Lisans Uyumu:**
   - Tüm katkılar ve eklenen bağımlılıklar projenin [GPL-3.0-or-later](LICENSE) lisansıyla uyumlu olmalıdır.
   - Üçüncü taraf kaynak veya model eklerken lisans bilgisini [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) içinde belirtin.
4. **Mevcut Özelliklerin Korunması:**
   - Mevcut çalışan özellikleri, kullanıcı tercihlerini, kişisel verileri ve sağlayıcı geçişlerini bozmayın; kapsam dışı yeniden yazımlardan kaçının.
5. **Gerçek Masaüstü Doğrulaması:** Arayüz ve masaüstü davranışlarını değiştiren katkılar yalnızca birim testleriyle değil, gerçek KDE Plasma Wayland oturumunda da doğrulanmalıdır.
6. **Test Çalıştırma:**
   ```bash
   PYTHONPATH=src:tests QT_QPA_PLATFORM=offscreen .venv/bin/python tools/run_tests.py
   ```

Çekirdek kurulumu için `./kur.sh --minimal --no-models` seçeneğini kullanabilirsiniz. Destek bilgileri için [SUPPORT.md](SUPPORT.md) dosyasına bakın.

## Katkı Akışı

1. Depoyu çatallayın (fork) ve yeni bir dal oluşturun.
2. Değişikliklerinizi küçük, anlaşılır commit'ler hâlinde hazırlayın.
3. Testlerin tamamının geçtiğini doğrulayın.
4. Pull Request açın ve yaptığınız değişikliği Türkçe olarak özetleyin.

## Lisans

Gönderdiğiniz katkılar, projenin [GPL-3.0-or-later](LICENSE) lisansı kapsamında yayınlanır.
