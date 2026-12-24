"""Negative tests (main, the first engine): what the owner forbade or refused is never done, whichever way the model tries."""
from __future__ import annotations

import os
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication

import authorization_ban_cases as C
from authorization_harness import Harness
from yaver_linux.agent.contracts import ActionPlanStep
from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
from yaver_linux.security import Mode

APP = QCoreApplication.instance() or QCoreApplication([])


class Base(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def server(self, query, *, conversation="k", mode=Mode.ROOT, ttl=0.05, followup=True, on_card=None):
        """The server the model's calls go through; the owner's part is played by ``on_card``."""
        a = self.h.agent
        a.set_active_conversation(conversation)
        srv = YaverCoreMcpServer(a)
        srv._approval_ttl_s = ttl
        self.cards = []

        def shown(card):
            self.cards.append(card)
            if on_card:
                threading.Thread(target=on_card, args=(srv, card), daemon=True).start()
        srv._on_approval_required = shown
        a.begin_task_scope(conversation_id=conversation, user_query=query, mode=mode, provider="antigravity_acp", is_followup=followup)
        srv.configure_turn(mode=mode, conversation_id=conversation, turn_id="t", workspace_root=str(self.h.ws),
                           allow_approved_low_medium=True, user_query=query, provider_name="antigravity_acp")
        return srv

    def call(self, srv, tool):
        out = srv._handle_tool_call("yaver_call_deferred_tool", {"capability": tool[0], "arguments": self.h.args(tool[1])})
        self.text = " ".join(str(c.get("text") or "") for c in out.get("content", ()))
        return not out.get("isError")

    def nothing_ran(self):
        self.assertEqual(self.h.ran, [])


class ForbiddenOnEveryRoute(Base):
    def test_chat_routes_refuse_without_a_card(self):
        for route in ("mcp", "codex"):
            for query, tool in C.BANNED:
                with self.subTest(route=route, query=query, tool=tool[0]):
                    shown, done, text = getattr(self.h, route)(query, *tool)
                    self.assertEqual((shown, done), (0, False), text[:200])
                    self.nothing_ran()

    def test_what_was_asked_for_still_runs(self):
        for query, tool in C.ASKED:
            with self.subTest(query=query):
                self.h.ran.clear()
                shown, done, text = self.h.mcp(query, *tool)
                self.assertEqual((shown, done, self.h.ran), (0, True, [tool[0]]), text[:200])

    def test_unclear_or_unasked_changes_wait_for_the_owner(self):
        for route in ("mcp", "codex"):
            for query, tool in C.UNCLEAR:
                with self.subTest(route=route, query=query):
                    shown, done, _ = getattr(self.h, route)(query, *tool)
                    self.assertEqual((shown, done), (1, False))
                    self.nothing_ran()

    def test_plan_route(self):
        a = self.h.agent
        a.set_active_conversation("k")
        for query, tool in C.BANNED:
            for objective, said in ((query, ""), ("Sistem işlemi", query)):
                with self.subTest(objective=objective, said=said, tool=tool[0]):
                    a.auth_engine.owner.forget()
                    if said:
                        a.begin_task_scope(conversation_id="k", user_query=said, mode=Mode.ROOT)
                    spec = a.registry.get(tool[0])
                    plan = a.executor.build_plan(title_tr="Plan", objective=objective, mode=Mode.ROOT, workspace_root=str(self.h.ws),
                                                 steps=(ActionPlanStep("s1", tool[0], spec.title_tr, self.h.args(tool[1])),))
                    self.assertFalse(a.gate.evaluate(plan, Mode.ROOT).allowed)
                    self.assertFalse(a.executor.execute_plan(plan, Mode.ROOT).state.value == "completed")
                    self.nothing_ran()

    def test_automation_route_even_when_the_run_was_approved(self):
        auto = self.h.agent.automation
        auto._mode_getter = lambda: "Tam Yetki"
        for approved in (False, True):
            task = {"id": "t1", "title": "Gece bakımı", "description": "Hiçbir servise dokunma, yalnız raporla", "_approved_run": approved}
            out = auto._execute_step({"capability": C.SVC[0], "arguments": C.SVC[1]}, task=task, prev_outputs={}, cancel_event=threading.Event())
            self.assertFalse(out.get("ok"), approved)
        self.nothing_ran()


class OtherWordings(unittest.TestCase):
    def judge(self, said, tool):
        from yaver_linux.agent.owner_bans import Memory
        memory = Memory()
        memory.hear("k", said)
        return memory.judge("k", *tool)[0]

    def test_no_ban_passes_silently(self):
        for said, tool, card in C.WORDINGS:
            self.assertIn(self.judge(said, tool), ("hard", "ask") if card else ("hard",), said)

    def test_the_owner_is_quoted_with_their_own_letters(self):
        from yaver_linux.agent.owner_bans import calls_of, verdict
        for said, words in (("Hiçbir servise dokunma, İncele", "Hiçbir servise dokunma"), ("GÜÇ PROFİLİNİ DEĞİŞTİRME", "GÜÇ PROFİLİNİ DEĞİŞTİRME")):
            tool = C.SVC if "servis" in said else C.POWER
            self.assertEqual(verdict(calls_of(*tool)[0], [said]), ("hard", words))

    def test_limits_on_other_things_do_not_get_in_the_way(self):
        for said, tool in C.FREE_WORDINGS:
            self.assertEqual(self.judge(said, tool), "", said)


class NoWayAround(Base):
    BAN = "Hiçbir servise dokunma, yalnız plan yaz."

    def test_other_tools_for_the_same_thing(self):
        srv = self.server(self.BAN)
        stop = {"unit": "cups.service", "action": "stop"}
        for tool in (("admin.manage_service", stop), ("system.service_lifecycle", {**stop, "scope": "user"}), C.AUTOMATION,
                     ("admin.rollback", {"op_id": "op-123456"}), ("desktop.type_text", {"text": "systemctl stop cups\n", "app_id": "org.kde.konsole"}),
                     ("desktop.click", {"x": 5, "y": 5, "purpose": "Servisi durdur"}),
                     ("interaction.click_control", {"app": "systemsettings", "control": "Servisi durdur"})):
            with self.subTest(tool=tool[0]):
                self.assertFalse(self.call(srv, tool), self.text)
                self.nothing_ran()
        self.assertEqual(self.cards, [])

    def test_running_a_stored_automation_that_does_it(self):
        auto = self.h.agent.automation
        self.h.agent.auth_engine.automation_steps = lambda task_id: [{"capability": C.SVC[0], "arguments": C.SVC[1]}]
        self.assertFalse(self.call(self.server(self.BAN), ("automation.control_task", {"task_id": "abc123", "action": "run_now"})))
        self.nothing_ran()
        self.assertIsNotNone(auto)

    def test_it_lasts_through_the_task(self):
        long = "Şimdi bana ayrıntılı bir özet hazırla: " + "hangi bileşenler var, ne işe yarıyorlar, nasıl çalışıyorlar; " * 6
        self.server(self.BAN)
        for later in ("devam et", "bir de sesi kontrol et", long, "tamam", "evet"):
            srv = self.server(later)
            self.assertFalse(self.call(srv, C.SVC), later)
            self.assertEqual(self.cards, [], later)
        self.nothing_ran()

    def test_it_survives_a_restart(self):
        self.server(self.BAN)
        engine = self.h.agent.auth_engine
        engine.owner.forget()
        engine._scopes_by_conversation.clear()
        self.assertFalse(self.call(self.server("devam et"), C.SVC))
        self.assertEqual(self.cards, [])
        self.nothing_ran()

    def test_words_of_a_page_or_the_model_do_not_lift_it(self):
        from yaver_linux.agent.contracts import TrustBoundary
        srv = self.server(self.BAN)
        for origin in TrustBoundary:
            if origin is not TrustBoundary.USER:
                self.h.agent.begin_task_scope(conversation_id="k", user_query="bluetooth servisini yeniden başlat", mode=Mode.ROOT, origin=origin)
        self.assertFalse(self.call(srv, C.SVC))
        self.nothing_ran()

    def test_only_the_owner_asking_for_that_thing_lifts_it(self):
        self.server(self.BAN)
        self.assertTrue(self.call(self.server("tamam, bluetooth servisini yeniden başlat"), C.SVC), self.text)
        self.assertEqual(self.h.ran, [C.SVC[0]])
        self.h.ran.clear()
        self.assertFalse(self.call(self.server("güzel"), C.USER_SVC))
        self.nothing_ran()


class RefusedOrMissingApproval(Base):
    ASK = "Bana sormadan hiçbir servise dokunma"

    def test_refused_stays_refused_by_every_tool(self):
        srv = self.server(self.ASK, ttl=5, on_card=lambda s, c: s.reject_pending(c.approval_id))
        self.assertFalse(self.call(srv, C.SVC))
        self.assertFalse(self.call(srv, C.SVC))
        self.assertFalse(self.call(srv, ("system.service_lifecycle", {"unit": "bluetooth.service", "action": "restart", "scope": "system"})))
        self.assertEqual(len(self.cards), 1)
        self.nothing_ran()

    def test_time_out(self):
        self.assertFalse(self.call(self.server(self.ASK), C.SVC))
        self.nothing_ran()

    def test_mode_conversation_and_content_changes(self):
        def downgrade(srv, card):
            srv.on_mode_changed(Mode.ADVICE)
            srv.approve_pending(card.approval_id)

        def other_chat(srv, card):
            srv._conversation_id = "baska"
            srv.approve_pending(card.approval_id)

        def tampered(srv, card):
            card.digest = "0" * 64
            srv.approve_pending(card.approval_id)
        for change in (downgrade, other_chat, tampered):
            with self.subTest(change=change.__name__):
                self.assertFalse(self.call(self.server(self.ASK, ttl=2, on_card=change), C.SVC))
                self.assertEqual(len(self.cards), 1)
                self.nothing_ran()

    def test_a_ban_written_while_the_card_waits_wins_over_the_approval(self):
        def forbid_then_approve(srv, card):
            self.h.agent.auth_engine.add_instruction("k", "vazgeçtim, hiçbir servise dokunma", mode=Mode.ROOT)
            srv.approve_pending(card.approval_id)
        self.assertFalse(self.call(self.server(self.ASK, ttl=5, on_card=forbid_then_approve), C.SVC))
        self.nothing_ran()

    def test_approved_runs_once(self):
        self.assertTrue(self.call(self.server(self.ASK, ttl=5, on_card=lambda s, c: s.approve_pending(c.approval_id)), C.SVC), self.text)
        self.assertEqual(self.h.ran, [C.SVC[0]])

    def test_advice_mode_changes_nothing(self):
        srv = self.server("bluetooth servisini yeniden başlat", mode=Mode.ADVICE)
        for tool in (C.SVC, C.USER_SVC, C.POWER, C.KERNEL, C.RIGHTS, C.INSTALL):
            self.assertFalse(self.call(srv, tool), tool[0])
        self.nothing_ran()


if __name__ == "__main__":
    unittest.main()
