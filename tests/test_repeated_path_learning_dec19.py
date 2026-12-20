"""Skills come from paths proven in several turns, not from tools that merely appeared (phase 6, task 8.4)."""
import json
import tempfile
import unittest
from pathlib import Path

from yaver_linux.learning.distiller import EpisodeInput
from yaver_linux.learning.procedures import repeated_path, specific_steps
from yaver_linux.learning.shared_runtime import SharedLearningRuntimeBridge
from yaver_linux.learning.store import LearningStore

PATH = ("convert.files", "archive.create")


class RepeatedPathTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = LearningStore(Path(tmp.name) / "learning.sqlite3")
        self.addCleanup(self.store.close)
        self.br = SharedLearningRuntimeBridge(self.store)

    def turn(self, caps, goal="notlar belgesini dönüştürüp arşivle", **kw):
        base = dict(provider="codex", model_id="m", mode="advice", goal_signature=goal, domain_tags=["files"],
                    tool_chain=[{"cap": c, "ok": True, "verified": True, "read_only": False} for c in caps],
                    outcome_class="first_attempt_success", verified=True, duration_ms=500)
        self.br.on_turn_completed(EpisodeInput(**{**base, **kw}))

    def paths(self):
        return [s for s in self.br.skills.list_skills() if s["slug"].startswith("yol_")]

    def test_third_proof_creates_one_ordered_skill(self):
        for name in ("Mehmet raporunu", "bütçe tablosunu"):
            self.turn(("files.find", *PATH, "files.stat"), f"{name} dönüştürüp arşivle")
        self.assertEqual(self.paths(), [])
        for name in ("gezi notunu", "ders özetini", "tarif listesini"):
            self.turn(("desktop.list_windows", *PATH), f"{name} dönüştürüp arşivle")
        skills = self.paths()
        self.assertEqual(len(skills), 1)
        self.assertEqual(skills[0]["allowed_capabilities"], list(PATH))
        self.assertEqual(skills[0]["status"], "active")
        self.assertEqual(skills[0]["title_tr"], "Dosya biçimi dönüştürme → arşiv oluşturma")
        self.assertNotIn("mehmet", skills[0]["description_tr"].lower())
        body = self.br.skills.read_skill_content(skills[0]["slug"])
        text = str(body)
        self.assertLess(text.index("1. `convert.files`"), text.index("2. `archive.create`"))

    def test_untrusted_corrected_or_unverified_turns_are_no_proof(self):
        for kw in ({"had_untrusted_input": True}, {"user_corrected": True},
                   {"verified": False, "outcome_class": "partial"}):
            for _ in range(4):
                self.turn(PATH, **kw)
        self.turn(PATH)
        self.assertEqual(self.paths(), [])

    def test_screen_work_is_not_a_procedure(self):
        for _ in range(6):
            self.turn(("desktop.click", "desktop.capture_screen", "desktop.click", "desktop.press_key"))
        self.assertEqual(self.paths(), [])
        self.assertEqual(specific_steps([{"cap": "desktop.click"}, {"cap": "files.read_text"}]), ())

    def test_a_path_covered_by_a_ready_skill_is_not_duplicated(self):
        for _ in range(5):
            self.turn(("archive.create", "archive.extract"))
        self.assertEqual(self.paths(), [])

    def test_longest_supported_run_wins(self):
        history = [("a.x", "b.y", "c.z")] * 3 + [("a.x", "b.y")] * 4
        self.assertEqual(repeated_path(("a.x", "b.y", "c.z"), history), (("a.x", "b.y", "c.z"), 3))
        self.assertEqual(repeated_path(("a.x", "b.y", "q.q"), history), (("a.x", "b.y"), 7))

    def evolved(self, slug):
        """(version, capabilities) of the stored evolution; list_skills() leaves ready skills out."""
        row = self.store._conn.execute(
            "SELECT version, allowed_capabilities_json FROM learned_skills WHERE slug=?", (slug,)).fetchone()
        return None if row is None else (row["version"], json.loads(row["allowed_capabilities_json"]))

    def test_ready_skill_does_not_absorb_unrelated_tools(self):
        slug = "desk_animations_effects"
        for _ in range(5):
            self.turn(("kde.set_animation_speed", "files.mkdir", "files.write_text", "desktop.capture_screen"),
                      applied_skill_slugs=[slug])
        self.assertIsNone(self.evolved(slug))

    def test_ready_skill_learns_the_same_related_step_once(self):
        slug = "desk_animations_effects"
        for extra in ("kde.pin_app", "kde.configure_panel"):  # two different extras are not one proof
            self.turn(("kde.set_animation_speed", extra), applied_skill_slugs=[slug])
        self.assertIsNone(self.evolved(slug))
        self.turn(("kde.set_animation_speed", "kde.pin_app"), applied_skill_slugs=[slug])
        version, caps = self.evolved(slug)
        self.assertIn("kde.pin_app", caps)
        self.assertNotIn("kde.configure_panel", caps)
        for _ in range(2):
            self.turn(("kde.set_animation_speed", "kde.pin_app"), applied_skill_slugs=[slug])
        self.assertEqual(self.evolved(slug)[0], version, "nothing new was learned, so nothing is rewritten")
        self.assertEqual(self.paths(), [], "the same evidence must not create a second skill")

    def test_an_offered_but_unused_skill_gets_no_credit(self):
        self.assertFalse(self.br._skill_was_used("desk_animations_effects", [{"cap": "weather.forecast"}]))
        self.assertTrue(self.br._skill_was_used("desk_animations_effects", [{"cap": "kde.set_animation_speed"}]))


if __name__ == "__main__":
    unittest.main()
