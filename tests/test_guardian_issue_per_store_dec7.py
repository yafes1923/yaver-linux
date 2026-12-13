"""Dec 7 real use: a harmless keyring probe overwrote the earlier /etc/shadow alert because every access alert shared
one issue row (key = rule id). Each protected store now has its own issue, and the desktop notification opens the
issue it was raised for."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent.guardian import GuardianService


def _finding(tag: str, exe: str, name: str) -> dict:
    return {"id": "rt-1", "rule_id": "realtime_password_access", "domain": "security", "severity": "high",
            "title_tr": "Parola veya anahtar deposunu beklenmeyen bir program açtı",
            "measurements_tr": f"Hedef: {name}", "evidence": {"tag": tag, "target_name": name,
                                                             "accessors": [{"pid": 1, "exe": exe}]},
            "created_at": "2026-12-07T09:30:00+00:00"}


class IssuePerStoreTests(unittest.TestCase):
    def test_two_stores_keep_two_issues_and_each_toast_opens_its_own(self):
        sent = []
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
            g = GuardianService(Path(td), on_alert=lambda f, c: sent.append(dict(f)))
            g.ingest_realtime_finding(_finding("system", "", "shadow"))
            g.ingest_realtime_finding(_finding("keyrings", "", "probe.txt"))
            active = {i["key"]: i for i in g.list_issues("active")}
        self.assertEqual(set(active), {"realtime_password_access:system", "realtime_password_access:keyrings"})
        self.assertIn("shadow", active["realtime_password_access:system"]["measurements_tr"])
        self.assertTrue(all(i["rule_id"] == "realtime_password_access" for i in active.values()))
        self.assertEqual([f["_issue_key"] for f in sent],
                         ["realtime_password_access:system", "realtime_password_access:keyrings"])

    def test_inotify_kwalletd_and_fanotify_kwallet_share_one_issue(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
            g = GuardianService(Path(td), on_alert=lambda f, c: None)
            g.ingest_realtime_finding(_finding("kwalletd", "/usr/bin/x", "a"))
            g.ingest_realtime_finding(_finding("kwallet", "/usr/bin/x", "a"))
            self.assertEqual([i["key"] for i in g.list_issues("active")], ["realtime_password_access:kwallet"])

    def test_bridge_and_fallback_toasts_route_to_the_issue_key(self):
        import inspect
        from yaver_linux import automation_bridge
        from yaver_linux.agent import guardian
        for mod in (automation_bridge, guardian):
            self.assertIn('f.get("_issue_key")' if mod is guardian else 'finding.get("_issue_key")', inspect.getsource(mod))


if __name__ == "__main__":
    unittest.main()
