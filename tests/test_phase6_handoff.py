"""Regression checks for the Phase 6 handover. No personal profile, provider or real desktop input."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from yaver_linux.learning.bundled_skills import BundledSkillLibrary
from yaver_linux.learning.distiller import EpisodeInput
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore
from yaver_linux.memory_store import MemoryStore


class TransferTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)

    def test_ambiguous_contexts(self):
        lib = BundledSkillLibrary()
        for request, unwanted in (
            ("Taslağın görsel ve resim düzenini değiştir", "win_alt_photo_graphics"),
            ("Resim boyutunu düzenle ve farklı görsel koy", "win_alt_photo_graphics"),
            ("Metinde büyük bir yer ayır", "sys_disk_space_hogs"),
            ("Uyarının kaynağı güvenli mi, hangi kaynak doğruladı", "linux_flatpak_vs_native_choice"),
        ):
            self.assertNotIn(unwanted, [s["slug"] for s in lib.match_for_query(request, limit=8)])
        for request, wanted in (
            ("Fotoğraf tasarım programı için Photoshop alternatifi", "win_alt_photo_graphics"),
            ("Diskte en büyük klasör hangisi", "sys_disk_space_hogs"),
            ("Flatpak mı AUR mu güvenli", "linux_flatpak_vs_native_choice"),
        ):
            self.assertIn(wanted, [s["slug"] for s in lib.match_for_query(request, limit=8)])

    def test_verified_hover_reopens_in_another_provider(self):
        db = self.path / "learning.sqlite3"
        store = LearningStore(db)
        bridge = SharedLearningRuntimeBridge(store)
        ep = EpisodeInput(provider="codex", model_id="m", mode="root", domain_tags=["desktop"],
                          goal_signature="Öğe üzerine gelince kart çıkıyor, oradan oku", verified=True,
                          tool_chain=[dict(cap="desktop.hover", ok=True, verified=True, hover_changed=False)])
        self.assertEqual(bridge.on_turn_completed(ep)["lessons_created"], [])
        ep.tool_chain[0]["hover_changed"] = True
        ep.tool_chain[0]["verified"] = False
        self.assertEqual(bridge.on_turn_completed(ep)["lessons_created"], [])
        ep.tool_chain[0]["verified"] = True
        lid, = bridge.on_turn_completed(ep)["lessons_created"]
        store.close()
        store = LearningStore(db)
        self.addCleanup(store.close)
        bridge = SharedLearningRuntimeBridge(store)
        args = dict(provider="antigravity_acp", user_query="Liste öğelerini imleç ile incele ve kartı oku")
        self.assertIn(lid, bridge.build_per_turn_advisory_context(**args)["lesson_ids"])
        store.update_settings(enabled=False)
        self.assertFalse(bridge.build_per_turn_advisory_context(**args)["injected"])
        self.assertFalse(bridge.record_runtime_turn(status="completed", provider="codex", model_id="",
                         mode="root", scope="", query="Yanlış olmuş", records=[], registry={},
                         lesson_ids=[], skill_slugs=[], duration_ms=10)["ok"])
        self.assertFalse(store.latest_episode()["user_corrected"])

    def test_keep_legacy_lesson_out_of_prompts_but_not_search(self):
        store = LearningStore(self.path / "learning.sqlite3")
        self.addCleanup(store.close)
        store.upsert_lesson(kind="working_method", scope_key="desktop:desktop.scroll",
                            title_tr="Liste kaydırma hızlı yöntemi",
                            lesson_tr="Masaüstü görevinde ekran kaydırma yöntemini kullan ve sonucu yeniden oku.",
                            alpha_delta=8)
        self.assertTrue(store.search_lessons("Liste kaydırma"))
        self.assertFalse(store.search_lessons("Liste kaydırma", require_relevance=True))

    def test_old_guide_note_is_retained_and_scoped(self):
        store = MemoryStore(self.path)
        store.configure(True, True, True)
        note = "Rehber hazırlama tercihi: Rehberleri kısa ve en fazla 3 adım olarak hazırla, emoji kullan."
        store.save_memory(note)
        store.close()
        store = MemoryStore(self.path)
        self.addCleanup(store.close)
        def notes(query):
            return [r["text"] for r in store.context(query, "other")]
        self.assertNotIn(note, notes("Forum için kapsamlı bir rehber hazırla"))
        self.assertNotIn(note, notes("Ayrıntılı rehber ve kısa bir özet yaz"))
        self.assertIn(note, notes("Kısa bir rehber hazırla"))

    def test_isolated_credentials_use_distinct_application_and_acp_home(self):
        from yaver_linux.credentials import SecretStore, isolate_profile
        from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
        runner = Mock(return_value=Mock(returncode=0, stdout=""))
        with patch.dict(os.environ), patch("shutil.which", return_value="/fake/secret-tool"):
            isolate_profile(self.path)
            for op in ("get", "clear"):
                getattr(SecretStore(runner), op)("brave-search")
                argv = runner.call_args.args[0]
                self.assertNotEqual(argv[argv.index("application")+1], "yaver-linux")
            env = AntigravityAcpProvider._scrubbed_env()
            self.assertEqual(Path(env.value("HOME")), self.path / "provider-home")
            self.assertNotEqual(env.value("HOME"), str(Path.home()))
            self.assertEqual(env.value("DBUS_SESSION_BUS_ADDRESS"), "unix:path=/dev/null")
            self.assertFalse(env.contains("XDG_RUNTIME_DIR"))

    def test_steam_promotions_need_evidence(self):
        from yaver_linux.network.public_search import classify_steam_offer, steam_offer_end
        self.assertEqual(classify_steam_offer("Space", "Free to keep")[0], "permanent_free")
        self.assertEqual(classify_steam_offer("Space", "Free weekend")[0], "temporary_free")
        self.assertEqual(classify_steam_offer("Space DLC", "Free to keep")[0], "dlc")
        self.assertEqual(classify_steam_offer("Space", "%100 indirim")[0], "base_game")
        self.assertEqual(steam_offer_end({"published": 1800000000}), "")
        self.assertTrue(steam_offer_end({"discount_expiration": 1800000000}).endswith("+03:00"))

    def test_scaled_hover_region_tracks_logical_coordinates(self):
        from PIL import Image, ImageDraw
        from io import BytesIO
        from yaver_linux.agent.visual_perception import detect_changed_bbox
        frame = Image.new("RGB", (2000, 1100))
        before, after = BytesIO(), BytesIO()
        frame.save(before, "PNG")
        ImageDraw.Draw(frame).rectangle((1680, 550, 1920, 790), fill="white")
        frame.save(after, "PNG")
        region = detect_changed_bbox(before.getvalue(), after.getvalue(),
                                     anchor_xy=(830, 300), logical_size=(1000, 550))
        self.assertTrue(region["changed"])
        self.assertGreater(region["x"], 1550)

    def test_package_expansion_is_a_hint_only_when_unambiguous(self):
        from yaver_linux.controller import package_context_name
        prior = [{"role": "user", "text": "ArchiSteamFarm hakkında bilgi ver"}]
        self.assertEqual(package_context_name("asf", prior), "ArchiSteamFarm")
        self.assertEqual(package_context_name("asf", [dict(prior[0], role="assistant")]), "")
        prior.append({"role": "user", "text": "AudioStudioFree de olabilir"})
        self.assertEqual(package_context_name("asf", prior), "")

    def test_offline_is_not_a_request_for_network_status(self):
        from yaver_linux.actions.catalog import recognize
        self.assertEqual(recognize("İnternete bağlanmadan CPU modelini ve çekirdek sayısını göster"),
                         ("system.local", {"aspect": "cpu_info"}))
        self.assertIsNone(recognize("İnternete çıkmadan işlemcimi rakipleriyle karşılaştır"))

    def test_spoken_forecast_period_never_becomes_a_place(self):
        from yaver_linux.intents import network_intent
        self.assertEqual(network_intent("Erzincan için önümüzdeki beş günlük hava durumunu getir."),
                         ("weather", "Erzincan", 5))
        self.assertEqual(network_intent("Önümüzdeki üç gün hava nasıl olacak?"), ("weather", "", 3))
        self.assertEqual(network_intent("Bolu için 2 günlük hava durumu"), ("weather", "Bolu", 2))

    def test_live_web_operation_has_no_assumed_model_usage(self):
        from yaver_linux.actions.controller import format_live_turn
        row = format_live_turn(dict(network_task="weather", waiting="Konum aranıyor.", provider_turns=0))
        self.assertEqual(row["liveProviderTurns"], 0)
        self.assertEqual(row["displayNote"], "Konum aranıyor.")
        self.assertFalse(row["liveQuota"])

    def test_location_selection_reuses_only_existing_same_conversation_task(self):
        from yaver_linux.controller import Controller
        from types import SimpleNamespace
        for conversation, present, reuse in (("a", True, True), ("a", False, False), ("b", True, False)):
            pending = dict(conversation="a", id="old", title="Hava nasıl?", started_at="", started_mono=10)
            history = [dict(id="old", state="Kısmen tamamlandı")] if present else []
            c = SimpleNamespace(_conversation_id=conversation, _actions=SimpleNamespace(_history=history),
                                _location_operation=pending, _update_live_turn=Mock(),
                                _live_turn=dict(id="new", title="1"))
            Controller._begin_network_operation(c, "location_reply")
            self.assertEqual(c._live_turn["id"], "old" if reuse else "new")
            self.assertNotEqual(c._live_turn["title"], "1")
            self.assertIsNone(c._location_operation)
