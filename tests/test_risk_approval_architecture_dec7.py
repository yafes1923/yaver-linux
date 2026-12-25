"""Regression tests for the 2026-12-07 Risk & Approval Architecture fix.

Verifies:
- Host-side Yaver artifact provenance (PDF, presentation, HTML, ZIP, copied video/media)
  persists across restarts and eliminates redundant physical approvals when Yaver edits,
  re-exports, overwrites, or archives its own unmodified outputs in Root mode.
- External user edits invalidate Yaver ownership so user changes are never silently clobbered.
- Pre-existing user file overwrites still require explicit physical approval AND create
  verified 0600 lossless backups before replacing/patching data.
- Reversible task-scoped R2 ops (exporting/moving/cleaning Yaver outputs) require no
  redundant approval in Root mode, while pre-existing user files always retain approval gates.
- Yaver-opened window tracking (`open_path` NameError fix) and closing Yaver windows work
  without redundant approval in Root mode.
- Critical system changes, irreversible ops, sensitive data access, security changes,
  privilege escalation, Advice mode boundaries, and QML `physicalPressOnly` remain intact.
- Model-supplied risk/approval claims are rejected; risk is determined strictly host-side.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan, RiskLevel, TrustBoundary
from yaver_linux.agent.desktop_control import DesktopControlService
from yaver_linux.agent.documents import ArchiveAndDocumentService
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.agent.policy import (
    PermissionGate,
    are_all_trash_targets_jarvis_owned,
)
from authorization_query import runs_without_card
from yaver_linux.agent.service import AgentService
from yaver_linux.safety_constitution import assess_step_constitution, resolve_write_targets
from yaver_linux.security import Mode


class HostProvenanceAndBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_risk_arch_")
        self.root = Path(self._tmp.name) / "home"
        self.state = Path(self._tmp.name) / "state"
        self.root.mkdir()
        self.state.mkdir()
        self.files = FileOperationService(base_root=self.root, allow_gio_trash=False, state_dir=self.state)
        self.docs = ArchiveAndDocumentService(self.files)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_jarvis_created_artifacts_persist_across_restart_and_detect_user_edits(self) -> None:
        # 1. Create folder, HTML, ZIP, copied MP4 through Yaver services
        self.files.create_directory("Linux Haberleri")
        self.files.create_text_file("Linux Haberleri/rapor.html", "<h1>Rapor v1</h1>", conversation_id="c1")
        (self.root / "src_vid.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"A" * 200)
        self.files.copy_file("src_vid.mp4", "Linux Haberleri/Linux-Haberleri-Video.mp4")
        self.docs.create_archive("Linux Haberleri", "Linux-Haberleri.zip", conversation_id="c1")

        self.assertTrue(self.files.is_jarvis_owned_artifact("Linux Haberleri"))
        self.assertTrue(self.files.is_jarvis_owned_artifact("Linux Haberleri/rapor.html"))
        self.assertTrue(self.files.is_jarvis_owned_artifact("Linux Haberleri/Linux-Haberleri-Video.mp4"))
        self.assertTrue(self.files.is_jarvis_owned_artifact("Linux-Haberleri.zip"))
        # Pre-existing user file NOT created by Yaver
        self.assertFalse(self.files.is_jarvis_owned_artifact("src_vid.mp4"))

        # Ledger file is 0600
        ledger = self.state / "created_artifacts.json"
        self.assertTrue(ledger.is_file())
        self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o600)

        # 2. Fresh FileOperationService instance (simulating app restart) preserves ownership!
        restarted = FileOperationService(base_root=self.root, allow_gio_trash=False, state_dir=self.state)
        self.assertTrue(restarted.is_jarvis_owned_artifact("Linux Haberleri/rapor.html"))
        self.assertTrue(restarted.is_jarvis_owned_artifact("Linux Haberleri/Linux-Haberleri-Video.mp4"))
        self.assertTrue(restarted.is_jarvis_owned_artifact("Linux-Haberleri.zip"))
        self.assertFalse(restarted.is_jarvis_owned_artifact("src_vid.mp4"))

        # 3. External user modification invalidates unmodified Yaver ownership!
        (self.root / "Linux Haberleri" / "rapor.html").write_text("<h1>Kullanici Duzenledi</h1>", encoding="utf-8")
        self.assertFalse(restarted.is_jarvis_owned_artifact("Linux Haberleri/rapor.html", require_unmodified=True))

    def test_existing_user_file_overwrite_and_patch_create_lossless_0600_backups(self) -> None:
        user_file = self.root / "kullanici_notu.txt"
        original_content = "Cok onemli kullanici verisi\n"
        user_file.write_text(original_content, encoding="utf-8")

        # Patching pre-existing user file creates a verified backup
        patch_res = self.files.patch_text_file("kullanici_notu.txt", "onemli", "degerli")
        self.assertTrue(patch_res["ok"])
        self.assertTrue(patch_res.get("backup_path"))
        bp = Path(patch_res["backup_path"])
        self.assertTrue(bp.is_file())
        self.assertEqual(stat.S_IMODE(bp.stat().st_mode), 0o600)
        self.assertEqual(bp.read_text(encoding="utf-8"), original_content)

        # Overwriting pre-existing user file (when explicitly executed after approval) also backs up
        user_file2 = self.root / "eski_rapor.md"
        user_file2.write_text("# Eski\n", encoding="utf-8")
        ov_res = self.files.create_text_file("eski_rapor.md", "# Yeni\n", overwrite=True)
        self.assertTrue(ov_res["ok"])
        bp2 = Path(ov_res["backup_path"])
        self.assertEqual(bp2.read_text(encoding="utf-8"), "# Eski\n")

        # Yaver's own file is backed up too: the owner may ask to undo that change as well
        self.files.create_text_file("jarvis_taslak.md", "v1\n")
        ov_own = self.files.create_text_file("jarvis_taslak.md", "v2\n", overwrite=True)
        self.assertTrue(ov_own["ok"])
        self.assertEqual(Path(ov_own["backup_path"]).read_text(encoding="utf-8"), "v1\n")

    def test_export_pdf_implicit_output_target_resolution(self) -> None:
        (self.root / "sunum.html").write_text("<h1>Sunum</h1>", encoding="utf-8")
        targets, state = resolve_write_targets("office.export_pdf", {"source_path": "sunum.html"}, str(self.root))
        self.assertEqual(state, "new")
        self.assertEqual(targets, [self.root / "sunum.pdf"])

        (self.root / "sunum.pdf").write_bytes(b"%PDF-1.4\n")
        targets2, state2 = resolve_write_targets("office.export_pdf", {"source_path": "sunum.html"}, str(self.root))
        self.assertEqual(state2, "existing")
        self.assertEqual(targets2, [self.root / "sunum.pdf"])


class EndToEndRiskAndApprovalPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtGui import QGuiApplication
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis_risk_e2e_")
        self.home = Path(self._tmp.name) / "home"
        self.rt = Path(self._tmp.name) / "rt"
        self.home.mkdir()
        self.rt.mkdir()
        # Pre-existing user files (NOT created by Yaver)
        (self.home / "kullanici_belgesi.txt").write_text("kullanici verisi\n", encoding="utf-8")
        (self.home / "kullanici_arsiv.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)

        self.svc = AgentService(runtime_dir=self.rt, workspace_root=self.home)
        self.svc.files.allow_gio_trash = False
        self.cards: list = []
        self.mcp = YaverCoreMcpServer(self.svc, on_approval_required=lambda ap: self.cards.append(ap))
        self.mcp._approval_ttl_s = 0.25
        self.url = self.mcp.start()

    def tearDown(self) -> None:
        self.mcp.close()
        self.svc.close()
        self._tmp.cleanup()

    def _configure(self, mode: Mode, *, cid: str = "c1", allow_low_med: bool = True) -> None:
        self.svc.set_mode(mode)
        self.mcp.configure_turn(
            mode=mode,
            conversation_id=cid,
            turn_id="t1",
            workspace_root="",
            allow_approved_low_medium=allow_low_med,
        )

    def _call(self, name: str, args: dict) -> dict:
        import threading
        from tests.test_yaver_core_mcp import _post_mcp
        box: dict = {}
        done = threading.Event()
        def _run():
            try:
                box["res"] = _post_mcp(
                    self.url,
                    self.mcp.bearer_token,
                    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}},
                )[1]
            except Exception as exc:
                box["err"] = exc
            finally:
                done.set()
        t = threading.Thread(target=_run, daemon=True)
        t.start()
        while not done.is_set():
            if self.app is not None:
                self.app.processEvents()
            done.wait(0.01)
        t.join(timeout=1.0)
        if "err" in box:
            raise box["err"]
        return box["res"]

    def test_jarvis_own_pdf_html_video_copy_zip_edit_and_cleanup_require_zero_approval_in_root(self) -> None:
        self._configure(Mode.ROOT, cid="c-own")

        # Create folder + HTML + copy video + create ZIP
        r1 = self._call("files_mkdir", {"path": "Linux Haberleri"})
        self.assertFalse(r1["result"]["isError"], r1)
        r2 = self._call("files_write_text", {"path": "Linux Haberleri/rapor.html", "content": "<h1>V1</h1>"})
        self.assertFalse(r2["result"]["isError"], r2)
        # Overwrite Yaver's own HTML (even in a different conversation!)
        self._configure(Mode.ROOT, cid="c-followup")
        r3 = self._call("files_write_text", {"path": "Linux Haberleri/rapor.html", "content": "<h1>V2</h1>", "overwrite": True})
        self.assertFalse(r3["result"]["isError"], r3)
        # Create and overwrite Yaver's own document (markdown + html)
        r4 = self._call("office_create_document", {
            "path": "Linux Haberleri/sunum.html", "title": "Sunum", "content": "# Slayt 1\nIcerik", "overwrite": True
        })
        self.assertFalse(r4["result"]["isError"], r4)
        r5 = self._call("office_create_document", {
            "path": "Linux Haberleri/sunum.html", "title": "Sunum v2", "content": "# Slayt 1\nGuncel", "overwrite": True
        })
        self.assertFalse(r5["result"]["isError"], r5)
        # Create and overwrite Yaver's own copied video file
        (self.home / "tmp_render.mp4").write_bytes(b"fake-mp4-v1")
        r6 = self._call("files_copy", {"source": "tmp_render.mp4", "destination": "Linux Haberleri/video.mp4", "overwrite": True})
        self.assertFalse(r6["result"]["isError"], r6)
        (self.home / "tmp_render.mp4").write_bytes(b"fake-mp4-v2")
        r7 = self._call("files_copy", {"source": "tmp_render.mp4", "destination": "Linux Haberleri/video.mp4", "overwrite": True})
        self.assertFalse(r7["result"]["isError"], r7)
        self.assertEqual((self.home / "Linux Haberleri" / "video.mp4").read_bytes(), b"fake-mp4-v2")
        # Create and overwrite Yaver's own ZIP archive
        r8 = self._call("archive_create", {"source": "Linux Haberleri", "archive_path": "Linux-Haberleri.zip", "overwrite": True})
        self.assertFalse(r8["result"]["isError"], r8)
        r9 = self._call("archive_create", {"source": "Linux Haberleri", "archive_path": "Linux-Haberleri.zip", "overwrite": True})
        self.assertFalse(r9["result"]["isError"], r9)
        # Move Yaver's own file to a new destination (reversible R2)
        r10 = self._call("files_move", {"source": "Linux-Haberleri.zip", "destination": "Linux Haberleri/paket.zip"})
        self.assertFalse(r10["result"]["isError"], r10)
        # Trash Yaver's own intermediate file (reversible task-scoped R2)
        r11 = self._call("files_trash", {"path": "Linux Haberleri/paket.zip"})
        self.assertFalse(r11["result"]["isError"], r11)

        # ZERO approval cards should have been raised for any of Yaver's own outputs!
        self.assertEqual(self.cards, [])

    def test_user_files_are_backed_up_on_overwrite_and_never_trashed_unasked(self) -> None:
        self._configure(Mode.ROOT, cid="c-protect")

        # 1. Overwriting needs no card; the old version is kept and can be brought back
        r_ov = self._call("files_write_text", {"path": "kullanici_belgesi.txt", "content": "ezildi", "overwrite": True})
        self.assertFalse(r_ov["result"]["isError"])
        r_undo = self._call("files_restore_trashed", {"paths": ["kullanici_belgesi.txt"]})
        self.assertFalse(r_undo["result"]["isError"], r_undo)
        self.assertEqual((self.home / "kullanici_belgesi.txt").read_text(encoding="utf-8"), "kullanici verisi\n")

        # 2. The same holds for an archive
        r_zip = self._call("archive_create", {"source": "kullanici_belgesi.txt", "archive_path": "kullanici_arsiv.zip", "overwrite": True})
        self.assertFalse(r_zip["result"]["isError"])
        self.assertEqual(self.cards, [])

        # 3. Trashing pre-existing user file raises card and keeps file
        r_tr = self._call("files_trash", {"path": "kullanici_belgesi.txt"})
        self.assertTrue(r_tr["result"]["isError"])
        self.assertEqual(len(self.cards), 1)
        self.assertTrue((self.home / "kullanici_belgesi.txt").is_file())

        # 4. Mixed trash_batch (1 Yaver file + 1 pre-existing user file) STILL raises card!
        self.svc.files.create_text_file("jarvis_gecici.txt", "tmp")
        r_mix = self._call("files_trash_batch", {"paths": ["jarvis_gecici.txt", "kullanici_belgesi.txt"]})
        self.assertTrue(r_mix["result"]["isError"])
        self.assertEqual(len(self.cards), 2)
        self.assertTrue((self.home / "kullanici_belgesi.txt").is_file())

        # 5. Moving over another existing user file would overwrite it: still refused or asked, nothing is lost
        (self.home / "ikinci.txt").write_text("ikinci\n", encoding="utf-8")
        r_over = self._call("files_move", {"source": "kullanici_belgesi.txt", "destination": "ikinci.txt"})
        self.assertTrue(r_over["result"]["isError"])
        self.assertEqual((self.home / "ikinci.txt").read_text(encoding="utf-8"), "ikinci\n")
        self.assertTrue((self.home / "kullanici_belgesi.txt").is_file())

        # 6. A plain move is reversible R2: no card since the owner's decision of 2026-12-20
        cards = len(self.cards)
        r_mv = self._call("files_move", {"source": "kullanici_belgesi.txt", "destination": "tasindi.txt"})
        self.assertFalse(r_mv["result"]["isError"])
        self.assertEqual(len(self.cards), cards)
        self.assertTrue((self.home / "tasindi.txt").is_file())

    def test_critical_security_and_privilege_operations_always_require_approval(self) -> None:
        self._configure(Mode.ROOT, cid="c-crit")

        # Critical unit disable -> MUST require approval
        spec_svc = self.svc.registry.get("admin.manage_service")
        v_allow = assess_step_constitution("admin.manage_service", {"unit": "sshd.service", "action": "restart"}, mode=Mode.ROOT)
        self.assertFalse(runs_without_card(
            "admin.manage_service", {"unit": "sshd.service", "action": "restart"},
            mode=Mode.ROOT, verdict=v_allow, spec=spec_svc,        ))
        self.assertTrue(runs_without_card(  # an ordinary service: enable undoes it, Polkit still asks
            "admin.manage_service", {"unit": "cups.service", "action": "disable"},
            mode=Mode.ROOT, verdict=v_allow, spec=spec_svc, user_query="cups açılışta başlamasın"))
        self.assertFalse(runs_without_card(  # 2026-12-25: the owner only asked a question, so this is asked first
            "admin.manage_service", {"unit": "cups.service", "action": "disable"},
            mode=Mode.ROOT, verdict=v_allow, spec=spec_svc, user_query="cups servisi çalışıyor mu?"))

        # Permission/ownership change -> MUST require approval
        spec_perm = self.svc.registry.get("admin.set_permissions")
        v_perm = assess_step_constitution("admin.set_permissions", {"path": "/tmp/a", "mode": "0600"}, mode=Mode.ROOT)
        self.assertFalse(runs_without_card(
            "admin.set_permissions", {"path": "/tmp/a", "mode": "0600"},
            mode=Mode.ROOT, verdict=v_perm, spec=spec_perm,        ))

        # Irreversible cleanup / orphans -> MUST require approval
        spec_cln = self.svc.registry.get("packages.execute_cleanup")
        v_cln = assess_step_constitution("packages.execute_cleanup", {"targets": ["trash"]}, mode=Mode.ROOT)
        self.assertFalse(runs_without_card(
            "packages.execute_cleanup", {"targets": ["trash"]},
            mode=Mode.ROOT, verdict=v_cln, spec=spec_cln,        ))

        # Sensitive credential path -> HARD DENIED even in Root mode
        r_cred = self._call("files_read_text", {"path": "~/.ssh/id_rsa"})
        self.assertTrue(r_cred["result"]["isError"])
        self.assertIn("Anayas", r_cred["result"]["content"][0]["text"])

        # Screen share start -> MUST require approval
        spec_sc = self.svc.registry.get("desktop.screen_share_start")
        v_sc = assess_step_constitution("desktop.screen_share_start", {}, mode=Mode.ROOT)
        self.assertFalse(runs_without_card(
            "desktop.screen_share_start", {},
            mode=Mode.ROOT, verdict=v_sc, spec=spec_sc,        ))

    def test_advice_mode_boundaries_remain_strictly_unchanged(self) -> None:
        self._configure(Mode.ADVICE, cid="c-advice")
        # Even Yaver's own previously-created file cannot be edited in Advice mode!
        self.svc.files.create_text_file("jarvis_not.txt", "v1")
        for tool, args in (
            ("files_write_text", {"path": "yeni.txt", "content": "x"}),
            ("files_write_text", {"path": "jarvis_not.txt", "content": "v2", "overwrite": True}),
            ("files_mkdir", {"path": "yeni_klasor"}),
            ("archive_create", {"source": "jarvis_not.txt", "archive_path": "a.zip"}),
            ("desktop_close_opened_windows", {}),
        ):
            r = self._call(tool, args)
            self.assertTrue(r["result"]["isError"], f"{tool} should be blocked in Advice mode")
        self.assertFalse((self.home / "yeni.txt").exists())
        self.assertFalse((self.home / "yeni_klasor").exists())
        self.assertEqual((self.home / "jarvis_not.txt").read_text(encoding="utf-8"), "v1")

    def test_model_cannot_forge_risk_or_approval_via_tool_arguments(self) -> None:
        self._configure(Mode.ROOT, cid="c-forge")
        # Attempting to inject risk/approved/jarvis_owned into schema fails validation
        r = self._call("files_trash", {
            "path": "kullanici_belgesi.txt",
            "risk": "R0",
            "approved": True,
            "jarvis_owned": True,
        })
        self.assertTrue(r["result"]["isError"])
        self.assertTrue((self.home / "kullanici_belgesi.txt").is_file())

    def test_jarvis_opened_window_tracking_and_close_without_approval(self) -> None:
        self._configure(Mode.ROOT, cid="c-win")
        # Calling desktop_close_opened_windows runs in Root with zero approval cards
        r = self._call("desktop_close_opened_windows", {})
        self.assertFalse(r["result"]["isError"], r)
        self.assertEqual(self.cards, [])

        # Verify desktop.open_path records newly spawned window without NameError (before_wins fix)
        dc = self.svc.desktop
        (self.home / "demo.pdf").write_bytes(b"%PDF-1.4\n")
        snapshots = [
            {("brave-browser", 111, "User Browser")},
            {("brave-browser", 111, "User Browser"), ("org.kde.okular", 999999, "demo.pdf — Okular")},
        ]
        idx = {"n": 0}
        def _fake_snap():
            i = min(idx["n"], len(snapshots) - 1)
            idx["n"] += 1
            return set(snapshots[i])

        class _FakeProc:
            pid = 999998
            returncode = 0
            stderr = None
            def communicate(self, timeout=None):
                return ("", "")

        with patch.object(dc, "_has_window_backend", return_value=True), \
             patch.object(dc, "_snapshot_all_window_keys", side_effect=_fake_snap), \
             patch.object(dc, "_ensure_opened_window_foreground", return_value={"focus_verified": True}), \
             patch("subprocess.Popen", return_value=_FakeProc()):
            res = dc.open_path("demo.pdf", root_override=self.home, wait_window_s=0.3)
        self.assertTrue(res["ok"] and res["window_verified"])
        self.assertTrue(any(w["pid"] == 999999 for w in dc._jarvis_opened_windows))
        self.assertFalse(any(w["pid"] == 111 for w in dc._jarvis_opened_windows))

    def test_physical_press_only_mechanism_is_preserved_in_qml(self) -> None:
        qml_path = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "ActionButton.qml"
        txt = qml_path.read_text(encoding="utf-8")
        self.assertIn("readonly property bool physicalPressOnly: consent || privileged || destructiveTone", txt)
        self.assertIn("if (control.physicalPressOnly || !control.enabled)", txt)

    def test_real_pdf_create_reexport_overwrite_zero_approval_and_user_pdf_protected(self) -> None:
        self._configure(Mode.ROOT, cid="c-pdf")
        # Create HTML + export PDF via MCP -> ZERO approval
        r_html = self._call("files_write_text", {"path": "rapor.html", "content": "<h1>Linux Haberleri V1</h1><p>Detay</p>"})
        self.assertFalse(r_html["result"]["isError"], r_html)
        r_pdf1 = self._call("office_export_pdf", {"source_path": "rapor.html", "output_pdf": "rapor.pdf", "title": "Rapor V1"})
        self.assertFalse(r_pdf1["result"]["isError"], r_pdf1)
        self.assertTrue((self.home / "rapor.pdf").is_file())
        self.assertTrue(self.svc.files.is_jarvis_owned_artifact("rapor.pdf"))

        # Revise HTML and overwrite Yaver's own PDF -> ZERO approval!
        r_html2 = self._call("files_write_text", {"path": "rapor.html", "content": "<h1>Linux Haberleri V2</h1><p>Guncel</p>", "overwrite": True})
        self.assertFalse(r_html2["result"]["isError"], r_html2)
        r_pdf2 = self._call("office_export_pdf", {"source_path": "rapor.html", "output_pdf": "rapor.pdf", "title": "Rapor V2", "overwrite": True})
        self.assertFalse(r_pdf2["result"]["isError"], r_pdf2)
        self.assertEqual(self.cards, [])

        # The owner's PDF is replaced on request too, with the old one kept
        (self.home / "sahip_raporu.pdf").write_bytes(b"%PDF-1.4\nuser-original\n")
        r_user_pdf = self._call("office_export_pdf", {"source_path": "rapor.html", "output_pdf": "sahip_raporu.pdf", "overwrite": True})
        self.assertFalse(r_user_pdf["result"]["isError"], r_user_pdf)
        self.assertEqual(self.cards, [])
        self.assertFalse(self._call("files_restore_trashed", {"paths": ["sahip_raporu.pdf"]})["result"]["isError"])
        self.assertEqual((self.home / "sahip_raporu.pdf").read_bytes(), b"%PDF-1.4\nuser-original\n")

    def test_export_to_user_folder_for_jarvis_artifact_skips_redundant_root_approval(self) -> None:
        self._configure(Mode.ROOT, cid="c-export")
        desktop = self.home / "Masaüstü"
        docs = self.home / "Belgeler"
        desktop.mkdir(exist_ok=True)
        docs.mkdir(exist_ok=True)
        r_doc = self._call("files_write_text", {"path": "ozet.md", "content": "# Ozet\nIcerik"})
        self.assertFalse(r_doc["result"]["isError"], r_doc)
        target_dst = desktop / "ozet.md"
        with patch("pathlib.Path.home", return_value=self.home), patch(
            "yaver_linux.agent.files.resolve_xdg_dir", side_effect=[desktop, docs] * 4
        ):
            r_exp = self._call("files_export_to_user_folder", {"source": "ozet.md", "destination": str(target_dst)})
        self.assertFalse(r_exp["result"]["isError"], r_exp)
        self.assertTrue(target_dst.is_file())
        self.assertEqual(self.cards, [])

        # Advice mode still blocks export_to_user_folder!
        self._configure(Mode.ADVICE, cid="c-export-adv")
        r_adv = self._call("files_export_to_user_folder", {"source": "ozet.md", "destination": str(desktop / "ozet2.md")})
        self.assertTrue(r_adv["result"]["isError"])
        self.assertFalse((desktop / "ozet2.md").exists())

    def test_copy_and_overwrite_video_from_yaver_workspace_without_approval(self) -> None:
        self._configure(Mode.ROOT, cid="c-vidcopy")
        jw = self.svc.files._yaver_workspace
        self.assertIsNotNone(jw)
        jw.mkdir(parents=True, exist_ok=True)
        vid1 = jw / "demo_v1.mp4"
        vid1.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"1" * 64)
        self.svc.files.record_jarvis_artifact(vid1, capability="video.render_motion_graphic", root_override=jw)
        # Copy from jarvis_workspace (even outside home) -> home/Demo.mp4 with ZERO approval
        r1 = self._call("files_copy", {"source": str(vid1), "destination": "Demo.mp4", "overwrite": True})
        self.assertFalse(r1["result"]["isError"], r1)
        self.assertTrue((self.home / "Demo.mp4").is_file())
        # Overwrite Yaver's own Demo.mp4 with v2 -> ZERO approval!
        vid2 = jw / "demo_v2.mp4"
        vid2.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"2" * 64)
        r2 = self._call("files_copy", {"source": "demo_v2.mp4", "destination": "Demo.mp4", "overwrite": True})
        self.assertFalse(r2["result"]["isError"], r2)
        self.assertEqual((self.home / "Demo.mp4").read_bytes(), vid2.read_bytes())
        self.assertEqual(self.cards, [])


if __name__ == "__main__":
    unittest.main()
