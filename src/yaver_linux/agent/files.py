"""Safe, boundary-enforced, reversible file and directory operations integrated with CapabilityRegistry."""
from __future__ import annotations

from collections import deque
from contextlib import ExitStack, contextmanager
import ctypes
from datetime import datetime
import errno
import hashlib
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import unicodedata
import uuid
from typing import Any

from ..memory_store import credential
from ..security import PolicyError
from .contracts import CapabilitySpec, RiskLevel, TrustBoundary, UntrustedContent
from .registry import CapabilityRegistry
from .xdg_paths import resolve_location_phrase, resolve_xdg_dir
from ..time_format import TURKEY_TZ

MAX_TEXT_READ_BYTES = 128 * 1024
MAX_TEXT_WRITE_BYTES = 256 * 1024
MAX_WALK_ENTRIES = 6000
MAX_LIST_ENTRIES = 200
MAX_FIND_RESULTS = 40

SUPPORTED_TEXT_EXTENSIONS = frozenset({
    ".txt", ".md", ".markdown", ".bbcode", ".srt", ".vtt", ".ass", ".ssa", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".conf", ".csv", ".tsv", ".log", ".py", ".qml", ".js", ".ts", ".jsx", ".tsx",
    ".html", ".css", ".scss", ".xml", ".svg", ".sh", ".bash", ".zsh", ".fish",
    ".rst", ".tex", ".org", ".sql", ".nix", ".lua", ".rs", ".go", ".c", ".h",
    ".cpp", ".hpp", ".java", ".rb", ".php", ".diff", ".patch", ".env", ".properties",
    ".service", ".timer", ".socket", ".target", ".mount", ".path", ".unit", ".slice",
    ".rules", ".desktop", ".gitignore", ".editorconfig", ".dockerfile", ".bashrc",
    ".profile", "",
})

ORGANIZE_CATEGORIES: dict[str, str] = {
    ".pdf": "Belgeler", ".doc": "Belgeler", ".docx": "Belgeler", ".odt": "Belgeler",
    ".txt": "Belgeler", ".md": "Belgeler", ".csv": "Belgeler", ".xlsx": "Belgeler",
    ".png": "Görseller", ".jpg": "Görseller", ".jpeg": "Görseller", ".webp": "Görseller",
    ".gif": "Görseller", ".svg": "Görseller",
    ".mp4": "Videolar", ".mkv": "Videolar", ".webm": "Videolar", ".avi": "Videolar",
    ".mp3": "Sesler", ".wav": "Sesler", ".flac": "Sesler", ".ogg": "Sesler",
    ".zip": "Arşivler", ".tar": "Arşivler", ".gz": "Arşivler", ".xz": "Arşivler",
    ".zst": "Arşivler", ".7z": "Arşivler", ".rar": "Arşivler",
    ".py": "Kod", ".js": "Kod", ".ts": "Kod", ".json": "Kod", ".yaml": "Kod", ".yml": "Kod",
    ".html": "Kod", ".css": "Kod", ".qml": "Kod",
}

KNOWN_TURKISH_DIRS = {
    "masaüstü": ("Desktop", "Masaüstü"),
    "masaustu": ("Desktop", "Masaüstü"),
    "desktop": ("Desktop", "Masaüstü"),
    "indirilenler": ("Downloads", "İndirilenler"),
    "downloads": ("Downloads", "İndirilenler"),
    "belgeler": ("Documents", "Belgeler"),
    "belgelerim": ("Documents", "Belgeler"),
    "documents": ("Documents", "Belgeler"),
    "resimler": ("Pictures", "Resimler"),
    "pictures": ("Pictures", "Resimler"),
    "videolar": ("Videos", "Videolar"),
    "videos": ("Videos", "Videolar"),
    "müzik": ("Music", "Müzik"),
    "muzik": ("Music", "Müzik"),
    "music": ("Music", "Müzik"),
    "ev": ("",),
    "ev dizini": ("",),
    "home": ("",),
}


def format_bytes_tr(size_bytes: int) -> str:
    size = max(0, int(size_bytes))
    if size >= 1024 ** 3:
        return f"{size / (1024 ** 3):.2f} GiB"
    if size >= 1024 ** 2:
        return f"{size / (1024 ** 2):.2f} MiB"
    if size >= 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size} B"


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        while True:
            chunk = fp.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


_DIGEST_KIND = {32: "MD5", 40: "SHA-1", 96: "SHA-384", 128: "SHA-512"}


def given_sha256(text: str, name: str) -> tuple[str, str]:
    """(the SHA-256 in what the owner gave, why there is none to compare with). A whole SHA256SUMS list is searched for this file's line."""
    found: dict[str, str] = {}
    for line in str(text or "").splitlines():
        for m in re.finditer(r"(?<![0-9A-Za-z])[0-9A-Fa-f]{64}(?![0-9A-Za-z])", line):
            found[m.group(0).lower()] = line
    if len(found) == 1:
        digest, line = next(iter(found.items()))
        other = re.fullmatch(r"\s*[0-9A-Fa-f]{64}\s+[* ]?(\S.*?)\s*", line)
        if other and other.group(1).rsplit("/", 1)[-1] != name:
            return "", f"Verilen özet başka bir dosyanın: {other.group(1)[:120]}"
        return digest, ""
    if found:
        mine = [d for d, line in found.items() if name in re.split(r"[\s*()/]+", line)]
        return (mine[0], "") if len(mine) == 1 else ("", "Listede birden çok özet var; bu dosyanın adıyla eşleşen tek satır bulunamadı.")
    joined = re.sub(r"(?i)^\s*sha-?256\s*[:=]?|[\s:-]", "", str(text or ""))  # "AB CD …" or "ab:cd:…"
    if re.fullmatch(r"[0-9A-Fa-f]{64}", joined):
        return joined.lower(), ""
    kind = _DIGEST_KIND.get(len(joined)) if re.fullmatch(r"[0-9A-Fa-f]+", joined) else None
    return "", f"Verilen değer {kind} özeti; SHA-256 ile karşılaştırılamaz." if kind else "Verilen değer geçerli bir SHA-256 özeti değil (64 onaltılık karakter olmalı)."


MAX_BACKUP_BYTES = 2 * 1024 ** 3
# Recordings, conversions, edits and documents can carry the owner's own data, so they are not listed.
GENERATED_FROM_REQUEST = frozenset({"media.generate_image", "video.render_motion_graphic"})


MAX_FIND_ENTRIES = 400_000
FIND_SECONDS = 4.0
_BULKY_DIRS = frozenset({"node_modules", "__pycache__", "site-packages", "steamapps", "target", "build", "dist", "vendor"})


def _find_key(name: str) -> str:
    """'Güneş Rozeti', 'gunes-rozeti' and 'gunes_rozeti' are the same name to the person who is looking for it."""
    plain = unicodedata.normalize("NFKD", name.replace("I", "ı").casefold().replace("ı", "i"))
    return re.sub(r"[\s_\-.]+", " ", "".join(c for c in plain if not unicodedata.combining(c))).strip()


def _name_rank(name: str, needle: str, words: list[str]) -> int:
    """0: the name holds what was typed, 1: all of its words in any order, -1: neither."""
    if needle in name.casefold():
        return 0
    return 1 if words and all(w in _find_key(name) for w in words) else -1


def _find_names(base: str, needle: str, words: list[str], limit: int, cancelled) -> dict[str, Any]:
    """Level by level, bulky program folders last: a file the user can name is rarely deep inside one of them."""
    from .. import _native
    native = _native.find_names(base, needle, words, limit=limit, max_entries=MAX_FIND_ENTRIES, seconds=FIND_SECONDS,
                                bulky=_BULKY_DIRS, rank=lambda name: _name_rank(name, needle, words), cancelled=cancelled)
    if native is not None:
        return native
    found: list[tuple[int, str, bool]] = []
    scanned, complete = 0, True
    until = time.monotonic() + FIND_SECONDS
    near, bulky = deque([base]), deque()
    while near or bulky:
        if cancelled():
            return {"scanned": scanned, "complete": complete, "cancelled": True, "found": []}
        if scanned > MAX_FIND_ENTRIES or time.monotonic() > until:
            complete = False
            break
        if sum(1 for rank, _, _ in found if rank == 0) >= limit:
            break
        try:
            with os.scandir(near.popleft() if near else bulky.popleft()) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            scanned += 1
            try:
                if entry.is_symlink():
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                (bulky if name in _BULKY_DIRS else near).append(entry.path)
            if (rank := _name_rank(name, needle, words)) >= 0:
                found.append((rank, entry.path, is_dir))
    best = [[path, is_dir] for _, path, is_dir in sorted(found, key=lambda m: m[0])[:limit]]
    return {"scanned": scanned, "complete": complete, "cancelled": False, "found": best}


def _rename_new(source: Path, target: Path) -> bool:
    """rename(2) that fails with FileExistsError instead of writing over; False where the file system does not know it."""
    done = ctypes.CDLL(None, use_errno=True).renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1)  # AT_FDCWD, RENAME_NOREPLACE
    if done == 0:
        return True
    code = ctypes.get_errno()
    if code in (errno.EINVAL, errno.ENOSYS, errno.ENOTSUP):
        return False
    raise OSError(code, os.strerror(code), str(target))


class FileOperationService:
    """Reusable, sandbox-boundary-aware file service.

    By default boundaries are restricted to visible (non-dot) paths inside `base_root`
    (defaults to user's home directory, or an isolated temporary workspace root in tests).
    """

    threat_feeds: Any = None  # Guardian's signature feeds, set by the agent service

    def __init__(
        self,
        base_root: Path | None = None,
        *,
        allow_gio_trash: bool = True,
        state_dir: Path | None = None,
        jarvis_workspace: Path | None = None,
    ) -> None:
        self._base_root = Path(base_root).resolve() if base_root is not None else None
        self.allow_gio_trash = allow_gio_trash
        self._created_text = {}
        self._created_text_lock = threading.Lock()
        # One writer per target: read, atomic replace and provenance record form one critical section,
        # so parallel tool calls on the same file can neither lose updates nor desynchronize the ledger.
        self._target_locks: dict[str, threading.Lock] = {}
        self._target_locks_guard = threading.Lock()
        self._state_dir = Path(state_dir).resolve() if state_dir is not None else None
        self._yaver_workspace = Path(jarvis_workspace).resolve() if jarvis_workspace is not None else None
        self._artifact_ledger_path = (
            self._state_dir / "created_artifacts.json" if self._state_dir is not None else None
        )
        self._backup_dir = (
            self._state_dir / "file-backups" if self._state_dir is not None else None
        )
        self._ephemeral_backup_dir: Path | None = None
        self._artifact_lock = threading.Lock()
        self._created_artifacts: dict[str, dict[str, Any]] = {}
        self._load_artifact_ledger()

    def _load_artifact_ledger(self) -> None:
        path = self._artifact_ledger_path
        if path is None or not path.exists() or path.is_symlink():
            return
        try:
            st = path.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_size > 512 * 1024:
                return
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("artifacts"), dict):
                loaded: dict[str, dict[str, Any]] = {}
                for k, v in list(raw["artifacts"].items())[-512:]:
                    if isinstance(k, str) and isinstance(v, dict) and "dev" in v and "ino" in v:
                        loaded[k] = dict(v)
                with self._artifact_lock:
                    self._created_artifacts = loaded
        except Exception:
            return

    def _save_artifact_ledger_locked(self) -> None:
        path = self._artifact_ledger_path
        if path is None:
            return
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if path.is_symlink():
                return
            payload = json.dumps(
                {"version": 1, "artifacts": self._created_artifacts},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".artifacts-", delete=False) as tf:
                tmp = Path(tf.name)
                tf.write(payload)
                tf.flush()
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except Exception:
            pass

    def record_jarvis_artifact(
        self,
        path: str | Path,
        *,
        capability: str = "",
        conversation_id: str = "",
        digest: str = "",
        root_override: Path | None = None,
    ) -> bool:
        """Record a file or directory created by Yaver in the host-trusted provenance ledger."""
        try:
            boundary = (root_override or self.root).resolve()
            p = Path(path).expanduser()
            if not p.is_absolute():
                p = boundary / p
            target = p.resolve(strict=True)
            st = target.lstat()
        except (OSError, ValueError, RuntimeError):
            return False
        if target.is_symlink():
            return False
        if stat.S_ISREG(st.st_mode):
            if st.st_nlink != 1:
                return False
            kind = "file"
            file_digest = str(digest or "").strip()
            if not file_digest and st.st_size <= 256 * 1024 * 1024:
                try:
                    file_digest = _file_sha256(target)
                except OSError:
                    return False
        elif stat.S_ISDIR(st.st_mode):
            kind = "dir"
            file_digest = ""
        else:
            return False
        entry = {
            "kind": kind,
            "dev": int(st.st_dev),
            "ino": int(st.st_ino),
            "size": int(st.st_size),
            "mtime_ns": int(st.st_mtime_ns),
            "sha256": file_digest,
            "capability": str(capability or ""),
            "conversation_id": str(conversation_id or ""),
            "updated_at": round(time.time(), 3),
        }
        key = str(target)
        with self._artifact_lock:
            if key in self._created_artifacts:
                self._created_artifacts.pop(key, None)
            self._created_artifacts[key] = entry
            while len(self._created_artifacts) > 512:
                self._created_artifacts.pop(next(iter(self._created_artifacts)))
            self._save_artifact_ledger_locked()
        return True

    def forget_jarvis_artifact(self, path: str | Path) -> None:
        try:
            key = str(Path(path).expanduser().resolve(strict=False))
        except Exception:
            key = str(path)
        with self._artifact_lock:
            if key in self._created_artifacts:
                self._created_artifacts.pop(key, None)
                self._save_artifact_ledger_locked()

    def is_jarvis_owned_artifact(
        self,
        path: str | Path,
        *,
        root_override: Path | None = None,
        require_unmodified: bool = True,
    ) -> bool:
        """Verify in host code whether `path` is an authentic Yaver-created artifact.

        Checks canonical path, non-symlink, single hard link, matching (st_dev, st_ino),
        and (when `require_unmodified=True`) exact SHA-256 match so external user edits
        are NEVER silently overwritten.
        """
        if not path:
            return False
        try:
            from .. import _native
            from ..safety_constitution import _CREDENTIAL_PATH_RE
            raw_s = str(path)
            if _native.is_available() and _native.is_credential_path(raw_s):
                return False
            if _CREDENTIAL_PATH_RE.search(raw_s):
                return False
            boundary = (root_override or self.root).resolve()
            cand = Path(raw_s).expanduser()
            if not cand.is_absolute():
                c_primary = boundary / cand
                if not c_primary.exists() and self._yaver_workspace is not None:
                    c_alt = self._yaver_workspace / cand
                    if c_alt.exists():
                        cand = c_alt
                    else:
                        cand = c_primary
                else:
                    cand = c_primary
            if cand.is_symlink():
                return False
            target = cand.resolve(strict=True)
            if _CREDENTIAL_PATH_RE.search(str(target)):
                return False
            st = target.lstat()
        except (OSError, ValueError, RuntimeError):
            return False
        with self._artifact_lock:
            entry = self._created_artifacts.get(str(target))
        if not entry:
            return False
        if entry.get("kind") == "dir":
            return (
                stat.S_ISDIR(st.st_mode)
                and int(st.st_dev) == int(entry.get("dev", -1))
                and int(st.st_ino) == int(entry.get("ino", -1))
            )
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return False
        if int(st.st_dev) != int(entry.get("dev", -1)) or int(st.st_ino) != int(entry.get("ino", -1)):
            return False
        if not require_unmodified:
            return True
        expected_sha = str(entry.get("sha256") or "")
        if not expected_sha:
            return (
                int(st.st_size) == int(entry.get("size", -1))
                and int(st.st_mtime_ns) == int(entry.get("mtime_ns", -1))
            )
        try:
            return _file_sha256(target) == expected_sha
        except OSError:
            return False

    def is_generated_for_task(self, path: str | Path, conversation_id: str = "", *, root_override: Path | None = None) -> bool:
        """Yaver made this file from the request alone in this conversation; nothing of the owner's went into it."""
        if not self.is_jarvis_owned_artifact(path, root_override=root_override):
            return False
        boundary = (root_override or self.root).resolve()
        cand = Path(str(path)).expanduser()
        with self._artifact_lock:
            for base in (boundary, self._yaver_workspace):
                entry = self._created_artifacts.get(str((cand if cand.is_absolute() else base / cand).resolve())) if base else None
                if entry:
                    return entry.get("capability") in GENERATED_FROM_REQUEST and entry.get("conversation_id") == str(conversation_id or "")
        return False

    def is_inside_jarvis_created_dir(
        self,
        path: str | Path,
        *,
        root_override: Path | None = None,
    ) -> bool:
        """Return True iff an ancestor directory of `path` is a verified Yaver-created directory."""
        if not path:
            return False
        try:
            boundary = (root_override or self.root).resolve()
            cand = Path(str(path)).expanduser()
            if not cand.is_absolute():
                cand = boundary / cand
            resolved = cand.resolve(strict=False)
        except (OSError, ValueError, RuntimeError):
            return False
        with self._artifact_lock:
            dir_keys = {k for k, v in self._created_artifacts.items() if v.get("kind") == "dir"}
        if not dir_keys:
            return False
        for parent in resolved.parents:
            ps = str(parent)
            if ps in dir_keys and self.is_jarvis_owned_artifact(parent, root_override=boundary):
                return True
        return False

    def backup_existing_user_file(self, target: Path) -> str:
        """Verified owner-only copy of a file that is about to change; `restore_trashed` can bring it back.

        Returns the copy's path, or "" when there is nothing to keep. A file that cannot be copied is never changed.
        """
        try:
            if not target.exists():
                return ""
            st = target.lstat()
            if not stat.S_ISREG(st.st_mode):
                raise PolicyError(f"{target.name} normal bir dosya değil; yedeklenemediği için değiştirilmedi.")
            if st.st_size > 64 * 1024 * 1024 and self.is_jarvis_owned_artifact(target, require_unmodified=True):
                return ""  # Yaver can produce its own large output again
            bdir = self._backup_dir
            if bdir is None:
                if self._ephemeral_backup_dir is None:
                    self._ephemeral_backup_dir = Path(tempfile.mkdtemp(prefix="jarvis-file-backups-"))
                    os.chmod(self._ephemeral_backup_dir, 0o700)
                bdir = self._ephemeral_backup_dir
            bdir.mkdir(mode=0o700, parents=True, exist_ok=True)
            if st.st_size > MAX_BACKUP_BYTES or shutil.disk_usage(bdir).free < st.st_size + 1024 ** 3:
                raise PolicyError(f"{target.name} yedeklenemeyecek kadar büyük; değiştirilmedi. Yeni bir adla kaydet "
                                  "veya önce eskisini çöpe taşı.")
            src_hash = _file_sha256(target)
            ts = datetime.now(TURKEY_TZ).strftime("%Y%m%d-%H%M%S")
            safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in target.name)[:80] or "file"
            backup_path = bdir / f"{ts}-{src_hash[:10]}-{uuid.uuid4().hex[:6]}-{safe_name}"
            shutil.copy2(target, backup_path)
            os.chmod(backup_path, 0o600)
            if _file_sha256(backup_path) != src_hash:
                backup_path.unlink(missing_ok=True)
                raise PolicyError(f"Mevcut dosya yedeği doğrulanamadı ({target.name}); veri kaybını önlemek için yazma durduruldu.")
            origins = bdir / "origins"
            origins.mkdir(mode=0o700, exist_ok=True)
            (origins / backup_path.name).write_text(str(target), encoding="utf-8")
            self._prune_backups(bdir, keep=backup_path)
            return str(backup_path)
        except OSError as exc:
            raise PolicyError(f"Mevcut dosya yedeklenemedi ({target.name}): {exc}") from None

    @staticmethod
    def _prune_backups(bdir: Path, *, keep: Path) -> None:
        try:
            newest = sorted((p for p in bdir.iterdir() if p.is_file()), key=lambda p: p.name, reverse=True)
            total = 0
            for i, p in enumerate(newest):
                total += p.stat().st_size
                if p != keep and (i >= 200 or total > 2 * MAX_BACKUP_BYTES):
                    p.unlink(missing_ok=True)
                    (bdir / "origins" / p.name).unlink(missing_ok=True)
        except OSError:
            pass

    def _restore_previous_version(self, target: Path) -> None:
        """Put back the version saved before the last change; the current one is saved first, so this can be undone too."""
        bdir = self._backup_dir or self._ephemeral_backup_dir
        current = _file_sha256(target)
        copy: Path | None = None
        if self._state_dir is not None:
            rdir = self._state_dir.parent / "rollbacks"
            if rdir.is_dir() and not rdir.is_symlink():
                from ..rollback_manager import RollbackManager
                mgr = RollbackManager(self._state_dir.parent)
                for entry in mgr.list_entries(limit=50, include_irreversible=False):
                    try:
                        tdir, manifest = mgr._read_manifest(entry["tx_id"])
                    except PolicyError:
                        continue
                    if str(manifest.get("path") or "") != str(target) or not manifest.get("existed_before"):
                        continue
                    if entry["status"] == "externally_modified":
                        raise PolicyError("Dosya Yaver'in değişikliğinden sonra dışarıda düzenlenmiş; veri kaybını önlemek için geri alınmadı.")
                    if entry["status"] == "committed":
                        orig = tdir / "original.bin"
                        if orig.is_file() and not orig.is_symlink() and _file_sha256(orig) != current:
                            copy = orig
                            break
        if copy is None:
            for origin in sorted((bdir / "origins").iterdir(), key=lambda p: p.name, reverse=True) if bdir and (bdir / "origins").is_dir() else ():
                cand = bdir / origin.name
                if cand.is_file() and origin.read_text(encoding="utf-8") == str(target) and _file_sha256(cand) != current:
                    copy = cand
                    break
        if copy is None:
            raise PolicyError("Dosya yerinde duruyor; çöpte ögesi veya Yaver'in sakladığı önceki bir sürümü yok.")
        wanted, mode = _file_sha256(copy), stat.S_IMODE(target.lstat().st_mode)
        with self._pinned(target) as pinned:
            staged = pinned.with_name(f".jarvis-restore-{uuid.uuid4().hex[:8]}.tmp")
            try:
                shutil.copy2(copy, staged)
                os.chmod(staged, mode)
                self.backup_existing_user_file(target)
                os.replace(staged, pinned)
            finally:
                staged.unlink(missing_ok=True)
        if _file_sha256(target) != wanted:
            raise PolicyError("Önceki sürümün geri geldiği doğrulanamadı.")

    @property
    def root(self) -> Path:
        return self._base_root if self._base_root is not None else Path.home().resolve()

    def set_workspace_root(self, workspace: Path | None) -> None:
        self._base_root = Path(workspace).resolve() if workspace is not None else None

    def resolve_named_location(self, label: str, *, root: Path | None = None) -> Path | None:
        base = (root or self.root).resolve()
        raw = label.strip().strip("\"'")
        if not raw:
            return None
        # If the user/model named an exact existing entry under `base` (e.g. `~/Projects` when `~/Projeler`
        # also exists), preserve the literal existing directory instead of redirecting to a synonym!
        if "/" not in raw and not raw.startswith("~") and (base / raw).exists():
            return None
        # Support direct location ('masaüstü', 'belgelerime', 'indirilenler')
        key, resolved = resolve_location_phrase(raw, base_root=base)
        if resolved is not None:
            return resolved
        # Support prefixed subpath like 'Masaüstü/Deneme', 'Desktop/Deneme', '~/Desktop/Deneme', or '<HOME>/Desktop/Deneme'
        rel_candidate = raw
        home_resolved = Path.home().resolve()
        if rel_candidate.startswith("~/"):
            rel_candidate = rel_candidate[2:]
        elif base == home_resolved and rel_candidate.startswith(str(home_resolved) + "/"):
            rel_candidate = rel_candidate[len(str(home_resolved)) + 1:]
        elif rel_candidate.startswith(str(base) + "/"):
            rel_candidate = rel_candidate[len(str(base)) + 1:]
        if "/" in rel_candidate and not rel_candidate.startswith("/"):
            head, tail = rel_candidate.split("/", 1)
            k_head, head_path = resolve_location_phrase(head, base_root=base)
            if head_path is not None and tail and ".." not in Path(tail).parts:
                # Route English 'Desktop/...' (and ~/Desktop/..., <HOME>/Desktop/...) to real XDG DESKTOP (e.g. Masaüstü)!
                if k_head == "DESKTOP" and head.casefold() == "desktop" and base == home_resolved:
                    return (head_path / tail)
                if not (base / head).exists():
                    return (head_path / tail)
        return None

    @staticmethod
    def _allowed_folders_hint(boundary: Path) -> str:
        """Name the folders that may be used, so a wrongly guessed location does not end the task."""
        if boundary == Path.home().resolve():
            return ""
        try:
            names = sorted(e.name for e in os.scandir(boundary) if not e.name.startswith(".") and e.is_dir(follow_symlinks=False))
        except OSError:
            return ""
        if not names:
            return ""
        more = f" ve {len(names) - 20} klasör daha" if len(names) > 20 else ""
        return (f" Çalışma alanındaki klasörler: {', '.join(names[:20])}{more}. "
                "Kullanıcının andığı klasör bunlardan biriyse göreli adıyla yeniden dene.")

    def resolve_safe_path(
        self,
        raw_path: str,
        *,
        must_exist: bool = False,
        must_not_exist: bool = False,
        allow_dir: bool = True,
        allow_file: bool = True,
        root_override: Path | None = None,
    ) -> Path:
        """Resolve and strictly validate a path against boundary, traversal, symlink, and hidden-dir rules."""
        if not isinstance(raw_path, str) or not raw_path.strip() or len(raw_path) > 500:
            raise PolicyError("Geçersiz veya çok uzun dosya yolu.")
        if any(ord(c) < 32 for c in raw_path) or "\x00" in raw_path:
            raise PolicyError("Dosya yolunda geçersiz kontrol karakteri var.")
        if credential(raw_path):
            raise PolicyError("Dosya yolu hassas kimlik bilgisi kalıbı içeriyor; işlem reddedildi.")

        boundary = (root_override or self.root).resolve()
        cleaned = raw_path.strip().strip("\"'")
        # Map provider sandbox virtual `/workspace` alias cleanly to Yaver's verified workspace directory
        # (preserving all traversal, dot-file, and symlink checks inside `_yaver_workspace`).
        if self._yaver_workspace is not None and (cleaned == "/workspace" or cleaned.startswith("/workspace/")):
            rel_ws = cleaned[len("/workspace"):].lstrip("/")
            if ".." in Path(rel_ws).parts:
                raise PolicyError("Üst dizin geçişi ('..') güvenlik nedeniyle reddedildi.")
            cleaned = str(self._yaver_workspace / rel_ws) if rel_ws else str(self._yaver_workspace)

        named = self.resolve_named_location(cleaned, root=boundary)
        if named is not None:
            candidate = named
        else:
            p = Path(cleaned).expanduser()
            if ".." in p.parts:
                raise PolicyError("Üst dizin geçişi ('..') güvenlik nedeniyle reddedildi.")
            if p.is_absolute():
                candidate = p
            else:
                candidate = boundary / p
                if self._yaver_workspace is not None and p.parts:
                    own = self._yaver_workspace / p
                    if boundary == Path.home().resolve():
                        # No folder chosen: a bare name belongs to Yaver's own workspace, not loose in the home
                        # folder. A path into a folder that exists at home still means that folder.
                        at_home = candidate.exists() or (len(p.parts) > 1 and (boundary / p.parts[0]).is_dir())
                        if own.exists():
                            candidate = own
                        elif not at_home and not must_exist:
                            self._yaver_workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
                            candidate = own
                    elif must_exist and not candidate.exists() and own.exists():
                        candidate = own

        # Allow Yaver's own internal workspace (e.g. .runtime/workspace or --profile /tmp/.../workspace)
        # when explicitly targeted, while preserving all dot-segment and symlink guards inside it.
        if self._yaver_workspace is not None:
            try:
                candidate.relative_to(self._yaver_workspace)
                boundary = self._yaver_workspace
            except ValueError:
                try:
                    rp = candidate.parent.resolve(strict=False)
                    (rp / candidate.name).relative_to(self._yaver_workspace)
                    candidate = rp / candidate.name
                    boundary = self._yaver_workspace
                except ValueError:
                    pass

        # Reject symlink on target itself or any intermediate path component inside boundary
        try:
            rel_unres = candidate.relative_to(boundary)
        except ValueError:
            # Try resolving boundary prefix if e.g. /tmp vs /var/tmp alias
            try:
                resolved_parent = candidate.parent.resolve(strict=False)
                rel_unres = (resolved_parent / candidate.name).relative_to(boundary)
                candidate = resolved_parent / candidate.name
            except ValueError:
                raise PolicyError(
                    f"Hedef yol izin verilen çalışma alanının ({boundary}) dışında; erişim reddedildi."
                    + self._allowed_folders_hint(boundary)
                ) from None

        if any(part.startswith(".") for part in rel_unres.parts):
            raise PolicyError("Gizli dosya veya sistem/kimlik dizinlerine ('.*') erişim kapalı.")

        from .. import _native
        if _native.is_available():
            guard_res = _native.check_path_boundary(candidate, boundary)
            if guard_res is not None and not guard_res.get("ok"):
                reason = guard_res.get("reason")
                if reason == "traversal":
                    raise PolicyError("Üst dizin geçişi ('..') güvenlik nedeniyle reddedildi.")
                if reason == "hidden_segment":
                    raise PolicyError("Gizli dosya veya sistem/kimlik dizinlerine ('.*') erişim kapalı.")
                if reason == "symlink_escape":
                    raise PolicyError("Sembolik bağlantı (symlink) hedefleri güvenlik nedeniyle reddedildi.")

        # Walk components to catch symlinks escaping or pointing elsewhere
        walk_cur = boundary
        for part in rel_unres.parts:
            walk_cur = walk_cur / part
            if walk_cur.is_symlink():
                raise PolicyError("Sembolik bağlantı (symlink) hedefleri güvenlik nedeniyle reddedildi.")

        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(boundary)
        except ValueError:
            raise PolicyError("Çözümlenen yol izin verilen çalışma alanının dışına çıkıyor; reddedildi.") from None

        if must_exist and not resolved.exists():
            raise PolicyError(f"Hedef bulunamadı: {self.display_path(resolved, boundary)}")
        if must_not_exist and (resolved.exists() or candidate.is_symlink()):
            raise PolicyError(
                f"Hedef zaten mevcut: {self.display_path(resolved, boundary)}. "
                "Dosyaların üzerine sessizce yazılmaz: kullanıcı bunun değişmesini istediyse `overwrite=true` ver "
                "(önceki sürüm yedeklenir), istemediyse başka ad kullan."
            )
        if resolved.exists():
            st = resolved.lstat()
            if stat.S_ISLNK(st.st_mode):
                raise PolicyError("Sembolik bağlantılar işlenmez.")
            if stat.S_ISDIR(st.st_mode) and not allow_dir:
                raise PolicyError("Bu işlem için klasör değil dosya gerekli.")
            if stat.S_ISREG(st.st_mode) and not allow_file:
                raise PolicyError("Bu işlem için dosya değil klasör gerekli.")
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                raise PolicyError("Yalnız normal dosya ve klasörler desteklenir.")
        return resolved

    def display_path(self, path: Path, boundary: Path | None = None) -> str:
        base = (boundary or self.root).resolve()
        try:
            rel = path.resolve().relative_to(base)
            prefix = "~" if base == Path.home().resolve() else str(base)
            return prefix if not rel.parts else f"{prefix}/{rel}"
        except ValueError:
            return str(path)

    def _effective_root(self, context: dict[str, Any] | None) -> Path | None:
        if context and context.get("workspace_root"):
            return Path(str(context["workspace_root"])).resolve()
        return None

    # ---- Operations ----

    def find_files(
        self,
        query: str,
        *,
        directory: str = "",
        max_results: int = MAX_FIND_RESULTS,
        root_override: Path | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        needle = query.strip().casefold()
        if not needle or ".." in needle:
            raise PolicyError("Arama terimi boş veya geçersiz.")
        base = self.resolve_safe_path(
            directory, must_exist=True, allow_file=False, root_override=root_override
        ) if directory else (root_override or self.root).resolve()
        boundary = (root_override or self.root).resolve()
        limit_results = max(1, min(MAX_FIND_RESULTS, int(max_results)))
        res = _find_names(str(base), needle, _find_key(needle).split(), limit_results,
                          lambda: bool(cancel_event and cancel_event.is_set()))
        if res["cancelled"]:
            return {"ok": False, "error": "Dosya araması iptal edildi."}
        scanned, complete = res["scanned"], res["complete"]
        matches: list[dict[str, Any]] = []
        for found_path, is_dir in res["found"]:
            try:
                size = 0 if is_dir else os.stat(found_path, follow_symlinks=False).st_size
            except OSError:
                continue
            full = Path(found_path)
            matches.append({"name": full.name, "path": found_path, "display": self.display_path(full, boundary),
                            "kind": "klasör" if is_dir else "dosya", "size": size})

        if not matches:
            return {
                "ok": True,
                "verified": True,
                "matches": [],
                "scanned": scanned,
                "complete": complete,
                "summary": f"'{query}' ile eşleşen görünür dosya veya klasör bulunamadı ({scanned} öge tarandı)."
                + ("" if complete else " Arama süre sınırında kesildi, tüm klasörler taranmadı: yok deme, olası bir alt klasörü directory ile ver."),
            }
        lines = [
            f"• {m['display']} ({m['kind']}" + (f", {format_bytes_tr(m['size'])}" if m["kind"] == "dosya" else "") + ")"
            for m in matches[:15]
        ]
        summary = f"'{query}' için {len(matches)} eşleşme bulundu ({scanned} öge tarandı):\n" + "\n".join(lines)
        if not complete:
            summary += "\nArama süre sınırında kesildi; başka eşleşmeler de olabilir."
        return {
            "ok": True,
            "verified": True,
            "matches": matches,
            "scanned": scanned,
            "complete": complete,
            "target_path": matches[0]["path"],
            "summary": summary,
        }

    @staticmethod
    def _photo_taken(path: Path) -> dict[str, str]:
        """Date a photo was taken, from its own EXIF data; the file date is never offered in its place."""
        if path.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".heic", ".heif"):
            return {}
        try:
            from PIL import Image
            with Image.open(path) as image:
                exif = image.getexif()
                raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)
            return {"taken": datetime.strptime(str(raw).strip("\x00 ")[:19], "%Y:%m:%d %H:%M:%S").strftime("%d.%m.%Y %H:%M")}
        except Exception:  # missing library, unknown format, damaged file or no date
            return {"taken": "bilinmiyor"}

    def list_directory(
        self,
        directory: str = "",
        *,
        recursive: bool = False,
        max_depth: int = 3,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        target = (
            self.resolve_safe_path(directory, must_exist=True, allow_file=False, root_override=boundary)
            if directory
            else boundary
        )
        entries: list[dict[str, Any]] = []
        if recursive:
            depth_cap = max(1, min(4, int(max_depth)))
            base_depth = len(target.parts)
            for dirpath, dirs, files in os.walk(target, followlinks=False):
                cur_p = Path(dirpath)
                rel_depth = len(cur_p.parts) - base_depth
                dirs[:] = sorted(d for d in dirs if not d.startswith(".")) if rel_depth < depth_cap else []
                for name in sorted(dirs) + sorted(files):
                    if name.startswith("."):
                        continue
                    full = cur_p / name
                    if full.is_symlink():
                        continue
                    try:
                        st = full.stat()
                        kind = "klasör" if stat.S_ISDIR(st.st_mode) else "dosya"
                        rel_name = str(full.relative_to(target))
                        entries.append({
                            "name": rel_name,
                            "path": str(full),
                            "kind": kind,
                            "size": st.st_size if kind == "dosya" else 0,
                            "modified": datetime.fromtimestamp(st.st_mtime, TURKEY_TZ).strftime("%d.%m.%Y %H:%M"),
                            **self._photo_taken(full),
                        })
                        if len(entries) >= 80:
                            break
                    except OSError:
                        continue
                if len(entries) >= 80:
                    break
        else:
            for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))[:MAX_LIST_ENTRIES]:
                if entry.name.startswith(".") or entry.is_symlink():
                    continue
                try:
                    st = entry.stat()
                    kind = "klasör" if stat.S_ISDIR(st.st_mode) else "dosya"
                    entries.append({
                        "name": entry.name,
                        "path": str(entry),
                        "kind": kind,
                        "size": st.st_size if kind == "dosya" else 0,
                        "modified": datetime.fromtimestamp(st.st_mtime, TURKEY_TZ).strftime("%d.%m.%Y %H:%M"),
                        **self._photo_taken(entry),
                    })
                except OSError:
                    continue
        disp = self.display_path(target, boundary)
        if not entries:
            return {"ok": True, "verified": True, "path": str(target), "entries": [], "summary": f"{disp} klasörü boş."}
        show_cap = 50 if recursive else 25
        lines = [
            f"• {e['name']}/" if e["kind"] == "klasör" else f"• {e['name']} ({format_bytes_tr(e['size'])})"
            for e in entries[:show_cap]
        ]
        extra = f"\n… ve {len(entries) - show_cap} öge daha." if len(entries) > show_cap else ""
        return {
            "ok": True,
            "verified": True,
            "path": str(target),
            "recursive": bool(recursive),
            "entries": entries,
            "summary": f"{disp} içeriği ({len(entries)} öge):\n" + "\n".join(lines) + extra,
        }

    def is_created_in_conversation(
        self,
        path: str,
        conversation_id: str,
        *,
        root_override: Path | None = None,
    ) -> bool:
        """Return True iff `path` was created by Yaver in `conversation_id` and matches its inode."""
        cid = str(conversation_id or "").strip()
        if not cid or not path:
            return False
        try:
            boundary = (root_override or self.root).resolve()
            target = self.resolve_safe_path(path, must_exist=True, allow_dir=False, root_override=boundary)
        except PolicyError:
            return False
        with self._created_text_lock:
            record = self._created_text.get((cid, target))
        if not record:
            return False
        try:
            st = target.lstat()
        except OSError:
            return False
        return (
            stat.S_ISREG(st.st_mode)
            and st.st_nlink == 1
            and (st.st_dev, st.st_ino) == record[:2]
        )

    def _target_lock(self, target: Path) -> threading.Lock:
        key = str(target)
        with self._target_locks_guard:
            lock = self._target_locks.get(key)
            if lock is None:
                if len(self._target_locks) >= 1024:
                    for k in [k for k, v in self._target_locks.items() if not v.locked()][:512]:
                        self._target_locks.pop(k, None)
                lock = self._target_locks[key] = threading.Lock()
            return lock

    def patch_text_file(self, path: str, old_text: str, new_text: str, *, replace_all: bool = False,
                        root_override: Path | None = None, conversation_id: str = "") -> dict[str, Any]:
        """Apply an exact, verified surgical text replacement on a workspace text file."""
        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(path, must_exist=True, allow_dir=False, root_override=boundary)
        with self._target_lock(target):
            return self._patch_text_file_locked(path, old_text, new_text, replace_all=replace_all,
                                                root_override=root_override, conversation_id=conversation_id)

    def _patch_text_file_locked(
        self,
        path: str,
        old_text: str,
        new_text: str,
        *,
        replace_all: bool = False,
        root_override: Path | None = None,
        conversation_id: str = "",
    ) -> dict[str, Any]:
        """Apply an exact, verified surgical text replacement on a workspace text file."""
        if not old_text:
            raise PolicyError("Değiştirilecek eski metin (old_text) boş olamaz.")
        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(path, must_exist=True, allow_dir=False, root_override=boundary)
        if target.suffix.lower() not in SUPPORTED_TEXT_EXTENSIONS:
            raise PolicyError(f"Desteklenmeyen metin dosyası uzantısı: {target.suffix or 'yok'}")
        with self._pinned(target) as pinned, self._open_regular(pinned) as fp:
            raw = io.TextIOWrapper(fp, encoding="utf-8", errors="strict").read()
        count = raw.count(old_text)
        if count == 0:
            raise PolicyError(f"Belirtilen metin '{target.name}' dosyasında bulunamadı; değişiklik yapılmadı.")
        if count > 1 and not replace_all:
            raise PolicyError(f"Belirtilen metin '{target.name}' dosyasında {count} kez geçiyor; daha özgül bir parça ver veya replace_all=true kullan.")
        updated = raw.replace(old_text, new_text) if replace_all else raw.replace(old_text, new_text, 1)
        from ..sensitive_text import mask_added
        if mask_added(raw, updated):
            raise PolicyError("Yeni metin gizlenmiş bir değer içeriyor; gerçek parola veya anahtar silinmesin diye "
                              "dosya değiştirilmedi. Yalnız gizlenmemiş satırları değiştir.")
        updated_bytes = updated.encode("utf-8")
        if len(updated_bytes) > MAX_TEXT_WRITE_BYTES:
            raise PolicyError("Güncellenmiş dosya güvenli yazma boyut sınırını aşıyor.")
        was_jarvis_owned = self.is_jarvis_owned_artifact(target, root_override=boundary, require_unmodified=True)
        backup_path = self.backup_existing_user_file(target)
        # Atomic temp-file + fsync + replace prevents truncation/corruption on crash or ENOSPC
        with self._pinned(target) as pinned:
            tmp_patch = pinned.with_name(f".jarvis-patch-{os.getpid()}-{uuid.uuid4().hex[:8]}-{target.name}.tmp")
            try:
                fd = os.open(tmp_patch, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(updated_bytes)
                    fh.flush()
                    os.fsync(fh.fileno())
                    try:
                        os.fchmod(fh.fileno(), stat.S_IMODE(pinned.lstat().st_mode))
                    except OSError:
                        pass
                os.replace(tmp_patch, pinned)
            except Exception:
                tmp_patch.unlink(missing_ok=True)
                raise
        # Independent read-back verification
        verify_raw = target.read_text(encoding="utf-8", errors="strict")
        verified = (verify_raw == updated) and (new_text in verify_raw)
        digest = hashlib.sha256(updated_bytes).hexdigest()
        if verified and conversation_id:
            with self._created_text_lock:
                if (conversation_id, target) in self._created_text:
                    st = target.lstat()
                    self._created_text[(conversation_id, target)] = (st.st_dev, st.st_ino, digest)
        if verified and was_jarvis_owned:
            self.record_jarvis_artifact(
                target, capability="files.patch_text", conversation_id=conversation_id, digest=digest, root_override=boundary
            )
        disp = self.display_path(target, boundary)
        backup_note = " (önceki sürüm yedeklendi)" if backup_path else ""
        res = {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "absolute_path": str(target),
            "last_file": str(target),
            "content_sha256": digest,
            "replacements": count if replace_all else 1,
            "summary": f"Dosya yamalandı ve okunarak doğrulandı: {disp} ({count if replace_all else 1} değişiklik){backup_note}",
        }
        if backup_path:
            res["backup_path"] = backup_path
        return res

    def create_directory(
        self,
        path: str,
        *,
        parents: bool = False,
        expected_parent: str = "",
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(path, must_not_exist=True, root_override=boundary)
        if expected_parent:
            exp = self.resolve_safe_path(expected_parent, must_exist=False, allow_file=False, root_override=boundary)
            if target.parent.resolve(strict=False) != exp.resolve(strict=False):
                raise PolicyError(
                    f"Hedef üst klasör uyuşmazlığı: beklenen {self.display_path(exp, boundary)}, "
                    f"çözümlenen {self.display_path(target.parent, boundary)}; işlem güvenlik için durduruldu."
                )
        if not parents and not target.parent.is_dir():
            raise PolicyError(f"Üst klasör mevcut değil: {self.display_path(target.parent, boundary)}")
        if target.parent.is_dir():
            with self._pinned(target) as pinned:
                pinned.mkdir()
        else:
            self._make_folder(target)
        real_target = target.resolve(strict=False)
        verified = real_target.is_dir() and not target.is_symlink()
        if expected_parent and verified:
            exp_resolved = self.resolve_safe_path(expected_parent, must_exist=True, allow_file=False, root_override=boundary)
            verified = real_target.parent == exp_resolved
        if verified:
            self.record_jarvis_artifact(real_target, capability="files.mkdir", root_override=boundary)
        disp = self.display_path(real_target, boundary)
        loc_note = disp if disp == str(real_target) else f"{disp} ({real_target})"
        return {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "created_path": str(real_target),
            "absolute_path": str(real_target),
            "parent_path": str(real_target.parent),
            "last_dir": str(real_target),
            "summary": (
                f"Klasör oluşturuldu ve doğrulandı: {loc_note}"
                if verified
                else f"Klasörün hedeflenen konumda ({disp}) oluşturulduğu doğrulanamadı."
            ),
        }

    def create_text_file(self, path: str, content: str = "", *, overwrite: bool = False,
                         root_override: Path | None = None, conversation_id: str = "") -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        try:
            key_target = self.resolve_safe_path(path, allow_dir=False, root_override=boundary)
        except PolicyError:
            key_target = None
        if key_target is None:
            return self._create_text_file_locked(path, content, overwrite=overwrite, root_override=root_override,
                                                 conversation_id=conversation_id)
        with self._target_lock(key_target):
            return self._create_text_file_locked(path, content, overwrite=overwrite, root_override=root_override,
                                                 conversation_id=conversation_id)

    def _create_text_file_locked(
        self,
        path: str,
        content: str = "",
        *,
        overwrite: bool = False,
        root_override: Path | None = None,
        conversation_id: str = "",
    ) -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(
            path, must_not_exist=not overwrite, allow_dir=False, root_override=boundary
        )
        if target.suffix.lower() not in SUPPORTED_TEXT_EXTENSIONS:
            raise PolicyError(f"Desteklenmeyen metin dosyası uzantısı: {target.suffix}")
        raw = content.encode("utf-8")
        if len(raw) > MAX_TEXT_WRITE_BYTES:
            raise PolicyError("Dosya boyutu güvenli yazma sınırını (256 KiB) aşıyor.")
        if not target.parent.is_dir():
            raise PolicyError(f"Üst klasör mevcut değil: {self.display_path(target.parent, boundary)}")
        existed_before = target.exists()
        was_jarvis_owned = existed_before and self.is_jarvis_owned_artifact(target, root_override=boundary, require_unmodified=True)
        backup_path = self.backup_existing_user_file(target) if (overwrite and existed_before) else ""
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (os.O_TRUNC if overwrite else os.O_EXCL)
        with self._pinned(target) as pinned:
            fd = os.open(pinned, flags, 0o600)
        try:
            with os.fdopen(fd, "wb") as fp:
                fp.write(raw)
                identity = os.fstat(fp.fileno())
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        digest = hashlib.sha256(raw).hexdigest()
        try:
            verified = target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest
        except OSError:
            verified = False
        from .guide_checks import checks_note, document_checks
        checks = document_checks(raw.decode("utf-8", "replace"), target.suffix, content_matches=verified)
        if verified and conversation_id:
            with self._created_text_lock:
                if not overwrite or (conversation_id, target) in self._created_text or was_jarvis_owned:
                    if len(self._created_text) >= 128 and (conversation_id, target) not in self._created_text:
                        self._created_text.pop(next(iter(self._created_text)))
                    self._created_text[conversation_id, target] = (identity.st_dev, identity.st_ino, digest)
        if verified and (not existed_before or was_jarvis_owned):
            self.record_jarvis_artifact(
                target, capability="files.write_text", conversation_id=conversation_id, digest=digest, root_override=boundary
            )
        disp = self.display_path(target, boundary)
        backup_note = " (önceki sürüm yedeklendi)" if backup_path else ""
        res = {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "created_path": str(target),
            "last_file": str(target),
            "size": len(raw),
            "content_sha256": digest,
            "checks": checks,
            "summary": f"Metin dosyası oluşturuldu ve doğrulandı: {disp} ({format_bytes_tr(len(raw))}){backup_note}" + (("." + checks_note(checks)) if checks_note(checks) else ""),
        }
        if backup_path:
            res["backup_path"] = backup_path
        return res

    def revise_created_text(self, path, content, expected_sha256, *, conversation_id, root_override=None):
        target = self.resolve_safe_path(path, must_exist=True, allow_dir=False, root_override=root_override)
        data = content.encode('utf-8')
        if len(data) > MAX_TEXT_WRITE_BYTES:
            raise PolicyError('Yeni içerik güvenli dosya boyutu sınırını aşıyor.')
        key = (conversation_id, target)
        with self._created_text_lock:
            record = self._created_text.get(key)
            if not record or record[2] != expected_sha256:
                raise PolicyError('Bu dosya bu konuşmada yeni oluşturulmadı veya verilen içerik özeti güncel değil.')
            with self._pinned(target) as pinned:
                with os.fdopen(os.open(pinned, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
                    identity = os.fstat(file.fileno())
                    if (not stat.S_ISREG(identity.st_mode) or identity.st_nlink != 1
                            or (identity.st_dev, identity.st_ino) != record[:2]
                            or hashlib.sha256(file.read(MAX_TEXT_WRITE_BYTES + 1)).hexdigest() != expected_sha256):
                        raise PolicyError('Dosya Yaver dışında değişmiş. İçerik korunuyor.')
                with tempfile.NamedTemporaryFile(dir=pinned.parent, prefix='.jarvis-revision-', delete=False) as staged:
                    prepared = Path(staged.name)
                    try:
                        staged.write(data)
                        staged.flush()
                        os.fsync(staged.fileno())
                        current = pinned.lstat()
                        if (current.st_dev, current.st_ino, current.st_mtime_ns, current.st_ctime_ns) != (
                            identity.st_dev, identity.st_ino, identity.st_mtime_ns, identity.st_ctime_ns
                        ):
                            raise PolicyError('Dosya düzenleme sırasında değişti. İçerik korunuyor.')
                        updated = os.fstat(staged.fileno())
                        self.backup_existing_user_file(target)
                        os.replace(prepared, pinned)
                    finally:
                        prepared.unlink(missing_ok=True)
            if target.read_bytes() != data:
                raise PolicyError('Yeni içerik tekrar okunarak doğrulanamadı.')
            digest = hashlib.sha256(data).hexdigest()
            self._created_text[key] = (updated.st_dev, updated.st_ino, digest)
        self.record_jarvis_artifact(
            target, capability="files.revise_created_text", conversation_id=conversation_id, digest=digest, root_override=root_override
        )
        return dict(ok=True, verified=True, require_verified=True, absolute_path=str(target),
                    content_sha256=digest, summary=f'Bu konuşmada oluşturulan {target.name} düzenlendi ve tekrar okundu.')

    def read_text_file(
        self,
        path: str,
        *,
        max_bytes: int = MAX_TEXT_READ_BYTES,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(
            path, must_exist=True, allow_dir=False, root_override=boundary
        )
        if target.suffix.lower() not in SUPPORTED_TEXT_EXTENSIONS:
            raise PolicyError(f"Bu dosya türü güvenli metin okuma için desteklenmiyor: {target.suffix}")
        cap = max(1, min(MAX_TEXT_READ_BYTES, int(max_bytes)))
        with self._pinned(target) as pinned, self._open_regular(pinned) as fp:
            st = os.fstat(fp.fileno())
            raw = fp.read(cap + 1)
        truncated = len(raw) > cap
        if truncated:
            raw = raw[:cap]
        if b"\x00" in raw:
            raise PolicyError("İkili (binary) dosya metin olarak okunamaz.")
        text = raw.decode("utf-8", errors="replace")
        disp = self.display_path(target, boundary)
        wrapped = UntrustedContent.wrap(TrustBoundary.EXTERNAL_DOCUMENT, text, origin_label=disp)
        warn = f"\nUyarı: {wrapped.to_safe_dict()['warning']}" if wrapped.contains_instruction_pattern else ""
        preview = wrapped.text[:1200] + ("\n… [kısaltıldı]" if len(wrapped.text) > 1200 or truncated else "")
        return {
            "ok": True,
            "verified": True,
            "path": str(target),
            "size": st.st_size,
            "truncated": truncated,
            "content_sha256": hashlib.sha256(raw).hexdigest() if not truncated else "",
            "content": wrapped.text,
            "untrusted": wrapped,
            "instruction_pattern_detected": wrapped.contains_instruction_pattern,
            "summary": f"{disp} okundu ({format_bytes_tr(st.st_size)}):{warn}\n{preview}",
        }

    def copy_file(
        self,
        source: str,
        destination: str,
        *,
        overwrite: bool = False,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        src = self.resolve_safe_path(source, must_exist=True, allow_dir=False, root_override=boundary)
        dst_candidate = self.resolve_safe_path(destination, root_override=boundary)
        dst = (dst_candidate / src.name) if dst_candidate.is_dir() else dst_candidate
        dst = self.resolve_safe_path(
            str(dst), must_not_exist=not overwrite, allow_dir=False, root_override=boundary
        )
        if not dst.parent.is_dir():
            raise PolicyError(f"Hedef üst klasör bulunamadı: {self.display_path(dst.parent, boundary)}")
        if src == dst:
            raise PolicyError("Kaynak ve hedef aynı dosya; kopyalama yapılmadı.")
        existed_before = dst.exists()
        was_jarvis_owned = existed_before and self.is_jarvis_owned_artifact(dst, root_override=boundary, require_unmodified=True)
        backup_path = self.backup_existing_user_file(dst) if (overwrite and existed_before) else ""
        with self._pinned(src, dst) as (src_at, dst_at), self._open_regular(src_at) as source:
            fd = os.open(dst_at, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (0 if overwrite and existed_before else os.O_EXCL), 0o600)
            with os.fdopen(fd, "wb") as copy:
                if os.path.sameopenfile(source.fileno(), fd):  # two names of one file: emptying one empties both
                    raise PolicyError("Kaynak ve hedef aynı dosyanın iki adı; kopyalama yapılmadı.")
                os.ftruncate(fd, 0)
                hashed = hashlib.sha256()
                while chunk := source.read(1024 * 1024):
                    hashed.update(chunk)
                    copy.write(chunk)
                copy.flush()
                shutil.copystat(f"/proc/self/fd/{source.fileno()}", f"/proc/self/fd/{copy.fileno()}")
        src_hash = hashed.hexdigest()
        verified = dst.is_file() and _file_sha256(dst) == src_hash
        if verified and (not existed_before or was_jarvis_owned):
            self.record_jarvis_artifact(dst, capability="files.copy", digest=src_hash, root_override=boundary)
        backup_note = " (önceki sürüm yedeklendi)" if backup_path else ""
        res = {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "source_path": str(src),
            "target_path": str(dst),
            "last_file": str(dst),
            "summary": (
                f"Dosya kopyalandı ve bütünlüğü doğrulandı: "
                f"{self.display_path(src, boundary)} → {self.display_path(dst, boundary)}{backup_note}"
            ),
        }
        if backup_path:
            res["backup_path"] = backup_path
        return res

    def move_file(
        self,
        source: str,
        destination: str,
        *,
        overwrite: bool = False,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        src = self.resolve_safe_path(source, must_exist=True, root_override=boundary)
        dst_candidate = self.resolve_safe_path(destination, root_override=boundary)
        dst = (dst_candidate / src.name) if dst_candidate.is_dir() else dst_candidate
        dst = self.resolve_safe_path(str(dst), must_not_exist=not overwrite, root_override=boundary)
        if not dst.parent.is_dir():
            raise PolicyError(f"Hedef üst klasör bulunamadı: {self.display_path(dst.parent, boundary)}")
        if src == dst:
            raise PolicyError("Kaynak ve hedef aynı; taşıma yapılmadı.")
        if dst.is_relative_to(src):
            raise PolicyError("Klasör kendi içine taşınamaz.")
        src_jarvis_owned = self.is_jarvis_owned_artifact(src, root_override=boundary, require_unmodified=True)
        existed_before = dst.exists()
        dst_jarvis_owned = existed_before and self.is_jarvis_owned_artifact(dst, root_override=boundary, require_unmodified=True)
        backup_path = self.backup_existing_user_file(dst) if (overwrite and existed_before) else ""
        src_hash = _file_sha256(src) if src.is_file() else ""
        with self._pinned(src, dst) as (src_at, dst_at):
            self._move_into(src_at, dst_at, replace=overwrite and existed_before)
        verified = dst.exists() and not src.exists() and (not src_hash or _file_sha256(dst) == src_hash)
        if verified:
            self.forget_jarvis_artifact(src)
            if src_jarvis_owned or (not existed_before and dst_jarvis_owned):
                self.record_jarvis_artifact(dst, capability="files.move", digest=src_hash, root_override=boundary)
        backup_note = " (önceki sürüm yedeklendi)" if backup_path else ""
        res = {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "source_path": str(src),
            "target_path": str(dst),
            "last_file": str(dst) if dst.is_file() else "",
            "last_dir": str(dst) if dst.is_dir() else "",
            "summary": (
                f"Taşıma tamamlandı ve doğrulandı: "
                f"{self.display_path(src, boundary)} → {self.display_path(dst, boundary)}{backup_note}"
            ),
        }
        if backup_path:
            res["backup_path"] = backup_path
        return res

    def rename_file(
        self,
        source: str,
        new_name: str,
        *,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        clean_name = new_name.strip().strip("\"'")
        if not clean_name or "/" in clean_name or "\\" in clean_name or clean_name in (".", "..") or clean_name.startswith("."):
            raise PolicyError("Yeni dosya/klasör adı geçersiz; yalnızca düz dosya adı belirt.")
        boundary = (root_override or self.root).resolve()
        src = self.resolve_safe_path(source, must_exist=True, root_override=boundary)
        dst = self.resolve_safe_path(str(src.parent / clean_name), must_not_exist=True, root_override=boundary)
        src_stat = src.lstat()
        src_jarvis_owned = self.is_jarvis_owned_artifact(src, root_override=boundary, require_unmodified=True)
        with self._artifact_lock:
            digest = str(self._created_artifacts.get(str(src), {}).get("sha256") or "") if src_jarvis_owned else ""
        with self._pinned(src, dst) as (src_at, dst_at):
            self._move_into(src_at, dst_at)
        try:
            dst_stat = dst.lstat()
            verified = (src_stat.st_dev, src_stat.st_ino) == (dst_stat.st_dev, dst_stat.st_ino) and not src.exists()
        except OSError:
            verified = False
        if verified:
            self.forget_jarvis_artifact(src)
            if src_jarvis_owned:
                self.record_jarvis_artifact(dst, capability="files.rename", digest=digest, root_override=boundary)
        return {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "source_path": str(src),
            "target_path": str(dst),
            "content_sha256": digest,
            "last_file": str(dst) if dst.is_file() else "",
            "last_dir": str(dst) if dst.is_dir() else "",
            "summary": (
                f"Yeniden adlandırıldı ve doğrulandı: "
                f"{self.display_path(src, boundary)} → {self.display_path(dst, boundary)}"
                if verified else "Yeniden adlandırma sonrasında hedefin dosya kimliği doğrulanamadı."
            ),
        }

    def organize_directory(
        self,
        directory: str,
        *,
        dry_run: bool = False,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(directory, must_exist=True, allow_file=False, root_override=boundary)
        planned: list[tuple[Path, Path]] = []
        skipped: list[str] = []
        for entry in sorted(target.iterdir(), key=lambda p: p.name.casefold())[:MAX_LIST_ENTRIES]:
            if entry.name.startswith(".") or entry.is_symlink() or not entry.is_file():
                continue
            category = ORGANIZE_CATEGORIES.get(entry.suffix.lower(), "Diğer")
            dest_dir = target / category
            dest = dest_dir / entry.name
            if dest.exists() or dest.is_symlink():
                skipped.append(entry.name)
                continue
            planned.append((entry, dest))
        disp = self.display_path(target, boundary)
        if not planned:
            return {
                "ok": True,
                "verified": True,
                "moved": 0,
                "skipped": skipped,
                "summary": f"{disp} içinde taşınacak yeni dosya bulunmadı"
                + (f" ({len(skipped)} çakışan dosya korundu)." if skipped else "."),
            }
        if dry_run:
            preview = [f"• {src.name} → {dst.parent.name}/{dst.name}" for src, dst in planned[:15]]
            return {
                "ok": True,
                "verified": True,
                "dry_run": True,
                "planned_count": len(planned),
                "skipped": skipped,
                "summary": f"{disp} düzenleme önizlemesi ({len(planned)} dosya):\n" + "\n".join(preview),
            }
        moved: list[dict[str, str]] = []
        for src, dst in planned:
            dst.parent.mkdir(exist_ok=True)
            if dst.exists() or dst.parent.is_symlink():  # a category folder that is a link leads out of the workspace
                skipped.append(src.name)
                continue
            with self._pinned(src, dst) as (src_at, dst_at):
                self._move_into(src_at, dst_at)
            if dst.is_file() and not src.exists():
                moved.append({"from": src.name, "to": f"{dst.parent.name}/{dst.name}"})
        return {
            "ok": True,
            "verified": len(moved) == len(planned) - max(0, len(skipped)),
            "moved": len(moved),
            "details": moved[:30],
            "skipped": skipped,
            "summary": (
                f"{disp} klasöründe {len(moved)} dosya türlerine göre düzenlendi ve doğrulandı"
                + (f" ({len(skipped)} çakışan dosya korunarak atlandı)." if skipped else ".")
            ),
        }

    def inspect_metadata(self, path: str, *, root_override: Path | None = None) -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(path, must_exist=True, root_override=boundary)
        st = target.stat()
        kind = "Klasör" if stat.S_ISDIR(st.st_mode) else "Dosya"
        mime = "inode/directory" if kind == "Klasör" else (mimetypes.guess_type(target.name)[0] or "bilinmiyor")
        perms = oct(stat.S_IMODE(st.st_mode))
        modified = datetime.fromtimestamp(st.st_mtime, TURKEY_TZ).strftime("%d.%m.%Y %H:%M:%S")
        disp = self.display_path(target, boundary)
        info = {
            "path": str(target),
            "display": disp,
            "kind": kind,
            "size": st.st_size,
            "size_human": format_bytes_tr(st.st_size),
            "mime": mime,
            "permissions": perms,
            "modified": modified,
        }
        summary = (
            f"{disp} ({kind})\n"
            f"• Boyut: {info['size_human']}\n"
            f"• Tür: {mime}\n"
            f"• İzinler: {perms}\n"
            f"• Son değişiklik: {modified}"
        )
        return {"ok": True, "verified": True, "metadata": info, "summary": summary}

    def checksum(self, path: str, expected: str = "", *, root_override: Path | None = None, cancel_event=None) -> dict[str, Any]:
        """SHA-256 of one regular file, read only. It says whether two numbers are equal, never that a file is safe."""
        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(path, must_exist=True, allow_dir=False, root_override=boundary)
        disp = self.display_path(target, boundary)
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        try:
            fd = os.open(target, flags | getattr(os, "O_NOATIME", 0))  # not even the access time changes
        except PermissionError:
            try:
                fd = os.open(target, flags)
            except OSError as exc:
                raise PolicyError(f"Dosya okunamadı: {disp} ({exc.strerror})") from None
        except OSError as exc:
            raise PolicyError(f"Dosya okunamadı: {disp} ({exc.strerror})") from None
        digest = hashlib.sha256()
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):
                raise PolicyError("Yalnızca normal dosyaların özeti hesaplanır.")
            done = 0
            buffer = bytearray(1024 * 1024)
            while count := os.readv(fd, [buffer]):
                digest.update(memoryview(buffer)[:count])
                done += count
                if cancel_event is not None and cancel_event.is_set():
                    return {"ok": False, "verified": False, "cancelled": True, "error": f"{disp}: özet hesabı durduruldu, sonuç yok."}
                if done % (64 * 1024 * 1024) == 0:
                    os.posix_fadvise(fd, 0, done, os.POSIX_FADV_DONTNEED)  # a 5 GB image must not push everything else out of memory
            after = os.fstat(fd)
        except OSError as exc:
            raise PolicyError(f"Dosya okunurken hata oluştu: {disp} ({exc.strerror})") from None
        finally:
            os.close(fd)
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns) or done != after.st_size:
            return {"ok": False, "verified": False, "error": f"{disp} okunurken değişti; özet geçersiz. İndirme veya yazma bitince yeniden dene."}
        value = digest.hexdigest()
        info: dict[str, Any] = {"ok": True, "verified": True, "path": str(target), "size": done, "algorithm": "SHA-256", "sha256": value, "matches": None}
        lines = [f"{disp} ({format_bytes_tr(done)})", f"• SHA-256: {value}"]
        if str(expected or "").strip():
            wanted, problem = given_sha256(expected, target.name)
            if problem:
                info["comparison_error"] = problem
                lines.append(f"• Karşılaştırılamadı: {problem}")
            else:
                info.update(expected=wanted, matches=wanted == value)
                lines.append(f"• Verilen özet: {wanted}")
                lines.append("• Sonuç: EŞLEŞİYOR. Dosya, bu özetin ait olduğu dosyayla birebir aynı. Bu tek başına dosyanın güvenilir olduğunu "
                             "göstermez; özetin üreticinin kendi sayfasından alındığını ayrıca doğrula." if wanted == value else
                             "• Sonuç: EŞLEŞMİYOR. Dosya eksik, bozuk, değiştirilmiş ya da başka bir sürüm olabilir; kullanma, resmî kaynaktan yeniden indir.")
        else:
            lines.append("• Karşılaştırma yapılmadı: resmî özet verilmedi.")
        info["summary"] = "\n".join(lines)
        return info

    def scan_threats(self, path: str, *, root_override: Path | None = None, cancel_event=None) -> dict[str, Any]:
        """Scan one file or folder with the local Guardian engines; nothing is moved or recorded."""
        from .guardian_scanner import run_targeted_file_scan

        target = self._resolve_metadata_size_path(path, root_override=root_override)
        feeds = self.threat_feeds() if callable(self.threat_feeds) else None
        r = run_targeted_file_scan("custom", custom_paths=[target], feed_manager=feeds, use_cache=False, cancel_event=cancel_event)
        done = bool(r.get("ok")) and not r.get("cancelled")
        engines = r.get("engines") or {}
        return {
            "ok": done, "verified": done, "path": str(target), "scanned_files": r.get("scanned_files"),
            "limit_reached": r.get("limit_reached"), "confirmed_count": r.get("confirmed_count"),
            "suspected_count": r.get("suspected_count"), "engines_used": engines.get("active_engines"),
            "clamav_active": engines.get("clamav_active"), "clamav_status": engines.get("clamav_status_tr"),
            "findings": [{"file": (f.get("evidence") or {}).get("path"), "what": f.get("measurements_tr"),
                          "class": f.get("finding_class"), "advice": f.get("recommended_action_tr")}
                         for f in (r.get("findings") or [])[:20]],
            "summary": r.get("summary_tr"),
        }

    def _resolve_metadata_size_path(self, raw_path: str, *, root_override: Path | None = None) -> Path:
        """Resolve a path strictly for metadata-only `stat`/`scandir` disk-usage measurement.

        Permits hidden non-credential subdirectories inside home/workspace (e.g. `.venv`, `.git`,
        `.cache`, `.local`, `.runtime`, `.dev`) when explicitly requested in Root mode, while
        NEVER relaxing content-reading rules and ALWAYS blocking symlink escape and credential stores.
        """
        boundary = (root_override or self.root).resolve()
        s = str(raw_path or "").strip().strip("\"'")
        if not s or len(s) > 500:
            raise PolicyError("Geçerli bir yol belirtilmelidir.")
        if any(ord(c) < 32 for c in s) or "\x00" in s:
            raise PolicyError("Dosya yolunda geçersiz kontrol karakteri var.")
        if credential(s):
            raise PolicyError("Dosya yolu hassas kimlik bilgisi kalıbı içeriyor; işlem reddedildi.")
        if self._yaver_workspace is not None and (s == "/workspace" or s.startswith("/workspace/")):
            rel_ws = s[len("/workspace"):].lstrip("/")
            if ".." in Path(rel_ws).parts:
                raise PolicyError("Üst dizin geçişi ('..') yasaktır.")
            s = str(self._yaver_workspace / rel_ws) if rel_ws else str(self._yaver_workspace)
        named = self.resolve_named_location(s, root=boundary)
        if named is not None:
            cand = named
        else:
            p = Path(s).expanduser()
            if ".." in p.parts:
                raise PolicyError("Üst dizin geçişi ('..') yasaktır.")
            cand = p if p.is_absolute() else (boundary / p)
        if self._yaver_workspace is not None:
            try:
                cand.relative_to(self._yaver_workspace)
                boundary = self._yaver_workspace
            except ValueError:
                pass
        try:
            rel_unres = cand.relative_to(boundary)
        except ValueError:
            try:
                rp = cand.parent.resolve(strict=False)
                rel_unres = (rp / cand.name).relative_to(boundary)
                cand = rp / cand.name
            except ValueError:
                raise PolicyError(
                    f"Hedef yol izin verilen çalışma alanının ({boundary}) dışında; erişim reddedildi."
                    + self._allowed_folders_hint(boundary)
                ) from None
        # Hard-protect sensitive credential stores even for direct metadata targeting.
        _blocked_dirs = frozenset({".ssh", ".gnupg", ".codex", ".gemini", ".aws", ".kube", ".password-store"})
        for part in rel_unres.parts:
            if part.casefold() in _blocked_dirs:
                raise PolicyError("Kimlik bilgisi ve anahtar dizinlerine erişim kapalıdır.")
        low_str = str(cand).casefold()
        if any(tok in low_str for tok in ("kwallet", "keyrings", "login data", "cookies.sqlite", "key4.db", "logins.json")):
            raise PolicyError("Kimlik bilgisi ve anahtar depolarına erişim kapalıdır.")
        walk_cur = boundary
        for part in rel_unres.parts:
            walk_cur = walk_cur / part
            if walk_cur.is_symlink():
                raise PolicyError("Sembolik bağlantılar (symlink) güvenlik nedeniyle reddedildi.")
        resolved = cand.resolve(strict=False)
        try:
            resolved.relative_to(boundary)
        except ValueError:
            raise PolicyError("Çözümlenen yol izin verilen çalışma alanının dışına çıkıyor; reddedildi.") from None
        if not resolved.exists():
            raise PolicyError(f"Dosya veya klasör bulunamadı: {self.display_path(resolved, boundary)}")
        return resolved

    def calculate_size(
        self,
        path: str,
        *,
        include_hidden: bool = False,
        root_override: Path | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        boundary = (root_override or self.root).resolve()
        target = (
            self._resolve_metadata_size_path(path, root_override=boundary)
            if include_hidden
            else self.resolve_safe_path(path, must_exist=True, root_override=boundary)
        )
        disp = self.display_path(target, boundary)
        if target.is_file():
            st = target.lstat()
            sz = st.st_size
            disk_sz = getattr(st, "st_blocks", 0) * 512 or sz
            return {
                "ok": True,
                "verified": True,
                "path": str(target),
                "bytes": sz,
                "disk_bytes": disk_sz,
                "apparent_bytes": sz,
                "files": 1,
                "dirs": 0,
                "truncated": False,
                "exact_total": True,
                "include_hidden": bool(include_hidden),
                "metadata_only": True,
                "summary": f"{disp} boyutu: {format_bytes_tr(sz)} ({sz:,} bayt).",
            }

        max_entries = 500_000 if include_hidden else MAX_WALK_ENTRIES
        deadline = time.monotonic() + (15.0 if include_hidden else 8.0)
        total_disk_bytes = 0
        total_apparent_bytes = 0
        file_count = 0
        dir_count = 0
        truncated = False
        unreadable_dirs = 0
        scanned = 0
        hidden_dirs = 0
        hidden_files = 0
        hidden_included_dirs = 0
        hidden_included_files = 0
        seen_inodes: set[tuple[int, int]] = set()
        # Sensitive credential directories are NEVER opened or enumerated even in metadata mode;
        # we only count them as policy-skipped so secret file layouts are not inspected.
        _CRED_DIR_NAMES = frozenset({".ssh", ".gnupg", ".codex", ".gemini", ".aws", ".kube", ".password-store"})
        top_child_bytes: dict[str, int] = {}

        def _walk_dir(cur_dir: Path, top_key: str | None, inside_hidden: bool) -> None:
            nonlocal total_disk_bytes, total_apparent_bytes, file_count, dir_count
            nonlocal truncated, unreadable_dirs, scanned, hidden_dirs, hidden_files
            nonlocal hidden_included_dirs, hidden_included_files
            if truncated:
                return
            if cancel_event and cancel_event.is_set():
                return
            if time.monotonic() > deadline:
                truncated = True
                return
            try:
                with os.scandir(cur_dir) as it:
                    entries = list(it)
            except OSError:
                unreadable_dirs += 1
                return
            for entry in entries:
                if cancel_event and cancel_event.is_set():
                    return
                name = entry.name
                is_hid = name.startswith(".")
                child_top = top_key if top_key is not None else name
                try:
                    is_link = entry.is_symlink()
                except OSError:
                    continue
                if is_link:
                    continue
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    unreadable_dirs += 1
                    continue
                if is_dir:
                    if is_hid:
                        if not include_hidden or name.casefold() in _CRED_DIR_NAMES:
                            hidden_dirs += 1
                            continue
                        hidden_included_dirs += 1
                    dir_count += 1
                    try:
                        st_d = entry.stat(follow_symlinks=False)
                        d_blk = getattr(st_d, "st_blocks", 0) * 512
                        total_disk_bytes += d_blk
                        if child_top:
                            top_child_bytes[child_top] = top_child_bytes.get(child_top, 0) + d_blk
                    except OSError:
                        pass
                    _walk_dir(Path(entry.path), child_top, inside_hidden or is_hid)
                    if truncated:
                        return
                else:
                    if is_hid and not include_hidden:
                        hidden_files += 1
                        continue
                    if is_hid and include_hidden:
                        hidden_included_files += 1
                    scanned += 1
                    if scanned > max_entries or (scanned % 4096 == 0 and time.monotonic() > deadline):
                        truncated = True
                        return
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    if st.st_nlink > 1:
                        key_ino = (st.st_dev, st.st_ino)
                        if key_ino in seen_inodes:
                            continue
                        seen_inodes.add(key_ino)
                    app_sz = st.st_size
                    disk_sz = getattr(st, "st_blocks", 0) * 512
                    if disk_sz == 0 and app_sz > 0:
                        disk_sz = app_sz
                    total_apparent_bytes += app_sz
                    total_disk_bytes += disk_sz
                    file_count += 1
                    if child_top:
                        top_child_bytes[child_top] = top_child_bytes.get(child_top, 0) + (
                            disk_sz if include_hidden else app_sz
                        )

        _walk_dir(target, None, False)
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "error": "Boyut hesaplaması iptal edildi."}

        reported_bytes = total_disk_bytes if include_hidden else total_apparent_bytes
        exact_total = not truncated and unreadable_dirs == 0 and (include_hidden or (hidden_dirs == 0 and hidden_files == 0))
        # Never present hidden credential subdirs in top_subdirs ranking, and flag ranking_incomplete if truncated.
        top_subdirs = [
            {"name": k, "bytes": v, "human": format_bytes_tr(v)}
            for k, v in sorted(top_child_bytes.items(), key=lambda kv: -kv[1])[:12]
        ]

        notes: list[str] = []
        if truncated:
            notes.append(f"tarama sınırına ({max_entries:,} dosya / zaman bütçesi) ulaşıldı; eksik ölçüm kesin toplam sayılmamalıdır")
        if unreadable_dirs:
            notes.append(f"{unreadable_dirs} alt dizin işletim sistemi izni nedeniyle okunamadı")
        if include_hidden and (hidden_included_dirs or hidden_included_files):
            notes.append(
                f"gizli alt ögeler ({hidden_included_dirs} klasör, {hidden_included_files} dosya) "
                "yalnızca dosya içeriği okunmadan güvenli metadata (stat) yöntemiyle dahil edildi"
            )
        if hidden_dirs or hidden_files:
            if include_hidden:
                notes.append(f"{hidden_dirs} korumalı kimlik/anahtar dizini gizlilik gereği dışarıda bırakıldı")
            else:
                notes.append(
                    f"gizlilik gereği {hidden_dirs} gizli klasör ve {hidden_files} gizli dosya hesaba katılmadı, "
                    "diskteki gerçek boyut daha büyük olabilir"
                )
        note_str = f" ({'; '.join(notes)})" if notes else ""
        return {
            "ok": True,
            "verified": True,
            "path": str(target),
            "bytes": reported_bytes,
            "disk_bytes": total_disk_bytes,
            "apparent_bytes": total_apparent_bytes,
            "files": file_count,
            "dirs": dir_count,
            "truncated": truncated,
            "exact_total": exact_total,
            "ranking_incomplete": not exact_total,
            "unreadable_dirs": unreadable_dirs,
            "include_hidden": bool(include_hidden),
            "metadata_only": True,
            "hidden_included": {"dirs": hidden_included_dirs, "files": hidden_included_files},
            "hidden_skipped": {"dirs": hidden_dirs, "files": hidden_files},
            "top_subdirs": top_subdirs,
            "policy_limited": bool((not include_hidden) and (hidden_dirs or hidden_files)),
            "summary": (
                f"{disp} toplam boyutu: {format_bytes_tr(reported_bytes)} "
                f"({file_count} dosya, {dir_count} alt klasör){note_str}."
            ),
        }

    def trash_batch(self, paths: list[str], *, root_override: Path | None = None) -> dict[str, Any]:
        """Reversibly move a user-approved batch of files/directories to Trash under a single approval."""
        if not isinstance(paths, list) or not paths:
            raise PolicyError("Çöp kutusuna taşınacak en az bir yol belirtilmelidir.")
        if len(paths) > 25:
            raise PolicyError("Tek seferde en fazla 25 öge çöp kutusuna taşınabilir.")
        trashed: list[str] = []
        trash_locations: list[str] = []
        failed: list[dict[str, str]] = []
        for raw in paths:
            p_str = str(raw or "").strip()
            if not p_str:
                continue
            try:
                res = self.trash_item(p_str, root_override=root_override)
                if res.get("ok") and res.get("verified"):
                    trashed.append(str(res.get("trashed_path") or p_str))
                    if res.get("trash_location"):
                        trash_locations.append(str(res["trash_location"]))
                else:
                    failed.append({"path": p_str, "error": str(res.get("summary") or "Doğrulanamadı")})
            except Exception as exc:
                failed.append({"path": p_str, "error": str(exc)})
        # Independent post-batch absence verification
        still_present = [p for p in trashed if Path(p).exists()]
        for p in still_present:
            trashed.remove(p)
            failed.append({"path": p, "error": "Öge çöp kutusuna taşındıktan sonra kaynak konumda hâlâ mevcut."})
        ok = bool(trashed) and not failed
        return {
            "ok": ok,
            "verified": ok,
            "require_verified": True,
            "reversible": True,
            "trashed_count": len(trashed),
            "verified_absent_count": len(trashed),
            "trashed_paths": trashed,
            "trash_locations": trash_locations,
            "restore_with": "files.restore_trashed (paths: özgün yollar)",
            "failed": failed,
            "summary": (
                f"{len(trashed)} öge geri alınabilir biçimde çöp kutusuna taşındı ve kaynak konumdan kalktığı doğrulandı."
                if not failed
                else f"{len(trashed)} öge çöp kutusuna taşındı, {len(failed)} öge taşınamadı."
            ),
        }

    def restore_trashed(self, paths: list[str], *, root_override: Path | None = None) -> dict[str, Any]:
        """Undo: bring trashed items back to their original paths, or a changed file back to its previous version."""
        from urllib.parse import unquote

        if not isinstance(paths, list) or not paths or len(paths) > 25:
            raise PolicyError("Geri getirilecek 1-25 özgün dosya yolu belirt.")
        boundary = (root_override or self.root).resolve()
        own = boundary / ".jarvis_trash"
        places = [(own, own / "info")]
        if boundary == Path.home().resolve():
            xdg = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "Trash"
            places.append((xdg / "files", xdg / "info"))
        restored: list[str] = []
        failed: list[dict[str, str]] = []
        for raw in paths:
            try:
                dst = self.resolve_safe_path(str(raw or ""), root_override=boundary)
                if dst.is_file():
                    self._restore_previous_version(dst)
                    restored.append(str(dst))
                    continue
                if dst.exists():
                    raise PolicyError("Bu klasör zaten yerinde duruyor.")
                found: list[tuple[int, Path, Path]] = []
                for files_dir, info_dir in places:
                    for info in (info_dir.glob("*.trashinfo") if info_dir.is_dir() else ()):
                        item = files_dir / info.name.removesuffix(".trashinfo")
                        try:
                            lines = info.read_text(encoding="utf-8", errors="replace").splitlines()
                            origin = next((unquote(ln[5:]) for ln in lines if ln.startswith("Path=")), "")
                            if origin == str(dst) and item.exists() and not item.is_symlink():
                                found.append((info.stat().st_mtime_ns, item, info))
                        except OSError:
                            continue
                if not found:
                    raise PolicyError("Çöpte bu özgün konuma ait bir öge bulunamadı.")
                _when, item, info = max(found, key=lambda f: f[0])
                if not dst.parent.is_dir():
                    self._make_folder(dst.parent)
                with self._pinned(item, dst) as (item_at, dst_at):
                    self._move_into(item_at, dst_at)
                if not dst.exists() or item.exists():
                    raise PolicyError("Geri getirme doğrulanamadı.")
                info.unlink(missing_ok=True)
                restored.append(str(dst))
            except (PolicyError, OSError) as exc:
                failed.append({"path": str(raw), "error": str(exc)})
        ok = bool(restored) and not failed
        return {
            "ok": ok,
            "verified": ok,
            "require_verified": True,
            "restored_paths": restored,
            "failed": failed,
            "summary": f"{len(restored)} öge geri getirildi ve doğrulandı."
            + (f" {len(failed)} öge getirilemedi: " + "; ".join(f"{Path(f['path']).name}: {f['error']}" for f in failed[:5]) if failed else ""),
        }

    def trash_item(self, path: str, *, root_override: Path | None = None) -> dict[str, Any]:
        """Reversibly move a file/directory to Trash (never permanent rm -rf)."""
        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(path, must_exist=True, root_override=boundary)
        if target == boundary:
            raise PolicyError("Çalışma alanının kök klasörü çöpe taşınamaz.")
        disp = self.display_path(target, boundary)

        # In isolated temporary workspaces, move to workspace-local reversible Trash directory
        # so tests never pollute the user's real desktop Trash!
        is_isolated = boundary != Path.home().resolve()
        gio = Path("/usr/bin/gio")
        if not is_isolated and self.allow_gio_trash and gio.is_file():
            proc = subprocess.run(
                [str(gio), "trash", "--", str(target)],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if proc.returncode != 0:
                raise PolicyError(f"Öge çöp kutusuna taşınamadı: {(proc.stderr or proc.stdout).strip()[:200]}")
            absent = not target.exists()
            trash_location = ""
            # Best-effort XDG Trash verification (locate moved item in ~/.local/share/Trash/files)
            try:
                xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
                trash_files = xdg_data / "Trash" / "files"
                if trash_files.is_dir():
                    direct = trash_files / target.name
                    if direct.exists():
                        trash_location = str(direct)
                    else:
                        # gio appends .2, .3 on name collision
                        matches = sorted(
                            (p for p in trash_files.iterdir() if p.name == target.name or p.name.startswith(target.name + ".")),
                            key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
                            reverse=True,
                        )
                        if matches:
                            trash_location = str(matches[0])
            except OSError:
                pass
            verified = absent
            if verified:
                self.forget_jarvis_artifact(target)
            return {
                "ok": verified,
                "verified": verified,
                "require_verified": True,
                "trashed_path": str(target),
                "trash_location": trash_location,
                "restore_with": "files.restore_trashed (paths: özgün yollar)",
                "reversible": True,
                "summary": (
                    f"Öge geri alınabilir biçimde çöp kutusuna taşındı ve doğrulandı: {disp}"
                    + (f" (Çöp konumu: {trash_location})" if trash_location else "")
                ),
            }

        # Isolated workspace reversible trash
        trash_dir = boundary / ".jarvis_trash"
        trash_dir.mkdir(mode=0o700, exist_ok=True)
        dest = trash_dir / f"{int(time.time())}_{target.name}"
        counter = 1
        while dest.exists():
            dest = trash_dir / f"{int(time.time())}_{counter}_{target.name}"
            counter += 1
        # Same record as the desktop Trash keeps: without the original path "reversible" would be an empty promise.
        from urllib.parse import quote

        info = trash_dir / "info" / f"{dest.name}.trashinfo"
        info.parent.mkdir(mode=0o700, exist_ok=True)
        info.write_text(
            f"[Trash Info]\nPath={quote(str(target))}\nDeletionDate={datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}\n",
            encoding="utf-8",
        )
        try:
            with self._pinned(target, dest) as (target_at, dest_at):
                self._move_into(target_at, dest_at)
        except BaseException:
            if not dest.exists():
                info.unlink(missing_ok=True)
            raise
        verified = not target.exists() and dest.exists()
        if verified:
            self.forget_jarvis_artifact(target)
        return {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "trashed_path": str(target),
            "trash_location": str(dest),
            "restore_with": "files.restore_trashed (paths: özgün yollar)",
            "reversible": True,
            "summary": f"Öge geri alınabilir biçimde izole çöp alanına taşındı: {disp}",
        }

    # ---- Registry wiring ----

    @staticmethod
    def user_folders() -> dict[str, Any]:
        home = Path.home().resolve()
        candidates = {key: resolve_xdg_dir(key) for key in ("DESKTOP", "DOCUMENTS")}
        folders = {key: str(path) for key, path in candidates.items()
                   if path != home and path.is_relative_to(home) and path.is_dir()
                   and not any(part.startswith(".") for part in path.relative_to(home).parts)}
        return {"ok": bool(folders), "verified": bool(folders), "folders": folders,
                "summary": "\n".join(f"{key}: {path}" for key, path in folders.items())
                           or "Masaüstü veya Belgeler için uygun XDG hedefi bulunamadı."}

    def download_file(self, url: str, destination: str, *, root_override: Path | None = None, cancel_event=None):
        from urllib.parse import urljoin
        from ..network.web import request, safe_url

        boundary = (root_override or self.root).resolve()
        target = self.resolve_safe_path(destination, must_not_exist=True, allow_dir=False, root_override=boundary)
        if not target.parent.is_dir():
            raise PolicyError("İndirme hedefinin üst klasörü mevcut olmalı.")
        if target.suffix.casefold() in {".desktop", ".service", ".socket", ".timer", ".lnk", ".url"}:
            raise PolicyError("Otomatik çalıştırma ve başlatıcı biçimleri indirme hedefi olarak kullanılamaz.")
        url = safe_url(url)
        # Request pins a public DNS result per connection and validates the original TLS hostname.
        for _ in range(4):
            if cancel_event and cancel_event.is_set():
                raise PolicyError("İndirme iptal edildi.")
            status, headers, data = request(url, limit=16 * 1024 * 1024, accept="*/*", timeout=8)
            if status in (301, 302, 303, 307, 308):
                location = headers.get("location")
                if not location:
                    raise PolicyError("İndirme kaynağı geçerli bir yönlendirme vermedi.")
                url = safe_url(urljoin(url, location))
                continue
            if status != 200 or not data or headers.get("content-range"):
                raise PolicyError(f"İndirme tamamlanmadı (HTTP {status}).")
            length = headers.get("content-length", "")
            if headers.get("content-encoding", "identity").lower() == "identity" and length.isdecimal() and int(length) != len(data):
                raise PolicyError("İndirme beklenen bayt sayısına ulaşmadı.")
            media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
            if media_type in ("text/html", "application/xhtml+xml") and target.suffix.lower() not in (".html", ".htm"):
                raise PolicyError("Kaynak dosya yerine bir HTML sayfası döndürdü.")
            if target.suffix.lower() == ".pdf" and not data.startswith(b"%PDF-"):
                raise PolicyError("Kaynak geçerli bir PDF başlığı döndürmedi.")
            result = self._publish_new_file(target, data, cancel_event=cancel_event)
            if result["verified"]:
                self.record_jarvis_artifact(
                    target, capability="web.download_file", digest=result.get("content_sha256", ""), root_override=boundary
                )
                result["summary"] = f"Dosya {target} konumuna indirildi ve baytları diskten doğrulandı."
            return result
        raise PolicyError("İndirme bağlantısı çok fazla yönlendirme yaptı.")

    def export_to_user_folder(
        self, source: str, destination: str, *, root_override: Path | None = None, cancel_event=None,
    ) -> dict[str, Any]:
        """Publish a new document at the exact approved path in Desktop or Documents."""
        boundary = (root_override or self.root).resolve()
        src = self.resolve_safe_path(source, must_exist=True, allow_dir=False, root_override=boundary)
        dst = Path(destination)
        home = Path.home().resolve()
        allowed = {Path(path) for path in self.user_folders()["folders"].values()}
        if (not dst.is_absolute() or str(dst) != destination or dst.parent not in allowed
                or any(part.startswith(".") for part in dst.relative_to(home).parts)
                or any(ord(char) < 32 for char in destination) or credential(destination)):
            raise PolicyError("Hedef, XDG Masaüstü veya Belgeler klasöründeki yeni bir dosyanın tam yolu olmalı.")
        document_types = {".txt", ".md", ".pdf", ".csv", ".tsv", ".odt", ".ods", ".docx", ".xlsx", ".py", ".html", ".htm"}
        if dst.suffix.casefold() not in document_types or dst.suffix.casefold() != src.suffix.casefold():
            raise PolicyError("Dışa aktarma için kaynak ve hedef aynı desteklenen belge biçiminde olmalı.")

        limit = 16 * 1024 * 1024
        with ExitStack() as stack:
            origin = self._directory_fd(src.parent)
            stack.callback(os.close, origin)
            fd = os.open(src.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=origin)
            with os.fdopen(fd, "rb") as fp:
                st = os.fstat(fp.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
                    raise PolicyError("Kaynak normal bir dosya olmalı ve 16 MiB sınırını aşmamalı.")
                data = fp.read(limit + 1)
            if len(data) > limit:
                raise PolicyError("Kaynak 16 MiB sınırını aşıyor.")

        res = self._publish_new_file(dst, data, cancel_event=cancel_event)
        if res.get("verified"):
            self.record_jarvis_artifact(
                dst, capability="files.export_to_user_folder", digest=res.get("content_sha256", ""), root_override=home
            )
        return res

    @contextmanager
    def _pinned(self, *paths: Path):
        """The checked paths, reached through their already opened folders: a folder replaced by a link after the check
        no longer leads anywhere else. The last name may still be a link; open it with O_NOFOLLOW."""
        with ExitStack() as stack:
            pinned = []
            for path in paths:
                try:
                    fd = self._directory_fd(path.parent)
                except OSError as exc:
                    raise PolicyError("Denetlenen klasör bu sırada değişti; işlem yapılmadı.") from exc
                stack.callback(os.close, fd)
                pinned.append(Path(f"/proc/self/fd/{fd}") / path.name)
            yield pinned[0] if len(pinned) == 1 else pinned

    @staticmethod
    def _move_into(src_at: Path, dst_at: Path, *, replace: bool = False) -> None:
        """The last step of a move between pinned folders. Whatever stands under the new name by now, a link or a file that came
        after the check, is neither followed nor written over; `replace` is for the one file that was checked and kept a copy of."""
        def put(source: Path) -> None:
            if replace:
                if dst_at.is_symlink() or not dst_at.is_file():
                    raise PolicyError("Hedef bu sırada değişti; taşıma yapılmadı.")
                os.replace(source, dst_at)
                return
            if _rename_new(source, dst_at):
                return
            # The file system cannot promise it in one step (FUSE, some network shares): the closest there is.
            if os.path.lexists(dst_at):
                raise FileExistsError(errno.EEXIST, "", str(dst_at))
            os.rename(source, dst_at)
        try:
            try:
                put(src_at)
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
                # Another file system: all of it arrives under a name of our own first, and only then takes the asked one.
                staged = dst_at.with_name(f".jarvis-move-{uuid.uuid4().hex}")
                shutil.move(str(src_at), str(staged))
                try:
                    put(staged)
                except BaseException as exc:
                    if os.path.lexists(src_at):  # the old place is taken as well: nothing there is written over either
                        kept = staged.with_name(f"Yaver-taşınan-{uuid.uuid4().hex[:6]}-{dst_at.name}")
                        os.rename(staged, kept)
                        raise PolicyError(f"Taşıma yarıda kaldı: eski ve yeni yerde bu sırada başka bir öge oluştu. Dosyan hedef klasörde “{kept.name}” adıyla duruyor.") from exc
                    shutil.move(str(staged), str(src_at))
                    raise
        except FileExistsError as exc:
            raise PolicyError(f"Hedefte bu sırada {dst_at.name} oluştu; üzerine yazılmadı, taşıma yapılmadı.") from exc

    def _make_folder(self, path: Path) -> None:
        """mkdir -p that does not follow a folder replaced by a link after the check. The last one must be new."""
        there = path.parent
        while not there.is_dir():
            there = there.parent
        try:
            fd = self._directory_fd(there)
        except OSError as exc:
            raise PolicyError("Denetlenen klasör bu sırada değişti; işlem yapılmadı.") from exc
        try:
            names = path.relative_to(there).parts
            for at, name in enumerate(names):
                try:
                    os.mkdir(name, dir_fd=fd)
                except FileExistsError:
                    if at == len(names) - 1:
                        raise
                below = os.open(name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = below
        except OSError as exc:
            raise PolicyError(f"Klasör oluşturulamadı: {exc.strerror}") from exc
        finally:
            os.close(fd)

    @staticmethod
    def _open_regular(pinned: Path):
        """The file itself for reading; a link or special file put in its place is refused."""
        try:
            fp = os.fdopen(os.open(pinned, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb")
        except OSError as exc:
            raise PolicyError("Denetlenen dosya bu sırada değişti veya okunamıyor; işlem yapılmadı.") from exc
        if not stat.S_ISREG(os.fstat(fp.fileno()).st_mode):
            fp.close()
            raise PolicyError("Yalnız normal dosyalar okunur.")
        return fp

    @staticmethod
    def _directory_fd(path: Path) -> int:
        flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(path.anchor, flags)
        try:
            for part in path.parts[1:]:
                opened = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = opened
            return fd
        except BaseException:
            os.close(fd)
            raise

    def _publish_new_file(self, dst: Path, data: bytes, *, cancel_event=None) -> dict[str, Any]:
        # Pin the parent descriptor until the exclusive link and final read-back complete.
        with ExitStack() as stack:
            parent = self._directory_fd(dst.parent)
            stack.callback(os.close, parent)
            if cancel_event and cancel_event.is_set():
                raise PolicyError("Dışa aktarma iptal edildi.")
            staged = ".jarvis-export-" + uuid.uuid4().hex
            fd = os.open(staged, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            stack.callback(os.unlink, staged, dir_fd=parent)
            with os.fdopen(fd, "w+b") as fp:
                fp.write(data)
                fp.flush()
                fp.seek(0)
                if fp.read(len(data) + 1) != data:
                    raise PolicyError("Dosya içeriği diskten doğrulanamadı.")
            if cancel_event and cancel_event.is_set():
                raise PolicyError("Dışa aktarma iptal edildi.")
            pinned = os.fstat(parent)
            if not os.path.samestat(pinned, dst.parent.stat(follow_symlinks=False)):
                raise PolicyError("Onaylanan hedef klasör değişti; dosya yazılmadı.")
            try:
                os.link(staged, dst.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
            except FileExistsError:
                raise PolicyError("Hedef zaten var; var olan dosyaya dokunulmadı. Yeni dosya adı ver.") from None
            final_fd = os.open(dst.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(final_fd, "rb") as fp:
                final = os.fstat(fp.fileno())
                verified = (stat.S_ISREG(final.st_mode) and fp.read(len(data) + 1) == data
                            and os.path.samestat(final, dst.stat(follow_symlinks=False)))
        return {
            "ok": verified, "verified": verified, "require_verified": True,
            "created_path": str(dst), "size": len(data), "content_sha256": hashlib.sha256(data).hexdigest(),
            "summary": (f"Belge {dst} konumuna kaydedildi ve içeriği doğrulandı."
                        if verified else "Dışa aktarılan belgenin içeriği doğrulanamadı."),
        }

    def analyze_cleanup(
        self,
        directory: str = ".",
        *,
        max_files: int = 500,
        max_depth: int = 4,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        """Read-only provenance, timestamp, dependency, duplicate-hash, and stale-artifact analysis.

        NEVER deletes or modifies any file. Goes beyond caches/orphan packages to inspect
        home/workspace directories and subdirectories using:
          - Provenance (Git tracking status, autostart/systemd/desktop/shell references)
          - Timestamps / age (`mtime_iso`, `age_days`)
          - Cross-file dependencies (imports, filename references)
          - Exact SHA-256 duplicates and abandoned test/smoke/debug artifacts

        Classifies items with concrete evidence into:
          - `safe_to_trash_candidates`
          - `keep_protected`
          - `needs_review`
        """
        import hashlib
        import re
        from datetime import datetime, timezone
        from ..safety_constitution import _CREDENTIAL_PATH_RE
        boundary = (root_override or self.root).resolve()
        base = self.resolve_safe_path(directory, must_exist=True, allow_dir=True, root_override=boundary)
        if not base.is_dir():
            raise PolicyError(f"Klasör bulunamadı: {directory}")

        now_ts = time.time()
        cache_dir_names = frozenset({
            "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
            ".tox", ".nox", ".cache", "node_modules", ".parcel-cache",
        })
        text_exts = frozenset({
            ".py", ".js", ".ts", ".jsx", ".tsx", ".json", ".yaml", ".yml", ".toml",
            ".ini", ".cfg", ".md", ".txt", ".html", ".css", ".qml", ".sh", ".sql",
            ".log", ".out", ".csv",
        })
        personal_exts = frozenset({".md", ".pdf", ".docx", ".odt", ".xlsx", ".csv", ".txt", ".png", ".jpg", ".jpeg", ".mp4", ".mp3"})
        skip_dirs = frozenset({".git", ".hg", ".svn", ".venv", "venv", ".jarvis_trash"})
        # Standard top-level home folders whose contents we scan for abandoned test artifacts
        # without ever recommending the folder itself for deletion.
        protected_home_dirs = frozenset({
            "Desktop", "Masaüstü", "Documents", "Belgeler", "Downloads", "İndirilenler",
            "Pictures", "Resimler", "Videos", "Videolar", "Music", "Müzik",
            "Projects", "Projeler", "Public", "Templates", "Şablonlar",
        })
        test_name_re = re.compile(
            r"(?:^|[_.\-/])(?:test|smoke|duman|tmp|temp|deneme|scratch|debug|probe|fixture|gecici)(?:[_.\-0-9]|$)",
            re.IGNORECASE,
        )
        test_dir_name_re = re.compile(
            r"^(?:tmp[_-]?test|test[_-]?(?:out|output|tmp|dir|run|artifact)|smoke[_-]|deneme[_-]|jarvis[_-]?test|scratch[_-])",
            re.IGNORECASE,
        )

        # 0. Collect Git tracked files (provenance) if base is inside a Git repo
        git_tracked_rel: set[str] = set()
        in_git_repo = False
        try:
            git_probe = subprocess.run(
                ["git", "-C", str(base), "rev-parse", "--show-toplevel"],
                capture_output=True, text=True, timeout=2.5, check=False,
            )
            if git_probe.returncode == 0 and git_probe.stdout.strip():
                in_git_repo = True
                ls_proc = subprocess.run(
                    ["git", "-C", str(base), "ls-files"],
                    capture_output=True, text=True, timeout=3.0, check=False,
                )
                if ls_proc.returncode == 0:
                    git_tracked_rel = {ln.strip() for ln in ls_proc.stdout.splitlines() if ln.strip()}
        except Exception:
            pass

        # 0b. Collect external system/session dependency references (autostart, desktop entries, systemd user units, shell rc)
        system_ref_blobs: dict[str, str] = {}
        try:
            home_dir = Path.home().resolve()
            if base == home_dir or str(base).startswith(str(home_dir) + "/"):
                ref_sources: list[Path] = []
                for ref_dir in (
                    home_dir / ".config" / "autostart",
                    home_dir / ".local" / "share" / "applications",
                    home_dir / ".config" / "systemd" / "user",
                ):
                    if ref_dir.is_dir():
                        for p in sorted(ref_dir.iterdir())[:80]:
                            if p.is_file() and p.suffix.lower() in (".desktop", ".service", ".timer"):
                                ref_sources.append(p)
                for rc_name in (".bashrc", ".zshrc", ".profile"):
                    rc_p = home_dir / rc_name
                    if rc_p.is_file():
                        ref_sources.append(rc_p)
                for rp in ref_sources:
                    try:
                        if rp.stat().st_size <= 64 * 1024:
                            system_ref_blobs[f"system:{rp.name}"] = rp.read_text(encoding="utf-8", errors="ignore")
                    except OSError:
                        pass
        except Exception:
            pass

        # 1. Bounded traversal (skip symlinks, .git, credential files, hidden dirs at home root except cache dirs)
        all_files: list[Path] = []
        all_dirs: list[Path] = []
        top_entries: list[Path] = []
        try:
            top_entries = sorted(base.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            raise PolicyError(f"Klasör okunamadı: {exc}") from None

        is_home_root = base == Path.home().resolve()

        def _walk(cur: Path, depth: int) -> None:
            if depth > max_depth or len(all_files) >= max_files:
                return
            try:
                children = sorted(cur.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                return
            for ch in children:
                if len(all_files) >= max_files:
                    break
                if ch.is_symlink():
                    continue
                if ch.is_dir():
                    if ch.name in skip_dirs:
                        continue
                    # Avoid descending into hidden dot-dirs at home root unless known cache dirs
                    if is_home_root and ch.name.startswith(".") and ch.name not in cache_dir_names:
                        continue
                    all_dirs.append(ch)
                    if ch.name in cache_dir_names:
                        # Still count immediate files for size without blowing budget
                        try:
                            for sub in ch.rglob("*"):
                                if len(all_files) >= max_files:
                                    break
                                if sub.is_file() and not sub.is_symlink():
                                    all_files.append(sub)
                        except OSError:
                            pass
                        continue
                    _walk(ch, depth + 1)
                elif ch.is_file():
                    if is_home_root and cur == base and ch.name.startswith("."):
                        continue
                    if _CREDENTIAL_PATH_RE.search(str(ch)):
                        continue
                    all_files.append(ch)

        _walk(base, 0)

        # 2. Compute exact SHA-256 hashes (for files <= 50 MiB), timestamps & read small text files for reference graph
        hash_groups: dict[str, list[str]] = {}
        file_hashes: dict[str, str] = {}
        file_sizes: dict[str, int] = {}
        file_mtimes: dict[str, float] = {}
        text_blobs: dict[str, str] = {}
        for fp in all_files:
            rel = str(fp.relative_to(base))
            try:
                st = fp.stat()
                sz = st.st_size
                mt = st.st_mtime
            except OSError:
                continue
            file_sizes[rel] = sz
            file_mtimes[rel] = mt
            if sz <= 50 * 1024 * 1024:
                try:
                    h = hashlib.sha256()
                    with fp.open("rb") as fh:
                        while True:
                            chunk = fh.read(65536)
                            if not chunk:
                                break
                            h.update(chunk)
                    digest = h.hexdigest()[:16]
                    file_hashes[rel] = digest
                    hash_groups.setdefault(digest, []).append(rel)
                except OSError:
                    pass
            if fp.suffix.lower() in text_exts and sz <= 256 * 1024:
                try:
                    text_blobs[rel] = fp.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    pass

        duplicate_groups = [
            {"sha256_prefix": h, "files": sorted(paths), "size_bytes": file_sizes.get(paths[0], 0)}
            for h, paths in hash_groups.items()
            if len(paths) > 1
        ]

        def _age_meta(mt: float) -> tuple[float, str]:
            age_d = round(max(0.0, (now_ts - mt) / 86400.0), 2) if mt > 0 else 0.0
            iso = datetime.fromtimestamp(mt, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if mt > 0 else ""
            return age_d, iso

        def _find_references(rel: str, name: str, stem: str, full_str: str) -> list[str]:
            ref_pat = re.compile(
                rf"(?:{re.escape(name)}|\bimport\s+{re.escape(stem)}\b|\bfrom\s+{re.escape(stem)}\s+import\b|"
                rf"require\(['\"][^'\"]*{re.escape(stem)}['\"]\))"
            )
            refs = [
                other for other, content in text_blobs.items()
                if other != rel and ref_pat.search(content)
            ]
            for sys_src, content in system_ref_blobs.items():
                if name in content or full_str in content:
                    refs.append(sys_src)
            return sorted(set(refs))

        def _is_abandoned_test_artifact(
            rel: str, name: str, ext: str, body: str, age_days: float,
            referenced_by: list[str], is_tracked: bool,
        ) -> tuple[bool, str]:
            if referenced_by or is_tracked:
                return False, ""
            low = name.lower()
            rel_low = rel.lower()
            has_test_name = bool(test_name_re.search(low))
            in_test_dir = any(test_dir_name_re.search(part) for part in Path(rel).parts[:-1])
            # 1. Disposable Python/Shell test/smoke scripts
            if ext == ".py" and (has_test_name or in_test_dir):
                has_test_code = (
                    "assert " in body or "unittest" in body or "pytest" in body
                    or "tempfile" in body or "TemporaryDirectory" in body
                    or "TEST" in body or "smoke" in body.lower() or "deneme" in body.lower()
                )
                if has_test_code or age_days >= 1.0:
                    return True, (
                        f"Git takibinde olmayan, hiçbir modül/servis tarafından referans edilmeyen "
                        f"terk edilmiş Python test/duman betiği (yaş: {age_days:.1f} gün)."
                    )
            if ext == ".sh" and (has_test_name or in_test_dir):
                if age_days >= 0.5 or "tmp" in low or "smoke" in low or "deneme" in low or "test" in low:
                    return True, (
                        f"Git takibinde olmayan, hiçbir servis/oturum betiğince referans edilmeyen "
                        f"tek kullanımlık test/deneme kabuk betiği (yaş: {age_days:.1f} gün)."
                    )
            # 2. Abandoned test/debug logs, outputs, artifacts
            if ext in (".log", ".out") and (has_test_name or in_test_dir or age_days >= 3.0):
                return True, f"Referanssız geçici/test günlük çıktısı (yaş: {age_days:.1f} gün)."
            if ext in (".txt", ".json", ".html", ".csv", ".png", ".mp4") and (has_test_name or in_test_dir):
                # Extra guard: only mark personal-looking extensions if strongly test/smoke/tmp named or inside test dir
                if in_test_dir or re.search(r"(?:^|[_-])(?:smoke|duman|tmp|temp|deneme|jarvis_test|test_output|debug)(?:[_.\-0-9]|$)", low):
                    return True, (
                        f"Git takibinde olmayan, referanssız terk edilmiş test/deneme çıktısı "
                        f"(yaş: {age_days:.1f} gün)."
                    )
            return False, ""

        # 3. Classify entries (both top-level AND nested safe candidates!)
        safe_candidates: list[dict[str, Any]] = []
        keep_protected: list[dict[str, Any]] = []
        needs_review: list[dict[str, Any]] = []
        reclaimable_bytes = 0
        claimed_dirs: set[str] = set()

        # 3a. Classify directories (top-level + nested cache / empty / abandoned test dirs)
        for entry in top_entries:
            if entry.is_symlink() or _CREDENTIAL_PATH_RE.search(str(entry)):
                continue
            if not entry.is_dir():
                continue
            name = entry.name
            if is_home_root and name.startswith(".") and name not in cache_dir_names:
                continue
            full_str = str(entry)
            try:
                mt = entry.stat().st_mtime
            except OSError:
                mt = 0.0
            age_d, mtime_iso = _age_meta(mt)
            if name in skip_dirs:
                keep_protected.append({
                    "path": name, "full_path": full_str, "kind": "dir",
                    "age_days": age_d, "mtime_iso": mtime_iso,
                    "reason_tr": "Sürüm kontrolü veya sanal ortam dizini; korunmalıdır.",
                })
                continue
            dir_files = [f for f in all_files if str(f.relative_to(base)).startswith(name + "/")]
            dir_bytes = sum(file_sizes.get(str(f.relative_to(base)), 0) for f in dir_files)
            try:
                is_empty = not any(entry.iterdir())
            except OSError:
                is_empty = False
            if name in cache_dir_names:
                claimed_dirs.add(name)
                reclaimable_bytes += dir_bytes
                safe_candidates.append({
                    "path": name, "full_path": full_str, "kind": "dir", "size_bytes": dir_bytes,
                    "age_days": age_d, "mtime_iso": mtime_iso, "git_tracked": False,
                    "category": "regenerable_cache", "provenance": "build_or_runtime_cache",
                    "reason_tr": f"Yeniden üretilebilir derleme/bayt kodu önbelleği ({len(dir_files)} dosya).",
                })
            elif is_empty and name not in protected_home_dirs:
                claimed_dirs.add(name)
                safe_candidates.append({
                    "path": name, "full_path": full_str, "kind": "dir", "size_bytes": 0,
                    "age_days": age_d, "mtime_iso": mtime_iso, "git_tracked": False,
                    "category": "empty_dir", "provenance": "empty_directory",
                    "reason_tr": "İçinde hiç dosya bulunmayan boş klasör.",
                })
            elif test_dir_name_re.search(name) and name not in protected_home_dirs and not (entry / ".git").exists():
                dir_tracked = any(str(f.relative_to(base)) in git_tracked_rel for f in dir_files)
                dir_refs = _find_references(name, name, name, full_str)
                if not dir_tracked and not dir_refs:
                    claimed_dirs.add(name)
                    reclaimable_bytes += dir_bytes
                    safe_candidates.append({
                        "path": name, "full_path": full_str, "kind": "dir", "size_bytes": dir_bytes,
                        "age_days": age_d, "mtime_iso": mtime_iso, "git_tracked": False,
                        "category": "abandoned_test_dir", "provenance": "untracked_test_artifact_dir",
                        "reason_tr": f"Git takibinde olmayan, referanssız terk edilmiş test/deneme klasörü ({len(dir_files)} dosya, yaş: {age_d:.1f} gün).",
                    })
                    continue
                keep_protected.append({
                    "path": name, "full_path": full_str, "kind": "dir", "size_bytes": dir_bytes,
                    "age_days": age_d, "mtime_iso": mtime_iso,
                    "reason_tr": f"Aktif veya takip edilen klasör ({len(dir_files)} dosya).",
                })
            else:
                keep_protected.append({
                    "path": name, "full_path": full_str, "kind": "dir", "size_bytes": dir_bytes,
                    "age_days": age_d, "mtime_iso": mtime_iso,
                    "reason_tr": f"Aktif içerik barındıran klasör ({len(dir_files)} dosya).",
                })

        # 3b. Also surface nested regenerable caches & abandoned test dirs inside subdirectories
        for d in all_dirs:
            rel_d = str(d.relative_to(base))
            if "/" not in rel_d:
                continue  # already handled in top_entries
            if any(rel_d.startswith(cd + "/") or rel_d == cd for cd in claimed_dirs):
                continue
            dname = d.name
            if dname in cache_dir_names:
                d_files = [f for f in all_files if str(f.relative_to(base)).startswith(rel_d + "/")]
                d_bytes = sum(file_sizes.get(str(f.relative_to(base)), 0) for f in d_files)
                age_d, mtime_iso = _age_meta(d.stat().st_mtime if d.exists() else 0.0)
                claimed_dirs.add(rel_d)
                reclaimable_bytes += d_bytes
                safe_candidates.append({
                    "path": rel_d, "full_path": str(d), "kind": "dir", "size_bytes": d_bytes,
                    "age_days": age_d, "mtime_iso": mtime_iso, "git_tracked": False,
                    "category": "regenerable_cache", "provenance": "nested_cache",
                    "reason_tr": f"Alt klasördeki yeniden üretilebilir önbellek ({len(d_files)} dosya).",
                })
            elif test_dir_name_re.search(dname) and not (d / ".git").exists():
                d_files = [f for f in all_files if str(f.relative_to(base)).startswith(rel_d + "/")]
                d_bytes = sum(file_sizes.get(str(f.relative_to(base)), 0) for f in d_files)
                dir_tracked = any(str(f.relative_to(base)) in git_tracked_rel for f in d_files)
                dir_refs = _find_references(rel_d, dname, dname, str(d))
                if not dir_tracked and not dir_refs:
                    age_d, mtime_iso = _age_meta(d.stat().st_mtime if d.exists() else 0.0)
                    claimed_dirs.add(rel_d)
                    reclaimable_bytes += d_bytes
                    safe_candidates.append({
                        "path": rel_d, "full_path": str(d), "kind": "dir", "size_bytes": d_bytes,
                        "age_days": age_d, "mtime_iso": mtime_iso, "git_tracked": False,
                        "category": "abandoned_test_dir", "provenance": "nested_untracked_test_dir",
                        "reason_tr": f"Alt klasördeki referanssız terk edilmiş test/deneme klasörü ({len(d_files)} dosya, yaş: {age_d:.1f} gün).",
                    })

        # 3c. Classify files (top-level files -> full classification; nested files -> surface safe candidates!)
        for fp in all_files:
            rel = str(fp.relative_to(base))
            if any(rel.startswith(cd + "/") for cd in claimed_dirs):
                continue
            is_top = "/" not in rel
            name = fp.name
            full_str = str(fp)
            sz = file_sizes.get(rel, 0)
            mt = file_mtimes.get(rel, 0.0)
            age_d, mtime_iso = _age_meta(mt)
            digest = file_hashes.get(rel, "")
            stem = fp.stem
            low = name.lower()
            ext = fp.suffix.lower()
            body = text_blobs.get(rel, "")
            is_tracked = rel in git_tracked_rel
            referenced_by = _find_references(rel, name, stem, full_str)

            # Exact SHA-256 duplicate check
            same_hash = sorted(hash_groups.get(digest, [])) if digest else []
            dup_others = [p for p in same_hash if p != rel]
            looks_like_backup_copy = bool(re.search(r"(?:copy|kopya|yedek|backup|bak|old|eski|tmp|temp)", low))
            canonical_name = sorted(
                same_hash,
                key=lambda x: (
                    x not in git_tracked_rel,
                    bool(re.search(r"(?:copy|kopya|yedek|backup|bak|old|eski|tmp|temp)", x.lower())),
                    len(x),
                    x,
                ),
            )[0] if same_hash else rel
            is_redundant_dup = bool(dup_others and (looks_like_backup_copy or rel != canonical_name) and not referenced_by and not is_tracked)

            is_abandoned_test, test_reason = _is_abandoned_test_artifact(
                rel, name, ext, body, age_d, referenced_by, is_tracked,
            )

            common_meta = {
                "path": rel,
                "full_path": full_str,
                "kind": "file",
                "size_bytes": sz,
                "sha256_prefix": digest,
                "age_days": age_d,
                "mtime_iso": mtime_iso,
                "git_tracked": is_tracked,
                "referenced_by": referenced_by[:8],
            }

            if ext in (".pyc", ".pyo", ".tmp", ".bak", ".swp") and not is_tracked:
                reclaimable_bytes += sz
                safe_candidates.append({
                    **common_meta,
                    "category": "temp_or_cache",
                    "provenance": "temp_or_bytecode_file",
                    "reason_tr": f"Geçici veya yeniden üretilebilir önbellek dosyası (yaş: {age_d:.1f} gün).",
                })
            elif is_redundant_dup:
                reclaimable_bytes += sz
                safe_candidates.append({
                    **common_meta,
                    "category": "exact_duplicate",
                    "duplicate_of": canonical_name,
                    "provenance": "untracked_exact_duplicate",
                    "reason_tr": f"'{canonical_name}' ile birebir aynı SHA-256 içeriğine sahip ({digest}), hiçbir yerde referans edilmeyen yedek kopya.",
                })
            elif is_abandoned_test:
                reclaimable_bytes += sz
                safe_candidates.append({
                    **common_meta,
                    "category": "disposable_test_script" if ext in (".py", ".sh") else "abandoned_test_artifact",
                    "provenance": "untracked_unreferenced_test_artifact",
                    "reason_tr": test_reason,
                })
            elif not is_top:
                # Nested protected/normal files don't need to bloat keep_protected/needs_review
                continue
            elif referenced_by:
                keep_protected.append({
                    **common_meta,
                    "provenance": "referenced_dependency",
                    "reason_tr": f"Aktif proje veya sistem referansı var ({', '.join(referenced_by[:4])}); korunmalıdır.",
                })
            elif is_tracked:
                keep_protected.append({
                    **common_meta,
                    "provenance": "git_tracked",
                    "reason_tr": "Git sürüm takibindeki dosya; korunmalıdır.",
                })
            elif ext in (".sqlite", ".sqlite3", ".db", ".json", ".yaml", ".yml", ".toml", ".ini"):
                keep_protected.append({
                    **common_meta,
                    "provenance": "config_or_database",
                    "reason_tr": "Veritabanı veya yapılandırma dosyası; korunmalıdır.",
                })
            elif ext in personal_exts:
                keep_protected.append({
                    **common_meta,
                    "provenance": "personal_document_or_media",
                    "reason_tr": "Kişisel belge/not veya medya dosyası; korunmalıdır.",
                })
            elif ext in (".py", ".js", ".ts", ".html", ".qml", ".sh"):
                keep_protected.append({
                    **common_meta,
                    "provenance": "active_source",
                    "reason_tr": "Aktif kaynak/uygulama dosyası; korunmalıdır.",
                })
            else:
                needs_review.append({
                    **common_meta,
                    "provenance": "unclassified_unreferenced",
                    "reason_tr": f"Referans veya kesin kopya kanıtı yok (yaş: {age_d:.1f} gün); silmeden önce kullanıcı incelemesi gerekir.",
                })

        candidate_paths = [str(item.get("full_path") or item.get("path") or "") for item in safe_candidates[:25]]
        cand_preview = ", ".join(str(item.get("path") or "") for item in safe_candidates[:8])
        if len(safe_candidates) > 8:
            cand_preview += f" (+{len(safe_candidates) - 8} daha)"
        return {
            "ok": True,
            "verified": True,
            "read_only": True,
            "directory": str(base),
            "in_git_repo": in_git_repo,
            "scanned_files": len(all_files),
            "reclaimable_bytes": reclaimable_bytes,
            "duplicate_groups": duplicate_groups[:20],
            "candidate_paths": candidate_paths,
            "safe_to_trash_candidates": safe_candidates,
            "keep_protected": keep_protected,
            "needs_review": needs_review,
            "summary": (
                f"Salt okunur temizlik analizi tamamlandı ({base}, {len(all_files)} dosya): "
                f"{len(safe_candidates)} güvenli temizlik adayı ({reclaimable_bytes} B)"
                + (f" [{cand_preview}]" if cand_preview else "")
                + f", {len(keep_protected)} korunması gereken öğe, {len(needs_review)} inceleme gerektiren öğe. Hiçbir dosya silinmedi."
            ),
        }

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        def _root(ctx):
            return self._effective_root(ctx)

        specs = [
            CapabilitySpec(
                name="files.find",
                title_tr="Dosya ve klasör ara",
                description_tr="Çalışma alanında veya ev dizininde ad/uzantıya göre görünür dosya ve klasörleri arar.",
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                max_retries=1,
                input_schema={
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string", "minLength": 1, "maxLength": 120},
                        "directory": {"type": "string", "maxLength": 400},
                        "max_results": {"type": "integer", "minimum": 1, "maximum": 40},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.find_files(
                    p["query"],
                    directory=p.get("directory", ""),
                    max_results=p.get("max_results", MAX_FIND_RESULTS),
                    root_override=_root(ctx),
                    cancel_event=h.cancel_event,
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.list",
                title_tr="Klasör içeriğini listele (çekim tarihi)",
                description_tr="Belirtilen klasördeki görünür dosya ve alt klasörleri listeler (`recursive=true` ile 3 düzeye kadar tüm proje ağacını tek adımda görür).",
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                max_retries=1,
                input_schema={
                    "type": "object",
                    "properties": {
                        "directory": {"type": "string", "maxLength": 400},
                        "recursive": {"type": "boolean"},
                        "max_depth": {"type": "integer", "minimum": 1, "maximum": 4},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.list_directory(
                    p.get("directory", ""),
                    recursive=bool(p.get("recursive", False)),
                    max_depth=int(p.get("max_depth", 3)),
                    root_override=_root(ctx),
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.stat",
                title_tr="Dosya/klasör bilgisi incele",
                description_tr="Dosya veya klasörün boyut, tür, izin ve değişiklik zamanını okur.",
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 400}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_metadata(p["path"], root_override=_root(ctx)),
                source="files",
            ),
            CapabilitySpec(
                name="files.checksum",
                title_tr="Dosyanın SHA-256 özetini hesapla",
                description_tr=(
                    "Bir dosyanın SHA-256 özetini (sağlama toplamı) hesaplar ve `expected` verilirse onunla karşılaştırır. Yalnız okur; dosyayı "
                    "değiştirmez, açmaz, çalıştırmaz. `expected`: kullanıcının verdiği ya da üreticinin resmî sayfasında okunan özet veya "
                    "SHA256SUMS satırları; tahmin etme, yoksa boş bırak. Eşleşme dosyanın güvenilir olduğu anlamına gelmez, böyle söyleme."
                ),
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=600.0,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 400},
                                   "expected": {"type": "string", "maxLength": 20000}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.checksum(p["path"], str(p.get("expected") or ""), root_override=_root(ctx),
                                                        cancel_event=getattr(h, "cancel_event", None)),
                source="files",
            ),
            CapabilitySpec(
                name="files.scan_threats",
                title_tr="Dosya veya klasörü zararlı yazılıma karşı tara",
                description_tr=(
                    "Verilen dosya ya da klasörü Muhafız'ın yerel motorlarıyla güvenlik/virüs taramasından geçirir. Salt "
                    "okunurdur; karantinaya almaz, silmez. Kullanılan motorları ve şüpheli dosyaları döndürür."
                ),
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 400}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.scan_threats(p["path"], root_override=_root(ctx), cancel_event=h.cancel_event),
                source="files",
            ),
            CapabilitySpec(
                name="files.size",
                title_tr="Dosya veya klasör boyutunu hesapla",
                description_tr=(
                    "Bir dosya ya da klasörün diskte kapladığı toplam alanı güvenli metadata (stat) yöntemiyle hesaplar. "
                    "Root modunda gizli alt klasörler (.venv, .git, .cache vb.) dosya içeriği okunmadan boyuta dahil edilir; "
                    "kimlik/parola depoları (.ssh, .gnupg vb.) korunur. En büyük alt klasör özetini de döndürür."
                ),
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "include_hidden": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.calculate_size(
                    p["path"],
                    include_hidden=(
                        bool(p["include_hidden"])
                        if "include_hidden" in p
                        else (str(ctx.get("mode", "")).lower() == "root" or getattr(ctx.get("mode"), "value", "") == "Root")
                    ),
                    root_override=_root(ctx),
                    cancel_event=h.cancel_event,
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.read_text",
                title_tr="Metin dosyasını oku",
                description_tr="Desteklenen düz metin dosyalarının içeriğini güvenilmeyen veri sınırıyla okur.",
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "max_bytes": {"type": "integer", "minimum": 64, "maximum": MAX_TEXT_READ_BYTES},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.read_text_file(
                    p["path"], max_bytes=p.get("max_bytes", MAX_TEXT_READ_BYTES), root_override=_root(ctx)
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.mkdir",
                title_tr="Yeni klasör oluştur",
                description_tr="İzinli alanda çakışma korumalı yeni klasör oluşturur.",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "parents": {"type": "boolean"},
                        "expected_parent": {"type": "string", "maxLength": 400},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.create_directory(
                    p["path"],
                    parents=bool(p.get("parents", False)),
                    expected_parent=str(p.get("expected_parent", "")),
                    root_override=_root(ctx),
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.write_text",
                title_tr="Metin dosyası oluştur",
                description_tr="İzinli alanda yeni metin dosyası oluşturur; mevcut dosyanın üzerine sessizce yazmaz.",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "content": {"type": "string", "maxLength": MAX_TEXT_WRITE_BYTES},
                        "overwrite": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.create_text_file(
                    p["path"], p.get("content", ""), overwrite=bool(p.get("overwrite", False)), root_override=_root(ctx),
                    conversation_id=ctx.get("conversation_id", ""),
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.revise_created_text",
                title_tr="Bu konuşmada oluşturulan metin dosyasını düzelt",
                description_tr="Yalnız bu konuşmada Yaver'in yeni oluşturduğu ve dışarıdan değişmemiş dosyayı güncel SHA-256 ile düzeltir.",
                category="files", risk=RiskLevel.LOW, read_only=False, reversible=True,
                input_schema={
                    "type": "object", "required": ["path", "content", "expected_sha256"],
                    "properties": {
                        "path": {"type": "string", "maxLength": 400},
                        "content": {"type": "string", "maxLength": MAX_TEXT_WRITE_BYTES},
                        "expected_sha256": {"type": "string", "pattern": "[0-9a-f]{64}"},
                    }, "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.revise_created_text(
                    p["path"], p["content"], p["expected_sha256"],
                    conversation_id=ctx.get("conversation_id", ""), root_override=_root(ctx),
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.patch_text",
                title_tr="Metin dosyasında hedefli değişiklik uygula",
                description_tr="Mevcut bir metin/yapılandırma/betik dosyasında yalnızca belirtilen eski parçayı yenisiyle değiştirip doğrular.",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["path", "old_text", "new_text"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 400},
                        "old_text": {"type": "string", "minLength": 1, "maxLength": 8000},
                        "new_text": {"type": "string", "maxLength": 8000},
                        "replace_all": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.patch_text_file(
                    p["path"],
                    p["old_text"],
                    p["new_text"],
                    replace_all=bool(p.get("replace_all", False)),
                    root_override=_root(ctx),
                    conversation_id=ctx.get("conversation_id", ""),
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.user_folders",
                title_tr="İzin istenebilen XDG belge hedeflerini göster",
                description_tr="Dosya içeriğine erişmeden gerçek Masaüstü ve Belgeler klasör yollarını döndürür. Kaydetmeye yetki vermez.",
                category="files", risk=RiskLevel.READ_ONLY, read_only=True, idempotent=True,
                input_schema={"type": "object", "additionalProperties": False},
                handler=lambda p, ctx, h: self.user_folders(),
                source="files",
            ),
            CapabilitySpec(
                name="web.download_file",
                title_tr="Kamusal bağlantıdan dosya indir",
                description_tr="Genel HTTPS bağlantısından en fazla 16 MiB indirir. Yalnızca izinli alanda yeni dosya oluşturur ve baytları doğrular. Dosyayı çalıştırmaz.",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                idempotent=False,
                timeout_s=40.0,
                input_schema={
                    "type": "object",
                    "required": ["url", "destination"],
                    "properties": {
                        "url": {"type": "string", "minLength": 1, "maxLength": 2048},
                        "destination": {"type": "string", "minLength": 1, "maxLength": 400},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.download_file(
                    p["url"], p["destination"], root_override=_root(ctx), cancel_event=h.cancel_event,
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.export_to_user_folder",
                title_tr="Belgeyi Masaüstü veya Belgeler'e kaydet",
                description_tr="Çalışma alanındaki belgeyi XDG Masaüstü ya da Belgeler klasöründeki tam, mutlak hedefe kopyalar. Tam hedef için ayrı Yaver onayı gerekir. Var olan dosyanın üzerine yazmaz ve kaydedilen baytları doğrular.",
                category="files",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object", "required": ["source", "destination"],
                    "properties": {
                        "source": {"type": "string", "maxLength": 500},
                        "destination": {"type": "string", "pattern": "/.{1,499}"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.export_to_user_folder(
                    p["source"], p["destination"], root_override=_root(ctx), cancel_event=h.cancel_event,
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.copy",
                title_tr="Dosya kopyala",
                description_tr="Dosyayı çakışma koruması ve bütünlük doğrulamasıyla kopyalar.",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["source", "destination"],
                    "properties": {
                        "source": {"type": "string", "minLength": 1, "maxLength": 400},
                        "destination": {"type": "string", "minLength": 1, "maxLength": 400},
                        "overwrite": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.copy_file(
                    p["source"], p["destination"], overwrite=bool(p.get("overwrite", False)), root_override=_root(ctx)
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.move",
                title_tr="Dosya veya klasör taşı",
                description_tr="Dosya veya klasörü çakışma korumalı olarak taşır.",
                category="files",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["source", "destination"],
                    "properties": {
                        "source": {"type": "string", "minLength": 1, "maxLength": 400},
                        "destination": {"type": "string", "minLength": 1, "maxLength": 400},
                        "overwrite": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.move_file(
                    p["source"], p["destination"], overwrite=bool(p.get("overwrite", False)), root_override=_root(ctx)
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.rename",
                title_tr="Dosya veya klasörü yeniden adlandır",
                description_tr="Aynı klasör içinde çakışma korumalı yeniden adlandırma yapar.",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["source", "new_name"],
                    "properties": {
                        "source": {"type": "string", "minLength": 1, "maxLength": 400},
                        "new_name": {"type": "string", "minLength": 1, "maxLength": 200},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.rename_file(
                    p["source"], p["new_name"], root_override=_root(ctx)
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.organize",
                title_tr="Klasördeki dosyaları türlerine göre düzenle",
                description_tr="Dosyaları uzantılarına göre alt klasörlere (Belgeler, Görseller, Kod vb.) taşır.",
                category="files",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["directory"],
                    "properties": {
                        "directory": {"type": "string", "minLength": 1, "maxLength": 400},
                        "dry_run": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.organize_directory(
                    p["directory"], dry_run=bool(p.get("dry_run", False)), root_override=_root(ctx)
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.restore_trashed",
                title_tr="Geri al: silineni/önceki sürümü getir",
                description_tr="Çöpe taşınanı özgün yerine, değiştirilen dosyayı önceki sürümüne getirir; şimdiki sürüm de yedeklenir.",
                category="files",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["paths"],
                    "properties": {
                        "paths": {
                            "type": "array",
                            "items": {"type": "string", "minLength": 1, "maxLength": 400},
                            "minItems": 1,
                            "maxItems": 25,
                        },
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.restore_trashed(list(p["paths"]), root_override=_root(ctx)),
                source="files",
            ),
            CapabilitySpec(
                name="files.trash_batch",
                title_tr="Birden çok dosya/klasörü çöpe taşı",
                description_tr="Kullanıcının tek bir onayıyla en fazla 25 dosya veya klasörü geri alınabilir biçimde çöp kutusuna taşır; kalıcı silme yapmaz.",
                category="files",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["paths"],
                    "properties": {
                        "paths": {
                            "type": "array",
                            "items": {"type": "string", "minLength": 1, "maxLength": 400},
                            "minItems": 1,
                            "maxItems": 25,
                        },
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.trash_batch(list(p["paths"]), root_override=_root(ctx)),
                source="files",
            ),
            CapabilitySpec(
                name="files.trash",
                title_tr="Dosya veya klasörü çöp kutusuna taşı",
                description_tr="Kalıcı silme yerine geri alınabilir çöp kutusuna taşır.",
                category="files",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 400}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.trash_item(p["path"], root_override=_root(ctx)),
                source="files",
            ),
            CapabilitySpec(
                name="files.search_text",
                title_tr="Dosyaların içinde metin ara",
                description_tr=(
                    "İzin verilen çalışma alanı veya alt klasördeki metin/kod/belge dosyalarının içeriğinde "
                    "hızlı, sınırlı metin araması yapar; eşleşen dosya yolu, satır numarası ve bağlam özetini döndürür."
                ),
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["query"],
                    "properties": {
                        "query": {"type": "string", "minLength": 1, "maxLength": 200},
                        "directory": {"type": "string", "maxLength": 400},
                        "glob": {"type": "string", "maxLength": 80},
                        "case_sensitive": {"type": "boolean"},
                        "context_lines": {"type": "integer", "minimum": 0, "maximum": 20},
                        "max_matches": {"type": "integer", "minimum": 1, "maximum": 100},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.search_text(
                    p["query"],
                    directory=str(p.get("directory") or "."),
                    glob=str(p.get("glob") or ""),
                    case_sensitive=bool(p.get("case_sensitive", False)),
                    context_lines=int(p.get("context_lines", 2)),
                    max_matches=int(p.get("max_matches", 40)),
                    root_override=_root(ctx),
                ),
                source="files",
            ),
            CapabilitySpec(
                name="files.analyze_cleanup",
                title_tr="Gereksiz, yinelenen ve artık dosyaları kanıtla analiz et",
                description_tr=(
                    "Klasördeki dosyaları tek adımda salt okunur analiz eder: SHA-256 birebir kopyalar, "
                    "dosyalar arası referans/import bağımlılıkları, geçici test betikleri, önbellekler ve "
                    "boş klasörleri kanıtlarıyla sınıflandırır; hiçbir dosyayı silmez."
                ),
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "directory": {"type": "string", "maxLength": 400},
                        "max_files": {"type": "integer", "minimum": 10, "maximum": 1000},
                        "max_depth": {"type": "integer", "minimum": 1, "maximum": 6},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.analyze_cleanup(
                    directory=str(p.get("directory") or "."),
                    max_files=int(p.get("max_files", 500)),
                    max_depth=int(p.get("max_depth", 4)),
                    root_override=_root(ctx),
                ),
                source="files",
            ),
        ]
        for spec in specs:
            registry.register(spec, replace=True)

    def search_text(
        self,
        query: str,
        *,
        directory: str = ".",
        glob: str = "",
        case_sensitive: bool = False,
        context_lines: int = 2,
        max_matches: int = 40,
        root_override: Path | None = None,
    ) -> dict[str, Any]:
        """Bounded, privacy-safe multi-file text search inside the authorized workspace."""
        import fnmatch
        import time
        from .. import _native

        needle = str(query or "").strip()
        if not needle:
            raise PolicyError("Aranacak metin boş olamaz.")
        boundary = (root_override or self.root).resolve()
        base = self.resolve_safe_path(directory or ".", must_exist=True, allow_dir=True, root_override=boundary)
        if base.is_file():
            targets = [base]
        else:
            targets = []
        skip_dirs = {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache", ".runtime", ".dev"}
        max_hits = max(1, min(100, int(max_matches or 40)))
        ctx_n = max(0, min(20, int(context_lines if context_lines is not None else 2)))

        def _cmp(value: str) -> str:
            # Turkish capitals: "IŞIK" and "ışık", "İSTANBUL" and "istanbul" are the same word.
            return value if case_sensitive else value.replace("İ", "i").casefold().replace("ı", "i")

        needle_cmp = _cmp(needle)
        # Documents this plain-text search cannot read; the caller must not take them for "no match".
        doc_suffixes = {".pdf", ".docx", ".doc", ".odt", ".xlsx", ".xls", ".ods", ".pptx", ".ppt", ".odp", ".epub"}
        not_searched: list[str] = []
        stopped_early = False
        terms = [t for t in needle_cmp.split() if len(t) >= 2]
        matches: list[dict[str, Any]] = []
        multi_term_matches: list[dict[str, Any]] = []
        files_scanned = 0
        max_files = 600
        deadline = time.monotonic() + 2.5

        def _scan_file(fp: Path) -> None:
            nonlocal files_scanned
            if fp.is_symlink() or not fp.is_file():
                return
            if fp.name.startswith(".env") or credential(str(fp)):
                return
            if glob and not fnmatch.fnmatch(fp.name, glob):
                return
            if fp.suffix.lower() in doc_suffixes:
                not_searched.append(self.display_path(fp, boundary))
                return
            try:
                if fp.stat().st_size > 1_500_000:
                    with fp.open("rb") as fh:
                        if b"\x00" not in fh.read(4096):
                            not_searched.append(self.display_path(fp, boundary))
                    return
                with self._pinned(fp) as pinned, self._open_regular(pinned) as fh:
                    raw = fh.read()
            except (OSError, PolicyError):
                return
            if b"\x00" in raw[:4096]:
                return  # skip binary files
            files_scanned += 1
            held = None if case_sensitive else _native.words_in_text(raw, [needle_cmp, *terms])
            if held and not held[0] and not (len(terms) >= 2 and all(held[1:])):
                return
            text = raw.decode("utf-8", errors="replace")
            rel = self.display_path(fp, boundary)
            lines = text.splitlines()
            file_matched_exact = False
            for idx, line in enumerate(lines):
                hay = _cmp(line)
                if needle_cmp in hay:
                    file_matched_exact = True
                    lo = max(0, idx - ctx_n)
                    hi = min(len(lines), idx + ctx_n + 1)
                    entry: dict[str, Any] = {
                        "path": rel,
                        "line": idx + 1,
                        "snippet": line.strip()[:220],
                    }
                    if ctx_n > 0:
                        entry["context"] = "\n".join(lines[lo:hi])[:420]
                    matches.append(entry)
                    if len(matches) >= max_hits:
                        return
            # Support multi-term queries whose terms appear on separate lines of the same file
            if not file_matched_exact and len(terms) >= 2 and len(multi_term_matches) < max_hits:
                hay_all = _cmp(text)
                if all(t in hay_all for t in terms):
                    multi_term_matches.append({
                        "path": rel,
                        "line": 1,
                        "snippet": " | ".join(ln.strip() for ln in lines[:4] if ln.strip())[:240],
                        "context": "\n".join(lines[: min(len(lines), 8)])[:420],
                    })

        if targets:
            _scan_file(targets[0])
        else:
            for cur_root, dirs, files in os.walk(base, followlinks=False):
                dirs[:] = sorted(d for d in dirs if d not in skip_dirs and not d.startswith("."))
                for fname in sorted(f for f in files if not f.startswith(".")):
                    if len(matches) >= max_hits or files_scanned >= max_files or time.monotonic() > deadline:
                        stopped_early = True
                        break
                    _scan_file(Path(cur_root) / fname)
                if len(matches) >= max_hits or files_scanned >= max_files or time.monotonic() > deadline:
                    stopped_early = True
                    break

        final_matches = matches if matches else multi_term_matches
        note = ""
        if not_searched:
            names = ", ".join(Path(n).name for n in not_searched[:6]) + (f" ve {len(not_searched) - 6} dosya daha" if len(not_searched) > 6 else "")
            note += f" İçine bakılmadı: {names}; belgeyi `documents.read_document` ile oku veya bakılmadığını yanıtta söyle."
        if stopped_early:
            note += " Arama sınırına ulaşıldı; klasörün tamamı taranmamış olabilir."
        return {
            "ok": True,
            "verified": True,
            "query": needle,
            **({"not_searched": not_searched[:20]} if not_searched else {}),
            **({"stopped_early": True} if stopped_early else {}),
            "files_scanned": files_scanned,
            "match_count": len(final_matches),
            "matches": final_matches,
            "summary": (
                f"{files_scanned} dosya tarandı; '{needle}' için {len(final_matches)} eşleşme bulundu."
                if final_matches
                else f"{files_scanned} dosya tarandı; '{needle}' için eşleşme bulunamadı."
            ) + note,
        }
