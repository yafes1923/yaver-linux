"""Focused regression tests for December 2 owner acceptance findings (Phase 4)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from yaver_linux.actions.admin_policy import AdminError, apply_admin_operation
from yaver_linux.actions.app_cleanup import (
    discover_related_installed_packages,
    verify_post_removal,
)
from yaver_linux.actions.cleanup import execute_cleanup, preview_cleanup
from yaver_linux.actions.package_policy import (
    assess_package_risk,
    make_review,
    package_result,
    request_valid,
)
from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan, RiskLevel, TrustBoundary
from yaver_linux.agent.policy import PermissionGate, should_bypass_redundant_root_approval
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.system_admin import SystemAdminService
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.operation_notifications import OperationEvent, build_operation_notification
from yaver_linux.safety_constitution import assess_step_constitution
from yaver_linux.security import Mode, PolicyError
from yaver_linux.system_events import _classify_os_event


class _FakeCompleted:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class TestSharedRiskBasedAuthorization(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="jarvis-auth-test-")
        self.audit_dir = Path(self.tmp.name) / "admin"
        self.admin = SystemAdminService(audit_dir=self.audit_dir)
        # Seed a real user-scope power_profile backup manifest
        op_dir = self.audit_dir / "backups" / "pwr-abc1234567"
        op_dir.mkdir(parents=True, exist_ok=True)
        (op_dir / "manifest.json").write_text(
            json.dumps({"op_id": "pwr-abc1234567", "op": "power_profile", "previous_profile": "performance", "new_profile": "balanced"}),
            encoding="utf-8",
        )
        self.registry = CapabilityRegistry()
        self.admin.register_capabilities(self.registry)
        self.gate = PermissionGate(self.registry, admin_service=self.admin)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_power_profile_rollback_no_redundant_confirmation_in_root(self) -> None:
        step = ActionPlanStep(
            step_id="s1",
            capability="admin.rollback",
            title_tr="Güç profilini geri al",
            params={"op_id": "pwr-abc1234567"},
        )
        plan = ExecutionPlan(
            plan_id="p-rb-1",
            title_tr="Güç profilini geri al",
            objective="rollback power profile",
            mode=Mode.ROOT.value,
            steps=(step,),
            max_risk=RiskLevel.MEDIUM,
            created_monotonic=time.monotonic(),
        )
        dec = self.gate.evaluate(plan, Mode.ROOT)
        self.assertTrue(dec.allowed)
        self.assertFalse(dec.requires_approval)

        # Shared policy helper used by Codex & Antigravity ACP/MCP must agree
        spec = self.registry.get("admin.rollback")
        verdict = assess_step_constitution("admin.rollback", {"op_id": "pwr-abc1234567"}, mode=Mode.ROOT)
        self.assertTrue(
            should_bypass_redundant_root_approval(
                "admin.rollback",
                {"op_id": "pwr-abc1234567"},
                mode=Mode.ROOT,
                verdict=verdict,
                spec=spec,
                admin_service=self.admin,
                allow_low_risk_root=True,
            )
        )

    def test_privileged_or_unknown_rollback_still_requires_approval(self) -> None:
        step = ActionPlanStep(
            step_id="s1",
            capability="admin.rollback",
            title_tr="Sistem drop-in geri al",
            params={"op_id": "drp-9999999999"},
        )
        plan = ExecutionPlan(
            plan_id="p-rb-2",
            title_tr="Sistem drop-in geri al",
            objective="rollback privileged dropin",
            mode=Mode.ROOT.value,
            steps=(step,),
            max_risk=RiskLevel.MEDIUM,
            created_monotonic=time.monotonic(),
        )
        dec = self.gate.evaluate(plan, Mode.ROOT)
        self.assertTrue(dec.allowed)
        self.assertTrue(dec.requires_approval)

        spec = self.registry.get("admin.rollback")
        verdict = assess_step_constitution("admin.rollback", {"op_id": "drp-9999999999"}, mode=Mode.ROOT)
        self.assertFalse(
            should_bypass_redundant_root_approval(
                "admin.rollback",
                {"op_id": "drp-9999999999"},
                mode=Mode.ROOT,
                verdict=verdict,
                spec=spec,
                admin_service=self.admin,
                allow_low_risk_root=True,
            )
        )

    def test_advice_mode_still_blocks_power_profile_rollback(self) -> None:
        step = ActionPlanStep(
            step_id="s1",
            capability="admin.rollback",
            title_tr="Güç profilini geri al",
            params={"op_id": "pwr-abc1234567"},
        )
        plan = ExecutionPlan(
            plan_id="p-rb-3",
            title_tr="Güç profilini geri al",
            objective="rollback power profile",
            mode=Mode.ADVICE.value,
            steps=(step,),
            max_risk=RiskLevel.MEDIUM,
            created_monotonic=time.monotonic(),
        )
        dec = self.gate.evaluate(plan, Mode.ADVICE)
        self.assertFalse(dec.allowed)


class TestOperationAwarePackageRisk(unittest.TestCase):
    def test_package_name_with_keyring_not_blocked_by_constitution(self) -> None:
        v = assess_step_constitution(
            "packages.prepare_uninstall",
            {"package": "python-proton-keyring-linux"},
            mode=Mode.ROOT,
        )
        self.assertEqual(v.decision, "allow")

    def test_credential_file_access_still_hard_denied(self) -> None:
        v1 = assess_step_constitution(
            "files.read_text",
            {"path": "~/.local/share/keyrings/login.keyring"},
            mode=Mode.ROOT,
        )
        self.assertEqual(v1.decision, "deny")
        self.assertEqual(v1.category, "privacy_credentials")

        # Even inside a package capability, a credential path is hard-denied
        v2 = assess_step_constitution(
            "packages.prepare_uninstall",
            {"package": "/home/user/.local/share/keyrings/default"},
            mode=Mode.ROOT,
        )
        self.assertEqual(v2.decision, "deny")
        self.assertEqual(v2.category, "privacy_credentials")

    def test_assess_package_risk_metadata_and_reverse_deps(self) -> None:
        # Ordinary orphan third-party plugin
        r_plugin = assess_package_risk(
            "python-proton-keyring-linux",
            operation="remove",
            metadata={"provides": [], "groups": []},
            required_by=[],
        )
        self.assertEqual(r_plugin["risk"], 2)
        self.assertFalse(r_plugin["blocked"])
        self.assertFalse(r_plugin["critical_system"])

        # Distribution signing keyring -> CRITICAL (risk 3)
        r_distro = assess_package_risk("archlinux-keyring", operation="remove")
        self.assertEqual(r_distro["risk"], 3)
        self.assertTrue(r_distro["critical_system"])

        # Secret service daemon -> CRITICAL (risk 3)
        r_secret = assess_package_risk(
            "kwallet",
            operation="remove",
            metadata={"provides": ["org.freedesktop.secrets"]},
            required_by=["plasma-workspace"],
        )
        self.assertEqual(r_secret["risk"], 3)
        self.assertTrue(r_secret["secret_service_provider"])
        self.assertIn("plasma-workspace", r_secret["critical_dependents"])

        # HoldPkg -> blocked
        r_hold = assess_package_risk("pacman", operation="remove", hold_pkgs=("pacman", "glibc"))
        self.assertTrue(r_hold["blocked"])
        self.assertEqual(r_hold["risk"], 3)


class TestCoherentApplicationRemoval(unittest.TestCase):
    def test_discover_related_packages_includes_family_orphan_and_preserves_unrelated_and_shared(self) -> None:
        qi_map = {
            "proton-vpn-daemon": (
                "Name : proton-vpn-daemon\nVersion : 0.14.2-1\n"
                "URL : https://github.com/ProtonVPN/proton-vpn-daemon\n"
                "Groups : None\nProvides : None\nRequired By : None\nInstalled Size : 1.00 MiB\n"
            ),
            "python-proton-keyring-linux": (
                "Name : python-proton-keyring-linux\nVersion : 0.2.3-1\n"
                "URL : https://github.com/ProtonVPN/python-proton-keyring-linux\n"
                "Groups : None\nProvides : None\nRequired By : None\nInstalled Size : 90.00 KiB\n"
            ),
            "python-proton-shared": (
                "Name : python-proton-shared\nVersion : 1.0-1\n"
                "URL : https://github.com/ProtonVPN/shared\n"
                "Groups : None\nProvides : None\nRequired By : unrelated-app\nInstalled Size : 50.00 KiB\n"
            ),
        }

        def fake_runner(argv, **_kw):
            if argv[:2] == ["/usr/bin/pacman", "-Qq"]:
                return _FakeCompleted(0, "proton-vpn-daemon\npython-proton-keyring-linux\npython-proton-shared\nlua54\nopencv\nunrelated-app\n")
            if argv[:2] == ["/usr/bin/pacman", "-Qdtq"]:
                return _FakeCompleted(0, "lua54\nopencv\npython-proton-keyring-linux\n")
            if argv[:2] == ["/usr/bin/pacman", "-Qi"]:
                pkg = argv[-1]
                return _FakeCompleted(0 if pkg in qi_map else 1, qi_map.get(pkg, ""))
            return _FakeCompleted(1, "")

        related = discover_related_installed_packages("proton-vpn-daemon", query="Proton VPN", runner=fake_runner)
        names = [r["name"] for r in related]
        self.assertEqual(names, ["python-proton-keyring-linux"])
        self.assertNotIn("python-proton-shared", names)
        self.assertNotIn("lua54", names)
        self.assertNotIn("opencv", names)

    def test_multi_package_remove_review_and_post_verification(self) -> None:
        pkgs = ["proton-vpn-daemon", "python-proton-keyring-linux"]
        request_valid("remove", pkgs[0], "Root", packages=pkgs)
        rev = make_review("remove", pkgs[0], "Root", [], packages=pkgs)
        self.assertEqual(rev["packages"], pkgs)

        # Single package review keeps legacy 6-key structure
        single_rev = make_review("remove", pkgs[0], "Root", [])
        self.assertNotIn("packages", single_rev)

        def fake_q(argv, **_kw):
            return _FakeCompleted(1, "")

        ver = verify_post_removal(pkgs[0], extra_packages=pkgs[1:], runner=fake_q)
        self.assertTrue(ver["fully_clean"])
        self.assertEqual(ver["remaining_targets"], [])


class TestGeneralSafeCleanup(unittest.TestCase):
    def test_preview_and_execute_user_caches_and_trash_in_isolated_home(self) -> None:
        with tempfile.TemporaryDirectory(prefix="jarvis-clean-home-") as tmp:
            home = Path(tmp)
            # Create safe cache dir, protected cache dir, and trash file
            pip_cache = home / ".cache" / "pip"
            pip_cache.mkdir(parents=True)
            (pip_cache / "wheel.bin").write_bytes(b"x" * 8192)
            jarvis_cache = home / ".cache" / "yaver-linux"
            jarvis_cache.mkdir(parents=True)
            (jarvis_cache / "keep.dat").write_bytes(b"y" * 2048)

            trash_files = home / ".local" / "share" / "Trash" / "files"
            trash_info = home / ".local" / "share" / "Trash" / "info"
            trash_files.mkdir(parents=True)
            trash_info.mkdir(parents=True)
            (trash_files / "old.tmp").write_bytes(b"z" * 4096)
            (trash_info / "old.tmp.trashinfo").write_text("[Trash Info]\n", encoding="utf-8")

            prev = preview_cleanup(
                ["app_caches", "trash"],
                cache_apps=["pip", "yaver-linux"],
                home=home,
            )
            self.assertTrue(prev["ok"])
            self.assertIn("trash", prev["irreversible_targets"])
            self.assertEqual(len(prev["items_by_target"]["app_caches"]["entries"]), 1)
            self.assertIn("yaver-linux", prev["items_by_target"]["app_caches"]["skipped"])
            self.assertGreaterEqual(prev["total_estimated_bytes"], 8192 + 4096)

            res = execute_cleanup(
                ["app_caches", "trash"],
                cache_apps=["pip", "yaver-linux"],
                home=home,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["verified"])
            self.assertFalse(pip_cache.exists())
            self.assertTrue(jarvis_cache.exists())  # Protected cache untouched!
            self.assertEqual(res["results"]["trash"]["remaining_items"], 0)
            self.assertGreaterEqual(res["total_reclaimed_bytes"], 8192 + 4096)

    def test_pacman_cache_keep_versions_validation_and_admin_policy(self) -> None:
        with self.assertRaises(PolicyError):
            preview_cleanup(["pacman_cache"], keep_versions=0)
        with tempfile.TemporaryDirectory(prefix="jarvis-fake-root-") as tmp:
            root = Path(tmp)
            with self.assertRaises(AdminError):
                apply_admin_operation(
                    {"op": "clean_pacman_cache", "op_id": "pc-123456", "mode": "Root", "keep_versions": 0},
                    root_prefix=root,
                    backup_base=root / "backups",
                )
            cache = root / "var" / "cache" / "pacman" / "pkg"
            cache.mkdir(parents=True)
            old_pkg = cache / "foo-1.0-1-x86_64.pkg.tar.zst"
            cur_pkg = cache / "foo-2.0-1-x86_64.pkg.tar.zst"
            old_pkg.write_bytes(b"a" * 16384)
            cur_pkg.write_bytes(b"b" * 16384)

            def fake_paccache(argv, **_kw):
                self.assertIn("-r", argv)
                self.assertIn("-k", argv)
                old_pkg.unlink()
                return _FakeCompleted(0, "==> finished: 1 packages removed (disk space saved: 16 KiB)\n")

            out = apply_admin_operation(
                {"op": "clean_pacman_cache", "op_id": "pc-123456", "mode": "Root", "keep_versions": 1},
                root_prefix=root,
                runner=fake_paccache,
                backup_base=root / "backups",
            )
            self.assertTrue(out["ok"])
            self.assertEqual(out["removed_files"], 1)
            self.assertEqual(out["reclaimed_bytes"], 16384)
            self.assertTrue(cur_pkg.exists())


class TestConsistentTimingsAndModesetClassification(unittest.TestCase):
    def test_distinguish_execution_time_from_total_verified_time(self) -> None:
        review = {
            "operation": "update",
            "package": "",
            "mode": "Root",
            "changes": [{"name": "uv", "old": "0.13.10-1.1", "new": "0.13.11-1.1", "source": "extra"}],
            "risk": 2,
        }
        res = package_result(
            review,
            {"ok": True, "native": True, "snapshot_id": 804, "limine_verified": True},
            {"uv": "0.13.11-1.1"},
            {"completed": True, "hook_failed": False, "warnings": [], "reboot": False},
            duration=4.1,
        )
        self.assertIn("İşlem süresi: 4.1 sn.", res["text"])
        self.assertEqual(res["execution_duration"], 4.1)

        notif = build_operation_notification(
            OperationEvent(
                op_id="op-804",
                kind="system_update",
                title="Sistem güncellemesi",
                phase="completed",
                state_label="Tamamlandı",
                summary=res["text"],
                details=res,
                duration_s=11.4,
            )
        )
        self.assertIn("toplam 11.4 sn", notif["markdown"])
        self.assertIn("Yürütme 4.1 sn · Toplam doğrulama 11.4 sn", notif["markdown"])

    def test_amdgpu_kwin_modeset_errors_never_classified_harmless(self) -> None:
        ev1 = _classify_os_event(
            "kernel",
            "",
            "amdgpu 0000:03:00.0: [drm] *ERROR* Unsupported screen format RA24 little-endian",
            "3",
        )
        self.assertEqual(ev1["group_key"], "display:gpu_modeset_error")
        self.assertTrue(ev1["needs_action"])
        self.assertNotEqual(ev1["severity"], "Bilgilendirme")

        ev2 = _classify_os_event(
            "kwin_wayland",
            "",
            "Modeset failed: Invalid argument",
            "3",
        )
        self.assertEqual(ev2["group_key"], "display:gpu_modeset_error")
        self.assertTrue(ev2["needs_action"])

        # Live read-only journal query check on this system (contains today's boot amdgpu/kwin modeset errors)
        sys_ops = SystemOpsService()
        jq = sys_ops.query_journal(scope="both", priority="err", lines=30)
        self.assertTrue(jq["ok"])
        if any("modeset failed" in ln.lower() or "unsupported screen format" in ln.lower() for ln in jq["lines"]):
            self.assertTrue(jq["diagnostic_cautions"])
            self.assertIn("zararsız sınıflandırılmamalıdır", jq["summary"])


if __name__ == "__main__":
    unittest.main()
