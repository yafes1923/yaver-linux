"""Focused regression tests for Learning efficiency (Madde 1) and Voice quality (Madde 3) fixes (2026-12-20)."""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from yaver_linux.agent.preference_contract import shares_topic
from yaver_linux.answer_policy import VOICE_INSTRUCTIONS
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.devices import AudioDevices
from yaver_linux.audio.providers import speech_summary, spoken_text
from yaver_linux.audio.wake_word import WakeWordMonitor, confirm_unbiased_wake
from yaver_linux.learning.bundled_skills import BundledSkillLibrary
from yaver_linux.learning.guard import LearningSecurityGuard
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.skills import SkillCompiler
from yaver_linux.learning.store import LearningStore
from yaver_linux.preferences import Preferences
from yaver_linux.rich_content import StreamingSpeechSegmenter


def setUpModule():
    global _app
    _app = QCoreApplication.instance() or QCoreApplication([])


class LearningEfficiencyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "learning" / "learning.sqlite3"
        self.store = LearningStore(self.db_path)
        self.addCleanup(self.store.close)
        self.skills = SkillCompiler(self.store)
        self.bridge = SharedLearningRuntimeBridge(self.store, skills=self.skills)

    def test_generic_workflow_verbs_do_not_match_unrelated_topics(self):
        btrfs_q = (
            "Linux'ta Btrfs anlık görüntüleri (Snapper) ve geri alma mimarisini resmî kaynaklardan araştır; "
            "bulguları ab_v4_sonra/rapor.md ve ab_v4_sonra/rapor.html dosyalarına düzenli Türkçe olarak yaz, "
            "ardından yazdığın dosyaları okuyup doğrula."
        )
        kde_lesson = (
            "KDE Plasma görünüm veya panel değişikliğinden önce mevcut durumu oku, değişikliği doğrulanmış "
            "araçlarla uygula, canlı Plasma yapılandırmasından yeniden okuyarak doğrula ve geri alma yolunu koru."
        )
        desktop_lesson = (
            "Masaüstü ve pencere görevinde doğrulanan adım sırası: uygulamayı kapatma → açık pencereleri listeleme "
            "→ ekran görüntüsü alma → ekran bölgesini yakınlaştırıp okuma → ekranda tıklama."
        )
        expense_pref = "Bundan sonra yazdığın her gider özetinin en son satırı 'Denetleyen: Yaver' olsun."

        self.assertFalse(shares_topic(kde_lesson, btrfs_q))
        self.assertFalse(shares_topic(desktop_lesson, btrfs_q))
        self.assertFalse(shares_topic(expense_pref, btrfs_q))
        self.assertTrue(shares_topic(expense_pref, "Bu ayki gider özetini tablo olarak hazırla"))

    def test_bundled_diagnostic_skills_do_not_leak_into_research_queries(self):
        lib = BundledSkillLibrary()
        btrfs_q = (
            "Linux'ta Btrfs anlık görüntüleri (Snapper) ve geri alma mimarisini resmî kaynaklardan araştır; "
            "bulguları ab_v4_sonra/rapor.md ve ab_v4_sonra/rapor.html dosyalarına düzenli Türkçe olarak yaz."
        )
        pipewire_q = (
            "Linux'ta PipeWire ve WirePlumber ses yönlendirme mimarisini resmî kaynaklardan araştır; "
            "bulguları ab_v4_once/rapor.md ve ab_v4_once/rapor.html dosyalarına düzenli Türkçe olarak yaz."
        )
        btrfs_slugs = [sk["slug"] for sk in lib.match_for_query(btrfs_q, limit=5)]
        pipewire_slugs = [sk["slug"] for sk in lib.match_for_query(pipewire_q, limit=5)]
        self.assertNotIn("sec_snapshot_backup_status", btrfs_slugs)
        self.assertNotIn("audio_pipewire_output_diag", pipewire_slugs)
        self.assertNotIn("audio_microphone_input_check", pipewire_slugs)

        # Genuine local inspection / troubleshooting queries MUST still match!
        local_backup_slugs = [
            sk["slug"] for sk in lib.match_for_query("Sistemimde Snapper anlık görüntü durumunu kontrol et", limit=5)
        ]
        local_audio_slugs = [
            sk["slug"] for sk in lib.match_for_query("PipeWire hoparlörden ses gelmiyor", limit=5)
        ]
        self.assertIn("sec_snapshot_backup_status", local_backup_slugs)
        self.assertIn("audio_pipewire_output_diag", local_audio_slugs)

    def test_learned_skills_require_domain_anchor(self):
        self.skills.create_candidate_skill(
            slug="kde_reversible_customization_workflow",
            title_tr="KDE Plasma geri alınabilir özelleştirme yöntemi",
            description_tr=(
                "KDE Plasma görünüm veya panel değişikliğinden önce mevcut durumu oku, değişikliği uygula, "
                "canlı Plasma yapılandırmasından yeniden okuyarak doğrula ve geri alma yolunu koru."
            ),
            steps_markdown="1. Mevcut durumu oku.\n2. Uygula ve doğrula.",
            allowed_capabilities=["kde.inspect_desktop", "kde.undo_last_change"],
            auto_activate=True,
            verified_success_count=4,
        )
        self.skills.create_candidate_skill(
            slug="desktop_close_app_desktop_get_app_state",
            title_tr="Uygulamayı kapatma için doğrulanmış alternatif yöntem",
            description_tr=(
                "Uygulamayı kapatma başarısız olduğunda pencere içeriğini okuma kullan ve sonucu doğrula."
            ),
            steps_markdown="1. Pencere içeriğini oku ve doğrula.",
            allowed_capabilities=["desktop.close_app", "desktop.get_app_state"],
            auto_activate=True,
            verified_success_count=4,
        )
        btrfs_q = (
            "Linux'ta Btrfs anlık görüntüleri (Snapper) ve geri alma mimarisini resmî kaynaklardan araştır; "
            "bulguları rapor.md ve rapor.html dosyalarına yaz, ardından okuyup doğrula."
        )
        matched = [sk["slug"] for sk in self.skills.match_skills_for_query(btrfs_q, limit=3)]
        self.assertNotIn("kde_reversible_customization_workflow", matched)
        self.assertNotIn("desktop_close_app_desktop_get_app_state", matched)

        # Real KDE query still matches the learned KDE skill
        kde_matched = [
            sk["slug"]
            for sk in self.skills.match_skills_for_query("KDE Plasma panel görünümünü değiştirip geri alma yolunu koru", limit=3)
        ]
        self.assertIn("kde_reversible_customization_workflow", kde_matched)

    def test_advisory_context_prioritizes_shorter_way_and_reports_only_injected_ids(self):
        # Insert unrelated noise lessons (with newer timestamps) + real research shorter-way lesson
        r_research = self.store.upsert_lesson(
            kind="working_method",
            scope_key="research:web_to_report_workflow",
            title_tr="İnternet araştırması ve rapor üretme yöntemi",
            lesson_tr=(
                "İnternet araştırması ve rapor görevinde kaynakları `web.read_pages` ile toplu oku, "
                "Markdown/HTML çıktıyı tek geçişte yaz. "
                "Daha kısa yol: birden çok sayfayı tek tek değil web.read_pages ile birlikte oku; "
                "planı yalnız başta ve bitişte güncelle."
            ),
            alternative_tr="files.write_text",
            status="active",
            alpha_delta=3.0,
            now_ts=time.time() - 600,
        )
        r_expense = self.store.upsert_lesson(
            kind="user_correction",
            scope_key="files:memory.save_note",
            title_tr="Çalışma tercihi",
            lesson_tr="Bundan sonra yazdığın her gider özetinin en son satırı 'Denetleyen: Yaver' olsun.",
            trust_tier="user_confirmed",
            status="active",
            alpha_delta=5.0,
            now_ts=time.time() - 10,
        )
        r_desktop = self.store.upsert_lesson(
            kind="working_method",
            scope_key="desktop:desktop.list_windows",
            title_tr="Ekranda tıklama için hızlı yöntem",
            lesson_tr=(
                "Masaüstü ve pencere görevinde ekran görüntüsü alma, ekran bölgesini yakınlaştırıp okuma "
                "ve tıklama sonucunu doğrula."
            ),
            status="active",
            alpha_delta=5.0,
            now_ts=time.time() - 5,
        )
        r_kde = self.store.upsert_lesson(
            kind="working_method",
            scope_key="kde:reversible_customization_workflow",
            title_tr="KDE Plasma geri alınabilir özelleştirme yöntemi",
            lesson_tr="KDE Plasma görünüm değişikliğinden önce mevcut durumu oku, doğrula ve geri alma yolunu koru.",
            status="active",
            alpha_delta=10.0,
            now_ts=time.time(),
        )

        btrfs_q = (
            "Linux'ta Btrfs anlık görüntüleri (Snapper) ve geri alma mimarisini resmî kaynaklardan araştır; "
            "bulguları ab_v4_sonra/rapor.md ve ab_v4_sonra/rapor.html dosyalarına düzenli Türkçe olarak yaz, "
            "ardından yazdığın dosyaları okuyup doğrula."
        )
        adv = self.bridge.build_per_turn_advisory_context(provider="codex", user_query=btrfs_q)
        self.assertTrue(adv["injected"])
        self.assertIn("Daha kısa yol:", adv["turn_context_block"])
        self.assertIn(r_research["id"], adv["lesson_ids"])
        self.assertNotIn(r_expense["id"], adv["lesson_ids"])
        self.assertNotIn(r_desktop["id"], adv["lesson_ids"])
        self.assertNotIn(r_kde["id"], adv["lesson_ids"])
        self.assertLessEqual(len(adv["lesson_ids"]), 4)
        self.assertLessEqual(len(adv["skill_slugs"]), 2)
        self.assertEqual(adv["skill_slugs"], [])

    def test_wrap_advisory_context_with_meta_excludes_budget_evicted_items(self):
        guard = LearningSecurityGuard()
        lessons = [
            {
                "id": f"les-long-{i}",
                "kind": "working_method",
                "title_tr": f"Uzun çalışma yöntemi {i}",
                "lesson_tr": ("Bu doğrulanmış yöntem birden çok adımı güvenli biçimde uygular ve sonucu denetler. " * 4),
                "alternative_tr": "web.read_pages",
            }
            for i in range(6)
        ]
        skills = [
            {
                "slug": f"sk_{i}",
                "title_tr": f"Beceri {i}",
                "description_tr": "Açıklama metni ve doğrulama adımları burada yer alır.",
                "min_mode": "advice",
                "allowed_capabilities": ["web.read_pages"],
            }
            for i in range(3)
        ]
        block, kept_lids, kept_slugs = guard.wrap_advisory_context_with_meta(lessons, skills, max_chars=750)
        self.assertTrue(block)
        self.assertLess(len(kept_lids), len(lessons))
        self.assertEqual(kept_slugs, [])
        for lid in kept_lids:
            idx = lid.rsplit("-", 1)[-1]
            self.assertIn(f"Uzun çalışma yöntemi {idx}", block)


class VoiceQualityTests(unittest.TestCase):
    def test_wake_monitor_does_not_refeed_preroll_on_consecutive_noise_frames(self):
        calls: list[bytes] = []

        class _CountingSilero:
            available = True

            def _ensure_loaded(self):
                return True

            def reset(self):
                pass

            def feed_pcm(self, pcm):
                calls.append(pcm)
                return [(0.05, 0.005)]  # below speech threshold, above noise floor

        mon = WakeWordMonitor(sensitivity=0.50)
        mon._silero = _CountingSilero()
        mon.configure(enabled=True, sensitivity=0.50)

        # Feed 2 silent preroll frames, then 10 consecutive above-floor non-speech noise frames
        quiet = b"\x00\x00" * 512
        noise = b"\x00\x04" * 512
        mon._feed_frame(quiet, 1.0)
        mon._feed_frame(quiet, 1.032)
        for i in range(10):
            mon._feed_frame(noise, 1.064 + i * 0.032)

        # Should warm ONCE (2 preroll frames) + 10 noise frames = 12 total (NOT 30!)
        self.assertEqual(len(calls), 12)

    def test_confirm_unbiased_wake_rejects_single_word_noise_and_accepts_filler_fused(self):
        self.assertFalse(confirm_unbiased_wake("yarar"))
        self.assertFalse(confirm_unbiased_wake("yağar"))
        self.assertFalse(confirm_unbiased_wake("yara"))
        self.assertTrue(confirm_unbiased_wake("Hey Yaveruyan"))
        self.assertTrue(confirm_unbiased_wake("Yavruya."))
        self.assertTrue(confirm_unbiased_wake("Yaver uyan"))

    def test_post_wake_handoff_keeps_standby_input_alive_through_chime(self):
        dev = AudioDevices()
        dev._wake_standby = True
        stopped = []
        dev.stop_wake_standby = lambda: stopped.append("stopped")
        dev.configure_wake_word(False, 0.50, "", keep_input=True)
        self.assertEqual(stopped, [])
        self.assertTrue(dev._wake_standby)

        dev.configure_wake_word(False, 0.50, "", keep_input=False)
        self.assertEqual(stopped, ["stopped"])

    def test_wake_activation_calls_play_with_keep_input_true_for_handoff(self):
        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(td)
            prefs.set(sttModel="fixture-stt", ttsModel="fixture-tts", wakeWordEnabled=True, wakeWordChime=True)

            class _FakeAudio:
                supports_full_duplex = True

                def __init__(self):
                    self.calls = []
                    from PySide6.QtCore import Signal, QObject

                def start_input(self, *a, **kw): pass
                def stop_input(self, *a, **kw): pass
                def finish_input(self, *a, **kw): pass
                def stop_output(self, *a, **kw): pass
                def refresh(self, *a, **kw): pass
                def configure_wake_word(self, enabled, sens=0.5, mdir="", *, keep_input=False):
                    self.calls.append(("configure_wake_word", enabled, keep_input))
                def stop_wake_standby(self):
                    self.calls.append(("stop_wake_standby",))
                def play(self, pcm, rate, dev_id, vol, *, keep_input=False, epoch=0):
                    self.calls.append(("play", keep_input))

            fake_audio = _FakeAudio()
            voice = VoiceConversation(prefs, audio=None)
            self.addCleanup(voice.close)
            voice.audio = fake_audio
            voice._wake_listening = True
            with patch.object(voice, "_begin_capture"):
                voice._on_wake_word_detected(0.9, "silero_burst_local+local_phrase", 120.0, inline_command="")
            self.assertIn(("configure_wake_word", False, True), fake_audio.calls)
            self.assertNotIn(("stop_wake_standby",), fake_audio.calls)
            self.assertIn(("play", True), fake_audio.calls)

    def test_passive_wake_burst_deferred_during_active_gaming(self):
        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(td)
            prefs.set(wakeWordEnabled=True)
            voice = VoiceConversation(prefs, audio=None)
            self.addCleanup(voice.close)
            voice._wake_listening = True
            submitted = []
            voice._wake_stt.submit = lambda *a, **kw: submitted.append(a) or True
            with patch("yaver_linux.workload_state.is_gaming_active", return_value=True):
                voice._on_wake_word_burst(b"\x00\x05" * 8000, 0.5, "silero_burst_local", 80.0)
            self.assertEqual(submitted, [])

    def test_output_connection_status_never_spawns_pactl_synchronously(self):
        with tempfile.TemporaryDirectory() as td:
            prefs = Preferences(td)
            voice = VoiceConversation(prefs, audio=None)
            self.addCleanup(voice.close)
            voice._outputs = [{"id": "616263", "name": "Test Hoparlör"}]
            with patch("subprocess.run", side_effect=AssertionError("sync subprocess forbidden in QML property")):
                status = voice.outputConnectionStatus
            self.assertIn("Test Hoparlör", status)

    def test_speech_summary_preserves_turkish_ordinals_and_spoken_text_preserves_vram(self):
        numbered = (
            "1. İlk olarak sistem günlüklerini denetledim. "
            "2. İkinci adımda disk sağlığını doğruladım. "
            "3. Üçüncü adımda her şeyin normal olduğunu gördüm."
        )
        summary = speech_summary(numbered, detailed=False)
        self.assertFalse(summary.rstrip().endswith("2."))
        self.assertIn("disk sağlığını doğruladım.", summary)

        cleaned = spoken_text("PROGRAM ve VRAM sağlıklı, RAM kullanımı düşük ve ab_v4_sonra/rapor.md dosyası web.read_pages ile hazır.")
        self.assertIn("PROGRAM", cleaned)
        self.assertNotIn("Vbellek", cleaned)
        self.assertIn("Vi Rem", cleaned)
        self.assertIn("bellek kullanımı", cleaned)
        self.assertNotIn("web.read_pages", cleaned)
        self.assertNotIn("ab_v4_sonra/rapor.md", cleaned)

    def test_streaming_segmenter_drops_meta_lines_and_skips_boilerplate_after_prose(self):
        seg = StreamingSpeechSegmenter()
        chunks = seg.feed(
            "Veri zamanı: 2026-12-20T18:00:00Z\n"
            "Btrfs anlık görüntüleri sistemini güvenle geri almanı sağlar.\n\n"
            "```bash\nsudo snapper list\n```\n"
        )
        chunks.extend(seg.finish())
        joined = " ".join(chunks)
        self.assertNotIn("Veri zamanı", joined)
        self.assertIn("Btrfs anlık görüntüleri", joined)
        self.assertNotIn("Kod örneğini ekranda paylaştım", joined)
        self.assertIn("ekrana bırak", VOICE_INSTRUCTIONS)


if __name__ == "__main__":
    unittest.main()
