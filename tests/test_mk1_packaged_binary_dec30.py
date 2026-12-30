"""Sürüm paketindeki hazır MK v1 çekirdeği yalnız aynı kaynağa aitse kullanılır."""
from pathlib import Path
import platform
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from yaver_linux.agent.desktop_engine import default_rust_binary, is_rust_binary_outdated, packaged_rust_binary, rust_source_digest


class PackagedBinaryTests(unittest.TestCase):
    def test_used_only_when_executable_and_source_matches(self):
        with tempfile.TemporaryDirectory() as d:
            m = Path(d)
            (m / "rust/src").mkdir(parents=True)
            (m / "rust/Cargo.toml").write_text("a")
            (m / "rust/src/main.rs").write_text("b")
            yerel = m / "rust/target/release/yk-cekirdek"
            self.assertEqual(default_rust_binary(m), yerel)
            k = m / "ikili" / platform.machine()
            k.mkdir(parents=True)
            (k / "yk-cekirdek").write_bytes(b"x")
            (k / "KAYNAK").write_text(rust_source_digest(m))
            self.assertIsNone(packaged_rust_binary(m))  # çalıştırılabilir değil
            (k / "yk-cekirdek").chmod(0o755)
            self.assertIsNone(packaged_rust_binary(m))  # onay penceresi eksik
            (k / "yk-onay").write_bytes(b"x")
            (k / "yk-onay").chmod(0o755)
            self.assertEqual(default_rust_binary(m), k / "yk-cekirdek")
            self.assertFalse(is_rust_binary_outdated(m))
            (m / "rust/src/main.rs").write_text("değişti")
            self.assertEqual(default_rust_binary(m), yerel)
            self.assertTrue(is_rust_binary_outdated(m))

    def test_shipped_binary_belongs_to_shipped_source(self):
        motor = Path(__file__).resolve().parents[1] / "motor"
        kaynak = (motor / "ikili/x86_64/KAYNAK").read_text().strip()
        sys.path.insert(0, str(motor))
        from yk import cekirdek, ikili, pencere
        self.assertEqual(ikili.ozet(), rust_source_digest(motor))
        self.assertEqual(cekirdek.IKILI, default_rust_binary(motor))
        self.assertEqual((pencere.IKILI.name, pencere.IKILI.parent), ("yk-onay", cekirdek.IKILI.parent))
        self.assertEqual(kaynak, rust_source_digest(motor), "Çekirdek kaynağı değişti: tools/build_desktop_engine.py çalıştır")


if __name__ == "__main__":
    unittest.main()
