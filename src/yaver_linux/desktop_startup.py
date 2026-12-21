"""Install or remove Yaver's user-local XDG login entry."""
from .paths import project_root as _yaver_root
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from hashlib import sha256


def profile_id(directory: Path) -> str:
    return sha256(os.fsencode(directory.resolve())).hexdigest()[:20]


def set_login_startup(enabled: bool, profile: Path | None = None, *, ledger_dir: Path | None = None) -> None:
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    suffix = "-" + profile_id(profile) if profile is not None else ""
    entry = config / "autostart" / f"yaver-linux{suffix}.desktop"
    if not enabled:
        entry.unlink(missing_ok=True)
        return
    launcher = _yaver_root() / "yaver"
    if launcher.is_file() and os.access(launcher, os.X_OK):
        command = (str(launcher), "--autostart")
    else:
        command = (sys.executable, "-m", "yaver_linux", "--autostart")
    if profile is not None:
        command += ("--profile", str(profile.resolve()))
    # Exec uses desktop-entry escaping before argument unquoting.
    args = []
    for arg in command:
        arg = arg.replace("%", "%%")
        for char in ('\\', '"', '`', '$'):
            arg = arg.replace(char, '\\' + char)
        args.append('"' + arg.replace('\\', '\\\\') + '"')
    entry.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=entry.parent, delete=False) as stream:
        temporary = Path(stream.name)
        content = (
            "[Desktop Entry]\nType=Application\nName=Yaver Linux\n"
            f"Exec={' '.join(args)}\nIcon=yaver-linux\nTerminal=false\n"
        )
        stream.write(content)
    try:
        temporary.replace(entry)
    finally:
        temporary.unlink(missing_ok=True)
    if ledger_dir is not None:
        from .agent.guardian import record_yaver_managed_file
        record_yaver_managed_file(ledger_dir, entry, content)
