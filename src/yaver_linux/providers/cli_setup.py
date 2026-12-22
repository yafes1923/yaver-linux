"""Installs the two subscription providers' own command line programs with the makers' own installers, for this user only.

The installer is fetched over HTTPS from the maker's fixed address; it checks the program it downloads against the maker's
published digest and puts it under ~/.local/bin. It runs without a terminal, without root and without any of Yaver's environment.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

CLIS = {
    "codex": {"label": "Codex CLI", "program": "codex", "shell": "sh", "url": "https://chatgpt.com/codex/install.sh",
              "hosts": ("chatgpt.com", "releases.openai.com"), "env": {"CODEX_NON_INTERACTIVE": "1"}},
    "antigravity_acp": {"label": "Antigravity CLI (agy)", "program": "agy", "shell": "bash", "url": "https://antigravity.google/cli/install.sh",
                        "hosts": ("antigravity.google",), "env": {}},
}
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_versions: dict[tuple[str, int], str] = {}


def user_programs_on_path() -> None:
    """A desktop session started before ~/.local/bin existed does not have it on its path, Debian's never does the first time."""
    folder = str(Path.home() / ".local" / "bin")
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    if folder not in parts:
        os.environ["PATH"] = os.pathsep.join([*parts, folder])


def shown_command(provider: str) -> str:
    cli = CLIS[provider]
    fetch = "wget -qO-" if shutil.which("wget") and not shutil.which("curl") else "curl -fsSL"
    return f"{fetch} {cli['url']} | {cli['shell']}"


def _program(provider: str) -> Path | None:
    """The program the connection will really start."""
    try:
        if provider == "codex":
            from .sandbox import find_binary
            return find_binary()
        from .antigravity_acp import find_agy_binary
        return find_agy_binary()
    except (RuntimeError, OSError):
        return None


def state(provider: str) -> dict:
    """What is on this computer. `usable` is what the connection will really accept, which a Node wrapper of Codex is not."""
    cli = CLIS[provider]
    path = _program(provider)
    version = _versions.get((str(path), _stamp(path)), "")
    if path:
        text = f"{cli['label']} kurulu" + (f" · sürüm {version}" if version else "")
    elif shutil.which(cli["program"]):
        text = f"{cli['label']}: kurulu olan npm sarmalayıcısı; Yaver'in yalıtımı resmî bağımsız programı ister. “Kur” onu yanına ekler."
    else:
        text = f"{cli['label']} kurulu değil"
    return {"id": provider, "label": cli["label"], "usable": bool(path), "version": version, "text": text, "command": shown_command(provider)}


def _stamp(path: Path | None) -> int:
    try:
        return path.stat().st_mtime_ns if path else 0
    except OSError:
        return 0


def read_version(provider: str) -> str:
    """Runs the program once per build. Not for the interface thread."""
    if (path := _program(provider)) is None:
        return ""
    key = (str(path), _stamp(path))
    if key not in _versions:
        try:
            out = subprocess.run([str(path), "--version"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL, env=_env({})).stdout
        except (OSError, subprocess.SubprocessError):
            out = ""
        match = re.search(r"\d+\.\d+[\w.\-]*", out)
        _versions[key] = match[0] if match else ""
    return _versions[key]


def _env(extra: dict) -> dict:
    kept = ("HOME", "USER", "LOGNAME", "SHELL", "PATH", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "https_proxy", "HTTPS_PROXY", "no_proxy", "NO_PROXY")
    return {**{k: os.environ[k] for k in kept if k in os.environ}, "LANG": "C.UTF-8", "TERM": "dumb", **extra}


class _MakersOnly(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_address(newurl, self.hosts)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _check_address(url: str, hosts) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in hosts or parts.port not in (None, 443):
        raise ValueError("Kurulum adresi üreticinin kendi adresinden başka yere yönlendirildi.")


def fetch_installer(provider: str, cancelled: Callable[[], bool] = lambda: False, limit_s: float = 60) -> bytes:
    cli = CLIS[provider]
    _check_address(cli["url"], cli["hosts"])
    opener = urllib.request.build_opener(_MakersOnly(cli["hosts"]))
    with opener.open(urllib.request.Request(cli["url"], headers={"User-Agent": "curl/8"}), timeout=20) as answer:
        script, end = b"", time.monotonic() + limit_s
        while len(script) <= 512 * 1024 and (part := answer.read1(65536)):
            script += part
            if cancelled() or time.monotonic() > end:
                raise ValueError("indirme iptal edildi." if cancelled() else "indirme çok uzun sürdü.")
    if len(script) > 512 * 1024 or not script.startswith(b"#!") or b"\0" in script:
        raise ValueError("Üreticinin adresinden beklenen kurulum betiği gelmedi.")
    return script


def install(provider: str, progress: Callable[[float, str], None], cancelled: Callable[[], bool], *,
            fetch: Callable[[str, Callable[[], bool]], bytes] = fetch_installer, limit_s: float = 1200) -> tuple[bool, str]:
    from ..diagnostics import sanitize
    from ..system_packages import present, shown_command as system_command
    cli = CLIS[provider]
    label = cli["label"]
    if os.environ.get("YAVER_ISOLATED_PROFILE"):
        return False, f"{label} ayrı deneme profilinden kurulmaz: program bütün profillerin ortak klasörüne yazılırdı."
    if not present("download"):
        return False, f"{label} için önce indirme aracı gerekiyor: {system_command('download') or 'curl paketini kurun'}"
    progress(0.05, f"{label}: resmî kurulum betiği alınıyor…")
    try:
        script = fetch(provider, cancelled)
    except (OSError, ValueError) as exc:
        return False, f"{label} kurulamadı: {sanitize(str(exc))}"
    if cancelled():
        return False, f"{label} kurulumu iptal edildi."
    with tempfile.TemporaryDirectory(prefix="yaver-kurulum-") as folder:
        path = Path(folder) / "install.sh"
        path.write_bytes(script)
        proc = subprocess.Popen([f"/bin/{cli['shell']}", str(path)], cwd=folder, env=_env(cli["env"]), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
        said: list[str] = []

        def listen() -> None:
            for line in proc.stdout:
                if line := sanitize(" ".join(_ANSI.sub("", line).split()))[:160]:
                    said.append(line)
                    progress(min(0.9, 0.1 + 0.1 * len(said)), f"{label}: {line}")

        reader = threading.Thread(target=listen, daemon=True)
        reader.start()
        end, stopped = time.monotonic() + limit_s, ""
        while proc.poll() is None:
            if cancelled() or time.monotonic() > end:
                stopped = "iptal edildi" if cancelled() else "çok uzun sürdü ve durduruldu"
                _stop(proc)
                break
            time.sleep(0.15)
        reader.join(3)
    if stopped:
        return False, f"{label} kurulumu {stopped}."
    user_programs_on_path()
    if proc.returncode or not state(provider)["usable"]:
        return False, f"{label} kurulamadı: {said[-1] if said else f'çıkış kodu {proc.returncode}'}"
    version = read_version(provider)
    return True, f"{label} kuruldu" + (f" (sürüm {version})." if version else ".")


def _stop(proc: subprocess.Popen) -> None:
    for sign in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sign)  # the second one also ends a child that ignored the first
            proc.wait(5)
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue
