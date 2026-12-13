"""TDD regression tests for UI simplification, chat bubble sizing, Tasks/Logs
human-readable formatting, local Turkish datetime formatting, direct-first
comparison answers, and Linux news summary consistency.
"""
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from PySide6.QtCore import QCoreApplication, QObject

from yaver_linux.actions.controller import format_task_entry
from yaver_linux.event_presenter import summarize_events, technical_events
from yaver_linux.network import news_agenda, research_policy as policy
from yaver_linux.time_format import format_duration_ms, format_local_datetime, format_message_time


class TimeFormatTests(unittest.TestCase):
    def test_formats_iso_to_local_turkish_date_and_duration(self):
        # 2026-11-21T20:24:00+00:00 -> 23:24 in Europe/Istanbul (+03:00)
        dt = format_local_datetime('2026-11-21T20:24:00+00:00', tz_name='Europe/Istanbul')
        self.assertEqual(dt, '21 Kasım 2026 · 23:24')
        self.assertNotIn('T', dt)
        self.assertNotIn('+00:00', dt)

        now = datetime.fromisoformat('2026-11-21T23:25:00+03:00')
        self.assertEqual(format_message_time('2026-11-21T23:24:00+03:00', now=now), '23:24')
        self.assertEqual(format_message_time('2026-11-20T18:10:00+03:00', now=now), '20 Kasım 2026 · 18:10')

        self.assertEqual(format_duration_ms(51481), '51,5 saniye')
        self.assertEqual(format_duration_ms(800), '0,8 saniye')
        self.assertEqual(format_duration_ms(72000), '1 dakika 12 saniye')


class TaskHistoryFormattingTests(unittest.TestCase):
    def test_simplifies_real_task_rows_without_risk_codes_or_iso_timestamps(self):
        whatsapp = format_task_entry({
            'id': '0716624e57534db18300fc57b8984a8b',
            'title': 'Uygulama aç',
            'action': 'desktop.open',
            'mode': 'Root',
            'risk': 'R1 · Düşük',
            'time': '2026-11-21T14:43:47+00:00',
            'state': 'Tamamlandı',
            'result': 'WhatsApp Web açıldı; penceresi doğrulandı.',
        }, tz_name='Europe/Istanbul')
        self.assertEqual(whatsapp['displayTitle'], 'WhatsApp Web açıldı')
        self.assertEqual(whatsapp['displayTime'], '21 Kasım 2026 · 17:43')
        self.assertEqual(whatsapp['displayState'], 'Başarılı')
        self.assertEqual(whatsapp['displayNote'], '')
        # Original backend fields remain intact (never mutated)
        self.assertEqual(whatsapp['state'], 'Tamamlandı')
        self.assertNotIn('R1', whatsapp['displayTitle'])

        cancelled = format_task_entry({
            'id': '64c0ea6c598041a28e8a767c3028f771',
            'title': 'Konumu dosya yöneticisinde aç',
            'action': 'path.open',
            'mode': 'Sadece Öneri',
            'risk': 'R1 · Düşük',
            'time': '2026-11-21T13:39:27+00:00',
            'state': 'İptal edildi',
            'result': 'Çalışma modu değişti; eski plan/onay geçersiz.',
        }, tz_name='Europe/Istanbul')
        self.assertEqual(cancelled['displayTitle'], 'Dosya yöneticisini açma işlemi iptal edildi')
        self.assertEqual(cancelled['displayTime'], '21 Kasım 2026 · 16:39')
        self.assertEqual(cancelled['displayState'], 'İptal edildi')
        self.assertIn('Çalışma modu', cancelled['displayNote'])


class LogsPresenterTests(unittest.TestCase):
    def test_simple_view_hides_raw_json_groups_voice_noise_and_technical_view_preserves_debug(self):
        raw = [
            {'time': '2026-11-21T23:24:32+03:00', 'kind': 'ses', 'level': 'Bilgi',
             'detail': 'Mikrofon etkinliği değişti · {"active": false, "canRecord": true}'},
            {'time': '2026-11-21T23:24:32+03:00', 'kind': 'ses', 'level': 'Bilgi',
             'detail': 'Ses durumu değişti: idle → idle · {"active": false}'},
            {'time': '2026-11-21T23:24:32+03:00', 'kind': 'ses', 'level': 'Bilgi',
             'detail': 'Oynatma tamamlandı · {"active": false, "aygıt": {"at_end": true}}'},
            {'time': '2026-11-21T23:24:10+03:00', 'kind': 'araştırma_tanı', 'level': 'Bilgi',
             'detail': json.dumps({'stage': 'timing_summary', 'request_id': 'req1', 'total_ms': 51481})},
            {'time': '2026-11-21T23:24:10+03:00', 'kind': 'araştırma_tanı', 'level': 'Bilgi',
             'detail': json.dumps({'stage': 'completed', 'request_id': 'req1', 'verified_claims': 4, 'sources': 2})},
            {'time': '2026-11-21T23:24:05+03:00', 'kind': 'araştırma_tanı', 'level': 'Bilgi',
             'detail': json.dumps({'stage': 'grounding', 'request_id': 'req1', 'accepted': 4})},
            {'time': '2026-11-21T23:21:00+03:00', 'kind': 'ekran_tanı', 'level': 'Bilgi',
             'detail': json.dumps({'stage': 'capture', 'width': 1920})},
            {'time': '2026-11-21T23:20:00+03:00', 'kind': 'hata', 'level': 'Hata',
             'detail': 'Ağ bağlantısı zaman aşımına uğradı.'},
        ]
        simple = summarize_events(raw, tz_name='Europe/Istanbul')
        summaries = [e['summary'] for e in simple]
        joined = '\n'.join(summaries)
        self.assertNotIn('{', joined)
        self.assertNotIn('req1', joined)
        self.assertNotIn('Mikrofon etkinliği değişti', joined)
        self.assertNotIn('idle → idle', joined)
        self.assertTrue(any('51,5 saniye' in s for s in summaries), summaries)
        self.assertTrue(any('2 kaynak' in s for s in summaries), summaries)
        self.assertTrue(any('Sesli yanıt' in s for s in summaries), summaries)
        self.assertTrue(any('zaman aşımına' in s for s in summaries), summaries)

        tech = technical_events(raw, tz_name='Europe/Istanbul')
        self.assertEqual(len(tech), len(raw))
        self.assertTrue(any('req1' in e['detail'] and '51481' in e['detail'] for e in tech))
        self.assertEqual(tech[0]['fullTime'], '21 Kasım 2026 · 23:24')


class LinuxNewsAndSummaryConsistencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_direct_plan_matches_mid_sentence_turkish_period_linux_and_turkey_and_world(self):
        for q, expected_scope in (
            ('linux dünyasında bu hafta ne oldu', 'linux'),
            ('bu hafta linux dünyasında ne oldu', 'linux'),
            ('dünyada bu hafta ne oldu', 'world'),
            ('türkiyede bu hafta ne oldu', 'turkey'),
            ('yapay zekada bu hafta ne oldu', 'technology'),
        ):
            plan = news_agenda.direct_plan(q)
            self.assertIsNotNone(plan, f'direct_plan failed for: {q}')
            self.assertEqual(plan['news_scope'], expected_scope)
            self.assertEqual(plan['time'], 'week')
            if plan.get('focus'):
                self.assertEqual(plan['focus']['dimensions'], ['farklı gelişmeler'])

    def test_summary_never_mentions_dropped_claims_after_review(self):
        # Exact reproduction of real user bug: draft had 4 claims (Debian, PHP, Intel NPU, Proton)
        # + summary mentioning all 4; review kept ONLY Debian & PHP!
        accepted = [
            dict(id='C1', text='Phoronix haberine göre Debian 13.8 güvenlik güncellemeleriyle yayımlandı.',
                 support=[dict(source='S1', quote='Debian 13.8 released with security updates.')]),
            dict(id='C2', text='LWN.net’e göre PHP 8.4 için yeni bakım güncellemesi çıktı.',
                 support=[dict(source='S2', quote='PHP 8.4 maintenance update released.')]),
        ]
        dropped = [
            dict(id='C3', text='Phoronix haberine göre Intel NPU sürücüsü güncellendi.', support=[]),
            dict(id='C4', text='OMG! Ubuntu’ya göre Proton Lumo Linux uygulaması yayımlandı.', support=[]),
        ]
        stale_summary = 'Bu hafta Debian, PHP, Intel NPU sürücüsü ve Proton Lumo gelişmeleri öne çıktı.'
        self.assertEqual(policy.validate_summary(stale_summary, accepted, dropped), '')

        valid_summary = 'Bu hafta Debian ve PHP güncellemeleri öne çıktı.'
        self.assertEqual(policy.validate_summary(valid_summary, accepted, dropped), valid_summary)

    def test_comparison_puts_direct_recommendation_first_and_only_shows_ozet_when_long_or_requested(self):
        plan = dict(
            query='gmail vs proton mail security',
            user_query='gmail mi proton mail mi daha güvenli ve neden',
            risk='security',
            time='none',
            focus=dict(need='comparison', dimensions=['Şifreleme ve erişim', 'Hesap güvenliği']),
            comparison=dict(options=['Proton Mail', 'Gmail'], criteria=[]),
        )
        pages = [
            dict(id='S1', url='https://proton.me/mail/security', title='Proton Security', text='Zero-access encryption', primary=True),
            dict(id='S2', url='https://safety.google/gmail/', title='Gmail Security', text='Phishing protection and passkeys', primary=True),
        ]
        claims = [
            dict(id='C1', text='Proton Mail sıfır erişimli şifreleme ile mesaj içeriklerini sunucu erişimine kapatır.', support=[dict(source='S1', quote='Zero-access encryption')]),
            dict(id='C2', text='Gmail güçlü kimlik avı filtreleri ve geçiş anahtarı koruması sunar.', support=[dict(source='S2', quote='Phishing protection and passkeys')]),
        ]
        coverage = [
            dict(dimension='Şifreleme ve erişim', status='answered', basis='direct', claims=['C1']),
            dict(dimension='Hesap güvenliği', status='answered', basis='direct', claims=['C2']),
        ]
        conclusion = 'Gizlilik önceliğinse Proton Mail daha uygun; hesap güvenliği ve Google ekosistemi için Gmail öne çıkar.'
        summary = 'Özet: İçerik gizliliği için Proton Mail, kimlik avı koruması ve günlük kullanım kolaylığı için Gmail tercih edilebilir.'
        # Short 2-claim comparison: direct recommendation comes first, NO redundant Özet appended!
        rendered_short = policy.render(
            claims, pages, plan=plan, conclusion=conclusion, summary=summary,
            query='gmail mi proton mail mi daha güvenli ve neden', coverage=coverage,
        )
        self.assertTrue(rendered_short.startswith(conclusion) or rendered_short.startswith('**Sonuç:** ' + conclusion), rendered_short[:120])
        self.assertNotIn('**Özet:**', rendered_short)

        # Explicitly requested summary ("özetle") DOES append a single distinct Özet at the bottom!
        rendered_requested = policy.render(
            claims, pages, plan=dict(plan, user_query='gmail mi proton mail mi daha güvenli, özetle'),
            conclusion=conclusion, summary=summary,
            query='gmail mi proton mail mi daha güvenli, özetle', coverage=coverage,
        )
        self.assertIn('**Özet:**', rendered_requested)
        self.assertEqual(rendered_requested.count('Özet:'), 1)
        self.assertGreater(rendered_requested.find('**Özet:**'), rendered_requested.find('Şifreleme ve erişim'))


if __name__ == '__main__':
    unittest.main()
