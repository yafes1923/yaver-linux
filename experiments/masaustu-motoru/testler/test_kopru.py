"""Python ile Rust'ın konuşması."""
import json, subprocess, unittest
from pathlib import Path
IKILI = Path(__file__).parents[1] / "rust/target/release/yk-cekirdek"
class Kopru(unittest.TestCase):
    def test_satir_satir(self):
        p = subprocess.run([str(IKILI)], input='{"no":1,"is":"surum"}\nbozuk\n{"no":2,"is":"yok"}\n', capture_output=True, text=True, timeout=10)
        r = [json.loads(l) for l in p.stdout.splitlines()]
        self.assertEqual((p.returncode, len(r), r[0]), (0, 3, {"no": 1, "tamam": "0.1.0", "ms": r[0]["ms"]})); self.assertIn("hata", r[1]); self.assertIn("hata", r[2])
unittest.main()
