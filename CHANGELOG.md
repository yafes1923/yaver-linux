# Değişiklik Günlüğü (CHANGELOG)

Bu dosya [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/) düzenini ve [Semantik Sürümleme (`vX.Y.Z`)](https://semver.org/lang/tr/) kurallarını izler.

## [Yayınlanmadı]

> `v1.0.0` kararlı sürüm hazırlığı aşamasındadır; Ed25519 güven kökü açık anahtarı yerleştirilip sahip onayıyla etiketlendiğinde sürüm notları yayımlanacaktır.

### Doğrulanan Temel Özellikler
- KDE Plasma 6 (Wayland) için tamamen Türkçe PySide6 / Qt 6 arayüzü (10 ekran, 3 tema) ve çoklu DPI Lanczos simge/sistem tepsisi desteği (`16×16`–`512×512` + `@2` HiDPI).
- Kullanıcı alanında `sudo` gerektirmeyen `./kur.sh`, geri alma yedekli `--guncelle`, `--geri-al` ve `./kaldir.sh`.
- Muhafız V2 (`yaver-muhafiz.service`) ve Zamanlayıcı (`yaver-zamanlayici.timer`) kullanıcı servisleri; genişletilmiş kapsam tarayıcısı (`extended-coverage.json`), OSV v2 / CISA KEV doğrulaması, tarayıcı yükseltme yanlış-alarm uzlaştırması ve pano gizliliği koruması.
- Bilgisayar Kontrolü V2/V3 (`kwin_native.py`, PipeWire uyarlanabilir akış, fare imleci bağlamı ve etkileşimli ekran öğretimi).
- İsteğe bağlı ücretsiz OpenRouter (`:free`) desteği (`max_price: 0`, `data_collection: "deny"`, risk/görev uygunluk sınırı, döngüsüz güvenilir sağlayıcıya geri dönüş) ve yerel kota/bekleme defteri (`quota_state.py`, `quota_wait.py`).
- Öğrenme Merkezi prosedür öğrenimi (`learning/procedures.py`), oyun modu kaynak koruması (`workload_state.py`, `config_guard.py`), video araştırması, belge dönüştürme ve güncelleme sürüm notu özeti.
- KWallet / Secret Service anahtar saklama, Bubblewrap kum havuzu, Polkit ve Ed25519 sürüm imza doğrulama altyapısı.

### Hazırlanan Finalizasyon Düzeltmeleri
- GitHub Actions `ci.yml` ve `release.yml` Node.js 24 (`@v6`) uyumu, geçerli test listesi ve `Pillow` çekirdek bağımlılığı düzeltmesi.
- `THIRD_PARTY_NOTICES.md` içinde `piper-tts` (`GPL-3.0-or-later`), `tr_TR-dfki-medium` (`CC BY-NC-SA 4.0`), `pocket-tts-turkish` ve `YARA-Forge` lisans bildirimleri.
- `packaging/PKGBUILD` SPDX lisans alanı (`GPL-3.0-or-later`), `pyproject.toml` Python 3.12+ hizalaması ve `--with-pocket` (`pocket-tts-turkish`) paket uyumu düzeltmesi.
