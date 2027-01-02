"""Deterministic simple answers and shared Turkish speech rules; no model/network."""
from datetime import timedelta
from .time_format import MONTHS_TR, turkey_now
import re

VOICE_INSTRUCTIONS=('Sesli yanıtta önce sonucu 1–3 kısa, doğal Türkçe cümleyle söyle; kullanıcı ayrıntı isterse genişlet. '
                    'Madde listesi, dosya yolu, araç/komut adı veya tablo gerekiyorsa ekrana bırak, metnin devamında ver. '
                    'URL, uzun zaman damgası ve teknik kaynak ayrıntılarını seslendirme; arayüzde kalsın. '
                    'Fiyatta önce doğrulanmış fiyatı, para birimini ve kaynağı söyle. '
                    'Tarih sorusuna yalnız tarih ve günle cevap ver. Canlı veri yoksa uydurma. '
                    'Ses transkripti anlamlı bir soruya bağlanmıyorsa kısa bir netleştirme sorusu sor; '
                    'tahminle konum, haber veya fiyat üretme. Tanımadığın özel adı sırf bu yüzden anlamsız sayma.')

# The one length rule: the permanent prompt carries it, and the line of each turn may only name another length.
LENGTH_RULE=('Sonucu ilk cümlede söyle ve en çok 5 kısa satırda bitir; ayrıntıyı kullanıcı isteyince ver. '
             'İstenen metin, kod, liste veya rapor bu sınıra girmez, tam verilir.')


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


_COMPUTER_RE=re.compile(r"(?i)\b(?:bilgisayar|sistem|makine|pc)\w*")
_CHECKUP_RE=re.compile(r"(?i)\b(?:incele|tara|kontrol\s+et|denetle|analiz\s+et|gözden\s+geçir|teşhis\s+et|sağlık\s+(?:durumu|kontrolü))(?!m[ae]\b)\w*")
_ABOUT_HEALTH_RE=re.compile(r"(?i)güvenlik|sorun|hata|sağlı|yavaş|performans|genel\s+(?:durum|olarak)|risk")
_CHECKUP_TASK_RE=re.compile(r"(?i)https?://|\b(?:dosya|klasör|repo|proje|ürün|fiyat|toplam[ıa])\w*")


def asks_computer_checkup(query):
    """"Bilgisayarımı güvenlik ve sorunlar açısından incele": the whole computer, not one file, product or project."""
    value=str(query or '')
    return (len(value)<=200 and bool(_COMPUTER_RE.search(value) and _CHECKUP_RE.search(value) and _ABOUT_HEALTH_RE.search(value))
            and not _CHECKUP_TASK_RE.search(value))


# The Yaver page turns these parts into gauges and cards; the formats are the ones rich_content.py accepts.
CHECKUP_RULE=('Bilgisayar incelemesi: gövde en çok 120 kelime, şu sırayla ve yalnız gerçekten ölçtüklerinle: '
              '1) tek cümle genel durum; 2) ```yaver-system``` bloğu, içeriği JSON: {"title":"Kaynaklar","metrics":[{"label":"Bellek","value":1.9,"max":2.7,"unit":"GB"},'
              '{"label":"İşlemci","value":12,"unit":"%"}]}; 3) "## Kritik sorunlar" ve "## Önemli riskler": her madde "- **Ad:** tek kısa cümle"; '
              'sorun yoksa o başlığı yazma; 4) "## Çözüm önerileri": en çok 3 numaralı adım. '
              'Günlük, sürüm, yol ve ham ölçümleri yalnız en sondaki ```yaver-details``` bloğuna koy: {"title":"Ayrıntılar","items":[{"label":"...","value":"..."}]}. '
              'Ölçemediğini "ölçülemedi" diye söyle; "güvenli" veya "temiz" deme.')


def response_instructions(voice,values,query,review=False):
    detail=wants_detail(query)
    blocks=''.join(' '+rule for asked,rule in _BLOCK_RULES if asked.search(str(query or '')))
    if not voice and not detail and asks_computer_checkup(query):
        return CHECKUP_RULE+' '+CONVERSATION_RULE
    if review and not voice and not detail and values.get('textResponseLength','balanced')!='detailed':
        return REVIEW_RULE+' '+CONVERSATION_RULE
    return _length_rule(voice,values,detail)+blocks+' '+CONVERSATION_RULE


# "Yaver ile incele" turları: kullanıcı sonucu, riski ve yapacağını görmeli; teknik döküm açılır ayrıntıda kalır.
REVIEW_RULE=('İnceleme yanıtı (bu tur için yanıt uzunluğu tercihinin yerine geçer): gövde varsayılan olarak 60–100 kelime, en çok 3 kısa bölüm: '
             '**Sonuç** (1 cümle), **Risk** (beni gerçekten etkiliyor mu, ne kadar), **Ne yapmalı** (1–3 somut adım). '
             'CVE/PYSEC numaraları, paket sürümleri, dosya yolları, paket listeleri, önbellek yaşları ve ham ölçümler gövdeye yazılmaz; '
             'gerekiyorsa yanıtın EN SONUNA tek bir ```yaver-details``` kod bloğu ekle; içeriği JSON: '
             '{"title":"Teknik ayrıntılar","items":[{"label":"...","value":"..."}]}. '
             'Kullanıcı ayrıntı isterse kapsamlı anlat. "Bilinen açık bulunmadı" sistemin güvenli/temiz olduğu anlamına gelmez; '
             '"güvenli", "temiz" deme. Veri önbellekten geliyor ve eskiyse bunu tek cümleyle söyle, kesin hüküm verme, yeniden taramayı öner. '
             'Uygulanabilir düzeltme varsa mevcut onaylı işlemi (ör. güncelleme önizlemesi, Akıllı Tarama) doğrudan öner; '
             'uygulanıp sonucu doğrulanmadan "tamamlandı/düzeldi" deme. Veride olmayan bilgi üretme.')


CONVERSATION_RULE=('Konuşur gibi yaz: sonucu ve kullanıcıya etkisini söyle; PID, süre, sürüm listesi, günlük, snapshot ve doğrulama '
                   'ayrıntısını yalnız istenirse ver (İşlem Kayıtları\'nda durur). Kısa soruyu önce bu sohbetin son işine bağla; cevabı '
                   'zaten biliniyorsa araç çalıştırma. Kaynakta okumadığın özellik veya güvenlik düzeltmesini yazma.')


def _card(kind,**data):
    import json
    return f"\n```yaver-{kind}\n{json.dumps(data,ensure_ascii=False)}\n```\n"


_CALC_RULE=('Hesap: tek cümle açıklama yaz, sonucu şu kart hesaplar; sayıları kullanıcınınkiyle değiştir. '
            'Kullanıcının vermediği, kaynakta da okumadığın sayıyı uydurma; eksikse kart yerine onu sor.')

# The model is told a card's format only when the question asks for that kind of answer; every example is a block that
# rich_content.py shows as it is. News and video cards are made from the tool results (shown_answer), and a percentage,
# a unit, a currency or a tip needs one sentence, not a calculator.
_BLOCK_RULES=(
    (re.compile(r"(?i)^(?!.*\b(?:(?:dosya|klasör|metin|metn|belge|commit|ekran\s+görüntü)\w*|kod(?:u\w*|lar\w*)?\b)).*(?:karşılaştır|kıyasla|aras[ıi]ndaki\s+fark|"
                r"\bhangisi(?:ni)?\s+(?:daha|al|seç|öner|tercih|kullan)|\bm[ıiuü]\b.{1,60}\bm[ıiuü]\b.{0,20}(?:daha|al[ae]y?[ıi]m|almal|seç|öner|tercih|kullanay|kullanmal))",re.S),
     'Karşılaştırma: tek cümleyle hangisini neden önerdiğini söyle, kalanı şu karta koy ve metinde yineleme:'
     +_card('compare',title='A ve B',winner='A',verdict='Kime hangisi uygun, tek cümle',products=[
         {'name':'A','price':'...','specs':[{'label':'Özellik','value':'...'}],'pros':['...'],'cons':['...']},
         {'name':'B','price':'...','specs':[{'label':'Özellik','value':'...'}],'pros':['...'],'cons':['...']}])
     +'En çok 4 seçenek, seçenek başına en çok 5 özellik. Bilmediğin alanı ve açık kazanan yoksa `winner` alanını yazma.'),
    (re.compile(r"(?i)\bkredi\w*\b.{0,60}\b(?:taksit|faiz|vade|öde|hesapla)|\btaksit\w*\s+(?:hesapla|ne\s+kadar|kaç)",re.S),
     _CALC_RULE+_card('calc',mode='loan_emi',principal=100000,monthlyRate=3.5,months=12,currency='₺',note='Vergi ve masraflar dahil değildir.')),
    (re.compile(r"(?i)\bbileşik\s+(?:faiz|getiri)|\b(?:birikim|mevduat)\w*\b.{0,60}\b(?:faiz|getiri|yıl|hesapla)",re.S),
     _CALC_RULE+_card('calc',mode='compound',principal=10000,annualRate=30,years=3,monthlyContribution=0,currency='₺')),
    (re.compile(r"(?i)\b(?:watt?|kwh|elektrik)\w*\b.{0,60}\b(?:fatura|maliyet|tutar|kaç\s+(?:lira|tl)|ne\s+kadar\s+(?:yakar|öde|tutar))",re.S),
     _CALC_RULE+_card('calc',mode='power_cost',watts=300,hoursPerDay=5,days=30,kwhPrice=3.5,currency='₺')),
    (re.compile(r"(?i)\b(?:mb|gb|tb)\b.{0,60}\b(?:iner|inmesi|indir\w*)\b",re.S),
     _CALC_RULE+_card('calc',mode='download_time',sizeValue=50,sizeUnit='GB',speedMbps=100)),
    (re.compile(r"(?i)\byol\s+tarifi|\bharitada\b|\b\w*(?:dan|den|tan|ten)\s.{1,40}\snasıl\s+gid(?:er|il|ebil|ec)|\baras[ıi]\s+kaç\s+(?:km|kilometre|saat)",re.S),
     'Yer ve yol: tek cümle yanıt, sonra haritayı açan şu kart (tek yer için yalnız `location`):'
     +_card('map',origin='Başlangıç, il',destination='Varış, il')
     +'`distance` ve `duration` alanını yalnız bir kaynakta okuduysan ekle.'),
    (re.compile(r"(?i)\bhaberler|\bhaber\s+özet|\bgündem|\bson\s+dakika|\bneler\s+oldu"),
     'Haber: her biri "### 1. Başlık", altında en çok 2 kısa cümle ve yayın tarihi; giriş ve kapanış yazma.'),
)


def _length_rule(voice,values,detail):
    if voice:
        expanded=detail or values.get('voiceResponseLength','short')=='detailed'
        return VOICE_INSTRUCTIONS+(' Kullanıcı ayrıntılı sesli yanıt seçti; açıklamayı genişlet.' if expanded else
                                   ' Sesli tercih kısa; giriş cümlesi kurma.')
    length='detailed' if detail else values.get('textResponseLength','balanced')
    tail=' İstenmedikçe "Özet" bölümü ve kaynak listesi ekleme.'
    return {'short':'Yazılı tercih kısa: doğrudan 1–3 cümle; istenen metin, kod veya liste tam verilir.',
            'detailed':'Yazılı tercih ayrıntılı: sonucu yine ilk cümlede söyle, sonra gereken açıklama ve adımları ver.'
            }.get(length,'Yazılı tercih dengeli: '+LENGTH_RULE)+tail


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

_NO_DETAIL_RE=re.compile(r'(?:ayrıntı|ayrinti|detay)(?:s[ıi]z|(?:y?[ae]|l[ıi]|lar\w*)?\s+(?:istemi|girme|verme|gerek\s+yok|anlatma|olmasın|olmadan))')

def wants_detail(text):
    value=text.casefold()
    return not _NO_DETAIL_RE.search(value) and bool(re.search(r'ayrıntı|ayrinti|detay|uzun (?:anlat|açıkla)|kapsamlı|adım adım',value))

def image_terms(query):
    stop={'ara','göster','goster','bana','bir','ve','yaver','jarvis','için','ile','lütfen','nin','nın','nun','nün'}
    return {word for word in re.findall(r'[\w]+',query.casefold()) if len(word)>2 and word not in stop
            and not re.match(r'^(?:görsel|gorsel|resim|resm|fotoğraf|fotograf)',word)}


_FENCE_RE=re.compile(r"```.*?(?:```|$)",re.S)
_SENT_RE=re.compile(r"(?<=[.!?…])\s+(?=[A-ZÇĞİÖŞÜ0-9*`(“\"])")
_HEAD_RE=re.compile(r"^\s*(?:#{1,4}\s+.+|\*\*[^*]{2,80}\*\*\s*:?)\s*$")
_ACTION_RE=re.compile(r"(?i)yapmal|çözüm|öneri|adım|what to do")
_RISK_RE=re.compile(r"(?i)risk|etkil")
_RESULT_RE=re.compile(r"(?i)sonuç|genel\s+durum|özet|kritik")
_LIST_RE=re.compile(r"^\s*(?:\d+[.)]|[-•*])\s+")


def review_body_words(text):
    """Visible body words of an answer; fenced blocks (collapsible details) excluded."""
    return len(_FENCE_RE.sub(' ',str(text or '')).split())


def _plain(s):
    return re.sub(r"\s+"," ",str(s).replace('**','').replace('`','')).strip()


def _chunks(text,size=240):
    out,cur=[],''
    for sent in _SENT_RE.split(_plain(text)):
        while len(sent)>size:
            cut=sent.rfind(' ',0,size) if ' ' in sent[:size] else size
            cut=cut if cut>0 else size
            if cur:out.append(cur);cur=''
            out.append(sent[:cut].strip());sent=sent[cut:].strip()
        if cur and len(cur)+1+len(sent)>size:out.append(cur);cur=sent
        else:cur=(cur+' '+sent).strip()
    if cur:out.append(cur)
    return out


def fold_review_answer(text,limit=110):
    """A 'Yaver ile incele' answer the model wrote too long: keep result, risk and actions in the body and move
    every other sentence, unchanged, into one collapsed `yaver-details` block. Nothing is dropped; when it cannot
    be folded safely the answer is returned as is."""
    import json
    value=str(text or '').strip()
    if not value or '```yaver-details' in value or '```details' in value or review_body_words(value)<=limit:
        return text
    if '```' in value:return text
    keep,moved=[],[]
    blocks=[b for b in re.split(r"\n\s*\n",value) if b.strip()]
    action_seen=any(_HEAD_RE.match(b.splitlines()[0]) and _ACTION_RE.search(b.splitlines()[0]) for b in blocks)
    for i,block in enumerate(blocks):
        lines=block.splitlines()
        head=lines[0] if _HEAD_RE.match(lines[0]) else ''
        body='\n'.join(lines[1:] if head else lines).strip()
        is_list=bool(body) and all(_LIST_RE.match(l) for l in body.splitlines() if l.strip())
        if (head and _ACTION_RE.search(head)) or (not action_seen and is_list):
            keep.append(block);continue
        sentences=[s for s in _SENT_RE.split(body) if s.strip()]
        # The result stays in sight, with or without a heading of its own.
        take=2 if i==0 or (head and _RESULT_RE.search(head)) else 1 if head and _RISK_RE.search(head) else 0
        if take==1 and len(sentences)>1 and len(sentences[0].split())<6:take=2
        if take:
            keep.append(((head+'\n') if head else '')+' '.join(sentences[:take]))
            rest=' '.join(sentences[take:])
            if rest.strip():moved.append(rest)
        else:
            moved.append(((_plain(head).rstrip(':')+': ') if head else '')+body)
    if not moved or not any(_ACTION_RE.search(b.splitlines()[0]) or _LIST_RE.search(b) for b in keep):
        return text
    items=[c for m in moved for c in _chunks(m)]
    if len(items)>24:return text
    details={'title':'Teknik ayrıntılar','items':[{'label':'','value':c} for c in items]}
    return '\n\n'.join(keep)+'\n\n```yaver-details\n'+json.dumps(details,ensure_ascii=False)+'\n```'
