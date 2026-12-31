"""Per-client stdio guard for the pinned KDE Computer Use worker."""
from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from urllib.parse import quote
from tempfile import TemporaryDirectory
from uuid import uuid4

from .computer_use import DesktopInputLease, active_binary, binary_digest, editable_readback_query, qt_editable_matches

READ = frozenset(("doctor", "list_apps", "list_windows", "focused_window", "get_app_state",
                  "get_tree_page", "screenshot"))
WRITE = frozenset(("activate_window", "click", "drag", "perform_action", "press_key", "resize_window",
                   "move_window", "scroll", "set_value", "type_text"))
PHYSICAL = frozenset(("click", "drag", "press_key", "scroll", "type_text"))
ALLOWED = READ | WRITE | {"run_batch"}
UNSAFE_PARAMS = {"browser_tab", "tty", "terminal_pid", "terminal_cwd", "terminal_command",
                 "screenshot_file_path"}
LIMIT = 5 * 1024 * 1024

# Each CLI client keeps its own KDE RemoteDesktop restore token. KDE identifies all of them by
# the terminal they run in (e.g. org.kde.konsole), so separation is enforced here: one private
# store per client, bound writable only into that client's sandbox. Tokens are never copied.
_CLIENTS = {"claude": "claude", "codex": "codex", "agy": "agy", "antigravity": "agy", "gemini": "gemini"}


# KDE's screenshot portal also saves each capture into the owner's Pictures folder under this name.
_PORTAL_CAPTURE_RE = re.compile(r"^Screenshot_\d{8}_\d{6}(?:-\d+)?\.png$")


def may_capture(name, args) -> bool:
    args = args if isinstance(args, dict) else {}
    if name == "run_batch":
        return any(may_capture(step.get("tool"), step.get("args") or {})
                   for step in args.get("steps") or [] if isinstance(step, dict))
    if name == "screenshot":
        return True
    if name == "get_app_state":
        return args.get("include_screenshot") is not False
    return bool(args.get("screenshot_after"))


def pictures_dir() -> Path | None:
    try:
        out = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, timeout=2, check=False)
        path = Path(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else Path.home() / "Pictures"
    except (OSError, subprocess.SubprocessError):
        path = Path.home() / "Pictures"
    return path if path.is_dir() and path != Path.home() else None


def portal_capture_listing(directory: Path) -> set[str]:
    try:
        return {e.name for e in os.scandir(directory) if _PORTAL_CAPTURE_RE.match(e.name)}
    except OSError:
        return set()


# Captures this tool trashed stay recoverable for a day, then only those exact files (same name and SHA-256, regular
# file) are removed; the owner's own Trash content is never touched.
CAPTURE_RETENTION_S = 24 * 3600


def _default_trash() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "Trash"


def default_capture_manifest() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "yaver-bilgisayar-denetimi" / "portal-captures.jsonl"


def _sha256_regular(path: Path) -> str:
    """SHA-256 of a regular file opened without following a symlink; '' when it is anything else."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return ""
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return ""
        digest = hashlib.sha256()
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _open_manifest(manifest: Path):
    manifest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(manifest, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    fh = os.fdopen(fd, "r+", encoding="utf-8")
    fcntl.flock(fh.fileno(), fcntl.LOCK_EX)  # several CLI clients run their own wrapper
    return fh


def _record_trashed(manifest: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with _open_manifest(manifest) as fh:
        fh.seek(0, os.SEEK_END)
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def purge_expired_trashed_captures(manifest: Path | None = None, *, trash_dir: Path | None = None,
                                   now: float | None = None, retention: float = CAPTURE_RETENTION_S) -> list[str]:
    """Remove this tool's own trashed captures once they are older than the retention period."""
    manifest = manifest or default_capture_manifest()
    if not manifest.exists():
        return []
    trash = trash_dir or _default_trash()
    now = time.time() if now is None else now
    removed: list[str] = []
    try:
        with _open_manifest(manifest) as fh:
            raw_lines = fh.read().splitlines()
            keep: list[str] = []
            for line in raw_lines:
                try:
                    row = json.loads(line)
                    target, digest, at = str(row["target"]), str(row["sha256"]), float(row["trashed_at"])
                except (ValueError, KeyError, TypeError):
                    continue
                if "/" in target or target in ("", ".", ".."):
                    continue
                path, info = trash / "files" / target, trash / "info" / f"{target}.trashinfo"
                if not os.path.lexists(path):
                    continue  # restored or emptied by the owner: forget it
                if now - at < retention:
                    keep.append(line)
                    continue
                if _sha256_regular(path) != digest:
                    continue  # no longer the file this tool trashed: leave it alone
                try:
                    path.unlink()
                    info.unlink(missing_ok=True)
                    removed.append(target)
                except OSError:
                    keep.append(line)
            if keep != raw_lines:
                fh.seek(0)
                fh.truncate()
                fh.write("".join(f"{line}\n" for line in keep))
    except OSError:
        return removed
    return removed


def trash_new_portal_captures(directory: Path, before: set[str], started: float, *,
                              trash_dir: Path | None = None, manifest: Path | None = None) -> list[str]:
    """Move portal captures that appeared during the call to the freedesktop Trash (recoverable for a day)."""
    trash = trash_dir or _default_trash()
    moved: list[str] = []
    rows: list[dict] = []
    for name in sorted(portal_capture_listing(directory) - before):
        src = directory / name
        try:
            st = src.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_mtime < started - 2:
            continue
        try:
            (trash / "files").mkdir(parents=True, exist_ok=True, mode=0o700)
            (trash / "info").mkdir(parents=True, exist_ok=True, mode=0o700)
            target, n = name, 1
            while (trash / "files" / target).exists() or (trash / "info" / f"{target}.trashinfo").exists():
                target = f"{Path(name).stem}.{n}{Path(name).suffix}"; n += 1
            info = trash / "info" / f"{target}.trashinfo"
            fd = os.open(info, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(f"[Trash Info]\nPath={quote(str(src), safe='/')}\n"
                         f"DeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
            try:
                os.rename(src, trash / "files" / target)
            except OSError:
                info.unlink(missing_ok=True)
                continue
            moved.append(name)
            digest = _sha256_regular(trash / "files" / target)
            if digest:
                rows.append({"target": target, "sha256": digest, "trashed_at": time.time()})
        except OSError:
            continue
    try:
        _record_trashed(manifest or default_capture_manifest(), rows)
    except OSError:
        pass
    return moved


def detect_client(pid: int | None = None, *, proc: Path = Path("/proc"), depth: int = 12) -> str:
    """Name of the CLI client that launched this stdio server, from the process ancestry."""
    aliases = {
        **_CLIENTS,
        "antigravity-cli": "agy",
        "agy-cli": "agy",
        "claude-code": "claude",
        "codex-cli": "codex",
    }
    current = os.getppid() if pid is None else pid
    for _ in range(depth):
        if current <= 1:
            break
        try:
            comm = (proc / str(current) / "comm").read_text(encoding="utf-8", errors="replace").strip()
            raw_cmd = (proc / str(current) / "cmdline").read_bytes()
            argv_parts = [p.decode("utf-8", "replace") for p in raw_cmd.split(b"\0") if p]
            stat = (proc / str(current) / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            break
        candidates = [comm] + [Path(a).name for a in argv_parts[:3]]
        for name in candidates:
            low = name.lower()
            client = aliases.get(low)
            if client:
                return client
        try:
            current = int(stat.rsplit(")", 1)[1].split()[1])
        except (IndexError, ValueError):
            break
    return ""


def client_token_store(client: str, *, environ=os.environ) -> Path | None:
    """Private per-client state directory for the worker's restore token (0700, owned, no symlink)."""
    if client not in set(_CLIENTS.values()):
        return None
    base = Path(environ.get("XDG_STATE_HOME") or Path(environ.get("HOME", "")) / ".local" / "state")
    if not base.is_absolute():
        return None
    root = base / "yaver-bilgisayar-denetimi"
    directory = root / client
    try:
        for path in (root, directory):
            path.mkdir(mode=0o700, exist_ok=True)
            st = path.lstat()
            if path.is_symlink() or st.st_uid != os.getuid():
                return None
            if st.st_mode & 0o077:
                os.chmod(path, 0o700)
    except OSError:
        return None
    return directory


def checked_tool(name: str, args: dict) -> bool:
    if name not in ALLOWED or not isinstance(args, dict):
        raise ValueError("Araç bu Computer Use oturumuna açık değil.")
    if UNSAFE_PARAMS.intersection(args) or args.get("delivery") not in (None, "focused"):
        raise ValueError("Bu girdi yalnız odaklı KDE Portal yolu ile kullanılabilir.")
    if name in PHYSICAL and not any(args.get(key) for key in
                                    ("pid", "window_id", "app_id", "wm_class", "title", "window_title")):
        raise ValueError("Fiziksel girdi için açık pencere hedefi gerekli.")
    if args.get("key") and not isinstance(args["key"], str):
        raise ValueError("Geçersiz tuş.")
    from .safety_constitution import assess_step_constitution
    from .security import Mode
    verdict = assess_step_constitution(f"desktop.{name}", args, mode=Mode.ROOT)
    if verdict.decision == "deny":
        raise ValueError(verdict.reason_tr)
    if name != "run_batch":
        return name in WRITE
    steps = args.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 24:
        raise ValueError("1–24 arası toplu adım gerekli.")
    mutates = False
    for step in steps:
        if not isinstance(step, dict) or set(step) - {"tool", "args", "sleep_ms"}:
            raise ValueError("Geçersiz toplu adım.")
        if "tool" in step:
            if step["tool"] == "run_batch" or "sleep_ms" in step:
                raise ValueError("Geçersiz iç içe toplu adım.")
            if step["tool"] == "set_value" and "\n" in str((step.get("args") or {}).get("value", "")):
                raise ValueError("Çok satırlı set_value, geri okuma için ayrı çağrı gerektirir.")
            mutates = checked_tool(step["tool"], step.get("args") or {}) or mutates
        elif type(step.get("sleep_ms")) is not int or not 0 <= step["sleep_ms"] <= 1000:
            raise ValueError("Geçersiz toplu bekleme.")
    return mutates


def _payload(result: dict) -> dict:
    return result.get("result", {}).get("structuredContent") or {}


class Session:
    def __init__(self, worker):
        self.worker = worker
        self.pending = {}
        self.serial = asyncio.Lock()
        self.active_write = None

    @staticmethod
    def output(message):
        sys.stdout.buffer.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        sys.stdout.buffer.flush()

    async def request(self, message):
        identity = message["id"]
        future = asyncio.get_running_loop().create_future()
        self.pending[identity] = future
        try:
            await self.forward(message)
            return await future
        finally:
            self.pending.pop(identity, None)

    async def forward(self, message):
        self.worker.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
        await self.worker.stdin.drain()

    async def tool(self, name, args):
        return _payload(await self.request({"jsonrpc": "2.0", "id": uuid4().hex,
            "method": "tools/call", "params": {"name": name, "arguments": args}}))

    async def set_multiline(self, message, args):
        """Compare the same AT-SPI object before and after a native write."""
        identity = args.get("element_identifier")
        if args.get("snapshot_id") and type(args.get("element_index")) is int:
            page = await self.tool("get_tree_page", {"snapshot_id": args["snapshot_id"],
                "within": args["element_index"], "interactive_only": False})
            identity = next((node.get("object_ref") for node in page.get("nodes", [])
                             if node.get("index") == args["element_index"]), None)
        if not identity:
            return await self.request(message)
        capture = {**args, "include_tree": True, "max_tree_bytes": 4096}
        response = await self.request({**message, "params": {**message["params"], "arguments": capture}})
        data = _payload(response)
        if data.get("verified") is False and data.get("tree_scoped") and data.get("snapshot_id"):
            value = args["value"]
            query = editable_readback_query(value)
            selector = {"query": query} if query else (
                {"within": args["element_index"]} if type(args.get("element_index")) is int else {})
            if selector:
                page = await self.tool("get_tree_page", {"snapshot_id": data["snapshot_id"],
                    **selector, "interactive_only": False})
                nodes = page.get("nodes", [])
            else:
                nodes = data.get("accessibility_tree", [])
            if any(qt_editable_matches(node, identity, value) for node in nodes):
                data.update(ok=True, verified=True, message="AT-SPI metni doğrulandı (Qt paragraf ayraçları eşdeğer).")
                result = response["result"]
                result["isError"] = False
                for part in result.get("content", []):
                    if part.get("type") == "text":
                        part["text"] = json.dumps(data, ensure_ascii=False)
        return response

    async def dispatch(self, message):
        identity = message["id"]
        method = message.get("method")
        try:
            async with self.serial:
                if method not in {"initialize", "ping", "tools/list", "tools/call"}:
                    raise ValueError("Bu MCP yöntemi kullanılamaz.")
                if method == "tools/call":
                    params = message.get("params") or {}
                    name, args = params.get("name"), params.get("arguments", {})
                    capture_dir = pictures_dir() if may_capture(name, args) else None
                    if capture_dir is not None:
                        capture_before, capture_started = portal_capture_listing(capture_dir), time.time()
                    if checked_tool(name, args):
                        with DesktopInputLease():
                            self.active_write = identity
                            try:
                                if name == "set_value" and "\n" in str(args.get("value", "")):
                                    reply = await self.set_multiline(message, args)
                                else:
                                    reply = await self.request(message)
                            finally:
                                self.active_write = None
                    else:
                        reply = await self.request(message)
                    if capture_dir is not None:
                        if trash_new_portal_captures(capture_dir, capture_before, capture_started):
                            purge_expired_trashed_captures()
                else:
                    reply = await self.request(message)
                    if method == "tools/list" and "result" in reply:
                        reply["result"]["tools"] = [t for t in reply["result"]["tools"] if t["name"] in ALLOWED]
                self.output(reply)
        except (ValueError, OSError) as error:
            message_tr = "Masaüstü girdisi başka bir istemciye ait." if isinstance(error, BlockingIOError) else str(error)
            self.output({"jsonrpc": "2.0", "id": identity,
                         "error": {"code": -32000, "message": message_tr}})

    async def responses(self):
        while line := await self.worker.stdout.readline():
            message = json.loads(line)
            if (future := self.pending.get(message.get("id"))) is not None and not future.done():
                future.set_result(message)
            elif "id" not in message:
                self.output(message)

    async def serve(self):
        reader = asyncio.StreamReader(limit=LIMIT)
        transport, _ = await asyncio.get_running_loop().connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer)
        tasks = {}
        async def requests():
            while line := await reader.readline():
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("Yalnız tekil MCP iletileri desteklenir.")
                if message.get("method") == "notifications/cancelled":
                    identity = message.get("params", {}).get("requestId")
                    if identity == self.active_write:
                        return  # stop the worker before releasing physical ownership
                    if identity in tasks:
                        tasks[identity].cancel()
                    await self.forward(message)
                elif "id" in message:
                    identity = message["id"]
                    if identity in tasks or len(tasks) >= 32:
                        raise ValueError("Bekleyen MCP çağrısı sınırı aşıldı.")
                    tasks[identity] = asyncio.create_task(self.dispatch(message))
                    tasks[identity].add_done_callback(lambda _, key=identity: tasks.pop(key, None))
                elif message.get("method") == "notifications/initialized":
                    await self.forward(message)
        pipes = [asyncio.create_task(requests()), asyncio.create_task(self.responses())]
        try:
            done, _ = await asyncio.wait(pipes, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            transport.close()
            if self.worker.returncode is None:
                self.worker.terminate()
                try:
                    await asyncio.wait_for(self.worker.wait(), 3)
                except TimeoutError:
                    self.worker.kill()
                    await self.worker.wait()
            remaining = [*pipes, *tasks.values()]
            for task in remaining:
                task.cancel()
            await asyncio.gather(*remaining, return_exceptions=True)


async def main():
    if os.environ.get("XDG_SESSION_TYPE") != "wayland" or "KDE" not in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":"):
        raise ValueError("Paylaşılan Computer Use için KDE Wayland oturumu gerekli.")
    try:
        purge_expired_trashed_captures()
    except OSError:
        pass
    _, binary, digest = active_binary()
    if binary_digest(binary) != digest:
        raise ValueError("Computer Use SHA-256 doğrulaması başarısız.")
    runtime = os.environ["XDG_RUNTIME_DIR"]
    env = {key: os.environ[key] for key in ("HOME", "LANG", "LC_ALL", "XDG_RUNTIME_DIR",
           "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE",
           "XDG_SESSION_ID", "XDG_CONFIG_HOME") if key in os.environ}
    store = client_token_store(detect_client())
    env.update(COMPUTER_USE_LINUX_FORCE_PORTAL_POINTER="1", COMPUTER_USE_LINUX_FORCE_PORTAL_KEYBOARD="1",
               COMPUTER_USE_LINUX_PERSIST_REMOTE_DESKTOP="1" if store else "0",
               COMPUTER_USE_LINUX_NOTIFY_ON_COMPLETE="0",
               COMPUTER_USE_LINUX_SCREENSHOT_BACKEND="portal", CU_DISABLE_ABS_POINTER="1")
    if store:
        env["XDG_STATE_HOME"] = str(store)
    store_bind = ["--bind", str(store), str(store)] if store else []
    with TemporaryDirectory(prefix="yaver-bilgisayar-denetimi-", dir=runtime) as directory:
        helpers = Path(directory)
        # Deliberately omit ydotool, xdotool, terminal remotes and optional executors.
        for command in ("gdbus", "kscreen-doctor", "xdg-user-dir"):
            (helpers / command).symlink_to(Path("/usr/bin") / command)
        env["PATH"] = directory
        env["TMPDIR"] = directory
        proc = await asyncio.create_subprocess_exec("/usr/bin/bwrap", "--die-with-parent",
            "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", "/tmp", "--bind", runtime, runtime, *store_bind, "--", str(binary), "mcp",
            env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, limit=LIMIT)
        await Session(proc).serve()


def _cli() -> int:
    try:
        asyncio.run(main())
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
