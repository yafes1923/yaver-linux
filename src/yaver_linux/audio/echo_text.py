"""Duyulan söz, Yaver'in o sırada sesli okuduğu metnin parçası mı? Yalnız metin karşılaştırması."""
from __future__ import annotations

from difflib import SequenceMatcher

PRE_ROLL_S = 0.5  # kayda konuşmadan önceki yarım saniye de eklenir
SPEAKER_TAIL_S = 0.3  # hoparlör ve oda yankısının sönmesi
ECHO_TAIL_S = 1.1  # okunan metinle eşleşen sözde kablosuz hoparlör gecikmesi de sayılır
KEPT_QUIET_S = 0.3  # kaydın sonunda bırakılan sessizlik; fazlası kırpılır (vad.py)
EARLY_WAIT_S = 0.4  # erken çözümlemeye giden kayıt bu kadar sessizlikten sonra gelir (vad.py)
READING_GAP_S = 15.0  # aynı yanıtın parçaları arasında olabilecek en uzun boşluk
SYNTHESIS_LEAD_S = 60.0  # metin, okunmaya başlamadan en çok bu kadar önce seslendirmeye verilir
_MAX_HEARD_WORDS = 40
_MAX_SPOKEN_WORDS = 700
_MATCH_SHARE = 0.65


_STOP_WORDS = frozenset("dur durdur sus kes yeter yapma vazgeç iptal bırak".split())
_STOP_COMPANIONS = frozenset(
    "tamam artık lütfen hadi yaver hey bir bi dakika hayır hemen şimdi et ol konuşma konuşmayı okuma okumayı sesini işlemi görevi".split())


def is_stop_request(text: str) -> bool:
    """Yalnız durdurma ve ret sözlerinden oluşan kısa söz ("tamam sus artık"). "Müziği durdur" bir komuttur, girmez."""
    words = text.replace("I", "ı").replace("İ", "i").lower().replace(",", " ").replace(".", " ").strip(" ?!").split()
    return 0 < len(words) <= 5 and any(w in _STOP_WORDS for w in words) and all(w in _STOP_WORDS | _STOP_COMPANIONS for w in words)


def _same_word(heard: str, spoken: str) -> bool:
    """Ses tanıma ekleri ve tek tük harfi yanlış yazabilir: "durdur" / "durdurmak"."""
    if heard == spoken:
        return True
    short, long = sorted((len(heard), len(spoken)))
    if short < 4:
        return False
    if heard.startswith(spoken) or spoken.startswith(heard):
        return short >= 5 or long <= 2 * short
    if long > 2 * short:
        return False
    matcher = SequenceMatcher(None, heard, spoken)
    return matcher.real_quick_ratio() >= 0.8 and matcher.quick_ratio() >= 0.8 and matcher.ratio() >= 0.8


def is_part_of_speech(heard: str, spoken: str) -> bool:
    """Sözün en az üçte ikisi, okunan metnin tek bir yerinde aynı sırayla geçiyor mu?"""
    words, text = heard.split()[:_MAX_HEARD_WORDS], spoken.split()[-_MAX_SPOKEN_WORDS:]
    if not words or not text:
        return False
    known = {(w, s) for w in set(words) for s in set(text) if _same_word(w, s)}
    if not known:
        return False
    # best[j]: metnin j. sözcüğünde biten en uzun sıralı eşleşme ve başladığı yer; pencere sözden iki sözcük uzundur.
    width, need = len(words) + 2, _MATCH_SHARE * len(words)
    spoken_words = {s for _, s in known}
    hits = [s in spoken_words for s in text]
    for start in (j for j, hit in enumerate(hits) if hit and sum(hits[j:j + width]) >= need):
        window = text[start:start + width]
        row = [0] * (len(window) + 1)
        for w in words:
            previous = 0
            for j, s in enumerate(window, start=1):
                kept = row[j]
                row[j] = previous + 1 if (w, s) in known else max(row[j], row[j - 1])
                previous = kept
        if row[-1] >= need:
            return True
    return False
