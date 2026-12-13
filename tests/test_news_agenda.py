"""Public-message regressions and mocked transport; never live acceptance."""
import json,unittest
from datetime import datetime
from unittest.mock import Mock,patch
from yaver_linux.network import news_agenda as n,research_policy as p
NOW=datetime(2026,11,15,22,0,tzinfo=n.TZ)
def post(i=1,text='Merkez Bankası faiz kararı konusunda yeni açıklamasını yayımladı.',date='2026-11-15T12:00:00+00:00'):
 return dict(url=f'https://t.me/bpthaber/{i}',text=text,published=date)
def page(host='example.org',text='Merkez Bankası faiz kararı konusunda yeni açıklamasını yayımladı.'):
 return dict(url=f'https://{host}/haber/karar',text=text,published='2026-11-15T12:00:00+03:00',title='Açıklama',retrieved=NOW.isoformat())
class NewsAgenda(unittest.TestCase):
 def tearDown(self):n._CACHE.clear();n._X_RETRY_AFTER=0
 def test_natural_scopes_separate(self):
  self.assertEqual(n.scope('bugün gündemde ne var'),'digest')
  for q in ('bugün ne olmuş','türkiyede ne var ne yok','son dakika ne var','gündemden haber ver','dün ne olmuş'):
   self.assertEqual(n.scope(q),'turkey',q)
  self.assertEqual(n.scope('ekonomide ne var'),'economy')
  for q in ('bpt ne paylaşmış','bpt bugün ne demiş'):self.assertEqual(n.scope(q),'bpt')
  self.assertEqual(n.scope('x te ne gündem'),'x_trends')
 def test_other_official_intents_untouched(self):
  for q in ('linux son sürüm ne','kde son sürüm ne','python son sürüm ne','bugün en büyük deprem nerede olmuş','enflasyon kaç olmuş','merkez bankası faizi kaç','cisa son güvenlik açıkları neler','openai bu hafta ne duyurdu'):
   self.assertEqual(n.scope(q),'',q)
 def test_telegram_real_markup_duration_and_line_break_regression(self):
  html='''<div class="tgme_widget_message" data-post="bpthaber/103664"><time>1:46</time><div class="tgme_widget_message_reply_text">Eski alıntı</div><div class="tgme_widget_message_text js-message_text">Irak'ta Saddam Hüseyin döneminde 17 yıl general olarak görev yapan<br/>60 yaşındaki Fatih Khudhur Weli Türkiye'de oto yıkamacıda çalışmaya başladı.</div><a class="tgme_widget_message_date" href="https://t.me/bpthaber/103664"><time datetime="2026-11-15T12:44:04+00:00">12:44</time></a></div><a data-before="103664"></a>'''
  result=n.parse_telegram(html);self.assertEqual(len(result['posts']),1)
  self.assertIn('60 yaşındaki',result['posts'][0]['text']);self.assertNotIn('Eski alıntı',result['posts'][0]['text'])
  self.assertEqual(result['before'],'103664');self.assertEqual(result['posts'][0]['url'],'https://t.me/bpthaber/103664')
 def test_permalink_cannot_be_substituted(self):
  html='<div class="tgme_widget_message" data-post="bpthaber/1"><div class="tgme_widget_message_text js-message_text">Long public news content without executable instructions.</div><a class="tgme_widget_message_date" href="https://evil.example/1"><time datetime="2026-11-15T12:00:00+00:00"></time></a></div>'
  self.assertEqual(n.parse_telegram(html)['posts'],[])
 def test_today_filters_undated_old_future(self):
  posts=[post(),post(2,date=''),post(3,date='2026-11-14T10:00:00Z'),post(4,date='2026-11-16T10:00:00Z')]
  good,stats=n.date_posts(posts,{'time':'today'},NOW)
  self.assertEqual(len(good),1);self.assertEqual(stats['undated'],1);self.assertEqual(stats['outside_window'],2)
 def test_istanbul_midnight_not_utc_date(self):
  good,_=n.date_posts([post(date='2026-11-14T22:15:00Z')],{'time':'today'},NOW)
  self.assertEqual(len(good),1)
 def test_yesterday_excludes_today(self):
  good,_=n.date_posts([post(),post(2,date='2026-11-14T10:00:00Z')],{'time':'yesterday'},NOW)
  self.assertEqual([x['url'] for x in good],['https://t.me/bpthaber/2'])
 def test_wrong_publisher_or_file_url_rejected(self):
  for url in ('file:///etc/passwd','https://bpt.tr/a','https://t.me/other/1','https://x.com/other/status/1'):
   good,_=n.date_posts([dict(post(),url=url)],{},NOW);self.assertFalse(good)
 def test_duplicate_events_merged(self):
  items,duplicates=n.deduplicate([post(),post(2),post(3,text='Anayasa Mahkemesi ülke çapında uygulanan düzenlemeyi iptal etti.')])
  self.assertEqual((len(items),duplicates),(2,1));self.assertEqual(items[0]['related_posts'],['https://t.me/bpthaber/2'])
 def test_national_decision_outranks_routine_local_or_gaming(self):
  items=[post(text='Rize’de bebek emekleme yarışması düzenlendi.'),post(2,text='Türkiye’de vatandaşlar GTA 6 için PlayStation rezervasyonu yaptırdı.'),post(3)]
  self.assertEqual(n.rank(items,'turkey')[0]['url'],'https://t.me/bpthaber/3')
 def test_economy_filters_magazine(self):
  self.assertEqual(len(n.rank([post(),post(2,text='Şarkıcı yeni konser tarihlerini açıkladı.')],'economy')),1)
 def test_x_failure_telegram_works(self):
  def reader(url):
   if url==n.X:raise ValueError('robots')
   return {'posts':[post()]}
  items,stats=n.collect({'time':'today'},reader,NOW)
  self.assertEqual(len(items),1);self.assertEqual(stats['x'],'access_restricted');self.assertEqual(stats['telegram'],'readable')
 def test_no_access_no_silent_old_content(self):
  items,stats=n.collect({},Mock(side_effect=ValueError('blocked')),NOW)
  self.assertFalse(items);self.assertEqual(stats['fresh_posts'],0)
 def test_expired_public_cache_is_not_used_on_failure(self):
  with patch('yaver_linux.network.web.read_page',side_effect=[ValueError(),{'posts':[post()]},ValueError(),ValueError()]) as read:
   a,_=n.collect({'time':'today'},now=NOW,clock=lambda:0)
   b,stats=n.collect({'time':'today'},now=NOW,clock=lambda:20)
   self.assertTrue(a and b);self.assertEqual(stats['cache_age_seconds'],20);self.assertEqual(read.call_count,2)
   old,stats=n.collect({'time':'today'},now=NOW,clock=lambda:46)
   self.assertFalse(old);self.assertEqual(stats['fresh_posts'],0)
 def test_history_is_bounded(self):
  reader=Mock(side_effect=lambda url:{'posts':[post()],'posts_before':'1'})
  n.collect({'time':'yesterday'},reader,NOW)
  self.assertLessEqual(reader.call_count,5)
 def broker(self):
  b=Mock();b.request_limit=3;b.request_calls=0;b.brave.trace=[]
  def search(*a,**kw):b.request_calls+=1;return dict(hits=[dict(url='https://example.org/haber/karar')],provider='Brave LLM Context',cached=False)
  b.search.side_effect=search;return b
 def test_telegram_failure_brave_fallback(self):
  b=self.broker()
  def reader(url):
   if url in (n.X,n.TELEGRAM):raise ValueError('blocked')
   return page()
  r=n.retrieve(b,dict(query='bugün gündemde ne var',research_plan={'news_scope':'turkey','time':'today'}),reader,NOW)
  self.assertEqual(r['diagnostics']['api_attempts'],1);self.assertTrue(r['evidence']);self.assertEqual(r['diagnostics']['bpt']['fresh_posts'],0)
 def test_all_sources_fail(self):
  r=n.retrieve(self.broker(),dict(query='bugün ne olmuş',research_plan={'news_scope':'turkey'}),Mock(side_effect=ValueError()),NOW)
  self.assertFalse(r['evidence']);self.assertGreater(r['diagnostics']['page_read_failures'],0)
 def test_x_posts_never_platform_trends(self):
  b=self.broker();reader=Mock()
  r=n.retrieve(b,dict(query='x te ne gündem',research_plan={'news_scope':'x_trends'}),reader,NOW)
  b.search.assert_not_called();reader.assert_not_called()
  self.assertIn('trend listesine erişemiyorum',p.render([],[],r['research_plan']))
 def test_brave_call_limit_two_even_with_leads(self):
  b=self.broker()
  def reader(url):
   return dict(posts=[post()]) if url==n.X else page()
  r=n.retrieve(b,dict(query='gündem',research_plan={'news_scope':'turkey'}),reader,NOW)
  self.assertLessEqual(b.request_calls,2);self.assertEqual(b.request_limit,2)
 def test_bpt_only_no_unnecessary_brave(self):
  b=self.broker()
  r=n.retrieve(b,dict(query='bpt ne paylaşmış',research_plan={'news_scope':'bpt'}),lambda url:dict(posts=[post()]),NOW)
  b.search.assert_not_called();self.assertTrue(r['evidence'])
 def test_targeted_query_covers_three_events_not_just_first(self):
  posts=[post(text='Ulaştırma Bakanlığı acil durumlarda yolları pist olarak kullanacak.'),post(2,text='Fatih Altaylı hakkında hapis cezası kararı bozuldu.'),post(3,text='Ticaret Bakanlığı fal reklamlarına durdurma kararı verdi.')]
  q=n.lead_query(posts,'2026-11-15')
  for word in ('Ulaştırma','Altaylı','Ticaret'):self.assertIn(word,q)
  self.assertLessEqual(len(q),300);self.assertEqual(q.count('('),q.count(')'))
 def test_candidates_spread_across_events_before_extra_copies(self):
  posts=[post(text='Ulaştırma Bakanlığı yol kesimlerini pist olarak kullanacak.'),post(2,text='Fatih Altaylı hapis cezası bozuldu yeniden karar verilecek.')]
  hits=[dict(url=f'https://news{i}.example/haber/karar',title=posts[0 if i<4 else 1]['text']) for i in range(6)]
  urls=n.candidate_urls(hits,posts,set())
  self.assertIn('https://news4.example/haber/karar',urls[:2]);self.assertEqual(len(urls),4)
 def test_quota_error_propagates_instead_of_silent_bpt_fallback(self):
  from yaver_linux.network.errors import ResearchError
  b=self.broker();b.search.side_effect=ResearchError('quota_daily','Kota doldu')
  with self.assertRaises(ResearchError):n.retrieve(b,dict(query='gündem',research_plan={'news_scope':'turkey'}),Mock(side_effect=ValueError()),NOW)
 def claims(self,text,quotes=None):
  pages=[dict(post(),id='S1',bpt_post=True),dict(page('example.org'),id='S2'),dict(page('other.org'),id='S3')]
  ids=quotes or ['S1'];c=dict(id='C1',text=text,support=[dict(source=i,quote=next(p['text'] for p in pages if p['id']==i)) for i in ids])
  return [c],pages
 def test_bpt_single_source_not_independent_truth(self):
  c,pages=self.claims('Merkez Bankası yeni açıklamasını yayımladı.')
  accepted,rejected=n.filter_claims(c,pages,'turkey');self.assertFalse(accepted);self.assertIn('bpt_not_independently_supported',rejected)
 def test_bpt_reporting_attribution_allowed(self):
  c,pages=self.claims('BPT, Merkez Bankası faiz kararını paylaştı.')
  self.assertTrue(n.filter_claims(c,pages,'bpt')[0])
 def test_bpt_reporting_unattributed_rejected(self):
  c,pages=self.claims('Merkez Bankası yeni faiz kararını yayımladı.')
  self.assertIn('bpt_unattributed',n.filter_claims(c,pages,'bpt')[1])
 def test_independent_two_origins_allowed(self):
  c,pages=self.claims('Merkez Bankası yeni faiz kararını yayımladı.',['S1','S2','S3'])
  pages[2]['text']='Bağımsız muhabirler toplantıyı izledi; Merkez Bankası faiz kararı konusunda yeni açıklamasını yayımladı. Ayrıntılar ekonomi masasında değerlendirildi.'
  self.assertTrue(n.filter_claims(c,pages,'turkey')[0])
 def test_unlabelled_identical_copies_not_two_confirmations(self):
  c,pages=self.claims('Merkez Bankası yeni faiz kararını yayımladı.',['S2','S3'])
  self.assertIn('independent_confirmation_missing',n.filter_claims(c,pages,'turkey')[1])
 def test_bpt_claim_denied_by_other_source(self):
  c,pages=self.claims('Bakan bugün görevden ayrıldı.',['S1','S2'])
  c[0]['support'][1]['quote']='Kurum, bakanın görevden ayrıldığı haberini yalanladı.'
  self.assertIn('contradicted_claim',n.filter_claims(c,pages,'turkey')[1])
 def test_syndicated_agency_is_one_origin(self):
  c,pages=self.claims('Merkez Bankası faiz kararını yayımladı.',['S2','S3'])
  for page in pages:page['text']+=' (AA)'
  self.assertIn('independent_confirmation_missing',n.filter_claims(c,pages,'turkey')[1])
 def test_allegation_not_certainty(self):
  c,pages=self.claims('Başkanın tutuklandığı kesinleşti.',['S2','S3'])
  for s in c[0]['support']:s['quote']='Başkanın tutuklandığı iddia edildi, resmî teyit bulunmuyor.'
  self.assertIn('allegation_as_fact',n.filter_claims(c,pages,'turkey')[1])
 def test_future_event_not_completed(self):
  c,pages=self.claims('Toplantı bugün yapıldı.',['S2','S3'])
  for s in c[0]['support']:s['quote']='Toplantı yarın yapılacak, program kamuoyuyla paylaşıldı.'
  self.assertIn('future_as_completed',n.filter_claims(c,pages,'turkey')[1])
 def test_unsupported_number_rejected(self):
  c,pages=self.claims('BPT, faiz oranının 99 olduğunu paylaştı.')
  self.assertIn('news_unsupported_number',n.filter_claims(c,pages,'bpt')[1])
 def test_known_source_url_survives_lexical_contract(self):
  c,pages=self.claims('BPT, Merkez Bankası faiz kararını paylaştı. Kaynak: https://t.me/bpthaber/1')
  accepted,rejected=p.grounded(json.dumps({'claims':c},ensure_ascii=False),pages)
  self.assertTrue(accepted);self.assertFalse(rejected)
 def test_conflict_policy_not_keyword_match_proof(self):
  prompt=p.review_prompt('gündem',[],[],plan={'news_scope':'turkey'})
  self.assertIn('çelişirse',prompt);self.assertIn('aynı iddianın',prompt)
if __name__=='__main__':unittest.main()
