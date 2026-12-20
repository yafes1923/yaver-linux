"""Faz 6 Görev 6/11 (2026-12-19, modelsiz): genel biçim dönüştürme. Kurulu gerçek araçlarla, geçici klasörde."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from yaver_linux.agent import format_convert as fc
from yaver_linux.agent.files import FileOperationService
from yaver_linux.security import PolicyError

SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="60" height="40"><rect x="5" y="5" width="30" height="20" fill="teal"/></svg>'


def needs(*tools):
    have = {e.name: bool(e.binary()) for e in fc.FormatConversionService(None).engines}
    missing = [t for t in (*tools,) if not have.get(t)]
    if not shutil.which("bwrap"):
        missing.append("bwrap")
    return unittest.skipIf(missing, f"araç yok: {missing}")


class Base(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name).resolve()
        self.s = fc.FormatConversionService(FileOperationService(self.root))

    def put(self, name, data):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data.encode() if isinstance(data, str) else data)
        return p

    def go(self, sources, target, **kw):
        return self.s.convert([sources] if isinstance(sources, str) else sources, target, root_override=self.root, **kw)


class RoutingTests(Base):
    def test_names(self):
        self.assertEqual([fc.format_of(n) for n in ("a.JPEG", "b.tar.gz", "c.tgz", "gz", "x.bilinmeyen")],
                         ["jpg", "tar.gz", "tar.gz", "", ""])
        self.assertEqual([fc._stem(n) for n in ("a.b.png", "yedek.tar.gz", "rapor.v2.docx")], ["a.b", "yedek", "rapor.v2"])

    def test_literal_requests_only(self):
        self.assertEqual(fc.parse_request("a.csv ve b.csv dosyalarını excel formatına dönüştür"),
                         {"sources": ["a.csv", "b.csv"], "target_format": "xlsx"})
        self.assertEqual(fc.parse_request("Müzik klasöründeki tüm flac dosyalarını mp3'e çevir"),
                         {"sources": ["Müzik"], "source_format": "flac", "target_format": "mp3"})
        for text in ("raporu pdf'e dönüştür", "bu cümleyi İngilizceye çevir", "a.png ile b.png'yi karşılaştır", "a.png'yi daha güzel yap"):
            self.assertIsNone(fc.parse_request(text), text)

    def test_missing_tool_is_named_and_nothing_is_installed(self):
        self.put("a.svg", SVG)
        rsvg = next(e for e in self.s.engines if e.name == "rsvg-convert")
        with mock.patch.object(rsvg, "binary", return_value=""), mock.patch.object(fc.Job, "run") as run:
            r = self.go("a.svg", "png")
        self.assertFalse(r["ok"])
        self.assertIn("librsvg", r["error"])
        run.assert_not_called()

    def test_impossible_conversion_is_explained(self):
        self.put("a.png", b"x")
        self.assertIn("vektör", self.go("a.png", "svg")["error"])
        self.assertIn("zaten", self.go("a.png", "png")["error"])
        with self.assertRaises(PolicyError):
            self.go("a.png", "olmayanbicim")

    def test_failed_route_falls_back_to_another(self):
        class Fake(fc.Engine):
            def __init__(self, name, cost, text):
                self.name, self.cost, self.text_out = name, cost, text

            def binary(self):
                return "/usr/bin/true"

            def potential(self):
                return {("txt", "md")}

            def convert(self, src, a, b, job):
                out = job.new(b)
                out.write_text(self.text_out)
                return [out]
        self.put("a.txt", "bir iki üç dört")
        self.s.engines = [Fake("bozuk", 1, "alakasız"), Fake("iyi", 5, "bir iki üç dört")]
        r = self.go("a.txt", "md")
        self.assertEqual(r["converted"][0]["route"], ["txt→md (iyi)"])
        self.s.engines.pop()
        self.assertFalse(self.go("a.txt", "md")["ok"])
        self.assertEqual(len(list(self.root.glob("*.md"))), 1)


class LocalPlanTests(Base):
    def _plan(self, text):
        from types import SimpleNamespace

        from yaver_linux.agent.registry import CapabilityRegistry
        from yaver_linux.agent.service import AgentService
        from yaver_linux.security import Mode
        registry = CapabilityRegistry()
        self.s.register_capabilities(registry)
        owner = SimpleNamespace(workspace_root=str(self.root), files=self.s.files, converter=self.s, registry=registry, _mode=Mode.ROOT)
        return AgentService.local_convert_plan(owner, text, "p1")

    def test_existing_files_run_without_a_model(self):
        self.put("a.png", b"x")
        self.assertEqual(self._plan("a.png'yi webp'ye çevir").steps[0].params, {"sources": ["a.png"], "target_format": "webp"})
        # imkânsız dönüşümün nedeni de yerelde bilinir
        self.assertIsNotNone(self._plan("a.png'yi svg'ye dönüştür"))
        self.assertIsNone(self._plan("yok.png'yi webp'ye çevir"))
        self.assertIsNone(self._plan("resmi webp'ye çevir"))


class SafetyTests(Base):
    def test_originals_and_existing_outputs_are_never_replaced(self):
        src = self.put("a.csv", "x;y\n1;2\n")
        other = self.put("a.tsv", "dokunma")
        digest = hashlib.sha256(src.read_bytes()).digest()
        r = self.go("a.csv", "tsv")
        self.assertEqual(Path(r["output_path"]).name, "a (2).tsv")
        self.assertEqual((other.read_text(), hashlib.sha256(src.read_bytes()).digest()), ("dokunma", digest))
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(".")], [])

    def test_paths_outside_the_workspace_are_refused(self):
        for bad in ("/etc/passwd", "../x.png"):
            with self.assertRaises(PolicyError):
                self.go(bad, "pdf")

    def test_batch_reports_each_file(self):
        self.put("k/a.csv", "x,y\n1,2\n")
        self.put("k/b.csv", "")
        self.put("k/c.txt", "ilgisiz")
        r = self.go("k", "tsv", source_format="csv", output_dir="cikti")
        self.assertEqual((r["ok"], r["verified"], r["partial"], len(r["converted"]), len(r["failed"])), (True, False, True, 1, 1))
        self.assertIn("boş", r["summary"])
        self.assertEqual([p.name for p in (self.root / "cikti").iterdir()], ["a.tsv"])

    @needs("magick")
    def test_damaged_input_and_cancel_leave_nothing_behind(self):
        self.put("bozuk.png", b"\x89PNG\r\n\x1a\n bozuk")
        self.assertFalse(self.go("bozuk.png", "jpg")["ok"])
        stop = threading.Event()
        stop.set()
        self.put("a.svg", SVG)
        self.assertIn("ptal", self.go("a.svg", "png", cancel_event=stop)["error"])
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["a.svg", "bozuk.png"])

    @needs("rsvg-convert", "magick")
    def test_tools_cannot_read_other_files(self):
        secret = self.put("gizli.svg", SVG)
        job = fc.Job(self.root, deadline=fc.time.monotonic() + 20)
        with self.assertRaises(fc.ConversionError):
            job.work = self.root / "w"
            job.work.mkdir()
            job.run(["/usr/bin/cat", str(secret)])


class RealConversionTests(Base):
    @needs("magick", "rsvg-convert", "pdftocairo")
    def test_images(self):
        self.put("a.svg", SVG)
        png = self.go("a.svg", "png")
        self.assertTrue(png["verified"], png)
        self.assertIn("60×40", png["summary"])
        self.assertEqual(self.go("a.png", "tiff")["converted"][0]["warnings"], [])
        jpg = self.go("a.png", "jpg")["converted"][0]["warnings"]
        self.assertTrue(any("saydamlık" in w for w in jpg) and any("PSNR" in w for w in jpg), jpg)
        self.assertTrue(self.go("a.png", "pdf")["verified"])

    @needs("x2t")
    def test_tables_keep_codes_and_dates(self):
        self.put("t.csv", "Kod;Ad;Tutar;Tarih\n007;Çağrı;12.5;2026-12-19\n")
        x = self.go("t.csv", "xlsx")
        self.assertEqual((x["verified"], x["converted"][0]["warnings"]), (True, []), x)
        self.go("t.xlsx", "csv", output_dir="geri")
        self.assertEqual((self.root / "geri/t.csv").read_text(), "Kod,Ad,Tutar,Tarih\n007,Çağrı,12.5,2026-12-19\n")

    @needs("x2t")
    def test_documents_keep_text(self):
        self.put("r.md", "# Başlık\n\nİğne, çöğür ve şölen üzerine bir yazı.\n")
        for fmt in ("docx", "odt", "rtf", "html"):
            r = self.go("r.md", fmt)
            self.assertTrue(r["verified"], r)
            self.assertIn("%100", r["summary"])
        self.put("d.txt", "düz metin belgesi burada")
        self.assertTrue(self.go("d.txt", "rtf")["verified"])

    @needs("ffmpeg")
    def test_media(self):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=64x48:r=10:d=1", "-f", "lavfi", "-i", "sine=d=1",
                        "-c:v", "mpeg4", "-c:a", "aac", str(self.root / "v.mp4")], check=True)
        copy = self.go("v.mp4", "mkv")
        self.assertEqual((copy["verified"], copy["converted"][0]["warnings"]), (True, []), copy)
        sound = self.go("v.mp4", "wav")
        self.assertTrue(sound["verified"] and any("Yalnız ses" in w for w in sound["converted"][0]["warnings"]), sound)
        self.put("sahte.mp3", "ses değil")
        self.assertFalse(self.go("sahte.mp3", "wav")["ok"])

    @needs("bsdtar")
    def test_archives(self):
        with zipfile.ZipFile(self.root / "a.zip", "w") as zf:
            zf.writestr("ğ klasör/ş.txt", "içerik" * 50)
        r = self.go("a.zip", "tar.zst")
        self.assertTrue(r["verified"] and "SHA-256" in r["summary"], r)
        for member in ("../../kacis.txt", "a/../../b.txt", "/mutlak.txt"):
            with zipfile.ZipFile(self.root / "kotu.zip", "w") as zf:
                zf.writestr(member, "x")
            self.assertIn("güvensiz", self.go("kotu.zip", "7z")["error"], member)


if __name__ == "__main__":
    unittest.main()
