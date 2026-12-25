"""Yaver Guardian access monitor: a small root daemon that reports WHO opens protected secret stores.

Security boundary (installed root-owned under /usr/lib/yaver-linux, started by a hardened systemd unit):
- Standard library only. No shell, no network (the unit sets PrivateNetwork), no writes outside its runtime dir.
- fanotify in FID mode (FAN_REPORT_DFID_NAME): the kernel gives this process NO file descriptor for the
  accessed file, so it has no way to read file contents. Only metadata is reported: time, the protected
  path, the accessing PID, its executable path, command name and UID.
- The watched set is a fixed allow-list from a root-owned config (secret-store directories and named files);
  in a browser profile only credential/cookie/form databases are reported, never browsing data paths.
- Detection only: no permission events (FAN_*_PERM), nothing is ever blocked or killed.
- Exec attestation: a few PAM helpers that never exec anything else (EXEC_ATTESTED) carry an inode FAN_OPEN_EXEC
  mark, so a helper that opens /etc/shadow and exits within milliseconds is still identified by the program the
  kernel executed for that PID (it is otherwise gone before /proc can be read). Launchers (sudo, pkexec, su) are
  never attested: they exec the user's command in the same PID.
- Events are served on a Unix socket that only the configured owner UID may read (SO_PEERCRED checked).
- Failed accesses (EACCES before open) are not visible to fanotify; that limit is reported, not guessed.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
from pathlib import Path
import select
import socket
import stat
import struct
import sys
import time

PROTOCOL = "Yaver guardian access monitor protocol 1"
DEFAULT_CONFIG = Path("/etc/yaver-linux/guardian-access.json")
SOCKET_PATH = Path("/run/yaver-muhafiz-erisim/events.sock")

# <linux/fanotify.h>
FAN_CLASS_NOTIF = 0x00000000
FAN_CLOEXEC = 0x00000001
FAN_NONBLOCK = 0x00000002
FAN_REPORT_FID = 0x00000200
FAN_REPORT_DIR_FID = 0x00000400
FAN_REPORT_NAME = 0x00000800
FAN_REPORT_DFID_NAME = FAN_REPORT_DIR_FID | FAN_REPORT_NAME
FAN_MARK_ADD = 0x00000001
FAN_MARK_DONT_FOLLOW = 0x00000004
FAN_OPEN = 0x00000020
FAN_OPEN_EXEC = 0x00001000
FAN_EVENT_ON_CHILD = 0x08000000
FAN_ONDIR = 0x40000000
FAN_Q_OVERFLOW = 0x00004000
FAN_EVENT_INFO_TYPE_FID = 1
FAN_EVENT_INFO_TYPE_DFID_NAME = 2
FAN_EVENT_INFO_TYPE_DFID = 3
AT_FDCWD = -100
O_RDONLY = os.O_RDONLY
_META = struct.Struct("=IBBHQii")  # event_len, vers, reserved, metadata_len, mask, fd, pid
_INFO_HDR = struct.Struct("=BBH")  # info_type, pad, len
MAX_HANDLE_SZ = 128
DEDUP_S = 60.0
BACKLOG = 200
MAX_CLIENTS = 4
EXEC_TTL_S = 10.0
EXEC_ATTESTED = ("/usr/bin/unix_chkpwd", "/usr/lib/polkit-1/polkit-agent-helper-1")


class MonitorError(RuntimeError):
    pass


# ---------------------------------------------------------------- configuration (root-owned, validated)

def load_config(path: Path = DEFAULT_CONFIG) -> dict:
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
        raise MonitorError("Yapılandırma root'a ait, başkalarınca yazılamaz düz dosya olmalı.")
    doc = json.loads(path.read_text(encoding="utf-8"))
    return validate_config(doc)


def validate_config(doc: dict) -> dict:
    owner = doc.get("owner_uid")
    if not isinstance(owner, int) or owner < 1000:
        raise MonitorError("owner_uid geçersiz.")
    targets = []
    for t in doc.get("targets") or []:
        p = str(t.get("path") or "")
        cat = str(t.get("category") or "")
        names = t.get("names")
        if not p.startswith("/") or ".." in Path(p).parts or cat not in (
                "password_store", "browser_credentials", "ssh_keys", "gpg_keys", "system_secrets"):
            raise MonitorError(f"Geçersiz hedef: {p}")
        if names is not None and not (isinstance(names, list) and all(isinstance(n, str) and "/" not in n for n in names)):
            raise MonitorError(f"Geçersiz dosya adı listesi: {p}")
        targets.append({"path": p, "category": cat, "label": str(t.get("label") or cat)[:60],
                        "names": sorted(set(names)) if names is not None else None})
    if not targets or len(targets) > 64:
        raise MonitorError("Hedef listesi boş veya çok uzun.")
    return {"owner_uid": owner, "targets": targets}


# ---------------------------------------------------------------- fanotify (FID mode, no file descriptors)

class _FileHandle(ctypes.Structure):
    _fields_ = [("handle_bytes", ctypes.c_uint), ("handle_type", ctypes.c_int),
                ("f_handle", ctypes.c_ubyte * MAX_HANDLE_SZ)]


def _libc():
    lib = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
    lib.fanotify_init.argtypes = [ctypes.c_uint, ctypes.c_uint]
    lib.fanotify_mark.argtypes = [ctypes.c_int, ctypes.c_uint, ctypes.c_uint64, ctypes.c_int, ctypes.c_char_p]
    lib.name_to_handle_at.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(_FileHandle),
                                      ctypes.POINTER(ctypes.c_int), ctypes.c_int]
    return lib


def dir_handle_key(lib, path: str) -> bytes:
    """Kernel file handle of a watched directory, used to map DFID events back to the configured path."""
    fh = _FileHandle()
    fh.handle_bytes = MAX_HANDLE_SZ
    mount_id = ctypes.c_int()
    if lib.name_to_handle_at(AT_FDCWD, path.encode(), ctypes.byref(fh), ctypes.byref(mount_id), 0) != 0:
        raise MonitorError(f"Tanıtıcı alınamadı: {path} ({os.strerror(ctypes.get_errno())})")
    return struct.pack("=Ii", fh.handle_bytes, fh.handle_type) + bytes(fh.f_handle[:fh.handle_bytes])


def open_unlinked(path: str) -> int:
    """The configured place itself, opened name by name. Its owner can turn a folder into a link after the approval; root must
    not follow that out of the home it was approved for."""
    fd = os.open("/", os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in Path(path).parts[1:]:
            below = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = below
            if stat.S_ISLNK(os.fstat(fd).st_mode):
                raise MonitorError(f"Bağlantı izlenmedi: {path}")
        return fd
    except BaseException:
        os.close(fd)
        raise


def parse_events(buf: bytes) -> list[dict]:
    """Parse fanotify FID-mode records: [{mask, pid, handle(bytes), name}]. Pure function (unit-tested)."""
    out = []
    off = 0
    while off + _META.size <= len(buf):
        event_len, _vers, _res, meta_len, mask, fd, pid = _META.unpack_from(buf, off)
        if event_len < _META.size or off + event_len > len(buf):
            break
        if fd >= 0:  # Must never happen in FID mode; close defensively, never read.
            try:
                os.close(fd)
            except OSError:
                pass
        rec = {"mask": mask, "pid": pid, "handle": b"", "name": ""}
        ioff = off + meta_len
        while ioff + _INFO_HDR.size <= off + event_len:
            itype, _pad, ilen = _INFO_HDR.unpack_from(buf, ioff)
            if ilen < _INFO_HDR.size:
                break
            if itype in (FAN_EVENT_INFO_TYPE_DFID_NAME, FAN_EVENT_INFO_TYPE_DFID, FAN_EVENT_INFO_TYPE_FID):
                body = buf[ioff + _INFO_HDR.size + 8: ioff + ilen]  # skip fsid (2 x int32)
                hbytes, htype = struct.unpack_from("=Ii", body, 0)
                handle = body[:8 + hbytes]
                if itype != FAN_EVENT_INFO_TYPE_FID or not rec["handle"]:
                    rec["handle"] = handle
                if itype == FAN_EVENT_INFO_TYPE_DFID_NAME:
                    raw = body[8 + hbytes:]
                    rec["name"] = raw.split(b"\0", 1)[0].decode("utf-8", "replace")
            ioff += ilen
        out.append(rec)
        off += event_len
    return out


# ---------------------------------------------------------------- process identity (metadata only)

def describe_process(pid: int, proc: Path = Path("/proc")) -> dict:
    info = {"pid": pid, "exe": "", "comm": "", "uid": None, "gone": False}
    base = proc / str(pid)
    try:
        info["exe"] = os.readlink(base / "exe")
    except OSError:
        info["gone"] = not base.exists()
    try:
        info["comm"] = (base / "comm").read_text(encoding="utf-8", errors="replace").strip()[:32]
    except OSError:
        pass
    try:
        for line in (base / "status").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Uid:"):
                info["uid"] = int(line.split()[1])
                break
    except (OSError, ValueError, IndexError):
        pass
    return info


def filesystem_key(path: str) -> int:
    """Device of a watched directory. btrfs subvolumes (/ = @, /home = @home) have distinct fsids and a FID-mode
    fanotify group refuses marks across fsids with EXDEV, so each filesystem gets its own group."""
    return os.stat(path).st_dev


# ---------------------------------------------------------------- daemon

class AccessMonitor:
    def __init__(self, config: dict, *, lib=None, socket_path: Path = SOCKET_PATH):
        self.cfg = config
        self.lib = lib or _libc()
        self.socket_path = socket_path
        self.by_handle: dict[bytes, dict] = {}
        self.file_targets: dict[bytes, dict] = {}
        self.backlog: list[str] = []
        self.clients: list[socket.socket] = []
        self.recent: dict[tuple, float] = {}
        self.self_pid = os.getpid()
        self.skipped: list[str] = []
        self.fans: dict[int, int] = {}
        self.exec_marks: dict[tuple[bytes, str], str] = {}
        self.exec_pids: dict[int, tuple[str, float]] = {}
        self.exec_skipped: list[str] = []

    def _group(self, watch_dir: str) -> int:
        dev = filesystem_key(watch_dir)
        if dev not in self.fans:
            flags = FAN_CLASS_NOTIF | FAN_CLOEXEC | FAN_NONBLOCK | FAN_REPORT_DFID_NAME
            fan = self.lib.fanotify_init(flags, O_RDONLY | os.O_CLOEXEC)
            if fan < 0:
                raise MonitorError(f"fanotify başlatılamadı: {os.strerror(ctypes.get_errno())}")
            self.fans[dev] = fan
        return self.fans[dev]

    def start(self) -> None:
        for t in self.cfg["targets"]:
            p, held = Path(t["path"]), []
            try:
                held.append(open_unlinked(str(p)))
                if stat.S_ISREG(os.fstat(held[0]).st_mode):
                    watch_dir, names = str(p.parent), [p.name]
                    held.append(open_unlinked(watch_dir))
                elif stat.S_ISDIR(os.fstat(held[0]).st_mode):
                    # Without names: a small secret-store directory (files there are rewritten by rename, so watch the directory).
                    # With names: a busy one (browser profiles), where only the named credential files are marked.
                    watch_dir, names = str(p), t["names"]
                else:
                    continue
                self._watch(t, watch_dir, names, f"/proc/self/fd/{held[-1]}/.")
            except FileNotFoundError:
                continue  # Absent store (e.g. browser not installed): nothing to watch.
            except (MonitorError, OSError) as exc:
                self.skipped.append(str(exc))
            finally:
                for fd in held:
                    os.close(fd)
        if not self.by_handle:
            raise MonitorError("Hiçbir hedef izlenemedi: " + "; ".join(self.skipped[:3]))
        self._mark_attested_execs()
        self._open_socket()

    def _watch(self, target: dict, watch_dir: str, names: list[str] | None, at: str) -> None:
        """`at` leads to the opened folder, whatever stands under the name `watch_dir` by now."""
        if names is None:
            marks = [(at, watch_dir, FAN_OPEN | FAN_EVENT_ON_CHILD)]
        else:
            marks = [(f"{at}/{n}", os.path.join(watch_dir, n), FAN_OPEN) for n in names
                     if os.path.lexists(f"{at}/{n}") and stat.S_ISREG(os.lstat(f"{at}/{n}").st_mode)]
        if not marks:
            return
        key, fan, added = dir_handle_key(self.lib, at), self._group(at), 0
        for path, shown, mask in marks:
            if self.lib.fanotify_mark(fan, FAN_MARK_ADD | FAN_MARK_DONT_FOLLOW, mask, AT_FDCWD, path.encode()) != 0:
                self.skipped.append(f"{shown}: {os.strerror(ctypes.get_errno())}")
            else:
                added += 1
        if added:
            entry = self.by_handle.setdefault(key, {"dir": watch_dir, "rules": []})
            entry["rules"].append({"category": target["category"], "label": target["label"], "names": names})

    def _mark_attested_execs(self) -> None:
        for path in EXEC_ATTESTED:
            try:
                st = os.lstat(path)
                if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
                    continue
                parent = os.path.dirname(path)
                key, fan = dir_handle_key(self.lib, parent), self._group(parent)
            except Exception as exc:  # optional attribution aid: never let it stop the monitor
                self.exec_skipped.append(f"{path}: {type(exc).__name__}")
                continue
            if self.lib.fanotify_mark(fan, FAN_MARK_ADD, FAN_OPEN_EXEC, AT_FDCWD, path.encode()) != 0:
                self.exec_skipped.append(f"{path}: {os.strerror(ctypes.get_errno())}")
                continue
            self.exec_marks[(key, os.path.basename(path))] = path

    def _open_socket(self) -> None:
        self.socket_path.parent.mkdir(mode=0o755, exist_ok=True)
        try:
            self.socket_path.unlink()
        except FileNotFoundError:
            pass
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC)
        self.srv.bind(str(self.socket_path))
        os.chown(self.socket_path, self.cfg["owner_uid"], 0)
        os.chmod(self.socket_path, 0o600)
        self.srv.listen(MAX_CLIENTS)
        self.srv.setblocking(False)

    def classify(self, rec: dict) -> dict | None:
        entry = self.by_handle.get(rec["handle"])
        if not entry or rec["pid"] == self.self_pid:
            return None
        name = rec["name"]
        for rule in entry["rules"]:
            if rule["names"] is None or name in rule["names"]:
                return {"category": rule["category"], "label": rule["label"],
                        "path": os.path.join(entry["dir"], name) if name else entry["dir"]}
        return None

    def handle_events(self, buf: bytes, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        emitted = []
        recs = parse_events(buf)
        # Pass 1: exec records first, so an exec reported by another filesystem's group in the same wake-up still
        # attributes the open that follows it.
        rest = []
        for rec in recs:
            attested = self.exec_marks.get((rec["handle"], rec["name"])) if rec["mask"] & FAN_OPEN_EXEC else None
            if attested:
                self.exec_pids[rec["pid"]] = (attested, now)
            else:
                rest.append(rec)
        if len(self.exec_pids) > 1024:
            self.exec_pids = {k: v for k, v in self.exec_pids.items() if now - v[1] <= EXEC_TTL_S}
        for rec in rest:
            if rec["mask"] & FAN_Q_OVERFLOW:
                emitted.append({"time": now, "kind": "overflow"})
                continue
            hit = self.classify(rec)
            if not hit:
                continue
            k = (rec["pid"], hit["path"])
            if now - self.recent.get(k, 0.0) < DEDUP_S:
                continue
            self.recent[k] = now
            if len(self.recent) > 4096:
                self.recent = {kk: v for kk, v in self.recent.items() if now - v < DEDUP_S}
            proc = describe_process(rec["pid"])
            seen = self.exec_pids.get(rec["pid"])
            if not proc.get("exe") and seen and now - seen[1] <= EXEC_TTL_S:
                # Gone before /proc could be read; the kernel's exec record for this PID names the program.
                proc.update(exe=seen[0], comm=os.path.basename(seen[0])[:15], exe_source="exec")
            ev = {"time": now, "kind": "open", **hit, "process": proc}
            emitted.append(ev)
        for ev in emitted:
            self._publish(json.dumps(ev, ensure_ascii=False))
        return emitted

    def _publish(self, line: str) -> None:
        self.backlog = (self.backlog + [line])[-BACKLOG:]
        for c in list(self.clients):
            try:
                c.sendall((line + "\n").encode())
            except OSError:
                self._drop(c)

    def _drop(self, c) -> None:
        try:
            c.close()
        finally:
            if c in self.clients:
                self.clients.remove(c)

    def _accept(self) -> None:
        try:
            c, _ = self.srv.accept()
        except BlockingIOError:
            return
        cred = c.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", cred)
        if uid not in (self.cfg["owner_uid"], 0) or len(self.clients) >= MAX_CLIENTS:
            c.close()
            return
        c.setblocking(True)
        c.settimeout(2.0)
        hello = {"kind": "hello", "protocol": PROTOCOL, "targets": [
            {"category": r["category"], "label": r["label"]} for e in self.by_handle.values() for r in e["rules"]],
            "limits_tr": "Başarısız erişim (izin reddi) fanotify ile görülmez; yalnız başarılı açılışlar raporlanır."}
        try:
            c.sendall((json.dumps(hello, ensure_ascii=False) + "\n").encode())
            for line in self.backlog:
                c.sendall((line + "\n").encode())
        except OSError:
            c.close()
            return
        self.clients.append(c)

    def run(self) -> None:
        while True:
            fans = set(self.fans.values())
            fds = [*fans, self.srv.fileno()] + [c.fileno() for c in self.clients]
            readable, _, _ = select.select(fds, [], [], 30.0)
            batch = b""
            for fd in readable:
                if fd in fans:
                    try:
                        batch += os.read(fd, 65536)
                    except BlockingIOError:
                        continue
            if batch:
                self.handle_events(batch)
            for fd in readable:
                if fd in fans:
                    continue
                elif fd == self.srv.fileno():
                    self._accept()
                else:
                    c = next((x for x in self.clients if x.fileno() == fd), None)
                    if c is not None:
                        try:
                            if not c.recv(64):
                                self._drop(c)
                        except OSError:
                            self._drop(c)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--check"]:
        print(PROTOCOL)
        return 0
    cfg_path = DEFAULT_CONFIG
    if argv[:1] == ["--config"] and len(argv) > 1:
        cfg_path = Path(argv[1])
    if os.geteuid() != 0:
        print("Bu izleyici yalnız sistem birimi olarak root ile çalışır.", file=sys.stderr)
        return 2
    try:
        monitor = AccessMonitor(load_config(cfg_path))
        monitor.start()
    except (MonitorError, OSError, ValueError) as exc:
        print(f"Başlatılamadı: {exc}", file=sys.stderr)
        return 1
    print(f"{PROTOCOL}: {sum(len(e['rules']) for e in monitor.by_handle.values())} hedef izleniyor"
          f"{'; atlanan: ' + str(len(monitor.skipped)) if monitor.skipped else ''}"
          f" ({len(monitor.fans)} dosya sistemi; çalıştırma kimliği: {len(monitor.exec_marks)} yardımcı).", flush=True)
    for reason in monitor.exec_skipped[:4]:
        print(f"Çalıştırma kimliği eklenemedi: {reason}", flush=True)
    for reason in monitor.skipped[:8]:
        print(f"Atlanan hedef: {reason}", flush=True)
    monitor.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
