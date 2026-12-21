"""Build the self-contained root-owned Guardian read-only helper zipapp (does not install or run it).

Installed by the Arch/CachyOS helper package as /usr/lib/yaver-linux/guardian-helper and
authorized only through the `org.yaverlinux.muhafiz` Polkit action (packaging/org.yaverlinux.muhafiz.policy).
"""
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
        pkg = staging / "yaver_guardian_helper"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "guardian_helper.py").write_bytes((ROOT / "src/yaver_linux/actions/guardian_helper.py").read_bytes())
        (staging / "__main__.py").write_text(
            "from yaver_guardian_helper.guardian_helper import main\n\nraise SystemExit(main())\n", encoding="utf-8")
        zipapp.create_archive(staging, output, interpreter="/usr/bin/python -I", compressed=True)
    output.chmod(0o755)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    print(build(parser.parse_args().output))
