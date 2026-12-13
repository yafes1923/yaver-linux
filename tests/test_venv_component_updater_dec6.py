"""Tests for Item 5: Codex tag normalization, AGY lagging changelog, compatibility separation,
real isolated virtualenv update, auto-update, and automatic rollback on failed verification."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import venv
import zipfile

from yaver_linux import component_updates as cu
from yaver_linux.venv_updater import VenvComponentUpdater, assess_venv_compatibility


def _build_synthetic_wheel(out_dir: Path, name: str, version: str) -> Path:
    """Create a real PEP-427 pure-Python wheel (installable by pip) without network."""
    dist_info = f"{name}-{version}.dist-info"
    whl_path = out_dir / f"{name}-{version}-py3-none-any.whl"
    files = {
        f"{name}/__init__.py": f"__version__ = {version!r}\n".encode(),
        f"{dist_info}/METADATA": (
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
        ).encode(),
        f"{dist_info}/WHEEL": (
            "Wheel-Version: 1.0\nGenerator: jarvis-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
        ).encode(),
    }
    rec_lines = []
    with zipfile.ZipFile(whl_path, "w") as zf:
        for rel, data in files.items():
            zf.writestr(rel, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            rec_lines.append(f"{rel},sha256={digest},{len(data)}")
        rec_lines.append(f"{dist_info}/RECORD,,")
        zf.writestr(f"{dist_info}/RECORD", ("\n".join(rec_lines) + "\n").encode())
    return whl_path


class ComponentUpdaterItem5Tests(unittest.TestCase):
    def test_codex_tag_normalization_and_agy_stale_changelog(self):
        codex_comp = next(c for c in cu.CATALOG if c.id == "codex")
        fake_codex = json.dumps({
            "tag_name": "rust-v0.174.0",
            "published_at": "2026-12-04T02:05:06Z",
            "html_url": "https://github.com/openai/codex/releases/tag/rust-v0.174.0",
            "body": "Bug fix release",
            "prerelease": False,
            "draft": False,
        }).encode()
        info = cu.release(codex_comp, False, requester=lambda _u: fake_codex)
        self.assertEqual(info["available"], "0.174.0")
        self.assertEqual(info["raw_tag"], "rust-v0.174.0")
        self.assertTrue(info["url"].endswith("/rust-v0.174.0"))

        # AGY lagging changelog: installed 1.5.25 > changelog 1.5.15
        with tempfile.TemporaryDirectory(prefix="jarvis-cu-agy-") as td:
            prof = Path(td) / "prof"
            svc = cu.ComponentUpdates(
                prof,
                root=Path(td) / "root",
                reader=lambda u: b"<html>Antigravity CLI 1.5.15</html>" if "antigravity" in u else fake_codex,
            )
            orig_inv = cu.inventory
            try:
                cu.inventory = lambda *_a, **_kw: [
                    {"id": "codex", "label": "Codex CLI", "purpose": "", "installed": "0.174.0", "owner": "Haricî kurulum", "dependencies": "", "managed": False, "venv_managed": False, "url": ""},
                    {"id": "agy", "label": "Antigravity CLI / ACP", "purpose": "", "installed": "1.5.25", "owner": "Haricî kurulum", "dependencies": "", "managed": False, "venv_managed": False, "url": ""},
                ]
                rows = svc.check({})
            finally:
                cu.inventory = orig_inv
            by_id = {r["id"]: r for r in rows}
            self.assertEqual(by_id["codex"]["status"], "Kaynak ve kurulu sürüm eşleşiyor")
            self.assertEqual(by_id["codex"]["available"], "0.174.0")
            self.assertTrue(by_id["agy"]["source_lag"])
            self.assertEqual(by_id["agy"]["source_reported"], "1.5.15")
            self.assertEqual(by_id["agy"]["available"], "1.5.25")
            self.assertIn("güncel", by_id["agy"]["status"])

    def test_compatibility_assessment_separates_low_risk_manual_and_system(self):
        c_low = assess_venv_compatibility("numpy", "2.5.4", "2.5.5")
        self.assertTrue(c_low["eligible"])
        self.assertTrue(c_low["auto_eligible"])
        c_major = assess_venv_compatibility("certifi", "2025.1.0", "2026.1.0")
        self.assertTrue(c_major["eligible"])
        self.assertFalse(c_major["auto_eligible"])
        c_qt = assess_venv_compatibility("PySide6", "6.12.0", "6.12.1")
        self.assertTrue(c_qt["eligible"])
        self.assertFalse(c_qt["auto_eligible"])
        c_sys = assess_venv_compatibility("qt", "6.10.0", "6.11.0")
        self.assertFalse(c_sys["eligible"])
        self.assertFalse(c_sys["auto_eligible"])

    def test_real_isolated_venv_update_auto_install_and_forced_failure_rollback(self):
        """Real virtualenv + real pip wheels: verify real version upgrade, explicit rollback, and forced-failure auto-rollback."""
        with tempfile.TemporaryDirectory(prefix="jarvis-venv-upd-") as td:
            td_p = Path(td)
            vdir = td_p / "iso-venv"
            wheels = td_p / "wheels"
            wheels.mkdir()
            # Create real isolated venv inheriting pip quickly
            venv.EnvBuilder(with_pip=True, symlinks=True).create(vdir)
            py = vdir / "bin" / "python"

            w1 = _build_synthetic_wheel(wheels, "jarvis_demo_pkg", "1.0.0")
            _build_synthetic_wheel(wheels, "jarvis_demo_pkg", "1.1.0")
            _build_synthetic_wheel(wheels, "jarvis_demo_pkg", "1.2.0")
            subprocess.run([str(py), "-m", "pip", "install", "--no-index", str(w1)], check=True, capture_output=True)

            upd = VenvComponentUpdater(td_p / "backups", python_exe=py)

            # 1. Real version upgrade 1.0.0 -> 1.1.0 with backup & verification
            res = upd.update_component("jarvis_demo_pkg", "1.1.0", local_find_links=wheels, skip_digest_check=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["old"], "1.0.0")
            self.assertEqual(res["new"], "1.1.0")
            obs = subprocess.check_output([str(py), "-c", "import jarvis_demo_pkg; print(jarvis_demo_pkg.__version__)"], text=True).strip()
            self.assertEqual(obs, "1.1.0")

            # 2. Forced post-install failure on 1.1.0 -> 1.2.0 MUST auto-rollback to 1.1.0!
            def _boom():
                raise RuntimeError("Simüle edilen uyumluluk/çalışma hatası")

            with self.assertRaises(RuntimeError) as ctx:
                upd.update_component("jarvis_demo_pkg", "1.2.0", post_verify=_boom, local_find_links=wheels, skip_digest_check=True)
            self.assertIn("otomatik geri dönüldü", str(ctx.exception))
            obs_after_fail = subprocess.check_output([str(py), "-c", "import jarvis_demo_pkg; print(jarvis_demo_pkg.__version__)"], text=True).strip()
            self.assertEqual(obs_after_fail, "1.1.0")

            # 3. Explicit rollback back to 1.0.0 from backup!
            bks = upd.list_backups("jarvis_demo_pkg")
            bk_100 = next(b for b in bks if b["packages_before"].get("jarvis_demo_pkg") == "1.0.0")
            rb = upd.rollback_component("jarvis_demo_pkg", backup_dir=Path(bk_100["backup_dir"]))
            self.assertTrue(rb["ok"])
            obs_rb = subprocess.check_output([str(py), "-c", "import jarvis_demo_pkg; print(jarvis_demo_pkg.__version__)"], text=True).strip()
            self.assertEqual(obs_rb, "1.0.0")

    def test_stale_cache_heals_from_live_runtime_and_explains_non_updatable_pacman(self):
        """Stale component-updates.json with old versions & missing compatibility heals immediately on refresh_installed_state."""
        with tempfile.TemporaryDirectory(prefix="jarvis-stale-heal-") as td:
            prof = Path(td) / "prof"
            prof.mkdir()
            # Simulate the exact stale cache bug: old versions, missing venv_managed/compatibility, raw codex tag
            stale_state = {
                "day": "2026-12-06",
                "policies": {"automatic": True},
                "rows": [
                    {"id": "numpy", "label": "numpy", "installed": "2.5.4", "available": "2.5.5", "status": "Yeni sürüm var", "owner": "Proje Python ortamı"},
                    {"id": "packaging", "label": "packaging", "installed": "26.3", "available": "26.4", "status": "Yeni sürüm var", "owner": "Proje Python ortamı"},
                    {"id": "python", "label": "Python", "installed": "3.14.10-3", "available": "3.15.2", "status": "Yeni sürüm var", "owner": "pacman"},
                    {"id": "codex", "label": "Codex CLI", "installed": "0.174.0", "available": "rust-v0.174.0", "status": "Kaynak ve kurulu sürüm eşleşiyor", "owner": "Haricî kurulum"},
                ],
                "history": [],
            }
            (prof / "component-updates.json").write_text(json.dumps(stale_state), encoding="utf-8")
            svc = cu.ComponentUpdates(prof, root=Path(td) / "root")
            rows = svc.refresh_installed_state({}, save=True)
            by_id = {r["id"]: r for r in rows}
            # Live runtime has numpy 2.5.5 -> stale 2.5.4 is healed to 2.5.5 and no longer shows fake "Yeni sürüm var"!
            self.assertEqual(by_id["numpy"]["installed"], cu.dist_version("numpy"))
            self.assertTrue(by_id["numpy"]["venv_managed"])
            self.assertIsInstance(by_id["numpy"]["compatibility"], dict)
            # packaging 26.3 -> 26.4 is eligible & auto_eligible!
            if by_id["packaging"]["installed"] == "26.3":
                self.assertTrue(by_id["packaging"]["compatibility"]["eligible"])
                self.assertTrue(by_id["packaging"]["compatibility"]["auto_eligible"])
            # pacman system package has explicit CachyOS/Arch partial-upgrade protection reason in Turkish
            self.assertFalse(by_id["python"]["venv_managed"])
            self.assertIn("pacman -Syu", by_id["python"]["update_reason_tr"])
            self.assertIn("kısmi", by_id["python"]["update_reason_tr"].casefold())
            # Raw codex tag normalized
            self.assertEqual(by_id["codex"]["available"], "0.174.0")


if __name__ == "__main__":
    unittest.main()
