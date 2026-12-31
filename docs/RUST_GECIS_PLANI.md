# Yaver Linux — Rust Çekirdek Mimarisi ve Fazlı Geçiş Planı (`yaver_core`)

**Durum:** R3 Faz 2 tamamlandı (`image_match` / `yaver_screen_find_patch` göçü)  
**Hedef Platform:** Linux x86_64 (genel SSE2 uyumlu derleme; sıfır harici çalışma zamanı bağımlılığı)

---

## 1. Mevcut `yaver_core` Mimarisi (`0.4.0-rust`)

`rust/yaver_core` sandığı, Python ana sürecinden `ctypes` üzerinden çağrılan, `cdylib` (`libyaver_core.so`) ve `rlib` olarak derlenen bağımsız C-ABI çekirdeğidir. Yalnızca `libc` ve `serde_json` (`default-features = false, features = ["std"]`) bağımlılıklarını kullanır; release profilinde `opt-level = 3`, `lto = true`, `codegen-units = 1`, `strip = true`, `panic = "abort"` ile derlenir.

### 1.1 Modül Haritası (10 Kaynak Dosyası)

| # | Dosya (`rust/yaver_core/src/`) | Sorumluluk Alanı | Başlıca C-ABI Uçları |
|---:|---|---|---|
| 1 | `lib.rs` | C-ABI giriş noktaları, ham işaretçi sınır denetimi, `CString` bellek yönetimi | `yaver_core_version`, `yaver_free_str` |
| 2 | `typo.rs` | Türkçe harf katlama ve Damerau-Levenshtein düzenleme mesafesi | `yaver_fold_tr`, `yaver_damerau_levenshtein`, `yaver_effective_distance_json` |
| 3 | `ssrf.rs` | IPv4/IPv6 normalleştirme, gizli/gömülü IP ve bulut metadata engelleme | `yaver_ssrf_inspect_host`, `yaver_ssrf_classify_host` |
| 4 | `sensitive.rs` | Tek geçişli gizli bilgi ön taraması, Luhn / TCKN doğrulama ve PII maskeleme | `yaver_sensitive_fast_mask`, `yaver_luhn_valid`, `yaver_tckn_valid`, `yaver_mask_personal` |
| 5 | `proc_scan.rs` | Alt süreçsiz `/proc` iş yükü ve `/sys` hwmon/GPU/bellek baskısı taraması | `yaver_scan_proc_workloads`, `yaver_read_hwmon_sensors`, `yaver_read_gpu_busy`, `yaver_read_mem_pressure` |
| 6 | `file_scan.rs` | Donanım SHA-NI destekli akan SHA-256, sihirli başlık ve Shannon entropisi | `yaver_inspect_file`, `yaver_inspect_file_ex`, `yaver_inspect_bytes`, `yaver_shannon_entropy` |
| 7 | `path_guard.rs` | `O_NOFOLLOW`/sembolik bağ güvenli sınır ve güvenilen yol/kimlik doğrulama | `yaver_path_is_credential`, `yaver_path_check_trusted`, `yaver_path_check_boundary` |
| 8 | `audit_ring.rs` | Atomik (`0o600`) halkalı JSONL günlük + SHA-256 zinciri ve ALPM ayrıştırıcı | `yaver_audit_append_jsonl`, `yaver_audit_verify_chain`, `yaver_audit_parse_alpm_log`, `yaver_audit_mask_mac`, `yaver_audit_strip_ansi_ctrl` |
| 9 | `screen_ops.rs` | Kare farkı kümeleme, kaydırma kestirimi, RGB imza ve ZNCC yama eşleme (`R3 Faz 2`) | `yaver_screen_changed_regions`, `yaver_screen_same_place`, `yaver_screen_scrolled_by`, `yaver_screen_rgb_different`, `yaver_screen_find_patch`, `yaver_screen_area_*` |
| 10 | `text_guard.rs` | Sıralı aynı-satır yakınlık tabanlı istem enjeksiyonu ve gizli yük tarayıcısı | `yaver_text_detect_injection`, `yaver_text_prescan_injection`, `yaver_text_is_secret_payload` |

### 1.2 FFI Sınırı, Bellek Güvenliği ve Geri Dönüş (`YAVER_DISABLE_RUST=1`)

- **Dinamik Yükleme ve Anında Geri Dönüş (`src/yaver_linux/_native.py`):**
  - `_load()` ortamda `YAVER_DISABLE_RUST` değeri `1/true/yes/on` ise kitaplığı hiç yüklemez (`error="disabled_by_env"`); kitaplık eksikse (`error="library_missing"`) veya yükleme başarısızsa tüm sarıcılar `None` döner ve çağıran Python modülü saf Python/NumPy uygulamasına düşer.
  - `reset_loader()` ve `status()` sözleşmeleri testlerde çalışma zamanı geçişini doğrular.
- **Yığın Bellek Sızıntısı Önlemi (`yaver_free_str` ve Opak Bağlamlar):**
  - Rust tarafından `CString::into_raw()` ile döndürülen her `*mut c_char`, `_take_str()` içindeki `try ... finally: lib.yaver_free_str(ptr)` bloğuyla istisna durumunda bile mutlaka serbest bırakılır. Gömülü NUL baytları `into_c_string()` içinde temizlenir.
  - `PatchArea` gibi yeniden kullanılan bağlamlar (`yaver_screen_area_new` / `yaver_screen_area_free`) Python'da `close()` ve `__del__` içinde kendi serbest bırakma işlev işaretçisiyle kapatılır; böylece `reset_loader()` sonrası bile sızıntı oluşmaz.
- **Sıfır Kopya İşaretçi ve Hizalama Güvenliği:**
  - `_contig_u8_ptr` ve `_contig_f32_ptr` bitişik (`C_CONTIGUOUS`) NumPy dizilerini kopyasız geçirir ve C çağrısı süresince Python referansını canlı tutar.
  - Rust tarafında `f32_slice_from_raw` boş işaretçi, sıfır uzunluk ve `align_of::<f32>()` hizalamasını denetler; `NaN`/`Inf` ve boyut taşmaları (`checked_mul`) reddedilir.
- **Derleme ve Paketleme Bütünlüğü (`tools/build_rust_core.py`):**
  - Varsayılan olarak `/tmp/yaver_rust_target` altında derler ve `finally:` bloğunda `/tmp` hedef dizinini otomatik temizler (kök dosya sistemi ve `/tmp` şişirilmez).
  - Derleme öncesi `cargo test --offline --lib` koşar; çıktı `src/yaver_linux/_native/x86_64/libyaver_core.so` (**809,8 KiB**, bütçe sınırı `< 1,5 MiB`) ve kaynak SHA-256 özeti `KAYNAK` dosyası `tools/audit_distribution.py --git` ile doğrulanır.

---

## 2. R3 Faz 2: `image_match` (`yaver_screen_find_patch`) Göçü ve Sonuçları

### 2.1 Tasarım Özeti

`src/yaver_linux/agent/image_match.py` içindeki `visible_in(picture, screenshot)` ve `_Area.best(part)` sıcak yolu, kaba aramada 50+ adet iki boyutlu FFT ve ince aramada aday çevresi korelasyonları nedeniyle saf Python/NumPy'da tek çağrı başına ~1,8–2,1 sn harcıyordu.

Rust tarafında (`screen_ops.rs` + `lib.rs`) harici crate eklemeden şunlar gerçekleştirildi:
1. **Karma Tabanlı `(2, 3, 4, 5)` Stockham 2B Gerçek FFT + 4 Sütunlu SoA (`C32x4`) SIMD:** Kaba aramada `(800 × 720)` gibi düzgün boyutlar kullanılır; sütun FFT'leri `C32x4` (SSE2 4-şeritli vektörleşmeye uygun) düzenle L1/L2 önbellekte ileri-çarpım-ters şeklinde tek geçişte işlenir.
2. **İntegral Görüntü Tabanlı ZNCC ve `sqrt`-Siz İç Döngü:** `sums` ve `squares` ön-toplam tabloları `f64` hassasiyetinde hesaplanır; `win_var = max(box_sq - box_sum² / N, N)` korunur ve pozitif korelasyonlar için `(corr² / win_var)` karşılaştırılarak iç döngüdeki ~90.000 `sqrt` çağrısı tek final `sqrt` çağrısına indirilir.
3. **Uyarlanabilir Uzaysal/FFT ve Çok Çekirdekli Toplu Arama:** Küçük arama uzayları (`out_h * out_w * part_area <= 2_500_000`) doğrudan uzaysal nokta çarpımla çözülür; `yaver_screen_area_best_batch` ise `std::thread::scope` (`min(çekirdek, 4)`) ile kaba arama yamalarını paralel işler.
4. **Sınır ve Sağlamlık Korumaları:** Sıfır varyans (`part_std < 2.0`), taşan yama boyutları (`(0.0, 0, 0)`), `NaN`/`Inf` girdiler ve hizasız/boş diziler güvenle ele alınır.

### 2.2 Öncesi / Sonrası Ölçüm ve Eşdeğerlik (Parity) Sonuçları

Ölçüm ortamı: `Intel(R) Celeron(R) CPU N3350` (2 çekirdek, SSE2/SSE4.1), `PYTHONDONTWRITEBYTECODE=1`, `QT_QPA_PLATFORM=offscreen`, 3 tekrarın minimumu:

| İş Yükü | Python (`YAVER_DISABLE_RUST=1`) | Rust (`YAVER_DISABLE_RUST=0`) | Hızlanma | Sonuç Eşdeğerliği |
|---|---:|---:|---:|---|
| `_Area.__init__(400×360)` | 27,53 ms | **13,33 ms** | **2,07×** | Tam eşleşme |
| `_Area.best(80×100)` | 31,26 ms | **15,76 ms** | **1,98×** | `score=1.0000`, `(90, 120)` |
| `visible_in[muhafiz_match]` | 1.784,37 ms | **566,14 ms** | **3,15×** | `True == True` |
| `visible_in[orb_match]` | 1.828,80 ms | **582,57 ms** | **3,14×** | `True == True` |
| `visible_in[muhafiz_mismatch_settings]` | 2.054,21 ms | **787,10 ms** | **2,61×** | `False == False` |
| `visible_in[muhafiz_mismatch_blank]` | 2.092,63 ms | **828,41 ms** | **2,53×** | `False == False` |
| `visible_in[r3_match]` | 180,87 ms | **73,63 ms** | **2,46×** | `True == True` |
| `visible_in[r3_mismatch]` | 357,61 ms | **212,65 ms** | **1,68×** | `False == False` |

Doğrulanan testler:
- `cargo test --offline --lib`: **21/21** geçti (`test_find_patch_and_patch_area_spatial_and_fft_parity`, `test_find_patch_edge_cases_and_guards` dahil).
- `test_rust_core_r1`, `test_performance_r3`, `test_pasted_picture_dec22` ve `tools/audit_distribution.py --git`: tümü geçti.

---

## 3. Fazlı Geçiş Planı (Faz 3 ve Faz 4)

### Faz 3 — Masaüstü Kontrol Motoru (`tools/mk1/yk/goz.py`)

`tools/mk1/yk/goz.py`, erişilebilirlik (AT-SPI) ve KWin pencere ağacını her adımda tarayıp metinleştirir (`Ekran.yazi`, `anlat`), kök pencereleri puanlar (`Goz.bak`) ve öge adına göre arama yapar (`bul`).

1. **Ortak Türkçe Katlama (`yaver_fold_tr` paylaşımı):**
   - `goz.sade()` işlevi `İ/I/ı` katlaması, NFC normalleştirme, `&` temizleme, boşluk sıkıştırma ve kenar kırpma yapar. Aynı kurallar `typo::fold_tr` (`yaver_fold_tr`) ile ortaklaştırılabilir (gerekirse noktalama davranışını koruyan `fold_mode` bayrağı ile `goz::sade` uyumu korunur).
2. **Ağaç Filtreleme, Sıralama ve Puanlama (`goz_filter_score`):**
   - `Goz.bak()` içindeki `_sirala()`, görünürlük/pencere-içi koordinat filtrelemesi (`icinde`), kök-pencere `puan()` eşleştirmesi ve `bul()` (tam eşleşme `0`, önek `2`, kelime sınırı `4`, içerme `6` + alan önceliği `k`) tek bir C-ABI geçişinde Rust'a alınabilir.
   - Bu aşamada Python'daki `Oge` veri sınıfı API'si korunur; `YAVER_DISABLE_RUST=1` olduğunda mevcut `sade()`, `_sirala()`, `bul()` Python yolu birebir çalışır.

### Faz 4 — Dosya Arama ve OCR Sıcak Döngüleri (`files.py`, `ocr.py`)

1. **`src/yaver_linux/agent/files.py`:**
   - `FileOperationService.find_files()` içindeki genişlik-öncelikli tarama (`near` / `bulky` kuyrukları, noktalı dizin atlama, `MAX_FIND_ENTRIES` ve süre sınırı) ve `_find_key()` Türkçe katlaması Rust `file_scan` modülüne taşınabilir (`path_guard` sınır kuralları korunarak).
   - `_file_sha256()` doğrudan mevcut donanım SHA-NI hızlandırmalı `yaver_inspect_file_ex(..., compute_sha256=True, compute_entropy=False)` sarıcısına bağlanarak Python 64 KiB okuma döngüsü kaldırılabilir.
2. **`src/yaver_linux/agent/ocr.py`:**
   - İzole OCR alt süreci (`_IsolatedRapidOcrClient`) ve `UntrustedContent` güvenlik sarmalaması aynen korunur.
   - `_ocr_cache_get`/`_ocr_cache_put` içindeki PNG baytlarının SHA-256 özetlemesi (`yaver_inspect_bytes(..., compute_sha256=True, compute_entropy=False)`), `LineMemory` kırpım karşılaştırmaları ve `extract_text_from_region` kutu koordinat dönüştürmeleri sıcak döngü adayıdır.

---

## 4. Zorunlu Kalite, Ölçüm ve Geri Dönüş Kuralları

Her yeni Rust geçiş fazında aşağıdaki kurallar tavizsiz uygulanır:
1. **Önce/Sonra Ölçüm Zorunluluğu:** Düzenleme öncesinde ve sonrasında `PYTHONDONTWRITEBYTECODE=1` ile aynı gerçek/sentetik veri setinde gecikme ve bellek ölçümü alınır; gerçek hızlanma kanıtlanmayan kod eklenmez.
2. **Çift Modlu Eşdeğerlik Testi:** `tests/test_rust_core_r1.py` (veya ilgili faz testi) içinde `YAVER_DISABLE_RUST=0` ve `YAVER_DISABLE_RUST=1` taze alt süreçlerde çalıştırılıp çıktıların birebir aynı olduğu doğrulanır.
3. **Kesintisiz Saf Python Geri Dönüşü:** `YAVER_DISABLE_RUST=1` veya `.so` eksikliğinde hiçbir özellik bozulmaz, istisna fırlatılmaz; tüm yeni C-ABI işlevleri `_native.py` üzerinden `None` dönüp Python yoluna devreder.
4. **Bağımlılık, Boyut ve Denetim Sınırları:** Yeni crate eklenmez (`Cargo.toml`/`Cargo.lock` sade kalır), derleme `/tmp` altında yapılıp temizlenir, `libyaver_core.so` `< 1,5 MiB` bütçesinde kalır, `KAYNAK` güncellenir ve `tools/audit_distribution.py --git` sıfır hatayla geçer.
