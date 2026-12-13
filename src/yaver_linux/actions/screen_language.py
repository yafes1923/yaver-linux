"""Conservative local visual-intent grammar shared by typed and final STT input.

This classifies a *user request*, never grants access. Explicit display
references can ask for permission when sharing is off; deictic references
need the current sharing context. No model request or fuzzy command execution
is used for classification. The original question is always preserved.
"""
import re
import unicodedata


_ASCII = str.maketrans('çğıöşü', 'cgiosu')
# Finite, auditable STT/typing repairs, restricted to perception vocabulary.
# Do not fuzzy-match application names, paths, commands or arbitrary prose.
_REPAIRS = {
    'suan': 'simdi', 'suanda': 'simdi',
    'ekranmda': 'ekranimda', 'ekaranimda': 'ekranimda',
    'goruyosun': 'goruyorsun', 'goruyon': 'goruyorsun',
    'yaziyo': 'yaziyor', 'yaziyomu': 'yaziyor mu',
    'burda': 'burada', 'bi': 'bir',
    'burdaki': 'buradaki', 'nerdeyim': 'neredeyim', 'neredeym': 'neredeyim',
    'nerdeyiz': 'neredeyiz', 'ekrnimda': 'ekranimda',
}
_DISPLAY = {'ekran', 'ekrana', 'ekrani', 'ekranda', 'ekrandaki',
            'ekranim', 'ekranimi', 'ekranima', 'ekranimda', 'ekranimdaki'}
_WINDOW = {'pencereyi', 'pencereye', 'pencerede', 'penceredeki', 'pencere'}
_VISIBLE_OBJECT = re.compile(
    r'(?:sayfa|sekme|site|uygulama|pencere|tarayici)'
    r'(?:yi|ya|ye|da|de|daki|deki|dayim|deyim|dasin|desin|si|sinda|sinde|sindayim|sindeyim|lar|ler)?')
_META = re.compile(
    r'\b(?:cumle\w*|cevir\w*|tercume\w*|'
    r'demedim|soylemedim|desem|sorsam|sorusunu|kelimesi\w*)\b'
    r'|\bdiye\s+(?:sor\w*|yaz\w*|soyle\w*)')
_NEGATIVE = re.compile(
    r'\b(?:bakma|bakmadan|bakmayin|inceleme|incelemeden|incelemeyin|gonderme|gondermeden|gondermeyin|'
    r'paylasma|paylasmayin|okuma|okumayin|yorumlama|anlatma|'
    r'ozetleme|gorme|gorme\w*|istemiyorum|istemem|vazgec)\b'
    r'|\b(?:analiz|kontrol)\s+(?:etme|etmeyin)\b')
_INSPECT = re.compile(
    r'\b(?:bak|baksana|bakiver|bakar|bakabilir|bakabilirsen|'
    r'incele|incelesene|inceler|inceleyebilir|yorumla|yorumlasana|yorumlar|anlat|anlatsana|anlatir|'
    r'acikla|aciklasana|aciklar|oku|okusana|okur|okuyabilir|ozetle|ozetlesene|ozetler|ozetleyebilir)\b'
    r'|\b(?:kontrol|analiz)\s+(?:et|etsene|eder|edebilir|yap|yapar)\b')
_PERCEPTION = re.compile(r'\b(?:goruyorsun|goruyor|gorunuyor|gorebiliyor|yaziyor|gosteriyor)\b')
_CONTENT_QUESTION = re.compile(r'\b(?:ne|nedir|neler|neyin|neyi|neden|hangi|nerede|neredeyim|neredeyiz|nereye|nasil|mi|mu|misin|musun)\b')
_VISIBLE_STATE = re.compile(r'\b(?:var|acik|yaziyor|gorunuyor|goruyorsun|gorebiliyor|gosteriyor|uygulamadayim|penceredeyim|degisti|degismis|degisiklik|kaldi|oldu|geldi|cikti)\b')


_OPEN_TARGET = re.compile(
    r'\b\w+(?:sini|sunu|ini|unu|ni|nu|yi|yu|i|u)\s+(?:ac|acip|acar|acsana|acabilir|acar misin|acip da)\b'
    r'|\b(?:ac|acip|git|gidip|gir|girip)\s+(?:ve\s+)?(?:\w+\s+){0,3}(?:oku|incele|bak|ozetle|kontrol)\b'
    r'|\b\w+(?:a|e|ya|ye)\s+(?:git|gir|girip|gidip)\b')


def _normalized(text):
    value = unicodedata.normalize('NFKC', text).casefold().replace('i\u0307', 'i')
    value = value.translate(_ASCII)
    # Quoted examples are data. A direct request in another clause may remain.
    value = re.sub(r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’', ' ', value)
    value = re.sub(r"(?<!\w)'[^'\n]+'(?!\w)", ' ', value)
    value = re.sub(r'[^a-z0-9.!? ]+', ' ', value)
    value = re.sub(r'\bsu\s+(?:an|anda)\b', 'simdi', value)
    value = re.sub(r'[a-z0-9]+', lambda m: _REPAIRS.get(m[0], m[0]), value)
    return re.sub(r'\b(eder|edebilir|bakar|bakabilir|anlatir|aciklar|yorumlar|ozetler|okur|inceler)(misin|musun)\b', r'\1 \2', value)


def vision_intent(text, sharing=False, topic=False):
    if not isinstance(text, str):
        return None
    value = text.strip()
    if (not 1 <= len(value) <= 2000 or re.match(r'^\d+[.)]\s', value)
            or re.search(r'[;&|<>`$\n\r\x00]', value)):
        return None
    # A provided URL belongs to the existing web/source route, not the monitor.
    if re.search(r'(?:https?://|www\.)', value, re.I):
        return None
    normalized = _normalized(value)
    if _META.search(normalized) or _NEGATIVE.search(normalized):
        return None
    # A request that first opens or navigates to a target ("modem sayfasını aç ve ana ekranda görüneni oku")
    # observes that target after an action: it is an agent task, not a look at the current monitor.
    if _OPEN_TARGET.search(normalized):
        return None
    for clause in re.split(r'[.!?]+', normalized):
        words = set(clause.split())
        if not words:
            continue
        if re.search(r'\bekran\s+(?:kart\w*|parlakli\w*|cozunurlu\w*|paylasim\w*|ayar\w*|yapilandir\w*)\b', clause):
            continue
        explicit = bool(words & _DISPLAY)
        window = bool(words & _WINDOW) and bool(words & {'acik', 'aktif', 'bu', 'su'})
        terminal = 'terminaldeki' in words and 'hata' in words
        error = 'hatayi' in words and bool(words & {'bu', 'ekrandaki', 'penceredeki'})
        inspect = bool(_INSPECT.search(clause))
        question = bool(_CONTENT_QUESTION.search(clause))
        visible = bool(_VISIBLE_STATE.search(clause))
        perception = bool(_PERCEPTION.search(clause))
        # Pair a visible referent with the requested operation or observation;
        # “ekran kartı”, brightness, app launch and sharing controls don't match.
        if explicit or window or terminal or error:
            polar = bool(words & {'mi', 'mu', 'musun', 'misin'})
            if inspect or (question and (visible or terminal)) or (perception and polar):
                return text
        # Preserve the established unambiguous temporal perception question.
        temporal = bool(words & {'simdi'}) or {'su', 'an'} <= words or {'su', 'anda'} <= words
        if temporal and 'ne' in words and 'goruyorsun' in words:
            return text
        if not sharing:
            continue
        # Dialogue relevance is separate from observation freshness. A pending,
        # expired or cancelled observation must trigger a new frame, not GPS or
        # a text-only answer. Explicit physical-location questions stay outside.
        physical = bool(re.search(r'\b(?:gps|konum\w*|sehir\w*|fiziksel|cografi|adresim)\b',clause))
        interpersonal = bool(words & {'nasilsin','dusunuyorsun','hissediyorsun','adin','ismin','tesekkurler'})
        referential = any(re.fullmatch(r'(?:bu|su)(?:nu|nun|nunla|ndan|na|nlar|nlari|nlarla)?|bura(?:da|daki|dakiler|si|yi|sini|dan)',word) for word in words)
        # An active visual dialogue supplies the missing referent. Do not
        # enumerate page names, object nouns or first-person verb spellings.
        # Temporal observations and deictic questions get their own new frame.
        quoted = bool(re.search(r'["“‘]',value))
        if topic and not physical and not interpersonal and not quoted:
            if bool(words & {'neredeyim','neredeyiz'}) or ((temporal or referential) and question):return text
            if referential and inspect:return text
            desktop_past=bool(re.search(r'\b(?:ac|kapat|degistir|sec|tikla|gec|gir|gel|kaydir|yaz)(?:t|d)?(?:im|in|ik|i|iniz|ilar|um|un|uk|misim|misin|misiz|musum|musun|musuz)\b',clause))
            if question and desktop_past and not bool(words & {'dun','gecen','eskiden','sabah','oglen'}):return text
        deictic = bool(words & {'burada', 'buradaki', 'burayi', 'burasi', 'onumde', 'onume', 'suna'})
        page = 'sayfayi' in words and bool(words & {'bu', 'su'})
        application = 'uygulamadayim' in words or ('uygulama' in words and 'acik' in words)
        objects = {w for w in words if _VISIBLE_OBJECT.fullmatch(w)}
        informational = bool(words & {'bilgi', 'bahset'}) and bool(words & {'ver', 'verir', 'verebilir', 'anlat', 'bahset'})
        located = any(w.endswith(('da','de','dayim', 'deyim', 'dasin', 'desin')) for w in objects)
        if objects and ((question and (visible or located or bool(words & {'bu','su'}))) or ((inspect or informational) and bool(words & {'bu', 'su', 'acik', 'aktif'}))):
            return text
        if ((deictic or page) and (inspect or (question and (visible or perception or 'hata' in words)))
                or application and question
                or 'ne' in words and 'goruyorsun' in words
                or (temporal and question and bool(words & {'degisti', 'degismis', 'degisiklik', 'var', 'oldu', 'gorunuyor'}))
                or {'nereye', 'tiklayayim'} <= words):
            return text
        # Existing contextual help requests need an active sharing session.
        if (re.search(r'\bbu\s+hat[ai]\w*\s+nasil\s+cozulur\b', clause)
                or re.search(r'\bbu\s+ayari\s+nereden\s+degistirebilirim\b', clause)):
            return text
    return None
