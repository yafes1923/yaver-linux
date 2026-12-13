import json,sys
from .credentials import SecretStore

_SEARCH_SERVICES = ('serper-search', 'exa-search', 'tavily-search', 'brave-search')

def main():
    store=SecretStore()
    for line in sys.stdin:
        try:
            if len(line)>2500: raise ValueError('Kimlik bilgisi isteği sınırı aşıldı.')
            data=json.loads(line);op=data['op']
            if op=='check_all_search':
                states={}
                for svc in _SEARCH_SERVICES:
                    states[svc]=bool(store.get(svc))
                result={'op':'check_all_search','states':states}
            else:
                service=data['service']
                if op=='store':
                    store.store(service,data['key'])
                    if store.get(service)!=data['key']:raise ValueError('Anahtar kaydedildi ancak güvenli depodan geri okuma doğrulanamadı; kaydı silmeden depo erişimini kontrol et.')
                elif op=='clear': store.clear(service)
                elif op=='check': pass
                else: raise ValueError('Desteklenmeyen kimlik bilgisi işlemi.')
                result={'service':service,'configured':bool(store.get(service)) if op=='check' else op=='store'}
        except ValueError as exc: result={'error':str(exc)}
        except Exception: result={'error':'Güvenli kimlik deposu işlemi başarısız.'}
        print(json.dumps(result),flush=True)
if __name__=='__main__': main()
