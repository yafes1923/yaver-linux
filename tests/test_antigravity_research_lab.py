import importlib.util
import io
import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('research_lab',Path(__file__).resolve().parents[1]/'tools/antigravity_research_lab.py')
lab=importlib.util.module_from_spec(spec);spec.loader.exec_module(lab)
NOW=datetime(2026,11,11,12,24,tzinfo=timezone.utc)


class ResearchLabTests(unittest.TestCase):
    def claim(self,**extra):
        return {'text':'Kararlı sürüm 7.3.4.','quote':'The latest stable release is version 7.3.4.',
                'url':'https://www.kernel.org/','event_at':'','event_status':'current',**extra}

    def test_exact_read_quote_passes_but_invented_quote_does_not(self):
        claim=self.claim();page={'text':claim['quote']}
        self.assertEqual(lab.verify_claim(claim,page,NOW),[])
        self.assertIn('quote_not_in_independent_page',lab.verify_claim(claim,{'text':'A different source.'},NOW))

    def test_literal_whitespace_escapes_match_without_decoding_other_escapes(self):
        claim=self.claim(quote=r'The latest stable\n release is\\n version\t7.3.4.')
        self.assertEqual(lab.verify_claim(claim,{'text':'The latest stable\nrelease is version 7.3.4.'},NOW),[])
        self.assertNotEqual(lab.normal(r'\u0041'),lab.normal('A'))

    def test_offline_replay_preserves_search_policy_and_never_fetches(self):
        c=self.claim(quote=r'The latest stable\n release is version 7.3.4.')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'question-01.json'
            original={'asked_at':NOW.isoformat(),'question':'kernel','total_seconds':1,
                'search_calls':0,'read_calls':0,'audit':{'checks':[{'claim':c,
                'reasons':['quote_not_in_independent_page','no_actual_search','no_source_read_before_answer'],
                'accepted':False}],'accepted_claims':0,'display_answer':'Doğrulanamadı.',
                'independent_reads':1}}
            lab.save(path,original)
            lab.save(root/'question-01-audit/sources.json',{c['url']:{'page':{'text':'The latest stable release is version 7.3.4.'}}})
            before=path.read_bytes()
            with patch.object(lab,'source_read') as reader,patch.object(lab,'run_cli') as cli:
                result=lab.replay_offline(root)
            reader.assert_not_called();cli.assert_not_called()
            self.assertEqual(path.read_bytes(),before)
            check=result['rows'][0]['checks'][0]
            self.assertFalse(check['accepted'])
            self.assertNotIn('quote_not_in_independent_page',check['reasons'])
            self.assertIn('no_actual_search',check['reasons'])
            self.assertIn('no_source_read_before_answer',check['reasons'])

    def test_future_and_planned_events_cannot_be_claimed_completed(self):
        claim=self.claim(text='Başkan ziyaret etti.',quote='Başkan bugün saat 14.30 itibarıyla grubu ziyaret edecek.',
                         event_at='2026-11-11T14:30:00+00:00',event_status='completed')
        reasons=lab.verify_claim(claim,{'text':claim['quote']},NOW)
        self.assertIn('future_event_as_completed',reasons)
        self.assertIn('planned_quote_as_completed',reasons)

    def test_numeric_claim_must_occur_on_read_page(self):
        c=self.claim(text='Kararlı sürüm 9.9.9.')
        self.assertIn('number_absent_from_page',lab.verify_claim(c,{'text':c['quote']},NOW))

    def test_gate_does_not_emit_freeform_model_answer_or_failed_claims(self):
        data={'answer':'Uydurulan kesin yanıt.','claims':[self.claim()]}
        with tempfile.TemporaryDirectory() as directory,patch.object(lab,'read_page',side_effect=ValueError('robots')):
            out=lab.audit(data,Path(directory),NOW,1,1)
        self.assertEqual(out['accepted_claims'],0)
        self.assertNotIn(data['answer'],out['display_answer'])

    def test_no_search_or_cli_read_cannot_pass_even_with_matching_quote(self):
        c=self.claim()
        with tempfile.TemporaryDirectory() as directory,patch.object(lab,'read_page',return_value={'text':c['quote']}):
            out=lab.audit({'claims':[c]},Path(directory),NOW,0,0)
        self.assertIn('no_actual_search',out['checks'][0]['reasons'])
        self.assertIn('no_source_read_before_answer',out['checks'][0]['reasons'])

    def test_indirect_or_private_source_is_rejected_without_read(self):
        for url in ('https://vertexaisearch.cloud.google.com/grounding-api-redirect/test','http://localhost/','https://127.0.0.1/'):
            with self.subTest(url=url),tempfile.TemporaryDirectory() as directory,patch.object(lab,'source_read') as reader:
                out=lab.audit({'claims':[self.claim(url=url)]},Path(directory),NOW,1,1)
                self.assertFalse(out['checks'][0]['accepted']);reader.assert_not_called()

    def test_settings_deny_mutations_and_credits_and_only_allow_web_hosts(self):
        s=lab.settings();self.assertIs(s['useG1Credits'],False)
        for rule in ('command(*)','unsandboxed(*)','write_file(*)','read_file(*)','mcp(*)','execute_url(*)'):
            self.assertIn(rule,s['permissions']['deny'])
        self.assertTrue(all(r.startswith('read_url(') for r in s['permissions']['allow']))
        self.assertNotIn('read_url(*)',s['permissions']['allow'])

    def test_preloaded_real_source_satisfies_read_requirement_without_cli_fetch(self):
        c=self.claim();url=c['url'];provided={url:{'page':{'text':c['quote']}}}
        with tempfile.TemporaryDirectory() as directory,patch.object(lab,'source_read') as reader:
            out=lab.audit({'claims':[c]},Path(directory),NOW,1,0,provided)
        reader.assert_not_called();self.assertEqual(out['accepted_claims'],1)

    def test_schema_finish_is_metadata_not_an_unexpected_effect_tool(self):
        events=[{'event':'step_update','step_update':{'step_type':'tool','step_index':2,
                 'state':'ACTIVE','tool_name':'finish'}},
                {'event':'result','result':{'status':'SUCCESS','structured_output':{'claims':[]}}}]
        class Process:
            stdout=io.StringIO(''.join(json.dumps(e)+'\n' for e in events))
            stderr=io.StringIO('')
        with tempfile.TemporaryDirectory() as directory,patch.object(lab.subprocess,'Popen',return_value=Process()),patch.object(lab,'terminate'):
            out=lab.run_cli('public question',Path(directory),NOW)
        self.assertEqual(out['stop_reason'],'')
        self.assertEqual(out['search_calls'],0)

    def test_unexpected_shell_call_stops_supervisor(self):
        event={'event':'step_update','step_update':{'step_type':'tool','step_index':2,
                 'state':'ACTIVE','tool_name':'run_command'}}
        class Process:
            stdout=io.StringIO(json.dumps(event)+'\n')
            stderr=io.StringIO('')
        with tempfile.TemporaryDirectory() as directory,patch.object(lab.subprocess,'Popen',return_value=Process()),patch.object(lab,'terminate') as stop:
            out=lab.run_cli('public question',Path(directory),NOW)
        self.assertEqual(out['stop_reason'],'unexpected_tool');stop.assert_called_once()
