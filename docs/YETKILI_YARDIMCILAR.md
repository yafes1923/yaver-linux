# Yaver Linux — İmzalı Yetkili Yardımcılar (`yaver-linux-helpers`) ve `yaver-local` Deposu

Yaver Linux'un ana uygulaması tamamen kullanıcı alanında çalışır ve `kur.sh` hiçbir zaman `sudo` çalıştırmaz. Yalnızca Polkit onaylı sistem paketi yönetimi ve kapsamlı sistem yönetimi işlemleri için isteğe bağlı `yaver-linux-helpers` Arch/CachyOS paketi kullanılır.

## Güvenlik İlkeleri

- `pacman` imza zorunluluğu (`SigLevel = Required` — hem `PackageRequired` hem `DatabaseRequired`) **asla zayıflatılmaz**.
- Güvenilmeyen anahtarlar kabul edilmez; özel GPG anahtarı depo içine veya `.runtime/` altına yazılmaz.
- Zorunlu Polkit yetkilendirmesi atlanmaz. Güncelleme, yayımlama, izleyici kurma ve izleyici kaldırma ayrı eylemlerdir; parola penceresi hangisinin istendiğini söyler.
- `helpers-import` yalnız **yayındaki depoyu imzalayan anahtarla** imzalanmış dosyaları kabul eder. pacman anahtarlığı dağıtım paketçilerine de güvendiği için geçerli imza tek başına yetmez. Anahtarı bilerek değiştirdiğinizde depoyu bir kez kendi uçbiriminizden, `tools/setup_signed_helpers.py` çıktısındaki `sudo` komutuyla yenileyin.
- `packaging/PKGBUILD` içindeki sürüm kurulu olandan büyük olmalıdır; eski sürüm geçerli imzayla da geri kurulmaz.
- Ön-denetim aşamasında durdurulan işlemlerde sistem değişikliği yapılmadığı için Snapper anlık görüntüsü oluşturulmaz; gerçek Polkit onaylı kurulum/güncellemede Snapper ön-anlık görüntüsü (`/etc/snapper/configs/root`) zincire dahildir.

## İmzalı `yaver-local` Deposunu Hazırlama ve Doğrulama

Güncel kurulum komutlarını yazdırmak için:

```bash
python3 tools/build_signed_helper_repo.py --print-bootstrap-steps
```

1. **İmzalı paket ve depo veritabanını oluşturun:**
   ```bash
   python3 tools/build_signed_helper_repo.py --output-repo /tmp/yaver-repo-stage --gpg-key <GPG_PARMAK_IZI>
   ```
2. **Depo ve paket imzalarını bağımsız doğrulayın:**
   ```bash
   python3 tools/build_signed_helper_repo.py --verify-repo /tmp/yaver-repo-stage
   ```
3. **Genel GPG anahtarını `pacman-key` içine ekleyin ve yerel olarak güvenin:**
   ```bash
   gpg --armor --export <GPG_PARMAK_IZI> > /tmp/yaver-owner.pub
   sudo pacman-key --add /tmp/yaver-owner.pub
   sudo pacman-key --lsign-key <GPG_PARMAK_IZI>
   ```
4. **Root sahipli `/var/lib/yaver-repo` dizinine yerleştirin ve `/etc/pacman.conf` sonuna ekleyin:**
   ```ini
   [yaver-local]
   SigLevel = Required
   Server = file:///var/lib/yaver-repo
   ```
5. **Kurulum, güncelleme, yeniden kurulum ve geri alma:**
   - Kurulum / güncelleme: `sudo pacman -Sy yaver-linux-helpers` (veya Yaver Ayarlar ekranındaki *Yetkili yardımcıları güncelle* düğmesi).
   - Yeniden kurulum: `sudo pacman -S yaver-linux-helpers`.
   - Geri alma: Snapper ön-anlık görüntüsü veya önceki imzalı sürüm paketi üzerinden `pacman -U`.

## Eski Jarvis Yardımcılarından Geçiş

Sistemde eski `/usr/lib/jarvis-linux/` yardımcıları ve `jarvis-guardian-access.service` çalışıyorsa, Muhafız yeni `yaver-muhafiz-erisim.service` kurulana kadar root sahipli eski erişim izleyicisiyle güvenli biçimde birlikte çalışır ve yükseltme durumunu şeffaf biçimde bildirir.
