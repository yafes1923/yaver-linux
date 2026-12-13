"""Dec 6 real KDE popup check: one harmless probe in ~/.local/share/kwalletd produced TWO toasts within seconds
(inotify path tags the store "kwalletd" and rates the write critical; the fanotify path tags it "kwallet", high ->
"new" + "(kötüleşti)"), and the toast body was cut with "…" while still showing the probe's file name."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent.guardian import GuardianService, format_alert_tr
from yaver_linux.desktop_notifications import format_concise_notification


def _f(tag, exe, sev, meas="Hedef: x"):
    return {"id": "rt-1", "rule_id": "realtime_password_access", "domain": "security", "severity": sev,
            "title_tr": "Parola veya anahtar deposuna şüpheli erişim algılandı", "measurements_tr": meas,
            "evidence": {"tag": tag, "target_name": "p.txt", "accessors": [{"pid": 7, "exe": exe}]},
            "created_at": "2026-12-06T19:42:00+00:00"}


class OneAccessOneToastTests(unittest.TestCase):
    def test_same_program_seen_by_both_observers_alerts_once(self):
        alerts = []
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}):
            g = GuardianService(Path(td), on_alert=lambda f, c: alerts.append(f.get("alert_kind")))
            g.ingest_realtime_finding(_f("kwallet", "/usr/bin/python3.14", "high"))
            g.ingest_realtime_finding(_f("kwalletd", "/usr/bin/python3.14", "critical"))
            self.assertEqual(alerts, ["new"])
            # a different program is still a new alert
            g.ingest_realtime_finding(_f("kwallet", "/home/u/.cache/evil", "high"))
            self.assertEqual(alerts, ["new", "new_actor"])
            # a new program whose first report is the critical (write) one is a NEW accessor, not "kötüleşti"
            g.ingest_realtime_finding(_f("kwalletd", "/usr/bin/perl", "critical"))
            self.assertEqual(alerts, ["new", "new_actor", "new_actor"])

    def test_real_access_texts_fit_without_cut_or_technical_detail(self):
        for meas in (
            "Hedef: KDE KWallet parola deposu (jarvis-bildirim-sinamasi-4.txt) · Olay: değişiklik · Süreç: dosyayı "
            "açık tutan python3 (PID 84757, /usr/bin/python3.14)",
            "Hedef: jarvis-bildirim-sinamasi-4.txt · Açan: python3 (PID 84757, /usr/bin/python3.14) · "
            "Değerlendirme: Paketli bir program (python) ama bu deponun kendi uygulaması değil",
        ):
            t, b = format_alert_tr({"rule_id": "realtime_password_access", "alert_kind": "new",
                                    "title_tr": "Parola veya anahtar deposuna şüpheli erişim algılandı",
                                    "measurements_tr": meas})
            t, b = format_concise_notification(t, b, category="jarvis.security")
            for token in ("…", "PID", ".txt", "/usr/", "python3.14"):
                self.assertNotIn(token, b, b)
            self.assertLessEqual(len(b.splitlines()), 2)
            self.assertIn("şüpheli erişim", b)


if __name__ == "__main__":
    unittest.main()
