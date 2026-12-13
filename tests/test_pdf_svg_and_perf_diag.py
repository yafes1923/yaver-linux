"""Tests for Qt PDF inline SVG rasterization, CSS gradient fallback, and system.diagnose_performance."""
from __future__ import annotations

from pathlib import Path
import json
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from yaver_linux.agent.documents import ArchiveAndDocumentService, _markdown_to_simple_html, _prepare_html_for_qt_pdf, _render_html_to_pdf
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.system_ops import SystemOpsService
from yaver_linux.security import PolicyError


class PdfSvgAndPerfDiagTests(unittest.TestCase):
    def test_inline_svg_rasterized_and_linear_gradient_normalized_in_pdf(self):
        html = """
        <html><head><style>
        .hero { background: linear-gradient(135deg, #0f172a, #1e3a8a); color: #ffffff; padding: 14px; }
        </style></head><body>
        <div class="hero"><h1>Test Baslik</h1></div>
        <svg width="480" height="180" xmlns="http://www.w3.org/2000/svg">
          <rect x="10" y="10" width="460" height="160" rx="12" fill="#0f172a"/>
          <rect x="40" y="50" width="180" height="80" rx="8" fill="#0284c7"/>
          <text x="60" y="95" fill="#ffffff" font-size="20">Katman 1</text>
        </svg>
        </body></html>
        """
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "svg_test.pdf"
            _render_html_to_pdf(html, pdf)
            self.assertTrue(pdf.is_file())
            self.assertGreater(pdf.stat().st_size, 1500)
            imgs = subprocess.run(["pdfimages", "-list", str(pdf)], capture_output=True, text=True, check=False).stdout
            rows = [ln for ln in imgs.splitlines()[2:] if ln.strip()]
            self.assertGreaterEqual(len(rows), 1)

        out_html, cnt = _prepare_html_for_qt_pdf(html)
        self.assertIn("background-color: #0f172a", out_html)
        self.assertNotIn("linear-gradient(", out_html)

    def test_system_diagnose_performance_single_call(self):
        svc = SystemOpsService()
        res = svc.diagnose_performance()
        self.assertTrue(res["ok"])
        self.assertIn("ram", res)
        self.assertIn("boot", res)
        self.assertIn("psi", res)
        self.assertIn("top_memory_apps_pss", res)
        self.assertIsInstance(res["top_memory_apps_pss"], list)

    def test_aggregate_uses_real_collector_contracts_and_preserves_evidence(self):
        from yaver_linux.agent.codex_runtime import model_tool_payload
        svc = SystemOpsService()
        group = {"name": "Konsole", "count": 1, "pss_mib": 22.5, "pss_process_count": 1}
        def journal(*, scope, priority, lines, cancel_event):
            return {"ok": True, "summary": f"journal {scope} {priority} {lines}"}
        with (
            patch.object(svc, "inspect_hardware_inventory", return_value={"ok": True, "summary": "CPU kimliği"}),
            patch.object(svc, "inspect_storage_health", return_value={"ok": True, "summary": "SMART sıcaklığı"}),
            patch.object(svc, "inspect_processes", return_value={"ok": True, "grouped_processes": [group]}),
            patch.object(svc, "query_journal", side_effect=journal),
            patch.object(svc, "inspect_coredumps", return_value={"ok": True, "summary": "Çökme kaydı"}),
            patch("yaver_linux.agent.startup_briefing.read_boot_metrics", return_value={"total_s": 9.1}),
        ):
            result = model_tool_payload("system.diagnose_performance", svc.diagnose_performance())
        self.assertTrue(result["complete_snapshot"])
        self.assertEqual(result["top_memory_apps_pss"][0]["pss_mib"], 22.5)
        self.assertEqual(result["hardware_summary"], "CPU kimliği")
        self.assertEqual(result["storage_summary"], "SMART sıcaklığı")
        self.assertEqual(result["journal_warnings_summary"], "journal both warning 15")
        self.assertEqual(result["coredump_summary"], "Çökme kaydı")
        self.assertLess(len(json.dumps(result, ensure_ascii=False)), 7000)

    def test_direct_document_exports_semantic_figures_and_reports_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = ArchiveAndDocumentService(FileOperationService(Path(tmp)))
            body = (
                "## Denetim\n\nSonuç metni.\n\n"
                "```jarvis-flow\n[\"Kanıtı oku\",\"Belgeyi teslim et\"]\n```\n\n"
                "```yaver-chart\n{\"title\":\"Süre\",\"labels\":[\"A\",\"B\"],\"values\":[1,3]}\n```\n"
            )
            result = service.create_document("denetim.pdf", "Denetim özeti", body)
            self.assertTrue(result["verified"], result)
            self.assertTrue(result["pdf_text_verified"])
            self.assertGreaterEqual(result["pages"], 1)
            self.assertGreaterEqual(result["embedded_images_count"], 2)

    def test_workspace_markdown_images_are_embedded_and_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "gorseller").mkdir()
            Image.new("RGB", (320, 100), "lime").save(root / "gorseller/baglanti.png")
            Image.new("RGBA", (300, 90), (12, 32, 50, 128)).save(root / "gorseller/denetim.png")
            service = ArchiveAndDocumentService(FileOperationService(root))
            body = (
                "## Kurulum\n\n| Adım | Durum |\n| --- | --- |\n| Ağ | Hazır |\n\n"
                "1. Bağla\n2. Kontrol et\n\n"
                "![Bağlantı çizimi](gorseller/baglanti.png)\n\n"
                "3. Devam et\n\n"
                "![Denetim çizimi](gorseller/denetim.png)\n"
            )
            pdf = service.create_document("rehber.pdf", "Ağ Rehberi", body)
            self.assertTrue(pdf["verified"], pdf)
            self.assertEqual(pdf["embedded_images_count"], 2)
            page = service.create_document("rehber.html", "Ağ Rehberi", body)
            self.assertTrue(page["verified"], page)
            page_html = (root / "rehber.html").read_text()
            self.assertEqual(page_html.count("data:image/jpeg;base64,"), 2)
            self.assertIn("<table", page_html)
            self.assertIn('<ol start="3">', page_html)
            pdf_text = subprocess.check_output(["pdftotext", "-layout", str(root / "rehber.pdf"), "-"], text=True)
            self.assertIn("3. Devam et", pdf_text)
            with self.assertRaises(PolicyError):
                service.create_document("unsafe.pdf", "Ağ Rehberi", "![Görsel](../q.png)")
            self.assertFalse((root / "unsafe.pdf").exists())

    def test_page_cache_reuses_acquisition_across_excerpt_sizes(self):
        from yaver_linux.agent.web_research import WebResearchToolService

        text = "Kaynak metni ve doğrulama ayrıntıları. " * 200
        url = "https://example.org/evidence"
        with patch("yaver_linux.agent.web_research.default_read_page", return_value={
            "url": url, "title": "Kaynak", "text": text, "published": "2026-12-01",
        }) as reader:
            service = WebResearchToolService()
            batch = service.web_read_pages([url], max_chars_per_page=600)
            expanded = service.web_read_page(url, max_chars=2500)
            reader.assert_called_once()
        self.assertTrue(batch["ok"])
        self.assertTrue(expanded["cached"])
        self.assertEqual(expanded["text_length"], len(text.strip()))
        self.assertEqual(expanded["text_preview"], text[:2500])


if __name__ == "__main__":
    unittest.main()


class PdfLinkSyntaxTests(unittest.TestCase):
    """2026-12-13 live: a Wikimedia source link ending in "(cropped)" produced an unterminated PDF string
    (Qt writes /URI without escaping parentheses); pdfinfo reported "Syntax Error: Unterminated string"."""

    def test_link_with_parentheses_and_backslash_keeps_pdf_syntax_valid(self):
        url = "https://commons.wikimedia.org/wiki/File:Red_Hat_Tower_--_15_February_2017_(cropped).jpg"
        html = f'<p><a href="{url}">Görsel kaynağı</a> · <a href="https://example.org/a\\b(c">tek</a></p>'
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "links.pdf"
            _render_html_to_pdf(html, out)
            data = out.read_bytes()
            self.assertIn(b"/URI (https://commons.wikimedia.org/wiki/File:Red_Hat_Tower_--_15_February_2017_%28cropped%29.jpg)", data)
            pdfinfo = Path("/usr/bin/pdfinfo")
            if pdfinfo.is_file():
                proc = subprocess.run([str(pdfinfo), str(out)], capture_output=True, text=True, timeout=10)
                self.assertEqual(proc.returncode, 0)
                self.assertNotIn("Syntax Error", proc.stderr)

    def test_structurally_broken_pdf_is_not_published_as_verified(self):
        from yaver_linux.agent.documents import ArchiveAndDocumentService as S
        with tempfile.TemporaryDirectory() as td:
            broken = Path(td) / "b.pdf"
            broken.write_bytes(b"%PDF-1.4\n1 0 obj\n<< /URI (https://x/a_(b) >>\nendobj\ntrailer << /Root 1 0 R >>\n%%EOF\n")
            if Path("/usr/bin/pdfinfo").is_file():
                self.assertTrue(S._pdf_syntax_errors(broken))


class DocumentFigureLayoutTests(unittest.TestCase):
    """2026-12-13 live PDF: headings stranded at page bottoms with their image on the next page, images of
    very different sizes, and a source link cut at the first ")" of a Wikimedia "(cropped)" URL."""

    def test_markdown_link_keeps_balanced_parentheses(self):
        from yaver_linux.agent.documents import _render_inline_markdown
        out = _render_inline_markdown("[Görsel](https://commons.wikimedia.org/wiki/File:A_(cropped).jpg) sonrası")
        self.assertIn('href="https://commons.wikimedia.org/wiki/File:A_(cropped).jpg"', out)
        self.assertNotIn(".jpg)", out.replace('.jpg"', ''))

    def test_each_illustrated_section_starts_a_page_and_plain_sections_do_not(self):
        def image(caption, ref):
            return f'<p class="fig"><img src="x" alt="{caption}"></p>'
        md = "\n".join(
            ["# Rapor"] + [f"## Haber {k}\n![g{k}](g{k}.jpg)\nMetin {k}." for k in range(1, 5)]
            + ["## Notlar\nKaynak notu."])
        out = _markdown_to_simple_html("Rapor", md, image=image)
        heads = re.findall(r"<h2[^>]*>", out)
        self.assertEqual(len(heads), 5)
        self.assertNotIn("page-break-before", heads[0])
        self.assertTrue(all("page-break-before:always" in h for h in heads[1:4]))
        self.assertNotIn("page-break-before", heads[4])
        plain = _markdown_to_simple_html("R", "## A\nmetin\n## B\nmetin\n## C\nmetin")
        self.assertNotIn("page-break-before", plain)

    def test_document_figures_share_one_frame_size(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            Image.new("RGB", (1024, 576), "blue").save(root / "wide.jpg")
            Image.new("RGB", (960, 887), "red").save(root / "tall.jpg")
            svc = ArchiveAndDocumentService.__new__(ArchiveAndDocumentService)
            sizes = {svc._encode_safe_image_data_uri(root / name, max_display_width=480, frame=(16, 9))[1:]
                     for name in ("wide.jpg", "tall.jpg")}
            self.assertEqual(sizes, {(480, 270)})


class HtmlPageBreakTests(unittest.TestCase):
    """2026-12-13 live: Yaver wrote <section class="page"> with .page{page-break-after:always}. Qt's text
    engine ignores <section>, so all news ran together and headings were stranded at page bottoms."""

    @staticmethod
    def pages(html):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "p.pdf"
            _render_html_to_pdf(html, out)
            info = subprocess.run(["pdfinfo", str(out)], capture_output=True, text=True).stdout
            count = int(next(l.split()[-1] for l in info.splitlines() if l.startswith("Pages")))
            return [subprocess.run(["pdftotext", "-f", str(k), "-l", str(k), str(out), "-"], capture_output=True,
                                   text=True).stdout.split() for k in range(1, count + 1)]

    @unittest.skipUnless(Path("/usr/bin/pdftotext").is_file(), "poppler yok")
    def test_semantic_sections_with_class_page_breaks_give_one_page_each_and_no_blank_tail(self):
        html = ('<style>.page{padding:4px;page-break-after:always}</style>'
                + "".join(f'<section class="page"><h2>Haber{k}</h2><p>Metin{k}</p></section>' for k in range(1, 4)))
        pages = self.pages(html)
        self.assertEqual(len(pages), 3, pages)
        for k, words in enumerate(pages, 1):
            self.assertIn(f"Haber{k}", words)

    @unittest.skipUnless(Path("/usr/bin/pdftotext").is_file(), "poppler yok")
    def test_class_page_break_before_does_not_leave_a_blank_first_page(self):
        # Second live attempt: .page{page-break-before:always} with a .page:first-child override Qt ignores.
        html = ('<style>.page{page-break-before:always} .page:first-child{page-break-before:auto}</style>'
                + "".join(f'<section class="page"><h2>Haber{k}</h2></section>' for k in range(1, 4)))
        pages = self.pages(html)
        self.assertEqual(len(pages), 3, pages)
        self.assertIn("Haber1", pages[0])


class PageBreakFirstBlockTests(unittest.TestCase):
    @unittest.skipUnless(Path("/usr/bin/pdftotext").is_file(), "poppler yok")
    def test_break_is_kept_when_an_unclassed_block_precedes_the_first_classed_one(self):
        # Fourth live attempt: first <section> had no class; cancelling the first .page break merged two news.
        html = ('<style>.page{page-break-before:always}</style><section><h2>Haber1</h2></section>'
                + "".join(f'<section class="page"><h2>Haber{k}</h2></section>' for k in range(2, 4)))
        pages = HtmlPageBreakTests.pages(html)
        self.assertEqual([p[0] for p in pages], ["Haber1", "Haber2", "Haber3"], pages)


class PdfLayoutReportTests(unittest.TestCase):
    """2026-12-13 live: without screen sharing Yaver could not see a blank first page or stranded headings.
    The export result now carries a per-page layout summary the model can read."""

    @unittest.skipUnless(Path("/usr/bin/pdftotext").is_file(), "poppler yok")
    def test_export_result_reports_each_page_and_flags_a_blank_page(self):
        html = ('<style>.page{page-break-before:always}</style>'
                '<div class="page"></div>'
                + "".join(f'<div class="page"><h2>Haber{k}</h2><p>Metin {k}</p></div>' for k in range(1, 3)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "r.html").write_text(html, encoding="utf-8")
            service = ArchiveAndDocumentService(FileOperationService(root))
            with patch("yaver_linux.agent.documents._qt_page_structure", side_effect=lambda m: m):
                result = service.export_pdf("r.html", "r.pdf")
        layout = result["page_layout"]
        self.assertEqual(len(layout), result["pages"])
        self.assertTrue(any(row["starts_with"].startswith("Haber1") for row in layout), layout)
        self.assertTrue(any("boş" in w for w in result["layout_warnings"]), result["layout_warnings"])


class HtmlFixedImageFrameTests(unittest.TestCase):
    """2026-12-13 live: img{width:168mm;height:76mm;object-fit:contain}. Qt ignores object-fit and CSS image
    size, so differently shaped photos printed at different widths although the author asked for one frame."""

    def _sizes(self, html_text):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            Image.new("RGB", (1024, 576), "blue").save(root / "wide.jpg")
            Image.new("RGB", (960, 887), "red").save(root / "tall.jpg")
            service = ArchiveAndDocumentService(FileOperationService(root))
            out, count = service._inline_html_images(html_text, root, root)
        return count, set(re.findall(r'width="(\d+)" height="(\d+)"', out))

    def test_css_fixed_image_box_gives_every_image_the_same_frame(self):
        count, sizes = self._sizes('<style>img{width:168mm;height:76mm;object-fit:contain}</style>'
                                   '<img src="wide.jpg"><img src="tall.jpg">')
        self.assertEqual(count, 2)
        self.assertEqual(len(sizes), 1, sizes)

    def test_images_without_a_fixed_box_keep_their_own_shape(self):
        count, sizes = self._sizes('<img src="wide.jpg"><img src="tall.jpg">')
        self.assertEqual(count, 2)
        self.assertEqual(len(sizes), 2, sizes)
