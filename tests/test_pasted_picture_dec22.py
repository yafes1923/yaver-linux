"""Rehber konusu (2026-12-22): klasörü söylenen görsellerde üç gereksiz kart ve eklenmiş görsele "doğrulanamadı"."""
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from yaver_linux.agent.boundaries import _transfer_boundary
from yaver_linux.agent.image_match import visible_in

SHOTS = Path(__file__).resolve().parents[1] / "docs" / "screenshots"
ASK = "Forumda konu hazırla, Projects/x/docs/screenshots klasöründen 3 ekran görüntüsü olsun."


class NamedFolderTests(unittest.TestCase):
    def boundary(self, now, path="Projects/x/docs/screenshots/a.png"):
        with tempfile.TemporaryDirectory() as home:
            return _transfer_boundary(str(Path(home) / path), now, now, None, "", "c")

    def test_pictures_of_the_named_folder_need_no_card(self):
        self.assertIsNone(self.boundary(ASK))

    def test_everything_else_still_asks(self):
        for now, path in (
            (ASK, "Resimler/tatil/a.png"), (ASK, "Projects/x/docs/screenshots/notlar.pdf"),
            (ASK, "Projects/x/docs/screenshots/ozel/a.png"), (ASK, ".gizli/docs/screenshots/a.png"),
            ("Forumda konu hazırla, Resimler klasöründen 3 görsel ekle", "Resimler/a.png"),
            ("Forumda konu hazırla, docs/screenshots klasöründeki görselleri incele ama ekleme", "docs/screenshots/a.png"),
            ("Forumda konu hazırla", "docs/screenshots/a.png"),
            # Review findings: other ways to say "not these", and the same two names in another project.
            ("docs/screenshots klasöründeki görselleri kullanmadan foruma konu hazırla, kendi çizdiğin bir görsel ekle", "Projects/x/docs/screenshots/a.png"),
            ("Foruma konu hazırla, görsel ekle; docs/screenshots klasöründekileri koymayın", "Projects/x/docs/screenshots/a.png"),
            (ASK, "Projects/baska/docs/screenshots/a.png"),
        ):
            with self.subTest(now=now, path=path):
                self.assertIn(self.boundary(now, path).kind, ("data_transfer", "user_prohibited"))


class PictureOnScreenTests(unittest.TestCase):
    def page(self, name="", width=320):
        page = Image.open(SHOTS / "overview-light.png").convert("RGB").resize((900, 1000))
        page.paste((255, 255, 255), (40, 300, 860, 960))
        if name:
            shot = Image.open(SHOTS / name).convert("RGB")
            page.paste(shot.resize((width, round(width * shot.height / shot.width))), (60, 330))
        return page

    def test_pasted_picture_is_found_at_the_size_the_page_uses(self):
        for name, width in (("security-muhafiz.png", 320), ("yaver-orb.png", 500)):
            self.assertTrue(visible_in(Image.open(SHOTS / name), self.page(name, width)), name)

    def test_another_picture_is_not_taken_for_it(self):
        self.assertFalse(visible_in(Image.open(SHOTS / "security-muhafiz.png"), self.page("settings-providers.png", 500)))
        self.assertFalse(visible_in(Image.open(SHOTS / "security-muhafiz.png"), self.page()))


class LateSeenPictureTests(unittest.TestCase):
    def outcome(self, seen):
        from yaver_linux.agent.runtime import RuntimeToolRecord
        from yaver_linux.agent.turn_outcome import assess_turn_outcome

        paste = RuntimeToolRecord("a", "desktop.paste_image", "", "", True, "", verified=False, targets=("/x/a.png",),
                                  data={"image_offered": True, "source_path": "/x/a.png"})
        look = RuntimeToolRecord("b", "desktop.capture_screen", "", "", True, "", verified=True, data={"pictures_seen": seen})
        return assess_turn_outcome([paste, look], is_read_only=lambda c: c == "desktop.capture_screen").status

    def test_only_the_same_picture_settles_the_paste(self):
        self.assertEqual(self.outcome(["/x/a.png"]), "completed")
        self.assertEqual(self.outcome(["/x/b.png"]), "failed")
        self.assertEqual(self.outcome([]), "failed")

    def test_later_screen_read_finds_the_waiting_picture(self):
        from yaver_linux.agent.desktop_backend import DesktopBackendAdapter

        adapter = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        shot = Image.open(SHOTS / "security-muhafiz.png")
        adapter._unseen_pictures = {"/x/a.png": (shot, "brave", 1)}
        adapter._window_picture = lambda *a, **k: PictureOnScreenTests().page("settings-providers.png")
        self.assertNotIn("pictures_seen", adapter._with_seen_pictures(None, {"ok": True}))
        adapter._window_picture = lambda *a, **k: PictureOnScreenTests().page("security-muhafiz.png")
        self.assertEqual(adapter._with_seen_pictures(None, {"ok": True})["pictures_seen"], ["/x/a.png"])
        self.assertEqual(adapter._unseen_pictures, {})


if __name__ == "__main__":
    unittest.main()
