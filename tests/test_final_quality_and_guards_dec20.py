from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from yaver_linux import config_guard, desktop_notifications, workload_state
from yaver_linux.agent import guardian_access_client, guardian_scan_worker, realtime_guardian


class FinalQualityWorkloadAndGuardianTests(unittest.TestCase):
    def setUp(self) -> None:
        workload_state.reset_cache()

    def tearDown(self) -> None:
        workload_state.reset_cache()

    def test_post_game_cooldown_defers_heavy_then_resumes_cleanly(self) -> None:
        t = [1000.0]
        with (
            patch.object(workload_state.time, "monotonic", side_effect=lambda: t[0]),
            patch.object(workload_state, "read_gpu_busy_percent", return_value=10),
            patch.object(
                workload_state,
                "read_memory_pressure",
                return_value={"mem_available_mib": 9000.0, "psi_mem_some_avg10": 0.0, "memory_pressure": False},
            ),
            patch.object(workload_state, "_scan_proc_workloads", return_value=(["cs2"], [])),
        ):
            st1 = workload_state.detect_workload(force=True, cooldown_s=45.0)
            self.assertTrue(st1["gaming"])
            self.assertFalse(st1["cooldown_active"])
            self.assertTrue(st1["defer_heavy"])

        # Game ends: 10 seconds later cooldown is STILL active (prevents immediate thundering herd)
        t[0] = 1010.0
        with (
            patch.object(workload_state.time, "monotonic", side_effect=lambda: t[0]),
            patch.object(workload_state, "read_gpu_busy_percent", return_value=5),
            patch.object(
                workload_state,
                "read_memory_pressure",
                return_value={"mem_available_mib": 9000.0, "psi_mem_some_avg10": 0.0, "memory_pressure": False},
            ),
            patch.object(workload_state, "_scan_proc_workloads", return_value=([], [])),
        ):
            st2 = workload_state.detect_workload(force=True, cooldown_s=45.0)
            self.assertFalse(st2["gaming"])
            self.assertTrue(st2["cooldown_active"])
            self.assertTrue(st2["defer_heavy"])
            self.assertTrue(workload_state.is_gaming_or_cooldown_active(cooldown_s=15.0))

        # 50 seconds after game ended: cooldown finished, heavy jobs resume cleanly
        t[0] = 1060.0
        with (
            patch.object(workload_state.time, "monotonic", side_effect=lambda: t[0]),
            patch.object(workload_state, "read_gpu_busy_percent", return_value=5),
            patch.object(
                workload_state,
                "read_memory_pressure",
                return_value={"mem_available_mib": 9000.0, "psi_mem_some_avg10": 0.0, "memory_pressure": False},
            ),
            patch.object(workload_state, "_scan_proc_workloads", return_value=([], [])),
        ):
            st3 = workload_state.detect_workload(force=True, cooldown_s=45.0)
            self.assertFalse(st3["gaming"])
            self.assertFalse(st3["cooldown_active"])
            self.assertFalse(st3["defer_heavy"])

    def test_ambiguous_comm_names_not_unconditionally_in_game_list(self) -> None:
        self.assertNotIn("javaw", workload_state.GAME_PROCESS_NAMES)
        self.assertNotIn("reaper", workload_state.GAME_PROCESS_NAMES)
        self.assertIn("javaw", workload_state._AMBIGUOUS_GAME_COMMS)
        self.assertIn("reaper", workload_state._AMBIGUOUS_GAME_COMMS)

    def test_background_clamscan_aborts_when_gaming_starts(self) -> None:
        fake_proc = MagicMock()
        fake_proc.poll.return_value = None
        fake_proc.returncode = None
        fake_proc.communicate.side_effect = subprocess.TimeoutExpired(cmd=["clamscan"], timeout=1.5)
        fake_proc.wait.return_value = 0

        with tempfile.TemporaryDirectory() as td:
            db_dir = Path(td) / "db"
            db_dir.mkdir()
            (db_dir / "main.cvd").write_bytes(b"fake")
            sample = Path(td) / "a.bin"
            sample.write_bytes(b"hello")
            with (
                patch.object(guardian_scan_worker.shutil, "which", return_value="/usr/bin/clamscan"),
                patch.object(guardian_scan_worker.subprocess, "Popen", return_value=fake_proc),
                patch.object(
                    workload_state,
                    "detect_workload",
                    return_value={"gaming": True, "memory_pressure": False, "high_gpu_load": False},
                ),
            ):
                hits, aborted = guardian_scan_worker._run_clamscan_batch([sample], db_dir, background=True)
                self.assertTrue(aborted)
                self.assertEqual(hits, {})
                fake_proc.terminate.assert_called_once()

    def test_fanotify_upgraded_browser_allowed_but_gnupg_never_exempt_and_identity_recorded(self) -> None:
        ev_brave = {
            "kind": "open",
            "category": "browser_credentials",
            "label": "brave",
            "path": "/home/test/.config/BraveSoftware/Brave-Browser/Default/Cookies",
            "process": {
                "pid": 999999,
                "comm": "brave",
                "exe": "/opt/brave-bin/brave (deleted)",
                "uid": 1000,
                "start_ticks": 12345,
                "proc_start_epoch": 1700000000.0,
            },
        }
        fake_st = MagicMock(st_uid=0, st_mode=0o100755)
        # 1) Verified upgraded browser -> suppressed cleanly (no false alarm)
        with (
            patch.object(guardian_access_client, "expected_packages", return_value={"brave-bin"}),
            patch.object(guardian_access_client.os, "stat", return_value=fake_st),
            patch.object(guardian_access_client.os.path, "realpath", return_value="/opt/brave-bin/brave"),
        ):
            res = guardian_access_client.evaluate_event(
                ev_brave,
                owner_fn=lambda _p: "brave-bin",
                upgraded_check_fn=lambda _proc, _exe: True,
            )
            self.assertIsNone(res)

        # 2) Unverified deleted browser -> emits finding WITH start_ticks & proc_start_epoch for reconciliation
        with (
            patch.object(guardian_access_client, "expected_packages", return_value={"brave-bin"}),
            patch.object(guardian_access_client.os, "stat", return_value=fake_st),
            patch.object(guardian_access_client.os.path, "realpath", return_value="/opt/brave-bin/brave"),
        ):
            finding = guardian_access_client.evaluate_event(
                ev_brave,
                owner_fn=lambda _p: "brave-bin",
                upgraded_check_fn=lambda _proc, _exe: False,
            )
            self.assertIsNotNone(finding)
            acc = finding["evidence"]["accessors"][0]
            self.assertEqual(acc["start_ticks"], 12345)
            self.assertEqual(acc["proc_start_epoch"], 1700000000.0)

            # And reconcile_superseded_deleted_accessor recognizes fanotify browser_credentials category
            finding["first_seen"] = "2023-11-14T22:20:00+00:00"  # > 1700000000
            ok_rec, _reason = realtime_guardian.reconcile_superseded_deleted_accessor(
                finding,
                package_owner_fn=lambda _p: "brave-bin",
                package_changes_fn=lambda _pkg: [1700000100.0],
                alive_fn=lambda _pid, _ticks: False,
                stat_fn=lambda _p: fake_st,
                realpath_fn=lambda _p: "/opt/brave-bin/brave",
            )
            self.assertTrue(ok_rec)

        # 3) GnuPG deleted binary is NEVER exempted even if upgraded_check_fn returns True
        ev_gpg = {
            "kind": "open",
            "category": "password_store",
            "label": "gnupg",
            "path": "/home/test/.gnupg/private-keys-v1.d/test.key",
            "process": {
                "pid": 999998,
                "comm": "gpg-agent",
                "exe": "/usr/bin/gpg-agent (deleted)",
                "uid": 1000,
            },
        }
        with patch.object(guardian_access_client, "expected_packages", return_value={"gnupg"}):
            res_gpg = guardian_access_client.evaluate_event(
                ev_gpg,
                owner_fn=lambda _p: "gnupg",
                upgraded_check_fn=lambda _proc, _exe: True,
            )
            self.assertIsNotNone(res_gpg)

    def test_desktop_side_effects_env_vars_consistent_across_modules(self) -> None:
        with patch.dict(os.environ, {"YAVER_NO_DESKTOP_SIDE_EFFECTS": "1"}, clear=False):
            self.assertFalse(desktop_notifications.desktop_side_effects_allowed())
            self.assertTrue(config_guard._in_test_or_isolated_context())
        with patch.dict(os.environ, {"YAVER_DESKTOP_SIDE_EFFECTS": "0"}, clear=False):
            self.assertFalse(desktop_notifications.desktop_side_effects_allowed())
            self.assertTrue(config_guard._in_test_or_isolated_context())

    def test_release_workflow_loops_bash_n_and_uses_heredoc_for_notes(self) -> None:
        wf = Path(".").resolve() / ".github" / "workflows" / "release.yml"
        text = wf.read_text(encoding="utf-8")
        self.assertIn('for script in yaver kur.sh kaldir.sh install.sh uninstall.sh lib_yaver_paths.sh; do', text)
        self.assertIn('bash -n "$script"', text)
        self.assertIn('RELEASE_NOTES_TR<<', text)

    def test_read_only_user_request_never_triggers_unfounded_access_claim(self) -> None:
        from yaver_linux.agent.continuation import unfounded_access_claim, collect_open_criteria
        from types import SimpleNamespace

        ans = "Sistem ve kullanıcı kapsamında başarısız systemd servisi bulunmuyor. Kontrol salt okunur yapıldı; hiçbir değişiklik yapılmadı."
        prompt = "Sistemimdeki bellek/disk kullanımını salt-okunur olarak kontrol edip kısa Türkçe özet ver. Hiçbir değişiklik yapma."
        self.assertFalse(unfounded_access_claim(ans, [], prompt))
        self.assertTrue(unfounded_access_claim("Yazma yetkim yok, salt okunur olduğu için dosya yazılamadı.", [], "rapor.md dosyasını oluştur."))

        # Non-image report with verify_preview_images expected_count=0 error does not lock continuation
        bad_prev = SimpleNamespace(
            capability="browser.verify_preview_images",
            ok=False,
            verified=False,
            summary_tr="Parametre doğrulama hatası (browser.verify_preview_images): browser.verify_preview_images.expected_count: en az 1 olmalı.",
        )
        crit, _, _ = collect_open_criteria(
            "Raporlar hazır.",
            [bad_prev],
            [],
            [],
            "Btrfs anlık görüntülerini araştırıp rapor.md ve rapor.html yaz.",
        )
        self.assertFalse(any(c.key == "preview" for c in crit))

    def test_legacy_brave_upgrade_reconciles_fail_closed_with_inode_proof_but_rejects_missing_inode_or_grep(self) -> None:
        fake_st = MagicMock(st_uid=0, st_mode=0o100755)
        # 1) Legacy record matching real Brave PID 3433 (start_ticks + exe_dev + exe_ino, no proc_start_epoch)
        legacy_brave = {
            "rule_id": "realtime_cookie_access",
            "first_seen": "2026-12-20T07:36:26.466481+00:00",
            "evidence": {
                "category": "browser_cookies",
                "tag": "brave",
                "accessors": [{
                    "pid": 3433, "name": "brave", "exe": "/opt/brave-bin/brave (deleted)",
                    "start_ticks": 2362, "exe_dev": 39, "exe_ino": 1650935,
                }],
            },
        }
        # Upgrade happened 2 seconds before first_seen (10:36:24 TSİ == 07:36:24 UTC)
        from datetime import datetime
        upg_ts = datetime.fromisoformat("2026-12-20T07:36:24+00:00").timestamp()
        ok, reason = realtime_guardian.reconcile_superseded_deleted_accessor(
            legacy_brave,
            package_owner_fn=lambda _p: "brave-bin",
            package_changes_fn=lambda _pkg: [upg_ts],
            alive_fn=lambda _pid, _ticks: False,
            stat_fn=lambda _p: fake_st,
            realpath_fn=lambda _p: "/opt/brave-bin/brave",
        )
        self.assertTrue(ok, reason)
        self.assertIn("brave-bin", reason)

        # 2) Same legacy record WITHOUT exe_dev/exe_ino MUST still fail-closed
        no_inode = {
            **legacy_brave,
            "evidence": {
                "category": "browser_cookies", "tag": "brave",
                "accessors": [{"pid": 3433, "name": "brave", "exe": "/opt/brave-bin/brave (deleted)", "start_ticks": 2362}],
            },
        }
        ok2, _ = realtime_guardian.reconcile_superseded_deleted_accessor(
            no_inode,
            package_owner_fn=lambda _p: "brave-bin",
            package_changes_fn=lambda _pkg: [upg_ts],
            alive_fn=lambda _pid, _ticks: False,
            stat_fn=lambda _p: fake_st,
            realpath_fn=lambda _p: "/opt/brave-bin/brave",
        )
        self.assertFalse(ok2)

        # 3) Real third-party reader (grep reading kwallet) MUST NEVER be auto-resolved
        grep_issue = {
            "rule_id": "realtime_password_access",
            "first_seen": "2026-12-19T15:08:23+00:00",
            "evidence": {
                "category": "password_store", "tag": "kwallet",
                "accessors": [{"pid": 22445, "name": "grep", "exe": "/usr/bin/grep", "package": "grep"}],
            },
        }
        ok3, _ = realtime_guardian.reconcile_superseded_deleted_accessor(grep_issue)
        self.assertFalse(ok3)

    def test_guardian_feeds_picks_newest_real_timestamp_over_stale_bulk_update(self) -> None:
        from yaver_linux.agent.guardian_feeds import GuardianFeedManager
        import json

        with tempfile.TemporaryDirectory() as td:
            fm = GuardianFeedManager(Path(td))
            st = fm.get_state_raw()
            st["last_bulk_update"] = {"finished_at": "2026-12-15T19:23:45+00:00"}
            st["last_success_at"] = "2026-12-20T15:36:56+00:00"
            fm.state_file.write_text(json.dumps(st), encoding="utf-8")
            got = fm.get_state()
            self.assertTrue(got["last_security_update_tr"].startswith("20.12.2026"), got["last_security_update_tr"])

    def test_access_event_client_fresh_profile_skips_day_old_backlog_but_keeps_live_events(self) -> None:
        import json, time
        with tempfile.TemporaryDirectory() as td:
            sf = Path(td) / "guardian-access.last"
            seen: list[dict] = []
            cli = guardian_access_client.AccessEventClient(
                on_finding=lambda f: seen.append(f),
                socket_path=Path(td) / "no.sock",
                evaluate=lambda ev: {"id": "f1", "ev": ev},
                state_file=sf,
            )
            # 1 day old backlog event is skipped on fresh profile
            cli.handle_line(json.dumps({"kind": "open", "time": time.time() - 86400.0, "path": "/x"}))
            self.assertEqual(len(seen), 0)
            # Live event right now IS captured immediately
            cli.handle_line(json.dumps({"kind": "open", "time": time.time(), "path": "/x"}))
            self.assertEqual(len(seen), 1)

    def test_coverage_scanner_does_not_double_nest_actions_directory(self) -> None:
        from yaver_linux.agent.coverage_scanner import refresh_extended_coverage_cache
        with tempfile.TemporaryDirectory() as td:
            act = Path(td) / "actions"
            act.mkdir()
            res = refresh_extended_coverage_cache(act, force=True, allow_network=False)
            self.assertTrue((act / "extended-coverage.json").is_file(), res)
            self.assertFalse((act / "actions" / "extended-coverage.json").exists())


if __name__ == "__main__":
    unittest.main()
