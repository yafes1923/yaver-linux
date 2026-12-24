"""2026-12-24: a proven finding is named for what it is; "açık" is only a flaw in an installed package."""
import unittest

from yaver_linux.agent.guardian_alerts import enrich_issue_for_ui, format_guardian_spoken_text


def shown(rule, domain="security", finding="confirmed", **more):
    issue = {"key": "k", "rule_id": rule, "domain": domain, "severity": "critical", "finding_class": finding, "status": "active",
             "title_tr": "Deneme", "evidence": {"path": "/tmp/deneme"}, **more}
    return enrich_issue_for_ui(issue), format_guardian_spoken_text(issue)


class ConfirmedFindingNamesTest(unittest.TestCase):
    def test_each_kind_has_its_own_name_everywhere(self):
        for rule, domain, name in (
            ("malware_clamav_match", "security", "Doğrulanmış tehdit"),
            ("guardian_self_tampered", "security", "Doğrulanmış tehdit"),
            ("arch_pkg_vulnerabilities", "security", "Doğrulanmış açık"),
            ("malware_eicar_test", "security", "Zararsız test dosyası"),
            ("cpu_temperature_high", "health", "Doğrulanmış sorun"),
        ):
            with self.subTest(rule=rule):
                card, spoken = shown(rule, domain)
                self.assertEqual(card["verification_label_tr"], name)
                self.assertNotIn("Kesin tehdit", str(card) + spoken)
                if domain == "security":
                    self.assertEqual(card["threat_badge_tr"], name)
                    self.assertTrue(spoken.startswith(name), spoken)
                    self.assertIn(f"Sınıflandırma: {name}", card["technical_details_tr"])

    def test_a_suspicion_is_never_called_confirmed(self):
        for rule in ("malware_yarax_match", "realtime_cookie_access", "persistence_changed"):
            card, spoken = shown(rule, finding="suspected")
            self.assertEqual(card["verification_label_tr"], "Olası eşleşme")
            self.assertNotIn("Doğrulanmış", card["threat_badge_tr"] + spoken)

    def test_only_a_real_threat_is_drawn_in_the_danger_state(self):
        self.assertEqual(shown("malware_eicar_test")[0]["verification_status"], "unaffected")
        self.assertEqual(shown("malware_clamav_match")[0]["verification_status"], "verified_affected")

    def test_a_password_typed_wrong_is_an_event_and_not_a_proven_threat(self):
        for rule in ("realtime_privilege_escalation", "realtime_sensitive_file_event"):
            issue = {"key": "a", "rule_id": rule, "domain": "security", "severity": "high", "finding_class": "confirmed", "evidence": {}, "status": "active"}
            shown = enrich_issue_for_ui(issue)
            self.assertNotEqual(shown["threat_badge_tr"], "Doğrulanmış tehdit")
            self.assertFalse(shown["critical_alert"])


if __name__ == "__main__":
    unittest.main()
