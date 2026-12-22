"""Automated single-command setup, verification, migration, and rollback for signed `yaver-linux-helpers`.

Security invariants:
- NEVER weakens pacman `SigLevel = Required` (PackageRequired + DatabaseRequired).
- NEVER creates, stores, logs, or exports private GPG keys inside the repo or `.runtime/`.
- NEVER bypasses Polkit / root authorization: builds & verifies locally as unprivileged user,
  then publishes through the root-owned `/usr/lib/yaver-linux/setup-helper` after owner approval. Without that
  helper it refuses and prints the command for the owner's own terminal.
- Integrates Snapper pre/post snapshots and clean legacy Jarvis helper migration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from build_signed_helper_repo import (
    build_signed_package_and_repo,
    verify_signed_repo,
)

REPO_NAME = "yaver-local"
REPO_DIR = Path("/var/lib/yaver-repo")
PACMAN_CONF = Path("/etc/pacman.conf")
HELPER_PKG = "yaver-linux-helpers"


def _mark_authorized_gpg(reason: str) -> None:
    try:
        repo_root = Path(__file__).resolve().parents[1]
        src_dir = str(repo_root / "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        from yaver_linux.agent.realtime_guardian import record_authorized_gpg_context
        record_authorized_gpg_context(reason=reason, gpg_exe=shutil.which("gpg") or "/usr/bin/gpg", ttl_s=15.0)
    except Exception:
        pass


def detect_default_gpg_fingerprint(*, gnupg_home: Path | None = None) -> str:
    """Return the first available secret GPG key fingerprint (public ID only; never touches private key material)."""
    if not shutil.which("gpg"):
        return ""
    if gnupg_home is None:
        _mark_authorized_gpg("detect_default_gpg_fingerprint")
    env = dict(os.environ)
    if gnupg_home is not None:
        env["GNUPGHOME"] = str(gnupg_home.resolve())
    r = subprocess.run(
        ["gpg", "--list-secret-keys", "--with-colons"],
        env=env, capture_output=True, text=True, timeout=10, check=False,
    )
    if r.returncode != 0:
        return ""
    seen_sec = False
    for line in r.stdout.splitlines():
        parts = line.split(":")
        if parts and parts[0] == "sec":
            seen_sec = True
        elif seen_sec and len(parts) > 9 and parts[0] == "fpr":
            return parts[9].strip()
    return ""


_FPR_RE = re.compile(r"^[A-Fa-f0-9]{16,40}$")
_REPO_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")


def validate_gpg_fingerprint(fpr: str) -> str:
    clean = str(fpr or "").strip()
    if not _FPR_RE.fullmatch(clean):
        raise ValueError("Geçersiz GPG parmak izi biçimi (16–40 hex karakter beklenir).")
    return clean


def validate_repo_name(name: str) -> str:
    clean = str(name or "").strip()
    if not _REPO_NAME_RE.fullmatch(clean):
        raise ValueError("Geçersiz yerel depo adı.")
    return clean


def build_privileged_apply_script(
    *,
    stage_dir: Path,
    pubkey_path: Path,
    gpg_fingerprint: str,
    repo_dir: Path = REPO_DIR,
    repo_name: str = REPO_NAME,
    migrate_legacy_jarvis: bool = True,
) -> str:
    """Generate one auditable root shell script (run ONLY with owner Polkit/sudo authorization).

    Security hardening:
    - Validates GPG fingerprint & repo name against strict allowlists.
    - Quotes every shell path with `shlex.quote`.
    - Copies ONLY verified signed `.pkg.tar.*`, `.sig`, `.db*`, and `.files*` artifacts into `/var/lib/yaver-repo`
      (NEVER copies the apply script or temporary files into the pacman repo).
    - Preserves `SigLevel = Required` and never disables or breaks the old `jarvis-linux` project.
    """
    fpr = validate_gpg_fingerprint(gpg_fingerprint)
    rname = validate_repo_name(repo_name)
    q_pub = shlex.quote(str(pubkey_path.resolve()))
    q_fpr = shlex.quote(fpr)
    q_stage = shlex.quote(str(stage_dir.resolve()))
    q_repo = shlex.quote(str(repo_dir))
    q_conf = shlex.quote(str(PACMAN_CONF))
    q_pkg = shlex.quote(HELPER_PKG)
    lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        "umask 022",
        "",
        "# 1. Import and locally sign owner public GPG key in pacman keyring",
        f"pacman-key --add {q_pub}",
        f"pacman-key --lsign-key {q_fpr}",
        "",
        "# 2. Install root-owned signed local repository (artifacts only — never scripts)",
        f"install -dm755 -o root -g root {q_repo}",
        f"find {q_stage} -maxdepth 1 -type f \\( -name 'yaver-linux-helpers-*.pkg.tar.*' -o -name '{rname}.db*' -o -name '{rname}.files*' \\) -exec install -m644 -o root -g root {{}} {q_repo}/ \\;",
        f"ln -sfn {shlex.quote(f'{rname}.db.tar.gz')} {shlex.quote(str(repo_dir / f'{rname}.db'))}",
        f"ln -sfn {shlex.quote(f'{rname}.db.tar.gz.sig')} {shlex.quote(str(repo_dir / f'{rname}.db.sig'))}",
        f"ln -sfn {shlex.quote(f'{rname}.files.tar.gz')} {shlex.quote(str(repo_dir / f'{rname}.files'))}",
        f"ln -sfn {shlex.quote(f'{rname}.files.tar.gz.sig')} {shlex.quote(str(repo_dir / f'{rname}.files.sig'))}",
        f"chown -hR root:root {q_repo}",
        f"chmod 0755 {q_repo}",
        "",
        "# 3. Idempotently register [yaver-local] with SigLevel = Required in /etc/pacman.conf",
        f"if ! grep -q '^\\[{rname}\\]$' {q_conf}; then",
        f"  printf '\\n[{rname}]\\nSigLevel = Required\\nServer = file://{repo_dir}\\n' >> {q_conf}",
        "fi",
        "",
        "# 4. Create Snapper pre-snapshot if root config exists",
        'PRE_SNAP=""',
        'if command -v snapper >/dev/null 2>&1 && [[ -f /etc/snapper/configs/root ]]; then',
        '  PRE_SNAP="$(snapper -c root create -t pre -d "yaver-linux-helpers kurulum/guncelleme" --print-number || true)"',
        '  echo "SNAPPER_PRE_ID=${PRE_SNAP}"',
        "fi",
        "",
        "# 5. Sync signed local repo and install/upgrade yaver-linux-helpers",
        f"pacman -Sy --needed --noconfirm --overwrite usr/lib/yaver-linux/guardian-access-monitor {q_pkg}",
        "",
        "# 6. Create Snapper post-snapshot linked to pre-snapshot",
        'if [[ -n "${PRE_SNAP}" ]]; then',
        '  POST_SNAP="$(snapper -c root create -t post --pre-number "${PRE_SNAP}" -d "yaver-linux-helpers tamamlandi" --print-number || true)"',
        '  echo "SNAPPER_POST_ID=${POST_SNAP}"',
        "fi",
    ]
    if migrate_legacy_jarvis:
        lines.extend([
            "",
            "# 7. Verify new Yaver helpers without touching legacy jarvis-linux",
            "/usr/lib/yaver-linux/management-helper --check",
            "/usr/lib/yaver-linux/admin-helper --check",
        ])
    return "\n".join(lines) + "\n"


def prepare_signed_helper_stage(
    *,
    repo_root: Path,
    gpg_key: str,
    stage_dir: Path,
    gnupg_home: Path | None = None,
    pkgver: str = "",
    pkgrel: str = "",
) -> dict:
    """Build, sign, verify, and export public key (NEVER private key) into an isolated stage dir."""
    stage_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(stage_dir, 0o700)
    if gnupg_home is None:
        _mark_authorized_gpg("prepare_signed_helper_stage")
    build_res = build_signed_package_and_repo(
        repo_root=repo_root,
        output_repo_dir=stage_dir,
        gpg_key=gpg_key,
        repo_name=REPO_NAME,
        pkgver=pkgver,
        pkgrel=pkgrel,
        gnupg_home=gnupg_home,
    )
    ver_res = verify_signed_repo(repo_dir=stage_dir, repo_name=REPO_NAME, gpg_key=gpg_key, gnupg_home=gnupg_home)
    env = dict(os.environ)
    if gnupg_home is not None:
        env["GNUPGHOME"] = str(gnupg_home.resolve())
    pubkey_path = stage_dir / "yaver-owner.pub"
    exp = subprocess.run(
        ["gpg", "--armor", "--export", gpg_key],
        env=env, capture_output=True, text=True, timeout=15, check=False,
    )
    if exp.returncode != 0 or "BEGIN PGP PUBLIC KEY BLOCK" not in exp.stdout:
        raise RuntimeError(f"Genel GPG anahtarı dışa aktarılamadı: {exp.stderr.strip()}")
    pubkey_path.write_text(exp.stdout, encoding="utf-8")
    pubkey_path.chmod(0o644)

    apply_script = stage_dir / "apply-signed-helpers.sh"
    apply_script.write_text(
        build_privileged_apply_script(
            stage_dir=stage_dir,
            pubkey_path=pubkey_path,
            gpg_fingerprint=gpg_key,
        ),
        encoding="utf-8",
    )
    apply_script.chmod(0o755)
    return {
        "ok": True,
        "gpg_fingerprint": gpg_key,
        "stage_dir": str(stage_dir),
        "pubkey_path": str(pubkey_path),
        "apply_script": str(apply_script),
        "build": build_res,
        "verified": ver_res,
    }


def apply_stage(stage: Path) -> int:
    """Publish the stage through the fixed root-owned helper; the user-writable script is never run with privileges."""
    from yaver_linux.actions.setup_helper_client import run_setup_helper

    try:
        print(run_setup_helper("helpers-import", {"stage": str(stage.resolve())}))
        return 0
    except ValueError as exc:
        print(f"{exc}\n\nİlk kurulumda betiği kendiniz inceleyip root kopyasından çalıştırabilirsiniz:\n"
              f"{manual_apply_command(stage / 'apply-signed-helpers.sh')}", file=sys.stderr)
        return 1


def manual_apply_command(script: Path) -> str:
    """One line for the owner's own terminal: copy to a root-only path, check the digest, then run that copy."""
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    copy = "/root/yaver-apply-signed-helpers.sh"
    inner = (f"install -m700 -o root -g root {shlex.quote(str(script.resolve()))} {copy} && "
             f"echo '{digest}  {copy}' | sha256sum -c - && {copy}; rm -f {copy}")
    return f"  sudo sh -c {shlex.quote(inner)}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Automated signed yaver-linux-helpers preparation, verification, and single-step Polkit/sudo install."
    )
    parser.add_argument("--gpg-key", default="", help="GPG fingerprint/ID (auto-detected if omitted)")
    parser.add_argument("--stage-dir", type=Path, default=None, help="Output stage directory")
    parser.add_argument("--apply", action="store_true", help="Publish and install via the root-owned setup helper (Polkit)")
    parser.add_argument("--verify-only", action="store_true", help="Only inspect host helper repository status")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo_root / "src"))
    from yaver_linux.actions.native_alpm import helper_repository_status

    if args.verify_only:
        print(json.dumps(helper_repository_status(), indent=2, ensure_ascii=False))
        return 0

    gpg_key = args.gpg_key.strip() or detect_default_gpg_fingerprint()
    if not gpg_key:
        print(
            "Sistemde imzalama için kullanılacak bir GPG anahtarı bulunamadı.\n"
            "Önce kendi anahtarınızı oluşturun (özel anahtar depoya eklenmez):\n"
            "  gpg --quick-generate-key 'Yaver Linux Sahibi' ed25519 sign 2y\n"
            "Ardından tekrar çalıştırın:\n"
            "  python3 tools/setup_signed_helpers.py --apply",
            file=sys.stderr,
        )
        return 2

    stage = args.stage_dir or Path(tempfile.mkdtemp(prefix="yaver-helpers-stage-"))
    res = prepare_signed_helper_stage(repo_root=repo_root, gpg_key=gpg_key, stage_dir=stage)
    print(json.dumps({
        "ok": True,
        "gpg_fingerprint": res["gpg_fingerprint"],
        "stage_dir": res["stage_dir"],
        "apply_script": res["apply_script"],
        "package_sha256": res["build"]["package_sha256"],
        "signature_verified": res["verified"]["signature_verified"],
    }, indent=2, ensure_ascii=False))

    if args.apply:
        return apply_stage(Path(res["stage_dir"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
