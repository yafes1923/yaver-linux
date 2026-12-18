"""Isolated public-key inventory and real-time password-store evidence."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from yaver_linux import central_update_providers as updates
from yaver_linux.agent import realtime_guardian as rt
from yaver_linux.agent.guardian import GuardianService


class GpgAccessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = self.root / ".gnupg"
        self.store.mkdir()
        self.fence = self.root / "context.json"
        self.enterContext(patch.object(rt, "_AUTHORIZED_GPG_FENCE_FILE", self.fence))

    def test_public_check_isolated_and_cleaned_up(self):
        (self.store / "pubring.kbx").write_bytes(b"public fixture")
        (self.store / "secring.gpg").touch()
        scratch = []

        def run(cmd, *, env, **kwargs):
            path = Path(env["GNUPGHOME"])
            scratch.append(path)
            self.assertNotEqual(path, self.store)
            self.assertEqual([p.name for p in path.iterdir()], ["pubring.kbx"])
            self.assertIn("--no-autostart", cmd)
            self.assertFalse(self.fence.exists())
            raise OSError("test")

        with patch.dict(os.environ, GNUPGHOME=str(self.store)), patch.object(
            updates.subprocess, "run", side_effect=run
        ), patch.object(updates.shutil, "which", return_value="/usr/bin/gpg"):
            self.assertFalse(updates.check_gpg_key_health()["ok"])
        self.assertFalse(scratch[0].exists())

    def test_public_snapshot_rejects_links(self):
        target = self.store / "fixture"
        target.touch()
        link = self.store / "pubring.kbx"
        link.symlink_to(target)
        for _ in range(2):
            with self.assertRaises(OSError):
                updates._public_keybox_snapshot(self.store, self.root)
            link.unlink()
            link.hardlink_to(target)

    def test_stale_or_forged_context(self):
        rt.record_authorized_gpg_context(reason="test")
        self.assertTrue(rt.has_active_authorized_gpg_context())
        valid = json.loads(self.fence.read_text())
        for change in ({"issuer_start": "0"}, {"binary": [0, 0]}, {"expires_at": 0}, {"exe": "/usr/bin/gpg-fake"}):
            self.fence.write_text(json.dumps({**valid, **change}))
            self.assertFalse(rt.has_active_authorized_gpg_context())

    def test_no_ambient_gpg_authorization(self):
        self.assertFalse(rt._legit_store_daemon_running("gnupg"))
        for exe in ("/usr/bin/python", "/usr/bin/gpg (deleted)", "/tmp/gpg", "/usr/bin/gpg"):
            self.assertFalse(rt.is_legitimate_accessor("password_store", "gnupg", {
                "name": "gpg", "exe": exe, "exe_dev": 0, "exe_ino": 0,
            }))

    def test_sensitive_targets_survive_context(self):
        events = []
        mon = rt.RealtimeGuardianMonitor(on_finding=events.append)
        mon._wd_map[1] = dict(category="password_store", tag="gnupg", path=self.store,
                              label_tr="GPG", filenames=None)
        rt.record_authorized_gpg_context(reason="test")
        with patch.object(rt, "find_accessors_for_path", return_value=[]):
            mon._handle_inotify_event(1, rt.IN_OPEN, "secring.gpg")
            mon._handle_inotify_event(1, rt.IN_CREATE, "secret.key.tmp")
            mon._handle_inotify_event(1, rt.IN_CREATE, "unknown.key")
            mon._handle_inotify_event(1, rt.IN_CREATE, "gpg.conf")
        self.assertEqual(len(events), 4)
        self.assertTrue(all(not e["evidence"]["content_read"] for e in events))

    def test_only_matching_close_joins_notified_write(self):
        alerts = []
        svc = GuardianService(self.root / "rt", on_alert=lambda f, c: alerts.append(f))
        self.enterContext(patch("yaver_linux.agent.guardian.detect_active_workload", return_value={}))

        def send(index, name, exe=None):
            evidence = dict(tag="gnupg", target_name=name, target_dir=str(self.store),
                            event_mask=rt.IN_CREATE if exe else rt.IN_CLOSE_WRITE,
                            accessors=[dict(pid=index, exe=exe)] if exe else [])
            svc.ingest_realtime_finding(dict(id=f"test-{index}", rule_id="realtime_password_access",
                domain="security", severity="critical", title_tr="Test", measurements_tr="Test",
                evidence=evidence, created_at=f"2026-12-18T11:00:0{index}+00:00"))

        send(1, "secret.key", "/tmp/probe")
        send(2, "secret.key")
        self.assertEqual(len(alerts), 1)
        issue = svc.list_issues("active")[0]
        self.assertEqual(issue["evidence"]["accessors"][0]["pid"], 1)
        self.assertIn("anonymous_close_at", issue["evidence"])
        send(3, "other.key")
        send(4, "secret.key", "/tmp/other")
        self.assertEqual(len(alerts), 3)


    def test_inotify_text_does_not_claim_unobserved_origin(self):
        from yaver_linux.agent.guardian_alerts import enrich_issue_for_ui

        evidence = dict(tag="gnupg", event_mask=rt.IN_CREATE, target_name="trustdb.gpg")
        issue = dict(rule_id="realtime_password_access", domain="security", evidence=evidence)
        self.assertIn("belirlenemedi", enrich_issue_for_ui(issue)["what_happened_tr"])
        evidence["accessors"] = [{"exe": "/usr/bin/bash", "pid": 5}]
        self.assertIn("kesinleşmedi", enrich_issue_for_ui(issue)["what_happened_tr"])
