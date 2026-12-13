"""One bounded, keyless request per public provider operation; no paid API/account."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'src'))
from yaver_linux.network.market import crypto,exchange
from yaver_linux.network.services import forecast
from yaver_linux.network.web import api_results
from yaver_linux.preferences import Preferences
from yaver_linux.diagnostics import sanitize

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--image',action='store_true');parser.add_argument('--output-dir',type=Path,default=ROOT/'.dev/nightly-2026-11-03')
 args=parser.parse_args();args.output_dir.mkdir(parents=True,exist_ok=True)
 if args.image:
  from yaver_linux.network.image_worker import load_image
  from PySide6.QtCore import QCoreApplication
  app=QCoreApplication([])
  try:
   result=load_image('https://www.python.org/static/img/python-logo.png')
   report={'success':True,'bytes_base64':len(result['data']),'format':'local JPEG','brave_called':False}
  except Exception as exc:report={'success':False,'error':sanitize(str(exc))[:300]}
  target=args.output_dir/'image-live.json';target.write_text(json.dumps(report,ensure_ascii=False,indent=2))
  print(json.dumps(report,ensure_ascii=False));return
 report={};saved=Preferences(ROOT/'.runtime').values
 operations={'bitcoin':lambda:crypto('BTC-USD'),'ethereum':lambda:crypto('ETH-USD'),
             'fx':lambda:exchange('USD-TRY'),
             'weather':lambda:forecast({'latitude':39.93,'longitude':32.86,'name':'Ankara · Test konumu'},1)}
 endpoint=saved.get('searchEndpoint','')
 if endpoint:operations['searxng']=lambda: {'results':api_results('Linux kernel documentation',endpoint)}
 else: report['searxng']={'success':False,'reason':'Kayıtlı SearXNG sunucusu yok; istek yapılmadı.'}
 for name,operation in operations.items():
  try:report[name]={'success':True,'result':operation()}
  except Exception as exc:report[name]={'success':False,'error':sanitize(str(exc))[:300],'exception':type(exc).__name__}
 report['brave_called']=False;report['paid_api_called']=False
 target=args.output_dir/'public-live.json';target.parent.mkdir(parents=True,exist_ok=True)
 target.write_text(json.dumps(report,ensure_ascii=False,indent=2))
 print(json.dumps(report,ensure_ascii=False))
if __name__=='__main__':main()
