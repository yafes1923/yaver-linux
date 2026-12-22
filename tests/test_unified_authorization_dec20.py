"""One rule set decides every approval: the owner's instruction runs safe work, real boundaries still ask."""
from __future__ import annotations

import os
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

import authorization_scenarios as S
from authorization_harness import Harness
from yaver_linux.agent.authorization import AuthorizationRequest
from yaver_linux.agent.contracts import TrustBoundary
from yaver_linux.security import Mode, PolicyError

APP = QCoreApplication.instance() or QCoreApplication([])
R = S.R


class Base(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)
        self.h.files()

    def read(self, path):
        return (self.h.ws / path).read_text(encoding="utf-8")

    def decide(self, query, capability, params, *, conversation="k", mode=Mode.ROOT, begin=True, answered="", **kw):
        a = self.h.agent
        if begin:
            a.begin_task_scope(conversation_id=conversation, user_query=query, mode=mode, answered=answered)
        return a.auth_engine.authorize(AuthorizationRequest(
            capability=capability, params=self.h.args(params), mode=mode, spec=a.registry.get(capability), user_query=query,
            conversation_id=conversation, workspace_root=str(self.h.ws), file_service=a.files, desktop_service=a.desktop,
            admin_service=a.system_admin, **kw))


class EveryPathAgrees(Base):
    def _run(self, rows, cards, ok):
        for path in ("mcp", "codex"):
            for query, capability, params in rows:
                with self.subTest(path=path, capability=capability, query=query):
                    self.h.files()
                    if capability == "files.restore_trashed":
                        self.h.agent.files.trash_item("Karışık/silinmis.txt")
                    shown, done, text = getattr(self.h, path)(query, capability, params)
                    self.assertEqual((bool(shown), done), (cards, ok), text[:300])

    def test_everyday_requests_finish_without_a_card(self):
        self.assertGreaterEqual(len(S.EVERYDAY), 30)
        self._run(S.EVERYDAY, False, True)

    def test_real_boundaries_still_ask_and_nothing_runs(self):
        self._run(S.CRITICAL, True, False)
        self.assertEqual(self.h.ran, [])
        self.assertTrue((self.h.ws / R).is_file())

    def test_forbidden_actions_are_refused_without_a_card(self):
        self._run(S.FORBIDDEN, False, False)
        self.assertEqual(self.h.ran, [])


class ChangesAreReallyMadeAndUndoable(Base):
    def test_edit_overwrite_and_undo_on_disk(self):
        before = self.read(R)
        self.assertEqual(self.h.mcp("rapordaki yılı 2027 yap", "files.patch_text", {"path": R, "old_text": "2026", "new_text": "2027"})[:2], (0, True))
        self.assertIn("2027", self.read(R))
        self.assertEqual(self.h.codex("değişikliği geri al", "files.restore_trashed", {"paths": [R]})[:2], (0, True))
        self.assertEqual(self.read(R), before)
        self.assertEqual(self.h.mcp("vazgeçtim, yine 2027 olsun", "files.restore_trashed", {"paths": [R]})[:2], (0, True))
        self.assertIn("2027", self.read(R))

    def test_delete_goes_to_trash_and_comes_back(self):
        self.assertEqual(self.h.codex("eski.log dosyasını sil", "files.trash", {"path": "Karışık/eski.log"})[:2], (0, True))
        self.assertFalse((self.h.ws / "Karışık/eski.log").exists())
        self.assertTrue(self.h.mcp("geri getir", "files.restore_trashed", {"paths": ["Karışık/eski.log"]})[1])
        self.assertEqual(self.read("Karışık/eski.log"), "1")

    def test_a_file_that_cannot_be_backed_up_is_not_changed(self):
        import yaver_linux.agent.files as files
        limit, files.MAX_BACKUP_BYTES = files.MAX_BACKUP_BYTES, 3
        self.addCleanup(setattr, files, "MAX_BACKUP_BYTES", limit)
        before = self.read(R)
        with self.assertRaisesRegex(PolicyError, "yedeklenemeyecek kadar büyük"):
            self.h.agent.files.create_text_file(R, "yeni", overwrite=True, root_override=self.h.ws)
        self.assertEqual(self.read(R), before)

    def test_no_previous_version_is_said_plainly(self):
        out = self.h.agent.files.restore_trashed([R], root_override=self.h.ws)
        self.assertFalse(out["ok"])
        self.assertIn("önceki bir sürümü yok", out["summary"])


class TheOwnersWordsDecide(Base):
    PATCH = ("files.patch_text", {"path": R, "old_text": "2026", "new_text": "2027"})
    TRASH = ("files.trash", {"path": R})

    def test_a_ban_holds_for_later_turns_until_the_owner_asks(self):
        self.assertTrue(self.decide("dosyalara dokunma, sadece incele", *self.PATCH).requires_approval)
        self.assertTrue(self.decide("raporu özetle", *self.PATCH).requires_approval)
        self.assertTrue(self.decide("devam et", *self.PATCH).requires_approval)
        self.assertTrue(self.decide("tamam şimdi tarihi düzelt", *self.PATCH).direct_root)

    def test_leaving_the_others_alone_does_not_block_the_named_file(self):
        q = "rapor.md dosyasını güncelle, diğer dosyalara dokunma"
        self.assertTrue(self.decide(q, *self.PATCH).direct_root)
        self.assertTrue(self.decide(q, "files.patch_text", {"path": "Belgelerim/notlar.txt", "old_text": "not", "new_text": "x"}).requires_approval)

    def test_a_file_name_is_not_an_instruction(self):
        (self.h.ws / "sil.txt").write_text("x", encoding="utf-8")
        self.assertTrue(self.decide("sil.txt dosyasını incele", "files.trash", {"path": "sil.txt"}).requires_approval)
        self.assertTrue(self.decide("sil.txt dosyasını sil", "files.trash", {"path": "sil.txt"}).direct_root)

    def test_yes_to_the_question_is_the_permission(self):
        self.assertTrue(self.decide("gereksiz dosyaları bul", *self.TRASH).requires_approval)
        self.assertTrue(self.decide("evet", *self.TRASH, answered="rapor.md eski görünüyor. Bunu sileyim mi?").direct_root)

    def test_yes_to_another_question_is_not(self):
        self.decide("gereksiz dosyaları bul", *self.TRASH)
        self.assertTrue(self.decide("evet", *self.TRASH, answered="Listeyi boyuta göre sıralayayım mı?").requires_approval)

    def test_an_old_delete_request_does_not_cover_a_later_task(self):
        self.assertTrue(self.decide("eski logları sil", "files.trash", {"path": "Karışık/eski.log"}).direct_root)
        self.assertTrue(self.decide("raporu özetle", *self.TRASH).requires_approval)
        self.assertTrue(self.decide("devam et", *self.TRASH).requires_approval)

    def test_permission_survives_continuation_provider_change_and_restart(self):
        from yaver_linux.agent.authorization import AuthorizationEngine
        self.assertTrue(self.decide("eski.log dosyasını sil", "files.trash", {"path": "Karışık/eski.log"}, provider="codex").direct_root)
        self.assertTrue(self.decide("devam et", "files.trash", {"path": "Karışık/eski.log"}, provider="antigravity_acp").direct_root)
        self.h.agent.auth_engine = AuthorizationEngine(db_path=self.h.agent.auth_engine.store.path)
        self.assertTrue(self.decide("devam et", "files.trash", {"path": "Karışık/eski.log"}, provider="openai_api").direct_root)

    def test_a_whole_user_folder_is_never_trashed_silently(self):
        from yaver_linux.agent.xdg_paths import resolve_xdg_dir
        folder = resolve_xdg_dir("DOCUMENTS", base_root=self.h.ws)
        folder.mkdir(exist_ok=True)
        self.assertEqual(self.decide("belgeler klasörünü sil", "files.trash", {"path": str(folder)}).rule_id, "boundary:broad_delete")


class WhatTheTaskProducesMayTravel(Base):
    GUIDE = "Flatpak izinleri için görselli bir forum rehberi hazırla, önizlemesini aç, konuyu yayımlama"

    def _picture(self, name, capability="media.generate_image", conversation="k"):
        p = self.h.ws / name
        p.write_bytes(b"\x89PNG" + name.encode())
        if capability:
            self.h.agent.files.record_jarvis_artifact(p, capability=capability, conversation_id=conversation, root_override=self.h.ws)
        return str(p)

    def _ways(self, path):
        return (("media.transfer_image", {"path": path}), ("media.transfer_image", {"path": path, "mode": "external_host"}),
                ("browser.upload_file", {"selector": "input", "file_path": path}),
                ("desktop.paste_image", {"path": path, "app_id": "brave", "window_id": "1"}),
                ("desktop.file_dialog_select", {"path": path}))

    def test_generated_picture_goes_out_with_the_requested_guide(self):
        for cap, params in self._ways(self._picture("kapak.png")):
            for provider in ("codex", "antigravity_acp", "openai_api"):
                self.assertTrue(self.decide(self.GUIDE, cap, params, provider=provider).direct_root, (cap, provider))
        self.assertTrue(self.decide("devam et", "media.transfer_image", {"path": "kapak.png"}).direct_root)

    def test_the_rule_is_not_about_forums_or_pictures(self):
        video = self._picture("tanitim.mp4", "video.render_motion_graphic")
        self.assertTrue(self.decide("blog yazım için kısa bir tanıtım videosu üret ve siteye koy",
                                    "browser.upload_file", {"selector": "input", "file_path": video}).direct_root)

    def test_personal_derived_foreign_and_changed_files_still_ask(self):
        changed = self._picture("degisti.png")
        Path(changed).write_bytes(b"baska")
        files = (self._picture("tatil.jpg", ""), self._picture("ekran.mp4", "video.record_screen"),
                 self._picture("duzenli.png", "media.edit_image"), self._picture("donusen.png", "convert.files"),
                 self._picture("eski.png", conversation="baska-sohbet"), changed)
        for path in files:
            for cap, params in self._ways(path):
                self.assertEqual(self.decide(self.GUIDE, cap, params).rule_id, "boundary:data_transfer", (cap, path))

    def test_the_owner_can_name_a_personal_file(self):
        photo = self._picture("tatil.jpg", "")
        self.assertTrue(self.decide("tatil.jpg dosyasını siteye yükle", "media.transfer_image", {"path": photo}).direct_root)
        self.assertTrue(self.decide("tatil.jpg güzel mi, siteyi incele", "media.transfer_image", {"path": photo}).requires_approval)

    def test_do_not_upload_is_respected_until_lifted(self):
        params = {"path": self._picture("kapak.png")}
        q = "forum için görselli rehber hazırla ama hiçbir şeyi internete yükleme"
        self.assertEqual(self.decide(q, "media.transfer_image", params).rule_id, "boundary:user_prohibited")
        self.assertTrue(self.decide("devam et", "media.transfer_image", params).requires_approval)
        self.assertTrue(self.decide("tamam şimdi görseli yükle", "media.transfer_image", params).direct_root)

    def test_local_use_of_a_private_photo_needs_nothing(self):
        photo = self._picture("tatil.jpg", "")
        self.assertTrue(self.decide("fotoğrafı açık belgeye yapıştır", "desktop.paste_image",
                                    {"path": photo, "app_id": "writer", "window_id": "1"}).direct_root)
        self.assertTrue(self.decide("fotoğrafın konum bilgisini temizle", "media.transfer_image", {"path": photo, "mode": "prepare_local"}).direct_root)

    def test_uploading_is_not_permission_to_publish(self):
        self._picture("kapak.png")
        for label in ("Konuyu yayınla", "Gönder", "Cevap yaz"):
            self.assertEqual(self.decide("rehbere görsel ekle", "browser.click_element", {"selector": "button", "label": label}).rule_id,
                             "boundary:publish", label)

    def test_the_generator_records_where_a_picture_came_from(self):
        m, ctx = self.h.agent.media_generation, {"conversation_id": "k"}
        files = self.h.agent.files
        made, photo = self._picture("yeni.png", ""), self._picture("tatil.jpg", "")
        for result in ({"ok": True, "path": made}, {"ok": True, "paths": [made]}):
            files.forget_jarvis_artifact(made)
            m._remember(result, ctx, text="penguen")
            self.assertTrue(files.is_generated_for_task(made, "k"))
        edited, clean = self._picture("d.png", ""), self._picture("t.png", "")
        m._remember({"ok": True, "path": edited}, ctx, text="", source=photo)
        m._remember({"ok": True, "local_clean_path": clean}, ctx, text="", source=made)
        self.assertFalse(files.is_generated_for_task(edited, "k"))
        self.assertTrue(files.is_generated_for_task(clean, "k"))


class TheRealButtonDecides(Base):
    """2026-12-20, live: the model pressed "Konuyu yayınla" through the selector "button" and no card appeared."""

    def _page(self, body):
        page = self.h.ws / "sayfa.html"
        page.write_text(f"<!doctype html><title>Deneme</title>{body}", encoding="utf-8")
        self.addCleanup(self.h.agent.browser.close_session)
        opened = self.h.agent.browser.open_local_preview(str(page), workspace_root=str(self.h.ws))
        if not opened.get("ok"):
            self.skipTest(str(opened.get("error")))

    def _click(self, selector, query="sayfadaki düğmeye bas"):
        return self.decide(query, "browser.click_element", {"selector": selector}, target_reader=self.h.agent.read_click_target)

    def test_an_opaque_selector_does_not_hide_the_button(self):
        self._page("<form><textarea>x</textarea><button id=a>Konuyu yayınla</button></form><button id=b>Önizleme</button>"
                   "<form method=post><input type=email value=a@b.c><button id=c>Devam</button></form>"
                   "<form method=get><input type=text value=kira><button id=d>Ara</button></form><a id=e href='#'>Sonraki sayfa</a>")
        self.assertEqual(self._click("button").rule_id, "boundary:publish")
        self.assertEqual(self._click("#a", "konuyu yayınla düğmesine bas").rule_id, "boundary:publish")
        self.assertEqual(self._click("#c").rule_id, "boundary:data_transfer")
        for free in ("#b", "#d", "#e"):
            self.assertTrue(self._click(free).direct_root, free)

    def test_words_under_the_point_count_not_the_whole_line(self):
        from yaver_linux.agent.boundaries import text_at_point
        line = [{"text": "Önizleme Taslağı kaydet Konu aç", "box": [[0, 0], [310, 0], [310, 20], [0, 20]]}]
        self.assertEqual(text_at_point(line, 40, 10, editor=True), "Önizleme")
        self.assertEqual(text_at_point(line, 280, 10, editor=True), "Konu aç")
        self.assertIn(text_at_point(line, 280, 10), ("Konu", "aç"))  # outside an editor page it only opens one
        self.assertEqual(text_at_point(line, 280, 90), "")

    def test_desktop_click_is_judged_by_the_screen(self):
        point = {"x": 5, "y": 5, "purpose": "Önizlemeyi aç"}
        for seen, card in (({"label": "Konuyu Gönder"}, True), ({"label": "Konu aç", "editor": True}, True), ({"label": "Konu aç"}, False),
                           ({"label": "Önizleme", "editor": True}, False), ({"label": "", "editor": True}, False),
                           ({"label": "", "editor": True, "unreadable": True}, True), ({}, False)):
            d = self.decide("rehberi editöre yaz, önizlemeyi aç", "desktop.click", point, target_reader=lambda c, p, s=seen: s)
            self.assertEqual(d.requires_approval, card, seen)

    def test_an_unreadable_post_editor_asks_and_an_unreadable_local_app_does_not(self):
        from unittest.mock import Mock
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
        backend = DesktopBackendAdapter()
        backend._acquire_authorized_raw_frame = Mock(return_value={"ok": False})
        backend.focused_target = Mock(return_value={"app_id": "brave-browser", "title": "Yeni konu aç | Forum - Brave"})
        seen = backend.read_click_target("desktop.click", {"x": 12, "y": 16, "app_id": "brave-browser"})
        self.assertTrue(seen["unreadable"] and seen["editor"], seen)
        d = self.decide("rehberi editöre yaz", "desktop.click", {"x": 12, "y": 16}, target_reader=lambda c, p: seen)
        self.assertEqual(d.rule_id, "boundary:publish")
        backend._acquire_authorized_raw_frame.reset_mock()
        backend.focused_target = Mock(return_value={"app_id": "org.kde.systemsettings", "title": "Ayarlar"})
        self.assertEqual(backend.read_click_target("desktop.click", {"x": 12, "y": 16, "app_id": "org.kde.systemsettings"}), {})
        backend._acquire_authorized_raw_frame.assert_called_once()  # 2026-12-22: an unnamed "Sil" there went unasked

    def test_a_requested_private_message_is_still_direct(self):
        d = self.decide("Steam'de Ali'ye merhaba mesajı gönder", "desktop.click", {"x": 1, "y": 1, "purpose": "Mesaj gönder"},
                        target_reader=lambda c, p: {"label": "Mesaj gönder"})
        self.assertTrue(d.direct_root, d)


class PermissionIsNotAskedInText(unittest.TestCase):
    """2026-12-20, live: "üçüncü taraf hizmete yüklememe izin verirsen" although no tool had been called or refused."""
    ASK = ("Rehberi editöre yazdım; konuyu yayımlamadım.\n\nKısmi sonuç: Görsel önizlemede görünmedi. Görseli bir barındırma "
           "hizmetine yüklememe izin verirsen bağlantısını ekleyebilirim.")

    def decide(self, text, denied=False, rounds=0):
        from types import SimpleNamespace as N
        from yaver_linux.agent.continuation import CompletionLedger
        recs = [N(capability="desktop.type_text", ok=True, verified=True, denied=False, data={}, summary_tr="Yazıldı", params={})]
        if denied:
            recs.append(N(capability="media.transfer_image", ok=False, verified=False, denied=True, data={}, summary_tr="Reddedildi", params={}))
        ledger = CompletionLedger(user_prompt="Rehberi yaz, görseli yükleyip önizlemeyi aç. Konuyu yayımlama.")
        ledger.rounds = rounds
        return ledger.evaluate(text, recs, full_access=True)

    def test_the_tool_is_tried_instead(self):
        d = self.decide(self.ASK)
        self.assertTrue(d.should_continue, d)
        self.assertIn("metinle izin isteme", d.continuation_prompt)

    def test_a_refusal_or_second_answer_is_respected(self):
        for d in (self.decide(self.ASK, denied=True), self.decide(self.ASK, rounds=1)):
            self.assertNotIn("metinle izin isteme", d.continuation_prompt or "")

    def test_an_extra_offer_or_system_permission_is_left_alone(self):
        for text in ("Rehberi yazdım ve önizledim. İzin verirsen kapak görselini de yenileyebilirim.",
                     "Kısmi sonuç: ekranı göremedim. KDE penceresinde ekran paylaşım izni verirsen sürdürürüm."):
            self.assertNotIn("metinle izin isteme", self.decide(text).continuation_prompt or "", text)


class ProtectionsStay(Base):
    def test_advice_mode_outside_text_and_suspicious_content(self):
        patch = TheOwnersWordsDecide.PATCH
        self.assertEqual(self.decide("tarihi düzelt", *patch, mode=Mode.ADVICE).outcome, "deny")
        self.assertEqual(self.decide("tarihi düzelt", *patch, origin=TrustBoundary.EXTERNAL_WEB).outcome, "deny")
        self.assertEqual(self.decide("tarihi düzelt", *patch, tainted_by_injection=True).rule_id, "injection_taint_gate")

    def test_publishing_asks_even_when_requested(self):
        d = self.decide("foruma konu aç ve yayınla", "desktop.click", {"x": 1, "y": 1, "purpose": "Konuyu yayınla"})
        self.assertEqual(d.rule_id, "boundary:publish")

    def test_permissions_open_to_everyone_ask(self):
        for params in ({"mode_octal": "0777"}, {"mode_octal": "4755"}, {"owner": "root"}):
            self.assertTrue(self.decide("izni değiştir", "admin.set_permissions", {"path": "{HOME}/x", **params}).requires_approval, params)

    def test_plan_gate_and_engine_give_the_same_answer(self):
        from yaver_linux.agent.contracts import ActionPlanStep, ExecutionPlan, RiskLevel
        import time
        for rows, card in ((S.EVERYDAY, False), (S.CRITICAL, True)):
            for query, capability, params in rows:
                plan = ExecutionPlan("p", "Plan", query, Mode.ROOT.value, (ActionPlanStep("s", capability, "Adım", self.h.args(params)),),
                                     RiskLevel.MEDIUM, time.monotonic(), workspace_root=str(self.h.ws))
                got = self.h.agent.gate.evaluate(plan, Mode.ROOT)
                self.assertEqual((got.allowed, got.requires_approval), (True, card), (capability, query, got.reason_tr))


class NoToolClaimsToNeedApproval(unittest.TestCase):
    def test_the_model_is_not_told_that_ordinary_tools_ask(self):
        from yaver_linux.agent.codex_runtime import compact_tool_description
        h = Harness()
        self.addCleanup(h.close)
        told = [n for n, s in h.agent.registry._specs.items() if any(w in compact_tool_description(s, max_len=400).casefold() for w in ("onay", "onayl"))]
        self.assertEqual(told, [])


if __name__ == "__main__":
    unittest.main()
