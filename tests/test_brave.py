import json,sys,unittest
from pathlib import Path
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from yaver_linux.network.brave import BraveSearch,parse_results
from yaver_linux.network.search import SearchBroker

def payload(kind='web'):
 rows=[{'url':'https://docs.example.org/article','title':'<b>Başlık</b>','description':'Açıklama','page_age':'2020-01-02',
        'properties':{'url':'https://images.example.org/picture.png'},'thumbnail':{'src':'https://images.example.org/small.png'}},
       {'url':'https://docs.example.org/article','title':'Duplicate'},{'url':'file:///etc/passwd'}]
 return {'web':{'results':rows}} if kind=='web' else {'results':rows}

class BraveTests(unittest.TestCase):
 def client(self):
  store=Mock();store.get.return_value='test-only-value';connection=Mock()
  response=connection.return_value.getresponse.return_value;response.status=200
  response.getheader.return_value='application/json';response.read.return_value=json.dumps(payload()).encode()
  return BraveSearch(store,connection),store,connection,response
 def test_no_key_never_creates_connection(self):
  client,store,connection,_=self.client();store.get.return_value=''
  with self.assertRaisesRegex(ValueError,'anahtarı'):client.search('Linux')
  connection.assert_not_called()
 def test_official_endpoint_header_and_turkish_freshness_parameters(self):
  client,_,connection,_=self.client();result=client.search('Linux haberleri','web',True)
  args=connection.return_value.request.call_args
  self.assertIn('/res/v1/web/search?',args.args[1]);self.assertIn('country=TR',args.args[1])
  self.assertIn('search_lang=tr',args.args[1]);self.assertIn('freshness=pd',args.args[1])
  self.assertNotIn('test-only-value',args.args[1]);self.assertEqual(args.kwargs['headers']['X-Subscription-Token'],'test-only-value')
  self.assertEqual(len(result['hits']),1);self.assertEqual(result['hits'][0]['published'],'2020-01-02')
 def test_news_images_and_video_use_distinct_endpoints(self):
  for kind,segment in [('news','news'),('images','images'),('videos','videos')]:
   client,_,connection,response=self.client();response.read.return_value=json.dumps(payload(kind)).encode()
   client.search('Örnek',kind,True)
   path=connection.return_value.request.call_args.args[1]
   self.assertIn('/res/v1/'+segment+'/search?',path)
   if kind=='images':self.assertNotIn('freshness=',path)
 def test_dates_are_never_invented_from_relative_age(self):
  data=payload();data['web']['results'][0].pop('page_age');data['web']['results'][0]['age']='2 hours ago'
  self.assertEqual(parse_results(data,'web')['hits'][0]['published'],'')
 def test_images_separate_source_pixels_and_rights_without_claiming_analysis(self):
  result=parse_results(payload('images'),'images');image=result['images'][0]
  self.assertNotEqual(image['image_url'],image['source_url']);self.assertIn('doğrulanmadı',image['rights'])
  self.assertIn('analiz edilmedi',image['association'])
 def test_http_errors_are_static_no_retry_and_no_remote_secret_echo(self):
  for status in (401,403,429,500,302):
   client,_,connection,response=self.client();response.status=status;response.read.return_value=b'PRIVATE'
   with self.assertRaises(ValueError) as error:client.search('Linux')
   self.assertNotIn('PRIVATE',str(error.exception));self.assertEqual(connection.return_value.request.call_count,1)
 def test_html_and_oversize_json_are_rejected(self):
  client,_,_,response=self.client();response.getheader.return_value='text/html'
  with self.assertRaises(ValueError):client.search('Linux')
  response.getheader.return_value='application/json';response.read.return_value=b'a'*1000001
  with self.assertRaises(ValueError):client.search('Linux')
 def test_credential_query_never_reads_key_or_network(self):
  client,store,connection,_=self.client()
  with self.assertRaises(ValueError):client.search('api_key=private-fixture')
  store.get.assert_not_called();connection.assert_not_called()

class BrokerTests(unittest.TestCase):
 def setUp(self):
  self.brave=Mock();self.searx=Mock();self.now=1000
  self.brave.search.return_value={'provider':'Brave Search','hits':[{'url':'https://example.org/a'}],'images':[]}
  self.searx.search.return_value={'provider':'SearXNG','hits':[{'url':'https://example.org/b'}],'images':[]}
  self.broker=SearchBroker(self.brave,self.searx,lambda:self.now)
 def test_no_configuration_never_calls_any_provider(self):
  with self.assertRaisesRegex(ValueError,'eklenmedi'):self.broker.search('Linux')
  self.brave.search.assert_not_called();self.searx.search.assert_not_called()
 def test_unconfigured_brave_uses_only_explicit_free_server_and_reports_it(self):
  result=self.broker.search('Linux',endpoint='https://search.example.org/search')
  self.brave.search.assert_not_called();self.assertEqual(result['provider'],'SearXNG');self.assertIn('anahtarı eklenmedi',result['warning'])
 def test_failure_falls_back_and_cools_down_without_consuming_more_brave_requests(self):
  self.brave.search.side_effect=ValueError('Brave Search kullanım sınırına ulaşıldı.')
  for query in ('Linux','Python'):
   result=self.broker.search(query,configured=True,endpoint='https://search.example.org/search')
   self.assertEqual(result['provider'],'SearXNG')
  self.assertEqual(self.brave.search.call_count,1)
 def test_cache_is_ttl_bound_and_returns_independent_copies(self):
  result=self.broker.search('Linux',configured=True);result['hits'].clear()
  hit=self.broker.search('Linux',configured=True)
  self.assertTrue(hit['cached']);self.assertTrue(hit['hits']);self.assertEqual(self.brave.search.call_count,1)
  self.now+=301;self.broker.search('Linux',configured=True);self.assertEqual(self.brave.search.call_count,2)
 def test_explicit_connection_test_can_bypass_cache(self):
  self.broker.search('Linux',configured=True);self.broker.search('Linux',configured=True,force=True)
  self.assertEqual(self.brave.search.call_count,2)
 def test_cache_is_bounded(self):
  for i in range(70):self.broker.search('Query '+str(i),provider='searxng',endpoint='https://search.example.org/search')
  self.assertEqual(len(self.broker.cache),64)
