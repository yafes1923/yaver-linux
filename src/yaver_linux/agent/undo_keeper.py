"""Before a tool changes something: what was there, and the call that brings it back. Afterwards: is it really back?

The record is on the disk before the change starts, in the list the Privacy Center shows (``rollbacks/``). A tool that was cut off
in the middle is compared with the disk at the next start. No new power comes with it: every way back is a tool that already
exists, with its own checks, cards and the owner's bans, or the button in the Privacy Center.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..rollback_manager import RollbackManager
from ..security import PolicyError
from .step_journal import _alive, owner

# Tools that write one file: the parameters that may name it.
WRITES = {
    "files.write_text": ("path",), "files.revise_created_text": ("path",), "files.patch_text": ("path",),
    "files.copy": ("destination",), "files.export_to_user_folder": ("destination",), "web.download_file": ("destination",),
    "office.create_document": ("path", "pdf_path"), "office.create_presentation": ("path",), "office.create_spreadsheet": ("path",),
    "office.export_pdf": ("output_pdf",), "documents.combine_pdf": ("output_path",), "archive.create": ("archive_path",),
}
MOVES = ("files.move", "files.rename", "files.organize")
# Tools whose own store holds the state before: only the way back is noted here.
ELSEWHERE = ("admin.", "kde.")
NO_CHANGE = ("admin.rollback", "kde.undo_last_change")
# What nothing here can bring back.
FINAL = {
    "packages.execute_cleanup": ("permanent_delete", "Temizlenen önbellek ve paketler yerel kayıttan geri gelmez; gerekirse yeniden indirilir."),
    "packages.update_user_release": ("system_package", "Önceki sürüm saklanmadı; gerekirse yayın sayfasından yeniden kurulur."),
    "memory.delete_note": ("permanent_delete", "Silinen not geri gelmez."),
}
BRINGS_BACK = ("files.move", "files.rename", "files.trash", "files.trash_batch", "files.restore_trashed", "admin.rollback", "kde.undo_last_change",
               "packages.remove_user_release")
MAX_SNAPSHOT = 16 * 1024 * 1024
MAX_ENTRIES, MAX_BYTES = 200, 512 * 1024 * 1024


@dataclass
class Pending:
    capability: str
    params: dict[str, Any]
    title: str
    entries: list[str] = field(default_factory=list)
    there: set[str] = field(default_factory=set)  # stood there before, but too large to be kept here


class UndoKeeper:
    def __init__(self, profile: Path, resolve: Callable[..., Path]) -> None:
        self.profile = Path(profile)
        self.resolve = resolve
        self._manager: RollbackManager | None = None

    @property
    def manager(self) -> RollbackManager:
        if self._manager is None:
            self._manager = RollbackManager(self.profile)
        return self._manager

    def _path(self, raw: Any, root: str) -> Path | None:
        try:
            return self.resolve(str(raw), root_override=Path(root).resolve() if root else None) if str(raw or "").strip() else None
        except (PolicyError, OSError, ValueError):
            return None  # the tool itself will refuse it, or names another file in its answer

    # ---- before
    def before(self, capability: str, params: dict[str, Any], *, title: str, root: str = "") -> Pending | None:
        if params.get("preview_only") or params.get("dry_run") or params.get("check_only"):
            return None
        pending = Pending(capability, params, title)
        extra = {"owner": owner(), "tool": capability, "title_tr": title, "at_ns": time.time_ns()}
        if capability in WRITES:
            for key in WRITES[capability]:
                path = self._path(params.get(key), root)
                if path is not None and path.is_dir():
                    path = path / Path(str(params.get("source") or "")).name if params.get("source") else None
                if path is not None and path.exists() and (not path.is_file() or path.stat().st_size > MAX_SNAPSHOT):
                    pending.there.add(str(path))
                elif path is not None and not path.is_symlink():
                    pending.entries.append(self.manager.begin_change(path, extra))
        elif capability in MOVES:
            pairs = self._pairs(capability, params, root)
            if pairs:
                pending.entries.append(self.manager.begin_move(pairs, extra))
        elif capability in ("files.trash", "files.trash_batch"):
            paths = [p for raw in (params.get("paths") or [params.get("path")]) if (p := self._path(raw, root)) is not None]
            for path in paths[:25]:
                if path.exists():
                    pending.entries.append(self.manager.begin_elsewhere(
                        {**extra, "path": str(path), "undo": {"tool": "files.restore_trashed", "args": {"paths": [str(path)]}}}))
        elif capability == "packages.install_user_release":
            pending.entries.append(self.manager.begin_elsewhere(
                {**extra, "path": "", "target": str(params.get("repo") or ""), "undo": {"tool": "packages.remove_user_release", "args": {"repo": str(params.get("repo") or "")}}}))
        elif capability.startswith(ELSEWHERE) and capability not in NO_CHANGE:
            target = " ".join(str(params[k]) for k in ("unit", "name", "key", "path", "profile", "value", "action") if isinstance(params.get(k), (str, int, float)) and str(params.get(k)))
            undo = {"tool": "kde.undo_last_change", "args": {}} if capability.startswith("kde.") else {"tool": "admin.rollback", "args": {}}
            pending.entries.append(self.manager.begin_elsewhere({**extra, "path": "", "target": target[:160], "undo": undo}))
        return pending if pending.entries or capability in FINAL or capability in WRITES or capability in BRINGS_BACK else None

    def _pairs(self, capability: str, params: dict[str, Any], root: str) -> list[tuple[Path, Path]]:
        if capability == "files.organize":
            folder = self._path(params.get("directory"), root)
            if folder is None or not folder.is_dir():
                return []
            from .files import ORGANIZE_CATEGORIES
            return [(f, folder / ORGANIZE_CATEGORIES.get(f.suffix.lower(), "Diğer") / f.name) for f in sorted(folder.iterdir())
                    if f.is_file() and not f.is_symlink() and not f.name.startswith(".")][:2000]
        source = self._path(params.get("source"), root)
        if source is None or not source.exists():
            return []
        if capability == "files.rename":
            name = str(params.get("new_name") or "").strip().strip("\"'")
            if not name or "/" in name or "\\" in name or name.startswith("."):
                return []  # the tool refuses it, and nothing outside is looked at for it
            renamed = self._path(source.parent / name, root)
            return [(source, renamed)] if renamed is not None else []
        target = self._path(params.get("destination"), root)
        if target is None:
            return []
        return [(source, target / source.name if target.is_dir() else target)]

    # ---- after
    def after(self, pending: Pending, out: Any) -> None:
        data = out if isinstance(out, dict) else {}
        ok = bool(data.get("ok", True)) if isinstance(out, dict) else out is not None
        op_id = str(data.get("op_id") or "")
        for tx_id in pending.entries:
            self.manager.seal(tx_id, ok=ok, op_id=op_id)
        if ok and pending.capability in WRITES:
            self._made_elsewhere(pending, data)
        if ok and pending.capability in FINAL:
            category, reason = FINAL[pending.capability]
            self.manager.record_irreversible_action(category=category, title=pending.title, reason_tr=reason, tool=pending.capability)
        if ok and pending.capability in BRINGS_BACK:
            self.manager.note_undone(pending.capability, op_id=str(pending.params.get("op_id") or ""), scope=str(pending.params.get("scope") or ""),
                                     verified=data.get("verified") is not False, but=set(pending.entries))
        self.manager.trim(MAX_ENTRIES, MAX_BYTES)

    def _made_elsewhere(self, pending: Pending, data: dict[str, Any]) -> None:
        """A new file under a name only the answer gives (a folder was named, or a number was added)."""
        from .turn_outcome import record_produced_targets
        known = {self.manager.path_of(t) for t in pending.entries} | pending.there
        for raw in record_produced_targets(data):
            path = Path(raw)
            if raw not in known and path.is_absolute() and path.is_file() and not path.is_symlink() and not data.get("backup_path"):
                self.manager.record_made(path, {"tool": pending.capability, "title_tr": pending.title, "at_ns": time.time_ns()})

    def settle(self) -> int:
        """At the start: changes a dead process left open are compared with the disk."""
        if not (self.profile / "rollbacks").is_dir():
            return 0
        return self.manager.settle(lambda name: _alive(name) or not name)

    def changes(self, limit: int = 15) -> dict[str, Any]:
        rows, last_kde = [], True
        for item in self.manager.list_entries(limit=max(1, min(int(limit), 50))):
            row = {"id": item["tx_id"], "when": item["timestamp_utc"], "what": item["title_tr"], "where": item["path_masked"], "state": item["status_label_tr"]}
            way = item["undo"]
            exact = item["status"] == "committed" and not item.get("has_covered")
            if item["status"] == "elsewhere":
                # Only a way that can hit nothing else: a known operation, or "the last one" where this is the last one.
                kde = way.get("tool") == "kde.undo_last_change"
                cut = item["cut_off"] and not item["has_path"]
                exact = not cut and (last_kde and item["has_op"] if kde else way.get("tool") != "admin.rollback" or item["has_op"])
                last_kde = last_kde and not (kde and (cut or item["has_op"]))
            if exact:
                row["undo_with"] = way
            elif item["status"] == "committed" and item.get("has_covered"):
                row["note"] = "Bu işlem mevcut bir dosyanın üzerine yazdı; iki dosyayı birlikte geri almak için Gizlilik Merkezi geri al düğmesini kullanın."
            if item["warning_tr"]:
                row["note"] = item["warning_tr"]
            rows.append(row)
        return {"ok": True, "verified": True, "changes": rows,
                "summary": f"Yaver'in son {len(rows)} değişikliği okundu." if rows else "Yaver'in kayıtlı bir değişikliği yok."}
