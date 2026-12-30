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
        motor = Path(__file__).resolve().parents[1] / "tools" / "mk1"
        kaynak = (motor / "ikili/x86_64/KAYNAK").read_text().strip()
        sys.path.insert(0, str(motor))
        from yk import cekirdek, ikili, pencere
        self.assertEqual(ikili.ozet(), rust_source_digest(motor))
        self.assertEqual(cekirdek.IKILI, default_rust_binary(motor))
        self.assertEqual((pencere.IKILI.name, pencere.IKILI.parent), ("yk-onay", cekirdek.IKILI.parent))
        self.assertEqual(kaynak, rust_source_digest(motor), "Çekirdek kaynağı değişti: tools/build_desktop_engine.py çalıştır")

    def test_release_archive_and_old_updaters_carry_the_engine(self):
        """0.1.0/0.2.0 güncelleyicisi yalnız kendi listesindeki kök klasörleri kopyalar; motor bunlardan birinde durmalı."""
        import tarfile
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
        import prepare_release
        from yaver_linux.agent.desktop_engine import ENGINE_BINARIES, default_motor_dir
        kok = Path(__file__).resolve().parents[1]
        self.assertIn(default_motor_dir().relative_to(kok).parts[0], ("src", "assets", "tools", "packaging", "docs"))
        with tempfile.TemporaryDirectory() as d:
            arsiv = Path(d) / "a.tar.gz"
            prepare_release.build_release_archive(kok, "9.9.9", arsiv)
            with tarfile.open(arsiv) as t:
                kip = {m.name.split("/", 1)[1]: m.mode for m in t.getmembers()}
        for ad in ENGINE_BINARIES:
            self.assertEqual(kip[f"tools/mk1/ikili/x86_64/{ad}"] & 0o111, 0o111)
        for ad in ("KAYNAK",):
            self.assertIn(f"tools/mk1/ikili/x86_64/{ad}", kip)
        self.assertIn("tools/mk1/yk/surec.py", kip)


if __name__ == "__main__":
    unittest.main()
