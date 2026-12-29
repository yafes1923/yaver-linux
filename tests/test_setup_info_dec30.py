"""Sihirbaz bilgileri (30 Aralık): dağıtıma göre komut, KDE izin hizmetinin yeri, bileşen etkileri, arama adımı ve eski ilerleme kaydı."""
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from yaver_linux import setup_info
from yaver_linux.setup_wizard import WizardStateStore, component_catalog

REPO = Path(__file__).resolve().parents[1]


class DistroTests(unittest.TestCase):
    def _family(self, text: str) -> str:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "os-release"
            p.write_text(text, encoding="utf-8")
            return setup_info.distro(p)[0]

    def test_family_is_read_from_os_release(self) -> None:
        self.assertEqual(self._family('ID=debian\nPRETTY_NAME="Debian GNU/Linux 13 (trixie)"\n'), "debian")
        self.assertEqual(self._family('ID=cachyos\nID_LIKE=arch\n'), "arch")
        self.assertEqual(self._family('ID=ubuntu\n'), "debian")
        self.assertEqual(self._family('ID=nobara\nID_LIKE="rhel centos fedora"\n'), "fedora")
        self.assertEqual(self._family('ID=nixos\n'), "")
        self.assertEqual(setup_info.distro(Path("/yok/os-release"))[0], "")

    def test_command_matches_the_distribution_and_unknown_gets_none(self) -> None:
        for family, start in (("arch", "sudo pacman -S --needed "), ("debian", "sudo apt install "), ("fedora", "sudo dnf install "), ("", None)):
            with patch("yaver_linux.setup_wizard.distro", return_value=(family, "x")), tempfile.TemporaryDirectory() as td:
                items = {i["id"]: i for i in component_catalog(profile_dir=Path(td))}
            for cid in setup_info.PACKAGES:
                cmd = items[cid]["manualCommand"]
                self.assertTrue(cmd.startswith(start) if start else cmd == "", (family, cid, cmd))

    def test_portal_backend_is_found_in_each_layout(self) -> None:
        for rel in ("lib/xdg-desktop-portal-kde", "libexec/xdg-desktop-portal-kde", "lib/x86_64-linux-gnu/libexec/xdg-desktop-portal-kde"):
            with tempfile.TemporaryDirectory() as td:
                self.assertIsNone(setup_info.portal_backend(Path(td)))
                p = Path(td) / rel
                p.parent.mkdir(parents=True)
                p.write_text("")
                self.assertEqual(setup_info.portal_backend(Path(td)), p)


class WizardInfoTests(unittest.TestCase):
    def test_every_component_explains_itself(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            items = component_catalog(profile_dir=Path(td))
        self.assertEqual({i["id"] for i in items}, set(setup_info.COMPONENT_INFO))
        for item in items:
            for key in ("purpose", "without", "ram", "security", "quota"):
                self.assertTrue(item.get(key), (item["id"], key))

    def test_search_step_offers_the_same_services_as_the_key_form(self) -> None:
        qml = (REPO / "src/yaver_linux/ui/SetupWizard.qml").read_text(encoding="utf-8")
        form = set(re.findall(r'\{ id: "([a-z]+-search)"', qml))
        self.assertEqual({g["service"] for g in setup_info.SEARCH_GUIDES if g["service"]}, form)

    def test_progress_of_the_eight_step_version_moves_with_its_step(self) -> None:
        for old, new in ((3, 3), (4, 5), (7, 8)):
            with tempfile.TemporaryDirectory() as td:
                p = Path(td)
                (p / "setup-wizard-state.json").write_text(json.dumps({"version": 3, "status": "in_progress", "currentStep": old, "completedSteps": list(range(old))}), encoding="utf-8")
                state = WizardStateStore(p).load()
                self.assertEqual(state["currentStep"], new)
                self.assertEqual(state["completedSteps"], [i if i < 4 else i + 1 for i in range(old)])


if __name__ == "__main__":
    unittest.main()
