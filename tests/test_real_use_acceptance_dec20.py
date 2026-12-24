"""2026-12-20 real use: lost worker lines, subtask time, and files scattered over the home folder."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
import types
import os
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.multi_agent import WorkerLines


class WorkerLinesTests(unittest.TestCase):
    def worker(self, code):
        p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close()))
        return p, WorkerLines(p.stdout)

    def test_two_lines_written_together_are_both_seen(self):
        _p, lines = self.worker("import sys; sys.stdout.write('bir\\niki\\n'); sys.stdout.flush(); sys.stdin.read()")
        self.assertEqual([lines.next(5), lines.next(1)], ["bir", "iki"])

    def test_a_line_in_two_parts_and_the_end(self):
        _p, lines = self.worker("import sys,time; w=sys.stdout; w.write('ya'); w.flush(); time.sleep(.3); w.write('rım\\n'); w.flush()")
        self.assertIsNone(lines.next(0.01))
        self.assertEqual(lines.next(5), "yarım")
        self.assertIsNone(lines.next(5))
        self.assertTrue(lines.closed)


class SubagentToolTimeTests(unittest.TestCase):
    def test_tools_close_before_the_subtask_ends(self):
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
        import threading
        server = YaverCoreMcpServer.__new__(YaverCoreMcpServer)
        server._lock, server._subagent_tokens, server._turn_token, server._turn_active = threading.RLock(), {}, 1, False
        late = server.register_subagent_token("a", tools_until=time.monotonic() - 1, tools_closed_tr="Süre doldu.")
        early = server.register_subagent_token("b", tools_until=time.monotonic() + 60, tools_closed_tr="Süre doldu.")
        text = lambda tok: server.call_tool("web.search", {}, turn_token=None, subagent_token=tok)["content"][0]["text"]
        self.assertEqual(text(late), "Süre doldu.")
        self.assertNotEqual(text(early), "Süre doldu.")


class HomeFolderStaysTidyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "ev"
        self.own = Path(tmp.name).resolve() / "yaver" / "workspace"
        (self.home / "Projeler").mkdir(parents=True)
        patch = mock.patch.dict("os.environ", {"HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.files = FileOperationService(base_root=None, state_dir=self.own.parent / "durum", jarvis_workspace=self.own)

    def test_a_bare_name_goes_to_yavers_own_workspace(self):
        self.assertEqual(self.files.resolve_safe_path("rapor.html"), self.own / "rapor.html")
        self.assertTrue(self.own.is_dir())
        (self.own / "rapor.html").write_text("x")
        self.assertEqual(self.files.resolve_safe_path("rapor.html", must_exist=True), self.own / "rapor.html")

    def test_named_places_at_home_still_mean_home(self):
        (self.home / "eski.txt").write_text("x")
        self.assertEqual(self.files.resolve_safe_path("eski.txt", must_exist=True), self.home / "eski.txt")
        self.assertEqual(self.files.resolve_safe_path("Projeler/a.py"), self.home / "Projeler/a.py")
        self.assertEqual(self.files.resolve_safe_path("~/a.py"), self.home / "a.py")
        self.assertEqual(self.files.resolve_safe_path("."), self.home)

    def test_a_chosen_folder_is_respected(self):
        self.files.set_workspace_root(self.home / "Projeler")
        self.assertEqual(self.files.resolve_safe_path("a.py"), self.home / "Projeler/a.py")


class ShowStepTests(unittest.TestCase):
    RECT = [100, 100, 80, 30]

    def test_only_an_action_at_the_target_or_a_new_page_counts(self):
        from yaver_linux.agent.screen_guide import StepWatch
        w = StepWatch(self.RECT)
        self.assertEqual(w.sample(10, 10, "a", True, 1.0), "")
        self.assertEqual(w.key_or_click(True, 2.0), "")          # a key elsewhere
        w.sample(120, 110, "a", True, 3.0)
        self.assertEqual(w.key_or_click(True, 3.05), "")         # still moving
        self.assertEqual(w.key_or_click(False, 4.0), "")
        self.assertEqual(w.key_or_click(True, 4.0), "acted_on_target")
        self.assertEqual(w.sample(120, 110, "b", True, 5.0), "window_changed")

    def backend(self, title="Belge"):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        b = DesktopBackendAdapter()
        b.list_windows = lambda **_k: {"windows": [{"app_id": "editor", "title": title, "focused": True,
                                                    "bounds": {"x": 0, "y": 0, "width": 400, "height": 300}}]}
        return b

    def test_the_step_is_shown_spoken_and_sends_no_input(self):
        from yaver_linux.agent import screen_guide
        b, said = self.backend(), []
        b.on_guide = said.append
        b.portal_input = None
        with mock.patch.object(screen_guide, "show_step", return_value={
                "shown": True, "user_action": "none", "bounds": self.RECT, "cancelled": False, "waited_s": 2}):
            out = b.show_user_step(message_tr="Kaydet düğmesine bas", region=self.RECT, app_id="editor")
        self.assertTrue(out["ok"] and out["verified"])
        self.assertIn("onun adına yapma", out["summary"])
        self.assertEqual(said, ["Kaydet düğmesine bas"])

    def test_the_kind_of_control_is_not_searched_on_the_screen(self):
        from yaver_linux.agent.desktop_backend import visible_name
        for said, written in (("Fork düğmesi", "Fork"), ("“Create fork” butonu", "Create fork"), ("Ayarlar sekmesi", "Ayarlar"),
                              ("Dosya menüsü", "Dosya"), ("Menü", "Menü"), ("Save button", "Save"), ("Ağ bağlantısı", "Ağ"), ("Yeni sekme aç", "Yeni sekme aç")):
            self.assertEqual(visible_name(said), written)

    def test_a_shortened_tab_title_is_still_recognised(self):
        from yaver_linux.agent.desktop_backend import text_boxes
        box = lambda x: [[x, 0], [x + 120, 0], [x + 120, 20], [x, 20]]
        items = [{"text": "Issues · K", "box": box(300)}, {"text": "Fork KDE/kca", "box": box(100)}, {"text": "Fork", "box": box(500)}]
        self.assertEqual([b[0] for b in text_boxes(items, "Fork KDE/kcalc")], [100])
        self.assertEqual(text_boxes(items[:1], "Issues listesi sayfası"), [])

    def test_the_window_behind_the_chat_is_the_target(self):
        from yaver_linux.agent import screen_guide
        b, raised, searched = self.backend(), [], []
        place = {"x": 0, "y": 0, "width": 400, "height": 300}
        b.list_windows = lambda **_k: {"windows": [
            {"app_id": "eski", "title": "Eski", "bounds": place, "window_id": 1, "stacking": 1},
            {"app_id": "brave-browser", "title": "Depo", "bounds": place, "window_id": 2, "stacking": 5},
            {"app_id": "kucuk", "title": "Küçültülmüş", "bounds": place, "window_id": 3, "stacking": 7, "minimized": True},
            {"app_id": "yaver-linux", "title": "Yaver", "bounds": place, "window_id": 4, "stacking": 9, "focused": True}]}
        b.activate_window = lambda **k: raised.append(k["window_id"])
        b._find_text_rects = lambda w, *_a: searched.append(w["title"]) or [self.RECT]
        b._find_control_rect = lambda *_a: []
        b.on_guide = None
        with mock.patch.object(screen_guide, "show_step", return_value={
                "shown": True, "user_action": "none", "bounds": None, "cancelled": False, "waited_s": 2}):
            self.assertTrue(b.show_user_step(message_tr="Fork düğmesine bas", target_name="Fork")["ok"])
        self.assertEqual((raised, searched), ([2], ["Depo"]))

    def test_a_wrong_position_is_corrected_by_the_text_on_the_screen(self):
        from yaver_linux.agent import screen_guide
        b, shown = self.backend(), []
        b.on_guide = None
        result = {"shown": True, "user_action": "none", "bounds": None, "cancelled": False, "waited_s": 2}
        with mock.patch.object(screen_guide, "show_step", side_effect=lambda rect, *_a, **_k: shown.append(rect) or result):
            for seen, want in (([[20, 200, 40, 14]], [12, 194, 56, 26]),   # the text is elsewhere: go there
                               ([[110, 106, 40, 14]], self.RECT),          # the text is there: keep the given frame
                               ([], self.RECT)):                           # an icon without text
                b._find_text_rects = lambda *_a, s=seen: s
                b.show_user_step(message_tr="Fork düğmesine bas", region=self.RECT, target_name="Fork", app_id="editor")
                self.assertEqual(shown[-1], want)
            b._find_text_rects = lambda *_a: [[20, 200, 40, 14], [20, 250, 40, 14]]
            out = b.show_user_step(message_tr="Bas", region=self.RECT, target_name="Fork", app_id="editor")
        self.assertEqual((out["error"], len(shown)), ("target_mismatch", 3))
        b._seen_lines = {(20, 200, 40, 14): "Fork 16", (20, 250, 40, 14): "Fork KDE/kcalc"}
        self.assertIn("[20, 200, 40, 14] “Fork 16”", b._describe_places([[20, 200, 40, 14], [20, 250, 40, 14]]))

    def test_unknown_outside_or_sensitive_targets_are_refused(self):
        b = self.backend()
        self.assertEqual(b.show_user_step(message_tr="Bas", target_name="Yok")["error"], "target_not_found")
        self.assertEqual(b.show_user_step(message_tr="Bas", region=[900, 10, 20, 20], app_id="editor")["error"], "target_outside_window")
        self.assertTrue(self.backend("Parola girin - KWallet").show_user_step(message_tr="Bas", region=self.RECT)["blocked_by_policy"])


class PicturesMatchTheAnswerTests(unittest.TestCase):
    IMAGES = [{"title": "Glassy (KDE Store · Plasma Themes)", "source_url": "https://store.kde.org/p/1"},
              {"title": "Sweet KDE (KDE Store)", "source_url": "https://store.kde.org/p/12"},
              {"title": "Plateau", "source_url": "https://store.kde.org/p/3"}]

    def names(self, answer):
        from yaver_linux.agent.deliverables import pictures_in_answer
        return [im["title"].split(" (")[0] for im in pictures_in_answer(self.IMAGES, answer)]

    def test_pictures_follow_the_options_the_answer_names(self):
        self.assertEqual(self.names("**Glassy** sade; [bu](https://store.kde.org/p/12) daha renkli."), ["Glassy", "Sweet KDE"])
        self.assertEqual(self.names("Birkaç seçenek buldum."), ["Glassy", "Sweet KDE", "Plateau"])

    def test_pictures_of_other_options_are_not_shown_for_a_new_one(self):
        self.assertEqual(self.names("[Black](https://store.kde.org/p/99) Sweet KDE’den daha koyu."), [])


class OwnerR1R2Tests(unittest.TestCase):
    """2026-12-20: sorting a folder asked twice. The owner wants no card for R1 and R2 in Root mode."""

    def decide(self, capability, params, risk=None, mode=None, tainted=False, query="Klasörü türlere göre düzenle"):
        from types import SimpleNamespace
        from yaver_linux.agent.authorization import AuthorizationEngine, AuthorizationRequest
        from yaver_linux.agent.contracts import RiskLevel
        from yaver_linux.security import Mode
        mode = mode or Mode.ROOT
        with tempfile.TemporaryDirectory() as d:
            spec = SimpleNamespace(name=capability, risk=risk or RiskLevel.MEDIUM, read_only=False, title_tr=capability,
                                   requires_approval_in_root=True, category=capability.split(".")[0])
            return AuthorizationEngine(db_path=Path(d) / "a.sqlite3").authorize(AuthorizationRequest(
                capability=capability, params=params, mode=mode, spec=spec, conversation_id="c", provider="codex",
                user_query=query, tainted_by_injection=tainted)).outcome

    def test_r2_work_on_files_runs_without_a_card(self):
        self.assertEqual(self.decide("files.organize", {"directory": "d"}), "allow_direct_root")
        self.assertEqual(self.decide("files.move", {"source": "a.txt", "destination": "b/a.txt"}), "allow_direct_root")

    def test_protections_that_decide_first_are_unchanged(self):
        from yaver_linux.agent.contracts import RiskLevel
        from yaver_linux.security import Mode
        self.assertEqual(self.decide("files.organize", {"directory": "d"}, tainted=True), "require_approval")
        self.assertEqual(self.decide("files.trash", {"path": "mevcut.pdf"}), "require_approval")
        self.assertEqual(self.decide("admin.set_permissions", {"path": "/etc/x", "mode": "777"}), "require_approval")
        self.assertEqual(self.decide("unknown.tool", {}, risk=RiskLevel.CRITICAL), "require_approval")
        self.assertEqual(self.decide("files.organize", {"directory": "d"}, mode=Mode.ADVICE), "deny")


class VisibleTextTargetTests(unittest.TestCase):
    def line(self, text, x, w):
        return {"text": text, "box": [[x, 10], [x + w, 10], [x + w, 30], [x, 30]]}

    def test_the_button_is_found_inside_a_merged_line(self):
        from yaver_linux.agent.desktop_backend import text_boxes
        x, _y, w, _h = text_boxes([self.line("Watch Fork Star", 100, 150)], "Fork")[0]
        self.assertTrue(155 <= x <= 165 and 35 <= w <= 45)

    def test_a_button_wins_over_a_sentence_and_parts_of_words_do_not_count(self):
        from yaver_linux.agent.desktop_backend import text_boxes
        items = [self.line("How to fork a repository today", 0, 300), self.line("Fork 45", 500, 70), self.line("Forklift", 0, 80)]
        self.assertEqual([round(b[0]) for b in text_boxes(items, "Fork")], [500])


class RespelledSettingTests(unittest.TestCase):
    def status(self, second):
        from yaver_linux.agent.runtime import RuntimeToolRecord
        from yaver_linux.agent.turn_outcome import assess_turn_outcome, record_targets
        cap = "kde.apply_appearance"
        rec = lambda i, value, ok: RuntimeToolRecord(
            call_id=str(i), capability=cap, tool_name=cap, namespace="", ok=ok, summary_tr="", verified=ok,
            arguments_digest=str(i), targets=record_targets({"kind": "color_scheme", "value": value}, capability=cap))
        return assess_turn_outcome([rec(1, "CachyOS Nord", False), rec(2, second, True)], is_read_only=lambda _c: False).status

    def test_only_the_same_value_settles_the_refusal(self):
        self.assertEqual(self.status("CachyOSNord"), "completed")
        self.assertNotEqual(self.status("BreezeDark"), "completed")


class AdviceIsNotUnfinishedWorkTests(unittest.TestCase):
    """2026-12-20: three themes were offered with an honest remark and a question; the turn was marked partial."""

    def test_an_open_fact_in_an_offer_is_not_a_gap(self):
        from yaver_linux.agent.turn_outcome import declared_partial
        offer = "Uyumunu henüz doğrulayamadım.\n\nHangisi sana yakın: **Fluent mi, WhiteSur mu?**"
        self.assertFalse(declared_partial(offer, changed=False))
        self.assertTrue(declared_partial(offer, changed=True))

    def test_undone_work_stays_partial_even_with_a_question(self):
        from yaver_linux.agent.turn_outcome import declared_partial
        for text in ("Dosyayı düzeltemedim. Yeniden deneyeyim mi?", "Kısmi sonuç: biri kaldı.\nDevam edeyim mi?", "Sonucu doğrulayamadım."):
            self.assertTrue(declared_partial(text, changed=False))


class GuideWaitIsNotTheModelsChoiceTests(unittest.TestCase):
    def test_the_tool_offers_no_wait_and_keeps_the_frame_long_enough(self):
        import inspect
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        src = Path(inspect.getsourcefile(DesktopBackendAdapter)).read_text(encoding="utf-8")
        spec = src[src.index('name="desktop.show_step"'):][:2200]
        self.assertNotIn('"wait_s"', spec)
        self.assertGreaterEqual(inspect.signature(DesktopBackendAdapter.show_user_step).parameters["wait_s"].default, 20)


class GeneratedPictureTests(unittest.TestCase):
    """2026-12-20: the picture was made and shown, but the answer said that no result could be verified."""

    def test_the_model_sees_a_finished_picture_and_no_transfer_bookkeeping(self):
        from yaver_linux.agent.codex_runtime import model_tool_payload
        data = {"ok": True, "verified": True, "path": "/w/a.png", "summary": "Özgün görsel üretildi", "images": [{}], "qa_required": True,
                "transfer_pipeline": {"embedded": False, "preview_verified": False}, "visual_qa": {"qa_passed": True, "warnings_tr": []},
                "image_data_url": "data:image/png;base64,AA"}
        seen = model_tool_payload("media.generate_image", data)
        self.assertEqual(set(seen), {"ok", "verified", "path", "summary", "image_data_url"})
        data["visual_qa"]["warnings_tr"] = ["Kenarda kesilme"]
        self.assertEqual(model_tool_payload("media.generate_image", data)["warnings_tr"], ["Kenarda kesilme"])

    def test_a_picture_named_by_its_relative_path_is_found(self):
        from yaver_linux.agent.media_generation import MediaGenerationService
        with tempfile.TemporaryDirectory() as tmp:
            made = Path(tmp) / "uretilen-gorseller/cay.png"
            made.parent.mkdir()
            made.write_bytes(b"x")
            service = MediaGenerationService.__new__(MediaGenerationService)
            service._workspace_root_getter = lambda: Path(tmp)
            used = []
            service._preferred_provider_order = lambda *_a: used.append(1) or []
            for name in ("uretilen-gorseller/cay.png", "cay.png", str(made)):
                service.edit_image(source_path=name, instruction="daha koyu")
            self.assertEqual(len(used), 3)
            with self.assertRaises(Exception):
                service.edit_image(source_path="yok.png", instruction="daha koyu")

    def test_a_retried_edit_of_the_same_picture_is_not_a_gap(self):
        from yaver_linux.agent.runtime import RuntimeToolRecord
        from yaver_linux.agent.turn_outcome import assess_turn_outcome
        rec = lambda ok, target, n: RuntimeToolRecord(call_id=str(n), capability="media.edit_image", tool_name="t", namespace="media", summary_tr="", ok=ok, verified=ok,
                                                      targets=(target,), arguments_digest=str(n))
        self.assertEqual(assess_turn_outcome([rec(False, "/w/a.png", 1), rec(True, "/w/a.png", 2)], is_read_only=lambda _c: False).status, "completed")
        self.assertEqual(assess_turn_outcome([rec(False, "/w/a.png", 1), rec(True, "/w/b.png", 2)], is_read_only=lambda _c: False).status, "failed")


class FeedUpdateReportTests(unittest.TestCase):
    """2026-12-20: five sources were renewed, the screen said "0 güncellendi, 0 güncel" and still counted it as done."""

    def report(self, **result):
        from yaver_linux.central_update_providers import update_guardian_feeds_atomic
        with mock.patch("yaver_linux.agent.guardian_feeds.GuardianFeedManager") as manager:
            manager.return_value.update_feeds.return_value = result
            return update_guardian_feeds_atomic(Path("/tmp"))

    def test_the_report_counts_the_real_sources(self):
        rows = [{"id": "a", "label_tr": "Arch", "status": "ok"}, {"id": "b", "label_tr": "CISA", "status": "failed"}]
        self.assertIn("(1/2 kaynak). Yenilenemeyen: CISA", self.report(ok=True, source_results=rows))

    def test_nothing_renewed_is_not_a_success(self):
        for result in ({"ok": True, "skipped": True}, {"ok": True, "offline": True},
                       {"ok": True, "source_results": [{"id": "a", "status": "failed"}]}):
            with self.assertRaises(ValueError):
                self.report(**result)


class InterfaceAuditTests(unittest.TestCase):
    """2026-12-20: findings of the page-by-page walk through the real window."""

    def test_kde_connect_second_instance_is_known_but_an_impostor_is_not(self):
        from yaver_linux.agent.guardian import classify_listening_port
        entry = {"port": 1717, "public": True, "pid": 5, "proc_name": "kdeconnectd",
                 "exe": "/usr/bin/kdeconnectd", "package": "kdeconnect"}
        self.assertTrue(classify_listening_port(entry)["legitimate"])
        self.assertFalse(classify_listening_port({**entry, "port": 1800})["legitimate"])
        for exe in ("/tmp/kdeconnectd", "/home/u/kdeconnectd", "/home/u/other"):
            self.assertFalse(classify_listening_port({**entry, "exe": exe, "package": None})["legitimate"], exe)

    def test_a_measured_health_fault_is_not_called_a_threat(self):
        from yaver_linux.agent.guardian_alerts import enrich_issue_for_ui
        issue = {"rule_id": "psi_memory", "domain": "health", "finding_class": "confirmed", "severity_tr": "Yüksek",
                 "title_tr": "Bellek baskısı", "evidence": {}}
        out = enrich_issue_for_ui(issue)
        self.assertEqual(out["threat_badge_tr"], "Yüksek")
        self.assertNotIn("Doğrulanmış tehdit", out["technical_details_tr"])
        self.assertEqual(enrich_issue_for_ui({**issue, "domain": "security", "rule_id": "yara_match"})["threat_badge_tr"], "Doğrulanmış tehdit")

    def test_a_notification_names_only_the_result_file(self):
        import tempfile
        from pathlib import Path
        from yaver_linux.operation_notifications import OperationEvent, OperationNotificationManager
        with tempfile.TemporaryDirectory() as d:
            names = ("haftalik_rapor.pdf", "haftalik_rapor.md", "rapor_olustur.py")
            for n in names:
                (Path(d) / n).write_text("x")
            got = OperationNotificationManager().accept(OperationEvent(
                op_id="r1", kind="automation", title="Haftalık rapor PDF", phase="completed", state_label="Tamamlandı",
                summary="Rapor hazır.", files=tuple(str(Path(d) / n) for n in names)))
        self.assertIn("haftalik_rapor.pdf", got["markdown"])
        self.assertNotIn("rapor_olustur.py", got["markdown"])
        self.assertNotIn("haftalik_rapor.md", got["markdown"])

    def test_learning_impact_claims_only_what_was_compared(self):
        import sqlite3, threading
        from types import SimpleNamespace
        from yaver_linux.learning.store import LearningStore
        db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE desktop_method_profiles (app_id, action_kind, method_tier, success_count, ewma_latency_ms, screenshots_ema)")
        db.execute("CREATE TABLE learning_episodes (outcome_class, domain_tags_json, applied_lesson_ids_json, applied_skill_slugs_json, "
                   "superseded_failures_json, user_corrected, duration_ms, tool_calls_count, screenshots_count)")
        def add(lessons, calls):
            db.execute("INSERT INTO learning_episodes VALUES ('first_attempt_success','[\"steam\"]',?,'[]','[]',0,0,?,0)", (lessons, calls))
        me = SimpleNamespace(_lock=threading.RLock(), _conn=db)
        for _ in range(3):
            add('["l1"]', 4)
        alone = LearningStore.compute_impact_metrics(me)
        self.assertEqual(alone["error_prevention"]["count"], 3)
        self.assertFalse(alone["quota_saving"]["measured"])
        add("[]", 7); add("[]", 7)
        compared = LearningStore.compute_impact_metrics(me)
        self.assertEqual(compared["quota_saving"]["avoided_steps"], 3.0)


class LocalShortcutTests(unittest.TestCase):
    """2026-12-20: "which games are installed, how much space do they take" was answered with a df preview."""

    def test_the_size_of_something_on_the_disk_is_not_a_disk_question(self):
        from yaver_linux.actions.catalog import recognize
        from yaver_linux.local_system import classify_local_query
        for q in ("Steam'de hangi oyunlarım kurulu, diskte ne kadar yer tutuyorlar?",
                  "Oyunlarım diskte ne kadar yer kaplıyor?", "Flatpak uygulamalarım ne kadar yer harcıyor"):
            self.assertIsNone(recognize(q), q)
            self.assertIsNone(classify_local_query(q), q)
        for q in ("Diskte ne kadar yer var?", "Diskimde ne kadar boş yer kaldı?"):
            self.assertEqual(recognize(q), ("disk.usage", {}), q)

    def test_too_many_journal_lines_is_served_at_the_limit(self):
        from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel, SchemaValidationError
        from yaver_linux.agent.registry import CapabilityRegistry
        schema = {"type": "object", "additionalProperties": False, "properties": {
            "lines": {"type": "integer", "minimum": 1, "maximum": 60}, "x": {"type": "integer", "maximum": 60}}}
        reg = CapabilityRegistry()
        for name, ro in (("t.read", True), ("t.write", False)):
            reg.register(CapabilitySpec(name=name, title_tr="t", description_tr="t", category="t", read_only=ro,
                                        risk=RiskLevel.READ_ONLY if ro else RiskLevel.LOW, input_schema=schema,
                                        handler=lambda *a: {}, source="t"))
        self.assertEqual(reg.validate_params("t.read", {"lines": 200}), {"lines": 60})
        with self.assertRaises(SchemaValidationError):
            reg.validate_params("t.read", {"x": 200})
        with self.assertRaises(SchemaValidationError):
            reg.validate_params("t.write", {"lines": 200})


class SteamSizeTests(unittest.TestCase):
    """2026-12-20: the games' sizes were read off the screen in 60 s although Steam records them."""

    def test_storage_usage_lists_each_game_with_its_recorded_size(self):
        import tempfile
        from pathlib import Path
        from yaver_linux.actions import steam
        from yaver_linux.agent.system_ops import SystemOpsService
        with tempfile.TemporaryDirectory() as d:
            apps = Path(d) / "steamapps"
            for appid, name, size in (("10", "Deneme Oyunu", 5 * 1024 ** 3), ("11", "Proton Experimental", 1024 ** 3)):
                (apps / "common" / name).mkdir(parents=True)
                (apps / "common" / name / "veri").write_text("x")
                f = apps / f"appmanifest_{appid}.acf"
                f.write_text(f'"AppState"\n{{\n"appid" "{appid}"\n"name" "{name}"\n"StateFlags" "4"\n"installdir" "{name}"\n"SizeOnDisk" "{size}"\n}}\n')
                f.chmod(0o600)
            real = steam.SteamLibrary
            with mock.patch.object(steam, "SteamLibrary", lambda: real([d])), \
                    mock.patch("yaver_linux.agent.system_ops.Path.home", return_value=Path(d)):
                out = SystemOpsService.inspect_app_storage_usage(mock.Mock(), "steam")
        self.assertEqual([(g["name"], g["support_component"]) for g in out["steam_games"]],
                         [("Deneme Oyunu", False), ("Proton Experimental", True)])
        self.assertIn("Deneme Oyunu 5.00 GiB", out["summary"])


class CitationDebrisTests(unittest.TestCase):
    def test_only_broken_trailing_brackets_are_removed(self):
        from yaver_linux.agent.deliverables import without_citation_debris as clean
        self.assertEqual(clean("Hazır: `a.md`】【。"), "Hazır: `a.md`")
        for kept in ("Başlık 【ek】", "【not】 ile başlar.", "Çince cümle。", "Düz metin."):
            self.assertEqual(clean(kept), kept)


class MissingThreatFileTests(unittest.TestCase):
    """2026-12-20: Yaver offered to quarantine a file that no longer existed."""

    def test_only_the_harmless_test_file_is_closed_when_absent(self):
        import tempfile
        from pathlib import Path
        from yaver_linux.agent.guardian import GuardianService
        with tempfile.TemporaryDirectory() as d:
            g = GuardianService(Path(d) / "rt", on_alert=lambda f, c: None)
            self.addCleanup(g.close)
            for rule, name in (("malware_eicar_test", "sinama.com"), ("malware_hash_match", "gercek.bin")):
                (Path(d) / name).write_text("x")
                g.ingest_realtime_finding({
                    "key": rule, "rule_id": rule, "domain": "security", "severity": "critical", "component": "dosya",
                    "title_tr": name, "measurements_tr": name, "evidence": {"path": str(Path(d) / name)},
                    "possible_cause_tr": "", "confidence": "yüksek", "recommended_action_tr": "Karantinaya alın.",
                    "finding_class": "confirmed_threat"})
            g.reevaluate_active_issues({})
            self.assertEqual(len(g.list_issues("active")), 2)
            for name in ("sinama.com", "gercek.bin"):
                (Path(d) / name).unlink()
            g.reevaluate_active_issues({})
            left = g.list_issues("active")
            self.assertEqual([i["rule_id"] for i in left], ["malware_hash_match"])
            self.assertFalse(left[0]["can_quarantine"])
            self.assertIn("artık bu konumda değil", left[0]["recommended_action_tr"])


class CrashNamesOnCardTests(unittest.TestCase):
    """2026-12-20: the stability card said that something crashed but never which program."""

    def _blob(self, journal):
        import json
        from yaver_linux.agent.guardian import GuardianService
        with tempfile.TemporaryDirectory() as td:
            svc = GuardianService(Path(td) / "actions")
            try:
                health, _security = svc.build_ui_cards({"journal": journal}, [], svc.get_config()["thresholds"])
                return json.dumps(health, ensure_ascii=False)
            finally:
                getattr(svc, "shutdown", getattr(svc, "stop", lambda: None))()

    def test_the_card_names_the_crashed_programs_with_their_counts(self):
        blob = self._blob({"available": True, "crash_errors": 3, "crash_count": 3,
                           "crash_records": [{"app": "ornekoyun"}, {"app": "ornekoyun"}, {"app": "baskasi"}]})
        self.assertIn("ornekoyun (2)", blob)
        self.assertIn("baskasi (1)", blob)

    def test_no_crash_names_no_program(self):
        self.assertNotIn("Çöken:", self._blob({"available": True, "crash_records": []}))


class PlainRenameTests(unittest.TestCase):
    """2026-12-20: "gun1.md → gun01.md" waited 120 s for a card although files.move did the same without one."""

    def _decision(self, root, source, name):
        from authorization_query import no_boundary
        return "allow" if no_boundary("files.rename", {"source": str(source), "new_name": name}) else "card"

    def test_a_rename_needs_no_card_unless_it_makes_a_launcher(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "is"
            (root / ".gizli").mkdir(parents=True)
            for n in ("gun1.md", "gun2.md", ".ayar", "a.desktop", ".gizli/x.txt"):
                (root / n).write_text("x")
            (root / "bag.md").symlink_to(root / "gun1.md")
            (Path(td) / "disarida.txt").write_text("x")
            self.assertEqual(self._decision(root, root / "gun1.md", "gun01.md"), "allow")
            self.assertEqual(self._decision(root, "gun1.md", "gun01.md"), "allow")
            self.assertEqual(self._decision(root, "gun1.md", "b.desktop"), "card")
            # The tool itself refuses these, so no card could lead anywhere.
            from yaver_linux.agent.files import FileOperationService
            from yaver_linux.security import PolicyError
            files = FileOperationService(root)
            for source, name in (("gun1.md", "gun2.md"), (".gizli/x.txt", "y.txt"), ("gun1.md", ".gizli.md"), ("gun1.md", "a/b.md"),
                                 ("bag.md", "c.md"), ("yok.md", "c.md"), ("../disarida.txt", "c.txt"), ("/etc/fstab", "b")):
                with self.assertRaises((PolicyError, OSError), msg=(source, name)):
                    files.rename_file(source, name)


class GuardianKeepsTaskFilePrivateTests(unittest.TestCase):
    """2026-12-20: Guardian created tasks.sqlite3 as 0644 first; TaskStore then refused it and every action stayed off."""

    def _open_both(self, folder):
        from yaver_linux.actions.store import TaskStore
        from yaver_linux.agent.guardian import GuardianService
        svc = GuardianService(folder)
        getattr(svc, "shutdown", getattr(svc, "stop", lambda: None))()
        TaskStore(folder / "tasks.sqlite3").close()

    def test_a_new_or_readable_file_becomes_private_and_the_task_store_opens(self):
        import os
        import sqlite3
        old = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as td:
                self._open_both(Path(td))
                self.assertEqual((Path(td) / "tasks.sqlite3").stat().st_mode & 0o777, 0o600)
            with tempfile.TemporaryDirectory() as td:
                sqlite3.connect(Path(td) / "tasks.sqlite3").close()
                (Path(td) / "tasks.sqlite3").chmod(0o644)
                self._open_both(Path(td))
        finally:
            os.umask(old)

    def test_a_file_others_could_write_is_still_refused(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "tasks.sqlite3").touch()
            (Path(td) / "tasks.sqlite3").chmod(0o666)
            with self.assertRaises(ValueError):
                self._open_both(Path(td))


class PlasmaNewsIsNotThisDesktopTests(unittest.TestCase):
    """2026-12-20: "what changed in the latest Plasma" was answered with this desktop's panel layout, without a model."""

    def test_questions_about_plasma_itself_go_to_the_model(self):
        from yaver_linux.agent.local_fast_path import classify_desktop_fast_path
        for text in ("Plasma'nın son sürümünde masaüstü kullanıcısının fark edeceği neler değişmiş?",
                     "KDE masaüstüne gelen yenilikler neler", "KDE panel ayarları neden sıfırlanıyor, bir bak",
                     "Plasma için en iyi temalar neler", "KDE masaüstünde çıkan duyuruları göster"):
            self.assertIsNone(classify_desktop_fast_path(text, mode_is_root=True), text)

    def test_this_desktop_is_still_read_without_a_model(self):
        from yaver_linux.agent.local_fast_path import classify_desktop_fast_path
        for text in ("KDE masaüstü ayarlarımı göster", "Plasma panel düzenim nedir",
                     "KDE temamı hiçbir şeyi değiştirmeden incele"):
            route = classify_desktop_fast_path(text, mode_is_root=False)
            self.assertEqual(getattr(route, "kind", None), "kde_inspect", text)


class LearningActionNamesTests(unittest.TestCase):
    """2026-12-20: the profile list showed tool ids such as "patch_text"."""

    def test_every_action_has_a_turkish_name(self):
        from yaver_linux.learning.qt_bridge import _action_label_tr
        self.assertEqual(_action_label_tr("files", "read_text"), "Dosya okuma")
        for app, kind in (("files", "patch_text"), ("files", "rename"), ("files", "list"), ("files", "mkdir"),
                          ("org.kde.kcalc", "inspect_region"), ("files", "henuz_bilinmeyen_arac")):
            label = _action_label_tr(app, kind)
            self.assertNotIn("_", label)
            self.assertNotEqual(label.casefold(), kind)

    def test_a_registered_tool_without_a_short_label_uses_its_title(self):
        from yaver_linux.agent.registry import CapabilityRegistry
        from yaver_linux.learning.qt_bridge import _action_label_tr
        with tempfile.TemporaryDirectory() as td:
            FileOperationService(Path(td)).register_capabilities(CapabilityRegistry())
        self.assertEqual(_action_label_tr("files", "list"), "Klasör içeriğini listele")


class UnverifiedInputIsNotFailureTests(unittest.TestCase):
    """2026-12-20: working clicks were shown as "0/39" because a sent click never verifies itself."""

    def test_only_proven_results_count_as_success_or_failure(self):
        from yaver_linux.agent.runtime import RuntimeToolRecord
        from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
        from yaver_linux.learning.store import LearningStore
        with tempfile.TemporaryDirectory() as td:
            store = LearningStore(Path(td) / "learning.sqlite3")
            self.addCleanup(store.close)
            bridge = SharedLearningRuntimeBridge(store)
            names = ("desktop.click", "desktop.scroll", "desktop.get_app_state")
            records = [RuntimeToolRecord(str(i), cap, "", "", ok, "", verified=verified, arguments_digest=str(i), elapsed_ms=40)
                       for i, (cap, ok, verified) in enumerate((("desktop.click", True, False), ("desktop.click", True, None),
                                                                ("desktop.scroll", False, False), ("desktop.get_app_state", True, True)))]
            bridge.record_runtime_turn(
                status="completed", provider="codex", model_id="sinama", mode="root", scope="chat", query="pencereyi oku",
                records=records, registry={n: types.SimpleNamespace(read_only=n.endswith("state")) for n in names},
                lesson_ids=[], skill_slugs=[], duration_ms=0)
            rows = {r["action_kind"]: (r["success_count"], r["sample_count"]) for r in bridge.desktop_profiler.list_profiles()}
            self.assertEqual(rows, {"scroll": (0, 1), "get_app_state": (1, 1)})


class CloseAfterSaveQuestionTests(unittest.TestCase):
    """2026-12-20: KWrite asked about saving, was then closed, and the turn still ended as "Kısmen tamamlandı"."""

    def _status(self, *lists):
        from yaver_linux.agent.runtime import RuntimeToolRecord
        from yaver_linux.agent.turn_outcome import assess_turn_outcome
        rows = [RuntimeToolRecord("0", "desktop.close_app", "", "", False, "pencere hâlâ açık", verified=False,
                                  arguments_digest="0", data={"app_id": "org.kde.kwrite.desktop"})]
        for i, apps in enumerate(lists, 1):
            rows.append(RuntimeToolRecord(str(i), "desktop.list_windows", "", "", True, "", verified=True, arguments_digest=str(i),
                                          data={"windows": [{"window_id": w, "app_id": w.split("#")[0] or None} for w in apps]}))
        return assess_turn_outcome(rows, is_read_only=lambda c: c != "desktop.close_app").status

    def test_a_listed_window_that_disappears_settles_the_close(self):
        self.assertEqual(self._status(["org.kde.kwrite", "brave"], ["brave"]), "completed")
        # Live case: an unnamed window was on screen when the list was read.
        self.assertEqual(self._status(["org.kde.kwrite", "org.kde.kwrite#soru", "brave"], ["brave", "#adsiz"]), "completed")

    def test_a_close_stays_open_without_that_proof(self):
        self.assertEqual(self._status(["org.kde.kwrite", "brave"]), "failed")
        self.assertEqual(self._status(["brave"]), "failed")  # never listed: the list may use another name
        self.assertEqual(self._status(["org.kde.kwrite"], []), "failed")
        self.assertEqual(self._status(["org.kde.kwrite", "org.kde.kwrite#soru", "brave"], ["org.kde.kwrite#soru", "brave"]), "failed")
        self.assertEqual(self._status(["org.kde.kwrite", "brave"], ["brave"], ["org.kde.kwrite", "brave"]), "failed")

    def test_the_same_short_answer_is_not_shown_twice(self):
        from yaver_linux.controller import integrate_round_answer
        self.assertEqual(integrate_round_answer("İkisini de kapattım.", "İkisini de kapattım."), "İkisini de kapattım.")
        self.assertIn("Ek bilgi.", integrate_round_answer("Uzun bir ilk yanıt. " * 30, "Ek bilgi."))


class TypingInsideABatchTests(unittest.TestCase):
    """2026-12-20: text typed and read back through desktop.run_batch was reported as "henüz yazılmadı"."""

    def test_only_a_successful_writing_step_counts(self):
        from yaver_linux.agent.continuation import _wrote_content
        def batch(steps):
            return types.SimpleNamespace(capability="desktop.run_batch", ok=True, data={"steps": steps})
        focus, typed = {"action": "focus_app", "ok": True}, {"action": "type_text", "ok": True}
        self.assertTrue(_wrote_content(batch([focus, typed])))
        self.assertTrue(_wrote_content(batch({"count": 14, "sample": [focus, typed]})))
        self.assertFalse(_wrote_content(batch([focus, {"action": "click", "ok": True}])))
        self.assertFalse(_wrote_content(batch([focus, {"action": "type_text", "ok": False}])))
        self.assertTrue(_wrote_content(types.SimpleNamespace(capability="desktop.type_text", ok=True, data={})))
        self.assertFalse(_wrote_content(types.SimpleNamespace(capability="desktop.type_text", ok=False, data={})))


class ArchiveOfChosenFilesTests(unittest.TestCase):
    """2026-12-20: zipping three chosen files left copy folders, one with a price list that had to stay private."""

    def test_chosen_files_are_packed_without_copies_and_without_losing_equal_names(self):
        import zipfile
        from yaver_linux.agent.documents import ArchiveAndDocumentService
        from yaver_linux.security import PolicyError
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "eski").mkdir()
            for name in ("a.txt", "b.txt", "gizli.csv", "eski/a.txt"):
                (root / name).write_text(name)
            docs = ArchiveAndDocumentService(FileOperationService(root))
            def pack(**kw):
                self.assertTrue(docs.create_archive(kw.pop("source", ""), "c.zip", overwrite=True, **kw)["verified"])
                with zipfile.ZipFile(root / "c.zip") as z:
                    return {n: z.read(n).decode() for n in z.namelist()}
            self.assertEqual(pack(sources=["a.txt", "b.txt", "a.txt"]), {"a.txt": "a.txt", "b.txt": "b.txt"})
            self.assertEqual(pack(sources=["a.txt", "eski/a.txt"]), {"a.txt": "a.txt", "eski/a.txt": "eski/a.txt"})
            self.assertFalse([n for n in pack(source=str(root)) if n.endswith("c.zip")])
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["a.txt", "b.txt", "c.zip", "eski", "gizli.csv"])
            for bad in ([], ["yok.txt"], ["a.txt", "/etc/hostname"], ["a.txt", "../disari.txt"]):
                with self.assertRaises(PolicyError):
                    docs.create_archive("", "d.zip", sources=bad)
            self.assertFalse((root / "d.zip").exists())


class OtherConversationWishTests(unittest.TestCase):
    """2026-12-20: "fiyatlar gizli kalsın", said once in an older chat, silently dropped a file in a new one."""

    def test_wish_from_another_conversation_is_marked_as_not_applying(self):
        from yaver_linux.controller import archive_context_header
        from yaver_linux.memory_store import MemoryStore
        with tempfile.TemporaryDirectory() as td:
            store = MemoryStore(td)
            try:
                store.append_turn("eski", [{"role": "user", "text": "Teklif tablosu zip dosyasında olmasın"},
                                           {"role": "assistant", "text": "Teklif tablosu zip dosyasından çıkarıldı"}])
                other = store.context("teklif tablosu ile zip dosyası hazırla", "yeni")
                same = store.context("teklif tablosu ile zip dosyası hazırla", "eski")
            finally:
                store.close()
        self.assertIn("related_history", {i["type"] for i in other})
        self.assertIn("BAŞKA bir sohbettendir", archive_context_header(other))
        self.assertIn("conversation", {i["type"] for i in same})
        self.assertNotIn("BAŞKA bir sohbettendir", archive_context_header(same))
        self.assertTrue(archive_context_header(same).startswith("\n[ARŞİV / HAFIZA:"))


class TextSearchSaysWhatItSkippedTests(unittest.TestCase):
    """2026-12-20: an unreadable PDF counted as searched, so the answer never mentioned it."""

    def test_unread_documents_and_large_files_are_named(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "a.txt").write_text("asansör bakımı")
            (root / "s.pdf").write_bytes(b"%PDF-1.4\nbozuk")
            (root / "t.docx").write_bytes(b"PK\x03\x04\x00\x00")
            (root / "foto.png").write_bytes(b"\x89PNG\x00")
            (root / "buyuk.log").write_text("x" * 1_500_001)
            res = FileOperationService(root).search_text("asansör")
            self.assertEqual((res["files_scanned"], res["match_count"]), (1, 1))
            self.assertEqual([Path(p).name for p in res["not_searched"]], ["buyuk.log", "s.pdf", "t.docx"])
            self.assertIn("s.pdf", res["summary"])
            only_text = FileOperationService(root).search_text("asansör", glob="*.txt")
            self.assertNotIn("not_searched", only_text)

    def test_turkish_capitals_match(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "a.txt").write_text("IŞIK gideri\nİSTANBUL şubesi\n")
            files = FileOperationService(root)
            for query in ("ışık", "istanbul", "IŞIK", "İstanbul"):
                self.assertEqual(files.search_text(query)["match_count"], 1, query)
            self.assertEqual(files.search_text("ışık", case_sensitive=True)["match_count"], 0)


class RefusedPathNamesAllowedFoldersTests(unittest.TestCase):
    """2026-12-20: "fotograflar" was taken for the owner's Pictures; after the refusal nobody looked in the workspace."""

    def test_refusal_names_folders_of_the_allowed_area_only(self):
        from yaver_linux.security import PolicyError
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as other:
            root = Path(td).resolve()
            for name in ("fotograflar", ".gizli"):
                (root / name).mkdir()
            (Path(other) / "kisisel").mkdir()
            files = FileOperationService(root)
            with self.assertRaises(PolicyError) as caught:
                files.resolve_safe_path(other, must_exist=True)
            text = str(caught.exception)
            self.assertIn("erişim reddedildi", text)
            self.assertIn("fotograflar", text)
            self.assertNotIn(".gizli", text)
            self.assertNotIn("kisisel", text)
            with mock.patch("yaver_linux.agent.files.Path.home", return_value=root), self.assertRaises(PolicyError) as home:
                files.resolve_safe_path(other, must_exist=True)
            self.assertNotIn("fotograflar", str(home.exception))


class PhotoDateInListingTests(unittest.TestCase):
    """2026-12-20: photos could not be sorted by the month they were taken; no tool read that date."""

    def test_listing_gives_the_date_taken_and_never_guesses_it(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "alt").mkdir()
            exif = Image.Exif()
            exif.get_ifd(0x8769)[36867] = "2026:07:14 10:20:00"
            Image.new("RGB", (8, 8)).save(root / "alt" / "deniz.jpg", exif=exif)
            blank = Image.Exif()
            blank.get_ifd(0x8769)[36867] = "0000:00:00 00:00:00"
            Image.new("RGB", (8, 8)).save(root / "alt" / "sifir.jpg", exif=blank)
            Image.new("RGB", (8, 8)).save(root / "alt" / "tarihsiz.png")
            (root / "alt" / "bozuk.jpg").write_bytes(b"bozuk")
            (root / "alt" / "not.txt").write_text("x")
            files = FileOperationService(root)
            for listing in (files.list_directory("alt"), files.list_directory("", recursive=True)):
                taken = {Path(e["name"]).name: e.get("taken") for e in listing["entries"] if e["kind"] == "dosya"}
                self.assertEqual(taken, {"deniz.jpg": "14.07.2026 10:20", "sifir.jpg": "bilinmiyor",
                                         "tarihsiz.png": "bilinmiyor", "bozuk.jpg": "bilinmiyor", "not.txt": None})


class RestoreFromTrashTests(unittest.TestCase):
    """2026-12-20: Yaver called trashing "reversible" but could not bring its own trashed files back."""

    def test_items_return_to_their_folders_and_nothing_is_replaced(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "alt").mkdir()
            names = ("a b.txt", "alt/ç%20.txt", "alt/klasor/ic.txt")
            (root / "alt/klasor").mkdir()
            for name in names:
                (root / name).write_text(name)
            files = FileOperationService(root)
            gone = [str(root / "a b.txt"), str(root / "alt")]
            self.assertTrue(files.trash_batch(gone)["verified"])
            self.assertFalse((root / "alt").exists())
            back = files.restore_trashed(gone)
            self.assertTrue(back["ok"], back)
            self.assertEqual({n: (root / n).read_text() for n in names}, {n: n for n in names})
            self.assertEqual(list((root / ".jarvis_trash/info").iterdir()), [])
            # A file written meanwhile at the same place stays; the trashed one stays in the trash.
            files.trash_item("a b.txt")
            (root / "a b.txt").write_text("yeni")
            self.assertFalse(files.restore_trashed(["a b.txt"])["ok"])
            self.assertEqual((root / "a b.txt").read_text(), "yeni")
            self.assertEqual(len(list((root / ".jarvis_trash/info").iterdir())), 1)
            for bad in ("/etc/yok.txt", "../yok.txt", "hic_atilmadi.txt"):
                self.assertFalse(files.restore_trashed([bad])["ok"], bad)

    def test_desktop_trash_record_is_used_for_the_home_folder(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td).resolve()
            for sub in ("data/Trash/files", "data/Trash/info"):
                (home / sub).mkdir(parents=True)
            (home / "data/Trash/files/not.2.txt").write_text("x")
            (home / "data/Trash/info/not.2.txt.trashinfo").write_text(f"[Trash Info]\nPath={home}/Notlar/not.txt\n")
            with mock.patch("yaver_linux.agent.files.Path.home", return_value=home), \
                    mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(home / "data")}):
                res = FileOperationService(home).restore_trashed([str(home / "Notlar/not.txt")])
            self.assertTrue(res["ok"], res)
            self.assertEqual((home / "Notlar/not.txt").read_text(), "x")


@unittest.skipUnless(all(Path("/usr/bin", t).is_file() for t in ("pdfunite", "pdfseparate", "bwrap", "magick")), "poppler, bwrap, magick")
class CombinePdfTests(unittest.TestCase):
    """2026-12-20: three papers for one PDF came back as presentation slides; no tool could join PDF pages."""

    def test_join_pick_and_reorder_without_touching_the_sources(self):
        import re
        import subprocess
        from PIL import Image
        from yaver_linux.agent.format_convert import FormatConversionService
        from yaver_linux.security import PolicyError
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            (root / "a.txt").write_text("DİLEKÇE\nŞükrü Ağaoğlu\n")
            (root / "b.md").write_text("# Ek Belgeler\n\n- Ruhsat\n")
            Image.new("RGB", (900, 600), "red").save(root / "c.png")
            before = {f.name: f.read_bytes() for f in root.iterdir()}
            service = FormatConversionService(FileOperationService(root))

            def read(result):
                self.assertTrue(result["ok"], result)
                path = result["output_path"]
                info = subprocess.run(["pdfinfo", "-l", "99", path], capture_output=True, text=True).stdout
                text = subprocess.run(["pdftotext", path, "-"], capture_output=True, text=True).stdout.split("\f")[:-1]
                return [" ".join(t.split()) for t in text], re.findall(r"size:\s+([\d.]+) x ([\d.]+)", info)

            whole = service.combine_pdf([{"path": n} for n in ("a.txt", "b.md", "c.png")], "hepsi.pdf")
            text, sizes = read(whole)
            self.assertEqual(len(text), 3)
            self.assertIn("Şükrü Ağaoğlu", text[0])
            self.assertIn("Ruhsat", text[1])
            for w, h in sizes:
                self.assertAlmostEqual(min(float(w), float(h)), 595, delta=3)
                self.assertAlmostEqual(max(float(w), float(h)), 842, delta=3)
            moved, _ = read(service.combine_pdf([{"path": "hepsi.pdf", "pages": "3,1-2"}], "sirali.pdf"))
            self.assertEqual(moved, [text[2], text[0], text[1]])
            from yaver_linux.agent.documents import ArchiveAndDocumentService
            seen = ArchiveAndDocumentService(FileOperationService(root)).read_document("sirali.pdf")
            self.assertEqual([p["page"] for p in seen["pages"]], [2, 3])
            self.assertEqual((seen["page_count"], seen["pages_without_text"]), (3, [1]))
            self.assertIn("metin yok", seen["summary"])
            again = service.combine_pdf([{"path": "hepsi.pdf", "pages": "2"}], "hepsi.pdf")
            self.assertEqual(read(again)[0], [text[1]])
            self.assertEqual(Path(again["output_path"]).name, "hepsi (2).pdf")
            for bad in ("9", "x", "0"):
                self.assertFalse(service.combine_pdf([{"path": "hepsi.pdf", "pages": bad}], "yok.pdf")["ok"], bad)
            with self.assertRaises(PolicyError):
                service.combine_pdf([{"path": "/etc/hostname"}], "yok.pdf")
            self.assertEqual({n: (root / n).read_bytes() for n in before}, before)
            self.assertEqual(sorted(f.name for f in root.iterdir()),
                             ["a.txt", "b.md", "c.png", "hepsi (2).pdf", "hepsi.pdf", "sirali.pdf"])


class WakePhraseNearMissTests(unittest.TestCase):
    """2026-12-20: 6 of 60 synthetic "Yaver uyan" calls were heard as "Yarar uyan" and similar, and ignored."""

    def test_near_misses_wake_but_real_sentences_do_not(self):
        from yaver_linux.audio.wake_word import match_wake_phrase
        for heard in ("Yarar uyan.", "Yağlar uyan.", "Yavar uyan", "Yaver uyan."):
            self.assertTrue(match_wake_phrase(heard)[0], heard)
        self.assertEqual(match_wake_phrase("Yarar uyan, saat kaç?"), (True, "saat kaç"))
        for other in ("Yarın uyan.", "Yarın uyandır beni", "Yarar var mı?", "Yavaş uyan", "Yazar uyandı", "Yağlar bu ya.",
                      "Yatar uyanır", "Yarar uyandırmak", "Hadi uyan", "Yağmur yağar uyan"):
            self.assertFalse(match_wake_phrase(other)[0], other)


class LauncherIdTests(unittest.TestCase):
    """2026-12-20: "systemsettings" was refused as ambiguous because every settings module runs that program."""

    def test_the_launcher_named_like_the_query_wins_over_others_running_the_same_program(self):
        import json
        from yaver_linux.actions.desktop import DesktopRegistry
        rows = [{"id": i, "name": n, "program": "/usr/bin/ayarlar", "launchable": True, "reason": "", "aliases": ["ayarlar"]}
                for i, n in (("kcm_bir.desktop", "Bir"), ("ayarlar.desktop", "Sistem Ayarları"), ("kcm_iki.desktop", "İki"))]
        registry = DesktopRegistry()
        with mock.patch.object(registry, "discover", return_value=rows):
            self.assertEqual(json.loads(registry.resolution("ayarlar")["target"])["id"], "ayarlar.desktop")
        with mock.patch.object(registry, "discover", return_value=[r for r in rows if r["id"] != "ayarlar.desktop"]):
            self.assertIn("choices", registry.resolution("ayarlar"))  # still asks when nothing singles one out


class AfterImageTests(unittest.TestCase):
    """2026-12-20: every scroll (12/12) and most clicks (16/24) were followed by a separate screenshot turn."""

    SHOT = {"ok": True, "fresh_image": True, "image_data_url": "data:image/png;base64,AAA", "width": 1280, "height": 720,
            "image_to_logical_scale": {"x": 1.5, "y": 1.5}}

    def setUp(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        self.a = DesktopBackendAdapter(portal_session=mock.Mock(), portal_input=mock.Mock(), input_allowed=lambda: True)

    def run_it(self, result, capture_after=None, shot=None):
        with mock.patch.object(self.a, "capture_authorized_screen", return_value=shot or self.SHOT) as cap:
            return self.a._with_after_image(result, capture_after, settle_s=0), cap

    def test_no_picture_when_the_model_does_not_work_from_screenshots(self):
        out, cap = self.run_it({"ok": True, "summary": "x"})
        cap.assert_not_called()
        self.assertNotIn("image_data_url", out)

    def test_visual_work_gets_the_resulting_screen_with_its_scale(self):
        import time
        self.a._last_capture_mono = time.monotonic()
        out, _ = self.run_it({"ok": True, "verified": False, "summary": "Tıklandı."})
        self.assertEqual(out["image_to_logical_scale"], {"x": 1.5, "y": 1.5})
        self.assertIs(out["verified"], False)  # a picture is for the model to judge; it does not verify by itself
        self.assertIn("yeniden yakalama gerekmez", out["summary"])

    def test_failed_input_explicit_off_and_stale_frames_stay_without_picture(self):
        import time
        self.a._last_capture_mono = time.monotonic()
        self.assertEqual(self.run_it({"ok": False})[0], {"ok": False})
        self.assertEqual(self.run_it({"ok": True}, capture_after=False)[0], {"ok": True})
        self.assertEqual(self.run_it({"ok": True}, shot=dict(self.SHOT, fresh_image=False))[0], {"ok": True})


class SettledFrameTests(unittest.TestCase):
    """2026-12-20: every fresh frame of a still screen waited ~250 ms for an identical resend."""

    def stream(self, *, gap, frame_after_change, age=0.05):
        import time
        from yaver_linux.actions.portal import LivePipeWireStream
        s = LivePipeWireStream(-1, 1, autostart=False)
        s._running, s._frame, s._seq = True, b"jpeg", 7
        s._change_ts = time.monotonic() - age
        s._change_gap, s._frame_ts = gap, s._change_ts + frame_after_change
        return s

    def test_a_still_screen_returns_the_current_frame_at_once(self):
        self.assertEqual(self.stream(gap=0.25, frame_after_change=0.02).settled_frame()[0], 7)

    def test_moving_stale_paused_or_undelivered_frames_are_never_called_current(self):
        self.assertIsNone(self.stream(gap=0.03, frame_after_change=0.02).settled_frame())
        self.assertIsNone(self.stream(gap=0.25, frame_after_change=0.02, age=2).settled_frame())
        self.assertIsNone(self.stream(gap=0.25, frame_after_change=-0.02).settled_frame(wait_timeout_s=0.01))
        paused = self.stream(gap=0.25, frame_after_change=0.02)
        paused._idle_paused = True
        self.assertIsNone(paused.settled_frame())


class KwinWorkerRecoveryTests(unittest.TestCase):
    """2026-12-20: after a long idle one late KWin answer blocked every later window read for minutes."""

    def test_a_stalled_connection_is_replaced_and_its_backlog_skipped(self):
        import threading
        from yaver_linux.agent import kwin_native as k
        release, ran, channels = threading.Event(), [], []

        class Channel:
            def __init__(self):
                channels.append(self)

            def run(self, body, extra):
                if body == "stuck":
                    release.wait(5)
                ran.append(body)
                return "owner", body

            def close(self):
                pass

        with mock.patch.object(k, "_Channel", Channel), mock.patch.object(k, "_worker", None):
            worker = k._worker = k._Worker()
            with self.assertRaises(k.WorkerStalled):
                worker.call("stuck", {}, timeout=0.05)
            with self.assertRaises(k.WorkerStalled):
                worker.call("late", {}, timeout=0.05)
            release.set()
            self.assertEqual(worker.call("next", {}, timeout=2), ("owner", "next"))
            self.assertNotIn("late", ran)
            with mock.patch.object(worker, "call", side_effect=k.WorkerStalled("x")), self.assertRaises(TimeoutError):
                k._call("any", {})
            self.assertEqual(k._call("fresh", {}), ("owner", "fresh"))
            self.assertEqual(len(channels), 2)
            k.shutdown()


class SteamInventoryTests(unittest.TestCase):
    """2026-12-20: "which games are installed" ended partial although Steam's own records say it exactly."""

    def test_games_and_support_parts_are_told_apart(self):
        from yaver_linux.agent.app_install import AppInstallService
        games = [{"appid": "10", "name": "Örnek Oyun", "executable": ""}, {"appid": "20", "name": "Proton Experimental", "executable": ""}]
        library = mock.Mock(problems=["/x/steamapps/appmanifest_30.acf"], checked=[])
        library.discover.return_value = games
        service = AppInstallService.__new__(AppInstallService)
        with mock.patch("yaver_linux.actions.steam.SteamLibrary", return_value=library):
            result = service.inspect_installed_software(query="steam", include_running=False)
        kinds = {i["name"]: i["source"] for i in result["items"]}
        self.assertEqual(kinds["Örnek Oyun"], "steam_oyunu")
        self.assertEqual(kinds["Proton Experimental"], "steam_bileşeni")
        self.assertIn("1 oyun kurulu; 1 kayıt", result["summary"])


class DispatchBoundaryTests(unittest.TestCase):
    """2026-12-20: only the spelling "yayımla" was guarded; "yayınla", "gönder" and "paylaş" buttons passed unseen."""

    def verdict(self, purpose, cap="desktop.click"):
        from yaver_linux.safety_constitution import assess_step_constitution
        from yaver_linux.security import Mode
        return assess_step_constitution(cap, {"x": 1, "y": 1, "purpose": purpose}, mode=Mode.ROOT).decision

    def test_every_usual_name_of_sending_is_guarded(self):
        for name in ("Konuyu yayınla", "Konuyu yayımla", "Yayınla düğmesi", "Cevabı gönder", "Gönder", "Konuyu paylaş", "Post thread"):
            self.assertEqual(self.verdict(name), "require_approval", name)

    def test_ordinary_targets_stay_free_of_cards(self):
        for name in ("Önizleme", "Yeni konu aç sayfasına git", "Gönderilenler klasörünü aç", "Paylaşım ayarlarını göster",
                     "Gönderi başlığı alanı", "Başlık alanına tıkla"):
            self.assertEqual(self.verdict(name), "allow", name)

    def test_the_users_own_request_needs_no_second_approval(self):
        from yaver_linux.agent.policy import user_explicitly_authorized_social_action as authorized
        send = {"x": 1, "y": 1, "purpose": "Gönder"}
        self.assertTrue(authorized("Ali'ye mesaj gönder: yarın geliyorum", "desktop.click", send))
        self.assertTrue(authorized("Konuyu yayınla", "desktop.click", {"purpose": "Konuyu yayınla"}))
        self.assertFalse(authorized("Taslağı yaz, sakın yayımlama", "desktop.click", {"purpose": "Konuyu yayınla"}))
        self.assertFalse(authorized("Taslağı editöre yaz", "desktop.click", send))

    def test_a_batch_cannot_carry_the_dispatch(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        from yaver_linux.agent import desktop_backend as module
        backend = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        backend.portal_click = mock.Mock()
        with mock.patch.object(module, "DesktopInputLease"):
            result = backend.portal_run_batch(steps=[{"action": "click", "args": {"x": 1, "y": 1, "purpose": "Gönder"}}])
        backend.portal_click.assert_not_called()
        self.assertFalse(result["ok"])
        self.assertIn("tek başına", str(result["steps"]))


class SeparateBrowserWallTests(unittest.TestCase):
    """2026-12-20: the forum was open and signed in, but a CAPTCHA in Yaver's separate browser ended the request."""

    ANSWER = ("Ayrı tarayıcı oturumundaki inceleme bot korumasına takıldı. Koruma aşılmadı.\n\n"
              "**Kısmi sonuç:** Taslak editöre yazılmadı.")

    def rec(self, cap, ok=True, summary="", **data):
        return types.SimpleNamespace(capability=cap, ok=ok, verified=ok, denied=False, summary_tr=summary, data=data)

    def decide(self, records, rounds=0):
        from yaver_linux.agent.continuation import CompletionLedger
        ledger = CompletionLedger(user_prompt="Taslağı forumun editörüne yaz ve önizle, yayımlama.")
        ledger.rounds = rounds
        return ledger.evaluate(self.ANSWER, records)

    def wall(self, cap="browser.navigate"):
        return self.rec(cap, False, "Sayfada CAPTCHA / bot koruması tespit edildi", blocked_by_captcha=True)

    def test_the_users_open_browser_keeps_the_request_alive_once(self):
        records = [self.rec("desktop.open_url"), self.rec("desktop.capture_screen"), self.wall()]
        decision = self.decide(records)
        self.assertTrue(decision.should_continue, decision)
        self.assertIn("kullanıcının kendi tarayıcısındaki", decision.continuation_prompt)
        self.ANSWER = "Brave'de de CAPTCHA çıktı; çözmedim.\n\n**Kısmi sonuç:** Taslak yazılmadı."
        self.assertFalse(self.decide(records, rounds=1).should_continue)

    def test_a_page_asked_for_in_the_users_browser_is_tried_there_once(self):
        """2026-12-22: "tarayıcıda aç" ended at the separate browser's wall although the site opens in the user's browser."""
        from yaver_linux.agent.continuation import CompletionLedger
        answer = "Site insan doğrulaması istediği için tamamlayamadım.\n\nKısmi sonuç: Başlıklar doğrulanamadı."
        for prompt, records, goes_on in (
            ("Forumun projeler bölümünü tarayıcıda aç ve ilk başlığı söyle", [self.wall()], True),
            ("Brave'de forumu aç ve ilk başlığı söyle", [self.wall()], True),
            ("Forumdaki ilk başlığı söyle", [self.wall()], False),
            ("Forumu tarayıcıda aç", [self.wall("desktop.capture_screen")], False),
            ("Forumu tarayıcıda aç", [self.wall(), self.rec("desktop.open_url", False, "açılamadı")], False),
        ):
            ledger = CompletionLedger(user_prompt=prompt)
            decision = ledger.evaluate(answer, records)
            self.assertEqual(decision.should_continue, goes_on, (prompt, decision))
            if goes_on:
                self.assertIn("desktop_open_url", decision.continuation_prompt)
                self.assertFalse(ledger.evaluate(answer, records + [self.wall("desktop.capture_screen")]).should_continue)

    def test_a_wall_in_the_users_browser_or_without_it_still_stops(self):
        self.assertFalse(self.decide([self.wall()]).should_continue)
        self.assertFalse(self.decide([self.rec("desktop.open_url"), self.wall("desktop.capture_screen")]).should_continue)


class DomainGuideTests(unittest.TestCase):
    """Field rules left the permanent prompt; they must still reach the model before they are needed."""

    def test_each_field_is_told_once_per_turn(self):
        from yaver_linux.agent.strategy_monitor import TurnStrategyMonitor
        monitor = TurnStrategyMonitor()
        self.assertIn("unsafe_shutdowns", monitor.with_guide("system.hardware_inventory", ""))
        self.assertEqual(monitor.with_guide("system.storage_health", "not"), "not")
        self.assertIn("kapsam dışı dosyayı harici barındırmaya yükleme", monitor.with_guide("desktop.capture_screen", ""))
        monitor.reset()
        self.assertTrue(monitor.with_guide("system.storage_health", ""))

    def test_safety_boundaries_stay_in_the_permanent_prompt(self):
        from yaver_linux.agent.codex_runtime import build_base_instructions
        text = build_base_instructions()
        for rule in ("kapsam dışı dosyayı harici barındırmaya yükleme", "CAPTCHA, hız sınırını aşma", "onun adına giriş yapma",
                     "asla sohbette veya sesle parola isteme", "Engellenen eylemi başka araçla deneme"):
            self.assertIn(rule, text)


class UntestedAccessClaimTests(unittest.TestCase):
    """2026-12-20: "izin salt okunur" without calling a single writing tool; the files stayed where they were."""
    CLAIM = ("`dagınik` klasöründeki 6 dosya tespit edildi; ancak mevcut dosya sistemi izni salt okunur olduğu için alt "
             "klasörler oluşturulup dosyalar taşınamadı.")

    def decide(self, text, records, full_access=True):
        from yaver_linux.agent.continuation import CompletionLedger
        return CompletionLedger(user_prompt="klasörü düzenle").evaluate(
            text, records, is_read_only=lambda c: c == "files.list", full_access=full_access)

    def rec(self, cap, ok=True):
        from types import SimpleNamespace
        return SimpleNamespace(capability=cap, ok=ok, verified=ok, denied=False, arguments_digest="", targets=(), summary_tr=cap, data={}, elapsed_ms=1)

    def test_the_claim_is_sent_back_until_a_tool_was_tried(self):
        for records in ([self.rec("files.list")], []):
            d = self.decide(self.CLAIM, records)
            self.assertTrue(d.should_continue)
            self.assertIn("Yaver araçları yazabilir", d.continuation_prompt)

    def test_a_real_refusal_advice_mode_and_plain_facts_are_left_alone(self):
        from yaver_linux.agent.continuation import unfounded_access_claim
        self.assertFalse(unfounded_access_claim(self.CLAIM, [self.rec("files.move", ok=False)]))
        self.assertNotIn("access:untested", str(self.decide(self.CLAIM, [], full_access=False).detected_issues))
        self.assertFalse(unfounded_access_claim("Disk salt okunur bağlanmış. 6 dosya taşındı.", []))


if __name__ == "__main__":
    unittest.main()
