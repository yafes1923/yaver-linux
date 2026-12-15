# Yaver Linux — Geliştirici Sürüm Yayınlama Rehberi

Yaver Linux, her `main` commit'ini kullanıcılara otomatik dağıtmaz; yalnızca açıkça hazırlanan, **Semantik Sürüm (`X.Y.Z`)** kurallarına uygun ve **Ed25519 kriptografik imzalı** kararlı GitHub Releases paketleri dağıtılır.

## 1. Tek Seferlik İmza Anahtarı Oluşturma (Depo Dışında)

Özel imza anahtarı **hiçbir zaman Git deposuna eklenmez**:

```bash
python3 tools/prepare_release.py --generate-keypair --key-dir ~/.config/yaver-release-keys
```

- Üretilen **açık anahtarı** (`yaver-release-public.pem`) `src/yaver_linux/release_trust_root.py` içindeki `TRUSTED_RELEASE_PUBLIC_KEYS` güven köküne yerleştirin (güncelleme sunucusundan bağımsız güven kökü).
- Üretilen **özel anahtarı** (`yaver-release-private.pem`, `0600`) yalnızca kendi yerel güvenli kasanızda ve isterseniz GitHub Actions sırrı (`YAVER_RELEASE_SIGNING_KEY`) olarak saklayın.

## 2. Tek Komutla İmzalı Sürüm Paketi ve CycloneDX SBOM Hazırlama

Güncelleme türünü seçerek (`normal`, `important` veya `mandatory`) sürüm paketini yerel olarak hazırlayıp doğrulayın:

```bash
python3 tools/prepare_release.py \
  --version 1.0.0 \
  --level normal \
  --notes-file docs/release-notes-1.0.0.md \
  --private-key ~/.config/yaver-release-keys/yaver-release-private.pem \
  --public-key ~/.config/yaver-release-keys/yaver-release-public.pem
```

Bu komut `.dev/release-staging/v1.0.0/` altında şunları üretir ve imzayı hemen öz-doğrular:

- `yaver-linux-1.0.0.tar.gz` — temiz kaynak paketi (`.git`, `.runtime`, `.dev`, `.venv` ve sırlar hariç)
- `yaver-linux-1.0.0-sbom.cdx.json` — CycloneDX 1.5 yazılım malzeme listesi (SBOM)
- `yaver-release-manifest.json` + `yaver-release-manifest.json.sig` — Türkçe sürüm notları, güncelleme türü, SHA-256 ve Ed25519 imzası
- `SHA256SUMS.txt` — tüm sürüm çıktılarının SHA-256 doğrulama özetleri

> Araç otomatik olarak `git tag` veya gerçek GitHub Release oluşturmaz; çıktıları inceledikten sonra onayınızla yayınlarsınız.

## 3. GitHub Releases veya GitHub Actions ile Yayınlama

- **GitHub Actions (önerilen):** `.github/workflows/release.yml` iş akışını **Actions → Yaver Linux Kararlı Sürüm Hazırlama → Run workflow** üzerinden sürüm numarası, güncelleme türü (`normal` / `important` / `mandatory`) ve Türkçe sürüm notlarıyla tetikleyin; iş akışı testleri çalıştırır, SBOM ve imzalı manifestoyu üretir ve incelemeniz için taslak (draft) GitHub Release hazırlar.
- **Manuel `gh` CLI:** Çıktıları doğruladıktan sonra:

```bash
gh release create v1.0.0 .dev/release-staging/v1.0.0/* --title "Yaver Linux v1.0.0" --notes-file docs/release-notes-1.0.0.md
```
