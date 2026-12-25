"""A file type Yaver's own tools do not know leads to a program that does, not to the end of the task."""
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from yaver_linux.agent import format_programs as F
from yaver_linux.agent import strategy_monitor as M
from yaver_linux.security import PolicyError
from yaver_linux.agent.missing_tool import unreadable_format

CATALOGUE = """Tanımlayıcı: org.nomacs.ImageLounge [desktop-application]
İsim: nomacs - Image Lounge
Özet: nomacs is a free, open source image viewer
Paket: nomacs
Simge: nomacs.png
---
Identifier: org.kde.gwenview.desktop [desktop-application]
Name: Gwenview
Summary: Image Viewer
Package: gwenview
---
Identifier: org.example.codec [codec]
Name: Codec
Summary: x
Package: codec
---
Identifier: org.example.bad [desktop-application]
Name: Bad
Summary: x
Package: --option evil
"""


class Registry:
    def __init__(self, root):
        self.roots = [root]

    def discover(self):
        return [{"id": "gwenview.desktop", "name": "Gwenview", "launchable": True}, {"id": "broken.desktop", "name": "Broken", "launchable": False}]


class FormatPrograms(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name in ("gwenview", "broken", "gone"):
            (self.root / f"{name}.desktop").write_text("[Desktop Entry]\nName=x\nMimeType=image/png;image/heic;\n")
        self.asked = []

    def run_catalogue(self, argv, **_):
        self.asked.append(argv)
        return {"exit_code": 0, "output": CATALOGUE}

    def find(self, kind):
        with mock.patch.object(F, "APPSTREAM", "/usr/bin/env"):
            return F.find_programs(kind, Registry(self.root), run=self.run_catalogue)

    def test_installed_programs_come_first_and_only_startable_ones(self):
        found = self.find("image/heic")
        self.assertEqual([x["id"] for x in found["installed"]], ["gwenview.desktop"])
        self.assertIn("desktop.open_path", found["summary"])

    def test_the_catalogue_gives_packages_in_any_language_and_nothing_odd(self):
        self.assertEqual([x["package"] for x in self.find("image/heic")["available"]], ["nomacs"])  # Gwenview is here already
        self.assertEqual(self.asked[0][1:], ["what-provides", "mediatype", "image/heic"])

    def test_nothing_installed_leads_to_a_proposal_not_to_an_install(self):
        (self.root / "gwenview.desktop").write_text("[Desktop Entry]\nName=x\nMimeType=image/heic-sequence;\n\n[Desktop Action a]\nMimeType=image/heic;\n")
        found = self.find("image/heic")
        self.assertEqual([x["package"] for x in found["available"]], ["nomacs", "gwenview"])
        self.assertIn("yalnız öner", found["summary"])

    def test_no_catalogue_is_said(self):
        with mock.patch.object(F, "APPSTREAM", "/usr/bin/yok-boyle-bir-sey"):
            found = F.find_programs("image/heic", Registry(self.root), run=self.run_catalogue)
        self.assertEqual((found["catalogue"], self.asked), (False, []))
        self.assertIn("packages.discover_sources", found["summary"])

    def test_a_catalogue_that_does_not_answer_is_not_called_empty(self):
        with mock.patch.object(F, "APPSTREAM", "/usr/bin/env"):
            found = F.find_programs("image/heic", Registry(self.root), run=mock.Mock(side_effect=PolicyError("Komut zaman aşımına uğradı")))
        self.assertEqual((found["catalogue"], len(found["installed"])), (False, 1))

    def test_a_name_an_ending_and_a_type_mean_the_same(self):
        self.assertEqual({F.mime_type(x) for x in ("application/pdf", ".pdf", "PDF", "~/Belgeler/Rapor.pdf")}, {"application/pdf"})

    def test_an_option_or_nonsense_is_refused(self):
        for kind in ("--help", "", "image/heic; ls", ".bilinmeyentür", ".zzqqxx"):
            with self.assertRaises(PolicyError, msg=kind):
                F.mime_type(kind)


class TheTurnGoesOn(unittest.TestCase):
    REFUSALS = {
        "Desteklenmeyen metin dosyası uzantısı: .heic": ".heic",
        "Bu dosya türü güvenli metin okuma için desteklenmiyor: .KRA": ".kra",
        "Desteklenmeyen belge biçimi: .djvu": ".djvu",
        "Desteklenmeyen belge biçimi: (uzantısız)": "",
        "Dosya bulunamadı: a.heic": "",
    }

    def test_the_real_refusals_are_recognised(self):
        for text, ending in self.REFUSALS.items():
            self.assertEqual(unreadable_format(text), ending, text)

    def test_the_way_is_shown_once_per_format(self):
        monitor = M.TurnStrategyMonitor()
        fail = {"ok": False, "error": "Desteklenmeyen belge biçimi: .djvu"}
        self.assertIn("packages.find_for_format", monitor.observe("documents.read_document", dict(fail), arguments_digest="a"))
        self.assertNotIn("packages.find_for_format", monitor.observe("documents.read_document", dict(fail), arguments_digest="b"))

    def test_a_refusal_by_the_owner_gets_no_such_advice(self):
        note = M.TurnStrategyMonitor().observe("documents.read_document", {"ok": False, "denied": True, "error": "Desteklenmeyen belge biçimi: .djvu"})
        self.assertNotIn("packages.find_for_format", note)


if __name__ == "__main__":
    unittest.main()
