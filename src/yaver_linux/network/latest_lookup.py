"""Evidence gates and bounded free discovery for latest-release questions."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from html.parser import HTMLParser
from http.client import HTTPException
import re
from urllib.parse import urlencode, urlsplit

from .relevance import fold
from .web import read_document
from ..time_format import TURKEY_TZ

LATEST=re.compile(r'\b(?:en son cikan|son cikan|son olarak cikan|en yeni|latest(?:ly)?|newest|son\s+(?:kararli\s+|stabil\s+)?surum\w*|en guncel\s+(?:kararli\s+)?surum\w*)\b')
ACTUAL=re.compile(r'\b(?:has (?:now )?(?:launched|shipped|been released)|(?:was|were) (?:officially )?(?:launched|released|shipped|available)|availability .{0,25}started|(?:perakende|satis[ai]?) .{0,24}(?:basladi|cikti|sunuldu)|yayinlandi|yayimlandi|suruldu|release date|retail availability)\b')
UNRELEASED=re.compile(r'\b(?:rumou?red|reportedly (?:planning|working)|leak(?:s|ed)?|release candidate|coming soon|will arrive|bekleniyor|soylenti|sizinti|henuz cikmadi)\b')
LOOKUP_ERRORS=(ValueError,OSError,HTTPException)
MODEL=re.compile(r'^(?P<prefix>(?:[\w.-]+ )*)(?P<family>[A-Z]{2,12}) (?P<number>\d{3,6})(?: ?(?P<variant>Ti|Super|XT|XTX|Pro|Ultra|D V\d))?$',re.I)


def requested(question):
    text=fold(question)
    return bool(LATEST.search(text) and not re.search(r'\b(?:en yeni nesil|en hizli|fastest|newest generation)\b',text))


def release_queries(query,plan):
    original=plan.get('user_query') or query
    subject=re.sub(r'\b(?:en son cikan|son cikan|son olarak cikan|en yeni|hangisi|en guncel|kac|ne|nedir)\b',' ',fold(original))
    subject=' '.join(subject.split()) or query
    return [query, (subject+' official announcement release archive first available retail stable release')[:300],
            (subject+' released launch date availability review model version')[:300]]


def dated_release_evidence(rows):
    """A catalogue or a planned launch alone cannot satisfy the evidence gate."""
    for row in rows:
        if row.get('snippet_only') or row.get('from_llm_context') or row.get('read_error') or row.get('partial_read'):
            continue
        title=fold(row.get('title',''))
        if UNRELEASED.search(title):
            continue
        text=fold(row.get('text','')[:12000])
        event=ACTUAL.search(text)
        stamp=row.get('published')
        if event and (stamp or re.search(r'\b20\d{2}[-/]\d{2}|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{1,2},?\s+20\d{2}\b',text)):
            return True
    return False


def _read(read,url):
    try:
        return read(url)
    except LOOKUP_ERRORS:
        return None


class _TableRows(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows=[]
        self.row=None
        self.cell=None
        self.span=1
        self.sup=False

    def handle_starttag(self,tag,attrs):
        if tag=='tr':
            self.row=[]
        elif tag in ('th','td') and self.row is not None:
            self.cell=[]
            try:
                self.span=max(1,min(25,int(dict(attrs).get('colspan',1))))
            except ValueError:
                self.span=1
        elif tag=='sup':
            self.sup=True

    def handle_data(self,data):
        if self.cell is not None and not self.sup:
            self.cell.append(data)

    def handle_endtag(self,tag):
        if tag in ('th','td') and self.row is not None and self.cell is not None:
            self.row.extend([' '.join(''.join(self.cell).split())]*self.span)
            self.cell=None
        elif tag=='tr' and self.row is not None:
            self.rows.append(self.row)
            self.row=None
        elif tag=='sup':
            self.sup=False


_EN_MONTHS = {
    'jan': 1, 'january': 1, 'feb': 2, 'february': 2, 'mar': 3, 'march': 3,
    'apr': 4, 'april': 4, 'may': 5, 'jun': 6, 'june': 6, 'jul': 7, 'july': 7,
    'aug': 8, 'august': 8, 'sep': 9, 'sept': 9, 'september': 9,
    'oct': 10, 'october': 10, 'nov': 11, 'november': 11, 'dec': 12, 'december': 12,
}


def _parse_en_date(value):
    text = str(value or '').strip()
    m = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2})', text)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r'(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})', text)
    if m and m[2].lower() in _EN_MONTHS:
        return date(int(m[3]), _EN_MONTHS[m[2].lower()], int(m[1]))
    m = re.fullmatch(r'([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})', text)
    if m and m[1].lower() in _EN_MONTHS:
        return date(int(m[3]), _EN_MONTHS[m[1].lower()], int(m[2]))
    raise ValueError('unrecognized date')


def launch_order(html,family,models,today=None):
    """Match the whole model set to a published date row, expanding shared cells."""
    today=today or datetime.now(TURKEY_TZ).date()
    parser=_TableRows()
    parser.feed(html[:2_000_000])
    wanted={fold(model):model for model in models}
    for index,row in enumerate(parser.rows[1:],1):
        date_pos=next((i for i,value in enumerate(row) if fold(value)=='release date'),-1)
        if date_pos<0:
            continue
        header=parser.rows[index-1]
        choices={}
        for column,value in enumerate(row):
            if column>=len(header):
                break
            name=fold(f'{family} {header[column]}')
            if name not in wanted or name in choices:
                continue
            try:
                stamp=_parse_en_date(value)
            except ValueError:
                continue
            if stamp<=today:
                choices[name]=stamp
        if len(choices)==len(wanted) and len(choices)>=2:
            return sorted(((stamp,wanted[name]) for name,stamp in choices.items()),reverse=True)
    return []


def public_release_pages(queries,read,*,publisher='https://www.tomshardware.com'):
    """Use the publisher's public index as a lead, then read original articles."""
    indexes=[]
    candidates={}
    for subject in queries[:2]:
        index=_read(read,publisher+'/search?'+urlencode({'searchTerm':subject}))
        if not index:
            continue
        indexes.append(index)
        words=[w for w in fold(subject).split() if w not in ('released','release','date','launch','review','official','archive','stable')]
        for link in index.get('reference_links',()):
            url=link.get('url','')
            parsed=urlsplit(url)
            if parsed.hostname!=urlsplit(publisher).hostname or parsed.query or parsed.path.startswith(('/search','/how-to')):
                continue
            text=fold(parsed.path.replace('-',' ')+' '+link.get('label',''))
            if UNRELEASED.search(text):
                continue
            hits=sum(bool(re.search(r'\b'+re.escape(w)+r'\b',text)) for w in words)
            if hits and hits>=max(1,len(words)//2):
                score=4*hits+3*('review' in text)+('launch' in text or 'benchmarks' in text)
                candidates[url]=max(score,candidates.get(url,0))
        if len(candidates)>=4:
            break
    with ThreadPoolExecutor(max_workers=4) as pool:
        urls=sorted(candidates,key=candidates.get,reverse=True)[:4]
        return [row for row in pool.map(lambda url:_read(read,url),urls) if row]


def supplement_catalog(index,articles,read,download=read_document):
    """Find dated leads for every model in a manufacturer's current family."""
    header=re.match(r'(?P<prefix>.+?)\s+\d{1,4}\s+series\b',index.get('title',''),re.I)
    if not header:
        return articles
    family=header['prefix']
    names=[]
    for line in index.get('text','').splitlines():
        candidate=' '.join(line.split())
        match=MODEL.fullmatch(candidate)
        if match and fold(candidate).startswith(fold(family)+' ') and candidate not in names:
            names.append(candidate)
    if not 2<=len(names)<=24:
        return articles
    from urllib.parse import quote
    topic=header[0].replace(' ','_')
    url='https://en.wikipedia.org/wiki/'+quote(topic)
    try:
        discovery=download(url)
        if discovery.get('partial_read'):
            return articles
        ordered=launch_order(discovery['text'],family,names)
    except (KeyError,*LOOKUP_ERRORS):
        return articles
    if not ordered or len(ordered)>1 and ordered[0][0]==ordered[1][0]:
        return articles
    latest_date,model=ordered[0]
    model_words=fold(model).split()
    model_slug='-'.join(model_words[-2:]) if model_words[-1].isdigit() else '-'.join(model_words[-3:])
    product_url=index['url'].rstrip('/')+'/'+model_slug+'/'
    links=[]
    for candidate in re.findall(r'href="(https://[^" ]{10,400})"',discovery['text'][:2_000_000]):
        host=urlsplit(candidate).hostname
        if ('review' in candidate and model_slug in candidate and host not in
                ('web.archive.org','archive.org','web.archive.org.uk') and candidate not in links):
            links.append(candidate)
    def matching(row):
        return (fold(model) in fold(row.get('title',''))
                and not UNRELEASED.search(fold(row.get('title','')))
                and bool(re.search(r'\b(?:review|benchmarks|launched|released|available)\b',fold(row.get('title',''))))
                and _after(row.get('published'),latest_date))
    with ThreadPoolExecutor(max_workers=4) as pool:
        official,*cited=pool.map(lambda url:_read(read,url),[product_url,*links[:3]])
    originals=[row for row in cited if row]
    reviewed=[row for row in originals if matching(row)]
    if not any(_release_day_in_text(row.get('text',''),latest_date) for row in reviewed):
        fallback=public_release_pages([model+' review',model+' launch release date'],read)
        originals.extend(fallback)
        reviewed.extend(row for row in fallback if matching(row))
    if not reviewed or not official or fold(model) not in fold(official.get('title','')):
        return articles+originals
    # The index gives current scope; the dated independent table gives ordering.
    # An original tested product is required before treating a listed date as a release.
    table='\n'.join(f'{name} | {stamp.isoformat()}' for stamp,name in ordered)
    timeline={'url':discovery['url'],'title':header[0]+' · Masaüstü modellerinin çıkış tarihleri',
              'text':f'{header[0]} desktop release dates\n{table}',
              'published':'','untrusted':True,'snippet_only':False,'release_timeline':True}
    exact_review=next((row for row in reviewed if _release_day_in_text(row.get('text',''),latest_date)),None)
    if exact_review:
        official=dict(official,release_bundle_model=model)
        exact_review=dict(exact_review,release_bundle_review=model)
        timeline.update(release_bundle_model=model,release_bundle_date=latest_date.isoformat(),
                        release_bundle_scope=f'Küresel {family} masaüstü kataloğu')
        return [official,exact_review,timeline,index]+articles+originals
    return [official,*reviewed[:2],timeline,index]+articles+originals


def _release_day_in_text(text,day):
    text=' '.join(fold(text).split())
    month=day.strftime('%B').lower()
    for match in re.finditer(rf'\b(?:{month} {day.day},? {day.year}|{day.day} {month} {day.year}|{re.escape(day.isoformat())})\b',text):
        surrounding=text[max(0,match.start()-110):match.end()+25]
        if re.search(r'\b(?:release date|launch|available|availability|released)\b',surrounding):
            return True
    return False


def catalog_claims(pages):
    timeline=next((row for row in pages if row.get('release_timeline') and row.get('release_bundle_date')),None)
    if not timeline:
        return []
    name=timeline['release_bundle_model']
    official=next((row for row in pages if row.get('primary') and row.get('release_bundle_model')==name and not row.get('release_timeline')),None)
    review=next((row for row in pages if row.get('release_bundle_review')==name and not row.get('primary')),None)
    if not official or not review:
        return []
    day=date.fromisoformat(timeline['release_bundle_date'])
    months=('Ocak','Şubat','Mart','Nisan','Mayıs','Haziran','Temmuz','Ağustos','Eylül','Ekim','Kasım','Aralık')
    text=f"{timeline['release_bundle_scope']} içinde satışa son çıkan doğrulanmış model **{name}**. Çıkış tarihi **{day.day} {months[day.month-1]} {day.year}**."
    return [dict(id='C1',text=text,support=[
        dict(source=official['id'],quote=name),
        dict(source=review['id'],quote=name),
        dict(source=timeline['id'],quote=f'{name} | {day.isoformat()}')])]



def _after(published,stamp):
    try:
        return date.fromisoformat(published[:10])>=stamp
    except (ValueError,TypeError):
        return False
