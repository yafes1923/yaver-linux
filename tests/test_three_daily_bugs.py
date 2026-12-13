import json,os,tempfile,subprocess,sys
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import Mock,patch
from test_daily_completion import QtTests
from yaver_linux.network.web import research,read_page
from yaver_linux.network.search import SearchBroker
from yaver_linux.network.relevance import relevant,search_query
from yaver_linux.intents import network_intent
from yaver_linux.actions.catalog import recognize
from yaver_linux.actions.disks import disk_report
from yaver_linux.system_info import disk_type
from yaver_linux.controller import Controller
from yaver_linux.memory_store import MemoryStore

class ThreeDailyBugs(QtTests):
    def test_blog_semantic_time_is_read_but_ambiguous_dates_are_not_guessed(self):
        def fetch(url):
            if url.endswith('/robots.txt'):return 404,{},b''
            return 200,{'content-type':'text/html'},html.encode()
        html='<title>CachyOS release</title><article><time datetime="2026-08-09"></time><p>'+('CachyOS release notes '*10)+'</p></article>'
        self.assertEqual(read_page('https://cachyos.org/blog/release/',fetch)['published'],'2026-08-09')
        html+='<time datetime="2026-08-10"></time>'
        self.assertEqual(read_page('https://cachyos.org/blog/release/',fetch)['published'],'')
    def test_release_search_uses_primary_publisher_and_undated_listing_is_not_latest_proof(self):
        query="CachyOS'un son sürümü ne?"
        self.assertEqual(search_query(query),'CachyOS release site:cachyos.org/blog/')
        hit={'title':'CachyOS releases','url':'https://cachyos.org/category/release/','snippet':'CachyOS'}
        page=dict(hit,text='CachyOS releases',published='',retrieved='today',snippet_only=False)
        result=research(query,'',api=lambda *_:[hit],reader=lambda _:page)
        self.assertEqual(result['evidence'],[]);self.assertIn('doğrulanamadı',result['text'])

    def test_named_subject_filters_irrelevant_and_redirected_pages(self):
        query="CachyOS'un son sürümü ne?"
        hits=[{'title':'Apple iOS release','url':'https://apple.com/ios','snippet':'Android news'},
              {'title':'CachyOS release','url':'https://cachyos.org/blog/release','snippet':'CachyOS news'}]
        reader=Mock(return_value={'title':'CachyOS release','url':hits[1]['url'],'text':'CachyOS release notes','published':'','retrieved':'today','snippet_only':False})
        result=research(query,'',api=lambda *_:hits,reader=reader)
        self.assertEqual(len(result['sources']),1);reader.assert_called_once_with(hits[1]['url'])
        reader.return_value.update(title='Apple',url='https://apple.com/',text='iOS release')
        result=research(query,'',api=lambda *_:hits,reader=reader)
        self.assertEqual(result['sources'],[]);self.assertEqual(result['evidence'],[])

    def test_subscriber_query_routes_to_search_and_requires_named_person(self):
        query="Yusuf İpek'in YouTube'da kaç abonesi var?"
        self.assertEqual(network_intent(query),('search',query,0))
        self.assertFalse(relevant(query,{'title':'Yusuf başka kanal','snippet':'YouTube subscribers'}))
        hit={'title':'Yusuf Ipek YouTube','url':'https://youtube.com/@YusufIpek','snippet':'Yusuf İpek abone sayısı'}
        self.assertTrue(relevant(query,hit))
        result=research(query,'',api=lambda *_:[hit],reader=Mock(side_effect=ValueError('blocked')))
        self.assertFalse(result['evidence']);self.assertIn('doğrulanamadı',result['text'])

    def test_empty_results_do_not_block_following_brave_query_and_fallback_error_is_preserved(self):
        brave=Mock();brave.search.side_effect=[ValueError('Brave okunabilir sonuç döndürmedi.'),{'hits':[],'images':[],'provider':'Brave Search'}]
        broker=SearchBroker(brave=brave,clock=lambda:100)
        with self.assertRaisesRegex(ValueError,'okunabilir sonuç'):broker.search('ilk sorgu',configured=True)
        self.assertEqual(broker.search('ikinci sorgu',configured=True)['provider'],'Brave Search')
        brave.search.side_effect=ValueError('Brave Search erişim yetkisi reddedildi (HTTP 403).')
        searx=Mock();searx.search.side_effect=ValueError('JSON desteklenmiyor')
        with self.assertRaisesRegex(ValueError,'HTTP 403.*JSON desteklenmiyor'):
            SearchBroker(brave=brave,searx=searx).search('bir sorgu',configured=True,endpoint='https://example.org')

    def test_disk_types_partitions_and_unknown_transport_are_measured(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);sysclass=root/'class';sysclass.mkdir()
            for name,rot in [('nvme0n1','0'),('sdb','1'),('sdc','0')]:
                node=sysclass/name/'queue';node.mkdir(parents=True);(node/'rotational').write_text(rot)
            sata=root/'devices/ata1/block/sda';(sata/'queue').mkdir(parents=True);(sata/'queue/rotational').write_text('0')
            (sysclass/'sda').symlink_to(sata,target_is_directory=True)
            (sata/'sda1').mkdir();(sata/'sda1/partition').write_text('1');(sysclass/'sda1').symlink_to(sata/'sda1',target_is_directory=True)
            for name,expected in [('nvme0n1','NVMe SSD'),('sdb','HDD'),('sda1','SATA SSD'),('sdc','SSD (bağlantı türü ölçülemiyor)'),('missing','Türü ölçülemiyor')]:
                self.assertEqual(disk_type('/dev/'+name,sysclass),expected)

    def test_disk_followup_reports_type_total_used_and_free(self):
        self.assertEqual(recognize('HDD peki?'),('disk.usage',{}))
        with patch('yaver_linux.system_info.disk_type',return_value='NVMe SSD'):
            result=disk_report([N(device='/dev/nvme0n1p2',mountpoint='/',fstype='ext4')],usage=lambda _:N(total=100*2**30,used=25*2**30,free=75*2**30,percent=25),statvfs=lambda _:None,stat=lambda _:N(st_dev=1))
        for value in ('NVMe SSD','100','25','75'):self.assertIn(value,result['spoken_text'])
        self.assertEqual(result['disks'][0]['type'],'NVMe SSD')

    def test_all_notes_alias_requires_confirmation_and_database_stays_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            personal=Path(tmp)/'personal';b=Controller(Path(tmp),memory_directory=personal);b.preferences.values['spokenReplies']=False
            try:
                self.wait(lambda:b.memory.ready)
                b.memory.configure(True,True,True);self.wait(lambda:not b.memory.busy)
                b.memory.saveMemory('','Birinci not');self.wait(lambda:not b.memory.busy)
                b.sendMessage('Bütün notları sil');self.assertEqual(b.memory.memoryCount,1)
                b.sendMessage('Evet sil');self.wait(lambda:not b.busy and not b.memory.busy)
                b.memory.refresh();self.wait(lambda:not b.memory.busy)
                self.assertEqual(b.memory.memories,[])
                store=MemoryStore(personal)
                try:self.assertEqual(store.memory_scope()['count'],0);self.assertTrue(store.conversations())
                finally:store.close()
                b.sendMessage('Bütün notları sil');self.assertIn('Zaten',b.messages[-1]['text']);self.assertIsNone(b._pending_followup)
            finally:b.close()

    def test_actual_memory_delete_button_and_dialog(self):
        result=subprocess.run([sys.executable,str(Path(__file__).parent/'fixtures/clear_notes_ui.py')],capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
