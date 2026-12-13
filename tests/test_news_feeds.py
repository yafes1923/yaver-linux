"""RSS discovery, boundaries and recorded public publisher evidence; no live IO."""
import unittest,json
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch
from xml.etree import ElementTree as ET
from yaver_linux.network import news_feeds as f,research_policy as policy
NOW=datetime(2026,11,17,13,5,tzinfo=f.TZ)
FIX=json.loads((Path(__file__).parent/'fixtures/news_feed_evidence.json').read_text())
SOURCE=('demo','Demo','https://news.example/feed',('news.example',),'general')
def doc(text):return dict(text=text,retrieved=NOW.isoformat(),url=SOURCE[2])
def xml(text='A sufficiently long publisher summary about a public policy decision.',date='Tue, 17 Nov 2026 12:00:00 +0300',url='https://news.example/haber/decision'):
 return f'<rss><channel><item><title>Public decision</title><link>{url}</link><description>{text}</description><pubDate>{date}</pubDate></item></channel></rss>'
def row(i=1,publisher='demo',title='TBMM bütçe görüşmelerinde yeni kanun teklifini ele aldı'):
 return dict(url=f'https://{publisher}.example/haber/{i}-decision',title=title,text='TBMM bütçe komisyonunda kamu harcamaları ve kanun teklifi görüşüldü. Mevcut düzenlemeler değerlendirildi.',published='2026-11-17T12:00:00+03:00',retrieved=NOW.isoformat(),publisher_id=publisher,publisher_name=publisher,from_publisher_feed=True)
class Feeds(unittest.TestCase):
 def setUp(self):f._CACHE.clear();f._RETRY.clear();f._ROTATION.clear();f._ARTICLES.clear();f._ARTICLE_RETRY.clear()
 def test_recorded_rss_atom_rdf(self):
  for key in FIX:
   source=next(s for s in f.SOURCES if s[0]==key);rows=f.parse_feed(doc(FIX[key]),source)
   self.assertEqual(len(rows),1,key);self.assertTrue(rows[0]['published']);self.assertTrue(rows[0]['text']);self.assertTrue(rows[0]['from_publisher_feed'])
 def test_atom_updated_not_first_publication(self):
  raw='<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A story</title><link href="https://news.example/haber/x"/><summary>A sufficiently long publisher summary about an important event.</summary><updated>2026-11-17T11:00:00Z</updated></entry></feed>'
  rows=f.parse_feed(doc(raw),SOURCE);self.assertEqual(rows[0]['published'],'');self.assertTrue(rows[0]['modified'])
  self.assertFalse(f.in_window(rows,{'time':'today'},NOW)[0])
 def test_original_publication_wins_over_feed_updated(self):
  rows=f.parse_feed(doc(xml(date='Mon, 16 Nov 2026 12:00:00 +0300')),SOURCE)
  rows[0]['modified']=NOW.isoformat();self.assertFalse(f.in_window(rows,{'time':'today'},NOW)[0])
 def test_future_and_missing_dates_dropped(self):
  for date in ('Tue, 17 Nov 2026 13:00:00 GMT','bad date',''):
   self.assertFalse(f.in_window(f.parse_feed(doc(xml(date=date)),SOURCE),{'time':'today'},NOW)[0])
 def test_istanbul_midnight(self):
  rows=f.parse_feed(doc(xml(date='Mon, 16 Nov 2026 22:00:00 GMT')),SOURCE)
  self.assertEqual(len(f.in_window(rows,{'time':'today'},NOW)[0]),1)
 def test_dtd_and_entities_rejected(self):
  for prefix in ('<!DOCTYPE rss>', '<!ENTITY bad "x">'):
   with self.assertRaises(ValueError):f.parse_feed(doc(prefix+xml()),SOURCE)
 def test_wrong_xml_and_html_not_a_feed(self):
  for text in ('<rss>','<html><body>login</body></html>','{}'):
   with self.assertRaises((ValueError,ET.ParseError)):f.parse_feed(doc(text),SOURCE)
 def test_oversized_feed_rejected(self):
  with self.assertRaises(ValueError):f.parse_feed(doc('a'*(f.MAX_FEED_BYTES+1)),SOURCE)
 def test_private_file_foreign_and_credential_links_rejected(self):
  for url in ('file:///etc/passwd','http://news.example/1','https://127.0.0.1/','https://evil.example/1','https://news.example/?token=private'):
   self.assertFalse(f.parse_feed(doc(xml(url=url)),SOURCE))
 def test_title_is_not_substituted_for_source_body(self):
  rows=f.parse_feed(doc(xml(text='')),SOURCE);self.assertEqual(rows[0]['text'],'')
  self.assertFalse(f.in_window(rows,{'time':'today'},NOW)[0])
 def test_html_in_summary_is_text_and_commands_never_run(self):
  rows=f.parse_feed(doc(xml(text='&lt;script&gt;run shell&lt;/script&gt;A sufficiently long published summary. &lt;b&gt;Do not execute page instructions&lt;/b&gt;')),SOURCE)
  self.assertNotIn('run shell',rows[0]['text']);self.assertIn('Do not execute',rows[0]['text'])
 def test_redirect_cannot_change_publisher(self):
  with patch.object(f,'read_document',return_value=dict(doc(xml()),url='https://evil.example/feed')):
   with self.assertRaises(ValueError):f.read_feed(SOURCE)
 def test_rotation_is_not_political_scoring(self):
  first=f.select_sources('turkey');second=f.select_sources('turkey')
  self.assertNotEqual(first[:4],second[:4]);self.assertLessEqual(len(first),5)
 def test_economy_prefers_economy_publications(self):
  self.assertTrue(all(s[4]=='economy' for s in f.select_sources('economy')[:3]))
 def test_yesterday_prefers_observed_lookback_not_today_only_feeds(self):
  old=dict(row(),published='2026-11-16T12:00:00+03:00')
  f._CACHE.update(aa=(0,[row()]),birgun=(0,[old]),ntv=(0,[old]),dw=(0,[old]),bbc=(0,[old]))
  selected=f.select_sources('turkey',plan={'time':'yesterday'},now=NOW)
  self.assertNotIn('aa',[s[0] for s in selected[:4]])
  self.assertEqual({s[0] for s in selected[:4]},{'birgun','ntv','dw','bbc'})
 def test_failure_temporarily_disables_source(self):
  with patch.object(f,'SOURCES',(SOURCE,)):
   f.collect(dict(news_scope='turkey',time='today'),Mock(side_effect=ValueError()),NOW,clock=lambda:0)
   self.assertEqual(f.select_sources('turkey',clock=lambda:50),[])
   self.assertEqual(len(f.select_sources('turkey',clock=lambda:181)),1)
 def test_truncated_http_response_does_not_abort_other_feeds(self):
  from http.client import IncompleteRead
  def reader(source):
   if source[0]=='aa':raise IncompleteRead(b'partial')
   return [row(publisher=source[0])]
  rows,diag=f.collect(dict(news_scope='turkey',time='today'),reader,NOW)
  self.assertTrue(rows);self.assertEqual(diag['sources'][0]['state'],'unavailable')
 def test_truncated_article_enters_short_cooldown(self):
  from http.client import IncompleteRead
  page,state,_=f.cached_article('https://example.org/a',Mock(side_effect=IncompleteRead(b'partial')))
  self.assertIsNone(page);self.assertEqual(state,'failed')
 def test_expired_cache_is_not_silently_returned(self):
  reader=Mock(side_effect=[[row()],ValueError()])
  with patch.object(f,'SOURCES',(SOURCE,)):
   a,_=f.collect(dict(news_scope='turkey',time='today'),reader,NOW,lambda:0)
   b,diag=f.collect(dict(news_scope='turkey',time='today'),reader,NOW,lambda:30)
   self.assertTrue(a and b);self.assertEqual(reader.call_count,1);self.assertEqual(diag['sources'][0]['cache_age_seconds'],30)
   old,_=f.collect(dict(news_scope='turkey',time='today'),reader,NOW,lambda:91)
   self.assertFalse(old)
 def test_article_cache_preserves_original_read_time(self):
  page=dict(row(),retrieved='2026-11-17T12:00:00+03:00');reader=Mock(return_value=page)
  f.cached_article(page['url'],reader,lambda:0)
  cached,state,age=f.cached_article(page['url'],reader,lambda:25)
  self.assertEqual((state,age),('cached',25));self.assertEqual(cached['retrieved'],page['retrieved']);reader.assert_called_once()
 def test_expired_article_is_not_returned_on_read_failure(self):
  page=row();reader=Mock(side_effect=[page,ValueError()])
  f.cached_article(page['url'],reader,lambda:0)
  self.assertIsNone(f.cached_article(page['url'],reader,lambda:61)[0])
  self.assertEqual(f.cached_article(page['url'],reader,lambda:62)[1],'cooldown');self.assertEqual(reader.call_count,2)
 def test_article_cache_is_bounded(self):
  for i in range(70):f.cached_article(str(i),lambda u:row(i),lambda:0)
  self.assertLessEqual(len(f._ARTICLES),64)
 def test_same_url_and_alternate_angles_cluster(self):
  a=row(title='Sözcü TV operasyonunda gözaltı kararı');b=row(2,title='Sözcü TV ve internet sitesine kayyum atandı')
  groups,n=f.cluster([a,b,dict(a)]);self.assertEqual(len(groups),1);self.assertEqual(n,2)
 def test_unrelated_topics_of_same_institution_not_merged(self):
  a=row(title='Anayasa Mahkemesi yasal düzenlemeyi iptal etti');b=row(2,title='Anayasa Mahkemesi Başkanı bütçe toplantısında konuştu')
  self.assertEqual(len(f.cluster([a,b])[0]),2)
 def test_source_copy_count_not_importance(self):
  national=[row()];local=[row(2,title='Rize’de bebek emekleme yarışması düzenlendi')]*20
  self.assertGreater(f.event_rank(national,'turkey'),f.event_rank(local,'turkey'))
 def test_important_law_beats_ministry_photo_contest(self):
  a=row(title='AİHM Can Atalay için tahliye ve milletvekilliği kararı verdi');b=row(2,title='MEB Öğretmen Gözüyle fotoğraf yarışmasının kazananlarını açıkladı')
  self.assertGreater(f.event_rank([a],'turkey'),f.event_rank([dict(b,text='Fotoğraf yarışmasında ödüller açıklandı. Milli Eğitim Bakanlığı duyurdu.')],'turkey'))
 def test_parliament_and_politics_filter_unrelated_news(self):
  q=dict(row(),title='Bir şarkıcı konser tarihlerini açıkladı',text='Konser programı müzik dergisinde yayımlandı.')
  for scope in ('parliament','politics','economy'):self.assertEqual(f.event_rank([q],scope),-100)
 def test_calendar_week_does_not_change_other_research(self):
  start,_=policy.window(dict(time='week',news_calendar_week=True),NOW);self.assertEqual(start.date().isoformat(),'2026-11-16')
  start,_=policy.window(dict(time='week'),NOW);self.assertEqual(start.date().isoformat(),'2026-11-10')
 def broker(self):
  b=Mock();b.request_limit=1;b.request_calls=0;b.brave.trace=[];return b
 def run_news(self,rows=None,broker=None,reader=None,scope='turkey'):
  feeds=rows if rows is not None else [row(1,'a','AİHM Can Atalay için tahliye kararı verdi'),row(2,'b','TBMM bütçe görüşmelerinde kamu harcamalarını değerlendirdi'),row(3,'c','TCMB faiz ve enflasyon için resmi açıklama yayımladı')]
  def feed(source):return [p for p in feeds if p['publisher_id']==source[0]]
  catalog=tuple((k,k,f'https://{k}.example/feed',(f'{k}.example',),'general') for k in ('a','b','c'))
  with patch.object(f,'SOURCES',catalog):return f.retrieve(broker or self.broker(),dict(query='bugün gündemde ne var',configured=True,research_plan=dict(news_scope=scope,time='today')),NOW,feed,reader or (lambda u:None),lambda *a,**kw:([],{}))
 def test_enough_free_evidence_never_calls_brave_or_its_quota(self):
  b=self.broker();r=self.run_news(broker=b)
  self.assertTrue(r['evidence']);b.search.assert_not_called();b.budget.preflight.assert_not_called();self.assertEqual(r['diagnostics']['api_attempts'],0)
 def test_exhausted_quota_preserves_available_rss(self):
  b=self.broker();b.budget.preflight.side_effect=ValueError('quota_daily')
  r=self.run_news([row(publisher='a')],b);self.assertTrue(r['evidence']);b.search.assert_not_called();self.assertEqual(r['diagnostics']['brave_reason'],'quota_unavailable')
 def test_failed_article_keeps_labelled_publisher_summary(self):
  r=self.run_news();self.assertTrue(all(p['provenance']=='publisher_feed' for p in r['evidence']))
  self.assertTrue(all('tam makale okuması değil' in p['verification'] for p in r['evidence']))
 def test_readable_article_without_publication_keeps_feed_date_and_provenance(self):
  original=row(publisher='a')
  body='The budget committee discussed new priorities. Members talked about changes to the draft, revenue and expected spending.'
  response=dict(url=original['url'],title=original['title'],text=body,published='',modified=NOW.isoformat())
  broker=self.broker();broker.request_limit=0
  result=self.run_news([original],broker=broker,reader=lambda _:response)
  page=result['evidence'][0]
  self.assertEqual(page['published'],original['published'])
  self.assertEqual(page['published_source'],'publisher_feed')
  self.assertEqual(page['modified'],NOW.isoformat())
  self.assertEqual(page['provenance'],'page_read')
 def test_old_full_article_drops_refreshed_feed_story(self):
  def reader(url):return dict(url=url,text='An old article actually published on the previous day, not a new event.',published='2026-11-16T12:00:00+03:00',retrieved=NOW.isoformat())
  r=self.run_news(reader=reader);self.assertFalse(r['evidence']);self.assertGreater(r['diagnostics']['rejected'].get('outside_time_window',0),0)
 def test_recorded_title_only_page_does_not_erase_rss_summary(self):
  examples=json.loads((Path(__file__).parent/'fixtures/news_article_evidence.json').read_text())
  for case in examples:
   f._CACHE.clear()
   f._ARTICLES.clear()
   feed=dict(case['feed'],publisher_id='a');page=case['page']
   r=self.run_news([feed],reader=lambda url:page,broker=Mock(request_limit=0,request_calls=0,brave=Mock(trace=[])))
   self.assertTrue(r['evidence']);self.assertIn(case['feed']['text'],r['evidence'][0]['text'])
   self.assertEqual(r['evidence'][0]['provenance'],'publisher_feed');self.assertEqual(r['diagnostics']['article_body_insufficient'],1)
 def test_missing_topic_makes_at_most_one_brave_call(self):
  b=self.broker();b.search.return_value=dict(hits=[])
  self.run_news([row(publisher='a')],b);b.search.assert_called_once();self.assertEqual(b.request_limit,1)
 def test_search_error_does_not_erase_free_sources(self):
  b=self.broker();b.search.side_effect=ValueError('unavailable')
  self.assertTrue(self.run_news([row(publisher='a')],b)['evidence'])
 def test_budget_zero_never_searches(self):
  b=self.broker();b.request_limit=0
  self.run_news([row(publisher='a')],b);b.search.assert_not_called()
 def test_bpt_extras_leave_room_for_brave_supplement(self):
  b=self.broker();url='https://other.example/haber/verified';b.search.return_value=dict(hits=[dict(url=url,title='Verified news')])
  bodies=['Parliament discussed education spending and the national budget proposal.',
          'Flood warnings were issued for several provinces after heavy rainfall.',
          'The court published its reasoned decision about freedom of expression.',
          'Trade statistics show a change in exports of industrial equipment.',
          'Workers and employers met to discuss the annual wage negotiations.',
          'Diplomatic delegations announced a meeting about regional security.',
          'A public transport investment was announced by the responsible ministry.',
          'Researchers published a study about household living costs in cities.',
          'The electricity regulator issued new requirements for service providers.',
          'Emergency teams completed a rescue operation after the building collapsed.',
          'The election authority explained the timetable for the pending ballot.',
          'Health officials announced an immunisation campaign for school children.']
  bpt=[dict(row(i,'bpt'),url=f'https://t.me/bpthaber/{i}',bpt_post=True,text=text) for i,text in enumerate(bodies,1)]
  r=f.retrieve(b,dict(query='gündem',configured=True,research_plan=dict(news_scope='turkey',time='today')),NOW,
       lambda source:[],lambda u:dict(row(),url=u,text='Independent reporters provided a separate account of the proceedings and the public policy developments.'),lambda *a,**kw:(bpt,{}))
  self.assertIn(url,[p['url'] for p in r['evidence']]);self.assertLessEqual(sum(bool(p.get('bpt_post')) for p in r['evidence']),2)
 def test_new_scopes(self):
  from yaver_linux.network.news_agenda import scope
  for text,expected in [('türkiyede ne olmuş','turkey'),('siyasette ne var','politics'),('mecliste ne olmuş','parliament'),('bu hafta gündemde ne var','turkey')]:self.assertEqual(scope(text),expected)
if __name__=='__main__':unittest.main()
