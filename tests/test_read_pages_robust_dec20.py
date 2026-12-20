"""One address too many or an old http link does not cost a whole model turn."""
import unittest
from unittest.mock import patch

from yaver_linux.agent.web_research import WebResearchToolService


class ReadPages(unittest.TestCase):
    def setUp(self):
        self.service, self.read = WebResearchToolService(), []

    def page(self, url, **_):
        self.read.append(url)
        if "bad" in url:
            return {"ok": False, "url": url, "error": "Sertifika geçersiz."}
        return {"ok": True, "url": url, "title": "T", "text_preview": "metin"}

    def test_first_five_are_read_and_the_rest_named(self):
        with patch.object(self.service, "web_read_page", side_effect=self.page):
            out = self.service.web_read_pages([f"https://a.example/{i}" for i in range(7)])
        self.assertEqual(len(self.read), 5)
        self.assertIn("https://a.example/6", str(out))

    def test_http_becomes_https_and_the_reason_of_a_failure_is_told(self):
        with patch.object(self.service, "web_read_page", side_effect=self.page):
            out = self.service.web_read_pages(["http://a.example/x", "https://a.example/x", "http://bad.example/"])
        self.assertEqual(sorted(self.read), ["https://a.example/x", "https://bad.example/"])
        self.assertIn("Sertifika geçersiz.", out["summary"])

    def test_the_real_tools_accept_a_little_too_much(self):
        import tempfile
        from pathlib import Path
        from yaver_linux.agent.service import AgentService
        with tempfile.TemporaryDirectory() as td:
            registry = AgentService(Path(td)).registry
            registry.validate_params("web.read_pages", {"urls": [f"https://a.example/{i}" for i in range(7)]})
            registry.validate_params("task.update_plan", {
                "steps": [{"step": "a" * 300, "status": "pending"}], "note": "b" * 400,
                "hypotheses": [{"hypothesis": "c" * 300, "status": "testing", "evidence": "d" * 300}]})


if __name__ == "__main__":
    unittest.main()
