"""One document may be broken or hostile: it must not fill the memory, stop the others, or leave a secret behind."""
import io
import os
from pathlib import Path
import resource
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
import zipfile
import zlib

from yaver_linux import knowledge_hub as hub

SECRET = "gizliparola98765"


def office(members):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return out.getvalue()


def sheet(rows):
    cells = "".join("<row>" + "".join(f'<c t="inlineStr"><is><t>{v}</t></is></c>' for v in row) + "</row>" for row in rows)
    return office({"xl/worksheets/sheet1.xml": f"<worksheet><sheetData>{cells}</sheetData></worksheet>"})


def lying_docx(megabytes):
    """The list at the end of the archive says one byte; the stream inflates to much more."""
    raw = office({"word/document.xml": b"<w>" + b" " * (megabytes << 20) + b"</w>"})
    at = raw.rfind(b"PK\x01\x02")
    return raw[:at + 24] + struct.pack("<I", 1) + raw[at + 28:]


class HostileDocuments(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "belgeler"
        self.docs.mkdir()

    def index(self):
        h = hub.KnowledgeHub(self.root / "hub.sqlite3")
        self.addCleanup(h.close)
        h.add_folder(self.docs) if hasattr(h, "add_folder") else None
        return h, h.index_folder(self.docs)

    def peak(self, name, raw):
        """MB one document needs, in a process of its own with a wall."""
        (self.root / name).write_bytes(raw)
        code = ("import resource,sys;from pathlib import Path;from yaver_linux import knowledge_hub as h;p=Path(sys.argv[1]);r=p.read_bytes()\n"
                "a=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
                "try: h._extract_document_content_structured(p,r,200000)\nexcept ValueError: pass\n"
                "print((resource.getrusage(resource.RUSAGE_SELF).ru_maxrss-a)//1024)")
        env = {**os.environ, "PYTHONPATH": str(Path(hub.__file__).parents[1])}
        done = subprocess.run([sys.executable, "-c", code, str(self.root / name)], env=env, capture_output=True, text=True, timeout=60,
                              preexec_fn=lambda: resource.setrlimit(resource.RLIMIT_AS, (1200 << 20,) * 2))
        self.assertEqual(done.returncode, 0, done.stderr[-400:])
        return int(done.stdout)

    def test_a_small_file_does_not_become_a_large_one_in_memory(self):
        bomb = b"%PDF-1.4\n1 0 obj\n<<>>\nstream\n" + zlib.compress(b"\0" * (300 << 20), 9) + b"\nendstream\nendobj\n"
        self.assertLess(self.peak("a.pdf", bomb), 120)
        self.assertLess(self.peak("b.docx", lying_docx(300)), 120)

    def test_a_pdf_of_open_objects_is_read_in_a_moment(self):
        started = time.monotonic()
        hub._extract_pdf_fallback_pure_python(b"%PDF-1.4\n" + b"1 0 obj " * 40_000 + b"stream\n" * 40_000, 1000)
        self.assertLess(time.monotonic() - started, 3)

    def test_a_broken_document_does_not_stop_the_others(self):
        (self.docs / "a.json").write_text("[" * 100_000)
        torn = bytearray(office({"word/document.xml": b"<w>" + os.urandom(4000).hex().encode() + b"</w>"}))
        torn[60:300] = os.urandom(240)
        (self.docs / "b.docx").write_bytes(torn)
        (self.docs / "c.txt").write_text("sağlam belge")
        h, report = self.index()
        self.assertEqual(len(report.errors), 2, report.errors)
        self.assertEqual([x["file_name"] for x in h.search("sağlam")], ["c.txt"])

    def test_a_column_of_passwords_is_hidden_wherever_its_heading_stands(self):
        rows = [["Hesaplarım", ""], ["Site", "Parola"], ["ornek", SECRET], ["baska", SECRET + "x"]]
        (self.docs / "a.xlsx").write_bytes(sheet(rows))
        (self.docs / "b.csv").write_text("\n".join(",".join(r) for r in rows))
        (self.docs / "c.txt").write_text(f"---\ntags: [is, password={SECRET}]\n---\nmetin")
        h, report = self.index()
        self.assertEqual(report.errors, [])
        h.close()
        with sqlite3.connect(self.root / "hub.sqlite3") as db:
            self.assertNotIn(SECRET, repr(db.execute("SELECT * FROM indexed_documents").fetchall()))

    def test_nothing_of_a_removed_folder_stays_on_the_disk(self):
        for i in range(30):
            (self.docs / f"{i}.txt").write_text(f"zurafakelimesi{i} " * 200)
        h, _ = self.index()
        h.remove_folder(self.docs)
        left = b"".join(p.read_bytes() for p in self.root.glob("hub.sqlite3*"))
        self.assertNotIn(b"zurafakelimesi", left)

    def test_a_folder_swapped_for_a_link_shows_nothing_from_outside(self):
        (self.docs / "alt").mkdir()
        (self.docs / "alt" / "x.txt").write_text("içeride")
        outside = self.root / "disarida"
        outside.mkdir()
        (outside / "x.txt").write_text("disaridakimetin")
        real, done = os.open, []

        def swap(path, *a, **k):
            if str(path).endswith("alt/x.txt") and not done:
                done.append(1)
                os.rename(self.docs / "alt", self.root / "eski")
                (self.docs / "alt").symlink_to(outside)
            return real(path, *a, **k)
        with unittest.mock.patch.object(hub.os, "open", swap):
            h, _ = self.index()
        self.assertTrue(done)
        self.assertEqual(h.search("disaridakimetin"), [])


if __name__ == "__main__":
    unittest.main()
