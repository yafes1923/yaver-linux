"""Build the small self-contained system helper. Does not install or run it."""
import argparse
from pathlib import Path
import tempfile
import zipapp

ROOT=Path(__file__).resolve().parents[1]


def build(output):
    output=Path(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        staging=Path(temporary)
        package=staging/'jarvis_management';package.mkdir()
        (package/'__init__.py').write_text('')
        for name in ('native_alpm.py','package_policy.py','privileged_packages.py','transaction_log.py'):
            (package/name).write_bytes((ROOT/'src/yaver_linux/actions'/name).read_bytes())
        (staging/'protocol-version').write_text('2')
        # zipapp's generated launcher ignores a callable's return value.
        (staging/'__main__.py').write_text(
            'from jarvis_management.privileged_packages import main\n\nraise SystemExit(main())\n'
        )
        (staging/'exit-status').write_text('1')
        (staging/'remove-recurse').write_text('1')
        (staging/'multi-remove').write_text('1')
        zipapp.create_archive(staging,output,interpreter='/usr/bin/python -I',compressed=True)
    output.chmod(0o755)
    return output


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,default=ROOT/'.dev/management-helper/management-helper')
    print(build(parser.parse_args().output))
