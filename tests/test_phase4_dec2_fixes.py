"""Focused regression tests for Dec 2 Phase 4 fixes:
- Global Root authorization simplification (safe cache cleanup, reversible admin, routine Polkit packages)
- Read-only privileged helper freshness detection
- News source URL transport & citations (>12 items + JSON size budgeting)
- OpenAI API /v1/responses HTTP 400 compatibility (explicit strict=False + schema sanitization)
- STT silence short-circuit & prompt-echo hallucination suppression
- Readable inline-code filtering for plain hardware/temperature values
"""
from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

from yaver_linux.actions.helper_status import inspect_helper
from yaver_linux.actions.native_alpm import digest
from yaver_linux.actions.package_policy import is_routine_polkit_package_review, make_review
from yaver_linux.actions.packages import PackageService
from yaver_linux.agent.codex_runtime import model_tool_payload
from yaver_linux.agent.contracts import RiskLevel
from yaver_linux.agent.policy import (
    is_routine_direct_root_operation,
    should_bypass_redundant_root_approval,
)
from yaver_linux.agent.runtime import collect_runtime_sources
from yaver_linux.agent.strategy_monitor import compact_record_data
from yaver_linux.audio.providers import FasterWhisperSTT
from yaver_linux.presentation import _is_genuine_inline_code
from yaver_linux.providers.openai_api import OpenAIProvider
from yaver_linux.security import Mode


class GlobalRootAuthorizationTests(unittest.TestCase):
    def test_safe_cache_cleanup_direct_while_trash_and_orphans_require_approval(self):
        self.assertTrue(is_routine_direct_root_operation("packages.execute_cleanup", {"targets": ["pacman_cache"], "keep_versions": 2}))
        self.assertTrue(is_routine_direct_root_operation("packages.execute_cleanup", {"targets": ["pacman_cache", "user_cache"], "keep_versions": 3}))
        self.assertFalse(is_routine_direct_root_operation("packages.execute_cleanup", {"targets": ["trash"], "keep_versions": 2}))
        self.assertFalse(is_routine_direct_root_operation("packages.execute_cleanup", {"targets": ["pacman_cache", "orphans"], "keep_versions": 2}))
        self.assertFalse(is_routine_direct_root_operation("packages.execute_cleanup", {"targets": ["pacman_cache"], "keep_versions": 1}))

    def test_reversible_non_critical_admin_direct_while_critical_and_permissions_require_approval(self):
        self.assertTrue(is_routine_direct_root_operation("admin.manage_service", {"unit": "cups.service", "action": "restart"}))
        self.assertFalse(is_routine_direct_root_operation("admin.manage_service", {"unit": "cups.service", "action": "disable"}))
        self.assertFalse(is_routine_direct_root_operation("admin.manage_service", {"unit": "sshd.service", "action": "restart"}))
        self.assertFalse(is_routine_direct_root_operation("admin.manage_service", {"unit": "polkit.service", "action": "restart"}))
        self.assertTrue(is_routine_direct_root_operation("admin.apply_dropin", {"unit": "cups.service"}))
        self.assertFalse(is_routine_direct_root_operation("admin.apply_dropin", {"unit": "systemd-journald.service"}))
        self.assertTrue(is_routine_direct_root_operation("admin.set_sysctl", {"key": "vm.swappiness", "value": "10"}))
        self.assertFalse(is_routine_direct_root_operation("admin.set_permissions", {"path": "/etc/foo"}))

        fake_admin = SimpleNamespace(
            inspect_rollback_target=lambda oid: (
                {"found": True, "reversible": True, "critical": False, "privileged": True, "low_risk_reversible": False, "risk": RiskLevel.MEDIUM}
                if oid == "op-rev-1"
                else {"found": True, "reversible": True, "critical": True, "privileged": True, "low_risk_reversible": False, "risk": RiskLevel.HIGH}
                if oid == "op-crit-1"
                else {"found": False, "reversible": False, "critical": False}
            )
        )
        self.assertTrue(is_routine_direct_root_operation("admin.rollback", {"op_id": "op-rev-1"}, admin_service=fake_admin))
        self.assertFalse(is_routine_direct_root_operation("admin.rollback", {"op_id": "op-crit-1"}, admin_service=fake_admin))
        self.assertFalse(is_routine_direct_root_operation("admin.rollback", {"op_id": "unknown"}, admin_service=fake_admin))

    def test_should_bypass_enforces_advice_mode_and_constitution(self):
        allow_v = SimpleNamespace(decision="allow", category="general")
        deny_v = SimpleNamespace(decision="deny", category="privacy_credentials")
        spec = SimpleNamespace(risk=RiskLevel.MEDIUM)
        self.assertTrue(should_bypass_redundant_root_approval(
            "packages.execute_cleanup", {"targets": ["pacman_cache"], "keep_versions": 2},
            mode=Mode.ROOT, verdict=allow_v, spec=spec, allow_low_risk_root=True,
        ))
        self.assertFalse(should_bypass_redundant_root_approval(
            "packages.execute_cleanup", {"targets": ["pacman_cache"], "keep_versions": 2},
            mode=Mode.ADVICE, verdict=allow_v, spec=spec, allow_low_risk_root=True,
        ))
        self.assertFalse(should_bypass_redundant_root_approval(
            "packages.execute_cleanup", {"targets": ["pacman_cache"], "keep_versions": 2},
            mode=Mode.ROOT, verdict=deny_v, spec=spec, allow_low_risk_root=True,
        ))

    def test_routine_polkit_package_review_boundaries(self):
        upd = make_review("update", "", "Root", [{"name": "linux", "old": "6.12", "new": "6.13", "source": "core", "operation": "install", "download": 100, "installed_size": 100, "identity": ""}])
        inst_ok = make_review("install", "htop", "Root", [{"name": "htop", "old": "", "new": "3.3", "source": "extra", "operation": "install", "download": 100, "installed_size": 100, "identity": ""}])
        inst_conflict = make_review("install", "htop", "Root", [
            {"name": "htop", "old": "", "new": "3.3", "source": "extra", "operation": "install", "download": 100, "installed_size": 100, "identity": ""},
            {"name": "other", "old": "1.0", "new": "", "source": "local", "operation": "remove", "download": 0, "installed_size": 100, "identity": ""},
        ])
        rem_ok = make_review("remove", "htop", "Root", [{"name": "htop", "old": "3.3", "new": "", "source": "local", "operation": "remove", "download": 0, "installed_size": 100, "identity": ""}])
        rem_crit = make_review("remove", "systemd", "Root", [{"name": "systemd", "old": "256", "new": "", "source": "local", "operation": "remove", "download": 0, "installed_size": 100, "identity": ""}])
        flatpak_user = dict(inst_ok, provider="flatpak", scope="user")

        self.assertTrue(is_routine_polkit_package_review(upd, mode_value="Root", backup_failed=False))
        self.assertFalse(is_routine_polkit_package_review(upd, mode_value="Root", backup_failed=True))
        self.assertFalse(is_routine_polkit_package_review(upd, mode_value="Sadece Öneri", backup_failed=False))
        self.assertTrue(is_routine_polkit_package_review(inst_ok, mode_value="Root"))
        self.assertFalse(is_routine_polkit_package_review(inst_conflict, mode_value="Root"))
        self.assertTrue(is_routine_polkit_package_review(rem_ok, mode_value="Root"))
        self.assertFalse(is_routine_polkit_package_review(rem_crit, mode_value="Root"))
        self.assertFalse(is_routine_polkit_package_review(flatpak_user, mode_value="Root"))


class HelperStatusAndTransportTests(unittest.TestCase):
    def test_helper_status_detects_outdated_module_read_only(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src" / "yaver_linux" / "actions"
            src_dir.mkdir(parents=True)
            (src_dir / "admin_policy.py").write_text("v = 2\n", encoding="utf-8")
            (src_dir / "privileged_admin.py").write_text("p = 1\n", encoding="utf-8")
            pol_src = root / "policy.xml"
            pol_src.write_text("<policy/>", encoding="utf-8")
            pol_dst = root / "installed.xml"
            pol_dst.write_text("<policy/>", encoding="utf-8")
            helper = root / "admin-helper"
            with ZipFile(helper, "w") as zf:
                zf.writestr("protocol-version", b"1")
                zf.writestr("jarvis_admin/admin_policy.py", b"v = 1\n")
                zf.writestr("jarvis_admin/privileged_admin.py", b"p = 1\n")
            helper.chmod(0o755)
            with patch("yaver_linux.actions.helper_status._trusted_root_file", return_value=True):
                st = inspect_helper(
                    "admin-helper",
                    helper_path=helper,
                    policy_path=pol_dst,
                    expected_policy_src=pol_src,
                    expected_protocol=b"1",
                    source_map={
                        "jarvis_admin/admin_policy.py": "src/yaver_linux/actions/admin_policy.py",
                        "jarvis_admin/privileged_admin.py": "src/yaver_linux/actions/privileged_admin.py",
                    },
                    repo_root=root,
                )
            self.assertTrue(st.installed and st.protocol_ok and st.policy_matches)
            self.assertFalse(st.up_to_date)
            self.assertEqual(st.changed_modules, ("admin_policy.py",))

    def test_news_source_urls_preserved_across_compact_record_and_payload(self):
        items = [
            {
                "title": f"Haber Başlığı {i}",
                "url": f"https://example{i}.org/haber-{i}",
                "source": f"Kaynak {i}",
                "published": "2026-12-02 07:00 TSİ",
                "provenance": "publisher_feed",
                "snippet": "A" * 300,
            }
            for i in range(15)
        ]
        compacted = compact_record_data({"ok": True, "items": items, "citations": items})
        self.assertIsInstance(compacted["items"], list)
        self.assertEqual(len(compacted["items"]), 15)
        target, seen = [], set()
        added = collect_runtime_sources(target, seen, compacted, "research.news_digest")
        self.assertTrue(added)
        self.assertEqual(len(target), 15)
        self.assertEqual(target[14]["url"], "https://example14.org/haber-14")

        payload = model_tool_payload("research.news_digest", {"ok": True, "items": items, "citations": items})
        self.assertEqual(len(payload["items"]), 15)
        self.assertLessEqual(len(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))), 6000)

    def test_openai_responses_tools_explicitly_set_strict_false(self):
        raw_tools = [{
            "type": "function",
            "function": {
                "name": "weather_forecast",
                "description": "Hava durumu",
                "parameters": {
                    "type": "object",
                    "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 16}},
                },
            },
        }]
        converted = OpenAIProvider._responses_tools(raw_tools)
        self.assertEqual(len(converted), 1)
        self.assertIs(converted[0]["strict"], False)
        self.assertEqual(converted[0]["name"], "weather_forecast")

    def test_stt_pre_silence_short_circuits_and_plain_values_skip_code_chips(self):
        stt = FasterWhisperSTT()
        stt.load = Mock()
        stt.model = Mock()
        # 1 second of near-zero digital silence (amplitude = 10 / 32768 -> RMS ~0.0003 < 0.0025)
        quiet_pcm = struct.pack("<" + "h" * 16000, *([10] * 16000))
        out = stt.transcribe(quiet_pcm, "/fake/model")
        self.assertEqual(out, "")
        stt.model.transcribe.assert_not_called()

        self.assertFalse(_is_genuine_inline_code("42-48 °C"))
        self.assertFalse(_is_genuine_inline_code("4,83 GiB"))
        self.assertTrue(_is_genuine_inline_code("systemctl restart cups.service"))


if __name__ == "__main__":
    unittest.main()
