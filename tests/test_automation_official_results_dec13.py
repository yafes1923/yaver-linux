"""2026-12-12 live: the official Steam store API returned 5 structured results, the model's paraphrased
keywords AND-rejected all of them and the run was reported as a failure instead of "no matching offer"."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.automation import AutomationService, _excluded_item_types

HITS = [
    {"title": "Steam Ücretsiz Promosyon: Dying Light - Hellraid", "url": "https://store.steampowered.com/app/1300710/",
     "snippet": "Steam resmî mağazasında şu anda ücretsiz kampanya kapsamında (DLC / Ek Paket)", "item_type": "dlc",
     "item_type_label_tr": "DLC / Ek Paket", "is_official": True, "provider": "Steam Resmî Mağaza API"},
    {"title": "Steam Ücretsiz Hafta Sonu (geçici oynama, kalıcı değil): Palworld", "url": "https://store.steampowered.com/app/1623730",
     "snippet": "Steam Resmî Mağaza öne çıkan ücretsiz kampanya", "item_type": "temporary_free", "offer_kind": "free_weekend",
     "is_official": True, "provider": "Steam Resmî Mağaza API"},
]
QUERY = ("Steam'de kampanya sırasında eklenince kalıcı kalan TAM OYUN tekliflerini araştır; ücretsiz hafta sonu, deneme, "
         "demo, DLC/ek paket ve F2P oyunları hariç tut.")


def _svc(td, hits):
    class _Spec:
        def handler(self, args, ctx, handle):
            return {"ok": True, "results": hits}

    class _Reg:
        def get(self, name):
            return _Spec() if name == "web.search" else None

    class Agent:
        registry = _Reg()

    return AutomationService(Path(td), agent_service=Agent(), mode_getter=lambda: "Root")


class OfficialResultTests(unittest.TestCase):
    def test_type_exclusions_parsed(self):
        self.assertEqual(_excluded_item_types(QUERY), {"dlc", "demo", "temporary_free"})
        self.assertEqual(_excluded_item_types("Steam games free to keep; exclude free weekends, DLCs, starter packs"),
                         {"dlc", "temporary_free"})
        self.assertEqual(_excluded_item_types("Steam ücretsiz hafta sonu oyunlarını göster"), set())

    def test_all_excluded_is_no_match_not_failure(self):
        with tempfile.TemporaryDirectory() as td:
            svc = _svc(td, HITS)
            t = svc.store.create_task(title="Steam kalıcı ücretsiz oyun", description="", task_type="recurring",
                                      schedule={"kind": "daily", "time_hhmm": "20:00"},
                                      steps=[{"id": "r", "capability": "agent.research_summary", "arguments": {
                                          "query": QUERY, "goal": QUERY, "notify_if": "on_match",
                                          "keywords": ["Steam", "free to keep", "permanent ownership"]}}])
            res = svc.execute_task(t["id"], trigger_source="background_timer")
            self.assertEqual(res["status"], "completed", res)
            self.assertIn("İsteğine uyan sonuç yok", res["summary"])

    def test_official_full_game_kept_with_paraphrased_keywords(self):
        game = {"title": "Steam Ücretsiz Promosyon: Example Game", "url": "https://store.steampowered.com/app/42/",
                "snippet": "Steam resmî mağazasında şu anda ücretsiz kampanya kapsamında (Ana Oyun)", "item_type": "base_game",
                "is_official": True, "provider": "Steam Resmî Mağaza API"}
        with tempfile.TemporaryDirectory() as td:
            svc = _svc(td, HITS + [game])
            t = svc.store.create_task(title="Steam kalıcı ücretsiz oyun", description="", task_type="recurring",
                                      schedule={"kind": "daily", "time_hhmm": "20:00"},
                                      steps=[{"id": "r", "capability": "agent.research_summary", "arguments": {
                                          "query": QUERY, "goal": QUERY, "notify_if": "always",
                                          "keywords": ["Steam", "free to keep", "permanent ownership"]}}])
            res = svc.execute_task(t["id"], trigger_source="manual")
            self.assertEqual(res["status"], "completed", res)
            items = svc.store.get_task(t["id"])["last_result"]["items"]
            self.assertEqual([i["title"] for i in items], ["Steam Ücretsiz Promosyon: Example Game"])


if __name__ == "__main__":
    unittest.main()
