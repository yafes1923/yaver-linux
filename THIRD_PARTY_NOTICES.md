# Üçüncü Taraf Yazılım ve Lisans Bildirimleri

Yaver Linux (**GPL-3.0-or-later**) aşağıdaki açık kaynak bileşen ve kütüphaneleri kullanır veya isteğe bağlı olarak destekler. Bütün bağımlılıkların lisansları GPL-3.0 ile uyumludur.

| Bileşen | Kullanım Alanı | Lisans | Not |
|---|---|---|---|
| PySide6 / Qt 6 | Masaüstü arayüzü (QML/Qt Quick) | LGPL-3.0 / GPL-3.0 | Dinamik bağlantı |
| psutil | Sistem kaynak ve süreç ölçümü | BSD-3-Clause | — |
| faster-whisper | Yerel çevrimdışı konuşma tanıma (STT) | MIT | Model dosyaları çalışma zamanında indirilir |
| Silero VAD v6 | Yerel konuşma etkinliği algılama (VAD) | MIT | — |
| piper-tts | Yerel çevrimdışı Türkçe ses sentezi (TTS) | MIT | Ses modelleri çalışma zamanında indirilir |
| onnxruntime | Yerel ONNX çıkarım motoru | MIT | — |
| numpy | Sayısal ses/sinyal işleme | BSD-3-Clause | — |
| PyAV (`av`) | Ses/video işleme | BSD-3-Clause | Sistem `ffmpeg` ile |
| yara-x | Muhafız kötü amaçlı yazılım tarama motoru | BSD-3-Clause | — |
| Playwright | İzole tarayıcı ve yerel taslak önizleme | Apache-2.0 | — |
| RapidOCR | Yerel ekran metni tanıma (OCR) | Apache-2.0 | — |
| Pillow | Görüntü işleme | MIT-CMU | — |
| trafilatura | Web sayfası metin ayıklama | Apache-2.0 | — |
| computer-use-linux | AT-SPI ve Wayland masaüstü denetimi (MCP) | MIT / Apache-2.0 | Sürümlü yerel ikili olarak yönetilir |
| Bubblewrap (`bwrap`) | Kum havuzu yalıtımı | LGPL-2.0-or-later | Sistem paketi |
| ClamAV | İsteğe bağlı virüs imza taraması | GPL-2.0 | Sistem paketi |

## Dağıtılmayan / Hariç Tutulan İçerikler

- **openWakeWord `hey_jarvis_v0.1.onnx` (CC BY-NC-SA 4.0):** Ticari olmayan (NC) kısıtlaması GPL-3.0 açık kaynak dağıtımıyla uyumsuz olduğu için Yaver Linux deposuna **dahil edilmemiştir** ve varsayılan uyandırma motoru olarak **kullanılmaz**. Yaver Linux, `"Yaver uyan"` uyandırma komutu için MIT lisanslı Silero VAD v6 + yerel `faster-whisper` kısa doğrulama altyapısını kullanır.
- **Özel görseller ve eski referans ekran görüntüleri:** Kişisel veri veya üçüncü taraf hakları içerebilecek eski ekran görüntüleri açık kaynak depoya dahil edilmemiştir. Yaver Linux uygulama ve sistem tepsisi simgeleri (`assets/yaver-linux.svg`, `src/yaver_linux/assets/yaver-tray-active.svg`) proje için özgün olarak üretilmiştir (GPL-3.0-or-later).
