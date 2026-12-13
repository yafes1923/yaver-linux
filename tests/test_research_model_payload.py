"""Compact model protocol with the original evidence and review boundaries."""
import json
import unittest

from yaver_linux.network import research_policy as policy


def source(key, text, **attrs):
    return dict(id=key, url=f'https://example.org/{key}', title=f'Source {key}', text=text, **attrs)


def data(prompt):
    return json.loads(prompt.rsplit('\n', 1)[1])


class ResearchModelPayloadTests(unittest.TestCase):
    def test_numbered_evidence_reconstructs_verbatim_and_keeps_numeric_gate(self):
        text = 'The standard defines 80 MHz channels.\n\nThe draft amendment is not yet adopted.'
        pages = [source('S1', text), source('S2', 'An unrelated source with a different measurement.')]
        prompt = data(policy.evidence_prompt('channel standards', pages))
        part = prompt['WEB_VERİSİ'][0]['text']['1']
        self.assertEqual(part, 'The standard defines 80 MHz channels. The draft amendment is not yet adopted.')
        claim = dict(id='C1', text='Standart 80 MHz kanalları tanımlar.', support=['S1.1'])
        raw = lambda: json.dumps({'claims': [claim]})
        good, rejected = policy.grounded(raw(), pages)
        self.assertFalse(rejected)
        self.assertEqual(good[0]['support'], [{'source': 'S1', 'quote': part}])
        claim['text'] = 'Standart 160 MHz kanalları tanımlar.'
        self.assertEqual(policy.grounded(raw(), pages)[1], {'unsupported_number': 1})
        claim['support'] = ['S1.99']
        self.assertEqual(policy.grounded(raw(), pages)[1], {'excerpt_missing': 1})
        claim['support'] = ['S9.1']
        self.assertEqual(policy.grounded(raw(), pages)[1], {'source_missing': 1})

    def test_review_reuses_quote_without_losing_uncited_contradictory_evidence(self):
        quote = 'The lab measured 120 MB in the idle scenario.'
        context = quote + ' These results do not apply to peak memory.'
        pages = [
            source('S1', context, published='2026-11-19'),
            source('S2', 'The earlier idle result was contradicted by a corrected benchmark. ⟦Q88⟧'),
        ]
        claims = [
            dict(id=cid, text='Karşılaştırma iddiası.', support=[dict(source='S1', quote=quote)])
            for cid in ('C1','C2')
        ]
        prompt = policy.review_prompt('memory benchmark', claims, pages, plan={'risk':'security'})
        self.assertEqual(prompt.count(quote), 1)
        payload = data(prompt)
        self.assertEqual([c['support'] for c in payload['claims']], [['Q1'], ['Q1']])
        self.assertIn('⟦Q1⟧'+quote+'⟦/Q1⟧',payload['sources'][0]['text'])
        self.assertIn('do not apply',payload['sources'][0]['text'])
        self.assertIn('contradicted',payload['sources'][1]['text'])
        self.assertNotIn('⟦Q88⟧',payload['sources'][1]['text'])
        self.assertEqual(payload['scope']['risk'],'security')
        verdict=json.dumps(dict(answers_question=True,supported=['C2'],contradicted=['C1'],irrelevant=[],insufficient=[]))
        self.assertEqual([c['id'] for c in policy.reviewed(verdict,claims)[0]],['C2'])

    def test_review_keeps_quoted_context_when_quote_is_outside_excerpt(self):
        quote = 'The later amendment is provisional pending independent review.'
        page = source('S1', 'Earlier discussion remains visible. ' * 78 + quote)
        claim = dict(id='C1', text='Değişiklik henüz geçici.', support=[dict(source='S1',quote=quote)])
        payload = data(policy.review_prompt('amendment status',[claim],[page]))
        self.assertIn('Earlier discussion',payload['sources'][0]['text'])
        self.assertEqual(payload['quotes']['Q1'],{'source':'S1','text':quote})

    def test_followup_uses_verified_claim_text_without_retransmitting_source_quotes(self):
        prompt = policy.route_prompt('Peki sonraki sürüm?',dict(query='Releases',claims=[
            dict(text='3.1 yayımlandı.',support=[dict(quote='Original passage that must not be copied.')])
        ]))
        self.assertIn('3.1 yayımlandı.',prompt)
        self.assertNotIn('Original passage',prompt)
        self.assertIn('Yerel bilgisayar/dağıtım',prompt)

    def test_omitted_draft_ids_do_not_leak_into_note_and_used_extract_is_honest(self):
        claim = dict(text='Ölçüm boşta yapıldı.',support=[dict(source='S2')])
        page=source('S2','Evidence in supplied source.',live_read_failed=True)
        result=policy.render([claim],[page],uncertainty='Yük durumu bilinmiyor. S4 okunamadı.',query='benchmark')
        self.assertIn('[1]',result)
        self.assertIn('Yük durumu bilinmiyor.',result)
        self.assertNotIn('S4',result)
        self.assertIn('doğrudan okunamadı',result)
        note='Kanıt canlı okunamayan bir sağlayıcı alıntısına dayanıyor.'
        result=policy.render([claim],[page],uncertainty=note,query='benchmark')
        self.assertIn(note,result)
        self.assertNotIn('Kullanılan bazı sayfalar',result)
