"""One lasting error is one row with a count and both times; different errors never share a row (2026-12-25: 475 of 500
rows were the same update error, and the real ones had been pushed out)."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

from yaver_linux import storage
from yaver_linux.event_presenter import summarize_events, technical_events
from yaver_linux.storage import EventStore

START = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
SAME = ("bileşen_güncelleme_teknik", "FileNotFoundError: '/usr/bin/pacman-conf'")


class RepeatedEvents(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.dir = Path(self._dir.name)
        self.now = START
        clock = mock.patch.object(storage, "datetime", mock.Mock(now=lambda tz=None: self.now))
        clock.start()
        self.addCleanup(clock.stop)
        self.store = EventStore(self.dir)
        self.addCleanup(self.store.close)

    def add(self, kind, detail, after=0):
        self.now += timedelta(seconds=after)
        self.store.add(kind, detail)

    def test_a_lasting_error_is_one_row_with_count_first_and_last_time(self):
        for _ in range(300):
            self.add(*SAME, after=30)
        rows = self.store.recent()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["count"], rows[0]["first_time"], rows[0]["time"]),
                         (300, "2026-12-25T09:00:30+00:00", "2026-12-25T11:30:00+00:00"))

    def test_two_errors_taking_turns_stay_two_rows(self):
        for _ in range(50):
            self.add(*SAME, after=30)
            self.add("bileşen_güncelleme", "İşlem tamamlanamadı")
        self.assertEqual([(r["kind"], r["count"]) for r in self.store.recent()],
                         [("bileşen_güncelleme", 50), ("bileşen_güncelleme_teknik", 50)])

    def test_different_errors_are_never_joined(self):
        for kind, detail in (("hata", "Disk dolu: 91"), ("hata", "Disk dolu: 92"), ("uyarı", "Disk dolu: 91"), ("hata", "disk dolu: 91")):
            self.add(kind, detail, after=1)
        self.assertEqual([r["count"] for r in self.store.recent()], [1] * 4)

    def test_real_errors_survive_a_flood(self):
        self.add("hata", "Gerçek hata")
        for _ in range(2000):
            self.add(*SAME, after=30)
        self.assertIn("Gerçek hata", [r["detail"] for r in self.store.recent()])

    def test_an_error_that_comes_back_moves_to_the_top_and_is_not_pruned(self):
        self.add(*SAME)
        for i in range(499):
            self.add("hata", f"hata {i}", after=1)
        self.add(*SAME, after=1)
        self.assertEqual((self.store.recent()[0]["kind"], self.store.recent()[0]["count"]), (SAME[0], 2))
        self.add("hata", "bir tane daha", after=1)
        self.assertEqual(self.store.recent()[1]["count"], 2)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 500)

    def test_after_a_quiet_day_it_is_a_new_row(self):
        self.add(*SAME)
        self.add(*SAME, after=24 * 3600 + 1)
        self.assertEqual([r["count"] for r in self.store.recent()], [1, 1])

    def test_a_clock_set_back_does_not_join_with_the_future(self):
        self.add(*SAME)
        self.add(*SAME, after=-3600)
        self.assertEqual([r["count"] for r in self.store.recent()], [1, 1])

    def test_what_the_owner_did_keeps_one_row_each(self):
        for kind in ("güvenlik", "sesli_onay_red", "ayar", "sohbet"):
            self.add(kind, "aynı metin", after=1)
            self.add(kind, "aynı metin", after=1)
        self.assertEqual([r["count"] for r in self.store.recent()], [1] * 8)

    def test_old_file_keeps_its_rows_and_an_older_yaver_can_still_write(self):
        old = self.dir / "eski"
        old.mkdir()
        db = sqlite3.connect(old / "events.sqlite3")
        db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, time TEXT, kind TEXT, detail TEXT)")
        db.executemany("INSERT INTO events(time,kind,detail) VALUES(?,?,?)", [("2026-12-25T08:59:00+00:00", *SAME)] * 3)
        db.commit()
        store = EventStore(old)
        self.addCleanup(store.close)
        self.assertEqual([r["count"] for r in store.recent()], [1, 1, 1])  # nothing old is joined or removed
        store.add(*SAME)
        self.assertEqual([(r["count"], r["first_time"][:16]) for r in store.recent()],
                         [(2, "2026-12-25T08:59"), (1, "2026-12-25T08:59"), (1, "2026-12-25T08:59")])
        db.execute("INSERT INTO events(time,kind,detail) VALUES('2026-12-25T10:00:00+00:00','hata','eski sürüm yazdı')")
        db.commit()
        db.close()
        self.assertEqual(store.recent()[0]["first_time"], "2026-12-25T10:00:00+00:00")

    def test_the_log_page_shows_count_and_first_time(self):
        for _ in range(3):
            self.add("hata", "Bağlantı koptu", after=60)
        row = technical_events(self.store.recent(), tz_name="UTC")[0]
        self.assertEqual(row["count"], 3)
        self.assertIn("09:01", row["firstTime"])
        self.assertIn("09:03", row["fullTime"])
        self.assertEqual(summarize_events(self.store.recent(), tz_name="UTC")[0]["summary"], "Bağlantı koptu (×3)")


if __name__ == "__main__":
    unittest.main()
