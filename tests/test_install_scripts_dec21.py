# SPDX-License-Identifier: GPL-3.0-or-later
"""kur.sh / kaldir.sh / Computer Use sarmalayıcısı / masaüstü girişi için yalıtılmış kabul testleri.

Tümü ağsızdır (YAVER_SKIP_PIP=1), geçici HOME ve XDG_* dizinleri ile YAVER_ISOLATED_TEST=1 altında
çalışır; gerçek kullanıcı verisine, systemd kullanıcı servislerine ve Jarvis süreçlerine dokunmaz.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash") or "/usr/bin/bash"


def _load_desktop_module():
    spec = importlib.util.spec_from_file_location("install_desktop_entry_dec21", ROOT / "tools/install_desktop_entry.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Isolated:
    """Geçici HOME/XDG_* ortamı."""

    def __init__(self, base: Path, os_release: str | None = None):
        self.base = base
        self.home = base / "home"
        self.data = self.home / ".local/share"
        self.config = self.home / ".config"
        self.state = self.home / ".local/state"
        for d in (self.data, self.config, self.state, self.home / ".cache"):
            d.mkdir(parents=True, exist_ok=True)
        self.os_release = base / "os-release"
        self.os_release.write_text(os_release or 'ID=cachyos\nID_LIKE=arch\nPRETTY_NAME="CachyOS"\n', encoding="utf-8")
        self.venv = base / "venv"

    def env(self, **extra: str) -> dict[str, str]:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.data),
            "XDG_CONFIG_HOME": str(self.config),
            "XDG_STATE_HOME": str(self.state),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "UV_CACHE_DIR": str(self.base / "uv-cache"),
            "YAVER_ISOLATED_TEST": "1",
            "YAVER_SKIP_PIP": "1",
            "YAVER_NO_DESKTOP_SIDE_EFFECTS": "1",
            "QT_QPA_PLATFORM": "offscreen",
            "YAVER_OS_RELEASE_FILE": str(self.os_release),
            "XDG_SESSION_TYPE": "wayland",
            "XDG_CURRENT_DESKTOP": "KDE",
            "KDE_SESSION_VERSION": "6",
        }
        env.update(extra)
        return env

    def run(self, script: str, *args: str, env: dict[str, str] | None = None, timeout: int = 240):
        return subprocess.run([BASH, str(ROOT / script), *args], capture_output=True, text=True,
                              env=env or self.env(), stdin=subprocess.DEVNULL, timeout=timeout, check=False)

    def install(self, *args: str, **extra: str):
        return self.run("kur.sh", "--venv", str(self.venv), *args, env=self.env(**extra))

    def progress(self) -> dict[str, str]:
        f = self.state / "yaver-linux/install-progress"
        if not f.is_file():
            return {}
        return dict(line.split("=", 1) for line in f.read_text().splitlines() if "=" in line)


class InstallScriptSyntaxTests(unittest.TestCase):
    def test_scripts_parse_and_pass_shellcheck_when_available(self) -> None:
        for name in ("kur.sh", "kaldir.sh", "lib_yaver_paths.sh", "install.sh", "uninstall.sh"):
            r = subprocess.run([BASH, "-n", str(ROOT / name)], capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, f"{name}: {r.stderr}")
        r = subprocess.run(["sh", "-n", str(ROOT / "tools/yaver-bilgisayar-denetimi")], capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        if shutil.which("shellcheck"):
            r = subprocess.run(["shellcheck", "-S", "error", "-x", str(ROOT / "kur.sh"), str(ROOT / "kaldir.sh"),
                                str(ROOT / "tools/yaver-bilgisayar-denetimi")], capture_output=True, text=True, cwd=ROOT, check=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_no_pipe_to_shell_and_no_sudo_execution(self) -> None:
        text = (ROOT / "kur.sh").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"\|\s*(?:sh|bash)\b")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("sudo "):
                self.fail(f"kur.sh sudo çalıştırmamalı: {line}")
        self.assertIn("documents", text.split("DEFAULT_EXTRAS=", 1)[1].splitlines()[0])


class InstallUninstallCycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="yaver-kurulum-")
        self.iso = _Isolated(Path(self._tmp.name))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_install_uninstall_reinstall_keeps_personal_data(self) -> None:
        r = self.iso.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Kurulum tamamlandı!", r.stdout)
        self.assertIn("Doğrulanmış platform: CachyOS/Arch + KDE Plasma 6 Wayland", r.stdout)
        self.assertEqual(self.iso.progress().get("durum"), "tamamlandi")
        desktop = self.iso.data / "applications/yaver-linux.desktop"
        self.assertIn("Icon=yaver-linux\n", desktop.read_text(encoding="utf-8"))
        self.assertTrue((self.iso.data / "icons/hicolor/scalable/apps/yaver-linux.svg").is_file())
        self.assertTrue((self.iso.config / "systemd/user/yaver-muhafiz.service").is_file())
        self.assertIn("voice,web,ocr,documents,guardian", (self.iso.state / "yaver-linux/installed-extras").read_text())

        personal = self.iso.data / "yaver-linux/.runtime/hafiza.sqlite3"
        personal.parent.mkdir(parents=True, exist_ok=True)
        personal.write_text("kisisel", encoding="utf-8")

        r = self.iso.run("kaldir.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(desktop.exists())
        self.assertFalse((self.iso.data / "icons/hicolor/scalable/apps/yaver-linux.svg").exists())
        self.assertFalse((self.iso.config / "systemd/user/yaver-muhafiz.service").exists())
        self.assertFalse((self.iso.state / "yaver-linux/install-progress").exists())
        self.assertEqual(personal.read_text(encoding="utf-8"), "kisisel")
        self.assertIn("Kişisel veriler korundu", r.stdout)

        r = self.iso.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Var olan ortam korunarak kullanılıyor", r.stdout)
        self.assertTrue(desktop.is_file())

    def test_interrupted_install_reports_step_and_resumes(self) -> None:
        r = self.iso.install(YAVER_TEST_FAIL_STEP="5")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("adımında durdu (adım 5", r.stderr)
        self.assertIn("Çözüm önerisi:", r.stderr)
        self.assertIn("kaldığı yerden devam", r.stderr)
        state = self.iso.progress()
        self.assertEqual(state.get("durum"), "hata:5")
        self.assertEqual(state.get("adim3"), "tamam")
        self.assertEqual(state.get("adim5"), "basladi")

        r = self.iso.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("yarıda kalmış (durum: hata:5, adım 5)", r.stdout)
        self.assertEqual(self.iso.progress().get("durum"), "tamamlandi")

    def test_half_created_venv_is_set_aside_and_rebuilt(self) -> None:
        (self.iso.venv / "bin").mkdir(parents=True)
        (self.iso.venv / "pyvenv.cfg").write_text("home = /yok\n", encoding="utf-8")
        r = self.iso.install("--no-desktop", "--no-services")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("silinmeden kenara alındı", r.stdout)
        self.assertTrue((self.iso.venv / "bin/python").exists())
        self.assertTrue(any(p.name.startswith("venv.bozuk-") for p in self.iso.base.iterdir()))

    def test_missing_python_fails_with_turkish_hint(self) -> None:
        farm = self.iso.base / "bin"
        farm.mkdir()
        for tool in ("bash", "env", "dirname", "realpath", "cat", "grep", "cut", "mktemp", "mv", "mkdir",
                     "head", "tr", "id", "date", "sed", "rm", "sha256sum"):
            found = shutil.which(tool)
            if found:
                (farm / tool).symlink_to(found)
        r = self.iso.run("kur.sh", "--venv", str(self.iso.venv), env=self.iso.env(PATH=str(farm)))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Python 3.12 veya üstü bulunamadı", r.stderr)
        self.assertIn("sudo pacman -S --needed python", r.stderr)
        self.assertFalse(self.iso.venv.exists())

    def test_unverified_platform_is_stated(self) -> None:
        self.iso.os_release.write_text('ID=ubuntu\nID_LIKE=debian\nPRETTY_NAME="Ubuntu 24.04"\n', encoding="utf-8")
        r = self.iso.run("kur.sh", "--check", env=self.iso.env(XDG_CURRENT_DESKTOP="GNOME"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Dağıtım: Ubuntu 24.04", r.stdout)
        self.assertIn("Doğrulanmamış platform", r.stdout)
        self.assertFalse((self.iso.state / "yaver-linux/install-progress").exists())

    def test_component_mode_adds_extra_without_touching_desktop_or_services(self) -> None:
        r = self.iso.install("--extras", "voice", "--no-services")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.iso.install("--bilesen", "tarayici,belgeler")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.iso.state / "yaver-linux/installed-extras").read_text().strip(), "voice,browser,documents")
        self.assertIn("Bileşen ekleme kipi: servis yapılandırması değiştirilmedi", r.stdout)
        self.assertFalse((self.iso.config / "systemd/user/yaver-muhafiz.service").exists())
        r = self.iso.install("--bilesen", "uzay")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Bilinmeyen bileşen", r.stderr)


class UninstallSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="yaver-kaldir-")
        self.iso = _Isolated(Path(self._tmp.name))
        self.data_file = self.iso.data / "yaver-linux/.runtime/hafiza.sqlite3"
        self.data_file.parent.mkdir(parents=True)
        self.data_file.write_text("kisisel", encoding="utf-8")
        self.desktop = self.iso.data / "applications/yaver-linux.desktop"
        self.desktop.parent.mkdir(parents=True)
        self.desktop.write_text("[Desktop Entry]\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_data_removal_requires_explicit_confirmation(self) -> None:
        r = self.iso.run("kaldir.sh", "--verileri-cope-tasi")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("hiçbir şey değiştirilmedi", r.stderr)
        self.assertTrue(self.data_file.is_file())
        self.assertTrue(self.desktop.is_file())
        if shutil.which("gio") is None:
            self.skipTest("gio yok; Çöp'e taşıma doğrulanamaz")
        r = self.iso.run("kaldir.sh", "--verileri-cope-tasi", "--onayla")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.iso.data / "yaver-linux").exists())
        self.assertFalse(self.desktop.exists())

    def test_wheel_layout_launcher_removed_and_data_kept(self) -> None:
        sys.path.insert(0, str(ROOT / "src"))
        try:
            from yaver_linux.paths import launcher_text
        finally:
            sys.path.pop(0)
        launcher = self.iso.data / "yaver-linux/yaver"
        launcher.write_text(launcher_text("/usr/bin/python3"), encoding="utf-8")
        launcher.chmod(0o755)
        local_bin = self.iso.home / ".local/bin"
        local_bin.mkdir(parents=True)
        (local_bin / "yaver").symlink_to(launcher)
        r = self.iso.run("kaldir.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(launcher.exists())
        self.assertFalse((local_bin / "yaver").is_symlink())
        self.assertTrue(self.data_file.is_file())

    def test_only_this_installations_processes_are_stopped(self) -> None:
        def spawn(home: Path) -> subprocess.Popen:
            env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "PYTHONPATH": str(ROOT / "src")}
            return subprocess.Popen([BASH, "-c", "exec -a 'python -m yaver_linux --guardian-daemon' sleep 60"], env=env)

        other_home = self.iso.base / "baska-home"
        other_home.mkdir()
        own, foreign = spawn(self.iso.home), spawn(other_home)
        try:
            time.sleep(0.3)
            r = self.iso.run("kaldir.sh")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("Yaver arka plan süreçleri sonlandırıldı (1 süreç)", r.stdout)
            own.wait(timeout=5)
            self.assertIsNone(foreign.poll(), "Başka HOME'a ait süreç sonlandırılmamalı")
        finally:
            for proc in (own, foreign):
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)


class ComputerUseWrapperTests(unittest.TestCase):
    def _fake_root(self, tmp: Path) -> Path:
        root = tmp / "proje"
        (root / "tools").mkdir(parents=True)
        (root / "src").mkdir()
        shutil.copy2(ROOT / "tools/yaver-bilgisayar-denetimi", root / "tools/yaver-bilgisayar-denetimi")
        return root

    def test_venv_order_and_turkish_errors(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = self._fake_root(Path(td))
            wrapper = str(root / "tools/yaver-bilgisayar-denetimi")
            base_env = {"PATH": "/usr/bin:/bin", "HOME": td, "LANG": "C.UTF-8"}

            r = subprocess.run([wrapper], env={**base_env, "YAVER_VENV": str(Path(td) / "yok")},
                               capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 127)
            self.assertIn("YAVER_VENV", r.stderr)
            self.assertEqual(r.stdout, "")

            r = subprocess.run([wrapper], env=base_env, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 127)
            self.assertIn("Yaver Linux kurulu bir Python bulunamadı", r.stderr)

            venv = Path(td) / "ozel-venv"
            (venv / "bin").mkdir(parents=True)
            fake = venv / "bin/python"
            fake.write_text('#!/bin/sh\nprintf "%s\\n" "$PYTHONPATH" "$@"\n', encoding="utf-8")
            fake.chmod(0o755)
            r = subprocess.run([wrapper], env={**base_env, "YAVER_VENV": str(venv)}, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.splitlines(), [str(root / "src"), "-m", "yaver_linux.computer_use_mcp"])

            (root / ".venv/bin").mkdir(parents=True)
            shutil.copy2(fake, root / ".venv/bin/python")
            r = subprocess.run([wrapper], env=base_env, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.splitlines()[1:], ["-m", "yaver_linux.computer_use_mcp"])


class DesktopEntryThemeIconTests(unittest.TestCase):
    def test_theme_icon_name_and_packaged_asset_fallback(self) -> None:
        self.assertTrue(hashlib.sha256((ROOT / "src/yaver_linux/assets/yaver-linux.png").read_bytes()).hexdigest().startswith("1d084a9e"))
        self.assertTrue(hashlib.sha256((ROOT / "src/yaver_linux/assets/yaver-linux.svg").read_bytes()).hexdigest().startswith("ad059e49"))
        mod = _load_desktop_module()
        mod.ASSET_DIRS = (ROOT / "olmayan-assets", ROOT / "src/yaver_linux/assets")
        with tempfile.TemporaryDirectory() as td:
            data_home = Path(td) / "share"
            desktop, _icon = mod.install_user_desktop(data_home=data_home)
            text = desktop.read_text(encoding="utf-8")
            self.assertIn("Icon=yaver-linux\n", text)
            self.assertIn("StartupWMClass=yaver-linux", text)
            svg = data_home / "icons/hicolor/scalable/apps/yaver-linux.svg"
            self.assertEqual(svg.read_bytes(), (ROOT / "src/yaver_linux/assets/yaver-linux.svg").read_bytes())
            for name in ("512x512", "16x16", "256x256@2"):
                self.assertTrue((data_home / f"icons/hicolor/{name}/apps/yaver-linux.png").is_file(), name)
            if Path("/usr/bin/desktop-file-validate").is_file():
                r = subprocess.run(["/usr/bin/desktop-file-validate", str(desktop)], capture_output=True, text=True, check=False)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
