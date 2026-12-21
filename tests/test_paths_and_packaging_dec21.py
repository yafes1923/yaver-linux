"""Kurulum kökü (kaynak deposu / wheel) ve paketleme tanımları için odaklı regresyonlar."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile
import unittest
from unittest import mock

from yaver_linux import paths

ROOT = Path(__file__).resolve().parents[1]
PNG_SHA = "1d084a9eb299f5a461b7f3318de164e3d04b330275d25eb54d477f389deb82bb"
SVG_SHA = "ad059e49bba39ebbcc49f00b7e127e4801491ba8dbe662cd63f580480e2aaeb6"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class InstallRootTests(unittest.TestCase):
    def test_source_checkout_keeps_repo_runtime(self):
        with mock.patch.dict(os.environ, {"YAVER_HOME": ""}):
            self.assertEqual(paths.source_root(), ROOT)
            self.assertEqual(paths.project_root(), ROOT)
            self.assertTrue(paths.is_source_checkout())
            # Kaynak deposunda hiçbir şey yazılmaz.
            self.assertEqual(paths.ensure_installed_layout(ROOT), ROOT)

    def test_wheel_layout_uses_xdg_data_home_and_writes_launcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_DATA_HOME": tmp, "YAVER_HOME": ""}
            with mock.patch.dict(os.environ, env), mock.patch.object(paths, "source_root", return_value=None):
                root = paths.project_root()
                self.assertEqual(root, Path(tmp) / "yaver-linux")
                self.assertFalse(paths.is_source_checkout())
                paths.ensure_installed_layout(root)
                launcher = root / "yaver"
                self.assertTrue(launcher.is_file())
                self.assertTrue(launcher.stat().st_mode & stat.S_IXUSR)
                self.assertIn("-m yaver_linux", launcher.read_text(encoding="utf-8"))
                before = launcher.stat().st_mtime_ns
                paths.ensure_installed_layout(root)  # idempotent
                self.assertEqual(before, launcher.stat().st_mtime_ns)

    def test_yaver_home_override(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"YAVER_HOME": tmp}):
            self.assertEqual(paths.project_root(), Path(tmp).resolve())
            self.assertFalse(paths.is_source_checkout())

    def test_guardian_unit_renders_with_explicit_project_root_param(self):
        # Gölgeleme regresyonu: parametre adı içe aktarılan kök işleviyle çakışmamalı.
        from yaver_linux.agent.guardian_daemon import render_daemon_unit
        with tempfile.TemporaryDirectory() as tmp:
            text = render_daemon_unit(Path(tmp) / ".runtime")
            self.assertIn("--guardian-daemon", text)
            text2 = render_daemon_unit(Path(tmp) / ".runtime", project_root=Path(tmp))
            self.assertIn(f'ExecStart="{Path(tmp).resolve()}/yaver" --guardian-daemon', text2)


class WheelDesktopEntryTests(unittest.TestCase):
    def test_package_desktop_entry_works_without_tools_dir(self):
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            home, data = Path(tmp) / "kok", Path(tmp) / "veri"
            env = dict(os.environ, YAVER_HOME=str(home), YAVER_ISOLATED_TEST="1", QT_QPA_PLATFORM="offscreen",
                       PYTHONPATH=str(ROOT / "src"))
            res = subprocess.run([sys.executable, "-m", "yaver_linux.desktop_entry", "--data-home", str(data)],
                                 env=env, capture_output=True, text=True, timeout=120, cwd=tmp)
            self.assertEqual(res.returncode, 0, res.stderr)
            text = (data / "applications/yaver-linux.desktop").read_text(encoding="utf-8")
            self.assertIn(f'Exec="{home}/yaver"', text)
            self.assertIn("Icon=yaver-linux\n", text)
            self.assertTrue((home / "yaver").is_file())
            self.assertEqual(_sha(data / "icons/hicolor/scalable/apps/yaver-linux.svg"), SVG_SHA)

    def test_wizard_maps_desktop_command_for_wheel(self):
        from yaver_linux import setup_wizard
        with mock.patch.object(setup_wizard, "is_source_checkout", return_value=False):
            cmd = setup_wizard.install_command(".venv/bin/python tools/install_desktop_entry.py")
        self.assertTrue(cmd.endswith("-m yaver_linux.desktop_entry"), cmd)


class PackagingAssetTests(unittest.TestCase):
    def test_approved_logos_byte_identical_in_repo_and_package(self):
        for rel, sha in (("yaver-linux.png", PNG_SHA), ("yaver-linux.svg", SVG_SHA)):
            self.assertEqual(_sha(ROOT / "assets" / rel), sha)
            self.assertEqual(_sha(ROOT / "src/yaver_linux/assets" / rel), sha)
            self.assertEqual(paths.asset_path(rel).read_bytes(), (ROOT / "assets" / rel).read_bytes())

    def test_qml_does_not_reach_outside_package_for_logo(self):
        for qml in (ROOT / "src/yaver_linux/ui").glob("*.qml"):
            self.assertNotIn("../../../assets", qml.read_text(encoding="utf-8"), qml.name)

    def test_no_module_derives_repo_root_from_file_depth(self):
        pat = re.compile(r"Path\(__file__\)\.resolve\(\)\.parents\[(\d)\]")
        pkg = ROOT / "src/yaver_linux"
        for f in pkg.rglob("*.py"):
            depth = len(f.relative_to(pkg).parts) - 1
            for m in pat.finditer(f.read_text(encoding="utf-8")):
                self.assertLess(int(m.group(1)), depth + 2, f"{f}: depo kökü yerine paths.project_root() kullanılmalı")

    def test_pkgbuild_ships_guardian_components(self):
        text = (ROOT / "packaging/PKGBUILD").read_text(encoding="utf-8")
        for needle in ("org.yaverlinux.muhafiz.policy", "guardian-access-monitor", "guardian-helper",
                       "yaver-muhafiz-erisim.service", "build_guardian_helper.py"):
            self.assertIn(needle, text)
        self.assertNotIn("systemctl enable", text)
        policy = (ROOT / "packaging/org.yaverlinux.muhafiz.policy").read_text(encoding="utf-8")
        self.assertIn("/usr/lib/yaver-linux/guardian-helper", policy)
        self.assertTrue((ROOT / "tools/build_guardian_helper.py").is_file())

    def test_guardian_helper_zipapp_builds_and_reports_protocol(self):
        import subprocess
        import sys
        sys.path.insert(0, str(ROOT / "tools"))
        try:
            from build_guardian_helper import build
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as tmp:
            out = build(Path(tmp) / "guardian-helper")
            res = subprocess.run([sys.executable, "-I", str(out), "--check"], capture_output=True, text=True, timeout=30)
            self.assertEqual(res.stdout.strip(), "Yaver guardian helper protocol 1")

    def test_optional_dependencies_declared(self):
        import tomllib
        doc = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        proj = doc["project"]
        core = " ".join(proj["dependencies"]).lower()
        for heavy in ("playwright", "faster-whisper", "opencv", "pypdf", "onnxruntime"):
            self.assertNotIn(heavy, core)
        extras = proj["optional-dependencies"]
        self.assertTrue(any(d.startswith("pypdf") for d in extras["documents"]))
        self.assertTrue(any(d.startswith("opencv-python-headless") for d in extras["ocr"]))
        self.assertIn("documents", extras["all"][0])
        data = doc["tool"]["setuptools"]["package-data"]["yaver_linux"]
        self.assertIn("assets/*.png", data)
        self.assertIn("assets/*.svg", data)


if __name__ == "__main__":
    unittest.main()
