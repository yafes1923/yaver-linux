"""Deterministic simple answers and shared Turkish speech rules; no model/network."""
from datetime import timedelta
from .time_format import MONTHS_TR, turkey_now
import re

VOICE_INSTRUCTIONS=('Sesli yanıtta varsayılan olarak 1–3 kısa, doğal Türkçe cümle kullan. '
                    'Kullanıcının açık yanıt uzunluğu tercihini ve ayrıntı isteğini uygula. '
                    'Önce 1–2 doğal konuşma cümlesiyle doğrudan sonucu söyle; madde listesi, dosya yolu, '
                    'araç/komut adı veya tablo gerekiyorsa ekrana bırak, metnin devamında ver. '
                    'URL, uzun zaman damgası ve teknik kaynak ayrıntılarını seslendirme; arayüzde kalsın. '
                    'Fiyatta önce doğrulanmış fiyatı, para birimini ve kaynağı söyle. '
                    'Tarih sorusuna yalnız tarih ve günle cevap ver. Canlı veri yoksa uydurma. '
                    'Ses transkripti anlamlı bir soruya bağlanmıyorsa kısa bir netleştirme sorusu sor; '
                    'tahminle konum, haber veya fiyat üretme. Tanımadığın özel adı sırf bu yüzden anlamsız sayma.')


_LASTING_RE=re.compile(r"(?i)\b(?:bundan\s+(?:sonra|böyle)|artık|hep|her\s+zaman|daima|sürekli|genelde|genel\s+olarak)\b")
_ANSWER_RE=re.compile(r"(?i)\b(?:yanıt|cevap|cevab|mesaj|konuş|anlat|yaz)\w*")
_ONCE_RE=re.compile(r"(?i)\b(?:bu\s+(?:sefer|seferlik|defa|kez)|şimdilik|rapor\w*|rehber\w*|belge\w*|dosya\w*|makale\w*|e-?posta\w*)\b")
_LENGTHS=(('short',re.compile(r"(?i)\b(?:kısa|öz|sade)\b")),('detailed',re.compile(r"(?i)\b(?:ayrıntılı|detaylı|uzun)\b")),
          ('balanced',re.compile(r"(?i)\b(?:dengeli|normal\s+uzunlukta)\b")))


def lasting_length(text):
    """"Bundan sonra hep kısa yanıt ver" → 'short'. Only the user's own lasting wish about answers, not about one document."""
    value=str(text or '')
    if len(value)>240 or '?' in value or not _LASTING_RE.search(value) or not _ANSWER_RE.search(value) or _ONCE_RE.search(value):return ''
    found=[name for name,rule in _LENGTHS
           if any(not re.match(r"(?i)\W*(?:\w+\W+){0,2}(?:\w+m[ae](?:y[ıi]n)?\b|değil|istemiyorum)",value[m.end():]) for m in rule.finditer(value))]
    return found[0] if len(found)==1 else ''


def response_instructions(voice,values,query):
    detail=wants_detail(query)
    return _length_rule(voice,values,detail)+' '+CONVERSATION_RULE


CONVERSATION_RULE=('Konuşur gibi yaz: sonucu ve kullanıcıya etkisini söyle; PID, süre, sürüm listesi, günlük, snapshot ve doğrulama '
                   'ayrıntısını yalnız istenirse ver (İşlem Kayıtları\'nda durur). Kısa soruyu önce bu sohbetin son işine bağla; cevabı '
                   'zaten biliniyorsa araç çalıştırma. Kaynakta okumadığın özellik veya güvenlik düzeltmesini yazma.')


def _length_rule(voice,values,detail):
    if voice:
        expanded=detail or values.get('voiceResponseLength','short')=='detailed'
        return VOICE_INSTRUCTIONS+(' Kullanıcı ayrıntılı sesli yanıt seçti; gerektiğinde açıklamayı genişlet.' if expanded else
                                   ' Sesli tercih kısa: 1–3 cümle, doğrudan cevap; gereksiz giriş kullanma.')
    length='detailed' if detail else values.get('textResponseLength','balanced')
    no_redundant_summary=' Kısa cevaplarda, sohbetlerde ve madde listelerinde gereksiz "Özet" bölümü ekleme; yalnızca uzun ve karmaşık yanıtlarda gerçekten faydalıysa veya kullanıcı özet istediyse ekle.'
    return {'short':'Yazılı tercih kısa: doğrudan 1–3 cümleyle cevapla.'+no_redundant_summary,
            'balanced':'Yazılı tercih dengeli: doğrudan cevap ver, gereken açıklama ve kaynakları ekle.'+no_redundant_summary,
            'detailed':'Yazılı tercih ayrıntılı: gerekli teknik açıklama, adımlar ve kaynakları anlaşılır biçimde ver.'+no_redundant_summary}.get(length,'Yazılı yanıtta soruya doğrudan cevap ver.'+no_redundant_summary)


def math_answer(text):
    """Small arithmetic only; no eval, names, calls, powers or external input."""
    import ast
    from decimal import Decimal,DecimalException,localcontext
    value=text.casefold().strip(' ?!')
    value=re.sub(r'^(?:yaver[, ]+)?(?:hesapla[: ]+)?','',value)
    value=re.sub(r'\s+(?:kaç(?:tır|tir)?|kaç eder|nedir|ne eder|eşittir)$','',value)
    for word,symbol in (('artı','+'),('eksi','-'),('çarpı','*'),('bölü','/')):
        value=re.sub(r'\b'+word+r'\b',symbol,value)
    value=value.replace('×','*').replace('÷','/').replace(',','.')
    value=re.sub(r'(?<=[\d)])\s*x\s*(?=[\d(])','*',value)
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):return None
    if len(value)>80 or not re.fullmatch(r'[\d\s.+*/()\-]+',value) or not re.search(r'[+*/\-]',value):return None
    try:
        tree=ast.parse(value.strip(),mode='eval')
        if len(list(ast.walk(tree)))>32:return None
        def calculate(node):
            if isinstance(node,ast.Constant) and type(node.value) in (int,float):return Decimal(str(node.value))
            if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.UAdd,ast.USub)):
                number=calculate(node.operand);return -number if isinstance(node.op,ast.USub) else number
            if isinstance(node,ast.BinOp):
                left,right=calculate(node.left),calculate(node.right)
                if isinstance(node.op,ast.Add):result=left+right
                elif isinstance(node.op,ast.Sub):result=left-right
                elif isinstance(node.op,ast.Mult):result=left*right
                elif isinstance(node.op,ast.Div):result=left/right
                else:raise ValueError
                if not result.is_finite() or abs(result)>Decimal('1e15'):raise ValueError
                return result
            raise ValueError
        with localcontext() as context:
            context.prec=16
            result=calculate(tree.body)
        return format(result.normalize(),'f').replace('.',',')+'.'
    except ZeroDivisionError:return 'Sıfıra bölme yapılamaz.'
    except (SyntaxError,ValueError,TypeError,DecimalException):return None

def local_time_kind(text):
    value=text.casefold().strip(' ?!.')
    if re.fullmatch(r'(dün|yarın) (?:ayın kaçı(?:ydı)?|hangi (?:gün(?:dü)?|gün olacak|tarih(?:ti)?)|(?:tarih|gün) ne(?:ydi| olacak)?)', value):
        return 'yesterday' if value.startswith('dün') else 'tomorrow'
    if re.search(r'(bugün|şu an|şuan|tarih|ayın).{0,25}(ayın kaçı|hangi gün|hangi tarih)|^(?:bugünün )?tarih(?:i)? (?:ne|nedir)|^ayın kaçı',value):return 'date'
    if re.fullmatch(r'(?:bugün )?günlerden (?:ne|nedir|hangi gün)', value):return 'date'
    if re.fullmatch(r"(?:şu an(?:da)? )?türkiye['’]?de saat kaç(?: oldu)?", value):return 'time'
    if re.search(r'^(?:yaver[, ]+)?(?:şu an |şuan )?saat (?:kaç|nedir)',value):return 'time'
    return ''

def time_answer(kind,now=None):
    now=turkey_now(now) + timedelta(days={'yesterday': -1, 'tomorrow': 1}.get(kind, 0))
    days=('Pazartesi','Salı','Çarşamba','Perşembe','Cuma','Cumartesi','Pazar')
    if kind == 'time':
        return f'Saat {now:%H:%M} (TSİ).'
    return f'{now.day} {MONTHS_TR[now.month-1]} {now.year} {days[now.weekday()]}.'

def wants_detail(text):return bool(re.search(r'ayrıntı|ayrinti|detay|uzun (?:anlat|açıkla)|adım adım',text.casefold()))

def image_terms(query):
    stop={'ara','göster','goster','bana','bir','ve','yaver','jarvis','için','ile','lütfen','nin','nın','nun','nün'}
    return {word for word in re.findall(r'[\w]+',query.casefold()) if len(word)>2 and word not in stop
            and not re.match(r'^(?:görsel|gorsel|resim|resm|fotoğraf|fotograf)',word)}
