"""Failures from the owner's live local-RAG guide task, fixed as general rules (2026-12-19)."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.agent.browser import BrowserAutomationService
from yaver_linux.agent.guide_checks import checks_note, code_samples, document_checks
from yaver_linux.agent.media_generation import _card_title, _embedded_generator, _generation_lines, _generation_record
from yaver_linux.agent.policy import PolicyError
from yaver_linux.presentation import local_file_uri, message_html
from yaver_linux.safety_constitution import is_sensitive_or_financial_window


class Home(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "ev"
        self.ws = self.home / "proje" / ".runtime" / "workspace"
        self.ws.mkdir(parents=True)
        patcher = patch.object(Path, "home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, path, text="<p>içerik</p>"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class Preview(Home):
    def check(self, path, root=None):
        return self.browser._validate_local_preview_path(str(path), workspace_root=root)

    def setUp(self):
        super().setUp()
        self.browser = BrowserAutomationService()
        self.browser.default_workspace = self.ws

    def test_own_workspace_below_a_dot_folder_opens(self):
        page = self.put(self.ws / "rehber.html")
        self.assertEqual(self.check(page), page)
        self.assertEqual(self.check(page, self.home / "proje"), page)

    def test_private_places_stay_closed(self):
        for path in (self.ws / ".gizli" / "a.html", self.ws.parent / "personal" / "a.html", self.home / ".ssh" / "a.html"):
            with self.assertRaises(PolicyError, msg=str(path)):
                self.check(self.put(path))
        link = self.ws / "baglanti.html"
        link.symlink_to(self.put(self.home / ".ssh" / "b.html"))
        with self.assertRaises(PolicyError):
            self.check(link)


class Links(Home):
    def test_existing_files_become_links_in_every_notation(self):
        page = self.put(self.ws / "yerel rehber.html")
        plain = self.put(self.home / "Belgeler" / "not.md")
        for text, target in ((f"[Rehber]({page})", page), (f"[Rehber](<{page}>)", page), (f"[Rehber]({page.as_uri()})", page),
                             (f"Dosya: `{plain}`", plain), (f"Dosya {plain}.", plain), ("Dosya: `~/Belgeler/not.md`", plain)):
            with patch.dict("os.environ", {"HOME": str(self.home)}):
                self.assertIn(f'href="{target.as_uri()}"', message_html(text), text)

    def test_unsafe_or_missing_files_do_not(self):
        key = self.put(self.home / ".ssh" / "id.txt")
        for raw in (str(key), str(self.home / "yok.txt"), "/etc/passwd", f"file://sunucu{key}", "javascript:alert(1)", ""):
            self.assertEqual(local_file_uri(raw), "", raw)
            self.assertNotIn("href", message_html(f"[x]({raw})"))

    def test_web_links_are_unchanged(self):
        self.assertNotIn("href", message_html("[x](https://example.org/a)"))
        self.assertIn('href="https://example.org/a"', message_html("[x](https://example.org/a)", explicit_links=True))


class Windows(unittest.TestCase):
    def test_document_name_is_not_a_password_window(self):
        for title, app in (("kimlik doğrulama.md — Kate", "org.kde.kate"), ("ödeme akışı.png — Gwenview", "org.kde.gwenview org.kde.gwenview"),
                           ("bitwarden-kurulum.txt [değiştirildi] — KWrite", "org.kde.kwrite")):
            self.assertEqual(is_sensitive_or_financial_window(title, app), (False, ""), title)

    def test_real_dialogs_stay_protected(self):
        for title, app in (("KDE Cüzdan Hizmeti", "org.kde.ksecretd"), ("Kimlik doğrulama gerekli", "org.kde.polkit-kde-authentication-agent-1"),
                           ("Kimlik doğrulama", "org.kde.kate"), ("Enter Password — Kate", "org.kde.kate"),
                           ("a.md — Kate", "org.keepassxc.KeePassXC"), ("kimlik doğrulama.md — Kate", "sahte.uygulama"),
                           ("Kimlik doğrulama.html - Brave", "brave-browser"), ("Ödeme - Brave", "brave-browser")):
            self.assertTrue(is_sensitive_or_financial_window(title, app)[0], title)


class SeparateChecks(unittest.TestCase):
    def test_each_check_is_reported_on_its_own(self):
        good = "# R\n```python\nimport os\nprint(os.name)\n```\n```bash\nls\n```\n"
        checks = document_checks(good, ".md", content_matches=True)
        self.assertIn("çalıştırılmadı", checks["sample_code_tr"])
        self.assertNotIn("preview_tr", checks)
        page = document_checks("<pre><code class='language-python'>def a(:\n  pass</code></pre>", ".html", content_matches=True)
        self.assertTrue(page["sample_code_broken"])
        self.assertIn("henüz denetlenmedi", page["preview_tr"])
        self.assertIn("başarısız", document_checks("x", ".py", content_matches=False)["content_tr"])

    def test_escaped_html_and_forum_code(self):
        self.assertEqual(code_samples("<pre>if a &lt; 2:\n    b()</pre>", ".html"), [("", "if a < 2:\n    b()")])
        self.assertEqual(code_samples("[CODE=python]import os[/CODE]", ".bbcode"), [("python", "import os")])
        self.assertEqual(checks_note(document_checks("düz metin", ".txt", content_matches=True)), "")


class ImageRecord(unittest.TestCase):
    def embedded(self, payload):
        with tempfile.NamedTemporaryFile(suffix=".png") as fh:
            fh.write(b"\x89PNG....caBX" + payload + b"son")
            fh.flush()
            return _embedded_generator(Path(fh.name))

    def test_generator_comes_only_from_the_structured_record(self):
        record = b"\x6dsoftwareAgent\xa2\x64name\x67ChatGPT\x67version\x69gpt-image"
        self.assertEqual(self.embedded(record), "ChatGPT gpt-image")
        self.assertEqual(self.embedded(b"\x6dsoftwareAgent\x67ChatGPT"), "ChatGPT")
        for broken in (b"gpt-image-1 softwareAgent", b"\x6dsoftwareAgent", b"\x6dsoftwareAgent\xa2\x64name", b""):
            self.assertEqual(self.embedded(broken), "", broken)

    def test_card_shows_it_without_claiming_the_provider_said_so(self):
        line = _generation_lines(_generation_record("codex", {"embedded": "ChatGPT gpt-image"}, 1000))[1]
        self.assertEqual(line, "Model: ChatGPT gpt-image (görselin kendi üretim kaydı)")
        self.assertIn("bildirmedi", _generation_lines(_generation_record("codex", {}, 1000))[1])

    def test_description_is_not_cut_inside_a_word(self):
        text = "Yerel RAG akışını gösteren sade teknik çizim " * 4
        self.assertEqual(_card_title(text), text.strip())
        cut = _card_title("uzunkelime " * 200)
        self.assertTrue(cut.endswith("uzunkelime…") and len(cut) <= 601)


if __name__ == "__main__":
    unittest.main()
