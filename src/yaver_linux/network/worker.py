import json
import sys
import socket
import ssl
import http.client
import argparse
import re
import time
from .errors import category
from pathlib import Path
from .web import research, summarize
from .services import locate, forecast, get_json
from .search import SearchBroker


def main():
    from .budget import SearchBudget
    from .serper_budget import SerperBudget
    from .exa_budget import ExaBudget
    from .tavily_budget import TavilyBudget
    from .search_order import PROVIDER_LABELS
    parser=argparse.ArgumentParser();parser.add_argument('--budget',type=Path);parser.add_argument('--daily-cap',type=int,default=50)
    parser.add_argument('--serper-budget',type=Path)
    parser.add_argument('--research-cache',type=Path)
    parser.add_argument('--exa-budget',type=Path)
    parser.add_argument('--tavily-budget',type=Path)
    parser.add_argument('--task-id')
    parser.add_argument('--task-cap',type=int)
    args=parser.parse_args()
    task=None
    if args.task_id is not None or args.task_cap is not None:
        if (args.budget is None or not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',args.task_id or '')
            or args.task_cap is None or not 0<=args.task_cap<=500):
            parser.error('A task budget requires a ledger, an identifier and a limit from 0 to 500.')
        task=(args.task_id,args.task_cap)
    budget=SearchBudget(args.budget,task=task);budget.daily_limit=min(50,max(0,args.daily_cap))
    serper_budget_path=args.serper_budget or (args.budget.parent/'serper-budget.sqlite3' if args.budget is not None else None)
    serper_budget=SerperBudget(serper_budget_path)
    exa_budget_path=args.exa_budget or (args.budget.parent/'exa-budget.sqlite3' if args.budget is not None else None)
    tavily_path=args.tavily_budget or (args.budget.parent/'tavily-budget.sqlite3' if args.budget is not None else None)
    broker=SearchBroker(budget=budget,serper_budget=serper_budget,exa_budget=ExaBudget(exa_budget_path),
                        tavily_budget=TavilyBudget(tavily_path))
    from .research_cache import ResearchCache, cached_forecast
    cache = ResearchCache(args.research_cache) if args.research_cache else None
    for line in sys.stdin:
        data={};started=time.monotonic();broker.begin_request();failure_reason='';failure_type=''
        try:
            if len(line) > 8000:
                raise ValueError('Ağ isteği boyut sınırı aşıldı.')
            data = json.loads(line)
            broker.request_limit=min(3,max(0,int((data.get('research_plan') or {}).get('_remaining_calls',3))))
            if data['op'] == 'locate':
                result = {'places': locate(data['query'])}
            elif data['op'] == 'weather':
                from .research_cache import store_weather_forecast
                req_days = data.get('days', 1)
                cal_week = bool(data.get('calendar_week', False))
                wknd = bool(data.get('weekend_only', False))
                q_txt = str(data.get('question') or '')
                result = cached_forecast(
                    cache, data['place'], req_days,
                    calendar_week=cal_week, weekend_only=wknd, question=q_txt,
                )
                if not result:
                    result = forecast(
                        data['place'], req_days,
                        calendar_week=cal_week, weekend_only=wknd, question=q_txt, cache=cache,
                    )
                    if cache and cache.usable:
                        store_weather_forecast(cache, data['place'], result)
            elif data['op']=='market':
                from .market import crypto,gold_gram_spot
                result=gold_gram_spot() if data['product']=='XAU-TRY-GRAM' else crypto(data['product'])
            elif data['op']=='exchange':
                from .market import exchange
                result=exchange(data['pair'])
            elif data['op'] in ('check_provider','check_exa'):
                provider=data.get('provider','exa')
                if provider not in PROVIDER_LABELS:
                    raise ValueError('Bilinmeyen arama sağlayıcısı.')
                broker.request_limit=1
                found=broker.search('Linux kernel official documentation','web',provider=provider,force=True,
                                    use_context=False,max_age=8,configured=bool(data.get('configured')),
                                    serper_configured=bool(data.get('serper_configured')),
                                    exa_configured=bool(data.get('exa_configured')),exa_mode=data.get('exa_mode','lite'),
                                    tavily_configured=bool(data.get('tavily_configured')),tavily_mode=data.get('tavily_mode','basic'))
                result={'provider_check':True,'provider':PROVIDER_LABELS[provider],'cached':found['cached'],'hits':len(found['hits']),
                        'diagnostics':{'stage':'provider_connection','api_attempts':broker.request_calls,
                                       'http':getattr(broker,provider).trace}}
            elif data['op'] == 'tavily_usage':
                if not data.get('tavily_configured'):
                    raise ValueError('Tavily API anahtarı eklenmedi.')
                result={'tavily_usage':broker.tavily.usage(),
                        'diagnostics':{'stage':'tavily_usage','api_attempts':1,'http':broker.tavily.trace}}
            elif data['op'] == 'news':
                from .ready_agenda import serve_feed_agenda
                result = serve_feed_agenda(cache, data['research_plan'], data)
            elif data['op'] == 'search':
                recent=data.get('recent',False);query=data['query'];kind=data.get('kind','web')
                from .public_search import open_sources
                found=open_sources(data) or broker.search(query,kind,recent,data.get('provider','brave'),data.get('endpoint',''),
                                    data.get('configured',False),data.get('force',False),
                                    serper_configured=bool(data.get('serper_configured',False)),
                                    exa_configured=bool(data.get('exa_configured')),exa_mode=data.get('exa_mode','lite'),
                                    tavily_configured=bool(data.get('tavily_configured')),tavily_mode=data.get('tavily_mode','basic'))
                if kind=='images':
                    result={'text':'Görsel arama sonuçları. Görsellerin içeriği analiz edilmedi; kullanım hakları ayrıca doğrulanmalı.',
                            'sources':[dict(title=h['title'],url=h['url']) for h in found['hits']], 'results':found['hits']}
                else:
                    result=research(query,data.get('endpoint',''),recent,api=lambda *_:found['hits'],news_kind=kind=='news')
                from .image_policy import verified_images
                images=verified_images(query,found['images'],found['hits']) if kind=='images' else []
                if kind=='images' and not images:
                    result['text']='Bu sorgu için kaynak ve ilgisi doğrulanmış görsel bulunamadı; metin kaynakları korunuyor.'
                result.update(provider=found['provider'],warning=found['warning'],cached=found['cached'],images=images,
                              query=query,kind=kind)
            elif data['op'] == 'summary':
                result = summarize(data['url'])
            elif data['op'] == 'check':
                get_json('api.open-meteo.com', '/v1/forecast', {'latitude': 0, 'longitude': 0, 'forecast_days': 1})
                result = {'text': 'Open-Meteo erişilebilir. Bu kontrol tüm internetin veya Codex erişiminin garantisi değildir.', 'sources': []}
            else:
                raise ValueError('Bilinmeyen ağ işlemi.')
        except ValueError as exc:
            failure_reason='invalid_request'
            if data.get('op')=='search' and data.get('kind')=='images':
                result={'text':'Bu sorgu için kaynak ve ilgisi doğrulanmış görsel bulunamadı.', 'sources':[], 'images':[],
                        'query':data.get('query',''),'kind':'images','warning':str(exc)[:300]}
            else:result = {'error': str(exc)[:300],'error_code':category(exc)}
        except TimeoutError:
            failure_reason='timeout'
            result = {'error':'Ağ sağlayıcısı zamanında yanıt vermedi. Biraz sonra tekrar dene veya arama sağlayıcısını değiştir. ChatGPT oturumu kapatılmadı.'}
        except socket.gaierror:
            failure_reason='dns'
            result = {'error':'Sağlayıcının alan adı çözümlenemedi. İnternet ve DNS bağlantını kontrol et; ChatGPT oturumunu yeniden açman gerekmiyor.'}
        except ssl.SSLError:
            failure_reason='tls'
            result = {'error':'Sağlayıcıyla güvenli TLS bağlantısı doğrulanamadı. Sertifika denetimi kapatılmadı; farklı bir izinli sağlayıcı seçebilirsin.'}
        except http.client.HTTPException:
            failure_reason='http_protocol'
            result = {'error':'Sağlayıcı bağlantıyı tamamlamadan kapattı veya geçersiz HTTP yanıtı verdi. Veri alınamadı; tekrar deneyebilirsin.'}
        except Exception as exc:
            failure_reason='unexpected'
            # Record only a fixed Python exception class name for diagnostics;
            # never echo a provider response, URL, query, or exception message.
            failure_type=type(exc).__name__
            result = {'error': 'Ağ/sağlayıcı yanıtı alınamadı. İnternet, DNS ve TLS bağlantını kontrol et.'}
        if result.get('error'):
            brave_trace=getattr(getattr(broker,'brave',None),'trace',None)
            serper_trace=getattr(getattr(broker,'serper',None),'trace',None)
            exa_trace=getattr(getattr(broker,'exa',None),'trace',None)
            tavily_trace=getattr(getattr(broker,'tavily',None),'trace',None)
            traces=[entry for trace in (brave_trace,serper_trace,exa_trace,tavily_trace) if isinstance(trace,(list,tuple)) for entry in trace]
            raw_routing=getattr(broker,'last_routing',None)
            result['diagnostics']={'stage':'retrieval_failed','reason':result.get('error_code',failure_reason or 'network'),
                **({'exception_type':failure_type} if failure_type else {}),'api_attempts':broker.request_calls,
                'http':traces,'provider_routing':dict(raw_routing) if isinstance(raw_routing,dict) else {},
                'duration_ms':round((time.monotonic()-started)*1000)}
        result.update({key:data.get(key,'') for key in ('request_id','conversation_id','turn_id')})
        result['operation']=data.get('op','')
        for image in result.get('images',[]):
            image.update({key:result[key] for key in ('request_id','conversation_id','turn_id')})
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
