# Yaver Linux Sürüm Hazırlama ve Yayınlama Rehberi

Bu rehber, yeni bir kararlı Yaver Linux sürümünü (`X.Y.Z`) güvenli şekilde hazırlayıp kendi açık onayınızla GitHub Releases üzerinde yayınlamanız için gereken kısa adımları anlatır.

---

## Güvenlik Kuralları

- **İmzalama anahtarı yoksa sürüm oluşturulmaz.** GitHub Actions (`release.yml`), `YAVER_RELEASE_SIGNING_KEY` sırrı veya `src/yaver_linux/release_trust_root.py` içindeki açık anahtar boşsa işlemi otomatik olarak durdurur.
- **Özel anahtar (`.pem`) asla depoya eklenmez.** Her zaman depo dışında (ör. `~/.config/yaver-release-keys/`) ve GitHub Secrets içinde tutulur.
- **Sürüm otomatik yayınlanmaz.** İş akışı her zaman **taslak (Draft)** GitHub Release oluşturur. Kullanıcılar yalnızca siz **Publish release** düğmesine bastığınızda güncelleme bildirimi alır.
- **Her `main` commit'i güncelleme değildir.** Yalnızca kararlı `X.Y.Z` sürümleri ve Ed25519 imzalı manifestosu bulunan yayınlar dağıtılır.

---

## 1. Tek Seferlik Kurulum (İlk Sürümden Önce)

1. Depo dışında Ed25519 anahtar çifti oluşturun:
   ```bash
   python3 tools/prepare_release.py --generate-keypair --key-dir ~/.config/yaver-release-keys
   ```
2. `yaver-release-public.pem` içeriğini `src/yaver_linux/release_trust_root.py` içindeki `TRUSTED_RELEASE_PUBLIC_KEYS` sözlüğüne ekleyin.
3. GitHub depo ayarlarında **Settings → Secrets and variables → Actions** bölümüne şu sırları ekleyin:
   - `YAVER_RELEASE_SIGNING_KEY`: `yaver-release-private.pem` dosyasının tam içeriği.
   - `YAVER_RELEASE_PUBLIC_KEY` (isteğe bağlı doğrulama): `yaver-release-public.pem` dosyasının tam içeriği.

---

## 2. Yeni Sürüm Hazırlama

1. **Sürüm numarasını tek yerden eşitleyin:**
   `pyproject.toml` ve `src/yaver_linux/__init__.py` dosyalarını birlikte günceller:
   ```bash
   python3 tools/yaver_release_pipeline.py --bump-app-version 0.2.0
   ```
   > Not: `release.yml`, istenen sürüm numarasının bu iki dosyayla birebir aynı olmasını zorunlu denetler.

2. **Türkçe değişiklik notlarını yazın:**
   `CHANGELOG.md` dosyasında `## [Yayınlanmadı]` maddelerini yeni sürüm başlığı altına taşıyın:
   ```markdown
   ## [0.2.0] - 2026-12-22
   ### Eklenenler
   - Yeni kararlı sürüm için KDE bildirim akışı.
   ```

3. **Yerelde gizlilik ve paket kontrolünü çalıştırın (isteğe bağlı ama önerilir):**
   ```bash
   python -m build --sdist --wheel --outdir dist .
   python tools/audit_distribution.py --git --sdist dist/*.tar.gz --wheel dist/*.whl
   ```

4. **Değişiklikleri kaydedip `main` dalına gönderin ve CI'ın yeşil olduğunu görün:**
   ```bash
   git add pyproject.toml src/yaver_linux/__init__.py CHANGELOG.md
   git commit -m "chore: sürüm 0.2.0 hazırlığı"
   git push origin main
   ```

---

## 3. Taslak GitHub Release Oluşturma

İki yoldan birini seçin:

- **Önerilen (GitHub Arayüzü):**
  1. GitHub'da **Actions → Yaver Linux Kararlı Sürüm Hazırlama → Run workflow** açın.
  2. `version` (ör. `0.2.0`), `update_level` (`normal` / `important` / `mandatory`) ve kısa Türkçe `notes_tr` alanlarını doldurun.
  3. `draft_release` kutusunu işaretli bırakıp çalıştırın.
- **Etiket ile:**
  `git tag v0.2.0 && git push origin v0.2.0` gönderildiğinde de aynı iş akışı çalışır ve Türkçe notları `CHANGELOG.md` içindeki `## [0.2.0]` bölümünden otomatik alır.

İş akışı sırasıyla şunları doğrular ve üretir:
- `YAVER_RELEASE_SIGNING_KEY` ve güven kökü ön-denetimi (yoksa durur)
- Sürüm numarası tutarlılığı (`tag/input == __init__.py == pyproject.toml`)
- Çekirdek güncelleme, bildirim, paketleme ve güvenlik testleri
- `sdist`/`wheel` derlemesi ve `tools/audit_distribution.py` gizlilik/dağıtım denetimi
- `.tar.gz` kaynak paketi, CycloneDX SBOM, `SHA256SUMS.txt` ve Ed25519 imzalı manifesto (`yaver-release-manifest.json` + `.sig`)
- **Taslak (Draft)** GitHub Release

---

## 4. Yayınlama (Açık Onayınızla)

1. GitHub → **Releases** sayfasında oluşturulan taslağı açın.
2. Sürüm numarasını, Türkçe değişiklik notlarını ve ekli dosyaları (`yaver-release-manifest.json`, `.sig`, `.tar.gz`, `SHA256SUMS.txt`, SBOM) kontrol edin.
3. Hazır olduğunuzda **Publish release** düğmesine tıklayın.

Yayınlandıktan sonra Yaver Linux (açıkken veya kapalıyken mevcut Muhafız servisi üzerinden) yeni imzalı sürümü otomatik algılar, sürüm numarası ve yeniliklerle tek bir KDE bildirimi gösterir.

---

## Yerelde İmzalı Paket Üretmek İsterseniz

```bash
python3 tools/prepare_release.py \
  --version 0.2.0 \
  --level normal \
  --notes-file notlar-tr.md \
  --private-key ~/.config/yaver-release-keys/yaver-release-private.pem \
  --public-key ~/.config/yaver-release-keys/yaver-release-public.pem
```

Bu komut gerçek `git tag` veya GitHub Release oluşturmaz; yalnızca yüklemeye hazır imzalı dosyaları üretir.
