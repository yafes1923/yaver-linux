"""Narrow user-initiated network intents; never interpret commands from model output."""
import re


def _explicit_web_ban(folded: str, lowered: str) -> bool:
    """Explicit prohibition forbidding Yaver itself from accessing the web."""
    if re.search(
        r'\b(?:internete\s+cikmadan|internete\s+baglanmadan|internete\s+cikma\b|internete\s+baglanma\b'
        r'|internete\s+girme(?:den)?\b|internete\s+bakma(?:dan)?\b'
        r'|webe\s+cikma(?:dan)?\b|webe\s+baglanma(?:dan)?\b|webe\s+girme(?:den)?\b|webe\s+bakma(?:dan)?\b'
        r'|(?:interneti?|webi)\s+kullanma(?:dan|yin|yalim)?\b'
        r'|(?:sadece|yalnizca)\s+yerel(?!\s+(?:calis(?:an|abil\w*|sin|ir|iyor)|kullanilan|isleyen|oynanan|(?:bir\s+)?(?:arac\w*|uygulama\w*|program\w*|yazilim\w*|paket\w*|model\w*|oyun\w*)))\b)',
        folded,
    ):
        return True
    return bool(
        re.search(
            r"(?:internette|webde|web['’]?de|internet['’]?te)\s+(?:arama|araştırma|arastirma)\s+yapma(?:dan)?\b"
            r"|(?:internete|web['’]?e|internette)\s+(?:çıkmadan|cikmadan|bağlanmadan|baglanmadan|girmeden|bakmadan)\b"
            r"|\b(?:internete|web['’]?e)\s+(?:çıkma|cikma|bağlanma|baglanma|girme)\b"
            r"|\b(?:interneti?|webi)\s+kullanma(?:dan|yın|yin|yalım|yalim)?\b"
            r"|(?:web|internet)\s+(?:aramas[ıi]|araştırmas[ıi]|arastirmas[ıi])\s+(?:yapma(?:dan)?|olmadan|kullanmadan)\b"
            r"|(?:internette|webde|web['’]?de)\s+aramadan\b"
            r"|\b(?:arama|araştırma|arastirma)\s+yapma(?:dan)?\b",
            lowered,
        )
    )


def no_web_search(text, *, explicit_only=False):
    from .network.relevance import fold
    raw = str(text or "")
    folded = fold(raw)
    lowered = raw.strip().lower().replace('i̇', 'i')
    if _explicit_web_ban(folded, lowered):
        return True
    # If the user explicitly authorizes web access for this turn (e.g. "araştırma sırasında
    # interneti kullanabilirsin; kurduğun araç çevrimdışı çalışabilsin"), do not misclassify
    # descriptive offline adjectives about the target software as a web ban on Yaver.
    if explicit_web_access(raw):
        return False
    if not explicit_only and re.search(r'\byerel\s+olarak\b', folded):
        return True
    # Only treat 'çevrimdışı' / 'internetsiz' as a web restriction on Yaver when it instructs
    # how Yaver should answer or execute — never when it describes a property of a target app,
    # tool, model, game, or software ("çevrimdışı metin aracı", "internetsiz çalışan sözlük",
    # "kurduğun araç sonrasında çevrimdışı çalışabilsin").
    if re.search(
        r'\b(?:cevrimdisi|internetsiz)\s+'
        r'(?:olarak|anlat\w*|yanitla\w*|cevapla\w*|yap\b|yapin\b|bak\b|bakin\b|'
        r'kontrol\s+et\w*|incele\w*|coz\b|cozun\b|devam\s+et\w*|kal\b|ol\b|'
        r'hesapla\w*|listele\w*|goster\w*|soyle\w*|bul\b|tara\b|denetle\w*|hazirla\b|calis\b)\b'
        r'|\b(?:cevrimdisi|internetsiz)\s+modda\s+'
        r'(?:yanitla\w*|cevapla\w*|anlat\w*|calis\b|devam\s+et\w*|kal\b|bak\b)\b',
        folded,
    ):
        return True
    if re.search(r'(?:^|[,;:(]\s*)(?:cevrimdisi|internetsiz)\s*(?:[,;:)]|$)', folded):
        return True
    return False


def explicit_web_access(text):
    """Identify permission to use the web, independent of a request to cite existing sources."""
    from .network.relevance import fold
    value = fold(str(text or "").strip())
    return value.startswith('/ara ') or bool(re.search(
        r'\b(?:internetten|internete\s+cikabilir\w*|'
        r'(?:webde|internette)\s+(?:ara|bak|incele|dogrula)\w*|'
        r'(?:webi|interneti|internet\s+erisimini|web\s+araclarini)\s+kullan(?!ma\b|madan\b|may\w*)\w*|'
        r'tarayicidan\s+(?:ac|bak|gir|incele|devam)\w*)\b',
        value,
    ))


def explicit_research(text):
    from .network.relevance import fold
    raw = text.strip()
    query = fold(raw)
    return raw.casefold().startswith('/ara ') or bool(re.search(
        r'\b(?:arastir(?:sana|ir misin|abilir misin)?|internetten|'
        r'(?:webde|internette) (?:ara|bak|dogrula)\w*|'
        r'kaynakli (?:cevapla|anlat|acikla|karsilastir|yanitla)|'
        r'kaynak(?:lari|larini)? (?:da )?(?:goster|belirt|ekle|ver)|'
        r'kaynaklara dayanarak|resmi (?:belgelerden|kaynaklardan) (?:bak|dogrula|kontrol et))\b', query))


def network_intent(text):
    value = text.strip()
    lowered = value.lower().replace('i̇', 'i')
    from .answer_policy import local_time_kind,math_answer
    clock=local_time_kind(value)
    if clock:return (clock,'',0)
    # Preserve explicit in-application arithmetic requests ("orda 57 ile 18i çarp", "hesap makinesinde ...")
    # so they route to real desktop/application interaction instead of silent mental calculation.
    in_app_calc = bool(re.search(r'\b(?:orda|orada|hesap\s+makinesinde|kcalc|uygulamada|ekranda)\b', lowered))
    if not in_app_calc:
        calculated=math_answer(value)
        if calculated is not None:return ('math',calculated,0)
    if no_web_search(value):return None
    summary = re.search(r'(?:/özet|/ozet|sayfayı özetle|sayfayi ozetle)\s+(\S+)',value,re.I)
    if summary: return ('summary',summary[1],0)
    link = re.search(r'https://[^\s]+',value)
    if link and re.search(r'özet|ozet',lowered): return ('summary',link[0],0)
    selected = re.search(r'(\d+)\.?\s*(?:kaynağı|kaynak|sayfayı).*özet',lowered)
    if selected: return ('summary',selected[1],0)
    if lowered.startswith('/ara '):
        return ('search',value[5:].strip(),0)
    if lowered.startswith(('/görsel ','/gorsel ','/resim ')):
        return ('search',value,0)
    if no_web_search(value):
        return None
    if re.search(r'kaç\s+(?:abone(?:si|n|leri)?|takipçi(?:si|leri)?)|abone\s+sayısı|takipçi\s+sayısı',lowered):
        return ('search',value,0)
    if re.search(r'(?i)(?:^|\s)(?:/home/\S+|~/\S+|file://\S+|data:image/)', value):
        return None
    if re.search(r'\b(kasıyor|kasiyor|yavaş|yavas|donuyor|takılıyor|darboğaz)\b', lowered) and re.search(r'\b(bilgisayar|sistem|pc|laptop)\b', lowered):
        return None
    from .network.relevance import fold,news_requested
    folded=fold(value)
    if re.fullmatch(r'(?:yaver\s+)?(?:selam|merhaba|nasilsin|bugun nasilsin)[ .?!]*',folded):return None
    # General guard: local multimedia, video, screen recording, file/project editing, desktop,
    # and automation tasks must reach the unified agent tools rather than pre-agent web search
    # unless the user explicitly requested web research.
    _has_local_domain = bool(re.search(
        r'\b(?:video\w*|klip\w*|klib\w*|ekran\s+kayd\w*|ekran\s+goruntu\w*|ekran\s+paylas\w*|'
        r'altyazi\w*|seslendir\w*|storyboard|thumbnail|kapak\s+gorsel\w*|render\w*|kurgu\w*|'
        r'dosya\w*|klasor\w*|proje\w*|betik\w*|kod\w*|otomasyon\w*|gorev\w*|guardian\w*|hatirlat\w*|'
        r'pencere\w*|masaustu\w*)\b',
        folded,
    ))
    _has_local_action = bool(re.search(
        r'\b(?:revize|duzenle\w*|guncelle\w*|olustur\w*|hazirla\w*|kaydet\w*|cek\w*|al\b|'
        r'degistir\w*|ekle\w*|cikar\w*|yenile\w*|iyilestir\w*|render\w*|montaj\w*|kurgula\w*|'
        r'ac\b|kapat\b|calistir\w*|sil\b|tasi\w*|izle\w*|uyar\w*|bildir\w*)\b',
        folded,
    ))
    request=explicit_research(value)
    if _has_local_domain and _has_local_action and not request:
        return None
    release=bool(re.search(r'\b(?:guncel|son|en yeni)\b.{0,45}\b(?:surum\w*|versiyon\w*|stabil|kararli)\b',folded))
    if release or request or news_requested(value):return ('search',value,0)
    # "en son", "bugün", "canlı", "ne kadar" gibi sözcükler yerel isteklerde de geçer ("bugün yaptıklarımı nota yaz").
    # Kendi belgesi, notu, diski ya da programı üzerinde bir iş isteyen cümle internete gönderilmez; model yolu gerekirse kendisi arar.
    if (re.search(r'\b(?:belge(?:yi|ler\w*|m\w*)?|not(?:a|u|um\w*|lar\w*)|disk(?:te|im\w*|in)?|bilgisayar(?:da|im\w*)|program(?:i|ini)|uygulama(?:yi|sini))\b',folded)
            and re.search(r'\b(?:ac|acar\s+misin|acsana|kapat\w*|bul|bulsana|goster\w*|yaz|yazsana|kaydet\w*|sil|tasi|temizle\w*|baslat\w*|kaldi)\b',folded)
            and not re.search(r'\b(?:fiyat\w*|kac\s+(?:para|tl|lira|dolar|euro)|haber\w*|gundem\w*)\b',folded)):
        return None
    if re.search(r'fiyat|ne kadar|kaç|canlı|güncel|kur(?:u|ları)?\b',lowered) and not re.search(r'haber|analiz|tahmin|neden',lowered):
        clean_folded=re.sub(r"[’']",'',folded)
        if (re.search(r'\b(?:(?:gr|gram(?:i|in|inin|lik)?)\s+altin(?:i|in|a|da|dan)?|altin(?:i|in)?\s+(?:gr|gram(?:i|in|inin)?))\b',clean_folded)
                and not re.search(r'\b(?:ceyrek|yarim|tam|cumhuriyet|ata|resat|hamit|ons|bilezik)\b',clean_folded)):
            return ('market','XAU-TRY-GRAM',0)
        crypto=re.search(r'\b(bitcoin|btc|ethereum|eth)(?:in|un|nin|nun|i|u|a|e|yi|yu|ye|ya)?\b',clean_folded)
        if crypto:
            base='BTC' if crypto[1] in ('bitcoin','btc') else 'ETH'
            quote=('TRY' if re.search(r'\b(?:tl|try|lira)(?:si|nin|ya|ye|yi|i|a|e)?\b',clean_folded)
                   else 'EUR' if re.search(r'\b(?:eur|euro|avro)(?:nun|ya|yu|i|u)?\b',clean_folded) else 'USD')
            if quote!='TRY':return ('market',base+'-'+quote,0)
        else:
            tokens=re.findall(
                r'\b(dolar|euro|avro|lira|sterlin)(?:in|un|nin|nun|si|su|i|u|a|e|ya|ye)?\b'
                r'|\b(usd|eur|try|tl|gbp|chf|jpy)(?:(?=[’\'])(?:[’\'](?:in|un|nin|nun|si|ye|ya|yi|i|e|a))|(?![a-z]))',
                folded,
            )
            flat=[a or b for a,b in tokens]
            mapping={'dolar':'USD','euro':'EUR','avro':'EUR','tl':'TRY','lira':'TRY','sterlin':'GBP'}
            codes=list(dict.fromkeys(mapping.get(token,token.upper()) for token in flat))
            if codes:
                pair=codes[0]+'-'+(codes[1] if len(codes)>1 else 'TRY')
                if pair!='TRY-TRY':return ('exchange',pair,0)
    # Weather is a dedicated forecast only when the utterance is about weather;
    # explicit /ara takes precedence even if its query contains “hava”.
    _non_weather_air = bool(
        re.search(r'\b(?:oda|ev|ic\s+mekan|klima|araba|arac|kasa\w*|motor|akciger|temiz|kirli|kuru|nemli)\s+hava(?:si)?\b', folded)
        or re.search(r'\bhava(?:si)?\s+nasil\s+(?:temizlen\w*|dolas\w*|isin\w*|sog\w*|etkile\w*|olus\w*|calis\w*|olcul\w*|degis\w*|akar|hareket)\b', folded)
    )
    _is_weather = (
        re.search(
            r"\bhava(?:si)?\s+(?:(?:bugun|yarin|simdi|bu\s+hafta|haftalik|hafta\s+sonu)\s+)?"
            r"(?:durumu\w*|tahmini\w*|nasil\w*|kac\s+derece|derece|yagis\w*|yagmur\w*|kar\w*|gunes\w*|bulut\w*|soguk\w*|sicak\w*|ruzgar\w*|olacak)\b",
            folded,
        )
        or re.search(
            r"\b(?:bugun|yarin|bu\s+hafta|haftalik|hafta\s+sonu|\d{1,2}\s*gun\w*)\s+"
            r"(?:hava(?:si)?\s*(?:durumu\w*|tahmini\w*|nasil\w*|kac\s+derece)?|"
            r"(?:kar|yagmur|yagis|firtina|saganak)\s+(?:yag\w*|var\s+mi|olacak\s+mi|beklen\w*))\b",
            folded,
        )
        or re.search(r"\b(?:disarida|disarda)\s+(?:hava\s+)?(?:nasil|kac\s+derece|soguk\s+mu|sicak\s+mi|yagmur\w*|kar\w*)\b", folded)
        or re.search(r"\b(?:kar|yagmur|yagis)\s+(?:yagacak\s+mi|yagar\s+mi|yagiyor\s+mu|var\s+mi)\b", folded)
        or folded.strip(' ?!.') == 'hava'
    )
    if not _non_weather_air and _is_weather:
        day_words = "bir iki uc dort bes alti yedi sekiz dokuz on".split()
        day_number = r"(?:\d{1,2}|" + "|".join(day_words) + ")"
        span = re.search(r"\b(" + day_number + r")\s*gun\w*\b", folded)
        if span:
            n = span.group(1)
            days = int(n) if n.isdigit() else day_words.index(n) + 1
        elif re.search(r'\b(?:bu\s+hafta|haftalik|7\s*gun|bir\s+hafta)\b', folded):
            days = 7
        elif re.search(r'\b(?:hafta\s+sonu)\b', folded):
            days = 5
        elif re.search(r'\byarin\b', folded):
            days = 2
        else:
            days = 1
        # Explicit quoted Turkish locative: Erzurum Palandöken'de ... hava nasıl?
        place = re.search(r"(?:yaver[, ]+)?(.+?)[’'](?:da|de|ta|te)\b", value, re.I)
        # Natural typing commonly omits the apostrophe ("Erzurumda hava nasıl"),
        # but must NEVER split temporal words ending in -ta/-da like "bu hafta" or "7 günde".
        plain_place = re.match(r'^\s*(?!bu\s+hafta\b|hafta\b|bug[uü]n\b|yar[ıi]n\b|d[ıi][şs]ar[ıi]da\b|[oö]n[uü]m[uü]zdeki\b|\d{1,2}\s*g[uü]n)(.{2,48}?)(?:da|de|ta|te)\s+(?:(?:bug[uü]n|yar[ıi]n|bu\s+hafta)\s+)?(?:hava|kar|yağmur|yagmur|yağış|yagis)\b', value, re.I)
        change = re.search(r'(?:artık|art[ıi]k)\s+(.+?)\s+için', value, re.I)
        simple = re.search(r'^(.+?)\s+(?:için\s+)?(?:\d{1,2}\s*günlük\s+|haftalık\s+)?hava\s+durumu', value, re.I)
        query = change[1].strip() if change else place.group(1).strip() if place else plain_place.group(1).strip() if plain_place else ''
        if not query and span:
            # Keep time phrases out of the geocoder, including spoken numbers.
            before = re.split(r"\b(?:[oö]n[uü]m[uü]zdeki\s+|gelecek\s+)?(?:\d{1,2}|bir|iki|[uü][cç]|d[oö]rt|be[sş]|alt[ıi]|yedi|sekiz|dokuz|on)\s*g[uü]n\w*\b",
                              value, maxsplit=1, flags=re.I)
            if len(before) == 2 and re.match(r"\s*hava\b", before[1], re.I):
                query = re.sub(r"\s+i[cç]in$", "", before[0].strip(), flags=re.I)
                simple = None
        if not query and simple and fold(simple[1]) not in ('bugun', 'yarin', 'guncel', 'bu hafta', 'haftalik', 'hafta sonu', 'onumuzdeki 7 gun', 'bu hafta sonu') and not re.fullmatch(r'(?:onumuzdeki\s+)?\d{1,2}\s*gun\w*', fold(simple[1])):
            query = simple[1].strip()
        if fold(query) in ('disari', 'disar', 'bugun', 'yarin', 'bu hafta', 'hafta', 'haf', 'haftalik', 'hafta sonu', 'bu hafta sonu', 'gunluk', 'gun', 'gunde', 'onumuzdeki') or re.fullmatch(r'(?:onumuzdeki\s+)?\d{1,2}\s*gun\w*', fold(query)):
            query = ''
        # The provider's geocoder searches settlement names, not full sentences.
        if query and len(query.split()) > 1:
            query = query.split()[-1]
        return ('weather', query, days)
    match = re.match(r'(?:yaver[, ]+)?(?:internette|vikipedide|vikipedi’de)\s+(.+?)\s+ara[.!?]*$', value, re.I)
    if match:
        return ('search', match.group(1), 0)
    # The same route receives typed text and final STT transcripts. No model
    # output or page content is ever interpreted as an intent.
    if re.search(
        r"güncel\b|bugün|bu hafta|bu ay|bu yıl|dünden\s+beri|dün\b.{0,40}\b(?:ne oldu|neler oldu)"
        r"|\bson\s+\d+\s+(?:saat\w*|gün\w*|hafta\w*)\b"
        r"|en son|son haber|haberler|gündem|son dakika|son gelişme|yeni gelişme|gelişmeler"
        r"|(?:en\s+)?(?:önemli|ana|başlıca|güncel|günlük|yeni|bugünkü|dünkü)\b.{0,35}\b(?:haber|olay|güncelleme)(?:i|leri|ler|\b)"
        r"|\b(?:cachyos|arch\s+linux|kde\s+plasma|siber\s+güvenlik)\b.{0,45}\b(?:yeni\s+ne\s+var|yeni\s+bi\s+olay|önemli\s+güncelleme|gündem|son\s+sürüm)\b"
        r"|\b(?:benchmark|karşılaştır\w*|kıyasla\w*|en\s+iyi\s+ücretsiz)\b"
        r"|\b[\w.+-]+\s+(?:mi|mı|mu|mü)\s+[\w.+-]+\s+(?:mi|mı|mu|mü)\b.{0,30}\b(?:daha\s+iyi|hangisi)\b"
        r"|\blinux(?:['’]?(?:ta|te|da|de))?\b.{0,50}\b(?:sürücü|driver|mesa|vulkan)\b.{0,30}\b(?:deste\w*|durum\w*|nasıl|nedir|var mı)\b"
        r"|son sürüm|güncel sürüm|yeni sürüm|en yeni sürüm|kaçıncı sürüm|hangi sürümde|sürüm[üu]\s+(?:kaç|nedir|ne\s+oldu)"
        r"|son\s+(?:yayımlanan|yayınlanan|çıkan)\s+(?:iso\s+)?(?:sürüm|versiyon)"
        r"|son versiyon|güncel versiyon|yeni versiyon"
        r"|(?:iso|sürüm[üu]?|versiyon[uü]?)\s+(?:çıktı\s+mı|cikti\s+mı|yayımlandı\s+mı|yayimlandi\s+mı|yayınlandı\s+mı|yayinlandi\s+mı|ne\s+zaman)"
        r"|\biso(?:['’]?(?:su|sü))?\s+(?:çıktı|cikti|yayımlandı|yayimlandi|yayınlandı|yayinlandi)\s+mı"
        r"|\b20\d{2}\b.{0,30}\b(?:yayımlandı|yayimlandi|yayınlandı|yayinlandi|çıktı|cikti)\s+mı"
        r"|\b(?:\w+\s+\d+(?:[.,]\d+)?|sonuç\w*|oyun\w*|film\w*|dizi\w*|sezon\w*|albüm\w*|fragman\w*)\s+(?:çıktı|çıkacak|yayınlandı|yayımlandı|açıklandı|duyuruldu)\s+m[ıi]\b"
        r"|\bson\s+(?:büyük\s+)?deprem\w*|\bdeprem\s+(?:mi\s+)?oldu\b|\bnerede\s+deprem\b"
        r"|en yeni|canlı|fiyat|ne kadar|kaç para|kaç (?:tl|lira|dolar|euro|avro)|döviz|altın kuru|piyasa değeri"
        r"|internette|webde|web['’]de|araştır|araşt[ıi]r|hata.{0,60}çöz|çöz.{0,60}hata"
        r"|görsel.{0,40}(?:ara|göster)|resim.{0,40}(?:ara|göster)",
        lowered,
    ):
        return ('search',value,0)
    return None


def weather_query_options(text):
    """Distinguish 'this calendar week' (Mon–Sun) from 'next 7 days', weekend, and direct questions."""
    from .network.relevance import fold
    raw = str(text or '').strip()
    folded = fold(raw)
    weekend_only = bool(re.search(r'\bhafta\s+sonu\b', folded))
    explicit_rolling = bool(re.search(r'\b(?:onumuzdeki\s+7\s*gun|7\s*gun\w*|yedi\s*gun\w*|haftalik|bir\s+hafta\w*)\b', folded))
    calendar_week = (not weekend_only) and (not explicit_rolling) and bool(re.search(r'\bbu\s+hafta\b', folded))
    return {
        'calendar_week': calendar_week,
        'weekend_only': weekend_only,
        'question': raw[:200],
    }


def requested_citations(text):
    """Return True when the user explicitly asks for research sources/citations or official reference pages."""
    from .network.relevance import fold
    value = fold(text)
    target = bool(re.search(r'\b(?:kayna[kg]\w*|referans\w*|atıf\w*|atif\w*)\b', value))
    official = bool(re.search(r'\bresmi\s+(?:site\w*|kayna[kg]\w*|link\w*|baglanti\w*|sayfa\w*)\b', value))
    verb = bool(re.search(
        r'goster|ver|yaz|ekle|belirt|paylas|at\b|atar\s*misin|atabilir\s*misin|gonder|birak|listele|cikart|bul|'
        r'kaynaklariyla|\bkaynakli\b|\bkaynaklara dayanarak\b',
        value,
    ))
    return official or (target and verb)


def requested_product_links(text):
    """Return True when the user explicitly asks for direct links/URLs (e.g. product/seller links)."""
    from .network.relevance import fold
    value = fold(text)
    target = bool(re.search(r'\b(?:link\w*|baglanti\w*|url\w*|adres\w*)\b', value))
    verb = bool(re.search(
        r'goster|ver|yaz|ekle|belirt|paylas|at\b|atar\s*misin|atabilir\s*misin|gonder|birak|listele|cikart|bul|'
        r'linkleriyle|\blinkli\b',
        value,
    ))
    return target and verb


def requested_sources(text):
    return requested_citations(text) or requested_product_links(text)
