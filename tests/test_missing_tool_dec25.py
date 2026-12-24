"""A program that is not installed opens another way instead of ending the task; the owner's limits stay where they are."""
import re
from pathlib import Path
import unittest

from yaver_linux.agent import strategy_monitor as M
from yaver_linux.agent.continuation import CompletionLedger
from yaver_linux.agent.missing_tool import left_missing, missing_program
from yaver_linux.agent.runtime import RuntimeToolRecord

MISSING = {
    "png → kra için gerekli araç kurulu değil: krita. Yaver onaysız kurulum yapmaz.": "krita",
    "smartctl bu sistemde kurulu değil.": "smartctl",
    "Tesseract kurulu değil.": "Tesseract",
    "Polkit yetkilendirme aracı (pkexec) kurulu değil.": "pkexec",
    "[Errno 2] No such file or directory: 'ffmpeg'": "ffmpeg",
    "FileNotFoundError: [Errno 2] Böyle bir dosya ya da dizin yok: '/usr/bin/pacman-conf'": "pacman-conf",
    "ModuleNotFoundError: No module named 'PIL'": "PIL",
    "bash: btop: command not found": "btop",
    "`/usr/bin/paccache` bulunamadı (`pacman-contrib` kurulu değil).": "pacman-contrib",
    "Bu adla kurulu uygulama bulamadım. Uygulamanın tam adını belirt.": "istenen uygulama",
}
NOT_MISSING = (
    "Hedef bulunamadı: rapor.txt", "[Errno 2] No such file or directory: 'rapor.txt'", "Dosya bulunamadı", "Zaman aşımı",
    "[Errno 2] Böyle bir dosya ya da dizin yok: '~/Belgeler/liste'", "Kullanıcı reddetti", "Öğe bulunamadı", "",
)


def record(cap, ok=False, summary="", **more):
    return RuntimeToolRecord(call_id="c", tool_name=cap, namespace="", capability=cap, ok=ok, summary_tr=summary, **more)


class Recognise(unittest.TestCase):
    def test_the_real_wordings(self):
        for text, name in MISSING.items():
            self.assertEqual(missing_program(text), name, text)

    def test_a_missing_file_or_target_is_not_a_missing_program(self):
        for text in NOT_MISSING:
            self.assertEqual(missing_program(text), "", text)


class Monitor(unittest.TestCase):
    FAIL = {"ok": False, "error": "gerekli araç kurulu değil: krita."}

    def test_the_first_failure_already_shows_the_way_and_only_once(self):
        monitor = M.TurnStrategyMonitor()
        first = monitor.observe("convert.files", dict(self.FAIL), arguments_digest="a")
        self.assertIn("Eksik araç: krita", first)
        self.assertIn("packages.discover_sources", first)
        self.assertNotIn("Eksik araç", monitor.observe("convert.files", dict(self.FAIL), arguments_digest="b"))
        monitor.reset()
        self.assertIn("Eksik araç", monitor.observe("convert.files", dict(self.FAIL), arguments_digest="a"))

    def test_a_refusal_gets_no_such_advice(self):
        note = M.TurnStrategyMonitor().observe("packages.prepare_install", {"ok": False, "denied": True, "error": "krita kurulu değil; kurulum reddedildi"})
        self.assertNotIn("Eksik araç", note)

    def test_every_suggested_tool_exists(self):
        source = "\n".join(p.read_text(encoding="utf-8") for p in (Path(M.__file__).parents[1]).rglob("*.py"))
        known = set(re.findall(r'name="([a-z_]+\.[a-z_]+)"', source))
        for triggers, alternatives, note in M._WAYS:
            named = set(triggers.split()) | set(alternatives.split()) | set(re.findall(r"`([a-z_]+\.[a-z_]+)`", note))
            self.assertEqual(named - known, set())


class TurnEnd(unittest.TestCase):
    MISS = "gerekli araç kurulu değil: krita."

    def ends(self, records, answer="Krita kurulu olmadığı için dışa aktaramadım.", prompt="cizim.kra dosyasını PNG yap"):
        return CompletionLedger(user_prompt=prompt).evaluate(answer, records)

    def test_giving_up_at_the_first_missing_program_goes_on(self):
        decision = self.ends([record("convert.files", summary=self.MISS)])
        self.assertTrue(decision.should_continue)
        self.assertIn("krita", " ".join(decision.detected_issues))

    def test_it_is_over_once_a_way_was_taken(self):
        for after in (record("packages.discover_sources", ok=True), record("packages.prepare_install", denied=True, summary="Kullanıcı reddetti"),
                      record("archive.extract", ok=True, verified=True), record("convert.files", ok=True)):
            self.assertEqual(left_missing([record("convert.files", summary=self.MISS), after]), "", after.capability)

    def test_answering_again_without_trying_anything_stops(self):
        ledger = CompletionLedger(user_prompt="cizim.kra dosyasını PNG yap")
        records = [record("convert.files", summary=self.MISS)]
        self.assertTrue(ledger.evaluate("Yapamadım.", records).should_continue)
        ledger.rounds += 1
        self.assertFalse(ledger.evaluate("Yapamadım.", records).should_continue)

    def test_limits_still_end_the_turn(self):
        miss = record("convert.files", summary=self.MISS)
        waiting = record("packages.prepare_install", data={"requires_approval": True})
        self.assertFalse(self.ends([miss, waiting]).should_continue)
        self.assertFalse(self.ends([miss], answer="Devam için parola girişi gerekiyor: yetkilendirme penceresi açık.").should_continue)
        self.assertEqual(left_missing([record("convert.files", denied=True, summary=self.MISS)]), "")
        refused = record("admin.manage_service", denied=True, summary="Kullanıcı servise dokunulmasını yasakladı")
        self.assertFalse(self.ends([refused], answer="Servise dokunmadım.").should_continue)


if __name__ == "__main__":
    unittest.main()
