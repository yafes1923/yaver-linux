"""Regression for provider ownership, offline intent detection, and production QML layout."""
import json,unittest
from yaver_linux.providers.failure import model_failure
from yaver_linux.network.errors import ResearchError,category
from yaver_linux.intents import no_web_search
class ErrorSeparation(unittest.TestCase):
 def test_model_burst_limit_is_not_account_quota(self):
  code,text=model_failure({'message':'HTTP 429 too many requests, retry after 2 seconds'})
  self.assertEqual(code,'model_rate_limit');self.assertNotIn('kota',text)
 def test_explicit_model_usage_limit_is_quota(self):
  self.assertEqual(model_failure({'codexErrorInfo':'usageLimitExceeded','status':429})[0],'model_quota')
 def test_brave_errors_keep_provider_category(self):
  for code in ('rate_limit','quota','quota_daily','quota_monthly','auth','forbidden','dns','tls'):
   self.assertEqual(category(ResearchError(code,'Brave controlled fixture')),code)
 def test_offline_turkish_variations(self):
  for q in ('internete çıkmadan benimki kaç','internetsiz yap ramim nasıl','yerel olarak kontrol et','internete cikmadan bak','cevrimdisi anlat'):
   self.assertTrue(no_web_search(q),q)
  self.assertFalse(no_web_search('İnternet tarayıcısı nedir?'))

class QmlLayoutAcceptance(unittest.TestCase):
 def test_production_qml_controls_and_layout(self):
  import os,subprocess,sys,tempfile
  from pathlib import Path
  with tempfile.TemporaryDirectory() as directory:
   result=subprocess.run([sys.executable,str(Path(__file__).parent/'fixtures/modern_ui.py'),'--output',directory,'--exercise'],capture_output=True,text=True,timeout=30,env=dict(os.environ,QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software'))
   data=json.loads((Path(directory)/'result.json').read_text())
   self.assertEqual(result.returncode,0,result.stdout+result.stderr+str([c for c in data['checks'] if not c['passed']]))
   self.assertTrue(data['cleanup_closed']);self.assertTrue(all(c['passed'] for c in data['checks']))
