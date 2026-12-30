"""Safe Rollback Manager — verifiable backups, fail-closed external-edit protection, and irreversible action audit.

Built directly on top of `config_guard.AtomicConfigTransaction`, storing manifests and backup
blobs under `<runtime_dir>/rollbacks` with `0o700` directory and `0o600` file permissions.

Security & Integrity Invariants:
- Never silently overwrites changes made afterwards by the user or another program: if the live
  file's SHA-256 differs from `sha256_after`, rollback is rejected fail-closed with
  `external_modification_detected: True` unless the user explicitly passes
  `allow_overwrite_external=True`.
- Corrupted or missing backup blobs fail closed (`SHA-256` mismatch -> rejected).
- Symlinks on target or backup paths are always rejected fail-closed.
- Irreversible external actions (publish, send, network mutation, permanent delete, system package)
  are explicitly logged with `reversible: False` and Turkish reasons, and rollback is always refused.
- Critical system/config paths (`/etc`, `/usr`, `/boot`, systemd units, pacman/Snapper, shell/SSH
  configs) require explicit approval (`requires_explicit_approval: True`); no silent auto-restore.
- Home paths are always masked (`~`) in all public entries and messages; secrets are redacted.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import uuid
from typing import Any

from .config_guard import (
    AtomicConfigTransaction,
    PROTECTED_HOME_FILES,
    _real_user_home,
    _sha256_bytes,
    user_config_mutation_allowed,
)
from .security import PolicyError
from .sensitive_text import mask_secrets

IRREVERSIBLE_CATEGORIES: dict[str, str] = {
    "external_publish": "Harici yayınlama (web/forum/sosyal medya)",
    "external_send": "Harici gönderim (e-posta/mesaj)",
    "network_mutation": "Uzak API veya ağ değişikliği",
    "permanent_delete": "Kalıcı silme",
    "system_package": "Sistem paketi / kök düzey işlem",
}

DEFAULT_IRREVERSIBLE_REASONS_TR: dict[str, str] = {
    "external_publish": "İçerik harici bir platformda yayımlandı; yerel yedekten geri alınamaz.",
    "external_send": "İleti dış alıcıya iletildi; gönderim sonrası yerel geri alma mümkün değildir.",
    "network_mutation": "Uzak sunucuda/API üzerinde durum değişikliği yapıldı; yerel geri alma desteklenmez.",
    "permanent_delete": "Veri geri dönüşüm kutusu kullanılmadan kalıcı olarak silindi; geri alınamaz.",
    "system_package": "Sistem paketi veya çekirdek/sistem anlık görüntüsü değişikliği Polkit ve paket yöneticisi üzerinden yönetilmelidir.",
}

REVERSIBLE_CATEGORIES: dict[str, str] = {
    "file_change": "Dosya değişikliği",
    "config_change": "Yapılandırma değişikliği",
    "system_config": "Kritik sistem yapılandırması",
    "app_setting": "Uygulama ayarı",
}

STATUS_LABELS_TR: dict[str, str] = {
    "committed": "Geri Alınabilir",
    "rolled_back": "Geri Alındı",
    "externally_modified": "Sonradan Değiştirildi",
    "backup_missing": "Yedek Eksik/Bozuk",
    "irreversible": "Geri Alınamaz",
    "prepared": "Hazırlanıyor",
    "failed": "Tamamlanmadı",
    "elsewhere": "Yaver'den geri alınır",
}

_HOME_SEGMENT_RE = re.compile(r"/home/[A-Za-z0-9._-]+(?=/|$)")

_CRITICAL_SYSTEM_PREFIXES: tuple[str, ...] = (
    "/etc",
    "/usr",
    "/boot",
    "/lib/systemd",
    "/var/lib/pacman",
    "/.snapshots",
    "/opt",
)

_CRITICAL_HOME_SUBPATHS: tuple[tuple[str, ...], ...] = (
    (".config", "systemd"),
    (".ssh",),
    (".gnupg",),
)


def mask_home_path(value: str | Path, *, real_home: Path | None = None) -> str:
    """Replace user home directory prefixes with `~` and redact any accidental secrets."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    candidates: list[str] = []
    for base in (real_home, _real_user_home(), Path.home()):
        if base is None:
            continue
        try:
            resolved = str(Path(base).resolve())
        except OSError:
            resolved = str(base)
        if resolved and resolved != "/" and resolved not in candidates:
            candidates.append(resolved)
    masked = raw
    for home_str in sorted(candidates, key=len, reverse=True):
        if masked == home_str:
            masked = "~"
        elif masked.startswith(home_str + "/"):
            masked = "~" + masked[len(home_str):]
        else:
            masked = masked.replace(home_str + "/", "~/")
    masked = _HOME_SEGMENT_RE.sub("~", masked)
    return mask_secrets(masked)


def is_critical_system_path(target_path: str | Path, *, real_home: Path | None = None) -> bool:
    """Return True for critical system, systemd, pacman/Snapper, or sensitive shell/key config paths."""
    raw_str = str(target_path or "").strip()
    if not raw_str:
        return False
    try:
        raw = Path(raw_str).expanduser()
        resolved = raw.parent.resolve() / raw.name
        resolved_str = str(resolved)
    except OSError:
        resolved_str = raw_str

    for prefix in _CRITICAL_SYSTEM_PREFIXES:
        if resolved_str == prefix or resolved_str.startswith(prefix + "/"):
            return True

    # Also catch raw string before symlink resolution (e.g. /etc/systemd/...)
    for prefix in _CRITICAL_SYSTEM_PREFIXES:
        if raw_str == prefix or raw_str.startswith(prefix + "/"):
            return True

    for home in {p.resolve() for p in (real_home, _real_user_home(), Path.home()) if p is not None}:
        try:
            rel = Path(resolved_str).relative_to(home)
        except ValueError:
            continue
        parts = rel.parts
        if not parts:
            return True
        if len(parts) == 1 and parts[0] in PROTECTED_HOME_FILES:
            return True
        for sub in _CRITICAL_HOME_SUBPATHS:
            if len(parts) >= len(sub) and parts[: len(sub)] == sub:
                return True
    return False


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _format_bytes(size: int) -> str:
    val = max(0, int(size))
    if val < 1024:
        return f"{val} B"
    if val < 1024 * 1024:
        return f"{val / 1024:.1f} KB"
    return f"{val / (1024 * 1024):.2f} MB"


def _read_regular_file_sha256(path: Path) -> tuple[bool, bool, str, str]:
    """Read a regular non-symlink file safely and compute its SHA-256.

    Returns `(exists, is_symlink, sha256_hex, error_msg)`.
    """
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False, False, "", ""
    except OSError as exc:
        return False, False, "", str(exc)

    if stat.S_ISLNK(st.st_mode):
        return True, True, "", "Sembolik bağlantı"
    if not stat.S_ISREG(st.st_mode):
        return True, False, "", "Normal dosya değil"

    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        digest = hashlib.sha256()
        with os.fdopen(fd, "rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                digest.update(chunk)
        return True, False, digest.hexdigest(), ""
    except OSError as exc:
        return True, False, "", str(exc)


class RollbackManager:
    """Verifiable backup & fail-closed rollback manager built on `AtomicConfigTransaction`."""

    def __init__(
        self,
        runtime_dir: Path | str,
        *,
        real_home: Path | None = None,
        enforce_isolation: bool | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir).expanduser().resolve()
        self.root = self.runtime_dir / "rollbacks"
        self._real_home = real_home
        self._enforce_isolation = enforce_isolation

        if self.root.is_symlink():
            raise PolicyError("Geri alma dizini sembolik bağlantı olamaz.")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass

        self._tx = AtomicConfigTransaction(
            self.root,
            real_home=real_home,
            enforce_isolation=enforce_isolation,
        )

    def _safe_tx_dir(self, tx_id: str) -> Path:
        clean = "".join(c for c in str(tx_id or "") if c.isalnum() or c in ("-", "_"))
        if not clean or clean != str(tx_id):
            raise PolicyError("Geçersiz geri alma işlem kimliği.")
        tdir = self.root / clean
        if tdir.is_symlink():
            raise PolicyError("Geri alma kayıt dizini sembolik bağlantı olamaz.")
        return tdir

    @staticmethod
    def _write_manifest_atomic(tdir: Path, manifest: dict[str, Any]) -> None:
        mpath = tdir / "manifest.json"
        if mpath.is_symlink():
            raise PolicyError("Manifesto sembolik bağlantı olamaz.")
        tmp = tdir / f".manifest.{uuid.uuid4().hex[:6]}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, mpath)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    def _read_manifest(self, tx_id: str) -> tuple[Path, dict[str, Any]]:
        tdir = self._safe_tx_dir(tx_id)
        mpath = tdir / "manifest.json"
        if mpath.is_symlink() or not mpath.is_file():
            raise PolicyError(f"Geri alma kaydı bulunamadı ({tx_id}).")
        fd = os.open(mpath, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read(256 * 1024)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise PolicyError("Bozuk geri alma manifestosu.")
        return tdir, data

    def begin_file_change(
        self,
        target_path: Path | str,
        *,
        tool: str,
        reason: str,
        title: str = "",
        category: str = "file_change",
        require_existing_read: bool = False,
        requires_explicit_approval: bool | None = None,
    ) -> dict[str, Any]:
        """Take a verifiable pre-change snapshot (SHA-256, size, mode) via `AtomicConfigTransaction`."""
        manifest = self._tx.begin(
            target_path,
            tool=tool,
            reason=mask_secrets(str(reason or "")),
            require_existing_read=require_existing_read,
        )
        tx_id = str(manifest["tx_id"])
        tdir = self._safe_tx_dir(tx_id)
        target_str = str(manifest.get("path") or "")
        critical = (
            bool(requires_explicit_approval)
            if requires_explicit_approval is not None
            else is_critical_system_path(target_str, real_home=self._real_home)
        )
        norm_cat = str(category or "file_change").strip()
        if norm_cat not in REVERSIBLE_CATEGORIES:
            norm_cat = "system_config" if critical else "file_change"
        elif critical and norm_cat == "file_change":
            norm_cat = "system_config"

        clean_reason = mask_home_path(reason or "", real_home=self._real_home)[:240]
        clean_title = mask_home_path(
            title or reason or f"Dosya değişikliği ({Path(target_str).name})",
            real_home=self._real_home,
        )[:140]

        manifest.update(
            {
                "reversible": True,
                "category": norm_cat,
                "title_tr": clean_title,
                "reason_tr": clean_reason,
                "requires_explicit_approval": critical,
                "path_masked": mask_home_path(target_str, real_home=self._real_home),
            }
        )
        self._write_manifest_atomic(tdir, manifest)
        return self._evaluate_entry(tdir, manifest)

    def commit_file_change(
        self,
        tx_id: str,
        new_content: bytes | str,
        *,
        encoding: str = "utf-8",
    ) -> dict[str, Any]:
        """Atomically write new content and store `sha256_after` for external-edit detection."""
        tdir, prev_manifest = self._read_manifest(tx_id)
        if not bool(prev_manifest.get("reversible", True)):
            raise PolicyError("Geri alınamaz kayıt üzerine dosya yazımı yapılamaz.")
        new_bytes = new_content if isinstance(new_content, (bytes, bytearray)) else str(new_content).encode(encoding)
        try:
            updated = self._tx.commit_bytes(tx_id, bytes(new_bytes))
        except Exception:
            prev_manifest["status"] = "failed"
            prev_manifest["failed_at_utc"] = _now_utc_iso()
            self._write_manifest_atomic(tdir, prev_manifest)
            raise

        # Preserve RollbackManager metadata across AtomicConfigTransaction write
        for key in ("reversible", "category", "title_tr", "reason_tr", "requires_explicit_approval", "path_masked"):
            if key in prev_manifest and key not in updated:
                updated[key] = prev_manifest[key]
        updated["committed_at_utc"] = _now_utc_iso()
        self._write_manifest_atomic(tdir, updated)
        return self._evaluate_entry(tdir, updated)

    def record_reversible_change(
        self,
        target_path: Path | str,
        new_content: bytes | str,
        *,
        tool: str,
        reason: str,
        title: str = "",
        category: str = "file_change",
        require_existing_read: bool = False,
        requires_explicit_approval: bool | None = None,
        encoding: str = "utf-8",
    ) -> dict[str, Any]:
        """One-step atomic backup + write + SHA-256 commit for a reversible file/config mutation."""
        prepared = self.begin_file_change(
            target_path,
            tool=tool,
            reason=reason,
            title=title,
            category=category,
            require_existing_read=require_existing_read,
            requires_explicit_approval=requires_explicit_approval,
        )
        return self.commit_file_change(prepared["tx_id"], new_content, encoding=encoding)

    def record_irreversible_action(
        self,
        *,
        category: str,
        title: str,
        reason_tr: str = "",
        tool: str = "system",
        target_label: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record an irreversible external action so the user has an honest audit trail."""
        cat = str(category or "").strip()
        if cat not in IRREVERSIBLE_CATEGORIES:
            raise ValueError(
                f"Geçersiz geri alınamaz işlem kategorisi: {cat!r}. "
                f"Beklenenler: {', '.join(sorted(IRREVERSIBLE_CATEGORIES))}."
            )

        clean_reason = mask_home_path(
            str(reason_tr or "").strip() or DEFAULT_IRREVERSIBLE_REASONS_TR[cat],
            real_home=self._real_home,
        )[:320]
        clean_title = mask_home_path(
            str(title or "").strip() or IRREVERSIBLE_CATEGORIES[cat],
            real_home=self._real_home,
        )[:160]
        masked_target = mask_home_path(target_label, real_home=self._real_home)[:200]

        safe_meta: dict[str, str] = {}
        if isinstance(metadata, dict):
            for k, v in list(metadata.items())[:12]:
                clean_k = str(k or "").strip()[:48]
                if not clean_k:
                    continue
                safe_meta[clean_k] = mask_home_path(str(v or ""), real_home=self._real_home)[:160]

        tx_id = f"irr-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
        tdir = self._safe_tx_dir(tx_id)
        tdir.mkdir(parents=True, exist_ok=False, mode=0o700)
        try:
            os.chmod(tdir, 0o700)
        except OSError:
            pass

        manifest = {
            "tx_id": tx_id,
            "reversible": False,
            "status": "irreversible",
            "category": cat,
            "title_tr": clean_title,
            "reason_tr": clean_reason,
            "tool": str(tool or "system")[:80],
            "path": "",
            "path_masked": masked_target,
            "existed_before": False,
            "sha256_before": "",
            "sha256_after": "",
            "size_before": 0,
            "size_after": 0,
            "requires_explicit_approval": False,
            "timestamp_utc": _now_utc_iso(),
            "metadata": safe_meta,
        }
        self._write_manifest_atomic(tdir, manifest)
        return self._evaluate_entry(tdir, manifest)

    # ------------------------------------------------------------------
    # Changes made by Yaver's tools (`agent/undo_keeper.py`): recorded before, sealed after
    # ------------------------------------------------------------------
    @staticmethod
    def _mark(path: Path) -> dict[str, Any]:
        """What tells later whether this is still the same thing."""
        try:
            st = path.lstat()
        except OSError:
            return {}
        mark: dict[str, Any] = {"dev": st.st_dev, "ino": st.st_ino, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "folder": stat.S_ISDIR(st.st_mode)}
        if stat.S_ISREG(st.st_mode) and st.st_size <= 64 * 1024 * 1024:
            mark["sha256"] = _read_regular_file_sha256(path)[2]
        return mark

    @classmethod
    def _same(cls, path: Path, mark: dict[str, Any]) -> bool:
        now = cls._mark(path)
        if not now or not mark or now["folder"] != mark["folder"]:
            return False
        if mark.get("sha256"):
            return now.get("sha256") == mark["sha256"]
        # Too large for a checksum: a move keeps size and time, writing into it does not.
        what = ("dev", "ino") if mark["folder"] else ("size", "mtime_ns")
        return all(now[k] == mark.get(k) for k in what)

    def _open_record(self, extra: dict[str, Any]) -> str:
        tx_id = f"chg-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"
        tdir = self._safe_tx_dir(tx_id)
        tdir.mkdir(mode=0o700)
        self._write_manifest_atomic(tdir, {
            "tx_id": tx_id, "reversible": True, "status": "prepared", "category": "file_change", "path": "", "existed_before": False,
            "sha256_before": "", "sha256_after": "", "size_before": 0, "size_after": 0, "timestamp_utc": _now_utc_iso(), **extra})
        return tx_id

    def begin_change(self, path: Path, extra: dict[str, Any]) -> str:
        entry = self.begin_file_change(path, tool=str(extra["tool"]), reason=str(extra["title_tr"]))
        tdir, manifest = self._read_manifest(entry["tx_id"])
        way = {"tool": "files.restore_trashed", "args": {"paths": [manifest["path"]]}} if manifest["existed_before"] else {
            "tool": "files.trash", "args": {"path": manifest["path"]}}
        self._write_manifest_atomic(tdir, {**manifest, **extra, "undo": way})
        return entry["tx_id"]

    def begin_move(self, pairs: list[tuple[Path, Path]], extra: dict[str, Any]) -> str:
        """``pairs``: (from, to). A file that will be written over is kept as well, so that going back loses nothing."""
        rows = [{"from": str(a), "to": str(b), "mark": self._mark(a)} for a, b in pairs]
        tx_id = self._open_record({**extra, "kind": "move", "pairs": rows, "path": rows[0]["to"],
                                   "undo": {"tool": "files.move", "args": {"source": rows[0]["to"], "destination": rows[0]["from"]}}})
        target = pairs[0][1]
        if len(pairs) == 1 and target.is_file() and not target.is_symlink() and target.stat().st_size <= 64 * 1024 * 1024:
            tdir, manifest = self._read_manifest(tx_id)
            data = target.read_bytes()
            fd = os.open(tdir / "original.bin", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            self._write_manifest_atomic(tdir, {**manifest, "covered_sha256": _sha256_bytes(data), "covered_size": len(data), "covered_mode": stat.S_IMODE(target.stat().st_mode)})
        return tx_id

    def begin_elsewhere(self, extra: dict[str, Any]) -> str:
        return self._open_record({**extra, "kind": "elsewhere"})

    def record_made(self, path: Path, extra: dict[str, Any]) -> str:
        mark = self._mark(path)
        return self._open_record({**extra, "status": "committed", "path": str(path), "sha256_after": mark.get("sha256", ""), "size_after": mark.get("size", 0),
                                  "committed_at_utc": _now_utc_iso(), "undo": {"tool": "files.trash", "args": {"path": str(path)}}})

    def path_of(self, tx_id: str) -> str:
        return str(self._read_manifest(tx_id)[1].get("path") or "")

    def _discard(self, tdir: Path) -> None:
        if tdir.parent == self.root and tdir.is_dir() and not tdir.is_symlink():
            shutil.rmtree(tdir)

    def seal(self, tx_id: str, *, ok: bool, op_id: str = "", cut_off: bool = False) -> None:
        """What the tool really did, read from the disk and not from its answer. A record of nothing is dropped."""
        tdir, manifest = self._read_manifest(tx_id)
        kind = manifest.get("kind")
        path = Path(str(manifest.get("path") or "/"))
        done = {**manifest, "status": "committed", "committed_at_utc": _now_utc_iso(), "tool_ok": ok, "cut_off": cut_off}
        if kind == "move":
            moved = [p for p in manifest["pairs"] if not os.path.lexists(p["from"]) and self._same(Path(p["to"]), p["mark"])]
            if not moved:
                return self._discard(tdir)
            done["pairs"], done["path"] = moved, moved[0]["to"]
            done["undo"] = {"tool": "files.move", "args": {"source": moved[0]["to"], "destination": moved[0]["from"]}}
        elif kind == "elsewhere":
            gone = bool(manifest.get("path")) and not os.path.lexists(path)
            if manifest.get("path") and not gone or not manifest.get("path") and not ok and not cut_off:
                return self._discard(tdir)
            if op_id:
                done["op_id"] = op_id
                if manifest["undo"]["tool"] == "admin.rollback":
                    done["undo"] = {"tool": "admin.rollback", "args": {"op_id": op_id}}
        else:
            exists, _link, sha, _err = _read_regular_file_sha256(path)
            if exists == bool(manifest["existed_before"]) and (not exists or sha == manifest["sha256_before"]):
                return self._discard(tdir)
            done["sha256_after"], done["size_after"] = sha, path.stat().st_size if exists else 0
        self._write_manifest_atomic(tdir, done)

    def _manifests(self) -> list[tuple[Path, dict[str, Any]]]:
        """Newest first. Several changes fall into one second: their exact order is in the record."""
        out = []
        for tdir in self.root.iterdir() if self.root.is_dir() else ():
            try:
                if not tdir.is_symlink() and tdir.is_dir():
                    out.append(self._read_manifest(tdir.name))
            except (PolicyError, OSError, ValueError):
                continue
        return sorted(out, key=lambda row: (str(row[1].get("timestamp_utc") or ""), int(row[1].get("at_ns") or 0)), reverse=True)

    def settle(self, alive) -> int:
        """Changes that were begun and never sealed, because their process died."""
        count = 0
        for _tdir, manifest in self._manifests():
            if manifest.get("status") == "prepared" and manifest.get("owner") and not alive(str(manifest["owner"])):
                self.seal(str(manifest["tx_id"]), ok=False, cut_off=True)
                count += 1
        return count

    def _is_back(self, manifest: dict[str, Any]) -> bool:
        """The state before the change is there again."""
        path = Path(str(manifest.get("path") or "/"))
        if manifest.get("kind") == "move":
            return all(self._same(Path(p["from"]), p["mark"]) for p in manifest["pairs"]) and (
                not manifest.get("covered_sha256") or _read_regular_file_sha256(path)[2] == manifest["covered_sha256"])
        if manifest.get("kind") == "elsewhere":
            return bool(manifest.get("path")) and os.path.lexists(path)
        exists, _link, sha, _err = _read_regular_file_sha256(path)
        return sha == manifest.get("sha256_before") if manifest.get("existed_before") else not exists

    def note_undone(self, tool: str, *, op_id: str = "", scope: str = "", verified: bool = True, but: set[str] = frozenset()) -> list[str]:
        """After a tool that can bring something back: which changes are really undone now."""
        done = []
        for tdir, manifest in self._manifests()[:60]:
            if manifest.get("status") != "committed" or manifest.get("tx_id") in but:
                continue
            way = str((manifest.get("undo") or {}).get("tool") or "")
            if tool != way and tool not in {"files.trash": ("files.trash_batch",), "files.move": ("files.rename",)}.get(way, ()):
                continue  # a file that was moved on is not a file that was never made
            if manifest.get("kind") == "elsewhere" and not manifest.get("path"):
                back = verified and (
                    bool(op_id) and manifest.get("op_id") == op_id if tool == "admin.rollback" else
                    tool == "kde.undo_last_change" and (scope == "all" or not done))
            else:
                back = self._is_back(manifest)
            if back:
                self._write_manifest_atomic(tdir, {**manifest, "status": "rolled_back", "rolled_back_at_utc": _now_utc_iso(), "undone_by": tool})
                done.append(str(manifest["tx_id"]))
        return done

    def trim(self, entries: int, size: int) -> None:
        """The oldest finished records go when there are too many or they take too much room."""
        total = 0
        for n, (tdir, manifest) in enumerate(self._manifests()):
            total += int(manifest.get("size_before") or 0) + int(manifest.get("covered_size") or 0)
            if n and (n >= entries or total > size) and manifest.get("status") != "prepared":
                self._discard(tdir)

    def _move_back(self, tdir: Path, manifest: dict[str, Any], *, force: bool) -> dict[str, Any]:
        """Each thing back to where it was; nothing that stands there meanwhile is written over."""
        tx_id, left, error = str(manifest["tx_id"]), list(manifest["pairs"]), ""
        while left and not error:
            there, home = Path(left[0]["to"]), Path(left[0]["from"])
            allowed, why = user_config_mutation_allowed(home, real_home=self._real_home, force_isolated_check=self._enforce_isolation)
            if not allowed:
                error = why
            elif os.path.lexists(home):
                error = f"{home.name} eski yerinde şimdi başka bir şey var; üzerine yazılmadı."
            elif there.is_symlink() or not os.path.lexists(there):
                error = f"{there.name} taşındığı yerde bulunamadı."
            elif not force and not self._same(there, left[0]["mark"]):
                error = f"{there.name} sonradan değiştirilmiş; geri taşınmadı."
            elif not home.parent.is_dir():
                error = f"{home.parent.name} klasörü artık yok."
            elif home.parent.resolve() != home.parent or there.parent.resolve() != there.parent:
                error = "Klasörlerden biri artık başka bir yere bağlı; geri taşınmadı."
            else:
                mark = self._mark(there)
                shutil.move(str(there), str(home))
                if os.path.lexists(there) or not self._same(home, mark):
                    error = f"{home.name} geri taşındı ama doğrulanamadı."
                else:
                    left.pop(0)
        if not error and manifest.get("covered_sha256"):
            data = (tdir / "original.bin").read_bytes()
            target = Path(manifest["pairs"][0]["to"])
            if _sha256_bytes(data) != manifest["covered_sha256"]:
                error = "Üzerine yazılan dosyanın yedeği bozuk; dosya geri konmadı."
            else:
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, int(manifest.get("covered_mode") or 0o600))
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                if _read_regular_file_sha256(target)[2] != manifest["covered_sha256"]:
                    error = "Üzerine yazılan dosya geri kondu ama doğrulanamadı."
        count = len(manifest["pairs"]) - len(left)
        if error:
            if count and left:  # what is back is back; the record keeps the rest
                self._write_manifest_atomic(tdir, {**manifest, "pairs": left, "path": left[0]["to"]})
            return {"ok": False, "tx_id": tx_id, "status": "externally_modified" if left else "rollback_failed", "external_modification_detected": bool(left),
                    "error_tr": error + (f" {count} öge geri taşındı." if count else "")}
        self._write_manifest_atomic(tdir, {**manifest, "status": "rolled_back", "rolled_back_at_utc": _now_utc_iso(), "undone_by": "owner"})
        return {"ok": True, "tx_id": tx_id, "status": "rolled_back", "message_tr": f"{count} öge eski yerine taşındı ve doğrulandı."}

    def _verify_backup_blob(self, tdir: Path, manifest: dict[str, Any]) -> tuple[bool, bool, str]:
        """Verify original.bin presence and SHA-256 when `existed_before` is True.

        Returns `(backup_ok, blob_corrupted, detail_tr)`.
        """
        if not bool(manifest.get("existed_before")):
            return True, False, ""
        expected = str(manifest.get("sha256_before") or "")
        blob = tdir / "original.bin"
        exists, is_link, actual_sha, err = _read_regular_file_sha256(blob)
        if not exists:
            return False, False, "Yedek dosyası bulunamadı; geri alma yapılamaz."
        if is_link:
            return False, True, "Yedek dosyası sembolik bağlantıya dönüşmüş; geri alma reddedildi."
        if err:
            return False, True, f"Yedek dosyası okunamadı ({err})."
        if not expected or actual_sha != expected:
            return False, True, "Yedek dosyasının SHA-256 doğrulaması başarısız; bozuk yedek uygulanamaz."
        return True, False, ""

    def _check_external_modification(self, manifest: dict[str, Any]) -> tuple[bool, bool, str]:
        """Check whether the target file changed after Yaver committed its write.

        Returns `(external_modified, target_is_symlink, detail_tr)`.
        """
        target_str = str(manifest.get("path") or "")
        if not target_str:
            return False, False, ""
        target = Path(target_str)
        exists, is_link, live_sha, err = _read_regular_file_sha256(target)
        if is_link:
            return True, True, "Hedef dosya sembolik bağlantıya dönüşmüş; geri alma engellendi."
        if err:
            return True, False, f"Hedef dosya okunamadı ({err}); sonradan değiştirilmiş sayıldı."
        expected_after = str(manifest.get("sha256_after") or "")
        if expected_after:
            if not exists:
                return (
                    True,
                    False,
                    "Hedef dosya sonradan kullanıcı veya başka bir program tarafından silinmiş.",
                )
            if live_sha != expected_after:
                return (
                    True,
                    False,
                    "Dosya sonradan kullanıcı veya başka bir program tarafından değiştirilmiş. "
                    "Sonradan yapılan değişiklikler sessizce ezilmez.",
                )
        return False, False, ""

    def _evaluate_entry(self, tdir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
        """Compute live verification status and safe masked UI dictionary for a manifest."""
        tx_id = str(manifest.get("tx_id") or tdir.name)
        reversible = bool(manifest.get("reversible", True))
        raw_status = str(manifest.get("status") or ("committed" if reversible else "irreversible"))
        raw_path = str(manifest.get("path") or "")
        path_masked = mask_home_path(
            manifest.get("path_masked") or raw_path,
            real_home=self._real_home,
        )
        requires_approval = bool(manifest.get("requires_explicit_approval")) or (
            reversible and is_critical_system_path(raw_path, real_home=self._real_home)
        )
        category = str(manifest.get("category") or ("file_change" if reversible else "network_mutation"))
        category_label = (
            REVERSIBLE_CATEGORIES.get(category, "Dosya/yapılandırma değişikliği")
            if reversible
            else IRREVERSIBLE_CATEGORIES.get(category, "Harici işlem")
        )

        external_modified = False
        target_is_symlink = False
        backup_ok = True
        backup_corrupted = False
        warning_tr = ""
        can_rollback = False
        status = raw_status

        if not reversible:
            status = "irreversible"
            can_rollback = False
            warning_tr = mask_home_path(
                str(manifest.get("reason_tr") or DEFAULT_IRREVERSIBLE_REASONS_TR.get(category, "Geri alınamaz.")),
                real_home=self._real_home,
            )
        elif raw_status == "rolled_back":
            status = "rolled_back"
            can_rollback = False
        elif raw_status in ("prepared", "failed"):
            status = raw_status
            can_rollback = False
            warning_tr = "İşlem tamamlanmadığı için geri alma gerekmiyor."
        elif manifest.get("kind") == "elsewhere":
            status = "elsewhere"
            warning_tr = ("Yaver kapanınca yarıda kaldı; uygulanıp uygulanmadığını denetlet." if manifest.get("cut_off") and not raw_path
                          else "Yaver'e “bunu geri al” diyerek geri alınır.")
        elif manifest.get("kind") == "move":
            can_rollback = all(self._same(Path(p["to"]), p["mark"]) and not os.path.lexists(p["from"]) for p in manifest["pairs"])
            status = "committed" if can_rollback else "externally_modified"
            external_modified = not can_rollback
            if external_modified:
                warning_tr = "Taşınan öge sonradan değişmiş, yeniden taşınmış ya da eski yeri dolmuş."
        else:
            backup_ok, backup_corrupted, backup_err = self._verify_backup_blob(tdir, manifest)
            external_modified, target_is_symlink, ext_err = self._check_external_modification(manifest)
            if not backup_ok:
                status = "backup_missing"
                can_rollback = False
                warning_tr = backup_err
            elif external_modified:
                status = "externally_modified"
                can_rollback = False
                warning_tr = ext_err
            else:
                status = "committed"
                can_rollback = True
                if manifest.get("cut_off"):
                    warning_tr = "Yaver kapanınca yarıda kalan işlem; önceki hâli duruyor."
                if requires_approval:
                    warning_tr = (
                        "Kritik sistem veya yapılandırma yolu: geri yükleme açık kullanıcı onayı "
                        "(ve gerekirse Polkit yetkilendirmesi) gerektirir."
                    )

        title_tr = mask_home_path(
            str(manifest.get("title_tr") or manifest.get("reason") or category_label),
            real_home=self._real_home,
        )
        reason_tr = mask_home_path(
            str(manifest.get("reason_tr") or manifest.get("reason") or ""),
            real_home=self._real_home,
        )

        return {
            "tx_id": tx_id,
            "reversible": reversible,
            "status": status,
            "status_label_tr": STATUS_LABELS_TR.get(status, status),
            "can_rollback": can_rollback,
            "can_force_overwrite": bool(reversible and status == "externally_modified" and backup_ok and not target_is_symlink),
            "requires_explicit_approval": requires_approval,
            "external_modification_detected": external_modified,
            "backup_verified": backup_ok if reversible else False,
            "backup_corrupted": backup_corrupted,
            "existed_before": bool(manifest.get("existed_before", False)),
            "sha256_before": str(manifest.get("sha256_before") or ""),
            "sha256_after": str(manifest.get("sha256_after") or ""),
            "size_before": int(manifest.get("size_before") or 0),
            "size_after": int(manifest.get("size_after") or 0),
            "size_before_display": _format_bytes(int(manifest.get("size_before") or 0)),
            "size_after_display": _format_bytes(int(manifest.get("size_after") or 0)),
            "category": category,
            "category_label_tr": category_label,
            "title_tr": title_tr,
            "reason_tr": reason_tr,
            "warning_tr": warning_tr,
            "tool": str(manifest.get("tool") or "system"),
            "at_ns": int(manifest.get("at_ns") or 0),
            "undo": manifest.get("undo") if isinstance(manifest.get("undo"), dict) else {},
            "cut_off": bool(manifest.get("cut_off")),
            "has_path": bool(raw_path),
            "has_op": bool(manifest.get("op_id")),
            "has_covered": bool(manifest.get("covered_sha256")),
            "path_masked": path_masked or mask_home_path(str(manifest.get("target") or ""), real_home=self._real_home),
            "timestamp_utc": str(manifest.get("timestamp_utc") or ""),
            "committed_at_utc": str(manifest.get("committed_at_utc") or ""),
            "rolled_back_at_utc": str(manifest.get("rolled_back_at_utc") or ""),
        }

    def inspect_entry(self, tx_id: str) -> dict[str, Any]:
        """Inspect and live-verify a single rollback entry by `tx_id`."""
        tdir, manifest = self._read_manifest(tx_id)
        return self._evaluate_entry(tdir, manifest)

    def list_entries(
        self,
        *,
        limit: int = 100,
        include_irreversible: bool = True,
    ) -> list[dict[str, Any]]:
        """List rollback and audit entries newest-first, with live SHA-256 verification."""
        if not self.root.is_dir() or self.root.is_symlink():
            return []
        entries: list[dict[str, Any]] = []
        try:
            children = list(self.root.iterdir())
        except OSError:
            return []

        for child in children:
            if child.is_symlink() or not child.is_dir():
                continue
            mpath = child / "manifest.json"
            if mpath.is_symlink() or not mpath.is_file():
                continue
            try:
                fd = os.open(mpath, os.O_RDONLY | os.O_NOFOLLOW)
                with os.fdopen(fd, "rb") as fh:
                    data = json.loads(fh.read(256 * 1024).decode("utf-8"))
                if not isinstance(data, dict):
                    continue
            except (OSError, ValueError):
                continue
            item = self._evaluate_entry(child, data)
            if not include_irreversible and not item["reversible"]:
                continue
            entries.append(item)

        entries.sort(key=lambda e: (str(e.get("timestamp_utc") or ""), e["at_ns"], str(e.get("tx_id") or "")), reverse=True)
        return entries[: max(1, int(limit))]

    def rollback_entry(
        self,
        tx_id: str,
        *,
        approved: bool = False,
        allow_overwrite_external: bool = False,
    ) -> dict[str, Any]:
        """Safely restore a committed change with fail-closed external-edit, approval, and SHA-256 checks."""
        try:
            tdir, manifest = self._read_manifest(tx_id)
        except PolicyError as exc:
            return {
                "ok": False,
                "tx_id": str(tx_id or ""),
                "status": "not_found",
                "error_tr": str(exc),
            }

        reversible = bool(manifest.get("reversible", True))
        if not reversible:
            reason_tr = mask_home_path(
                str(manifest.get("reason_tr") or "Harici işlem geri alınamaz."),
                real_home=self._real_home,
            )
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": "irreversible",
                "reversible": False,
                "error_tr": f"Bu işlem geri alınamaz: {reason_tr}",
            }

        raw_status = str(manifest.get("status") or "")
        if raw_status == "rolled_back":
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": "rolled_back",
                "error_tr": "Bu kayıt zaten geri alınmış.",
            }
        if raw_status != "committed":
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": raw_status or "failed",
                "error_tr": "Tamamlanmamış işlem geri alınamaz.",
            }

        if manifest.get("kind") == "move":
            return self._move_back(tdir, manifest, force=allow_overwrite_external)
        if manifest.get("kind") == "elsewhere":
            return {"ok": False, "tx_id": tx_id, "status": "elsewhere",
                    "error_tr": "Bu değişikliği geri almak için Yaver'e “bunu geri al” de; kendi yedeğinden geri alır."}

        target_str = str(manifest.get("path") or "")
        target = Path(target_str)
        ok_iso, iso_err = user_config_mutation_allowed(
            target,
            real_home=self._real_home,
            force_isolated_check=self._enforce_isolation,
        )
        if not ok_iso:
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": "blocked_isolation",
                "error_tr": iso_err,
            }

        # 1. Backup integrity check (fail-closed if missing or SHA-256 corrupted)
        backup_ok, backup_corrupted, backup_err = self._verify_backup_blob(tdir, manifest)
        if not backup_ok:
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": "backup_missing",
                "backup_corrupted": backup_corrupted,
                "error_tr": backup_err,
            }

        # 2. External modification check (fail-closed: NEVER overwrite user edits silently)
        external_modified, target_is_symlink, ext_err = self._check_external_modification(manifest)
        if target_is_symlink:
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": "externally_modified",
                "external_modification_detected": True,
                "error_tr": ext_err,
            }
        if external_modified and not allow_overwrite_external:
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": "externally_modified",
                "external_modification_detected": True,
                "overwrite_confirmation_required": True,
                "error_tr": (
                    "Dosya sonradan kullanıcı veya başka bir program tarafından değiştirilmiş. "
                    "Sonradan yapılan değişiklikleri korumak için geri alma reddedildi; yalnızca "
                    "açıkça 'yine de üstüne yaz' onayıyla devam edilebilir."
                ),
            }

        # 3. Critical system/config explicit approval gate (Polkit / user consent boundary)
        requires_approval = bool(manifest.get("requires_explicit_approval")) or is_critical_system_path(
            target_str, real_home=self._real_home
        )
        if requires_approval and not approved:
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": "approval_required",
                "approval_required": True,
                "requires_explicit_approval": True,
                "external_modification_detected": external_modified,
                "error_tr": (
                    "Kritik sistem veya yapılandırma dosyası geri yüklemesi açık kullanıcı onayı "
                    "(ve gerekirse Polkit sistem yetkilendirmesi) gerektirir."
                ),
            }

        # 4. Execute atomic rollback + post-write SHA-256 verification via AtomicConfigTransaction
        try:
            restored_manifest = self._tx.rollback(tx_id)
        except PolicyError as exc:
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": "rollback_failed",
                "error_tr": str(exc),
            }
        except OSError as exc:
            return {
                "ok": False,
                "tx_id": tx_id,
                "status": "rollback_failed",
                "error_tr": f"Geri yükleme sırasında dosya hatası oluştu: {exc}",
            }

        # Re-verify restored file state and persist rich metadata
        existed_before = bool(manifest.get("existed_before"))
        expected_before = str(manifest.get("sha256_before") or "")
        if existed_before:
            exists_after, is_link_after, actual_sha, err_after = _read_regular_file_sha256(target)
            if not exists_after or is_link_after or err_after or actual_sha != expected_before:
                return {
                    "ok": False,
                    "tx_id": tx_id,
                    "status": "verification_failed",
                    "error_tr": "Geri yükleme sonrası SHA-256 doğrulaması uyuşmadı.",
                }

        for key in ("reversible", "category", "title_tr", "reason_tr", "requires_explicit_approval", "path_masked"):
            if key in manifest and key not in restored_manifest:
                restored_manifest[key] = manifest[key]
        restored_manifest["status"] = "rolled_back"
        restored_manifest["rolled_back_at_utc"] = _now_utc_iso()
        restored_manifest["overwrote_external_edit"] = bool(external_modified and allow_overwrite_external)
        self._write_manifest_atomic(tdir, restored_manifest)

        path_masked = mask_home_path(target_str, real_home=self._real_home)
        msg_tr = (
            f"Dosya SHA-256 doğrulamasıyla önceki durumuna geri yüklendi ({path_masked})."
            if existed_before
            else f"Sonradan oluşturulan dosya güvenle kaldırıldı ({path_masked})."
        )
        return {
            "ok": True,
            "tx_id": tx_id,
            "status": "rolled_back",
            "existed_before": existed_before,
            "verified_sha256": expected_before,
            "external_modification_detected": external_modified,
            "overwrote_external_edit": bool(external_modified and allow_overwrite_external),
            "path_masked": path_masked,
            "message_tr": msg_tr,
        }

    def prune_old_rollbacks(self, *, keep_latest: int = 30, only_completed: bool = True) -> dict[str, Any]:
        """Remove older rollback directories safely (never following symlinks)."""
        entries = self.list_entries(limit=1000, include_irreversible=True)
        keep_n = max(0, int(keep_latest))
        removed = 0
        freed_bytes = 0
        for idx, item in enumerate(entries):
            if idx < keep_n:
                continue
            if only_completed and item.get("status") not in ("rolled_back", "failed"):
                continue
            tx_id = str(item.get("tx_id") or "")
            try:
                tdir = self._safe_tx_dir(tx_id)
            except PolicyError:
                continue
            if not tdir.is_dir() or tdir.is_symlink():
                continue
            size = _dir_size_bytes(tdir)
            try:
                shutil.rmtree(tdir)
                removed += 1
                freed_bytes += size
            except OSError:
                continue
        return {
            "ok": True,
            "removed_count": removed,
            "freed_bytes": freed_bytes,
            "freed_display": _format_bytes(freed_bytes),
            "message_tr": (
                f"{removed} eski geri alma kaydı temizlendi ({_format_bytes(freed_bytes)} kazanıldı)."
                if removed
                else "Temizlenecek eski geri alma kaydı bulunamadı."
            ),
        }

    def storage_stats(self) -> dict[str, Any]:
        entries = self.list_entries(limit=500, include_irreversible=True)
        total_bytes = _dir_size_bytes(self.root)
        return {
            "total_entries": len(entries),
            "reversible_count": sum(1 for e in entries if e["reversible"]),
            "can_rollback_count": sum(1 for e in entries if e["can_rollback"]),
            "irreversible_count": sum(1 for e in entries if not e["reversible"]),
            "rolled_back_count": sum(1 for e in entries if e["status"] == "rolled_back"),
            "externally_modified_count": sum(1 for e in entries if e["status"] == "externally_modified"),
            "total_bytes": total_bytes,
            "size_display": _format_bytes(total_bytes),
            "path_masked": mask_home_path(self.root, real_home=self._real_home),
        }


def _dir_size_bytes(path: Path) -> int:
    """Compute directory size safely without following symlinks."""
    if not path.exists() or path.is_symlink():
        return 0
    if path.is_file():
        try:
            return int(path.lstat().st_size)
        except OSError:
            return 0
    total = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        root_p = Path(root)
        dirs[:] = [d for d in dirs if not (root_p / d).is_symlink()]
        for fname in files:
            fpath = root_p / fname
            try:
                st = fpath.lstat()
                if stat.S_ISREG(st.st_mode):
                    total += int(st.st_size)
            except OSError:
                continue
    return total
