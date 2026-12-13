"""Exercise candidate ranking, publication lanes and reusing exactly cited evidence."""
from datetime import datetime, timezone
import json
import unittest
from unittest.mock import Mock

from yaver_linux.network import comparison, research_policy as policy
from yaver_linux.network.budget import SearchBudget
from yaver_linux.network.search import SearchBroker
from yaver_linux.network.web import PageParser, research


def plan(*requires):
    return policy.decision(json.dumps({
        'route': 'research', 'query': 'Pond Ash file management comparison', 'time': 'none',
        'focus': {'need': 'comparison', 'dimensions': ['batch file conversion']},
        'comparison': {'options': ['Pond', 'Ash'], 'objective': 'batch conversion',
                       'official_sites': ['docs.pond.example', 'ash.example'], 'language': 'en',
                       'criteria': [{'priority': 'requested', 'requires': list(requires),
                                     'terms': 'batch file conversion workflow',
                                     'supplement': 'Pond Ash batch file conversion documentation'}]},
    }))


def hit(host, title, snippet, path='article'):
    return dict(url=f'https://{host}/{path}', title=title, snippet=snippet)


def page(candidate):
    return dict(candidate, text=candidate['snippet']+' Original documentation and ample technical details.',
                published='2026-11-19', retrieved='2026-11-19T00:00:00Z', snippet_only=False)


class DiscoveryTests(unittest.TestCase):
    def test_reserve_each_project_document_from_lower_provider_rank(self):
        planned = plan('official')
        query = comparison.initial_query(planned)
        self.assertEqual(query, 'batch file conversion workflow (site:docs.pond.example OR site:ash.example)')
        hits = [
            hit('sponsored.example', 'Pond Ash advertising feature comparison', 'Paid or sponsored promotional summary.'),
            hit('forum.example', 'Pond Ash user experiences', 'Unstructured forum comments about both apps.'),
            hit('docs.pond.example', 'Batch conversion user manual', 'Select all files and run the conversion workflow.'),
            hit('manual.ash.example', 'Batch conversion handbook', 'Ash transforms each file according to an active preset.'),
        ]
        trace = {}
        result = research(query, '', api=lambda *_: hits, reader=lambda url: page(next(x for x in hits if x['url']==url)),
                          comparison_plan=planned, discovery=trace)
        self.assertEqual([p['url'] for p in result['evidence'][:2]], [h['url'] for h in hits[2:]])
        by_url={r['url']:r for r in trace['candidates']}
        self.assertEqual(by_url[hits[2]['url']]['provider_rank'],3)
        self.assertEqual(by_url[hits[2]['url']]['selected_rank'],1)
        self.assertEqual(by_url[hits[2]['url']]['stage'],'page_read')

    def test_benchmark_priority_uses_method_without_publisher_registry(self):
        planned = plan('independent','measurement')
        self.assertEqual(comparison.initial_query(planned),planned['query'])
        links = [hit('famous.example','Pond Ash sponsored roundup','Sponsored introduction from the vendor.'),
                 hit('unlisted.example','Pond Ash test setup and methodology','Both products use the same workload.')]
        trace = {}
        result = research(planned['query'],'',api=lambda *_:links,
                          reader=lambda url:page(next(h for h in links if h['url']==url)),
                          comparison_plan=planned,discovery=trace)
        self.assertEqual(result['evidence'][0]['url'],links[1]['url'])

    def test_read_failure_is_recorded_and_does_not_fill_a_comparison_slot(self):
        planned = plan('official')
        hits = [hit('docs.pond.example','Unavailable Pond manual','Could exist.'),
                hit('ash.example','Ash workflow manual','Original Ash manual for group operations.'),
                hit('docs.pond.example','Pond manual accessible copy','Original Pond instructions.',path='open')]
        def read(url):
            if url==hits[0]['url']:raise TimeoutError('timed out; original body remains private')
            return page(next(h for h in hits if h['url']==url))
        trace={}
        result=research(comparison.initial_query(planned),'',api=lambda *_:hits,reader=read,
                        comparison_plan=planned,discovery=trace)
        self.assertEqual({p['url'] for p in result['evidence']},{hits[1]['url'],hits[2]['url']})
        self.assertEqual(trace['candidates'][0]['stage'],'snippet_only')
        self.assertNotIn('original body',str(trace))

    def test_supplement_searches_only_the_uncovered_official_option(self):
        planned=plan('official','independent')
        query=comparison.initial_query(planned)
        coverage=[dict(status='partial',official_options=[1],independent_options=[])]
        self.assertEqual(comparison.supplement_query(planned['comparison'],coverage,query),
                         'batch file conversion workflow (site:ash.example)')
        self.assertEqual(comparison.supplement_query(planned['comparison'],[dict(status='answered')],query),'')
        self.assertFalse(comparison.distinct_query('alpha beta gamma benchmark test setup',
                                                   'gamma alpha beta test setup benchmark'))

    def test_one_vendor_cannot_count_as_both_official_publishers(self):
        planned=plan('official')
        claim=dict(id='C1',text='İki ürünün belgesel açıklaması.',
                   support=[dict(source='S1',quote='The author mentions both applications.')])
        raw=json.dumps(dict(
            answers_question=True,conclusion_supported=True,supported=['C1'],
            irrelevant=[],contradicted=[],insufficient=[],
            coverage=[dict(status='answered',basis='direct',claims=['C1'],
                           evidence=[dict(claim='C1',source='S1',kind='project',options=[1,2])])]))
        accepted,counts=policy.reviewed(raw,[claim],planned,[dict(id='S1',url='https://docs.pond.example/manual')])
        self.assertEqual(accepted,[claim])
        self.assertEqual(counts['coverage'][0]['official_options'],[1])
        self.assertEqual(counts['outcome'],'partial')
        self.assertFalse(counts['conclusion_supported'])

    def test_table_extraction_and_late_evidence_preserve_exact_cell_values(self):
        parser=PageParser(structured_tables=True)
        parser.feed('<table><tr><th>Device</th><th>Peak RAM</th></tr><tr><td>Ash</td><td>456 MB</td></tr></table>')
        table=''.join(parser.parts)
        self.assertIn('Ash  | 456 MB',table)
        contents='Earlier material unrelated to the workload and manual. '*93+'\n'+table
        sections=policy.evidence_sections(contents,plan('measurement'))
        index=next(k for k,v in sections.items() if '456 MB' in v)
        pages=[dict(id='S1',url='https://lab.example/ash',text=contents)]
        raw=json.dumps(dict(claims=[dict(id='C1',text='Ash için 456 MB ölçüldü.',support=[f'S1.{index}'])]))
        self.assertTrue(policy.grounded(raw,pages,plan('measurement'))[0])

    def test_mb_mib_and_percentage_are_not_interchangeable(self):
        first='Method: 45 MB allocated for the first application after starting the test.'
        second='Across runs, the published fluctuation was 12%.'
        text=first+' The alternative consumed 45 MiB in idle mode. '+second
        pages=[dict(id='S1',url='https://lab.example/sizing',text=text)]
        for quote,claim,ok in [
            (first,'45 MB ayrıldı.',True),
            (first,'45 MiB ayrıldı.',False),
            (second,'Dalgalanma %12 oldu.',True),
            (second,'Dalgalanma 12 MB oldu.',False),
            (first,'Kullanım %45 oldu.',False),
        ]:
            raw=json.dumps(dict(claims=[dict(id='C1',text=claim,support=[dict(source='S1',quote=quote)])]))
            self.assertEqual(bool(policy.grounded(raw,pages,plan('measurement'))[0]),ok)

    def test_budget_preflight_reports_real_counter_without_reserving(self):
        budget=SearchBudget(clock=lambda:datetime(2026,11,19,tzinfo=timezone.utc),task=('quality',1))
        broker=SearchBroker(Mock(),Mock(),budget=budget)
        broker.begin_request()
        self.assertEqual(broker.supplemental_block(),'')
        budget.reserve()
        self.assertEqual(broker.supplemental_block(),'task_budget')
        self.assertEqual(broker.request_calls,0)
        fresh=SearchBroker(Mock(),Mock(),budget=SearchBudget(task=('quality',1)))
        fresh.begin_request(limit=0)
        self.assertEqual(fresh.supplemental_block(),'request_budget')
