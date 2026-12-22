"""What the voice settings say about preparing speech; the text runs nothing itself."""
SETUP_INSTRUCTIONS = '''Ses bileşenleri normal kurulumda kendiliğinden hazırlanır. Eksikse:

1. Ayarlar → Genel → Kurulum sihirbazını aç → 2. adım (Uyumluluk).
2. ‘Normal kurulum’ altındaki ‘Eksikleri kur’ düğmesine bas.

İnen dosyalar (toplam yaklaşık 210 MB, SHA-256 ile doğrulanır, sudo gerekmez):
Whisper base: çok dilli konuşma tanıma, MIT, yaklaşık 148 MB.
Piper tr_TR-dfki-medium: Türkçe, erkek DFKI OT veri kaynağı, CC BY-NC-SA 4.0, yaklaşık 63 MB; motor GPL-3.0.

Aynı işi proje klasöründe tek komut da yapar:
```sh
./kur.sh --bilesen ses
```
Ardından ‘Ses örneği dinle’ ve ‘Bas-konuş’ ile doğrula. Kayıtların bu bilgisayardan çıkmaz.
Oyuncu klonlama yoktur. Sesin doğallığı ve tok tınısı bu cihazda dinlenerek kabul edilmelidir.'''
