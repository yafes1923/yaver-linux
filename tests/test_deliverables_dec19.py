"""Only the requested results become cards; helpers, tests and drafts do not (owner request, 2026-12-19)."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.deliverables import requested_kinds, select_outputs, trim_card, without_repeated_files


class Deliverables(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()

    def pick(self, request, files, answer=""):
        paths = []
        for name, text in (files.items() if isinstance(files, dict) else ((n, "x") for n in files)):
            (self.dir / name).write_text(text, encoding="utf-8")
            paths.append(str(self.dir / name))
        got = select_outputs(request, answer, paths)
        self.assertEqual(sorted(got.final + got.working), sorted(paths))
        return [Path(p).name for p in got.final]

    def test_requested_type_wins_over_helpers_for_every_type(self):
        for request, wanted, extra in (
            ("Sıcaklığı CSV dosyasına kaydeden küçük bir Python betiğini anlatan kısa bir Türkçe HTML rehber hazırla. "
             "Örnek kod donanım olmadan da denenebilsin ve gerçekten çalıştığını doğrula.", ["rehber.html"], ["kaydet.py", "dogrulama.py"]),
            ("Bütçemi özetleyen bir PDF hazırla", ["butce.pdf"], ["butce.md", "grafik_uret.py"]),
            ("Güneş sistemi hakkında 5 slaytlık sunum yap", ["gunes.pptx"], ["gunes_render.py", "kapak.png"]),
            ("Bana kedili bir logo çiz", ["logo.png"], ["logo_prompt.txt"]),
            ("30 saniyelik tanıtım videosu oluştur", ["tanitim.mp4"], ["sahne1.png", "anlatim.wav"]),
            ("Klasördeki büyük dosyaları listeleyen bir betik yaz", ["buyukler.py"], ["test_buyukler.py"]),
            ("Harcamalarımı excel tablosu yap", ["harcama.xlsx"], ["harcama.json"]),
            ("Fotoğrafları zip arşivi olarak ver", ["foto.zip"], ["liste.txt"]),
            ("Toplantı notlarını word dosyasına dönüştür", ["notlar.docx"], ["notlar.md"]),
        ):
            with self.subTest(request):
                self.assertEqual(self.pick(request, extra + wanted), wanted)

    def test_several_requested_results_stay_together(self):
        self.assertEqual(self.pick("Raporu hem PDF hem de sunum olarak hazırla", ["r.pdf", "r.pptx", "r.md"]), ["r.pdf", "r.pptx"])
        self.assertEqual(self.pick("Bir HTML sayfası ve onu dolduran bir Python betiği yaz", ["s.html", "doldur.py"]), ["s.html", "doldur.py"])

    def test_pictures_inside_a_document_are_not_separate_results(self):
        files = {"kapak.png": "x", "yedek.png": "x", "rehber.html": "<img src='kapak.png'><img src='yedek.png'>"}
        self.assertEqual(self.pick("Yerel RAG rehberi hazırla", files), ["rehber.html"])

    def test_named_file_and_only_file_are_never_hidden(self):
        self.assertEqual(self.pick("test_a.py dosyasını düzelt", ["test_a.py"]), ["test_a.py"])
        self.assertEqual(self.pick("bunu hallet", ["kontrol.py"]), ["kontrol.py"])
        self.assertEqual(self.pick("bunu kaydet", ["a.txt", "b.txt"]), ["a.txt", "b.txt"])

    def test_topic_is_not_an_output_type(self):
        self.assertEqual(requested_kinds("PDF okuyucular hakkında bir HTML sayfası yap"), {"html"})
        self.assertEqual(requested_kinds("Python öğrenmek istiyorum"), set())
        self.assertEqual(requested_kinds("Bana bir bash betiği yaz"), {"code"})

    def test_code_preview_only_on_request(self):
        files = ["a.py"]
        self.pick("bir betik yaz", files)
        path = str(self.dir / "a.py")
        self.assertFalse(select_outputs("bir betik yaz", "", [path]).show_code)
        self.assertTrue(select_outputs("bir betik yaz ve kodu göster", "", [path]).show_code)
        self.assertEqual(trim_card({"path": path, "previewText": "x"}, show_code=False)["previewText"], "")
        self.assertEqual(trim_card({"path": path, "previewText": "x"}, show_code=True)["previewText"], "x")
        self.assertEqual(trim_card({"path": "/a/not.txt", "previewText": "x"}, show_code=False)["previewText"], "x")

    def test_text_does_not_repeat_the_card(self):
        page = self.dir / "yerel rehber.html"
        page.write_text("x", encoding="utf-8")
        text = f"[HTML rehberini]({page.as_uri()}) hazırladım.\n\nDosya yolu: `{page}`\n\n- {page}\n\nAyrıntı {page} içinde."
        self.assertEqual(without_repeated_files(text, [str(page)]), "HTML rehberini hazırladım.\n\nAyrıntı yerel rehber.html içinde.")
        self.assertEqual(without_repeated_files("Hazır.\n\n[Sayfayı indir](yerel%20rehber.html)\n\nİyi günler.", [str(page)]), "Hazır.\n\nİyi günler.")
        self.assertEqual(without_repeated_files("[Sayfayı indir](<yerel rehber.html>)", [str(page)]), "Sayfayı indir")
        other = "[Site](https://example.org/a) ve /etc/hosts"
        self.assertEqual(without_repeated_files(other, [str(page)]), other)


if __name__ == "__main__":
    unittest.main()
