"""Local forum/document previews open in the isolated browser as content, never as file:// pages
(2026-12-14: the preview verifier could not open a Yaver-written .html draft and fell back to
screen sharing + scrolling the owner's Brave)."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent.browser import BrowserAutomationService
from yaver_linux.security import PolicyError


class LocalPreview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.ws = self.home / "Projeler" / "ws"
        self.ws.mkdir(parents=True)
        self.svc = BrowserAutomationService(workspace_root=self.ws, backend="playwright")
        self.calls = []

        def fake_call(op, params, **kw):
            self.calls.append((op, params))
            return {"ok": True, "title": "Önizleme", "image_count": 2, "nav_generation": 1, "tab_id": "t"}

        self.svc._call = fake_call
        self.svc._resolve_backend = lambda: "playwright"
        self.home_patch = mock.patch("yaver_linux.agent.browser.Path.home", return_value=self.home)
        self.home_patch.start()

    def tearDown(self):
        self.home_patch.stop()
        self.tmp.cleanup()

    def _write(self, rel, text="<h2 style='color:red'>Başlık</h2><img src='https://example.org/a.png'>"):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def test_workspace_html_is_loaded_as_content(self):
        p = self._write("Projeler/ws/rehber-onizleme.html")
        res = self.svc.open_local_preview(str(p))
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        op, params = self.calls[-1]
        self.assertEqual(op, "set_content")
        self.assertIn("Başlık", params["html"])
        self.assertNotIn("url", params)

    def test_relative_path_resolves_in_workspace_and_home_file_allowed(self):
        self._write("Projeler/ws/a.html")
        self.assertTrue(self.svc.open_local_preview("a.html")["ok"])
        p = self._write("onizleme.htm")
        self.assertTrue(self.svc.open_local_preview(str(p))["ok"])

    def test_refuses_hidden_non_html_symlink_and_outside_home(self):
        hidden = self._write(".config/x.html")
        txt = self._write("Projeler/ws/notes.txt")
        target = self._write("Projeler/ws/real.html")
        link = self.ws / "link.html"
        os.symlink(target, link)
        outside = Path(self.tmp.name) / "dis.html"
        outside.write_text("<p>x</p>", encoding="utf-8")
        for bad in (hidden, txt, link, outside, self.ws / "yok.html"):
            with self.assertRaises(PolicyError, msg=str(bad)):
                self.svc.open_local_preview(str(bad))
        self.assertEqual(self.calls, [])

    def test_refuses_oversized_file(self):
        p = self._write("Projeler/ws/big.html", "x" * (2 * 1024 * 1024 + 1))
        with self.assertRaises(PolicyError):
            self.svc.open_local_preview(str(p))


if __name__ == "__main__":
    unittest.main()
