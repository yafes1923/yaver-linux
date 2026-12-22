"""Named-subject checks for research; provider results are untrusted evidence."""
from functools import lru_cache
import re,unicodedata
from urllib.parse import unquote,urlsplit

_HW_SKIP={
    'icin','linux','linuxta','linuxte','kernel','cekirdek','cekirdegi',
    'guncel','son','yeni','surucu','surucusu','suruculeri','suruculerinin',
    'driver','drivers','destek','destegi','desteginin','destegini','support',
    'durum','durumu','durumda','nasil','nedir','ne','var','mi','mu',
    'calisiyor','destekleniyor','hangi','kac','ve','ile','bir','en','olan',
    'ekran','karti','kartinin','gpu','uzerinde','sistemi','hakkinda',
}

@lru_cache(maxsize=1024)  # the same headline is compared with many others
def fold(value):
    if value.isascii():
        return value.casefold()
    return ''.join(c for c in unicodedata.normalize('NFKD',value.casefold().replace('ı','i')) if not unicodedata.combining(c))


_TR_ONLY_RE = re.compile(
    r'\b(?:sadece|yalniz(?:ca)?|srf|sirf|tek)\s+turkce\s+(?:kaynak\w*|makale\w*|site\w*|sayfa\w*|haber\w*|dokuman\w*|belge\w*)\b'
    r'|\bturkce\s+(?:kaynak\w*|makale\w*|site\w*)\s*(?:bak|ara|kullan|getir|goster|incele|bul)\b'
)
_EN_ONLY_RE = re.compile(
    r'\b(?:sadece|yalniz(?:ca)?)\s+ingilizce\s+(?:kaynak\w*|makale\w*|site\w*|sayfa\w*|haber\w*|dokuman\w*|belge\w*)\b'
)
_TR_STOP_WORDS = frozenset({
    've', 'bir', 'icin', 'ile', 'bu', 'olarak', 'gore', 'daha', 'degil', 'ancak',
    'olan', 'veya', 'gibi', 'kadar', 'sonra', 'once', 'uzerinde', 'arasinda', 'nedir',
    'nasil', 'dosya', 'sistemi', 'kullanici', 'destek', 'performans', 'guvenlik', 'verileri',
})


def requested_source_language(question):
    """Detect an explicit user constraint on source language ('tr', 'en', or '')."""
    q = fold(str(question or ''))
    if not q:
        return ''
    if _TR_ONLY_RE.search(q):
        return 'tr'
    if _EN_ONLY_RE.search(q):
        return 'en'
    return ''


def is_turkish_text(text, url=''):
    """Lightweight general Turkish content check for explicit Turkish-only source filtering."""
    raw = str(text or '')
    if not raw.strip():
        return False
    host = (urlsplit(str(url or '')).hostname or '').casefold()
    tr_domain = host.endswith('.tr') or host.startswith('tr.')
    sample = raw[:3500]
    diacritics = sum(ch in 'çğıöşüÇĞİÖŞÜ' for ch in sample)
    words = re.findall(r'[a-z]+', fold(sample))
    tr_hits = sum(w in _TR_STOP_WORDS for w in words)
    if tr_domain and (diacritics >= 2 or tr_hits >= 3):
        return True
    return diacritics >= 5 and tr_hits >= 4


_CROSS_LINGUAL_TECH_MAP = (
    (r'\bveritaban\w*\b', 'database db'),
    (r'\bkili[td]\w*\b', 'lock locked lck unable'),
    (r'\bses\w*\b|\bhoparlor\w*\b|\bkulaklik\w*\b', 'sound audio playback sink speaker no-sound'),
    (r'\bmikrofon\w*\b', 'microphone input source capture'),
    (r'\bteshis\w*\b|\btani(?:la\w*)?\b|\bhata\s+ayikla\w*\b', 'troubleshooting troubleshoot debug diagnose check status log'),
    (r'\bsorun\w*\b|\bariza\w*\b|\bcalismiy\w*\b|\bacilmiy\w*\b|\bbozuk\b|\bbozuld\w*\b|\bcatirti\w*\b|\bcizirti\w*\b', 'troubleshooting issue problem error failed'),
    (r'\bhata\w*\b', 'error failed troubleshooting'),
    (r'\bgunluk\w*\b|\bkayit\w*\b', 'log logs journalctl dmesg'),
    (r'\bservis\w*\b|\bhizmet\w*\b', 'service systemd systemctl unit'),
    (r'\bsurucu\w*\b', 'driver module kernel'),
    (r'\bpaket\w*\b', 'package pacman'),
    (r'\bguncelle\w*\b', 'update upgrade'),
    (r'\bbagimlilik\w*\b|\bcakisma\w*\b', 'dependency conflict'),
    (r'\byedek\w*\b', 'backup restore'),
    (r'\banlik\s+goruntu\w*\b', 'snapshot subvolume'),
    (r'\bsurum\w*\b|\bversiyon\w*\b', 'release version stable latest'),
    (r'\bkararli\b|\bstabil\b', 'stable release'),
    (r'\bon\s+surum\w*\b', 'prerelease preview beta rc'),
    (r'\bdogrula\w*\b|\bkontrol\s+et\w*\b|\bkontrol\s+edil\w*\b', 'verify check confirm'),
    (r'\bguvenli\w*\b|\bsifreleme\w*\b', 'security safe encryption'),
    (r'\bgizlilik\w*\b', 'privacy zero-knowledge encryption'),
    (r'\bag\b|\bbaglanti\w*\b|\bwifi\b', 'network connection wifi dns'),
    (r'\bekran\w*\b|\bgoruntu\w*\b|\bcozunurluk\w*\b', 'display monitor screen wayland resolution'),
    (r'\biz[in]\w*\b|\byetki\w*\b', 'permission denied access'),
    (r'\byavas\w*\b|\bdonma\w*\b|\bkasma\w*\b', 'slow freeze hang performance'),
    (r'\bkurul\w*\b', 'install setup configuration'),
    (r'\bcekirdek\w*\b', 'kernel'),
    (r'\bbolum\w*\b|\bdisk\w*\b|\bdosya\s+sistem\w*\b', 'disk partition filesystem'),
    (r'\bsurec\w*\b', 'process pgrep ps fuser lsof'),
)


def cross_lingual_technical_terms(text):
    """Expand Turkish technical/troubleshooting concepts into standard English doc terms."""
    folded = fold(str(text or ''))
    if not folded:
        return []
    out = []
    seen = set()
    for pattern, english in _CROSS_LINGUAL_TECH_MAP:
        if re.search(pattern, folded):
            for tok in english.split():
                if tok not in seen:
                    seen.add(tok)
                    out.append(tok)
    return out


_TECH_QUERY_TR_STOP = frozenset({
    'nasil', 'nedir', 'neden', 'nicin', 'hangi', 'hangisi', 'nerede', 'nereden', 'ne', 'neler',
    'bir', 'bi', 'bu', 'su', 've', 'veya', 'ile', 'icin', 'gibi', 'daha', 'cok', 'en',
    'mi', 'mu', 'ya', 'acaba', 'hani', 'falan', 'filan', 'sey', 'seyler', 'oyle', 'boyle',
    'iste', 'simdi', 'sanki', 'galiba', 'yine', 'hala',
    'edilir', 'ederim', 'yapilir', 'yaparim', 'olur', 'oluyor', 'var', 'yok', 'baslamali',
    'yasayan', 'kullanicisi', 'kullanici', 'projenin', 'yazilimin', 'uygulamanin', 'olarak',
    'hakkinda', 'uzerinde', 'arasinda', 'arasindaki', 'fark', 'farki', 'farklar', 'guvenli',
    'hatasi', 'sorunu', 'sorununu', 'sorunlari', 'teshis', 'cozulur', 'cozerim', 'dogrulanir',
    'guncel', 'son', 'yeni', 'kararli', 'stabil', 'surumu', 'surum', 'versiyonu', 'versiyon',
})


def build_technical_search_query(user_query):
    """Build a concise English-augmented technical documentation query from a Turkish/English question."""
    raw = re.sub(r'^(?:/ara\s+|yaver[, ]+)', '', str(user_query or '').strip(), flags=re.I)
    if not raw:
        return ''
    # Preserve technical proper names / ASCII identifiers (e.g. PipeWire, Pacman, Arch, Linux, GitHub, Btrfs, Wayland, systemd)
    # Skip Turkish words already mapped to English concepts by _CROSS_LINGUAL_TECH_MAP.
    mapped_pats = [re.compile(pat) for pat, _ in _CROSS_LINGUAL_TECH_MAP]
    kept = []
    seen = set()
    for word in re.findall(r"[A-Za-z0-9çğıöşüÇĞIİÖŞÜ.+_/'’-]+", raw):
        stem = re.split(r"[’']", word, maxsplit=1)[0].strip('.,?!:;()[]')
        if not stem:
            continue
        fl = fold(stem)
        if fl in _TECH_QUERY_TR_STOP or len(fl) < 2:
            continue
        if any(p.fullmatch(fl) for p in mapped_pats):
            continue
        # Keep ASCII technical identifiers and version/path tokens
        if re.fullmatch(r'[A-Za-z0-9._/+:-]+', stem) and fl not in seen:
            clean = re.sub(
                r'(?i)^(linux|arch|cachyos|ubuntu|fedora|debian|github|gitlab|pipewire|wireplumber|'
                r'pacman|btrfs|systemd|wayland|kde|plasma|flatpak|docker|podman|firefox|blender|'
                r'python|rust|postgresql|postgres|sqlite|brave|chromium|chrome|vlc|gimp|steam|nvidia|mesa)'
                r'(?:ta|te|da|de|in|un|nin|nun|a|e)$',
                r'\1',
                stem,
            )
            fl_c = fold(clean)
            if fl_c not in seen:
                seen.add(fl_c)
                kept.append(clean)
    en_terms = []
    folded_raw = fold(raw)
    for pattern, english in _CROSS_LINGUAL_TECH_MAP:
        if re.search(pattern, folded_raw):
            added_for_concept = 0
            for tok in english.split():
                if tok not in seen:
                    seen.add(tok)
                    en_terms.append(tok)
                    added_for_concept += 1
                    if added_for_concept >= 2 or len(en_terms) >= 6:
                        break
        if len(en_terms) >= 6:
            break
    parts = kept[:6] + en_terms
    query = ' '.join(parts).strip()
    return query[:180] if len(query) >= 4 else raw[:180]

def is_release_query(query):
    folded=fold(query)
    if re.search(r'\b(?:haber\w*|gundem|son dakika)\b',folded):
        return False
    # Conceptual / methodology how-to questions ("nasıl doğrulanır", "nasıl bulcam",
    # "nasıl bakarım", "nasıl kaçınılır", "bir projenin ... nasıl ...") are NOT live version-number lookups.
    if re.search(r'\bnasil\s+(?:dogrulan\w*|kacinil\w*|kontrol\s+ed\w*|bul\w*|ogren\w*|anlasil\w*|arastir\w*|bak\w*|ayirt\s+ed\w*)\b', folded):
        return False
    if re.search(r'\b(?:bir\s+(?:proje\w*|yazilim\w*|uygulama\w*|program\w*)|github\w*\s+program\w*|yanlis\s+veya\s+eski)\b', folded) and re.search(r'\bnasil\b', folded):
        return False
    from .latest_lookup import requested
    return bool(
        requested(query) or re.search(r'\b(?:surum\w*|versiyon\w*|release\w*|yayin\s+bilg\w*)\b',folded)
        or (re.search(r'\biso\b',folded) and re.search(r'\b(?:son|yeni|guncel|hangisi|cikti|yayimlan\w*|yayinlan\w*|20\d{2})\b',folded))
    )

def news_requested(query):
    value=fold(query)
    explicit=bool(re.search(r'\b(?:haber\w*|gundem\w*|son dakika|gelisme\w*)\b',value))
    relative=bool(re.search(r'\b(?:son gunler\w*|son zamanlar\w*|son durum|bu hafta|bugun)\b',value))
    event=bool(re.search(r'\b(?:neler|yasandi|yasanmis|oldu|olmus|kriz\w*)\b',value))
    return explicit or (relative and event)


def hardware_linux_terms(query):
    value=re.sub(r'^(?:/ara\s+|yaver[, ]+)','',query.strip(),flags=re.I)
    folded=fold(value)
    if is_release_query(value) or re.search(r'\b(?:haber\w*|gundem\w*|son dakika|gelisme\w*)\b',folded):
        return []
    if re.search(r'(?:error:|failed|timeout|timed out|segfault|kernel panic|errno|conflicting files|permission denied)',value,re.I):
        return []
    if not (
        re.search(r'\blinux\w*\b',folded)
        and re.search(r'\b(?:surucu\w*|driver\w*)\b',folded)
        and re.search(r'\b(?:deste\w*|durum\w*|support|calis\w*|uyuml\w*|mesa|vulkan|amdgpu)\b',folded)
    ):
        return []
    hw=[]
    for raw in re.findall(r"[A-Za-z0-9çğıöşüÇĞIİÖŞÜ.+_'’-]+",value):
        stem=re.split(r"[’']",raw,maxsplit=1)[0].strip('.,?!:;()[]')
        if not stem: continue
        f=fold(stem)
        if f in _HW_SKIP or f in ('surucu','destek','durum'): continue
        hw.append(stem)
    folded_hw=' '.join(fold(t) for t in hw)
    has_ident=any(re.search(r'\d',t) for t in hw) or bool(re.search(
        r'\b(?:amd|radeon|rx|nvidia|geforce|rtx|gtx|intel|arc|mesa|vulkan|amdgpu|nouveau|realtek|broadcom|mediatek|qualcomm|wifi)\b',
        folded_hw,
    ))
    return hw if (hw and has_ident) else []


def is_hardware_linux_query(query):
    return bool(hardware_linux_terms(query))


def subject(query):
    value=re.sub(r'^(?:/ara\s+|yaver[, ]+)','',query.strip(),flags=re.I)
    if re.search(r'\blinux\s+(?:cekirde\w*|kernel\w*)\b',fold(value)) and is_release_query(value):
        return ['linux']
    if re.search(r'\bpython\w*\b',fold(value)) and is_release_query(value):return ['python']
    match=re.match(r"^(.+?)[’'](?:un|ün|ın|in|nun|nün|nın|nin)\b",value,re.I)
    if not match:match=re.match(r'^(?:en\s+|şu\s+an\s+)?(?:son|yeni|güncel)\s+(.+?)\s+(?:sürüm|versiyon)',value,re.I)
    if not match:match=re.match(r'^(.+?)\s+(?:en\s+)?(?:son|yeni|güncel)\s+(?:sürüm|versiyon)',value,re.I)
    if not match:
        return []
    tokens=re.findall(r'[a-z0-9]+',fold(match[1]))
    if len(tokens)>=2 and tokens[-1] in ('browser','tarayici','tarayicisi') and len(tokens[-2])>=4:
        tokens=tokens[:-1]
    return tokens

def relevant(query,hit):
    if 'youtube' in query.casefold() and re.search(r'abone|takipçi',query,re.I):
        if (urlsplit(hit.get('url','')).hostname or '') not in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be'):return False
    quoted=[' '.join(fold(q).split()) for q in re.findall(r'"([^"]{4,120})"',query) if fold(q).strip()]
    content=' '.join(fold(unquote(' '.join(str(hit.get(key,'')) for key in ('title','url','snippet','text')))).split())
    if quoted and not all(q in content for q in quoted):
        return False
    q_fold=fold(query)
    host=(urlsplit(hit.get('url','')).hostname or '').casefold()
    if re.search(r'\bartificial\s+analysis\b',q_fold) and host not in ('artificialanalysis.ai','www.artificialanalysis.ai'):
        return False
    if re.search(r'\bfon\b.{0,30}\bkriz\w*',q_fold):
        if not re.search(r'\bfon\w*\b',content) or not re.search(r'\b(?:kriz\w*|tasfiye\w*|portfoy\w*)\b',content):return False
    title_url=fold(unquote(str(hit.get('title',''))+' '+str(hit.get('url',''))))
    terms=subject(query)
    if not terms:
        hw=hardware_linux_terms(query)
        if not hw:
            return True
        if not re.search(r'\b(?:apple|ios|iphone|ipad|android|macos)\b',q_fold) and re.search(r'\b(?:apple|ios|iphone|ipad|android)\b',title_url):
            return False
        if not re.search(r'\b(?:linux|kernel|amdgpu|mesa|nvidia|drm|vulkan)\b',content):
            return False
        hw_folded=[fold(t) for t in hw]
        model_terms=[t for i,t in enumerate(hw_folded) if re.search(r'\d',t) or (t in ('rx','rtx','gtx','xt','xtx','ti','arc','pro') and i+1>=len(hw_folded)-2)]
        check_terms=model_terms or hw_folded
        return all(re.search(r'(?<![a-z0-9])'+re.escape(term)+r'(?![a-z0-9])',content) for term in check_terms)
    if not re.search(r'\b(?:apple|ios|iphone|ipad|android|macos)\b',q_fold) and re.search(r'\b(?:apple|ios|iphone|ipad|android)\b',title_url):
        return False
    return all(re.search(r'(?<![a-z0-9])'+re.escape(term)+r'(?![a-z0-9])',content) for term in terms)


_RANK_STOP={
    'bir','bu','da','de','daha','en','icin','ile','mi','mu','mü','mı',
    'ne','neden','nerede','nasil','niye','olan','olarak','ve','veya','ya','yani','the','and','for','with',
    'what','why','how','is','are','was','were','latest','recent','today','this','week','news','about',
}

def relevance_score(query,hit):
    """Generic lexical relevance signal used to order, never certify, evidence.

    Provider ranking remains one input. Query terms in the title count more
    than terms found only in a URL or snippet; a zero score does not discard a
    result because semantic matches and translations can have no token overlap.
    """
    def tokens(value):
        return {t for t in re.findall(r'[a-z0-9]+',fold(str(value or ''))) if len(t)>=2 and t not in _RANK_STOP}
    query_terms=tokens(query)
    if not query_terms:return (0,0,0)
    title=tokens(hit.get('title',''))
    body=tokens(' '.join(str(hit.get(k,'')) for k in ('snippet','text','url')))
    def matches(term,values):
        return any(term==item or (min(len(term),len(item))>=5 and term[:5]==item[:5]) for item in values)
    title_hits=sum(matches(term,title) for term in query_terms)
    body_hits=sum(matches(term,body) for term in query_terms)
    # Coverage dominates so a long snippet cannot win by repeating one term.
    coverage=title_hits*4+body_hits
    return (coverage, title_hits, body_hits)

def search_query(query):
    # Release questions should use the project's primary publisher instead of
    # generic Turkish download/forum listings. Original query stays in the UI.
    folded=fold(query)
    if re.search(r'\bartificial\s+analysis\b',folded):
        return 'Artificial Analysis Intelligence Index model leaderboard site:artificialanalysis.ai/leaderboards/models'
    if re.search(r'\bpython\w*\b',folded) and is_release_query(query):
        return 'Python latest stable release site:python.org/downloads/'
    if (subject(query)==['cachyos'] or 'cachyos' in folded) and (
        re.search(r'(?:son|yeni|güncel)\b.{0,25}\b(?:sürüm|versiyon)',query,re.I) or is_release_query(query)
    ):
        return 'CachyOS release site:cachyos.org/blog/'
    if re.search(r'\blinux(?:un|\s+(?:cekirde\w*|kernel\w*))?\b',folded) and is_release_query(query) and not re.search(r'\b(?:mint|ubuntu|fedora|debian|arch|cachyos|manjaro|suse|alpine|kali)\b',folded):
        return 'Linux kernel latest stable version kernel.org'
    if re.search(r'\bkde\s+plasma\b|\bplasma\b',folded) and is_release_query(query):
        return 'KDE Plasma latest stable release site:kde.org/announcements/'
    if re.search(r'\bbrave(?:\s+(?:browser|tarayic\w*))?\b',folded) and not re.search(r'\bbrave\s+(?:search|wallet|talk|leo|vpn)\b',folded) and is_release_query(query):
        return 'Brave desktop release notes latest version site:brave.com/latest'
    hw=hardware_linux_terms(query)
    if hw:
        hw_str=' '.join(hw)
        hw_fold=fold(hw_str)
        if re.search(r'\b(?:amd|radeon|rx)\b',hw_fold):
            return f'{hw_str} Linux driver amdgpu Mesa kernel support'
        if re.search(r'\b(?:nvidia|geforce|rtx|gtx)\b',hw_fold):
            return f'{hw_str} Linux driver nvidia open kernel module support'
        if re.search(r'\b(?:intel|arc|mesa|vulkan)\b',hw_fold):
            return f'{hw_str} Linux driver Mesa kernel support'
        return f'{hw_str} Linux kernel driver support'
    if news_requested(query):
        stripped=re.sub(
            r'(?i)(?:[?!.]\s*)?(?:her\s+haber\w*|ayrıca|ayrica|lütfen|lutfen)?\s*(?:yay[ıi]n\s+tarih\w*|tarih\w*|kaynak(?:\s+ba[ğg]lant[ıi]\w*)?|link\w*)(?:.{0,40}?\b(?:göster|goster|yaz|belirt|ekle|ver|paylaş|paylas)\b)[.?!]*',
            '',query,
        ).strip(' ?!.')
        if re.search(r'\bturkiye\w*\b',folded) and re.search(r'\b(?:gundem\w*|gelisme\w*|haber\w*|son dakika)\b',folded) and not re.search(
            r'\b(?:ekonomi\w*|borsa|deprem\w*|secim\w*|spor|futbol|hava|egitim|saglik|savunma|teknoloji|kripto|dolar|altin|sinema|sanat|bilim|otomobil|magazin)\b',folded
        ) and all(re.fullmatch(r'turkiye\w*|haber\w*|gundem\w*|gelism\w*|son|dakika|guncel|onemli|en|ne|nedir|neler|var|oldu|olmus|bugun\w*|bu|hafta\w*|gun\w*|saat\w*|de|deki|nin|un|ile|ve|ilgili|arastir\w*|anlat|kaynak\w*|goster|yaz|ver|paylas',word) for word in re.findall(r'[a-z]+',fold(stripped))):
            return 'Türkiye gündem son dakika haberleri'
        if len(stripped)>=8:
            return stripped
    return query


def localization_params(query,outbound='',kind='web',recent=False,plan=None):
    plan=plan or {}
    user_q=str(plan.get('user_query') or query or '')
    folded=fold(query)
    user_folded=fold(user_q)
    combined_folded=(folded+' '+user_folded).strip()
    plan_time=str(plan.get('time') or '')
    plan_risk=str(plan.get('risk') or '')
    plan_scope=str(plan.get('news_scope') or '')
    turkey_focus=bool(
        plan_scope in ('economy','turkey','politics','parliament','technology_tr','bpt','x_trends')
        or re.search(
            r'\b(?:turkiye\w*|istanbul\w*|ankara\w*|izmir\w*|tbmm|tuik|merkez\s+bankas\w*|resmi\s+gazete|borsa\s+istanbul|yusuf\s+ipek)\b',
            combined_folded,
        )
    )
    is_news=kind=='news' or plan_risk=='news' or bool(plan_scope) or news_requested(query) or news_requested(user_q)
    release=(plan_risk=='release') or (not is_news and (is_release_query(query) or is_release_query(user_q)))
    hw_linux=is_hardware_linux_query(query) or is_hardware_linux_query(user_q)
    upstream_linux=bool(
        re.search(r'\bsite:[a-z0-9.-]+',outbound,re.I)
        or re.search(
            r'\b(?:linux|kernel|cekirde\w*|cachyos|arch\s+linux|kde|plasma|wayland|systemd|pacman|flatpak|btrfs|pipewire|amdgpu|nvidia|drm|grub|limine|mkinitcpio|mesa)\b',
            combined_folded,
        )
    )
    technical_error=bool(
        re.search(r'(?:error:|failed|timeout|timed out|segfault|kernel panic|errno|conflicting files|permission denied)',query,re.I)
        or (re.search(r'\b(?:hata\w*|cozum\w*|log\w*)\b',combined_folded) and re.search(r'[A-Za-z0-9_.:/-]{5,}(?:\s+[A-Za-z0-9_.:/-]{3,}){1,}',query))
    )
    outbound_ascii_en=bool(
        outbound and all(ord(ch)<128 for ch in outbound)
        and not turkey_focus
        and (plan_scope in ('technology','science','space','software','world','linux','security','hardware','health','education','economy_global')
             or bool(re.search(r'\b(?:latest|release|news|updates|announcements|troubleshooting|issues|documentation|guide|research)\b',fold(outbound))))
    )
    params={}
    if turkey_focus or (is_news and not upstream_linux and not release and not outbound_ascii_en) or (
        not release and not upstream_linux and not technical_error and not hw_linux and not outbound_ascii_en
        and any(ord(ch)>127 or ch in 'çğıöşü' for ch in (outbound or query).casefold())
    ):
        params.update({'country':'TR','search_lang':'tr','ui_lang':'tr-TR'})
    if plan_time=='historical' or release:
        return params
    if plan_time in ('today','24h'):
        params['freshness']='pd'
        return params
    if plan_time in ('week','yesterday'):
        # A provider's rolling 24 hours omits the first hours of yesterday.
        # Discover a wider set, then enforce the exact local evidence window.
        params['freshness']='pw'
        return params
    want_freshness=(
        is_news
        or bool(re.search(r'\b(?:bugun\w*|son dakika|su an|bu hafta)\b|\bson\s+\d+\s+(?:saat|gun)\w*\b',combined_folded))
        or (recent and not upstream_linux and not technical_error and not hw_linux)
    )
    if want_freshness:
        if re.search(r'\b(?:bugun\w*|son dakika|su an)\b|\bson\s+24\s+saat\w*\b',combined_folded):
            params['freshness']='pd'
        else:
            params['freshness']='pw'
    return params
