"""Follow-ups must know what happened in this chat even when Yaver, not the model, did it (2026-12-20, live:
"Hesap makinesini aç." was done locally, then "Şimdi kapat." was answered with "Neyi kapatmamı istiyorsun?")."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.controller import Controller


def msg(role, text, **extra):
    return {"role": role, "text": text, "time": "2026-12-20T09:00:00+00:00", "status": "", "source": "typed", **extra}


class FollowUpContext(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="takip_")
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.c = c = Controller(root / "rt", auto_connect=False, memory_directory=root / "mem")
        self.addCleanup(c.close)
        c._chat_provider = "codex"
        c.provider = c.codex_provider
        c._runtime = c._codex_runtime
        c._authenticated = True
        c.codex_provider.ready = c.codex_provider.authenticated = True
        c._models = [{"id": "m", "name": "M", "default": True, "inputModalities": ["text"]}]
        c._model = "m"
        self.sent = []
        self.warm = True

    def ask(self, text):
        c = self.c
        c._messages += [msg("user", text), msg("assistant", "", turn_id=f"t{len(c._messages)}")]
        c._assistant_index = len(c._messages) - 1
        c._turn_start_index = c._assistant_index - 1
        c._busy, c._turn_query = True, text
        with patch.object(c.codex_provider, "will_reuse_thread", side_effect=lambda **k: self.warm), \
                patch.object(c._runtime, "start_turn", side_effect=lambda r: self.sent.append(r) or True):
            c._deliver_model(text, [])
        c._messages[c._assistant_index]["text"] = "Modelin yanıtı"
        c._mark_told(c._chat_provider)
        return self.sent[-1].user_text

    def test_a_local_turn_reaches_the_warm_chat_once(self):
        self.ask("selam")
        self.c._messages += [msg("user", "Hesap makinesini aç."), msg("assistant", "KCalc açıldı.")]
        out = self.ask("Şimdi kapat.")
        self.assertIn("KCalc açıldı.", out)
        self.assertIn("Hesap makinesini aç.", out)
        self.assertNotIn("Modelin yanıtı", out)
        self.assertNotIn("KCalc", self.ask("Teşekkürler."))

    def test_a_result_that_arrived_later_is_told(self):
        self.ask("selam")
        self.c._messages.append(msg("assistant", "Güncelleme tamamlandı: 14 paket."))
        self.assertIn("14 paket", self.ask("Neler vardı?"))

    def test_another_provider_gets_what_only_the_first_one_saw(self):
        self.ask("Gezi planını iki güne indir")
        self.c._told["acp"] = set()
        self.c._turn_start_index = self.c._assistant_index = None  # the turn is over
        self.assertIn("iki güne indir", self.c._untold_dialogue("acp"))
        self.assertEqual(self.c._untold_dialogue("codex"), "")

    def test_private_turns_and_secrets_stay_out(self):
        self.ask("selam")
        private = msg("assistant", "Panodaki özel metin")
        self.c._messages += [msg("user", "panoda ne var"), private, msg("assistant", "anahtar sk-proj-abcdefghijklmnopqrstuvwx123456")]
        self.c._keep_private([private])
        out = self.ask("tamam")
        self.assertNotIn("özel metin", out)
        self.assertNotIn("sk-proj-abcdefghijklmnop", out)


class SpokenLikeAPerson(unittest.TestCase):
    def test_time_words_are_not_app_names(self):
        from yaver_linux.actions.desktop import application_intent
        for text in ("Şimdi kapat.", "hemen kapat", "onu kapat", "tekrar aç", "Artık kapatır mısın"):
            self.assertIsNone(application_intent(text), text)
        self.assertEqual(application_intent("Şimdi hesap makinesini kapat"), application_intent("hesap makinesini kapat"))
        self.assertEqual(application_intent("Discord'u kapat")[0], "desktop.close")

    def test_chat_text_has_no_process_numbers(self):
        from yaver_linux.plain_turkish import conversational
        for raw, said in (
            ("KCalc açıldı ve Wayland penceresi doğrulandı (PID 1115186, 411 ms).", "KCalc açıldı."),
            ("KCalc penceresi güvenli biçimde kapatıldı ve kaybolduğu bağımsız doğrulandı (PID 12).", "KCalc kapatıldı."),
            ("Rapor hazır (3 sayfa).", "Rapor hazır (3 sayfa)."),
            ("PID 42 numaralı süreç CPU kullanıyor.", "PID 42 numaralı süreç CPU kullanıyor."),
            ("Komut:\n  kcalc (PID 3)\nbitti", "Komut:\n  kcalc\nbitti"),
        ):
            self.assertEqual(conversational(raw), said)


class ShortcutsKnowTheChat(unittest.TestCase):
    UPDATE = "Paket işlemi tamamlandı. Yükseltilen: firefox, mesa. Güncelleme öncesi kayıt alındı."

    def test_a_question_about_the_last_result_is_not_a_new_check(self):
        from yaver_linux.local_answers import continues_last_answer as follows
        for text in ("Neler var güncellemede?", "güncellemede önemli bir şey var mıydı"):
            self.assertTrue(follows(text, self.UPDATE), text)
        self.assertTrue(follows("Hangi önbellek en büyük?", "Yer açılabilir: paket önbelleği 10,5 GiB."))
        for text in ("Güncellemeleri tekrar kontrol et", "Sistemi güncelle", "Güncellemeyi başlatır mısın?", "Diskimde ne kadar yer var?"):
            self.assertFalse(follows(text, self.UPDATE), text)

    def test_shortcut_targets_are_apps(self):
        from yaver_linux.agent.local_fast_path import classify_desktop_fast_path as fast
        self.assertIsNone(fast("Şimdi kapat.", mode_is_root=True, desktop_control_active=False))
        self.assertEqual(fast("Hesap makinesini aç.", mode_is_root=True, desktop_control_active=False).kind, "app_launch")

    def test_local_checks_are_said_in_one_or_two_sentences(self):
        from yaver_linux.local_answers import chat_answer
        g = 2**30
        cases = {
            "disk.usage": ({"disks": [{"mountpoints": ["/"], "title": "Sistem", "free": 606*g, "total": 928*g, "percent": 34.6}]}, "606 GiB boş"),
            "system.check_updates": ({"ok": True, "pending_count": 3, "critical_pending": ["linux 1 -> 2", "mesa 1 -> 2"]}, "linux ve mesa"),
            "packages.inspect_cleanup": ({"ok": True, "pacman_cache_bytes": 10*g, "trash_bytes": 2*g, "orphan_count": 6}, "12 GiB"),
            "system.processes_inspect": ({"ok": True, "grouped_processes": [{"name": "Brave", "pss_mib": 983.9}]}, "Brave (984 MB)"),
            "system.storage_health": ({"ok": True, "drives": [{"model": "X", "smart_available": True, "critical_warning_clean": True, "wear_percentage_used": 1}]}, "sağlıklı"),
            "yaver.doctor": ({"ok": True, "checks": [{"title_tr": "Ses", "state": "failed", "detail_tr": "Mikrofon yok."}]}, "Mikrofon yok."),
            "admin.inspect_state": ({"ok": True, "power": {"active_profile": "performance"}}, "performans"),
        }
        for cap, (data, expected) in cases.items():
            said = chat_answer(cap, data)
            self.assertIn(expected, said, cap)
            self.assertLess(len(said), 260, cap)
            self.assertNotIn("\n", said)
        self.assertEqual(chat_answer("system.check_updates", {"ok": True, "pending_count": 0}), "Sistemin güncel, bekleyen paket yok.")
        self.assertEqual(chat_answer("system.check_updates", {"ok": False}), "")
        self.assertEqual(chat_answer("system.processes_inspect", cases["system.processes_inspect"][0], "en çok işlemci kullanan ne"), "")

    def test_a_drive_problem_is_not_called_healthy(self):
        from yaver_linux.local_answers import chat_answer
        bad = {"ok": True, "spoken_text": "SSD sağlığı: Uyarı.", "drives": [{"model": "X", "smart_available": True, "critical_warning_clean": False}]}
        self.assertEqual(chat_answer("system.storage_health", bad), "SSD sağlığı: Uyarı.")


class LastingAnswerLength(unittest.TestCase):
    def test_only_a_lasting_wish_about_answers_changes_the_setting(self):
        from yaver_linux.answer_policy import lasting_length as wish
        for text, expected in (("Bundan sonra bana hep kısa ve sade yanıt ver, teknik döküm yazma.", "short"),
                               ("Artık cevapların daha ayrıntılı olsun.", "detailed"), ("Her zaman dengeli yanıt ver", "balanced"),
                               ("Bundan sonra uzun yazma, kısa cevap ver", "short"),
                               ("Bu sefer kısa yanıt ver", ""), ("Kısa bir hikâye yaz", ""), ("Artık kısa rapor yaz", ""),
                               ("Neden hep kısa cevap veriyorsun?", ""), ("Bundan sonra kısa yanıt verme", "")):
            self.assertEqual(wish(text), expected, text)

    def test_the_wish_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as t:
            for first in (True, False):
                c = Controller(Path(t) / "rt", auto_connect=False, memory_directory=Path(t) / "mem")
                try:
                    if first:
                        c.sendMessage("Bundan sonra hep kısa yanıt ver.")
                    self.assertEqual((c.preferences.values["textResponseLength"], c.preferences.values["voiceResponseLength"]), ("short", "short"))
                finally:
                    c.close()


class SpokenNotices(unittest.TestCase):
    def test_a_long_notice_stops_at_a_sentence_end(self):
        from yaver_linux.audio.speech_policy import whole_sentences as cut
        self.assertEqual(cut("Yedek alındı.  Her şey yolunda."), "Yedek alındı. Her şey yolunda.")
        self.assertEqual(cut("Yedek alındı. " + "Uzun ayrıntı " * 40, 100), "Yedek alındı.")
        self.assertEqual(cut("Sürüm 6.8. 4 paket var. " + "x" * 90, 60), "Sürüm 6.8. 4 paket var.")
        lone = cut("kelime " * 60, 100)
        self.assertTrue(len(lone) <= 100 and lone.endswith("kelime."), lone)


class UpdatesAndMornings(unittest.TestCase):
    ROWS = [{"name": "openssl", "old": "3.3.1-1", "new": "3.4.0-1", "observed": "3.4.0-1"},
            {"name": "curl", "old": "8.1-1", "new": "8.2-1", "observed": "8.2-1"},
            {"name": "linux-cachyos", "old": "7.3.8-1", "new": "7.3.9-2", "observed": "7.3.9-2"}]
    ADVISORIES = [{"name": "AVG-1", "status": "fixed", "packages": ["openssl"], "affected": "3.3.1-1", "fixed": "3.4.0-1", "severity": "High", "issues": ["CVE-1"]},
                  {"name": "AVG-2", "status": "vulnerable", "packages": ["curl"], "affected": "8.2-1", "fixed": None, "severity": "Medium", "issues": ["CVE-2"]}]

    def test_closed_and_open_holes_come_from_advisories(self):
        from yaver_linux.agent.guardian import verify_update_closed_vulnerabilities as verify
        from yaver_linux.local_answers import package_answer
        with tempfile.TemporaryDirectory() as t:
            found = verify(Path(t) / "c.json", self.ROWS, allow_network=False, advisories=self.ADVISORIES)
            self.assertEqual((found["checked"], found["closed"], found["open"]), (True, ["openssl"], ["curl"]))
            unknown = verify(Path(t) / "yok.json", self.ROWS, allow_network=False)
        self.assertFalse(unknown["checked"])
        done = {"success": True, "changes": self.ROWS}
        said = package_answer("update", done, found)
        for part in ("3 paket", "Linux çekirdeği", "kapanan paketler: openssl", "hâlâ duruyor: curl", "yeniden başlat"):
            self.assertIn(part, said)
        self.assertNotRegex(said, r"snapshot|3\\.4|CVE")
        self.assertIn("doğrulayamadım", package_answer("update", done, unknown))
        self.assertNotIn("açı", package_answer("update", done))
        self.assertEqual(package_answer("update", {**done, "success": False}), "")

    def test_morning_is_one_short_message_without_contradiction(self):
        from datetime import datetime, timedelta, timezone
        from yaver_linux.agent.startup_briefing import StartupBriefingService
        now = datetime(2026, 12, 21, 8, 30, tzinfo=timezone(timedelta(hours=3)))
        empty = {"ok": True, "available": False}
        with tempfile.TemporaryDirectory() as t:
            r = StartupBriefingService(Path(t)).run_briefing({}, now_dt=now, force=True, allow_network=False, overrides={
                "weather": empty, "news": empty, "guardian_scan": {"ok": True, "findings": []}, "boot": {"ok": False},
                "boot_history": [], "updates": {"ok": False}, "tasks": [{"title": "Faturayı öde", "due_local": "17:00"}], "state": {}})
        self.assertTrue(r["chat_tr"].startswith("Günaydın."), r["chat_tr"])
        self.assertLess(len(r["chat_tr"]), 200)
        self.assertEqual(r["chat_tr"].count("doğrulayamadım"), 1)
        self.assertIn("Günaydın. Saat 17:00'de faturayı öde", r["chat_tr"])
        self.assertNotIn("%100", r["text_tr"] + str(r["card"]))


if __name__ == "__main__":
    unittest.main()
