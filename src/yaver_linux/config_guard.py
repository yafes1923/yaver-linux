"""General test-isolation gate and atomic backup/rollback transactions for external user configs.

Prevents tests, isolated profiles, or partial mutations from ever corrupting real user settings
(such as Steam/game configs, KDE configs, browser profiles, or shell profiles) without an
explicit verified backup and deterministic rollback path.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import uuid
from typing import Any

from .security import PolicyError

# Relative directories under a user's real HOME that tests and isolated profiles may NEVER mutate.
PROTECTED_HOME_SUBPATHS: tuple[tuple[str, ...], ...] = (
    (".local", "share", "Steam"),
    (".steam",),
    (".config",),
    (".var", "app"),
    (".mozilla",),
    (".ssh",),
    (".gnupg",),
)

PROTECTED_HOME_FILES: frozenset[str] = frozenset({
    ".bashrc", ".bash_profile", ".zshrc", ".profile", ".gitconfig",
})


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _in_test_or_isolated_context() -> bool:
    if os.environ.get("YAVER_ISOLATED_TEST") == "1":
        return True
    if os.environ.get("YAVER_NO_DESKTOP_SIDE_EFFECTS", "").strip().casefold() in ("1", "on", "yes", "true"):
        return True
    if os.environ.get("YAVER_DESKTOP_SIDE_EFFECTS", "").strip().casefold() in ("0", "off", "no", "false"):
        return True
    if os.environ.get("YAVER_ISOLATED_PROFILE") == "1":
        return True
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return True
    if "unittest" in sys.modules or "pytest" in sys.modules:
        return True
    return False


def _real_user_home() -> Path:
    """Resolve the real OS user home via passwd when available, falling back to Path.home()."""
    try:
        import pwd
        pw_dir = pwd.getpwuid(os.getuid()).pw_dir
        if pw_dir:
            return Path(pw_dir).resolve()
    except Exception:
        pass
    return Path.home().resolve()


def user_config_mutation_allowed(
    target_path: Path | str,
    *,
    real_home: Path | None = None,
    force_isolated_check: bool | None = None,
) -> tuple[bool, str]:
    """Check whether mutating `target_path` is permitted in the current execution context.

    Under automated tests or isolated profiles, writes inside the real OS user's protected
    config/game/Steam/browser directories are refused fail-closed, while temporary/sandboxed
    directories remain allowed.
    """
    isolated = _in_test_or_isolated_context() if force_isolated_check is None else bool(force_isolated_check)
    if not isolated:
        return True, ""
    try:
        raw = Path(target_path).expanduser()
        resolved = raw.parent.resolve() / raw.name
    except OSError:
        return False, "Hedef yapılandırma yolu doğrulanamadı."
    home = (real_home or _real_user_home()).resolve()
    try:
        rel = resolved.relative_to(home)
    except ValueError:
        return True, ""
    parts = rel.parts
    if not parts:
        return False, "Test veya izole profil gerçek kullanıcı ev dizinini değiştiremez."
    if len(parts) == 1 and parts[0] in PROTECTED_HOME_FILES:
        return False, f"Test veya izole profil gerçek kullanıcı dosyasını değiştiremez ({parts[0]})."
    for sub in PROTECTED_HOME_SUBPATHS:
        if len(parts) >= len(sub) and parts[:len(sub)] == sub:
            return False, (
                "Test veya izole profil gerçek kullanıcı/oyun yapılandırma dizinine yazamaz "
                f"(~/{'/'.join(sub)})."
            )
    return True, ""


class AtomicConfigTransaction:
    """Fail-closed backup, atomic write, and SHA-256 verified rollback for external config files."""

    def __init__(
        self,
        backup_root: Path | str,
        *,
        real_home: Path | None = None,
        enforce_isolation: bool | None = None,
    ) -> None:
        self.backup_root = Path(backup_root).expanduser().resolve()
        self.backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._real_home = real_home
        self._enforce_isolation = enforce_isolation

    def _tx_dir(self, tx_id: str) -> Path:
        clean = "".join(c for c in str(tx_id or "") if c.isalnum() or c in ("-", "_"))
        if not clean or clean != str(tx_id):
            raise PolicyError("Geçersiz yedek işlem kimliği.")
        return self.backup_root / clean

    def begin(
        self,
        target_path: Path | str,
        *,
        tool: str,
        reason: str,
        require_existing_read: bool = True,
    ) -> dict[str, Any]:
        """Snapshot an existing config file before mutation. Refuses symlinks and unreadable targets."""
        raw = Path(target_path).expanduser()
        ok, err = user_config_mutation_allowed(
            raw, real_home=self._real_home, force_isolated_check=self._enforce_isolation
        )
        if not ok:
            raise PolicyError(err)
        if raw.is_symlink():
            raise PolicyError("Sembolik bağlantılı yapılandırma dosyası üzerinde otomatik değişiklik yapılmaz.")

        existed = raw.exists()
        original_bytes = b""
        orig_mode = 0o600
        if existed:
            if not raw.is_file():
                raise PolicyError("Hedef bir normal dosya değil; işlem durduruldu.")
            try:
                st = raw.lstat()
                if stat.S_ISLNK(st.st_mode):
                    raise PolicyError("Sembolik bağlantılı dosya reddedildi.")
                orig_mode = stat.S_IMODE(st.st_mode)
                fd = os.open(raw, os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as fh:
                    original_bytes = fh.read()
            except PolicyError:
                raise
            except OSError as exc:
                raise PolicyError(f"Mevcut kullanıcı ayarı okunamadı; tahminle değiştirilmez ({exc}).") from exc
        elif require_existing_read:
            raise PolicyError("Mevcut yapılandırma dosyası bulunamadı; önceki değer bilinmeden değişiklik yapılmaz.")

        tx_id = f"cfg-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
        tdir = self._tx_dir(tx_id)
        tdir.mkdir(parents=True, exist_ok=False, mode=0o700)
        backup_blob = tdir / "original.bin"
        if existed:
            fd = os.open(backup_blob, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(original_bytes)
                fh.flush()
                os.fsync(fh.fileno())

        manifest = {
            "tx_id": tx_id,
            "path": str(raw.parent.resolve() / raw.name),
            "existed_before": existed,
            "sha256_before": _sha256_bytes(original_bytes) if existed else "",
            "size_before": len(original_bytes),
            "mode_before": orig_mode,
            "tool": str(tool or "unknown")[:80],
            "reason": str(reason or "")[:200],
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "prepared",
            "sha256_after": "",
        }
        self._write_manifest(tdir, manifest)
        return manifest

    @staticmethod
    def _write_manifest(tdir: Path, manifest: dict[str, Any]) -> None:
        mpath = tdir / "manifest.json"
        tmp = tdir / f".manifest.{uuid.uuid4().hex[:6]}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, mpath)

    def _read_manifest(self, tx_id: str) -> tuple[Path, dict[str, Any]]:
        tdir = self._tx_dir(tx_id)
        mpath = tdir / "manifest.json"
        if not mpath.is_file():
            raise PolicyError(f"Yedek kaydı bulunamadı ({tx_id}).")
        data = json.loads(mpath.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise PolicyError("Bozuk yedek manifestosu.")
        return tdir, data

    def commit_bytes(self, tx_id: str, new_bytes: bytes) -> dict[str, Any]:
        """Atomically write `new_bytes` to the snapshotted target using O_NOFOLLOW + fsync + os.replace."""
        tdir, manifest = self._read_manifest(tx_id)
        target = Path(manifest["path"])
        ok, err = user_config_mutation_allowed(
            target, real_home=self._real_home, force_isolated_check=self._enforce_isolation
        )
        if not ok:
            raise PolicyError(err)
        if target.is_symlink():
            raise PolicyError("Hedef dosya sembolik bağlantıya dönüşmüş; yazım reddedildi.")
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = int(manifest.get("mode_before") or 0o600) & 0o777
        tmp = target.parent / f".yaver-cfg-{uuid.uuid4().hex[:8]}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(new_bytes)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, target)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        manifest["sha256_after"] = _sha256_bytes(new_bytes)
        manifest["size_after"] = len(new_bytes)
        manifest["status"] = "committed"
        self._write_manifest(tdir, manifest)
        return manifest

    def commit_text(self, tx_id: str, new_text: str, *, encoding: str = "utf-8") -> dict[str, Any]:
        return self.commit_bytes(tx_id, str(new_text).encode(encoding))

    def rollback(self, tx_id: str) -> dict[str, Any]:
        """Restore the target to its exact pre-mutation bytes and verify SHA-256."""
        tdir, manifest = self._read_manifest(tx_id)
        target = Path(manifest["path"])
        if target.is_symlink():
            raise PolicyError("Hedef sembolik bağlantı; geri yükleme durduruldu.")
        existed = bool(manifest.get("existed_before"))
        if not existed:
            target.unlink(missing_ok=True)
            manifest["status"] = "rolled_back"
            self._write_manifest(tdir, manifest)
            return manifest
        blob = tdir / "original.bin"
        if not blob.is_file() or blob.is_symlink():
            raise PolicyError("Yedek dosyası eksik veya geçersiz; geri yükleme yapılamadı.")
        data = blob.read_bytes()
        expected = str(manifest.get("sha256_before") or "")
        if _sha256_bytes(data) != expected:
            raise PolicyError("Yedek dosyasının SHA-256 doğrulaması başarısız; geri yükleme durduruldu.")
        mode = int(manifest.get("mode_before") or 0o600) & 0o777
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.parent / f".yaver-rb-{uuid.uuid4().hex[:8]}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, target)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        if _sha256_bytes(target.read_bytes()) != expected:
            raise PolicyError("Geri yükleme sonrası SHA-256 doğrulaması uyuşmadı.")
        manifest["status"] = "rolled_back"
        self._write_manifest(tdir, manifest)
        return manifest
