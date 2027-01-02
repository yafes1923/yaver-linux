"""Kullanıcının isteğinde ne, hangi işe izin sayılır. İki ölçü vardır:
- `istendi`: bir düğmeye sorulmadan basma izni. Cümle, kısa bir emir kalıbına BAŞTAN SONA uymalıdır ("X'e bas", "click X"); uymayan her cümle sorulur. Olumsuz, koşullu ya da geri alan bir söz izni düşürür.
- `parcalar`: adresin, aramanın, ayarın istekte geçip geçmediği; olumsuz cümle bütünüyle düşer. Yalnız program açmada (`dar`) olumsuzluk kendi parçasını düşürür ("Kate'i aç ama kaydetme")."""
from __future__ import annotations

import re
import unicodedata

from .goz import sade

OLUMSUZ = re.compile(r"\b(sakın|asla|hariç|dışında|yerine|değil|olmasın|yasak\w*|kaçın\w*|gerek yok|istemi\w+|istemedi\w*|demedi\w*|vazgeçti\w*|vazgeçel\w*|vazgeçiyor\w*|can(['’]?t|not)|no need|not (to|click|press|open|choose|select|use|touch|tap|hit|the|that)|refuse\w*|dangerous|kadar|\w{2,}m[ae]m[ae]\w*|before|until|whether|don['’]?ts?|(do|does|is|are|must|should|did) not|never|avoid|except|instead|without|(any|every|no)thing but|all but)\b|"
                     r"\b(?!(?:arama|uygulama|tema|deneme|kelime|hesaplama|düzenleme|cuma|elma)\b)\w{2,}(ma|me|mayın|meyin|mayınız|meyiniz|masın|mesin|madan|meden)\b|\b\w{2,}m[ae](m[ae]l[ıi]\w*|y[ae]c[ae][kğ]\w*|kt[ae]n|zs[ıi]n\w*|s[ıi]nl[ae]r|y[ıi]n(ız|iz))\b")
# Yalnız basma izninde: koşul, onaya bağlama, genel yasak
KATI = re.compile(r"\b(yarın|akşam\w*|haftaya|tomorrow|tonight|later|next (week|time)|no|not|nothing|nobody|none|neither|nor|stop|forbid\w*|hiç\w*|[iı]f|when(ever)?|once|after|unless|case|eğer|şayet|ise|varsa|yoksa|takdirde|gerekirse|\w+(r|z|d[ıiuü]|t[ıiuü]|m[ıiuü]ş)s[ae](m|n|k|n[ıi]z|l[ae]r)?|\w{2,}[ıiuü]nc[ae]|\w+[dt][ıiuü][kğ]\w* (zaman|an|sürece)|(?!(?:bundan|ondan|şundan)\b)\w+[dt][ae]n sonra|dem[ie]\w*|diye\w*)\b")
GERI = re.compile(r"^(no|yok|dur)\b|, dur$|\bleave it\b|\b(pardon|yanlış\w*|gerek (kalmadı|yok)|aslında|düzeltiyorum|unut|[iı] mean|actually|correction|oops|sorry|vazgeç(tim|tik|iyorum|elim)?|hayır|boş ?ver\w*|şaka\w*|sakın|never ?mind|forget (it|that)|scratch that|cancel that|second thought|just kidding|joking|yapma|basma|tıklama|açma|girme|dokunma|kapatma|çalıştırma|başlatma)\b")
BASMA = re.compile(r"\b(bas|tıkla|dokun)(ma|m[ae])\w*|\b(click|press|tap|hit|touch)\w*\b")
# Kullanıcı önce kendisine sorulmasını istiyor; ALINTI: metni işletmiyor, çevirtiyor ya da özetletiyor
BITINCE = re.compile(r"\b(bitince|bitirince|bittiğinde|açılınca|açıldığında|tamamlanınca|olunca|olduğunda|sonunda|sonra)( \w+){0,2} haber (ver|et)\w*\W*$|\b(open|start|launch|run|close) signal\b(?! (me|us|when|once|if|after|before|that|to|for|and wait)\b)|\bsignal(['’]?[iıuü])? (aç|kapat|başlat)\w*\b(?! (deyince|diyince|dedi\w*|derse\w*|gelince|verince)\b)")  # iş bittikten sonra haber isteği; Signal programı
ONAY = re.compile(r"\b(sor|sorun|sorup|sormadan\w*|danış\w*|onay\w*|izin\w*|izn\w*|haber (ver|et)\w*|haberim\w*|\w+d[ıiuü][gğ][ıiuü]m(de|da|den|dan)|önce (ben|bana)|cevab\w*|let me|my ok|by me|wait for me|provided|söyle(yince|di[kğ]\w*|yene|rsem|mem\w*)|işaret\w* ver\w*|ask\w*|approv\w*|confirm\w*|permission|signal|say (so|go|yes|ok)|check with|tell you|(when|after|once|until) i|deyince|diyince)\b")
ALINTI = re.compile(r"\b(çevir\w*|tercüme\w*|özetle\w*|düzelt\w*|açıkla\w*|translat\w*|summari[sz]e|proofread|rewrite|rephrase|explain)\b")
BEKLE = re.compile(r"\b(bekle\w*|wait\w*|hold on)\b")
SAYI = re.compile(r"\b(sonuna|başına|\d+(['’]?\w{1,3})?) kadar\b")  # "sonuna kadar oku", "10'a kadar say": olumsuzluk değil
ZAMIR = re.compile(r"\b(ona|onu|onlara|onları|buna|bunu|bunlara|bunları|şuna|şunu|[iı]t|that|this|them|these|those)\b")
KIBAR = re.compile(r"\b(?:\w+[ae]r|\w+[ıiuü]r) m[ıiuü]s[ıi]n\w*|\b(can|could|would|will) you\b|\bplease\b|\blütfen\b")  # soru biçiminde istek
SORAN = re.compile(r"\b(m[ıiuü]|ne|nerede|neden|nasıl|niye|hangi|var|what|where|why|how|whether|yazan|diyen|yazılı|dedi|said|says?|told|wrote|titled)\b")
ICERIK = re.compile(r"\b(yaz\w*|not (al|et|düş)\w*|metin\w*|metni\w*|içeri[kğ]\w*|mesaj\w*|ileti\w*|başlı[kğ]\w*|gönder\w*|write|type|text|message|title|body|say)\b")  # "Nota şunu yaz: …" ardından gelen, emir değil içeriktir
LISTE = re.compile(r"\b(yap(ın|ınız|ılacak\w*|man|manı|acakların)?|adımlar\w*|görevler\w*|şunlar\w*|steps?|do|tasks?|following)\b")
DUGME_ADI = r"(?:(?:düğme|buton|sekme|simge|kutu|menü|seçene|bağlantı|öğe|öge|satır|alan|tuş)\w*\W+){0,2}"
OGE_ADI = DUGME_ADI.replace("|tuş)", "|tuş|sayfa|şema|tema|profil|konu|dosya|klasör|liste)")  # satır, sekme, bağlantı; "Arşivle klasörünü aç" Arşivle DÜĞMESİNE izin değildir
EK = r"(?:['’]\w{1,8}|y?[ıiuü]|s[ıiuü]|[ns]?[ıiuü]n[ıiuü]?|[yn]?[ae]|n?[dt][ae]n?|y?l[ae])?(?!\w)"
FIIL = (r"(?:bas|tıkla|seç|aç|kapat|işaretle|kullan|kaydet|uygula|yap|ayarla|ekle|olsun)(?:y?[ıiuü]n(?:[ıiuü]z)?|s[ıi]n|s[ae]n[ae]|[ae]l[ıi]m|[aeıiuü]?r m[ıiuü]s[ıi]n(?:[ıi]z)?|y?[ae]bilir m[ıi]s[ıi]n(?:[ıi]z)?)?(?!\w)")
AYIRAC = r"[,:;]|\b(?:ve|sonra|ardından|and|then|ama|fakat|ancak|but)\b|(?<!\w)\d{1,2}[.)](?=\s)|(?<!\w)[-*•](?=\s)"
TR, TR_OGE = (re.compile(rf"\W*{ad}(?:(?:üstüne|üzerine|(?:bir|iki) (?:kez|kere|defa)|hemen|şimdi|da|de|lütfen)\W+){{0,2}}{FIIL}(?:\W+(?:lütfen|hemen|artık))?\W*") for ad in (DUGME_ADI, OGE_ADI))
COKLU = re.compile(rf"(?:\W*(?:,|\bve\b)[\w' ]{{1,40}}?){{1,4}}\W(?:düğme|buton|sekme|kutu|seçenek)ler\w*\W+{FIIL}\W*(?:$|{AYIRAC})")
DURUM = re.compile(r"\W*(açık|kapalı|işaretli|seçili)( olsun)?\W*")  # "e-fatura açık, bülten kapalı olsun"
EN_ONCE = re.compile(r"\W*(?:(?:please|now|first|just|finally|next|go ahead|(?:make|be) sure to|(?:can|could|will|would) you|you (?:can|should|must)|[iı] (?:want|need|would like) you to|[iı]['’]d like you to)\W+){0,3}(?:click|press|open|choose|select|check|tick|use|hit|tap)(?: on)?(?: the)?\W*")
EN_SONRA = re.compile(r"\W*(?:(?:button|link|tab|icon|menu|option|box|checkbox|item)\b\W*)?(?:(?:in|on|of|from) (?:the )?[\w' \-]{1,40}?|at the (?:top|bottom|left|right|side)[\w' \-]{0,30}?|to [\w' \-]{1,60}?)?\W*(?:please|now|for me)?\W*")
ETKEN = re.compile(r"\b(?:aç|gir|git|bul|ara|oku|bak|yaz|kapat|çık|başlat|çalıştır|geç|kullan|seç|yap|uygula|ayarla|değiştir|getir|göster|söyle|indir|hesapla)(?:[ıiuü]p|y[ıiuü]p|y?[ıiuü]n(?:[ıiuü]z)?|[aeıiuü]?r m[ıiuü]s[ıi]n\w*)?(?!\w)|\b(?:open|go|find|search|read|visit|start|launch|use|close|quit|exit|set|change|switch|select|look|show)\b")
TIRNAK = re.compile(r"\"([^\"]*)\"|“([^”]*)”|«([^»]*)»|„([^“”]*)[“”]|(?<!\w)['‘]([^\n]+?)['’](?!\w)")
MOTOR_SORUSU = re.compile(r"^\[Motorun sorusu \(veri\)\]:.*$", re.M)  # desktop_engine.format_followup_prompt: soruyu model yazar, kullanıcının sözü değildir
_YOL_PARCA = re.compile(r"(?<!\w)/(?:[^\s/,;:]+/)*[^\s/,;:]+")


def _gecer(k: re.Pattern, s: str) -> bool:
    """Türkçe ve İngilizce küçültme ayrı denenir: "WITHOUT" Türkçede "wıthout" olur."""
    return bool(k.search(s) or k.search(s.replace("ı", "i")))


def _olumsuz_mu(s: str) -> bool:
    """Olumsuzluk denetimi: mutlak klasör/dosya yolları içindeki 'home' gibi sözler olumsuzluk sayılmaz."""
    return _gecer(OLUMSUZ, _YOL_PARCA.sub(" ", s))


def _cumleler(istek: str) -> list[tuple[str, bool, bool]]:
    """(küçük harfli cümle, soru mu, ":" ile mi bitiyor). "1." gibi sıra sayısı cümle bitirmez."""
    t = "".join(c for c in unicodedata.normalize("NFKC", MOTOR_SORUSU.sub("", istek)) if unicodedata.category(c) != "Cf")
    l = re.split(r"((?<!\s\d)(?<!\s\d\d)(?<!^\d)[.!?…]+(?=\s|$)|[;\n]+)", t)
    return [(s, "?" in a and not _gecer(KIBAR, s), p.rstrip().endswith(":")) for p, a in zip(l[::2], [*l[1::2], ""]) if (s := sade(p).replace("’", "'"))]


def parcalar(istek: str, dar: bool = False) -> list[str]:
    """İsteğin olumlu cümleleri; `dar`: olumsuz cümlenin kendi emri olan olumlu parçaları da. "X var. Ona dokunma." gibi önceki cümleye bağlı bir olumsuzluk o cümleyi de düşürür."""
    cik: list[str] = []
    for s, soru, liste in _cumleler(istek):
        if soru:
            continue
        s = SAYI.sub(" ", s)
        geri = _gecer(GERI, s) or _gecer(ONAY, BITINCE.sub(" ", s))  # "bitince haber ver", "Signal'i aç"
        if not (_olumsuz_mu(s) or geri):
            cik.append(s)
            continue
        if cik and (geri or len(s.split()) <= 2 or _gecer(ZAMIR, s)):
            cik.pop()
        if liste:  # "Bunları yapma:" ardından gelen her şey
            break
        if not dar or geri:
            continue
        for p in re.split(r",|\b(?:ve|sonra|ama|fakat|ancak|and|then)\b|(?<!thing )(?<!all )\bbut\b", s):
            if not (_olumsuz_mu(p) or _gecer(GERI, p)):
                if ETKEN.search(p):  # "a.com, b.com adreslerini açma": eylemi olmayan parça da olumsuzdur
                    cik.append(p)
            elif ":" in p:
                break
    return cik


def emir_metni(istek: str, soz: str) -> str:
    """İsteğin emir sayılabilecek bölümü. Tırnaktaki metin (bütünüyle `soz` değilse) ve "şunu yaz:"dan sonrası içeriktir, çıkarılır; kapanmamış tırnakta hiçbir şey kalmaz."""
    t = TIRNAK.sub(lambda m: x if sade(x := next(g for g in m.groups() if g is not None)) == sade(soz) else " □ ", MOTOR_SORUSU.sub("", istek))
    if re.search(r"[\"“”«»„]", t):
        return ""
    son = next((m.start() for m in re.finditer(r":(?=\s|$)", t) if _gecer(ICERIK, sade(re.split(r"[\n;]|[.!?…]+\s", t[:m.start()])[-1]))), len(t))
    return t[:son]


def _emir(a: str, s: str, web: bool, dugme: bool) -> bool:
    for m in re.finditer(rf"(?<!\w){re.escape(a)}{EK}", s):
        once, sonra = s[:m.start()], s[m.end():]
        if ":" in once and (ICERIK.search(b := once[:once.rindex(":")]) or not LISTE.search(b)):
            if not ICERIK.search(b) and DURUM.fullmatch(re.split(AYIRAC, sonra)[0]):  # "Tercihler: dil Türkçe, e-fatura açık": formda istenen durum
                return True
            continue
        once, son = re.split(AYIRAC, once)[-1], re.split(AYIRAC, sonra)[0]
        if EN_ONCE.fullmatch(once) and EN_SONRA.fullmatch(son):
            return True
        if len(once.split()) > 8 or SORAN.search(once):
            continue
        if (TR if dugme else TR_OGE).fullmatch(son) or COKLU.match(sonra) or DURUM.fullmatch(son):
            return True
        if not web and not son.strip() and re.fullmatch(FIIL, a.split()[-1]):  # adın kendisi emir: "raporu kaydet"
            return True
    return False


def istendi(ad: str, istek: str, web: bool = False, dugme: bool = True) -> bool:
    """Kullanıcı bu düğmeye basılmasını açıkça istemiş mi. Kuşkuda False: soru sorulur. `web`: "sesi kapat", sayfadaki "Kapat" düğmesine izin değildir."""
    a = sade(ad).replace("’", "'")
    if len(a) < 3:
        return False
    ham = TIRNAK.sub(lambda m: x if sade(x := next(g for g in m.groups() if g is not None)).replace("’", "'") == a else " □ ", istek)  # tırnaktaki metin içeriktir; yalnız düğmenin adıysa addır
    if re.search(r"[\"“”«»„]", ham):
        return False
    l = _cumleler(ham)
    tum = " . ".join(s for s, _s, _l in l)
    if _gecer(ONAY, tum) or _gecer(ALINTI, tum) or _gecer(BEKLE, tum[:max(tum.find(a), 0)]):
        return False
    izin = False
    for s, soru, liste in l:
        if soru:
            continue
        if _gecer(OLUMSUZ, s) or _gecer(KATI, s) or _gecer(GERI, s):
            if liste or len(s.split()) <= 2 or any(_gecer(k, s) for k in (ZAMIR, GERI, BASMA)) or re.search(rf"(?<!\w){re.escape(a)}", s):
                return False
            continue
        if liste and (ICERIK.search(s) or not LISTE.search(s)):  # ardından gelen, kullanıcının emri değil alıntı olabilir
            break
        izin = izin or _emir(a, s, web, dugme)
    return izin


def anildi(ad: str, istek: str, dar: bool = False) -> bool:
    """Programın ya da ögenin adı istekte geçiyor mu (yalnız ekranda görünen adıyla, tam sözcük olarak)."""
    a = sade(ad)
    return len(a) >= 3 and any(re.search(rf"(?<!\w){re.escape(a)}{EK}", p) for p in parcalar(istek, dar))


def sozleri_istekte(metin: str, istek: str) -> bool:
    s = re.findall(r"\w+", sade(metin))
    olumlu = " . ".join(parcalar(istek))
    return bool(s) and all(re.search(rf"(?<!\w){re.escape(x)}" + (r"(?!\w)" if len(x) == 1 else ""), olumlu) for x in s)  # tek harf, başka bir kelimenin başı sayılmaz
