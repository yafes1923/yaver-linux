# SPDX-License-Identifier: GPL-3.0-or-later
"""Normal ve minimal kurulum. 22 Aralık: konuşma tanıma modelini hiçbir kurulum adımı indirmiyordu; mikrofon için elle komut
gerekiyordu ve sihirbaz model yokken "konuşma tanıma hazır" diyordu. Ağ kullanılmaz."""
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from test_install_scripts_dec21 import ROOT, _Isolated
from yaver_linux import model_assets as assets, setup_wizard


def served(files):
    def opener(request, timeout):
        body = io.BytesIO(files[request.full_url.rsplit("/", 1)[1]])
        body.headers = {"Content-Length": str(len(body.getvalue()))}
        return body
    return mock.Mock(side_effect=opener)


class Assets(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.dir, self.data = Path(tmp.name), {"a.bin": b"bir", "b.bin": b"iki"}
        self.set = assets.AssetSet("deneme", "https://ornek.org/", "alt", {k: hashlib.sha256(v).hexdigest() for k, v in self.data.items()})

    def test_missing_and_damaged_files_are_fetched_and_valid_ones_are_not(self):
        get = served(self.data)
        assets.fetch(self.set, self.dir, opener=get)
        self.assertTrue(assets.present(self.set, self.dir))
        (self.dir / "alt/b.bin").write_bytes(b"bozuk")
        assets.fetch(self.set, self.dir, opener=get)
        self.assertEqual([c.args[0].full_url[-5:] for c in get.call_args_list], ["a.bin", "b.bin", "b.bin"])

    def test_a_wrong_digest_or_a_cancel_leaves_nothing_behind(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            assets.fetch(self.set, self.dir, opener=served({**self.data, "a.bin": b"baska"}))
        with self.assertRaises(assets.Cancelled):
            assets.fetch(self.set, self.dir, opener=served(self.data), cancelled=lambda: True)
        self.assertEqual(list((self.dir / "alt").iterdir()), [])

    def test_every_published_file_is_pinned_to_one_revision(self):
        for group in (assets.PIPER_TR, assets.WHISPER_BASE):
            for digest in group.files.values():
                self.assertRegex(digest, r"^[0-9a-f]{64}$")
            self.assertRegex(group.base, r"/resolve/[0-9a-f]{40}/")  # main moved on 2026-12-11 and the Turkish voice no longer installed


class Script(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="yaver-tur-"); self.addCleanup(tmp.cleanup)
        self.iso = _Isolated(Path(tmp.name))
        self.units = self.iso.config / "systemd/user"

    def install(self, *args):
        r = self.iso.install(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def state(self, name):
        return (self.iso.state / "yaver-linux" / name).read_text().strip()

    def test_minimal_stays_minimal_when_updated_and_can_become_normal(self):
        self.assertIn("Minimal", self.install("--minimal"))
        self.assertEqual((self.state("install-profile"), self.state("installed-extras")), ("minimal", ""))
        self.install("--guncelle")
        self.assertFalse((self.units / "yaver-muhafiz.service").exists())
        self.assertEqual(self.state("install-profile"), "minimal")
        self.install("--normal")
        self.assertTrue((self.units / "yaver-muhafiz.service").is_file())
        self.assertEqual((self.state("install-profile"), self.state("installed-extras")), ("normal", "voice,web,ocr,documents,guardian"))

    def test_an_older_minimal_installation_is_recognised(self):
        self.install("--minimal")
        (self.iso.state / "yaver-linux/install-profile").unlink()
        self.install("--guncelle")
        self.assertFalse((self.units / "yaver-muhafiz.service").exists())


class Wizard(unittest.TestCase):
    def catalog(self, models):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict("os.environ", {"XDG_DATA_HOME": home, "HF_HOME": home, "HF_HUB_CACHE": home}):
            return {c["id"]: c for c in setup_wizard.component_catalog(
                {}, profile_dir=models / "p", models_dir=models, project_root=models, isolated_profile=True)}

    def test_speech_recognition_is_not_called_ready_without_its_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp)
            item = self.catalog(models)["whisper_model"]
            self.assertEqual((item["ok"], item["installable"], item["tier"]), (False, True, "recommended"))
            self.assertNotIn("tanıma", self.catalog(models)["voice"]["detail"])
            for path in assets.paths(assets.WHISPER_BASE, models):
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"x")
            self.assertTrue(self.catalog(models)["whisper_model"]["ok"])

    def test_a_synchronised_threat_database_is_shown_as_ready(self):
        from yaver_linux.agent.guardian_feeds import GuardianFeedManager
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(setup_wizard._guardian_feed_ready(Path(tmp))[0])
            state = {**GuardianFeedManager(Path(tmp)).get_state_raw(), "last_success_at": "2026-12-22T07:14:42+00:00"}
            with mock.patch.object(GuardianFeedManager, "get_state_raw", return_value=state):
                self.assertTrue(setup_wizard._guardian_feed_ready(Path(tmp))[0])

    def test_the_wizard_offers_every_part_of_the_normal_installation(self):
        import re
        extras = re.search(r'^DEFAULT_EXTRAS="([^"]+)"', (ROOT / "kur.sh").read_text(), re.M).group(1).split(",")
        with tempfile.TemporaryDirectory() as tmp:
            offered = {c.get("extra") for c in self.catalog(Path(tmp)).values() if c["tier"] == "recommended"}
        self.assertLessEqual(set(extras), offered)

    def bridge(self, folder, handlers):
        from PySide6.QtCore import QCoreApplication
        self.app = QCoreApplication.instance() or QCoreApplication([])
        (folder / "p").mkdir()
        prefs = mock.Mock(values={}, path=folder / "p/preferences.json")
        w = setup_wizard.SetupWizardBridge(prefs, fresh_profile=False, models_dir=folder, project_root=folder, isolated_profile=True)
        w._install_handlers = handlers
        return w

    def test_normal_installs_all_standard_parts_even_if_one_fails_and_minimal_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            asked = []

            def handler(item, progress):
                asked.append(item["id"])
                return item["id"] != "web", "web: ağ yok"
            w = self.bridge(Path(tmp), dict.fromkeys(("voice", "piper_model", "whisper_model", "web", "ocr", "computer_use", "guardian",
                                                     "guardian_feeds", "desktop_entry"), handler))
            rows = [dict(id=i, label=i, tier="recommended", ok=False, installable=True, requiresPolkit=False, actionType="")
                    for i in ("web", "whisper_model", "computer_use")]
            added = []
            w.installed.connect(added.extend)
            with mock.patch.object(w, "_build_catalog", return_value=rows):
                w.chooseProfile("minimal")
                self.assertEqual((asked, w.installProfile), ([], "minimal"))
                w.chooseProfile("normal")
                for _ in range(200):
                    self.app.processEvents()
                    if not w.installBusy and added:
                        break
                    __import__("time").sleep(.01)
            self.assertEqual(asked, ["web", "whisper_model", "computer_use"])
            self.assertEqual(added, ["whisper_model", "computer_use"])
            self.assertEqual((w.lastError, w.installProfile), ("web: ağ yok", "normal"))


if __name__ == "__main__":
    unittest.main()
