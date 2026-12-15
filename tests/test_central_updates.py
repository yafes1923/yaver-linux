"""Focused tests for Yaver Linux's centralized update system & developer release pipeline."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT / "src"), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from yaver_linux.app_updates import AppReleaseInfo
from yaver_linux.central_update_providers import (
    CENTRAL_COMPONENT_IDS,
    check_gpg_key_health,
    inspect_guardian_feeds_component,
    inspect_muhafiz_erisim_component,
    inspect_yaver_app_component,
    inspect_yaver_helpers_component,
)
from yaver_linux.component_updates import ComponentUpdates
from yaver_release_pipeline import bump_app_version, bump_helper_pkgbuild, detect_changed_components


class CentralUpdateProvidersTests(unittest.TestCase):
    def test_gpg_key_health_valid_expiring_and_expired(self) -> None:
        now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc).timestamp()
        exp_far = int(now + 400 * 86400)
        exp_soon = int(now + 10 * 86400)
        exp_past = int(now - 5 * 86400)

        def _fake_gpg(validity: str, exp_ts: int):
            out = f"pub:{validity}:255:22:1234567890ABCDEF:1700000000:{exp_ts}:::u:::scSC\nfpr:::::::::0123456789ABCDEF0123456789ABCDEF01234567:\n"
            return subprocess.CompletedProcess(["gpg"], 0, stdout=out, stderr="")

        with patch("yaver_linux.central_update_providers.subprocess.run", return_value=_fake_gpg("u", exp_far)):
            h_ok = check_gpg_key_health(now_ts=now)
            self.assertTrue(h_ok["ok"])
            self.assertEqual(h_ok["status"], "valid")
            self.assertEqual(h_ok["warning_tr"], "")

        with patch("yaver_linux.central_update_providers.subprocess.run", return_value=_fake_gpg("u", exp_soon)):
            h_soon = check_gpg_key_health(now_ts=now)
            self.assertTrue(h_soon["ok"])
            self.assertEqual(h_soon["status"], "expiring_soon")
            self.assertIn("dolacak", h_soon["warning_tr"])

        with patch("yaver_linux.central_update_providers.subprocess.run", return_value=_fake_gpg("e", exp_past)):
            h_exp = check_gpg_key_health(now_ts=now)
            self.assertFalse(h_exp["ok"])
            self.assertEqual(h_exp["status"], "expired")
            self.assertIn("doldu", h_exp["warning_tr"])

    def test_unpublished_app_release_never_shown_as_available_update(self) -> None:
        mgr = MagicMock()
        mgr.current_version = "0.1.0"
        mgr.is_mandatory_restriction_active = False
        mgr.has_rollback_backup = False
        mgr.last_release_info = AppReleaseInfo(
            current_version="0.1.0",
            available_version="",
            update_available=False,
            signature_verified=False,
            error="HTTP 404: Henüz yayımlanmış kararlı sürüm bulunamadı",
        )
        row = inspect_yaver_app_component(mgr, allow_network=False)
        self.assertEqual(row["id"], "yaver-app")
        self.assertFalse(row["updatable"])
        self.assertEqual(row["installed"], "0.1.0")
        self.assertEqual(row["available"], "0.1.0")
        self.assertIn("yeni kararlı sürüm yok", row["status"])

    def test_mandatory_signed_app_release_surfaced_cleanly(self) -> None:
        mgr = MagicMock()
        mgr.current_version = "0.1.0"
        mgr.is_mandatory_restriction_active = True
        mgr.has_rollback_backup = True
        mgr.last_release_info = AppReleaseInfo(
            current_version="0.1.0",
            available_version="0.2.0",
            level="mandatory",
            update_available=True,
            signature_verified=True,
            notes_tr="Kritik güvenlik yaması",
        )
        row = inspect_yaver_app_component(mgr, allow_network=False)
        self.assertTrue(row["updatable"])
        self.assertTrue(row["mandatory"])
        self.assertTrue(row["has_backup"])
        self.assertEqual(row["available"], "0.2.0")
        self.assertIn("Zorunlu güvenlik", row["status"])

    def test_expired_gpg_key_blocks_signed_helper_update(self) -> None:
        fake_repo = {
            "repo_name": "yaver-local",
            "package_name": "yaver-linux-helpers",
            "ready": True,
            "package_installed": True,
            "package_version": "0.4.0-1",
            "snapper_configs": ["root"],
            "error_tr": "",
        }
        expired_gpg = {
            "ok": False,
            "status": "expired",
            "fingerprint_tail": "DEADBEEF",
            "expires_iso": "2026-01-01",
            "days_remaining": -30,
            "label_tr": "GPG anahtarının süresi dolmuş",
            "warning_tr": "Süre doldu",
        }
        with patch("yaver_linux.actions.native_alpm.helper_repository_status", return_value=fake_repo), \
             patch("yaver_linux.central_update_providers._pacman_repo_pkg_version", return_value="0.5.0-1"), \
             patch("yaver_linux.central_update_providers.check_gpg_key_health", return_value=expired_gpg):
            row = inspect_yaver_helpers_component(check_gpg=True)
            self.assertFalse(row["updatable"])
            self.assertIn("süresi dolmuş", row["status"])

    def test_component_updates_includes_all_four_central_components_first(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yaver-central-upd-") as td:
            prof = Path(td)
            svc = ComponentUpdates(prof, root=prof / "managed")
            rows = svc.refresh_installed_state(save=True)
            ids = [r["id"] for r in rows]
            self.assertEqual(ids[:4], ["yaver-app", "yaver-helpers", "yaver-muhafiz-erisim", "guardian-feeds"])
            for cid in CENTRAL_COMPONENT_IDS:
                row = next(r for r in rows if r["id"] == cid)
                self.assertTrue(row["central_managed"])
                self.assertTrue(row["source_label"])

    def test_developer_release_pipeline_bumps_in_isolated_copy_and_detects_changes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yaver-dev-pipe-") as td:
            fake_repo = Path(td)
            (fake_repo / "src" / "yaver_linux").mkdir(parents=True)
            (fake_repo / "packaging").mkdir(parents=True)
            (fake_repo / "pyproject.toml").write_text('[project]\nname = "yaver-linux"\nversion = "0.1.0"\n', encoding="utf-8")
            (fake_repo / "src" / "yaver_linux" / "__init__.py").write_text('__version__ = "0.1.0"\n', encoding="utf-8")
            (fake_repo / "packaging" / "PKGBUILD").write_text("pkgname=yaver-linux-helpers\npkgver=0.4.0\npkgrel=1\n", encoding="utf-8")

            b1 = bump_app_version(fake_repo, "0.2.0")
            self.assertEqual(b1["old_version"], "0.1.0")
            self.assertEqual(b1["new_version"], "0.2.0")
            self.assertIn('version = "0.2.0"', (fake_repo / "pyproject.toml").read_text(encoding="utf-8"))
            self.assertIn('__version__ = "0.2.0"', (fake_repo / "src" / "yaver_linux" / "__init__.py").read_text(encoding="utf-8"))

            b2 = bump_helper_pkgbuild(fake_repo, pkgver="0.5.0")
            self.assertEqual(b2["old"], "0.4.0-1")
            self.assertEqual(b2["new"], "0.5.0-1")
            b3 = bump_helper_pkgbuild(fake_repo, pkgrel="2")
            self.assertEqual(b3["new"], "0.5.0-2")

            with self.assertRaises(ValueError):
                bump_app_version(fake_repo, "0.2.0-beta1")

        det = detect_changed_components(ROOT)
        self.assertIn("changed_components", det)
        self.assertIsInstance(det["changed_components"], list)


if __name__ == "__main__":
    unittest.main()
