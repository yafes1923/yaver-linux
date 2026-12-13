"""Bounded, one-request public SearXNG JSON checks; never bypass 403/429."""
import json
import sys
from pathlib import Path
from urllib.parse import urlencode
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from yaver_linux.network.web import request, safe_url


def probe(endpoint):
    endpoint=safe_url(endpoint,endpoint=True)
    try:
        status,headers,raw=request(endpoint+'?'+urlencode({'q':'Linux kernel documentation','format':'json','language':'tr-TR','safesearch':1}),accept='application/json',timeout=20)
        mime=headers.get('content-type','').split(';')[0].strip()
        data=json.loads(raw) if mime=='application/json' and status==200 else {}
        results=data.get('results',[]) if isinstance(data,dict) else []
        usable=sum(isinstance(x,dict) and isinstance(x.get('url'),str) for x in results) if isinstance(results,list) else 0
        return {'endpoint':endpoint,'status':status,'type':mime,'results':usable,'verified':status==200 and mime=='application/json' and usable>0}
    except Exception as exc:
        return {'endpoint':endpoint,'verified':False,'error':type(exc).__name__}


if __name__=='__main__':
    if sys.argv[1:]==['--catalog']:
        status,headers,raw=request('https://searx.space/data/instances.json',limit=4_000_000)
        catalog=json.loads(raw)
        for url,item in catalog['instances'].items():
            if url.startswith('https://') and item.get('http',{}).get('status_code')==200:
                print(json.dumps({'url':url,'working':item.get('timing',{}).get('search',{}).get('success_percentage'),'comments':item.get('comments',[])}))
        raise SystemExit()
    for endpoint in sys.argv[1:9]: print(json.dumps(probe(endpoint)),flush=True)
