"""Focused regressions for December 2, 18:09-18:38 TRT real owner acceptance findings (Items 1-7)."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from PySide6.QtGui import QGuiApplication

from authorization_query import no_boundary
from yaver_linux.actions.catalog import (
    _clean_package_token,
    is_conversational_package_ref,
    parameters,
    recognize,
)
from yaver_linux.agent.acp_runtime import AntigravityAcpRuntime
from yaver_linux.agent.contracts import RiskLevel
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from authorization_query import runs_without_card
from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.system_ops import SystemOpsService, run_safe_argv
from yaver_linux.controller import Controller
from yaver_linux.diagnostics import sanitize
from yaver_linux.local_router import classify_local_capability
from yaver_linux.local_system import _assess_temp, classify_local_query
from yaver_linux.memory_store import MemoryStore, remember_intent, strip_memory_command_fragments
from yaver_linux.operation_notifications import OperationEvent, OperationNotificationManager
from yaver_linux.presentation import _is_genuine_inline_code, message_html
from yaver_linux.security import Mode, PolicyError
from yaver_linux.system_info import read_hwmon_thermal_sensors


def _pump(ms: int = 40) -> None:
    app = QGuiApplication.instance() or QCoreApplication.instance()
    if app is None:
        return
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class Item1PrivilegedReadOnlyHardwareAndSyncTests(unittest.TestCase):
    def test_scoped_read_only_privileged_hardware_bypasses_redundant_jarvis_card_in_root_only(self):
        allow_v = SimpleNamespace(decision="allow", category="general")
        deny_v = SimpleNamespace(decision="deny", category="privacy_credentials", reason_tr="Yasak.")
        spec = SimpleNamespace(risk=RiskLevel.MEDIUM, reversible=True, read_only=False)

        for target in ("ram_dmi", "smart_nvme", "snapper_snapshots"):
            self.assertTrue(
                no_boundary("system.privileged_hardware_info", {"target": target}),
                target,
            )
            self.assertTrue(
                runs_without_card(
                    "system.privileged_hardware_info",
                    {"target": target},
                    mode=Mode.ROOT,
                    verdict=allow_v,
                    spec=spec,
                ),
                target,
            )
            # Advice mode NEVER bypasses
            self.assertFalse(
                runs_without_card(
                    "system.privileged_hardware_info",
                    {"target": target},
                    mode=Mode.ADVICE,
                    verdict=allow_v,
                    spec=spec,
                ),
            )
            # Constitution denial NEVER bypasses
            self.assertFalse(
                runs_without_card(
                    "system.privileged_hardware_info",
                    {"target": target},
                    mode=Mode.ROOT,
                    verdict=deny_v,
                    spec=spec,
                ),
            )

        # Missing or unknown target fails closed!
        from yaver_linux.agent.system_ops import SystemOpsService
        with self.assertRaises(Exception):
            SystemOpsService().inspect_privileged_hardware_info(target="arbitrary")

    def test_mcp_approval_timeout_synchronizes_resolution_callback_so_card_never_lingers(self):
        with tempfile.TemporaryDirectory() as td:
            from yaver_linux.agent.service import AgentService

            agent = AgentService(Path(td))
            agent.set_workspace_root(Path(td))
            agent.set_mode(Mode.ROOT)
            required: list = []
            resolved: list = []
            mcp = YaverCoreMcpServer(
                agent,
                on_approval_required=lambda ap: required.append(ap),
                on_approval_resolved=lambda aid, ok, msg: resolved.append((aid, ok, msg)),
                approval_ttl_s=0.15,
            )
            try:
                tok = mcp.configure_turn(
                    mode=Mode.ROOT,
                    conversation_id="c-timeout",
                    turn_id="t-1",
                    workspace_root=td,
                    allow_approved_low_medium=True,
                )
                # files.trash ALWAYS requires explicit Yaver approval -> will time out in 0.15s
                f = Path(td) / "sample.txt"
                f.write_text("hi", encoding="utf-8")
                res = mcp.call_tool("files_trash", {"path": str(f)}, turn_token=tok)
                self.assertTrue(res.get("isError"))
                self.assertEqual(len(required), 1)
                self.assertEqual(len(resolved), 1)
                self.assertEqual(resolved[0][0], required[0].approval_id)
                self.assertFalse(resolved[0][1])
                self.assertEqual(mcp.pending_approvals, [])
            finally:
                mcp.close()

    def test_privileged_hardware_info_respects_cancel_event_and_smart_hint(self):
        ops = SystemOpsService()
        cancel = threading.Event()
        cancel.set()
        res = ops.inspect_privileged_hardware_info("ram_dmi", cancel_event=cancel)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("authorization_cancelled"))

        # Detailed SSD health in Root mode with connected provider defers to AI runtime (for smart_nvme)
        self.assertIsNone(
            classify_local_capability(
                "SSD sağlığını detaylı kontrol et ömür ve TBW kaç",
                provider_connected=True,
                mode_is_root=True,
            )
        )
        # While offline / disconnected, still works locally with 0 AI tokens!
        r_off = classify_local_capability(
            "SSD sağlığını detaylı kontrol et ömür ve TBW kaç",
            provider_connected=False,
            mode_is_root=True,
        )
        self.assertIsNotNone(r_off)
        self.assertEqual(r_off.capability, "system.storage_health")


class Item2TurkishPackageIntentAndResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_general_turkish_adverbs_inflections_and_conversational_refs(self):
        self.assertEqual(_clean_package_token("şimdi htop'u"), "htop")
        self.assertEqual(_clean_package_token("lütfen artık btop'u"), "btop")
        self.assertEqual(_clean_package_token("hemen proton vpn'i"), "proton vpn")
        self.assertEqual(_clean_package_token("şu neofetch paketini"), "neofetch")
        self.assertTrue(is_conversational_package_ref("şimdi onu"))
        self.assertTrue(is_conversational_package_ref("az önce kurduğun paketi"))
        self.assertEqual(_clean_package_token("şimdi onu"), "")

        self.assertEqual(recognize("Şimdi htop'u kaldır"), ("package.remove", {"package": "htop"}))
        self.assertEqual(recognize("Lütfen btop'u kaldır"), ("package.remove", {"package": "btop"}))
        self.assertEqual(recognize("Şimdi fastfetch paketini kaldır"), ("package.remove", {"package": "fastfetch"}))
        self.assertEqual(recognize("Hemen ripgrep'i kur"), ("package.install", {"package": "ripgrep"}))

        # Execution boundary validation remains strict against flags/injection!
        with self.assertRaises(PolicyError):
            parameters("package.remove", {"package": "--noconfirm htop"})
        with self.assertRaises(PolicyError):
            parameters("package.remove", {"package": "htop; rm -rf /"})

    def test_installed_package_discovery_handles_unapostrophized_turkish_inflection(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                fake_qq = {"exit_code": 0, "output": "bash\nbtop\nfirefox\nripgrep\n"}
                fake_q_miss = {"exit_code": 1, "output": ""}
                real_is_file = Path.is_file
                fake_is_file = lambda p: True if str(p) == "/usr/bin/pacman" else real_is_file(p)
                with patch("yaver_linux.agent.app_install._package_family", return_value=("arch", "CachyOS")), \
                     patch.object(Path, "is_file", autospec=True, side_effect=fake_is_file):
                    with patch("yaver_linux.agent.system_ops.run_safe_argv", side_effect=[fake_q_miss, fake_qq]):
                        resolved, note = ctrl._resolve_natural_package("package.remove", {"package": "btopu"})
                    self.assertEqual(resolved["package"], "btop")
                    self.assertIn("btop", note)

                    # Conversational back-reference resolves from recent verified install review
                    ctrl._packages._last_review = {"operation": "install", "package": "ripgrep"}
                    with patch("yaver_linux.agent.system_ops.run_safe_argv", return_value={"exit_code": 0, "output": "ripgrep 14.1"}):
                        resolved_ref, _ = ctrl._resolve_natural_package("package.remove", {"package": "", "_raw_ref": "şimdi onu"})
                    self.assertEqual(resolved_ref["package"], "ripgrep")
            finally:
                ctrl.close()


class Item3PreRoutingAuditAndServicesInspectionTests(unittest.TestCase):
    def test_unnecessary_services_never_hijacked_to_cleanup_or_package_remove(self):
        for q in (
            "Bilgisayarımda gereksiz çalışan servisler var mı kontrol et",
            "Sistemde gereksiz çalışan daemon veya systemd servisi var mı?",
            "Arka planda gereksiz çalışan süreçler var mı bak",
            "Otomatik başlayan gereksiz birimler hangileri kontrol et",
        ):
            self.assertIsNone(classify_local_capability(q), f"local_router hijacked: {q}")
            self.assertIsNone(recognize(q), f"catalog hijacked: {q}")

        # Legitimate cleanup inspection queries still route cleanly!
        for q in (
            "bilgisayarımda gereksiz dosyalar var mı kontrol et",
            "yetim paketleri ve önbellek boyutunu incele",
            "çöp kutusu ve cache ne kadar yer kaplıyor?",
        ):
            r = classify_local_capability(q)
            self.assertIsNotNone(r, q)
            self.assertEqual(r.capability, "packages.inspect_cleanup", q)

    def test_system_services_inspect_collects_real_system_and_user_services(self):
        ops = SystemOpsService()
        t0 = time.monotonic()
        res = ops.inspect_services(scope="both", state="running", include_timers=True)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertLess(elapsed_ms, 5000.0)
        self.assertIn("Sistem servisleri", res["summary"])
        self.assertIn("Kullanıcı servisleri", res["summary"])
        self.assertIn("bağımlı", res["summary"].casefold())


class Item4And5DiagnosisSpeedAndGpuEvidenceTests(unittest.TestCase):
    def test_run_safe_argv_truncation_never_deadlocks_on_full_pipe(self):
        # Emit >128 KiB from /usr/bin/python3 with max_bytes=4096 -> must finish in <1.5s, NOT time out!
        t0 = time.monotonic()
        res = run_safe_argv(
            ["/usr/bin/python3", "-c", "import sys; sys.stdout.write('X' * 262144); sys.stdout.flush()"],
            timeout_s=5.0,
            max_bytes=4096,
        )
        elapsed = time.monotonic() - t0
        self.assertTrue(res["truncated"])
        self.assertLess(elapsed, 1.5, f"Pipe truncation stalled for {elapsed:.2f}s!")

    def test_journal_query_7_days_is_fast_and_catches_amdgpu_warnings(self):
        ops = SystemOpsService()
        t0 = time.monotonic()
        res = ops.query_journal(scope="both", priority="warning", since="7 days ago", lines=30)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertTrue(res["ok"])
        self.assertEqual(res["severity_range"], "warning..emerg")
        self.assertLess(elapsed_ms, 2000.0)

    def test_gpu_diagnosis_resolves_identity_warning_history_and_device_thresholds(self):
        ops = SystemOpsService()
        res = ops.diagnose_hardware_audio_gpu()
        self.assertTrue(res["ok"])
        self.assertEqual(res["gpu_journal"]["severity_range"], "warning..emerg")
        self.assertEqual(res["gpu_journal"]["window"], "7 days ago")
        self.assertIn("thermal_sensors", res)
        self.assertIn("gpu_devices", res)

        # Device-specific hwmon thresholds vs explicit sentinel/unknown uncertainty
        lbl_dev, tone_dev = _assess_temp("GPU (edge)", 41.0, max_c=None, crit_c=100.0, threshold_source="device_hwmon")
        self.assertEqual(tone_dev, "success")
        self.assertIn("100", lbl_dev)

        lbl_unc, tone_unc = _assess_temp("NVMe SSD (Sensor 2)", 70.8, max_c=None, crit_c=None, threshold_source="uncalibrated_sentinel")
        self.assertEqual(tone_unc, "neutral")
        self.assertIn("belirsiz", lbl_unc.casefold())

        # Real hwmon sensor reader filters out physically impossible sentinel values (>200 C)
        sensors = read_hwmon_thermal_sensors()
        for s in sensors:
            if s.get("max_c") is not None:
                self.assertLess(s["max_c"], 200.0)

        # Compound GPU warning/threshold/model prompt must NOT be hijacked by local_system telemetry
        self.assertIsNone(classify_local_query(
            "Ekran kartımın tam modeli nedir, son günlerde AMDGPU veya KWin uyarısı olmuş mu, sıcaklık eşikleri nasıl?"
        ))
        self.assertIsNone(classify_local_query("Son günlerde AMDGPU veya KWin uyarısı var mı?"))
        # Simple direct local GPU temperature query still works fast locally
        self.assertEqual(classify_local_query("GPU sıcaklığım kaç derece?"), ("system.local", {"aspect": "gpu_temp"}))


class Item6NewsClickableSourcesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_acp_runtime_harvests_news_sources_synchronously_and_controller_enables_clickable_sources(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                rt = AntigravityAcpRuntime(None, ctrl._agent)
                rec = RuntimeToolRecord(
                    call_id="c1",
                    capability="research.news_digest",
                    tool_name="research_news_digest",
                    namespace="mcp_core",
                    ok=True,
                    summary_tr="3 haber",
                    data={
                        "items": [
                            {
                                "title": "Linux 7.3.6 Yayımlandı",
                                "url": "https://www.kernel.org/linux-7-3-6",
                                "source": "Kernel.org",
                                "published": "2026-12-02 10:00 TSİ",
                                "provenance": "publisher_feed",
                            }
                        ]
                    },
                )
                # Synchronous harvest before Qt queued signal is even processed!
                rt._on_mcp_tool_executed(rec)
                self.assertEqual(len(rt.turn_sources), 1)
                self.assertEqual(rt.turn_sources[0]["url"], "https://www.kernel.org/linux-7-3-6")

                # News completion enables clickable sources by default
                ctrl._runtime = rt
                rt.mcp._conversation_id = ctrl._conversation_id
                rt.mcp._turn_id = "turn-news-1"
                rt.mcp._turn_records.append((ctrl._conversation_id, "turn-news-1", rec))
                ctrl._turn_id = "turn-news-1"
                ctrl._native_turn_id = "turn-news-1"
                ctrl._turn_query = "Bugün Linux dünyasında neler oldu?"
                ctrl._messages.append({"role": "user", "text": ctrl._turn_query, "time": "18:10", "status": "", "source": "typed"})
                ctrl._messages.append({"role": "assistant", "text": "### 1. Linux 7.3.6 Yayımlandı\nGüncelleme çıktı.", "time": "18:10", "status": "Yanıtlanıyor", "source": "typed", "sources": [], "showSources": False})
                ctrl._assistant_index = len(ctrl._messages) - 1
                ctrl._busy = True
                ctrl._completed("completed")

                msg = ctrl._messages[-1]
                # News sources are hidden by default, preserved internally, and revealed when requested
                self.assertFalse(msg["showSources"])
                self.assertEqual(msg["status"], "")
                self.assertNotIn("doğrulanamadı", msg["text"])
                self.assertEqual(len(msg["sources"]), 1)
                self.assertEqual(msg["sources"][0]["url"], "https://www.kernel.org/linux-7-3-6")
                ctrl.setSourcesVisible(len(ctrl._messages) - 1, True)
                self.assertTrue(ctrl._messages[-1]["showSources"])

                # Unverified/fabricated news section without matching verified dated source STILL fails honestly
                from yaver_linux.network.news_outcome import match_news_section_sources
                self.assertEqual(
                    match_news_section_sources("Mars'ta yeni uzay üssü açıldı\nDetaylar burada.", rt.turn_sources),
                    [],
                )
                # Listing URL or undated source is NEVER accepted
                self.assertEqual(
                    match_news_section_sources(
                        "Linux 7.3.6 Yayımlandı",
                        [{"title": "Linux 7.3.6 Yayımlandı", "url": "https://www.kernel.org/news/", "published": "2026-12-02"}],
                    ),
                    [],
                )
                self.assertEqual(
                    match_news_section_sources(
                        "Linux 7.3.6 Yayımlandı",
                        [{"title": "Linux 7.3.6 Yayımlandı", "url": "https://www.kernel.org/linux-7-3-6", "published": ""}],
                    ),
                    [],
                )

                # web.search RSS fallback results carry published_source='publisher_feed' and must stay verified & clickable
                from yaver_linux.agent.runtime import collect_runtime_sources
                from yaver_linux.network.news_outcome import resolve_news_sources
                ws_sources: list[dict[str, str]] = []
                ws_seen: set[str] = set()
                collect_runtime_sources(
                    ws_sources,
                    ws_seen,
                    {
                        "results": [
                            {
                                "title": "Weston 17.0 Alpha Released",
                                "url": "https://www.phoronix.com/news/Weston-17.0-Alpha",
                                "published": "2026-12-02T17:25:00+03:00",
                                "published_source": "publisher_feed",
                            }
                        ]
                    },
                    "web.search",
                )
                self.assertEqual(ws_sources[0]["provenance"], "publisher_feed")
                _, ws_matched = resolve_news_sources(
                    "### 1. Weston 17.0 Alpha\n[Phoronix](https://www.phoronix.com/news/Weston-17.0-Alpha)",
                    ws_sources,
                )
                self.assertEqual(len(ws_matched), 1)
                self.assertEqual(ws_matched[0]["url"], "https://www.phoronix.com/news/Weston-17.0-Alpha")

                # Sanitizer does NOT mangle Turkish acronyms like DİSK-AR
                self.assertIn("DİSK-AR", sanitize("DİSK-AR raporu yayımlandı"))
                self.assertNotIn("sk-live-secret1234567890", sanitize("anahtar sk-live-secret1234567890"))
            finally:
                rt.close()
                ctrl.close()


class Item7CardsInlineCodeAndMemoryCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_package_progress_card_replaces_stale_started_card_without_duplicates(self):
        mgr = OperationNotificationManager()
        p1 = mgr.accept(OperationEvent(op_id="pkg-1", kind="package_install", title="Paket kurulumu · htop", phase="started"))
        p2 = mgr.accept(OperationEvent(op_id="pkg-1", kind="package_install", title="Paket kurulumu · htop", phase="completed"))
        mgr.enqueue_chat(p1)
        mgr.enqueue_chat(p2)
        drained = mgr.drain_chat_queue()
        self.assertEqual(len(drained), 1)
        self.assertEqual(drained[0]["phase"], "completed")

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                ctrl.notify_operation_event(OperationEvent(op_id="pkg-2", kind="package_install", title="Paket kurulumu · htop", phase="started"))
                ctrl.notify_operation_event(OperationEvent(op_id="pkg-2", kind="package_install", title="Paket kurulumu · htop", phase="completed"))
                op_cards = [m for m in ctrl.messages if m.get("operation_id") == "pkg-2"]
                self.assertEqual(len(op_cards), 1)
                self.assertEqual(op_cards[0]["operation_phase"], "completed")
            finally:
                ctrl.close()

    def test_inline_code_uses_neutral_colors_not_bluish_and_skips_plain_versions(self):
        self.assertFalse(_is_genuine_inline_code("0.13.11-1.1"))
        self.assertFalse(_is_genuine_inline_code("7.3.7-1-cachyos"))
        self.assertTrue(_is_genuine_inline_code("pacman -Syu"))
        html = message_html("Komut: `pacman -Syu` sürüm: `0.13.11-1.1`", show_sources=False, theme="obsidian")
        self.assertNotIn("#CBD5E1", html)
        self.assertNotIn("#1B222C", html)
        self.assertNotIn("#67E8F9", html)
        self.assertIn("#E2E2E5", html)
        self.assertIn("#2B3337", html)

    def test_memory_strips_conversational_command_fragments_and_persists_across_restart(self):
        self.assertEqual(
            remember_intent("LPG'de kilometrede ortalama 3,21 TL yakıyorum bunu da hatırla"),
            "LPG'de kilometrede ortalama 3,21 TL yakıyorum",
        )
        self.assertEqual(
            remember_intent("Arabam 2010 Chevrolet Cruze 1.6, aklında tut lütfen."),
            "Arabam 2010 Chevrolet Cruze 1.6",
        )
        self.assertEqual(
            remember_intent("Bundan sonra Linux komutlarını fish kabuğuna uygun ver. Bunu hatırla."),
            "Bundan sonra Linux komutlarını fish kabuğuna uygun ver",
        )
        self.assertEqual(
            strip_memory_command_fragments("Kahvemi şekersiz içiyorum şunu da not al"),
            "Kahvemi şekersiz içiyorum",
        )

        # Persistence across separate MemoryStore instances (simulating restart)
        with tempfile.TemporaryDirectory() as td:
            st1 = MemoryStore(Path(td))
            saved = st1.remember("LPG'de kilometrede ortalama 3,21 TL yakıyorum bunu da")
            self.assertEqual(saved["texts"], ["LPG'de kilometrede ortalama 3,21 TL yakıyorum"])
            st1.close()

            st2 = MemoryStore(Path(td))
            notes = st2.memories()
            self.assertEqual(len(notes), 1)
            self.assertEqual(notes[0]["text"], "LPG'de kilometrede ortalama 3,21 TL yakıyorum")
            st2.close()


class Item8ConversationalMemoryManagementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_memory_crud_tools_work_across_advice_and_root_with_ambiguity_and_restart_persistence(self):
        from yaver_linux.agent.codex_runtime import build_dynamic_tools

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with patch("yaver_linux.audio.conversation.discover_models", return_value={}):
                ctrl = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                _pump(180)
                # All 4 memory tools exposed in BOTH Advice and Root modes (Codex + ACP/MCP + OpenAI)
                _, advice_lookup = build_dynamic_tools(ctrl._agent.registry, mode=Mode.ADVICE)
                _, root_lookup = build_dynamic_tools(ctrl._agent.registry, mode=Mode.ROOT)
                for tool_name in ("memory_list_notes", "memory_save_note", "memory_update_note", "memory_delete_note"):
                    self.assertIn(tool_name, advice_lookup)
                    self.assertIn(tool_name, root_lookup)

                # 1. Save notes (fragments stripped automatically)
                r1 = ctrl._agent._memory_save_note_tool("Arabam 2010 Chevrolet Cruze 1.6 bunu da hatırla")
                self.assertTrue(r1["ok"] and r1["verified"])
                self.assertEqual(r1["text"], "Arabam 2010 Chevrolet Cruze 1.6")

                r2 = ctrl._agent._memory_save_note_tool("LPG'de kilometrede ortalama 3,21 TL yakıyorum bunu da")
                self.assertTrue(r2["ok"] and r2["verified"])
                self.assertEqual(r2["text"], "LPG'de kilometrede ortalama 3,21 TL yakıyorum")

                # Duplicate save does not create a second identical row
                r2_dup = ctrl._agent._memory_save_note_tool("LPG'de kilometrede ortalama 3,21 TL yakıyorum")
                self.assertTrue(r2_dup["ok"])
                self.assertEqual(r2_dup["note_id"], r2["note_id"])

                # 2. List returns IDs & clean text
                listed = ctrl._agent._memory_list_notes_tool()
                self.assertEqual(listed["count"], 2)

                # 3. Bulk delete is strictly refused by single-note tool
                bulk_ref = ctrl._agent._memory_delete_note_tool(query="tüm notlarımı sil")
                self.assertFalse(bulk_ref["ok"])
                self.assertTrue(bulk_ref.get("requires_bulk_confirmation"))

                # 4. Update/correct an existing record semantically without duplicating
                upd = ctrl._agent._memory_update_note_tool(
                    match_query="LPG yakıt tüketimi",
                    new_text="LPG'de kilometrede ortalama 3,45 TL yakıyorum bunu da kaydet",
                )
                self.assertTrue(upd["ok"] and upd["verified"])
                self.assertEqual(upd["new_text"], "LPG'de kilometrede ortalama 3,45 TL yakıyorum")
                self.assertEqual(ctrl._agent._memory_list_notes_tool()["count"], 2)

                # 5. Unambiguous targeted deletion executes directly & verifies removal + cache invalidation flag
                ctrl._pending_memory_thread_reset = False
                deleted = ctrl._agent._memory_delete_note_tool(query="Chevrolet Cruze araba")
                self.assertTrue(deleted["ok"] and deleted["verified"])
                self.assertEqual(deleted["remaining_count"], 1)
                self.assertTrue(ctrl._pending_memory_thread_reset)

                # 6. Ambiguous deletion refuses to guess when multiple records match
                ctrl._agent._memory_save_note_tool("Kedimin adı Pamuk")
                ctrl._agent._memory_save_note_tool("Kedimin yaşı 3")
                amb = ctrl._agent._memory_delete_note_tool(query="kedimin")
                self.assertFalse(amb["ok"])
                self.assertTrue(amb.get("ambiguous"))
                self.assertEqual(len(amb["candidates"]), 2)
                self.assertEqual(ctrl._agent._memory_list_notes_tool()["count"], 3)
            finally:
                ctrl.close()

            # 7. Verify persistence & anti-resurrection tombstone in a fresh MemoryStore after restart
            st = MemoryStore(d / "mem")
            try:
                texts = [row["text"] for row in st.memories()]
                self.assertIn("LPG'de kilometrede ortalama 3,45 TL yakıyorum", texts)
                self.assertNotIn("Arabam 2010 Chevrolet Cruze 1.6", texts)
                self.assertNotIn("LPG'de kilometrede ortalama 3,21 TL yakıyorum", texts)
                # Tombstone prevents silent resurrection from past conversation history
                tombstones = {r[0] for r in st.db.execute("SELECT norm FROM deleted_memories").fetchall()}
                self.assertTrue(any("chevrolet cruze" in t for t in tombstones))
                self.assertTrue(any("3,21" in t for t in tombstones))
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main()
