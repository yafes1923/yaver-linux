"""Build the self-contained root-owned system administration helper zipapp.

Does not install or execute the helper on the host system.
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
        package = staging / "jarvis_admin"
        package.mkdir()
        (package / "__init__.py").write_text("", encoding="utf-8")
        for name in ("admin_policy.py", "privileged_admin.py"):
            (package / name).write_bytes((ROOT / "src/yaver_linux/actions" / name).read_bytes())
        (staging / "protocol-version").write_text("1", encoding="utf-8")
        (staging / "paccache-cleanup").write_text("1", encoding="utf-8")
        (staging / "__main__.py").write_text(
            "from jarvis_admin.privileged_admin import main\n\nraise SystemExit(main())\n",
            encoding="utf-8",
        )
        zipapp.create_archive(staging, output, interpreter="/usr/bin/python -I", compressed=True)
    output.chmod(0o755)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / ".dev/admin-helper/admin-helper")
    print(build(parser.parse_args().output))
