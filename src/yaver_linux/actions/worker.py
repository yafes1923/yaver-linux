"""Only the read catalog is reachable in this process; bounded JSON protocol."""
import json,sys
from .readonly import execute
from ..security import PolicyError

def main():
 for line in sys.stdin:
  data={}
  try:
   if len(line)>4096:raise PolicyError('İşlem isteği boyut sınırını aştı.')
   data=json.loads(line)
   if set(data)!={'id','action','params'}:raise PolicyError('İşlem protokolü geçersiz.')
   value=execute(data['action'],data['params'],structured=True)
   result=dict(value,id=data['id']) if isinstance(value,dict) else {'id':data['id'],'text':value}
  except (ValueError,KeyError,TypeError) as exc:result={'id':data.get('id'),'error':str(exc)[:300] if isinstance(exc,PolicyError) else 'İşlem isteği reddedildi.'}
  except Exception:result={'id':data.get('id'),'error':'Salt okunur işlem çalışamadı; araç ve erişim izinlerini kontrol et.'}
  print(json.dumps(result,ensure_ascii=False),flush=True)

if __name__=='__main__':main()
