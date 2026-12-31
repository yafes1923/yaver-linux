"""“Her şeyi sil”: shows what would go, and after the owner's own press deletes it while nothing of Yaver is running.

The window only counts and asks. It then closes, and this module runs in its place, in the same process but with no thread, no
connection and no open file left from before (execve). It takes the profile's lock, waits until no other program holds a file of
the profile, deletes, looks again at what is there, writes down the result and starts Yaver anew.

There is no command, no file and no tool that starts this: the order comes through an anonymous file only the window can hand over.
What is not known is not deleted but named in the result. The owner's bans stay: they go one at a time, by the owner's own press.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import fcntl
import fnmatch
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from typing import Any, Iterator

from .db_recovery import connect_readonly

RESULT, LOCK, ORDER_FD = ".wipe-result.json", ".wipe.lock", "YAVER_WIPE_FD"
WAIT_S = 20.0

# What the owner sees, in this order.
GROUPS = {
    "chats": "Sohbetler, notlar ve hafıza",
    "tasks": "Görevler, otomasyonlar, onay ve Muhafız kayıtları",
    "learning": "Öğrenilenler, beceriler ve öğrenme kayıtları",
    "knowledge": "Bilgi Merkezi'nin arama dizini (belgelerin kendisi kalır)",
    "archive": "Olay günlükleri ve kayıt arşivi",
    "undo": "Geri alma ve yedek kopyaları (eski değişiklikler artık geri alınamaz)",
    "cache": "Önbellekler ve Yaver'in tarayıcı verisi",
    "files": "Yaver'in ürettiği dosyalar ve karantina",
}
OPTIONAL = ("files",)  # may be the only copy of something the owner needs: only when ticked
KEPT = {
    "settings": "Ayarların (adın ve konumun dahil), hesapların ve izinlerin",
    "ledger": "Kullanım sayaçları (aylık ücret ve kota sınırları şaşmasın diye; içerik tutmazlar)",
    "engine": "Programın kendi parçaları, modelleri ve tehdit listesi",
}

# The first line that fits a path below the profile decides. A name ending in "/" is a folder with everything in it.
PLACES: tuple[tuple[str, str], ...] = (
    (RESULT, "engine"), (LOCK, "engine"), ("app.lock", "engine"), ("qml-cache/", "engine"), ("managed-components/", "engine"),
    ("component-updates.*", "engine"), ("app-updates/", "engine"), ("app-update-backups/", "engine"), ("venv-backups/", "engine"),
    ("guardian-feeds/", "engine"), ("actions/arch_advisories_cache.json", "engine"), ("arch_advisories_cache.json", "engine"), ("models/", "engine"), ("xdg-data/", "engine"),
    ("preferences.json", "settings"), ("setup-wizard-state.json", "settings"), ("knowledge_hub_prefs.json", "settings"),
    ("privacy-state.json", "settings"), ("mcp-servers.json", "settings"), ("agent/mcp-servers.json", "settings"), ("screen-portal/", "settings"),
    ("actions/background-scheduler.optout", "settings"), ("background-scheduler.optout", "settings"), ("personal/appearance/", "settings"),
    ("provider-quota.*", "ledger"), ("*-budget.sqlite3*", "ledger"), ("openai-api-usage.sqlite3*", "ledger"), ("chirp3-usage.sqlite3*", "ledger"),
    ("workspace/", "files"), ("agent/generated-apps/", "files"), ("actions/quarantine/", "files"), ("quarantine/", "files"),
    ("personal/memory.sqlite3*", "chats"), ("memory.sqlite3*", "chats"), ("conversations.sqlite3*", "chats"),
    ("rollbacks/", "undo"), ("agent/file-backups/", "undo"), ("file-backups/", "undo"), ("agent/admin/backups/", "undo"), ("admin/backups/", "undo"),
    ("agent/kde-undo.db*", "undo"), ("actions/config-backups/", "undo"),
    ("learning/", "learning"), ("learning.sqlite3*", "learning"), ("agent/operational-memory.db*", "learning"),
    ("knowledge_hub.sqlite3*", "knowledge"), ("knowledge/", "knowledge"),
    ("events.sqlite3*", "archive"), ("record-archive.sqlite3*", "archive"), (".record-sweep", "archive"), ("memory-diagnostics.jsonl*", "archive"),
    ("agent/admin/", "archive"), ("admin/", "archive"), ("system-events-dismissed.json", "archive"),
    ("cache/", "cache"), ("research-cache.*", "cache"), ("model-discovery-cache.json", "cache"), ("network_cache.sqlite3*", "cache"), ("agent/browser-view/", "cache"),
    ("agent/research-cache.sqlite3*", "cache"), ("smart_cache.json", "cache"), ("actions/smart_cache.json", "cache"), ("actions/pending_updates_cache.json", "cache"), ("pending_updates_cache.json", "cache"),
    ("actions/", "tasks"), ("agent/*.sqlite3*", "tasks"), ("agent/*.db*", "tasks"), ("agent/task-contracts.json", "tasks"), ("agent/created_artifacts.json", "tasks"),
    ("tasks.sqlite3*", "tasks"), ("task-context.db*", "tasks"), ("task_context.sqlite3*", "tasks"), ("guardian.sqlite3*", "tasks"), ("guardian-*", "tasks"), (".guardian-notifications.lock", "tasks"),
    ("quota-wait.json", "tasks"), ("deferred_jobs.json", "tasks"), ("workload_deferred_jobs.json", "tasks"), ("last_scheduled_briefing.json", "tasks"), ("scheduler.lock", "tasks"),
)

GUARDIAN_SETTINGS = ("enabled", "realtime_enabled", "antivirus_realtime_enabled", "notify_spoken_critical", "interval_seconds",
                     "quick_scan_schedule", "full_scan_schedule", "thresholds", "custom_thresholds", "custom_rules", "custom_rule_state")
# Rows that are the owner's settings or word, not a record: (which stay, what is cleared in them).
KEEP_ROWS: dict[str, tuple[str, str]] = {
    "owner_standing_bans": ("lifted_at = 0", "conversation_id = ''"),
    "settings": ("1", ""),  # memory and history switched on or off
    "learning_settings": ("1", ""),
    "bundled_skill_state": ("1", "success_count = 0, failure_count = 0, consecutive_failures = 0, evolved_reason_tr = ''"),
    "guardian_config": ("key IN ({})".format(",".join(f"'{k}'" for k in GUARDIAN_SETTINGS)), ""),
}


TAILS = ("-wal", "-shm", "-journal")
CHATS = tuple(f"personal/memory.sqlite3{tail}" for tail in ("", *TAILS))


class Busy(OSError):
    """Another program of Yaver still works in the profile; nothing was deleted."""


@dataclass(frozen=True)
class Place:
    path: Path
    group: str  # "" when nobody knows it
    size: int


def group_of(name: str) -> str:
    for pattern, group in PLACES:
        if name.startswith(pattern) if pattern.endswith("/") else fnmatch.fnmatchcase(name, pattern) and name.count("/") == pattern.count("/"):
            return group
    return ""


def walk(profile: Path, memory: Path | None = None) -> Iterator[Place]:
    """Every file of the profile; links are named, never followed. ``memory``: the folder of the chats when it lies elsewhere."""
    seen, closed = set(), []
    for root in (profile, *([memory] if memory is not None and memory.is_dir() and not memory.is_relative_to(profile) else [])):
        for folder, folders, files in os.walk(root, followlinks=False, onerror=None if root is not profile else lambda e: closed.append(Path(e.filename))):
            here = Path(folder)
            for name in (*files, *(d for d in folders if (here / d).is_symlink())):
                path = here / name
                rel = str(path.relative_to(root))
                if root is not profile:
                    rel = f"personal/{rel}"
                    if rel not in CHATS:
                        continue  # that folder is not Yaver's profile: only the chats in it
                try:
                    size = path.lstat().st_size
                except OSError:
                    continue
                if path not in seen:
                    seen.add(path)
                    yield Place(path, group_of(rel), size)
    for path in closed:  # nobody can say what is in it: it counts as still there
        yield Place(path, group_of(f"{path.relative_to(profile)}/x"), 0)


def _is_database(path: Path) -> bool:
    if any(path.with_name(path.name + tail).is_symlink() for tail in ("", *TAILS)):
        return False  # SQLite would write through the link
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as fh:
            return fh.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _tables(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """(name, "table" or "virtual", its SQL); the inner tables of a search index belong to the index."""
    made = dict(conn.execute("SELECT name, coalesce(sql, '') FROM sqlite_master WHERE type = 'table'"))
    return [(name, kind, made.get(name, "")) for schema, name, kind, *_ in conn.execute("PRAGMA table_list")
            if schema == "main" and kind in ("table", "virtual") and not name.startswith("sqlite_")]


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _rows(path: Path) -> tuple[int, int, int]:
    """(rows that go, rows that stay, of which bans). Reads only."""
    gone = kept = bans = 0
    with closing(connect_readonly(path, timeout=2.0)) as conn:
        for name, kind, _sql in _tables(conn):
            if kind == "virtual":
                continue  # the same words once more
            total = int(conn.execute(f"SELECT COUNT(*) FROM {_quoted(name)}").fetchone()[0])
            stay = int(conn.execute(f"SELECT COUNT(*) FROM {_quoted(name)} WHERE {KEEP_ROWS[name][0]}").fetchone()[0]) if name in KEEP_ROWS else 0
            gone, kept, bans = gone + total - stay, kept + stay, bans + (stay if name == "owner_standing_bans" else 0)
    return gone, kept, bans


def plan(profile: Path, memory: Path | None = None) -> dict[str, Any]:
    """What the owner is shown before anything happens."""
    groups = {g: {"id": g, "title": title, "optional": g in OPTIONAL, "rows": 0, "files": 0, "bytes": 0} for g, title in GROUPS.items()}
    stays = {g: 0 for g in KEPT}
    bans, unknown, unread = 0, [], []
    for place in walk(profile, memory):
        if place.group in KEPT:
            stays[place.group] += 1
        elif not place.group:
            unknown.append(str(place.path.relative_to(profile)))
        else:
            group = groups[place.group]
            group["files"] += 1
            group["bytes"] += place.size
            if place.group not in OPTIONAL and _is_database(place.path):
                try:
                    gone, _kept, forbidden = _rows(place.path)
                    group["rows"] += gone
                    bans += forbidden
                except sqlite3.Error:
                    unread.append(place.path.name)
    return {"groups": [g for g in groups.values() if g["files"]], "bans": bans, "stays": [KEPT[g] for g, n in stays.items() if n],
            "unknown": sorted(unknown), "unread": sorted(unread)}


# ---- the deleting itself: nothing else of Yaver runs any more
def _opens(fd: str, roots: tuple[str, ...]) -> bool:
    try:
        return os.readlink(fd).startswith(roots)
    except OSError:
        return False  # closed in the meantime


def _held_by(profile: Path, memory: Path | None = None) -> dict[int, str]:
    """Other processes with a file of the profile, or the chats elsewhere, open -> their systemd user unit, if any."""
    mine, found = os.getpid(), {}
    roots = (f"{profile.resolve()}/", *([f"{memory.resolve()}/memory.sqlite3"] if memory is not None else []))
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit() or int(proc.name) == mine:
            continue
        try:
            if not any(_opens(fd.path, roots) for fd in os.scandir(proc / "fd")):
                continue
            last = (proc / "cgroup").read_text().strip().rsplit("/", 1)[-1]
        except OSError:
            continue  # gone, or another user's
        found[int(proc.name)] = last if last.startswith("yaver-") and last.endswith(".service") else ""
    return found


def _alone(profile: Path, memory: Path | None, wait_s: float) -> list[str]:
    """Waits until nobody else works in the profile; Yaver's own background services are stopped for it and named, to be started again."""
    stopped: list[str] = []
    until = time.monotonic() + wait_s
    while held := _held_by(profile, memory):
        for unit in sorted(set(held.values()) - {"", *stopped}):
            subprocess.run(["systemctl", "--user", "stop", unit], capture_output=True, timeout=15, check=False)
            stopped.append(unit)
        if time.monotonic() > until:
            _again(stopped)
            raise Busy("Yaver'in arka plandaki bir işi hâlâ çalışıyor.")
        time.sleep(0.25)
    return stopped


def _again(units: list[str]) -> None:
    for unit in units:
        subprocess.run(["systemctl", "--user", "start", unit], capture_output=True, timeout=15, check=False)


def _kept_rows(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    names = {name for name, _kind, _sql in _tables(conn)}
    return {t: sorted(conn.execute(f"SELECT * FROM {t} WHERE {where}").fetchall(), key=repr) for t, (where, _clear) in KEEP_ROWS.items() if t in names}


# The only places where rows that stay are looked for; a copy under another name goes whole.
KEEP_IN = ("authorization.sqlite3", "memory.sqlite3", "learning.sqlite3", "tasks.sqlite3")


def _empty(path: Path) -> bool:
    """A database down to the rows that stay, as a new file without a trace of the others. False: nothing stays, the file can go."""
    fresh = path.with_name(f".{path.name}.new")
    fresh.unlink(missing_ok=True)
    if path.name not in KEEP_IN:
        return False
    with closing(sqlite3.connect(str(path), timeout=5.0, isolation_level=None)) as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("PRAGMA secure_delete=ON")
        tables = _tables(conn)
        if not any(_kept_rows(conn).values()):
            return False
        triggers = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger'").fetchall()
        conn.execute("BEGIN IMMEDIATE")
        for name, _sql in triggers:
            conn.execute(f"DROP TRIGGER {_quoted(name)}")
        for name, kind, sql in tables:
            if kind == "virtual" and "content=" in sql.replace(" ", ""):
                conn.execute(f"INSERT INTO {_quoted(name)}({_quoted(name)}) VALUES ('delete-all')")
            elif name in KEEP_ROWS:
                where, clear = KEEP_ROWS[name]
                conn.execute(f"DELETE FROM {name} WHERE NOT ({where})")
                if clear:
                    conn.execute(f"UPDATE {name} SET {clear}")
            else:
                conn.execute(f"DELETE FROM {_quoted(name)}")
        for _name, sql in triggers:
            conn.execute(sql)
        conn.execute("COMMIT")
        kept = _kept_rows(conn)
        try:
            conn.execute("VACUUM INTO ?", (str(fresh),))
            os.chmod(fresh, 0o600)
            with closing(sqlite3.connect(str(fresh))) as copy:
                if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or _kept_rows(copy) != kept:
                    raise OSError("Yeni dosya doğrulanamadı.")
            with open(fresh, "rb") as fh:
                os.fsync(fh.fileno())
        except (OSError, sqlite3.Error):
            fresh.unlink(missing_ok=True)
            raise
    wal = path.with_name(f"{path.name}-wal")
    if wal.exists() and wal.stat().st_size:  # the last one to close empties it: somebody else has the file open again
        fresh.unlink(missing_ok=True)
        raise Busy(path.name)
    for tail in TAILS:
        path.with_name(path.name + tail).unlink(missing_ok=True)
    os.replace(fresh, path)
    return True


def _is_tail(path: Path) -> bool:
    return path.name.endswith(TAILS)


def _delete(profile: Path, memory: Path | None, groups: set[str]) -> dict[str, str]:
    """Deletes; returns what could not be deleted and why."""
    failed: dict[str, str] = {}
    places = [p for p in walk(profile, memory) if p.group in groups]
    # links first, so that no database is opened through one; a database reads its -wal before both go
    for place in sorted(places, key=lambda p: (not p.path.is_symlink(), _is_tail(p.path))):
        try:
            if place.group not in OPTIONAL and _is_database(place.path) and _empty(place.path):
                continue
            if _is_tail(place.path) and _is_database(base := place.path.with_name(place.path.name.rsplit("-", 1)[0])) and base.name in failed:
                continue
            place.path.unlink(missing_ok=True)
        except (OSError, sqlite3.Error) as exc:
            failed[place.path.name] = type(exc).__name__
    for pattern, group in PLACES:
        if group in groups and pattern.endswith("/") and (profile / pattern).resolve() == profile / pattern:  # not through a link
            for folder, _folders, _files in os.walk(profile / pattern, topdown=False, followlinks=False):
                try:
                    os.rmdir(folder)
                except OSError:
                    pass  # not empty: the look afterwards names what is in it
    return failed


def look(profile: Path, memory: Path | None, groups: set[str]) -> tuple[list[str], int]:
    """(what is still there of what should be gone, bans in force): read anew from the disk."""
    left, bans = [], 0
    for place in walk(profile, memory):
        if place.group not in groups:
            continue
        name = place.path.name
        if place.group in OPTIONAL or not _is_database(place.path):
            if not (_is_tail(place.path) and place.size == 0):
                left.append(name)
            continue
        try:
            gone, _kept, forbidden = _rows(place.path)
        except sqlite3.Error:
            left.append(name)
            continue
        bans += forbidden
        if gone:
            left.append(name)
    return sorted(set(left)), bans


def wipe(profile: Path, memory: Path | None = None, *, files_too: bool = False, wait_s: float = WAIT_S) -> dict[str, Any]:
    """Deletes and proves it. Raises Busy before the first deletion when Yaver still runs somewhere in this profile."""
    profile = Path(profile).resolve()
    memory = Path(memory).resolve() if memory is not None else None
    groups = set(GROUPS) - (set() if files_too else set(OPTIONAL))
    with open(os.open(profile / LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stopped = _alone(profile, memory, wait_s)
        try:
            before = plan(profile, memory)
            failed = _delete(profile, memory, groups)
            left, bans = look(profile, memory, groups)
            left = sorted({*left, *failed})  # a file that refused is not gone, however empty it looks
        finally:
            _again(stopped)
    return {"ok": not left and bans == before["bans"], "at": time.time(), "files_too": files_too, "bans": bans, "bans_before": before["bans"],
            "deleted": [{"title": g["title"], "rows": g["rows"], "files": g["files"], "bytes": g["bytes"]} for g in before["groups"] if g["id"] in groups],
            "left": [{"name": n, "why": failed.get(n, "")} for n in left], "unknown": before["unknown"][:50]}


def running(profile: Path) -> bool:
    """Is the profile being emptied right now? A background tick then does nothing."""
    try:
        with open(os.open(Path(profile) / LOCK, os.O_RDONLY | os.O_NOFOLLOW)) as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    return False


# ---- the result, for the window that opens afterwards
def write_result(profile: Path, result: dict[str, Any]) -> None:
    tmp = Path(profile) / f"{RESULT}.tmp"
    with open(os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False)
    os.replace(tmp, Path(profile) / RESULT)


def last_result(profile: Path) -> dict[str, Any]:
    try:
        found = json.loads((Path(profile) / RESULT).read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def result_text(result: dict[str, Any]) -> str:
    if not result:
        return ""
    when = time.strftime("%d.%m.%Y %H:%M", time.localtime(float(result.get("at") or 0)))
    if result.get("error"):
        return f"{when}: silme başlamadı, hiçbir şey silinmedi. {result['error']} Yeniden deneyebilirsin."
    rows, files = (sum(int(g.get(k) or 0) for g in result.get("deleted") or ()) for k in ("rows", "files"))
    if result.get("ok"):
        names = result.get("unknown") or []
        other = f" Yaver'in tanımadığı dosyalara dokunulmadı: {', '.join(names[:3])}{'…' if len(names) > 3 else ''}." if names else ""
        return f"{when}: her şey silindi ve yeniden okunarak doğrulandı ({rows} kayıt, {files} dosya). {result.get('bans', 0)} yasağın yerinde.{other}"
    left = ", ".join(x["name"] for x in result.get("left") or ())
    return f"{when}: silme tamamlanmadı. Kalan: {left or 'yasak kaydı beklenenden farklı'}. Yeniden deneyebilirsin."


# ---- from the window to here and back
def hand_over(profile: Path, memory: Path | None, *, files_too: bool, start_again: list[str]) -> None:
    """Called at the very end of the window's process, after the owner's press: does not return."""
    order = os.memfd_create("yaver-wipe", 0)
    os.write(order, json.dumps({"profile": str(profile), "memory": str(memory) if memory else "", "files_too": files_too, "again": start_again}).encode())
    os.lseek(order, 0, os.SEEK_SET)
    sys.stdout.flush()
    sys.stderr.flush()
    os.execve(sys.executable, [sys.executable, "-m", "yaver_linux.wipe"], {**os.environ, ORDER_FD: str(order)})


def main() -> int:
    try:
        fd = int(os.environ.pop(ORDER_FD, ""))
        if not os.readlink(f"/proc/self/fd/{fd}").startswith("/memfd:yaver-wipe"):
            raise ValueError
        with open(fd, encoding="utf-8") as fh:
            order = json.load(fh)
    except (ValueError, OSError):
        print("Bu adım yalnız Yaver'in kendi penceresinden, onayınla başlar.", file=sys.stderr)
        return 2
    profile, memory = Path(order["profile"]), Path(order["memory"]) if order["memory"] else None
    from PySide6.QtCore import QLockFile
    window = QLockFile(str(profile / "app.lock"))
    window.setStaleLockTime(0)
    try:
        if not window.tryLock(5000):
            raise Busy("Yaver'in başka bir penceresi açık.")
        result = wipe(profile, memory, files_too=bool(order["files_too"]))
    except (OSError, sqlite3.Error) as exc:
        result = {"ok": False, "at": time.time(), "error": str(exc) if isinstance(exc, Busy) else f"Beklenmeyen hata: {type(exc).__name__}."}
    try:
        write_result(profile, result)
    finally:
        window.unlock()
    if order["again"]:
        os.execv(order["again"][0], order["again"])
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
