"""Build the self-contained root-owned setup helper zipapp (does not install or run it).

Installed by the Arch/CachyOS helper package as /usr/lib/yaver-linux/setup-helper and
authorized only through the `org.yaverlinux.kurulum.*` Polkit actions, one per operation (packaging/org.yaverlinux.kurulum.policy).
"""
import argparse
from pathlib import Path
import tempfile
import zipapp

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    "src/yaver_linux/actions/privileged_setup.py",
    "src/yaver_linux/actions/native_alpm.py",
    "tools/install_guardian_access_monitor.py",
)


def build(output: Path) -> Path:
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        staging = Path(temporary)
        pkg = staging / "yaver_setup_helper"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        for source in SOURCES:
            (pkg / Path(source).name).write_bytes((ROOT / source).read_bytes())
        (staging / "__main__.py").write_text(
            "from yaver_setup_helper.privileged_setup import main\n\nraise SystemExit(main())\n", encoding="utf-8")
        zipapp.create_archive(staging, output, interpreter="/usr/bin/python -I", compressed=True)
    output.chmod(0o755)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    print(build(parser.parse_args().output))
