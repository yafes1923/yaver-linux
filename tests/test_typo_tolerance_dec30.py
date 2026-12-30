"""Typo tolerance tests (30 Dec 2026) — stdlib-only, no Qt/model/network required."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from yaver_linux.typo import (
    check_file_name_candidates,
    damerau_levenshtein,
    fold_tr,
    match_action_verb,
    match_candidates,
    max_edit_distance,
    name_forms,
    split_destructive_verb_suggestion,
)
from yaver_linux.actions.desktop import DesktopRegistry, application_intent
from yaver_linux.actions.catalog import recognize
from yaver_linux.security import PolicyError


class TypoCoreTests(unittest.TestCase):
    def test_turkish_folding_and_edit_budgets(self):
        self.assertEqual(fold_tr('İSTANBUL ÇĞÖŞÜ ı'), 'istanbul cgosu i')
        self.assertEqual(max_edit_distance(1), 0)
        self.assertEqual(max_edit_distance(3), 0)
        self.assertEqual(max_edit_distance(4), 1)
        self.assertEqual(max_edit_distance(7), 1)
        self.assertEqual(max_edit_distance(8), 2)
        self.assertEqual(max_edit_distance(14), 2)

    def test_damerau_levenshtein_transposition_counts_as_one(self):
        self.assertEqual(damerau_levenshtein('firfeox', 'firefox'), 1)
        self.assertEqual(damerau_levenshtein('dolhpin', 'dolphin'), 1)
        self.assertEqual(damerau_levenshtein('kruler', 'kruler'), 0)
        self.assertEqual(damerau_levenshtein('kldr', 'kaldir'), 2)

    def test_short_three_char_names_never_fuzzy_correct(self):
        res = match_candidates('vls', [('vlc', 'vlc', ('VLC', 'vlc'))])
        self.assertEqual(res.status, 'none')
        self.assertIsNone(res.best)

    def test_action_verb_typo_tolerance_and_destructive_limit(self):
        self.assertEqual(match_action_verb('ac'), 'aç')
        self.assertEqual(match_action_verb('acsana'), 'aç')
        self.assertEqual(match_action_verb('açsna'), 'aç')
        self.assertEqual(match_action_verb('kpat'), 'kapat')
        self.assertEqual(match_action_verb('kaldr'), 'kaldır')
        self.assertEqual(match_action_verb('kldir'), 'kaldır')
        # Destructive verbs must NOT accept 2+ edits or fuzzy 3-char matches
        self.assertIsNone(match_action_verb('kldr'))
        self.assertIsNone(match_action_verb('sal'))
        self.assertIsNone(match_action_verb('nasıl'))
        self.assertIsNone(match_action_verb('oku'))

    def test_file_name_check_never_auto_applies_fuzzy_match(self):
        exact = check_file_name_candidates('rapor.pdf', ['rapor.pdf', 'rapor2.pdf'])
        self.assertEqual(exact.status, 'exact')
        self.assertTrue(exact.auto_apply)

        fuzzy = check_file_name_candidates('rapr.pdf', ['rapor.pdf', 'notlar.txt'])
        self.assertEqual(fuzzy.status, 'single')
        self.assertTrue(fuzzy.corrected)
        self.assertFalse(fuzzy.auto_apply)
        self.assertEqual(fuzzy.best, 'rapor.pdf')


class DesktopTypoResolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.root.chmod(0o700)
        self.apps = self.root / 'apps'
        self.apps.mkdir()
        self.apps.chmod(0o700)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.bin.chmod(0o700)
        self.registry = DesktopRegistry(self.apps, self.bin, os.getuid())
        self._entry('org.kde.kcalc.desktop', 'Hesap Makinesi', 'kcalc', categories='Qt;KDE;Utility;Calculator;', generic='Hesap Makinesi')
        self._entry('firefox.desktop', 'Firefox', 'firefox', categories='Network;WebBrowser;', generic='Web Tarayıcısı')
        self._entry('org.kde.dolphin.desktop', 'Dolphin', 'dolphin', categories='Qt;KDE;System;FileManager;', generic='Dosya Yöneticisi')
        self._entry('systemsettings.desktop', 'Sistem Ayarları', 'systemsettings', categories='Qt;KDE;Settings;', generic='Sistem Ayarları')

    def tearDown(self):
        self.tmp.cleanup()

    def _entry(self, identity, name, program, categories='', generic=''):
        binary = self.bin / program
        binary.write_text('#!/bin/sh\nexit 0\n')
        binary.chmod(0o700)
        lines = [
            '[Desktop Entry]',
            'Type=Application',
            f'Name={name}',
            f'Name[tr]={name}',
            f'GenericName={generic}',
            f'GenericName[tr]={generic}',
            f'Categories={categories}',
            f'Exec={program}',
        ]
        path = self.apps / identity
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        path.chmod(0o644)

    def test_requested_desktop_typo_phrases_auto_resolve_with_note(self):
        cases = [
            ('hesap makiesini aç', 'desktop.open', 'org.kde.kcalc.desktop', 'Hesap Makinesi'),
            ('hesap makinasını aç', 'desktop.open', 'org.kde.kcalc.desktop', 'Hesap Makinesi'),
            ('hesp makinesini aç', 'desktop.open', 'org.kde.kcalc.desktop', 'Hesap Makinesi'),
            ('hesap makinesini ac', 'desktop.open', 'org.kde.kcalc.desktop', 'Hesap Makinesi'),
            ('firefx aç', 'desktop.open', 'firefox.desktop', 'Firefox'),
            ('dolpin aç', 'desktop.open', 'org.kde.dolphin.desktop', 'Dolphin'),
            ('dosya yönetcisini aç', 'desktop.open', 'org.kde.dolphin.desktop', 'Dolphin'),
            ('ayarlrı aç', 'desktop.open', 'systemsettings.desktop', 'Sistem Ayarları'),
            ('hesap makinesni kapat', 'desktop.close', 'org.kde.kcalc.desktop', 'Hesap Makinesi'),
        ]
        for text, expected_action, expected_id, expected_name in cases:
            with self.subTest(text=text):
                intent = recognize(text)
                self.assertIsNotNone(intent, f'Not recognized: {text}')
                action, params = intent
                self.assertEqual(action, expected_action)
                res = self.registry.resolution(params['app'])
                self.assertIn('target', res, f'Expected single target for {text}, got {res}')
                target = json.loads(res['target'])
                self.assertEqual(target['id'], expected_id)
                self.assertEqual(res['name'], expected_name)
                if res.get('corrected'):
                    self.assertEqual(res.get('assumed_note'), f'{expected_name} olarak anladım')

    def test_verb_typo_open_and_close(self):
        self.assertEqual(application_intent('hesap makinesini acsana')[0], 'desktop.open')
        self.assertEqual(application_intent('hesap makinesini açsna')[0], 'desktop.open')
        self.assertEqual(application_intent('firefox kpat')[0], 'desktop.close')

    def test_ambiguous_close_candidates_cap_at_three_choices(self):
        for i in range(4):
            self._entry(f'org.example.kalem{i}.desktop', f'Kalem{i}', f'kalem{i}')
        res = self.registry.resolution('kalemx')
        self.assertIn('choices', res)
        self.assertNotIn('target', res)
        self.assertLessEqual(len(res['choices']), 3)
        self.assertTrue(res.get('prompt', '').startswith('Hangisini demek istedin:'))

    def test_false_positives_do_not_open_apps(self):
        for text in ('kitap oku', 'hava nasıl'):
            with self.subTest(text=text):
                intent = recognize(text)
                self.assertIsNone(intent)

        # "kapı aç" must not match any installed app
        intent = recognize('kapı aç')
        if intent is not None:
            self.assertEqual(intent[0], 'desktop.open')
            with self.assertRaises(PolicyError):
                self.registry.resolution(intent[1]['app'])

    def test_unseen_transposition_and_missing_char_cases(self):
        self._entry('org.example.blender.desktop', 'Blender', 'blender')
        res = self.registry.resolution('blneder')
        self.assertIn('target', res)
        self.assertEqual(json.loads(res['target'])['id'], 'org.example.blender.desktop')
        self.assertEqual(res['assumed_note'], 'Blender olarak anladım')

    def test_previous_fixed_phrases_not_regressed(self):
        unchanged = [
            ('kurulu uygulamaları göster', ('desktop.list', {})),
            ('kurulu uygulamaları listele', ('desktop.list', {})),
            ('yüklü uygulamalar neler', ('desktop.list', {})),
            ('yüklü uygulamaları göster', ('desktop.list', {})),
            ('çalışan uygulamaları göster', ('desktop.windows', {})),
            ('açık pencereleri göster', ('desktop.windows', {})),
            ('şu pencereyi öne getir', ('desktop.focus', {'app': ''})),
            ('bu pencereyi öne getir', ('desktop.focus', {'app': ''})),
            ('o pencereyi öne getir', ('desktop.focus', {'app': ''})),
            ('Dolphin penceresini öne getir', ('desktop.focus', {'app': 'dolphin'})),
            ("Steam'i öne getir", ('desktop.focus', {'app': 'steam'})),
        ]
        for text, expected in unchanged:
            with self.subTest(text=text):
                self.assertEqual(application_intent(text), expected)
                self.assertEqual(recognize(text), expected)

        # Pronoun and non-app object exclusions must stay rejected.
        for blocked in (
            'bunu aç', 'şunu aç', 'onu aç', 'hepsini kapat',
            'Belgeler klasörünü aç', 'rapor dosyasını aç',
            'ses ayarını aç', 'cpu ibresini aç', 'bildirimleri aç',
            'bilgisayarı yeniden başlat', 'sistemi yeniden başlat', 'bilgisayarı kapat',
            'iki dizelik kısa bir şiir yazar mısın',
        ):
            with self.subTest(blocked=blocked):
                self.assertIsNone(application_intent(blocked))
        self.assertIsNone(recognize('iki dizelik kısa bir şiir yazar mısın'))

    def test_verb_repeated_char_and_destructive_suggestion(self):
        intent = recognize('hesap makinesini açç')
        self.assertIsNotNone(intent)
        self.assertEqual(intent[0], 'desktop.open')
        res = self.registry.resolution(intent[1]['app'])
        self.assertIn('target', res)
        self.assertEqual(json.loads(res['target'])['id'], 'org.kde.kcalc.desktop')

        # Destructive verb typo must NOT auto-execute; suggestion only.
        self.assertIsNone(recognize('firefox sli'))
        self.assertEqual(split_destructive_verb_suggestion('firefox sli'), ('firefox', 'sil'))

    def test_nodisplay_hidden_entry_never_matches_via_suffix_or_fuzzy(self):
        # Simulate xdg-desktop-portal-gtk or similar NoDisplay background service
        path = self.apps / 'xdg-desktop-portal-gtk.desktop'
        binary = self.bin / 'xdg-desktop-portal-gtk'
        binary.write_text('#!/bin/sh\nexit 0\n')
        binary.chmod(0o700)
        path.write_text(
            '[Desktop Entry]\nType=Application\nName=Kapı\nNoDisplay=true\nExec=xdg-desktop-portal-gtk\n',
            encoding='utf-8',
        )
        path.chmod(0o644)
        # Suffix-stripped "kapıyı" or fuzzy "kapx" MUST NOT match a NoDisplay entry.
        with self.assertRaises(PolicyError):
            self.registry.resolution('kapıyı')
        with self.assertRaises(PolicyError):
            self.registry.resolution('kapx')
        # Exact raw name/id on NoDisplay still resolves.
        exact = self.registry.resolution('xdg-desktop-portal-gtk.desktop')
        self.assertIn('target', exact)

    def test_multiword_firefox_esr_prefix_and_typo_matching(self):
        # Replace single Firefox entry with real Debian-style Firefox ESR entry.
        (self.apps / 'firefox.desktop').unlink()
        self._entry('firefox-esr.desktop', 'Firefox ESR', 'firefox-esr', categories='Network;WebBrowser;', generic='Web Tarayıcısı')
        for phrase, expected_action in (
            ('firefox aç', 'desktop.open'),
            ('fierfox aç', 'desktop.open'),
            ("firefx'u kapat", 'desktop.close'),
        ):
            with self.subTest(phrase=phrase):
                intent = recognize(phrase)
                self.assertIsNotNone(intent)
                self.assertEqual(intent[0], expected_action)
                res = self.registry.resolution(intent[1]['app'])
                self.assertIn('target', res, f'Failed for {phrase}: {res}')
                self.assertEqual(json.loads(res['target'])['id'], 'firefox-esr.desktop')

    def test_prefix_comparison_table_never_drops_to_not_found(self):
        # Static baseline table of real-world desktop entries and expected outcomes.
        (self.apps / 'firefox.desktop').unlink()
        self._entry('firefox-esr.desktop', 'Firefox ESR', 'firefox-esr', categories='Network;WebBrowser;', generic='Web Tarayıcısı')
        self._entry('libreoffice-writer.desktop', 'LibreOffice Writer', 'libreoffice', categories='Office;')
        self._entry('libreoffice-calc.desktop', 'LibreOffice Calc', 'libreoffice', categories='Office;')
        expected_table = [
            ('firefox', 'single_target', 'firefox-esr.desktop'),
            ('ayarlar', 'single_target', 'systemsettings.desktop'),
            ('hesap makinesi', 'single_target', 'org.kde.kcalc.desktop'),
            ('dolphin', 'single_target', 'org.kde.dolphin.desktop'),
            ('libreoffice', 'choices', 2),
        ]
        for query, kind, expected in expected_table:
            with self.subTest(query=query):
                res = self.registry.resolution(query)
                if kind == 'single_target':
                    self.assertIn('target', res, f'{query} -> {res}')
                    self.assertEqual(json.loads(res['target'])['id'], expected)
                else:
                    self.assertIn('choices', res, f'{query} -> {res}')
                    self.assertEqual(len(res['choices']), expected)


class PackageTypoRecognitionTests(unittest.TestCase):
    def test_package_install_and_remove_verb_typos_recognized(self):
        self.assertEqual(recognize('krular kur'), ('package.install', {'package': 'krular'}))
        self.assertEqual(recognize('kruler kaldr'), ('package.remove', {'package': 'kruler'}))
        self.assertEqual(recognize('kruler kldr'), None)

    def test_package_typo_suggestion_never_auto_applies_and_exact_untouched(self):
        installed = [('kruler', 'kruler', ('kruler',)), ('kate', 'kate', ('kate',))]
        exact = match_candidates('kruler', installed, auto_apply_fuzzy=False)
        self.assertEqual(exact.status, 'exact')
        self.assertFalse(exact.corrected)

        typo = match_candidates('krular', installed, auto_apply_fuzzy=False)
        self.assertEqual(typo.status, 'single')
        self.assertTrue(typo.corrected)
        self.assertFalse(typo.auto_apply)
        self.assertEqual(typo.best, 'kruler')


if __name__ == '__main__':
    unittest.main()
