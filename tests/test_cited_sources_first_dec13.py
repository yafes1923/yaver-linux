"""Sources the answer actually cites lead the source panel (2026-12-13 live OpenAI API turn).

The DaVinci Resolve answer linked Blackmagic's support center, product page and 21.0.1 notice inline, but the
"Kaynaklar (42)" panel opened with old Mac configuration PDFs and kernel.org (research hits in arrival order).
Every source stays available; cited ones come first, in citation order.
"""
import unittest

from yaver_linux.rich_content import order_sources_by_citation

SOURCES = [
    {"url": "https://documents.example.com/old-mac-guide.pdf", "title": "Old"},
    {"url": "https://www.kernel.org/", "title": "Kernel"},
    {"url": "https://www.blackmagicdesign.com/support/", "title": "Support"},
    {"url": "https://www.blackmagicdesign.com/products/davinciresolve", "title": "Product"},
]


class CitedSourcesFirstTests(unittest.TestCase):
    def test_cited_first_in_citation_order_rest_kept(self):
        answer = ("Güncel: [ürün sayfası](https://www.blackmagicdesign.com/products/davinciresolve) ve "
                  "[Support Center](https://www.blackmagicdesign.com/support/).")
        out = order_sources_by_citation(SOURCES, answer)
        self.assertEqual([s["title"] for s in out], ["Product", "Support", "Old", "Kernel"])

    def test_trailing_slash_and_no_citations(self):
        out = order_sources_by_citation(SOURCES, "bkz. https://www.kernel.org")
        self.assertEqual(out[0]["title"], "Kernel")
        self.assertEqual(order_sources_by_citation(SOURCES, "kaynaksız yanıt"), SOURCES)

    def test_non_dict_items_survive(self):
        self.assertEqual(order_sources_by_citation(["x"], "y"), ["x"])


if __name__ == "__main__":
    unittest.main()
