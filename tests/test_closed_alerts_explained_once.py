"""Closed and acknowledged alerts are explained once per record; active alerts are judged anew every time."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yaver_linux.agent import guardian_alerts
from yaver_linux.agent.guardian import GuardianService


class ClosedAlertsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.guardian = GuardianService(Path(folder.name), on_alert=lambda *_: None, dnd_getter=lambda: False)
        for key, status in (("a", "active"), ("b", "acknowledged"), ("c", "resolved")):
            self.write("INSERT INTO guardian_issues(key,rule_id,domain,severity,title_tr,status,first_seen,last_seen) "
                       "VALUES(?,'realtime_cookie_access','security','high','Deneme',?,'2026-01-01','2026-01-01')", key, status)

    def write(self, sql, *values):
        with self.guardian._connect() as conn:
            conn.execute(sql, values)

    def test_only_active_alerts_are_explained_again(self):
        first = self.guardian.list_issues("all")
        with patch.object(guardian_alerts, "enrich_issue_for_ui", side_effect=guardian_alerts.enrich_issue_for_ui) as explain:
            second = self.guardian.list_issues("all")
        self.assertEqual([c.args[0]["key"] for c in explain.call_args_list], ["a"])
        self.assertEqual(first, second)

    def test_a_changed_record_is_explained_anew(self):
        self.assertFalse(self.guardian.list_issues("resolved")[0]["false_positive"])
        self.write("UPDATE guardian_issues SET resolution_tr='Yanlış alarm: deneme' WHERE key='c'")
        self.assertTrue(self.guardian.list_issues("resolved")[0]["false_positive"])
        self.write("UPDATE guardian_issues SET status='active' WHERE key='c'")
        self.assertEqual({i["key"] for i in self.guardian.list_issues("active")}, {"a", "c"})
        self.assertEqual(self.guardian.list_issues("resolved"), [])

    def test_a_caller_cannot_change_what_the_next_one_reads(self):
        got = self.guardian.list_issues("acknowledged")[0]
        got["title_tr"] = "bozuk"
        got["evidence"]["x"] = 1
        again = self.guardian.list_issues("acknowledged")[0]
        self.assertEqual((again["title_tr"], again["evidence"]), ("Deneme", {}))

    def test_a_removed_test_file_still_closes_its_alert(self):
        self.write("INSERT INTO guardian_issues(key,rule_id,domain,severity,title_tr,evidence_json,status,first_seen,last_seen) "
                   "VALUES('e','malware_eicar_test','security','low','Sınama','{\"path\": \"/tmp/yaver-deneme-yok-eicar.com\"}','active','2026-01-01','2026-01-01')")
        self.assertEqual([x["key"] for x in self.guardian._close_removed_test_files()], ["e"])
        self.assertEqual(self.guardian._close_removed_test_files(), [])


if __name__ == "__main__":
    unittest.main()
