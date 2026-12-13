"""Brave official REST endpoints. No retries, no query credentials, bounded JSON."""
from datetime import datetime, timezone
import json,re,ssl,http.client,zlib,socket,time
from .errors import ResearchError
from urllib.parse import urlencode
from .services import PinnedHTTPS
from .web import safe_url,publication_date
from ..credentials import SecretStore
from ..time_format import TURKEY_TZ

PATHS={kind:'/res/v1/'+segment+'/search' for kind,segment in
       (('web','web'),('news','news'),('images','images'),('videos','videos'))}
LLM_CONTEXT_PATH='/res/v1/llm/context'


def clean(value,limit=800): return re.sub('<[^>]*>',' ',str(value or ''))[:limit]


def _clean_context_text(value,limit=14000):
    text=re.sub(r'[\u200e\u200f\u202a-\u202e\u2066-\u2069\x00-\x08\x0b\x0c\x0e-\x1f]+',' ',str(value or '')).replace('\xa0',' ')
    text=re.sub(r'(?is)<\s*(?:script|style)\b[^>]*>.*?<\s*/\s*(?:script|style)\s*>',' ',text)
    text=re.sub(r'[ \t]+',' ',text)
    text=re.sub(r'\n{3,}','\n\n',text)
    return text.strip()[:limit]


def _parse_epoch(value):
    if value is None or isinstance(value,bool):
        return ''
    try:
        ts=float(value)
    except (ValueError,TypeError):
        return ''
    if ts>10_000_000_000:
        ts/=1000.0
    if not 1_000_000_000<=ts<=4_102_444_800:
        return ''
    return datetime.fromtimestamp(ts,timezone.utc).astimezone(TURKEY_TZ).isoformat(timespec='seconds')


def _extract_dates(meta):
    if not isinstance(meta,dict):
        return '','',''
    explicit_pub=next((date for key in ('published','published_time','datePublished','page_age')
                       if (date:=publication_date(meta.get(key,'')))),'')
    explicit_mod=next((date for key in ('modified','modified_time','dateModified')
                       if (date:=publication_date(meta.get(key,'')))),'')
    age_val=meta.get('age')
    age_candidates=age_val if isinstance(age_val,(list,tuple)) else [age_val] if age_val else []
    parsed_ages=[]
    for candidate in age_candidates:
        if isinstance(candidate,str) and candidate.strip():
            d=publication_date(candidate)
            if d:
                parsed_ages.append(d)
    age_date=next((d for d in parsed_ages if 'T' in d),parsed_ages[0] if parsed_ages else '')
    published=explicit_pub or age_date
    modified=explicit_mod if (explicit_mod and explicit_mod!=published) else ''
    crawled=_parse_epoch(meta.get('fetched_content_timestamp'))
    return published,modified,crawled


def parse_llm_context(data,retrieved=None):
    if not isinstance(data,dict): raise ValueError('Brave LLM Context yanıtı geçersiz.')
    grounding=data.get('grounding')
    if not isinstance(grounding,dict): raise ValueError('Brave LLM Context grounding yapısı geçersiz.')
    generic=grounding.get('generic',[])
    if not isinstance(generic,list): raise ValueError('Brave LLM Context içerik listesi geçersiz.')
    raw_sources=data.get('sources') or {}
    meta_by_url={}
    if isinstance(raw_sources,dict):
        for raw_url,meta in raw_sources.items():
            if not isinstance(meta,dict): continue
            try: norm=safe_url(raw_url)
            except ValueError: continue
            meta_by_url[norm]=meta
    elif isinstance(raw_sources,list):
        for meta in raw_sources:
            if not isinstance(meta,dict): continue
            try: norm=safe_url(meta.get('url'))
            except ValueError: continue
            meta_by_url[norm]=meta
    retrieved_stamp=retrieved or datetime.now(TURKEY_TZ).isoformat(timespec='seconds')
    hits=[];seen=set()
    for item in generic[:25]:
        if not isinstance(item,dict): continue
        try: url=safe_url(item.get('url'))
        except ValueError: continue
        if url in seen: continue
        raw_snippets=item.get('snippets',[])
        if not isinstance(raw_snippets,list): raw_snippets=[]
        cleaned_chunks=[_clean_context_text(chunk,limit=4000) for chunk in raw_snippets if isinstance(chunk,str)]
        cleaned_chunks=[chunk for chunk in cleaned_chunks if chunk]
        meta=meta_by_url.get(url,{})
        fallback_desc=_clean_context_text(meta.get('snippet') or meta.get('description') or '',limit=800)
        full_text='\n\n'.join(cleaned_chunks)[:14000] if cleaned_chunks else fallback_desc
        if not full_text: continue
        seen.add(url)
        published,modified,crawled=_extract_dates(meta)
        title=clean(item.get('title') or meta.get('title') or meta.get('hostname') or 'Kaynak',200).strip() or 'Kaynak'
        snippet=fallback_desc or _clean_context_text(cleaned_chunks[0],limit=800)
        hits.append({
            'url':url,
            'target_url':url,
            'title':title,
            'snippet':snippet[:800],
            'text':full_text,
            'published':published,
            'published_source':'provider_metadata' if published else '',
            'modified':modified,
            'crawled':crawled,
            'retrieved':retrieved_stamp,
            'rank':len(hits)+1,
            'content_kind':'web',
            'is_official':False,
            'is_page_read':False,
            'verification_status':'provider_extract',
            'selection_reason':'',
            'site_name':clean(meta.get('site_name',''),120).strip(),
            'hostname':clean(meta.get('hostname',''),120).strip(),
            'snippet_only':not bool(cleaned_chunks),
            'untrusted':True,
            'from_llm_context':True,
            'provider':'Brave LLM Context',
            'search_engine':'brave',
        })
        if len(hits)>=10: break
    if not hits: raise ValueError('Brave LLM Context okunabilir sonuç döndürmedi.')
    return {'hits':hits,'images':[],'provider':'Brave LLM Context','grounding':True}


def parse_results(data,kind):
    if not isinstance(data,dict): raise ValueError('Brave yanıtı geçersiz.')
    container=data.get('web',{}) if kind=='web' else data
    rows=container.get('results',[]) if isinstance(container,dict) else None
    if not isinstance(rows,list): raise ValueError('Brave sonuç listesi geçersiz.')
    hits=[];images=[];seen=set()
    for item in rows[:30]:
        if not isinstance(item,dict): continue
        try: url=safe_url(item.get('url'))
        except ValueError: continue
        if url in seen: continue
        seen.add(url)
        published=next((date for key in ('page_age','published','published_time','datePublished')
                        if (date:=publication_date(item.get(key,'')))), '')
        hit={'url':url,'target_url':url,'title':clean(item.get('title','Kaynak'),200),
             'snippet':clean(item.get('description','')),'published':published,
             'published_source':'provider_metadata' if published else '',
             'rank':len(hits)+1,'content_kind':kind,'is_official':False,'is_page_read':False,
             'verification_status':'unverified_lead','selection_reason':'',
             'provider':'Brave Search','search_engine':'brave'}
        if kind=='images':
            props=item.get('properties',{});thumbnail=item.get('thumbnail',{})
            if not isinstance(props,dict) or not isinstance(thumbnail,dict): continue
            try: image=safe_url(props.get('url') or thumbnail.get('src'))
            except ValueError: continue
            images.append({'image_url':image,'source_url':url,'title':hit['title'],
                           'rights':clean(item.get('copyright') or item.get('license') or 'Kullanım hakkı doğrulanmadı.',300),
                           'association':'Görsel arama sonucu; görüntü içeriği analiz edilmedi.'})
        hits.append(hit)
        if len(hits)>=8: break
    if not hits: raise ValueError('Brave okunabilir sonuç döndürmedi.')
    return {'hits':hits,'images':images[:6],'provider':'Brave Search'}


class BraveSearch:
    def __init__(self,store=None,connection_factory=None):
        self.store=store or SecretStore();self.connection_factory=connection_factory or PinnedHTTPS
        self.trace=[]

    def _authorized_key(self,query):
        from ..memory_store import credential
        if not isinstance(query,str) or not 2<=len(query)<=300 or credential(query):
            raise ValueError('Arama sorgusu geçersiz veya gizli bilgi içeriyor.')
        try: key=self.store.get('brave-search')
        except ValueError: raise ValueError('Brave Search güvenli kimlik deposu okunamadı; anahtarı yeniden girmek yerine depo kilidini/erişimini kontrol et.') from None
        if not key: raise ValueError('Brave Search anahtarı eklenmedi; kota tüketen istek yapılmadı.')
        return key

    def _get_json(self,path,params,*,limit=1_000_000,timeout=8,label='Brave Search'):
        key=self._authorized_key(params.get('q',''))
        connection=None;started=time.monotonic();event={'provider':'brave','host':'api.search.brave.com','endpoint':'context' if path==LLM_CONTEXT_PATH else 'search','status':None}
        self.trace.append(event);self.trace=self.trace[-8:]
        try:
            connection=self.connection_factory('api.search.brave.com',timeout=timeout,context=ssl.create_default_context())
            connection.request('GET',path+'?'+urlencode(params),headers={
                'X-Subscription-Token':key,'Accept':'application/json','Accept-Encoding':'identity',
                'User-Agent':'YaverLinux/0.3'})
            response=connection.getresponse();event['status']=response.status;raw=response.read(limit+1)
            if len(raw)>limit: raise ValueError(f'{label} yanıt biçimi veya boyutu geçersiz.')
            if str(response.getheader('Content-Encoding','') or '').strip().lower()=='gzip':
                try:
                    decompressor=zlib.decompressobj(16+zlib.MAX_WBITS)
                    raw=decompressor.decompress(raw,limit+1)
                    if decompressor.unconsumed_tail or not decompressor.eof:
                        raise ValueError(f'{label} sıkıştırılmış yanıt boyutu/akışı geçersiz.')
                except zlib.error:
                    raise ValueError(f'{label} sıkıştırılmış yanıtı çözümlenemedi.') from None
                if len(raw)>limit: raise ValueError(f'{label} yanıt biçimi veya boyutu geçersiz.')
            if response.status==401: raise ResearchError('auth','Brave Search anahtarı geçersiz veya reddedildi (HTTP 401).',401)
            if response.status==403: raise ResearchError('forbidden',f'{label} erişim yetkisi reddedildi (HTTP 403); anahtarın ürün/plan yetkisini kontrol et.',403)
            if response.status==429:
                try:retry_after=max(1,min(300,int(response.getheader('Retry-After','60'))))
                except (TypeError,ValueError):retry_after=60
                try: quota='QUOTA' in str(json.loads(raw).get('error',{}).get('code','')).upper()
                except (ValueError,AttributeError): quota=False
                raise ResearchError('quota' if quota else 'rate_limit','Brave Search '+('kota sınırına' if quota else 'istek hız sınırına')+' ulaşıldı (HTTP 429); otomatik tekrar yapılmadı.',429,retry_after)
            if response.status==422: raise ValueError(f'{label} sorgu ayarlarını kabul etmedi (HTTP 422); bu hata anahtarın geçersiz olduğunu göstermez.')
            if response.status!=200: raise ResearchError('server' if response.status>=500 else 'http',f'{label} isteği tamamlanamadı (HTTP {response.status}).',response.status)
            mime=response.getheader('Content-Type','').split(';')[0].strip().lower()
            if mime!='application/json': raise ValueError(f'{label} yanıt biçimi veya boyutu geçersiz.')
            try: return json.loads(raw)
            except ValueError: raise ValueError(f'{label} JSON yanıtı geçersiz.') from None
        except TimeoutError: raise ResearchError('timeout',f'{label} zaman aşımına uğradı; anahtar silinmedi, otomatik tekrar yapılmadı.') from None
        except socket.gaierror: raise ResearchError('dns',f'{label} alan adı çözümlenemedi (DNS); anahtar değiştirilmedi.') from None
        except ssl.SSLError: raise ResearchError('tls',f'{label} TLS sertifikası doğrulanamadı; güvenlik denetimi kapatılmadı.') from None
        except (OSError,http.client.HTTPException): raise ValueError(f'{label} ağ bağlantısı kurulamadı; internet/DNS/TLS erişimini kontrol et, anahtarı yeniden girmen gerekmiyor.') from None
        finally:
            event['duration_ms']=round((time.monotonic()-started)*1000)
            if connection is not None:connection.close()

    def search(self,query,kind='web',recent=False,country='TR',search_lang='tr',ui_lang='tr-TR',freshness=None):
        if kind not in PATHS: raise ValueError('Desteklenmeyen Brave arama türü.')
        params={'q':query,'count':8,'safesearch':'strict','spellcheck':'false'}
        if search_lang: params['search_lang']=search_lang
        if country: params['country']=country
        if kind in ('web','news','videos'):
            if ui_lang: params['ui_lang']=ui_lang
            effective_freshness=freshness if freshness is not None else ('pd' if recent else '')
            if effective_freshness: params['freshness']=effective_freshness
        data=self._get_json(PATHS[kind],params,limit=1_000_000,timeout=8,label='Brave Search')
        return parse_results(data,kind)

    def llm_context(self,query,kind='web',recent=False,country=None,search_lang=None,ui_lang=None,
                    freshness=None,count=10,maximum_number_of_tokens=8192,maximum_number_of_urls=8):
        if kind not in ('web','news'): raise ValueError('Desteklenmeyen Brave LLM Context arama türü.')
        params={
            'q':query,
            'count':max(1,min(20,int(count))),
            'maximum_number_of_tokens':max(1024,min(32768,int(maximum_number_of_tokens))),
            'maximum_number_of_urls':max(1,min(50,int(maximum_number_of_urls))),
            'enable_source_metadata':'true',
            'safesearch':'strict',
            'spellcheck':'false',
            'context_threshold_mode':'strict',
        }
        if country: params['country']=country
        if search_lang: params['search_lang']=search_lang
        if ui_lang: params['ui_lang']=ui_lang
        if freshness: params['freshness']=freshness
        elif recent: params['freshness']='pd'
        data=self._get_json(LLM_CONTEXT_PATH,params,limit=2_000_000,timeout=12,label='Brave LLM Context')
        return parse_llm_context(data)
