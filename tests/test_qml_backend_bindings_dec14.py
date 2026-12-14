"""2026-12-14: Jarvis -> Yaver geçişinde "Guardian" -> "Muhafız" metin değişikliği QML kodundaki yöntem
adlarına da uygulandı (`backend.automation.dismissMuhafızIssue(...)`), Python yuvaları ise `...Guardian...`
olarak kaldı. QML bilinmeyen yöntemi sessizce çağıramadığı için Güvenlik sayfasındaki "Uyarıyı kaldır",
tarama, kural ve koruma düğmeleri hiçbir şey yapmıyordu. Bu test, QML'nin çağırdığı her arka uç yönteminin
Python tarafında gerçekten tanımlı olduğunu genel olarak denetler."""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "yaver_linux"

_CALL = re.compile(
    r"\b(?:backend|lrn|learning|wizard\.appBackend|appBackend|setupWizard)"
    r"(?:\.(?:automation|learning|voice|setup))?\.([A-Za-z_\u00c0-\u024f][\w\u00c0-\u024f]*)\s*\("
)


def _python_names() -> set[str]:
    text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in SRC.rglob("*.py"))
    names = set(re.findall(r"def\s+([A-Za-z_]\w*)\s*\(", text))
    names |= set(re.findall(r"^\s*([A-Za-z_]\w*)\s*=\s*(?:Property|Signal)\(", text, re.M))
    return names


class QmlBackendBindingTests(unittest.TestCase):
    def test_every_qml_backend_call_exists_in_python(self):
        defined = _python_names() | {"connect", "disconnect"}
        missing = []
        for qml in sorted((SRC / "ui").glob("*.qml")):
            for n, line in enumerate(qml.read_text(encoding="utf-8").splitlines(), 1):
                code = re.sub(r'"(?:\\.|[^"\\])*"', '""', line.split("//")[0])
                for m in _CALL.finditer(code):
                    if m.group(1) not in defined:
                        missing.append(f"{qml.name}:{n}: {m.group(1)}")
        self.assertEqual(missing, [], "QML, Python'da olmayan yöntemleri çağırıyor:\n" + "\n".join(missing))

    def test_no_non_ascii_identifiers_in_qml_code(self):
        bad = []
        for qml in sorted((SRC / "ui").glob("*.qml")):
            for n, line in enumerate(qml.read_text(encoding="utf-8").splitlines(), 1):
                code = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', line.split("//")[0])
                for tok in re.findall(r"\b[A-Za-z_]\w*\b", code):
                    if re.search(r"[^\x00-\x7f]", tok) and re.search(r"[a-z][A-Z]|^[a-z]+[^\x00-\x7f]*[A-Z]", tok):
                        bad.append(f"{qml.name}:{n}: {tok}")
        self.assertEqual(bad, [], "\n".join(bad))


if __name__ == "__main__":
    unittest.main()
