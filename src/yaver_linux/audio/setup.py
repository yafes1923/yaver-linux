"""Reviewable manual setup; the application never executes these commands."""
SETUP_INSTRUCTIONS = '''Yerel kurulum (önce boyutları ve lisansları kabul et):

Whisper base: çok dilli, MIT, yaklaşık 150 MB.
Piper tr_TR-dfki-medium: Türkçe, erkek DFKI OT veri kaynağı, CC BY-NC-SA 4.0, yaklaşık 63,2 MB; motor GPL-3.0.
Bağımlılıklar hariç en az 250 MB alan; Python paketleri ek alan kullanır.
Hedef: proje içindeki .models klasörü. Sistem paketi veya sudo gerekmez.
Proje dizininde kendin çalıştır:
```sh
.venv/bin/python -m pip install '.[voice]'
```

```sh
.venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-base', local_dir='.models/faster-whisper-base')"
```

```sh
.venv/bin/python -m piper.download_voices tr_TR-dfki-medium --download-dir .models
```
Ardından ‘Kurulumu denetle’ ile dosyaları bul, ‘Ses örneği dinle’ ve ‘Bas-konuş’ ile doğrula.
Python sürümün için hazır paket yoksa sistem Python'unu değiştirme; kurulum hatasını tanılama raporuyla paylaş.
Oyuncu klonlama yoktur. Sesin doğallığı ve tok tınısı bu cihazda dinlenerek kabul edilmelidir.
Bu komutlar indirme yapar; uygulama komutları çalıştırmaz.'''
