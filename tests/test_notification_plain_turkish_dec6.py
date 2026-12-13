"""Desktop notifications: short plain Turkish. PIDs, paths, unit files and hashes stay in the event detail;
a click opens that exact event (issue key travels as detail_id)."""
from __future__ import annotations

from pathlib import Path
import unittest

from yaver_linux.desktop_notifications import format_concise_notification

TECH = ("PID", "/home/", "/usr/", ".desktop", ".service", "kdewallet.kwl", "4fc2419f730ad75a")


class PlainNotificationTests(unittest.TestCase):
    def check(self, title, body, **kw):
        t, b = format_concise_notification(title, body, **kw)
        for token in TECH:
            self.assertNotIn(token, t + b, (t, b))
        self.assertLessEqual(len(b.splitlines()), 2)
        for line in b.splitlines():
            self.assertLessEqual(len(line), 96)
        self.assertNotIn("…", b)  # nothing cut mid-thought
        return t, b

    def test_access_alarm_hides_pid_and_paths(self):
        t, b = self.check("Güvenlik", "Parola veya anahtar deposunu beklenmeyen bir program açtı\nHedef: kdewallet.kwl · "
                          "Açan: python3 (PID 48211, /home/u/.cache/x/python3) · Değerlendirme: Program hiçbir sistem paketine ait değil",
                          category="jarvis.security")
        self.assertIn("Parola veya anahtar deposunu beklenmeyen bir program açtı", b)
        self.assertIn("Ayrıntılar için tıklayın", b)

    def test_persistence_lists_no_file_names(self):
        self.check("Güvenlik", "Yeni veya değişmiş başlangıç öğesi\nKullanıcı autostart: gnome-keyring-secrets.desktop, "
                   "gnome-keyring-pkcs11.desktop", category="jarvis.security")

    def test_plain_measurement_is_kept(self):
        t, b = self.check("Sistem sağlığı", "İşlemci sıcaklığı yüksek\nŞu an 92 °C, eşik 90 °C", category="jarvis.guardian")
        self.assertIn("Şu an 92 °C", b)

    def test_long_plain_title_line_is_not_cut(self):
        t, b = self.check("Görev", "Steam'deki ücretsiz oyunları araştırdım ve hafta sonu etkinliklerini isteğin üzerine sonuçlardan çıkardım; üç kalıcı ücretsiz oyun buldum.")

    def test_click_carries_the_issue_key(self):
        src = (Path(__file__).resolve().parents[1] / "src/yaver_linux/automation_bridge.py").read_text(encoding="utf-8")
        # Dec 7: the per-store issue key (`_issue_key`) comes first so the toast opens the event it was raised for.
        self.assertIn('detail_id=str(finding.get("_issue_key") or finding.get("key") or finding.get("issue_key")', src)
        qml = (Path(__file__).resolve().parents[1] / "src/yaver_linux/ui/HealthSecurityPage.qml").read_text(encoding="utf-8")
        self.assertIn("function openIssue(", qml)
        main = (Path(__file__).resolve().parents[1] / "src/yaver_linux/ui/Main.qml").read_text(encoding="utf-8")
        self.assertIn(".openIssue(detailId)", main)


if __name__ == "__main__":
    unittest.main()
