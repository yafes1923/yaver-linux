"""Build the self-contained root-owned Guardian access monitor zipapp (does not install or run it)."""
import argparse
from pathlib import Path
import tempfile
import zipapp

ROOT = Path(__file__).resolve().parents[1]


def build(output: Path) -> Path:
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        staging = Path(temporary)
        pkg = staging / "jarvis_guardian_access"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "monitor.py").write_bytes((ROOT / "src/yaver_linux/actions/guardian_access_monitor.py").read_bytes())
        (staging / "__main__.py").write_text(
            "from jarvis_guardian_access.monitor import main\n\nraise SystemExit(main())\n", encoding="utf-8")
        zipapp.create_archive(staging, output, interpreter="/usr/bin/python -I", compressed=True)
    output.chmod(0o755)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / ".dev/guardian-access/guardian-access-monitor")
    print(build(parser.parse_args().output))
