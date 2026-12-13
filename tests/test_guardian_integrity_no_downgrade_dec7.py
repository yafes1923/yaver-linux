"""Claude audit (Dec 7): `guardian_self_tampered` "HMAC koruması kaldırılmış veya düşürülmüş" was Guardian's own doing.

`record_self_integrity` rewrote a KWallet-signed integrity.json as unsigned whenever the key was momentarily
unreachable (KWallet still locked at login, D-Bus timeout, or an older-version writer). The next check with the key
then reported a downgrade. Guardian must never downgrade its own manifest; an external downgrade stays an alert.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.guardian_feeds import GuardianFeedManager

KEY = bytes(range(32))


class IntegrityNoDowngradeTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.available = True
        self.fm = GuardianFeedManager(self.root, integrity_key_provider=lambda _c: KEY if self.available else None)
        self.fm.current_dir.mkdir(parents=True, exist_ok=True)
        (self.fm.current_dir / "rules.json").write_text("{}")
        self.fm.record_self_integrity()

    def tearDown(self):
        self.td.cleanup()

    def _doc(self):
        return json.loads(self.fm._integrity_manifest_path().read_text())

    def test_unreachable_key_does_not_rewrite_signed_manifest_unsigned(self):
        self.available = False
        rec = self.fm.record_self_integrity()
        self.assertEqual(self._doc()["mac_scheme"], "hmac-sha256-keyring")
        self.assertFalse(rec["hmac_protected"])
        self.assertTrue(rec.get("deferred"))
        self.available = True
        self.assertTrue(self.fm.check_self_integrity()["ok"])

    def test_external_downgrade_is_still_detected(self):
        mp = self.fm._integrity_manifest_path()
        doc = self._doc()
        doc["mac_scheme"] = "sha256-local-unauthenticated"
        doc["mac_hmac_sha256"] = ""
        mp.write_text(json.dumps(doc))
        mp.chmod(0o600)
        res = self.fm.check_self_integrity()
        self.assertFalse(res["ok"])
        self.assertTrue(any("düşürülmüş" in t["reason"] for t in res["tampered"]))


if __name__ == "__main__":
    unittest.main()


class IntegrityOwnWritesTests(IntegrityNoDowngradeTests):
    def test_offline_update_keeps_manifest_in_step(self):
        self.fm.update_feeds(force=True, allow_network=False)
        self.assertTrue(self.fm.check_self_integrity()["ok"], self.fm.check_self_integrity())

    def test_locked_keyring_is_unverified_not_tampered_and_update_waits(self):
        self.available = False
        res = self.fm.check_self_integrity()
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("unverified"))
        self.assertEqual(res["tampered"], [])
        before = self.fm.state_file.read_bytes()
        up = self.fm.update_feeds(force=True, allow_network=False)
        self.assertEqual(up.get("reason"), "integrity_key_unavailable")
        self.assertEqual(self.fm.state_file.read_bytes(), before)


class SelfTamperReevaluationTests(unittest.TestCase):
    def _svc(self, td, key_ok=True):
        from yaver_linux.agent.guardian import GuardianService
        g = GuardianService(Path(td), on_alert=lambda f, c: None, dnd_getter=lambda: False)
        g.feed_manager._integrity_key_provider = lambda _c: KEY if key_ok else None
        g.feed_manager.current_dir.mkdir(parents=True, exist_ok=True)
        (g.feed_manager.current_dir / "rules.json").write_text("{}")
        g.feed_manager.record_self_integrity(config_snapshot=g._security_config_snapshot())
        return g

    def _ingest(self, g, reason):
        g.ingest_realtime_finding({"id": "t1", "rule_id": "guardian_self_tampered", "domain": "security",
                                   "severity": "critical", "title_tr": "x",
                                   "evidence": {"tampered_files": [{"path": "integrity.json", "reason": reason}]}})

    def test_old_downgrade_alarm_closes_when_signature_verifies_now(self):
        with tempfile.TemporaryDirectory() as td:
            g = self._svc(td)
            self._ingest(g, "Bütünlük kaydının HMAC-SHA256 koruması kaldırılmış veya düşürülmüş")
            g.reevaluate_active_issues({})
            self.assertFalse([i for i in g.list_issues("active") if i["rule_id"] == "guardian_self_tampered"])

    def test_file_hash_tamper_alarm_stays(self):
        with tempfile.TemporaryDirectory() as td:
            g = self._svc(td)
            self._ingest(g, "Guardian koruma dosyası dışarıdan değiştirilmiş")
            g.reevaluate_active_issues({})
            self.assertTrue([i for i in g.list_issues("active") if i["rule_id"] == "guardian_self_tampered"])
