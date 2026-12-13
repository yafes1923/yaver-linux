"""Local typed user facts; no extraction from assistant or web output."""
from dataclasses import dataclass
import re
from .memory_store import fold, credential

OS = {'linux':'Linux','cachyos':'CachyOS','arch linux':'Arch Linux','arch':'Arch Linux',
      'ubuntu':'Ubuntu','debian':'Debian','fedora':'Fedora','opensuse':'openSUSE',
      'linux mint':'Linux Mint','windows':'Windows','macos':'macOS'}
LINUX = frozenset(OS.values()) - {'Linux','Windows','macOS'}
DESKTOP = {'kde plasma':'KDE Plasma','kde':'KDE Plasma','plasma':'KDE Plasma',
           'gnome':'GNOME','xfce':'Xfce','cinnamon':'Cinnamon','mate':'MATE','lxqt':'LXQt'}
SHELL = {'fish':'fish','bash':'bash','zsh':'zsh','nushell':'Nushell','nu':'Nushell'}
INTEREST = {'teknoloji':'Teknoloji','yazilim':'Yazılım','programlama':'Programlama',
            'linux':'Linux','bilim':'Bilim','matematik':'Matematik','tasarim':'Tasarım','oyun':'Oyun'}
LABELS = {'interest':'İlgi alanı','os':'İşletim sistemi','desktop':'Masaüstü ortamı',
          'shell':'Terminal kabuğu','command_shell':'Komut tercihi','project':'Proje',
          'response_length':'Yanıt uzunluğu','response_language':'Yanıt dili'}
ADDITIVE = frozenset({'interest','project'})


@dataclass(frozen=True)
class Fact:
    kind: str
    value: str

    @property
    def key(self):
        return (self.kind,fold(self.value)) if self.kind in ADDITIVE else (self.kind,)

    @property
    def text(self):
        value=self.value
        if self.kind=='os' and value in LINUX:value+=' (Linux)'
        elif self.kind=='command_shell':value=f'Linux komutları {value} kabuğuna uygun verilsin'
        return f'{LABELS[self.kind]}: {value}.'


@dataclass(frozen=True)
class Extraction:
    facts: tuple = ()
    question: str = ''
    complete: bool = False


def private_fact(text):
    value=fold(text)
    return (credential(text) or bool(re.search(
        r'\b(?:sifre\w*|parola\w*|password\w*|token\w*|api[ _-]*(?:anahtar|key)\w*|'
        r'secret\w*|hast\w*|saglik\w*|ilac\w*|tani\w*|din\w*|siyas\w*|parti\w*|'
        r'cinsel\w*|kimlik\w*|adres\w*|telefon\w*|kredi\w*|banka\w*|gelir\w*|gizli\w*|musteri\w*)\b',value))
        or bool(re.search(r'https?://|@|[;`$<>\n]|\d{6,}',text)))


def _choices(values):
    return '(?:'+'|'.join(re.escape(x) for x in sorted(values,key=len,reverse=True))+')'


def _clause(raw):
    value=re.sub(r'^(?:(?:ben|artik|bundan sonra)\s+)+','',fold(raw.strip()))
    used=r'\s+(?:kullaniyorum|kullandigimi)'
    for prefix,kind,choices in ((r'(?:isletim sistemim|dagitimim|linux dagitimim)','os',OS),
                                (r'(?:masaustum|masaustu ortamim)','desktop',DESKTOP),
                                (r'(?:kabugum|terminal kabugum)','shell',SHELL)):
        match=re.fullmatch(prefix+r'\s+('+_choices(choices)+')',value)
        if match:return [Fact(kind,choices[match[1]])]
    match=re.fullmatch('('+_choices(OS)+r')(?:\s+('+_choices(DESKTOP)+r'))?'+used,value)
    if match:
        facts=[Fact('os',OS[match[1]])]
        if match[2]:facts.append(Fact('desktop',DESKTOP[match[2]]))
        return facts
    match=re.fullmatch('('+_choices(OS)+r")(?:'ta|'te|'da|'de)\s+("+_choices(DESKTOP)+')'+used,value)
    if match:return [Fact('os',OS[match[1]]),Fact('desktop',DESKTOP[match[2]])]
    match=re.fullmatch('('+_choices(DESKTOP)+r')(?:\s+masaustunu|\s+masaustu ortamini)?'+used,value)
    if match:return [Fact('desktop',DESKTOP[match[1]])]
    match=re.fullmatch(r'(?:terminalde\s+)?('+_choices(SHELL)+r')(?:\s+(?:kabugunu|terminal kabugunu|shell))?'+used,value)
    if match:return [Fact('shell',SHELL[match[1]])]
    match=re.fullmatch(r'linux komutlarini\s+('+_choices(SHELL)+r')\s+kabuguna uygun\s+(?:ver|yaz|goster|istiyorum)',value)
    if match:return [Fact('command_shell',SHELL[match[1]])]
    match=re.fullmatch('('+_choices(INTEREST)+r')(?:yla|yle|la|le)?\s+ilgileniyorum',value)
    if match:return [Fact('interest',INTEREST[match[1]])]
    match=re.fullmatch(r'(turkce|ingilizce|kisa|ayrintili|detayli)\s+(?:yanitlari|cevaplari)\s+tercih ediyorum',value)
    if match:
        names={'turkce':'Türkçe','ingilizce':'İngilizce','kisa':'Kısa','ayrintili':'Ayrıntılı','detayli':'Ayrıntılı'}
        return [Fact('response_language' if match[1] in ('turkce','ingilizce') else 'response_length',names[match[1]])]
    match=re.fullmatch(r'([\w][\w -]{1,60})\s+projesi uzerinde calisiyorum',value)
    if match:
        # Preserve the user's project spelling.
        name=re.sub(r'(?i)^(?:ben|artık|bundan sonra)\s+','',raw.strip())
        name=re.split(r'\s+projesi\s+',name,flags=re.I)[0]
        return [Fact('project',name)]
    return []


def extract_facts(text):
    if not isinstance(text,str) or len(text)>2000 or private_fact(text):return Extraction()
    value=fold(text)
    if ('?' in text or re.search(r'\b(?:bugun|yarin|simdilik|gecici|bu hafta|su an|bazen|hangisi|en iyi|onerir|tavsiye|nedir|nasil)\b',value)
            or re.search(r'["“”«»]|\b(?:asistan|arkadasim|soyledi|yaziyor|okudum)\b',value)):
        return Extraction()
    text=re.sub(r'\s+',' ',text).strip(' .!')
    parts=re.split(r'\s+ve\s+|[,!.]\s*',text,flags=re.I)
    facts=[];complete=True
    has_first_person_sys = bool(re.search(
        r'\b(?:kullaniyorum|kullandigimi|isletim sistemim|dagitimim|masaustum|masaustu ortamim|kabugum|tercih ediyorum)\b',
        value,
    ))
    for part in parts:
        part=part.strip()
        parsed=_clause(part)
        if not parsed and fold(part) in (*OS,*DESKTOP,*SHELL) and re.search(r'\bkullaniyorum\b',fold(text)):
            parsed=_clause(part+' kullanıyorum')
        if has_first_person_sys and ' veya ' in fold(part) and any(name in fold(part) for name in (*OS,*DESKTOP,*SHELL)):
            return Extraction(question='Hafızaya hangisini kaydedeyim? Kullandığın sistemi, masaüstünü veya kabuğu tek ve açık bir ifadeyle belirt.')
        if not parsed:complete=False
        facts.extend(parsed)
    facts=list(dict.fromkeys(facts))
    if any(f.kind=='os' and f.value in LINUX for f in facts):
        facts=[f for f in facts if f!=Fact('os','Linux')]
    for kind in LABELS:
        if kind not in ADDITIVE and len({f.value for f in facts if f.kind==kind})>1:
            return Extraction(question=f'{LABELS[kind]} için birden fazla bilgi var; hangisini esas alayım? Henüz değiştirmedim.')
    return Extraction(tuple(facts),complete=complete)


def automatic_note(text):
    """Compatibility helper; writes use individual facts, not this join."""
    result=extract_facts(text)
    return ' '.join(f.text for f in result.facts) if result.facts and not result.question else None


def stored_facts(text):
    """Exact canonical format or fully understood legacy note, no startup rewrite."""
    for kind,label in LABELS.items():
        match=re.fullmatch(re.escape(label)+r': (.+)\.',text)
        if not match:continue
        value=match[1]
        if kind=='os':value=value.removesuffix(' (Linux)')
        elif kind=='command_shell':
            shell=re.fullmatch(r'Linux komutları (.+) kabuğuna uygun verilsin',value)
            if not shell:return ()
            value=shell[1]
        known={'os':set(OS.values()),'desktop':set(DESKTOP.values()),'shell':set(SHELL.values()),
               'command_shell':set(SHELL.values()),'interest':set(INTEREST.values()),
               'response_language':{'Türkçe','İngilizce'},'response_length':{'Kısa','Ayrıntılı'}}
        if kind in known and value not in known[kind]:return ()
        return (Fact(kind,value),)
    result=extract_facts(text)
    return result.facts if result.complete and not result.question else ()


def recall_intent(text):
    value=re.sub(r'\s+',' ',fold(text)).strip(' .?!')
    return value in {
        'benim hakkimda ne biliyorsun','hakkimda ne biliyorsun','beni taniyor musun',
        'benim hakkimda neler hatirliyorsun','hakkimda neler hatirliyorsun',
        'benim hakkimda ne hatirliyorsun','benimle ilgili neler hatirliyorsun',
        'hafizanda benimle ilgili neler var',
        'hafizamda neler kayitli','hafizamda ne kayitli','hafizamda ne var',
        'hafizanda neler kayitli','hafizanda ne kayitli','hafizanda ne var',
        'kayitli hafiza notlarim','hafiza notlarimi goster',
    }
