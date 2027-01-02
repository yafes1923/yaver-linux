"""xdg-dbus-proxy yoksa agy hiç başlatılmaz ve kurulum sihirbazı paketi kurdurur."""
from __future__ import annotations

from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication

from yaver_linux import setup_wizard, system_packages
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
from yaver_linux.providers.secret_bus import SecretBus


class MissingProxyLaunchTests(unittest.TestCase):
    def test_launch_is_refused_with_the_install_command(self):
        with tempfile.TemporaryDirectory() as cwd, mock.patch.object(SecretBus, "_program", return_value=""), \
                mock.patch("yaver_linux.credentials.isolated_provider_home", return_value=None), \
                mock.patch.object(system_packages, "manager", return_value="apt"), \
                mock.patch("shutil.which", return_value="/usr/bin/true"):
            with self.assertRaises(RuntimeError) as caught:
                AntigravityAcpProvider._build_launch_command(Path("/usr/bin/true"), cwd)
        self.assertIn("xdg-dbus-proxy", str(caught.exception))
        self.assertIn("sudo apt install bubblewrap xdg-dbus-proxy", str(caught.exception))

    def test_package_names_for_arch_and_debian(self):
        for manager in ("pacman", "apt"):
            self.assertIn("xdg-dbus-proxy", system_packages.packages("sandbox", manager))


class WizardInstallsSandboxTests(unittest.TestCase):
    def test_recommended_setup_installs_missing_sandbox_packages(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            prefs = mock.Mock(values={}, path=Path(tmp) / "p/preferences.json")
            (Path(tmp) / "p").mkdir()
            w = setup_wizard.SetupWizardBridge(prefs, fresh_profile=False, models_dir=Path(tmp), project_root=Path(tmp),
                                               isolated_profile=True)
            asked = []
            w._install_handlers = {"system_base": lambda item, progress: (asked.append((item["actionType"], item["needs"])) or True, "kuruldu")}
            row = dict(id="sandbox", label="Yalıtım", tier="required", ok=False, installable=False,
                       requiresPolkit=True, actionType="", systemInstall=True)
            with mock.patch.object(w, "_build_catalog", return_value=[row]), mock.patch.object(system_packages, "missing", return_value=["sandbox"]), \
                    mock.patch.object(system_packages, "can_install", return_value=True):
                w.chooseProfile("normal")
                for _ in range(200):
                    app.processEvents()
                    if not w.installBusy and asked:
                        break
                    time.sleep(.01)
        self.assertEqual(asked, [("system_base", ["sandbox"])])


if __name__ == "__main__":
    unittest.main()
