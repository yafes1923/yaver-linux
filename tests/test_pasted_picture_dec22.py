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


if __name__ == "__main__":
    unittest.main()
