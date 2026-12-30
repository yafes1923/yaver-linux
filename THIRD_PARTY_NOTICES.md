# Üçüncü Taraf Yazılım ve Lisans Bildirimleri

Yaver Linux (**GPL-3.0-or-later**) aşağıdaki açık kaynak bileşen ve kütüphaneleri kullanır veya isteğe bağlı olarak destekler. Bütün dağıtım bağımlılıkları GPL-3.0 ile uyumludur.

> Son doğrulama: 20 Aralık 2026 (kurulu `.venv` paket metadatası ve resmî upstream depolarıyla karşılaştırıldı).

## Python ve Sistem Bileşenleri

| Bileşen | Kullanım Alanı | Doğrulanan Lisans | Not |
|---|---|---|---|
| PySide6 / Qt 6 | Masaüstü arayüzü (QML / Qt Quick) | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | Dinamik bağlantı |
| psutil | Sistem kaynak ve süreç ölçümü | BSD-3-Clause | — |
| Pillow | Görüntü işleme ve medya araçları | MIT-CMU | — |
| packaging | Python sürüm/gereksinim ayrıştırma | Apache-2.0 OR BSD-2-Clause | — |
| faster-whisper | Yerel çevrimdışı konuşma tanıma (STT) | MIT | Model dosyaları çalışma zamanında indirilir |
| ctranslate2 | `faster-whisper` çıkarım motoru | MIT | Dolaylı bağımlılık |
| tokenizers | Metin parçalama | Apache-2.0 | Dolaylı bağımlılık |
| huggingface-hub | İsteğe bağlı model indirme | Apache-2.0 | — |
| Silero VAD (`snakers4/silero-vad`) | Yerel konuşma etkinliği algılama (VAD) | MIT | — |
| piper-tts (`OHF-Voice/piper1-gpl`) | Yerel çevrimdışı Türkçe ses sentezi (TTS) motoru | **GPL-3.0-or-later** | 1.9.2 kurulu metadatası ve PyPI/OHF-Voice doğrulaması |
| pocket-tts *(isteğe bağlı)* | Ayrı Python 3.12 ses ortamı TTS temel motoru | CC-BY-4.0 / Apache-2.0 | Yalnız `./kur.sh --with-pocket` ile ayrı sanal ortama kurulur |
| pocket-tts-turkish *(isteğe bağlı)* | Türkçe Pocket TTS sarmalayıcı paketi (`pocket_tts_turkish`) | Apache-2.0 (kod) / CC-BY-4.0 (model) | `pocket-tts<3.4,>=3.1` gerektirir; çalışma zamanında model indirilir |
| google-cloud-texttospeech *(isteğe bağlı)* | Google Cloud Chirp 3 HD TTS entegrasyonu | Apache-2.0 | Yalnız kendi Cloud hizmet hesabı ile aylık yerel karakter tavanı altında kullanılır |
| onnxruntime | Yerel ONNX çıkarım motoru | MIT | — |
| numpy | Sayısal ses/sinyal işleme | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | — |
| PyAV (`av`) | Ses/video işleme | BSD-3-Clause | Sistem `ffmpeg` ile |
| yara-x | Muhafız kötü amaçlı yazılım tarama motoru | BSD-3-Clause | — |
| YARA-Forge (`YARAHQ/yara-forge`) | Muhafız kural paketleri | GPL-3.0 *(depo)* | Her kural seti kendi üst lisansını korur (`Elastic License 2.0` paketlerden hariç tutulur) |
| cryptography *(isteğe bağlı)* | Muhafız kural paketi Ed25519 imza doğrulaması | Apache-2.0 OR BSD-3-Clause | — |
| Playwright | İzole tarayıcı ve yerel taslak önizleme | Apache-2.0 | — |
| RapidOCR | Yerel ekran metni tanıma (OCR) | Apache-2.0 | — |
| trafilatura | Web sayfası metin ayıklama | Apache-2.0 | — |
| requests | HTTP istemcisi | Apache-2.0 | Dolaylı bağımlılık |
| computer-use-linux (`agent-sh/computer-use-linux`) | AT-SPI ve Wayland masaüstü denetimi (MCP) | MIT | Sürümlü yerel ikili; kendi reposunda uyarlanmış Apache-2.0 bildirimleri yer alır |
| Rust paketleri: `libc`, `serde_json`, `serde_core`, `itoa`, `memchr`, `zmij`, `jpeg-encoder` | MK v1 çekirdeği (`tools/mk1/ikili/` içinde derlenmiş olarak) | MIT / Apache-2.0 / Unlicense; `jpeg-encoder` ayrıca IJG | Sürümler `tools/mk1/rust/Cargo.lock` içinde |
| Bubblewrap (`bwrap`) | Kum havuzu yalıtımı | LGPL-2.0-or-later | Sistem paketi |
| ClamAV | İsteğe bağlı virüs imza taraması | GPL-2.0 | Sistem paketi; ayrı süreç/CLI olarak çağrılır |

## Çalışma Zamanında İndirilen Modeller (Depoda Dağıtılmaz)

| Model | Kaynak | Lisans | Önemli Not |
|---|---|---|---|
| `tr_TR-dfki-medium` (Piper Türkçe ses) | `rhasspy/piper-voices` (DFKI OT veri seti) | **CC BY-NC-SA 4.0** | **Ticari olmayan (NC) ve Aynı Lisansla Paylaş (SA)** koşullarına tabidir. Depoya dahil edilmemiştir; kullanıcı tarafından çalışma zamanında indirilir. |
| `Systran/faster-whisper-base` (STT) | Hugging Face | MIT | Depoya dahil edilmemiştir; çalışma zamanında indirilir. |
| `wite-tech/pocket-tts-turkish` *(isteğe bağlı)* | Hugging Face | CC-BY-4.0 | Yalnız isteğe bağlı Pocket TTS kullanıldığında yerel önbellekten okunur; depoya dahil değildir. |

## Fikir / Tasarım Atıfları (Kod Kopyalanmadan Yeniden Yazıldı)

- **OpenUltron (OpenJarvis türevi)** — Apache-2.0 (`github.com/codeWithNitish01/OpenUltron`): Dokuz hazır becerinin iş fikri, kontrol devralma ve cümle bazlı seslendirme yaklaşımı. Kod kopyalanmadı; Yaver araçları için yeniden yazıldı.
- **Freefall (`67d3757`)** — MIT, © 2026 Freefall contributors (`github.com/walidboulanouar/freefall`): Sessizlik beklenirken yazıya dökme ve görünmez karakterli düğme adlarını temizleme yaklaşımı. Ayrıca: anlık tarayıcı komutları (`instant.py`), okunduktan sonra değişen öğeye basmama (`elements.py`, `stale_target`) ve uygulamaya özel notlar (`app_notes.py`) fikirleri Yaver için yeniden yazıldı; kaynak kod kopyalanmadı.

## Dağıtılmayan / Hariç Tutulan İçerikler

- **openWakeWord `hey_jarvis_v0.1.onnx` (CC BY-NC-SA 4.0):** Ticari olmayan (NC) kısıtlaması GPL-3.0 açık kaynak dağıtımıyla uyumsuz olduğu için Yaver Linux deposuna **dahil edilmemiştir** ve varsayılan uyandırma motoru olarak **kullanılmaz**. Yaver Linux, `"Yaver uyan"` uyandırma komutu için MIT lisanslı Silero VAD v6 + yerel `faster-whisper` kısa doğrulama altyapısını kullanır.
- **Özel görseller ve eski referans ekran görüntüleri:** Kişisel veri veya üçüncü taraf hakları içerebilecek eski görseller açık kaynak depoya dahil edilmemiştir. Yaver Linux uygulama simgeleri (`assets/yaver-linux.png`, `assets/yaver-linux.svg`, `src/yaver_linux/assets/yaver-tray-active.svg`) ve prosedürel yüz dokusu (`src/yaver_linux/assets/yaver-face-constellation.png`) proje için özgün olarak üretilmiştir (GPL-3.0-or-later).
