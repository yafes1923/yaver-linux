"""What Settings says about the wake word. Kept apart so that showing it does not load the detector and numpy (0.29 s on a Celeron N3350)."""

WAKEWORD_SETUP_INFO_TR = (
    "Uyandırma komutu ('Yaver uyan') tamamen yerel ve çevrimdışıdır; varsayılan olarak kapalıdır.\n"
    "• Silero VAD v6 + yerel faster-whisper kısa konuşma doğrulaması kullanır (sıfır bulut maliyeti, ek ticari olmayan model yok).\n"
    "• Boştayken yalnızca yerel konuşma etkinliği (VAD) çalışır; konuşma algılandığında kısa yerel doğrulama yapılır.\n"
    "• Yaver konuşurken mikrofon yankı korumasıyla susturulur; kendi sesiyle tetiklenmez."
)
