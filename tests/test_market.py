from datetime import datetime,timezone,timedelta
import sys,unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from yaver_linux.network.market import crypto,exchange,gold_gram_spot
from yaver_linux.audio.providers import speech_summary
from yaver_linux.intents import network_intent
from yaver_linux.time_format import format_local_datetime

class MarketTests(unittest.TestCase):
 def setUp(self):self.now=datetime.now(timezone.utc)
 def ticker(self,**overrides):return dict({'price':'123.45','time':self.now.isoformat()},**overrides)
 def test_ticker_keeps_exact_instrument_currency_and_trade_time(self):
  fetch=Mock(return_value=self.ticker());result=crypto('BTC-USD',fetch,self.now)
  self.assertEqual(result['currency'],'USD');self.assertEqual(result['value'],'123.45')
  self.assertIn(format_local_datetime(self.now) + ' (TSİ)',result['text'])
  self.assertEqual(result['sources'][0]['published'],'')
  self.assertEqual(result['sources'][0]['data_time'],self.now.isoformat());self.assertFalse(result['stale'])
 def test_missing_or_future_trade_time_never_invents_current_value(self):
  for stamp in ('','not-a-date',(self.now+timedelta(hours=1)).isoformat()):
   with self.assertRaises(ValueError):crypto('ETH-USD',lambda *_:self.ticker(time=stamp),self.now)
 def test_stale_quote_is_explicitly_not_live(self):
  result=crypto('ETH-USD',lambda *_:self.ticker(time=(self.now-timedelta(hours=2)).isoformat()),self.now)
  self.assertTrue(result['stale']);self.assertIn('canlı fiyat olarak kullanılamaz',result['text'])
 def test_nan_negative_and_missing_prices_fail_closed(self):
  for value in ('NaN','Infinity','-1','0',None):
   with self.assertRaises(ValueError):crypto('BTC-USD',lambda *_:self.ticker(price=value),self.now)
 def test_daily_reference_rate_is_not_presented_as_intraday_price(self):
  result=exchange('USD-TRY',lambda *_:{'date':self.now.date().isoformat(),'base':'USD','quote':'TRY','rate':42.5},self.now)
  self.assertIn('anlık piyasa',result['text']);self.assertEqual(result['currency'],'TRY')
  self.assertIn('referans',result['text'].lower())
 def test_wrong_currency_missing_date_and_provider_failure_never_fabricate(self):
  with self.assertRaises(ValueError):exchange('USD-TRY',lambda *_:{'date':'2020-01-01','base':'EUR','quote':'TRY','rate':3},self.now)
  with self.assertRaises(OSError):crypto('BTC-USD',Mock(side_effect=OSError('offline')),self.now)
 def test_gold_is_explicitly_a_spot_equivalent_and_keeps_both_data_times(self):
  def fetch(host,path,params):
   if host=='api.gold-api.com':return {'symbol':'XAU','price':'3100','updatedAt':self.now.isoformat()}
   return {'date':self.now.date().isoformat(),'base':'USD','quote':'TRY','rate':'31.1034768'}
  result=gold_gram_spot(fetch,self.now)
  self.assertEqual(result['value'],'3100.00')
  self.assertEqual(len(result['sources']),2)
  self.assertIn('kuyumcu satış/alış fiyatı değildir',result['text'])
  self.assertEqual(result['fx_data_time'],self.now.date().isoformat())
 def test_gold_invalid_or_stale_quote_fails_or_is_marked(self):
  with self.assertRaises(ValueError):gold_gram_spot(lambda *_:{'symbol':'XAU','price':'0','updatedAt':self.now.isoformat()},self.now)
  def fetch(host,path,params):
   if host=='api.gold-api.com':return {'symbol':'XAU','price':'3000','updatedAt':(self.now-timedelta(minutes=10)).isoformat()}
   return {'date':self.now.date().isoformat(),'base':'USD','quote':'TRY','rate':'30'}
  self.assertTrue(gold_gram_spot(fetch,self.now)['stale'])
 def test_explicit_search_and_news_are_not_hijacked_by_price_routing(self):
  self.assertEqual(network_intent('Bitcoin fiyatı ne kadar?'),('market','BTC-USD',0))
  self.assertEqual(network_intent('Ethereum kaç euro?'),('market','ETH-EUR',0))
  self.assertEqual(network_intent('Dolar kaç TL?'),('exchange','USD-TRY',0))
  self.assertEqual(network_intent('gram altın kaç para'),('market','XAU-TRY-GRAM',0))
  self.assertEqual(network_intent('Gram altın kaç TL?'),('market','XAU-TRY-GRAM',0))
  self.assertEqual(network_intent('erzurumda hava nasıl'),('weather','erzurum',1))
  self.assertEqual(network_intent('/ara Bitcoin fiyatı')[0],'search')
  self.assertEqual(network_intent('Güncel Bitcoin haberleri')[0],'search')
  self.assertEqual(network_intent('Bitcoin kaç TL?')[0],'search')
 def test_long_spoken_answer_is_bounded_while_original_text_stays_unchanged(self):
  text='İlk kısa yanıt. İkinci cümle. '+'Ayrıntı '*200
  result=speech_summary(text);self.assertLess(len(result),500);self.assertLessEqual(len(result.split('. ')),3)
  self.assertTrue(text.endswith('Ayrıntı '*200))
