from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from yaver_linux.agent.automation import AutomationService, AutomationStore
from yaver_linux.network.public_search import classify_steam_offer


class Phase68AutomationAndUiFixesTests(unittest.TestCase):
    def test_steam_four_way_classification(self) -> None:
        self.assertEqual(
            classify_steam_offer("Call of Juarez: Gunslinger", "Steam %100 indirim", "100_percent_discount"),
            ("base_game", "Ana Oyun"),
        )
        self.assertEqual(
            classify_steam_offer("Edge of Memories - Legacy Costume Pack", "Free DLC add-on", "free_offer"),
            ("dlc", "DLC / Ek Paket"),
        )
        self.assertEqual(
            classify_steam_offer("World of Warships — Starter Pack: Ishizuchi", "Starter Pack bundle", "100_percent_discount"),
            ("dlc", "DLC / Ek Paket"),
        )
        self.assertEqual(
            classify_steam_offer("Some RPG Demo", "Playable demo prologue", "free_offer"),
            ("demo", "Demo"),
        )
        self.assertEqual(
            classify_steam_offer("Squad Free Weekend", "Play free until Monday", "free_weekend"),
            ("temporary_free", "Geçici Ücretsiz Erişim"),
        )

    def test_reconcile_schedule_mismatch_repairs_every_login_to_daily_2200_and_misfire(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "tasks.sqlite3"
            store = AutomationStore(db)
            # Simulate a corrupted task stored as every_login despite explicit 22:00 description
            t = store.create_task(
                title="Steam ücretsiz oyun takibi",
                description="Her gün Türkiye saatiyle 22.00'de Steam'deki ücretsiz oyunları araştır, varsa bildir.",
                task_type="agent.research_summary",
                schedule={"kind": "daily", "time_hhmm": "22:00"},
            )
            # Corrupt directly in SQLite to simulate real owner DB state
            with store._connect() as c:
                c.execute(
                    "UPDATE automation_tasks SET schedule_json=?, next_run_at=?, last_run_at=? WHERE id=?",
                    (
                        json.dumps({"kind": "every_login"}),
                        "",
                        "2026-12-10T11:29:00+00:00",
                        t["id"],
                    ),
                )
            # Reconcile at 2026-12-10 22:30 Istanbul (19:30 UTC): today's 22:00 was missed after 11:29 UTC!
            now_utc = datetime(2026, 12, 10, 19, 30, 0, tzinfo=timezone.utc)
            fixed = store.reconcile_schedule_mismatches(now=now_utc)
            self.assertEqual(len(fixed), 1)
            repaired = store.get_task(t["id"])
            self.assertIsNotNone(repaired)
            assert repaired is not None
            self.assertEqual(repaired["schedule"]["kind"], "daily")
            self.assertEqual(repaired["schedule"]["time_hhmm"], "22:00")
            # Misfire compensation: next_run_at should be today's 19:00 UTC (22:00 Istanbul), so it is immediately due!
            self.assertEqual(repaired["next_run_at"], "2026-12-10T19:00:00+00:00")

    def test_update_task_aligns_schedule_to_stated_clock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = AutomationStore(Path(td) / "tasks.sqlite3")
            t = store.create_task(
                title="Haber takibi",
                description="Her gün 09.30'da teknoloji haberlerini özetle.",
                task_type="agent.research_summary",
                schedule={"kind": "every_login"},
            )
            updated = store.update_task(
                t["id"],
                {
                    "description": "Her gün 21.15'te teknoloji haberlerini özetle.",
                    "schedule": {"kind": "every_login"},
                },
            )
            assert updated is not None
            self.assertEqual(updated["schedule"]["kind"], "daily")
            self.assertEqual(updated["schedule"]["time_hhmm"], "21:15")

    def test_failed_notification_does_not_burn_seen_fingerprints_and_success_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            # Relative on purpose: an offer whose end has passed is dropped from the results.
            ends_at = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(timespec="minutes")
            fake_hits = [
                {
                    "title": "Call of Juarez: Gunslinger",
                    "url": "https://store.steampowered.com/app/204450/",
                    "snippet": "Steam üzerinde şu an ücretsiz (%100 indirim)",
                    "source": "Steam Mağaza",
                    "item_type": "base_game",
                    "ends_at": ends_at,
                    "item_type_label_tr": "Ana Oyun",
                    "image_url": "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/204450/capsule_231x87.jpg",
                },
                {
                    "title": "Edge of Memories - Legacy Costume Pack",
                    "url": "https://store.steampowered.com/app/300001/",
                    "snippet": "Steam ücretsiz DLC paketi",
                    "source": "Steam Mağaza",
                    "item_type": "dlc",
                    "item_type_label_tr": "DLC / Ek Paket",
                    "image_url": "",
                },
            ]

            class _Spec:
                def handler(self, args, ctx, handle):
                    return {"ok": True, "results": fake_hits, "source": "steam_store_official"}

            class _Registry:
                def get(self, name: str):
                    return _Spec() if name == "web.search" else None

            class FakeAgent:
                registry = _Registry()

            notify_calls: list[tuple[str, str]] = []
            deliver_flag = {"ok": False}

            def on_notify(title: str, body: str, urgency: str, speak: bool) -> bool:
                notify_calls.append((title, body))
                return deliver_flag["ok"]

            svc = AutomationService(
                Path(td),
                agent_service=FakeAgent(),
                mode_getter=lambda: "Akıllı Onay",
                on_notify=on_notify,
            )
            store = svc.store
            task = store.create_task(
                title="Steam ücretsiz oyun takibi",
                description="Her gün 22.00'de Steam ücretsiz oyunlarını bildir.",
                task_type="recurring",
                steps=[
                    {
                        "id": "research",
                        "capability": "agent.research_summary",
                        "arguments": {"query": "Steam ücretsiz oyunlar", "goal": "Steam ücretsiz oyunlar", "notify_if": "on_change"},
                    }
                ],
                schedule={"kind": "daily", "time_hhmm": "22:00"},
                notify_desktop=True,
            )

            # Scheduled runs notify (manual runs show the result in place since 2026-12-12).
            # 1st run: notification delivery fails -> seen_fingerprints must NOT be burned
            res1 = svc.execute_task(task["id"], trigger_source="background_timer")
            self.assertEqual(res1["status"], "completed")
            self.assertEqual(len(notify_calls), 1)
            t_after_fail = store.get_task(task["id"])
            assert t_after_fail is not None
            self.assertEqual(t_after_fail["last_result"].get("seen_fingerprints", []), [])
            self.assertEqual(len(t_after_fail["last_result"]["items"]), 2)
            self.assertEqual(t_after_fail["last_result"]["items"][0]["item_type"], "base_game")
            self.assertEqual(t_after_fail["last_result"]["items"][0]["ends_at"], ends_at)
            self.assertEqual(t_after_fail["last_result"]["items"][1]["item_type"], "dlc")

            # 2nd run: notification delivery succeeds -> notifies and saves seen_fingerprints
            deliver_flag["ok"] = True
            res2 = svc.execute_task(task["id"], trigger_source="background_timer")
            self.assertEqual(res2["status"], "completed")
            self.assertEqual(len(notify_calls), 2)
            t_after_ok = store.get_task(task["id"])
            assert t_after_ok is not None
            self.assertEqual(len(t_after_ok["last_result"].get("seen_fingerprints", [])), 3)

            # 3rd run: same results -> duplicate notification suppressed!
            res3 = svc.execute_task(task["id"], trigger_source="background_timer")
            self.assertEqual(res3["status"], "completed")
            self.assertEqual(len(notify_calls), 2)

    def test_automation_page_qml_isolates_status_and_renders_structured_cards(self) -> None:
        qml_path = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "AutomationPage.qml"
        txt = qml_path.read_text(encoding="utf-8")
        self.assertIn("backend.automation.automationStatusMessage", txt)
        self.assertNotIn("backend.automation.statusMessage", txt)
        self.assertIn("modelData.result_items", txt)
        self.assertIn("Son kontrol:", txt)
        self.assertIn("Sonraki çalışma:", txt)
        self.assertIn("Ana Oyun", txt)
        self.assertIn("DLC / Ek Paket", txt)
        self.assertIn("Geçici Ücretsiz Erişim", txt)
        self.assertIn("backend.openSource(modelData.url)", txt)


if __name__ == "__main__":
    unittest.main()


class ManualRunNotificationTests(unittest.TestCase):
    """2026-12-12 live: every manual run from chat sent its own critical KDE popup."""

    def test_manual_run_does_not_notify_but_scheduled_does(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            class _Spec:
                def handler(self, args, ctx, handle):
                    return {"ok": True, "results": [{"title": "Steam Ücretsiz Oyun", "url": "https://store.steampowered.com/app/1/",
                                                     "snippet": "Steam ücretsiz oyunlar kampanyası", "source": "Steam Mağaza"}]}

            class _Registry:
                def get(self, name):
                    return _Spec() if name == "web.search" else None

            class FakeAgent:
                registry = _Registry()

            calls = []
            svc = AutomationService(Path(td), agent_service=FakeAgent(), mode_getter=lambda: "Akıllı Onay",
                                    on_notify=lambda t, b, u, s: calls.append(t) or True)
            task = svc.store.create_task(
                title="Steam ücretsiz oyun takibi", description="Her gün Steam ücretsiz oyunlarını bildir.",
                task_type="recurring", schedule={"kind": "daily", "time_hhmm": "22:00"}, notify_desktop=True,
                steps=[{"id": "r", "capability": "agent.research_summary",
                        "arguments": {"query": "Steam ücretsiz oyunlar", "goal": "Steam ücretsiz oyunlar", "notify_if": "always"}}])
            svc.execute_task(task["id"], trigger_source="manual")
            self.assertEqual(calls, [])
            svc.execute_task(task["id"], trigger_source="background_timer")
            self.assertEqual(len(calls), 1)
