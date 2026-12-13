"""İşlem Geçmişi (2026-12-05): an agent turn's stored "result" repeats the request, so the
card showed the request twice. The display layer derives a real result from the recorded
metadata without rewriting stored rows; statuses keep partial/rejected/cancelled apart."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from yaver_linux.actions.controller import format_task_entry


def turn(state="Tamamlandı", **meta):
    req = meta.pop("req", "Hesap makinesini aç fareyle 157 çarpı 23 işlemini yap.")
    row = {"id": "t1", "action": "agent.turn", "title": req, "description": req, "state": state,
           "result": req, "time": "2026-12-05T16:12:00+00:00", "duration_ms": 18531,
           "actions": [{"capability": "desktop.launch_app", "ok": True, "verified": True},
                       {"capability": "desktop.click", "ok": True, "verified": False}],
           "action_count": 2, "verified_outcomes": ["K Hesap açıldı ve Wayland penceresi doğrulandı (PID 1, 420 ms)."],
           "artifacts": [], "provider": "codex"}
    row.update(meta)
    return format_task_entry(row, tz_name="Europe/Istanbul")


class OperationHistoryTests(unittest.TestCase):
    def test_result_is_not_the_request_again(self):
        row = turn()
        self.assertEqual(row["displayTitle"], "Hesap makinesini aç fareyle 157 çarpı 23 işlemini yap.")
        self.assertNotEqual(row["displayNote"], row["displayTitle"])
        self.assertEqual(row["displayNote"], "Son doğrulanan adım: K Hesap açıldı ve Wayland penceresi doğrulandı (PID 1, 420 ms).")
        self.assertEqual(row["displayDuration"], "18,5 saniye")
        self.assertEqual(row["displayClock"], "19:12")
        self.assertEqual(row["displayTypeKey"], "chat")

    def test_files_are_the_result_when_produced(self):
        row = turn(artifacts=["/home/u/Masaüstü/rapor.pdf", "/home/u/Masaüstü/rapor.html"])
        self.assertEqual(row["displayNote"], "2 dosya: rapor.pdf, rapor.html")

    def test_statuses_are_kept_apart(self):
        self.assertEqual(turn("Kısmen tamamlandı")["displayStatusKind"], "partial")
        self.assertEqual(turn("Reddedildi")["displayStatusKind"], "rejected")
        self.assertEqual(turn("İptal edildi")["displayStatusKind"], "cancelled")
        self.assertEqual(turn("Başarısız", error="Ağ hatası")["displayStatusKind"], "error")
        self.assertEqual(turn("Onay bekliyor")["displayStatusKind"], "pending")

    def test_failure_shows_the_recorded_reason(self):
        row = turn("Başarısız", error="Neden: **Bağlantı** zaman aşımına uğradı")
        self.assertEqual(row["displayNote"], "Neden: Bağlantı zaman aşımına uğradı")

    def test_no_markdown_markers_in_the_note(self):
        row = turn(result="### Sonuç\n**3 dosya** bulundu `~/İndirilenler` içinde.")
        self.assertNotIn("**", row["displayNote"])
        self.assertNotIn("#", row["displayNote"])
        self.assertNotIn("`", row["displayNote"])

    def test_date_groups(self):
        now = datetime.now(timezone.utc)
        self.assertEqual(turn(time=now.isoformat())["dateLabel"], "Bugün")
        self.assertEqual(turn(time=(now - timedelta(days=1)).isoformat())["dateLabel"], "Dün")
        self.assertEqual(turn(time="2026-11-21T10:00:00+00:00")["dateLabel"], "21 Kasım 2026")

    def test_technical_details_list_the_steps(self):
        row = turn()
        self.assertIn("desktop.launch_app", row["technicalText"])
        self.assertIn("doğrulanmadı", row["technicalText"])


if __name__ == "__main__":
    unittest.main()


class OperationHistoryDepthTests(unittest.TestCase):
    """The page's "Tüm zamanlar" filter must reach past the newest 100 rows (real profile: 291 rows)."""

    def test_store_returns_more_than_one_hundred_rows_when_asked(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from yaver_linux.actions.store import TaskStore
        with tempfile.TemporaryDirectory() as td:
            store = TaskStore(Path(td) / "tasks.sqlite3")
            try:
                for i in range(130):
                    plan = SimpleNamespace(id=f"t{i}", public=lambda i=i: {
                        "id": f"t{i}", "title": f"İş {i}", "action": "files.list", "mode": "", "risk": "",
                        "command": "", "note": "", "permission": "", "files": "", "services": ""})
                    store.save(plan, "Tamamlandı", f"sonuç {i}")
                self.assertEqual(len(store.recent()), 100)
                self.assertEqual(len(store.recent(limit=500)), 130)
            finally:
                store.close()


class TechnicalTextTruncationTests(unittest.TestCase):
    """Verified outcomes are stored cut at 180 characters; the details must say so (…)
    instead of ending mid-word ("…ölçek 1.0×1.0, odaktak" in the real GUI)."""

    def test_outcome_cut_at_storage_limit_ends_with_ellipsis(self):
        long_line = ("Yetkili KDE ekran paylaşımından güncel kare alındı (1920×1080, ham 1920×1080, png, 337 KB, "
                     "mantıksal ekran 1920×1080, ölçek 1.0×1.0, odaktaki pencere doğrulandı ve kaydedildi; ayrıntılar ekte")[:180]
        row = turn(verified_outcomes=[long_line, "Kısa sonuç."])
        lines = row["technicalText"].splitlines()
        self.assertTrue(any(l.startswith("✓ Yetkili") and l.endswith("…") for l in lines))
        self.assertIn("✓ Kısa sonuç.", lines)

    def test_card_note_marks_a_cut_outcome(self):
        # Real GUI (960 px): the card note ended "…ölçek 1.0×1.0, odaktak" with no mark.
        long_line = ("Yetkili KDE ekran paylaşımından güncel kare alındı (1920×1080, ham 1920×1080, png, 190 KB, "
                     "mantıksal ekran 1920×1080, ölçek 1.0×1.0, odaktaki pencere doğrulandı ve kaydedildi; ayrıntılar ekte")[:180]
        note = turn(verified_outcomes=[long_line])["displayNote"]
        self.assertTrue(note.endswith("…"), note)
        short = turn(verified_outcomes=["Kısa sonuç."])["displayNote"]
        self.assertEqual(short, "Son doğrulanan adım: Kısa sonuç.")


class OutcomeCutMarkTests(unittest.TestCase):
    """Real GUI: "…ölçek 1.0×1.0, odaktak" — the monitor cut the summary at 140 characters
    and the store at 180, both without a mark. The cut points now leave "…", and rows written
    before that (exactly 140 or 180 characters, unmarked) are marked when shown."""

    LONG = ("Yetkili KDE ekran paylaşımından güncel kare alındı (1920×1080, ham 1920×1080, png, 190 KB, "
            "mantıksal ekran 1920×1080, ölçek 1.0×1.0, odaktaki pencere doğrulandı ve kaydedildi; ayrıntılar "
            "ekte ve ek bilgiler burada devam ediyor, uzun bir özet satırı olarak sürüyor")

    def test_monitor_marks_its_cut(self):
        from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
        mon = TurnStrategyMonitor()
        mon.observe("desktop.capture_screen", {"verified": True, "summary": self.LONG})
        mon.observe("desktop.get_app_state", {"verified": True, "summary": "Uygulama durumu okundu."})
        self.assertEqual(len(mon.verified_outcomes[0]), 140)
        self.assertTrue(mon.verified_outcomes[0].endswith("…"))
        self.assertEqual(mon.verified_outcomes[1], "Uygulama durumu okundu.")

    def test_legacy_unmarked_140_character_row_is_marked_in_the_card(self):
        note = turn(verified_outcomes=[self.LONG[:140]])["displayNote"]
        self.assertTrue(note.endswith("…"), note)
        tech = turn(verified_outcomes=[self.LONG[:140]])["technicalText"]
        self.assertTrue(any(l.startswith("✓ Yetkili") and l.endswith("…") for l in tech.splitlines()))

    def test_already_marked_row_gets_a_single_mark(self):
        note = turn(verified_outcomes=[self.LONG[:139] + "…"])["displayNote"]
        self.assertTrue(note.endswith("…") and not note.endswith("……"), note)
