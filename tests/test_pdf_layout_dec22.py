"""22 Aralık: gerçek bir PDF'te kenar 3,6 cm'ydi ve tablo yazıları çizgilere yapışıyordu."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from yaver_linux.agent.documents import _render_html_to_pdf

ROWS = "".join(f"<tr><td>Hücre {i}</td><td>Değer {i}</td></tr>" for i in range(4))


@unittest.skipUnless(shutil.which("pdftotext"), "pdftotext yok")
class PdfLayout(unittest.TestCase):
    def words(self, table):
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder) / "a.pdf"
            _render_html_to_pdf(f"<html><body><p>Giriş</p>{table}<p>Sonraki</p></body></html>", pdf)
            out = subprocess.run(["pdftotext", "-bbox", str(pdf), "-"], capture_output=True, text=True, check=True).stdout
        return {w: (float(x), float(y)) for x, y, w in re.findall(r'xMin="([\d.]+)" yMin="([\d.]+)"[^>]*>([^<]+)<', out)}

    def test_the_margin_is_two_centimetres_and_pages_stay_numbered(self):
        words = self.words(f"<table>{ROWS}</table>")
        self.assertAlmostEqual(words["Giriş"][0], 57, delta=6)
        self.assertIn("1", words)

    def test_tables_get_room_unless_the_author_chose_it(self):
        plain, own = self.words(f"<table>{ROWS}</table>"), self.words(f'<table cellpadding="12">{ROWS}</table>')
        self.assertGreater(plain["Hücre"][0], plain["Giriş"][0] + 2)
        self.assertGreater(own["Hücre"][0], plain["Hücre"][0])

    def test_padding_in_points_is_not_lost(self):
        styled = "<style>td{padding:6pt 7pt}</style>" + f'<table cellpadding="6">{ROWS}</table>'
        words = self.words(styled)
        self.assertGreater(words["Hücre"][0], words["Giriş"][0] + 2)

    def test_no_gap_below_a_picture_when_lines_are_spaced(self):
        import base64
        import io

        from PIL import Image

        data = io.BytesIO()
        Image.new("RGB", (300, 200), "navy").save(data, "PNG")
        picture = (f'<p style="line-height:1.5">Üst</p><p style="line-height:1.5"><img width="300" height="200" src="data:image/png;base64,'
                   f'{base64.b64encode(data.getvalue()).decode()}"><br>Altyazı</p>')
        words = self.words(picture)
        self.assertLess(words["Altyazı"][1] - words["Üst"][1], 200)  # 200 px = 150 pt; the gap added 75 more


if __name__ == "__main__":
    unittest.main()
