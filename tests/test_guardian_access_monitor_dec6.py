"""Dec 6: optional root access monitor (fanotify FID mode) + unprivileged Yaver client.
No kernel calls here: the event parser, classification, owner-only socket rules, config allow-list and
the package-ownership verdict are tested with synthetic data."""
from __future__ import annotations

import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.actions import guardian_access_monitor as gm
from yaver_linux.agent import guardian_access_client as gc


def _event(mask, pid, handle, name):
    fh = struct.pack("=Ii", len(handle), 1) + handle
    body = struct.pack("=ii", 7, 9) + fh + name.encode() + b"\0"
    pad = (-(4 + len(body))) % 4
    info = struct.pack("=BBH", gm.FAN_EVENT_INFO_TYPE_DFID_NAME, 0, 4 + len(body) + pad) + body + b"\0" * pad
    meta_len = gm._META.size
    return gm._META.pack(meta_len + len(info), 3, 0, meta_len, mask, -1, pid) + info


DIR_KEY = struct.pack("=Ii", 8, 1) + b"ABCDEFGH"


def _monitor():
    m = gm.AccessMonitor({"owner_uid": 1000, "targets": []}, lib=object())
    m.by_handle = {DIR_KEY: {"dir": "/home/u/.config/BraveSoftware/Brave-Browser/Default",
                             "rules": [{"category": "browser_credentials", "label": "brave", "names": ["Login Data", "Cookies"]}]}}
    m._publish = lambda line: None
    return m


class ParserTests(unittest.TestCase):
    def test_fid_record_is_parsed_without_any_fd(self):
        recs = gm.parse_events(_event(gm.FAN_OPEN, 4242, b"ABCDEFGH", "Login Data"))
        self.assertEqual(recs, [{"mask": gm.FAN_OPEN, "pid": 4242, "handle": DIR_KEY, "name": "Login Data"}])

    def test_truncated_buffer_is_ignored(self):
        self.assertEqual(gm.parse_events(_event(gm.FAN_OPEN, 1, b"ABCDEFGH", "x")[:10]), [])


class MonitorTests(unittest.TestCase):
    def test_only_named_credential_files_are_reported_and_deduplicated(self):
        m = _monitor()
        buf = (_event(gm.FAN_OPEN, 50, b"ABCDEFGH", "Login Data") + _event(gm.FAN_OPEN, 50, b"ABCDEFGH", "History")
               + _event(gm.FAN_OPEN, 50, b"ABCDEFGH", "Login Data"))
        with mock.patch.object(gm, "describe_process", return_value={"pid": 50, "exe": "/tmp/x", "comm": "x", "uid": 1000, "gone": False}):
            out = m.handle_events(buf, now=1000.0)
        self.assertEqual([e["path"].rsplit("/", 1)[-1] for e in out], ["Login Data"])
        self.assertNotIn("content", json.dumps(out))

    def test_config_rejects_relative_and_unknown_categories(self):
        with self.assertRaises(gm.MonitorError):
            gm.validate_config({"owner_uid": 1000, "targets": [{"path": "rel/x", "category": "password_store"}]})
        with self.assertRaises(gm.MonitorError):
            gm.validate_config({"owner_uid": 1000, "targets": [{"path": "/x", "category": "everything"}]})

    def test_config_file_must_be_root_owned(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
            json.dump({"owner_uid": 1000, "targets": [{"path": "/etc/shadow", "category": "system_secrets"}]}, fh)
        try:
            if os.geteuid() != 0:
                with self.assertRaises(gm.MonitorError):
                    gm.load_config(Path(fh.name))
        finally:
            os.unlink(fh.name)


class SwappedFolderTests(unittest.TestCase):
    """The owner approved places in their own home. What such a name leads to later must not widen that."""

    class Kernel:
        def __init__(self):
            self.marked = []

        def fanotify_init(self, *_):
            return os.open("/dev/null", os.O_RDONLY)

        def fanotify_mark(self, _fan, _add, _mask, _at, path):
            self.marked.append(os.path.realpath(path.decode()))
            return 0

        def name_to_handle_at(self, _at, path, *_):
            self.marked.append(os.path.realpath(path.decode()))
            return 0

    def start(self, *targets):
        kernel = self.Kernel()
        monitor = gm.AccessMonitor(gm.validate_config({"owner_uid": 1000, "targets": list(targets)}), lib=kernel, socket_path=self.home / "s")
        monitor._mark_attested_execs = monitor._open_socket = lambda: None
        try:
            monitor.start()
        except gm.MonitorError:
            pass
        finally:
            for fan in monitor.fans.values():
                os.close(fan)
        return monitor, kernel.marked

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.home, self.outside = root / "home", root / "root"
        for base in (self.home / "a", self.outside):
            (base / ".ssh").mkdir(parents=True)
            (base / ".ssh/id").write_text("x")

    def target(self, path, names=None):
        return {"path": str(path), "category": "ssh_keys", "names": names}

    def test_the_approved_places_are_watched(self):
        opened = len(os.listdir("/proc/self/fd"))
        monitor, marked = self.start(self.target(self.home / "a/.ssh"), self.target(self.home / "a", [".gitconfig"]), self.target(self.home / "a/.ssh/id"))
        self.assertEqual(set(marked), {str(self.home / "a/.ssh"), str(self.home / "a/.ssh/id")})
        self.assertEqual([e["dir"] for e in monitor.by_handle.values()], [str(self.home / "a/.ssh")])
        self.assertEqual(len(os.listdir("/proc/self/fd")), opened)

    def test_a_folder_on_the_way_that_became_a_link_is_not_followed(self):
        (self.home / "a").rename(self.home / "old")
        (self.home / "a").symlink_to(self.outside)
        monitor, marked = self.start(self.target(self.home / "a/.ssh"), self.target(self.home / "a/.ssh/id"), self.target(self.home / "a/.ssh", ["id"]))
        self.assertEqual((marked, monitor.by_handle, len(monitor.skipped)), ([], {}, 3))

    def test_a_named_file_that_became_a_link_is_not_followed(self):
        (self.home / "a/.ssh/id").unlink()
        (self.home / "a/.ssh/id").symlink_to(self.outside / ".ssh/id")
        _monitor, marked = self.start(self.target(self.home / "a/.ssh", ["id"]), self.target(self.home / "a/.ssh/id"))
        self.assertNotIn(str(self.outside / ".ssh/id"), marked)


class ClientVerdictTests(unittest.TestCase):
    def _ev(self, exe, label="brave", gone=False):
        return {"kind": "open", "time": 10.0, "category": "browser_credentials", "label": label,
                "path": "/home/u/.config/BraveSoftware/Brave-Browser/Default/Login Data",
                "process": {"pid": 7, "exe": exe, "comm": "x", "uid": 1000, "gone": gone}}

    def _owner(self, mapping):
        return lambda p: mapping.get(p)

    def test_browser_reading_its_own_store_is_silent(self):
        own = self._owner({"/opt/brave-bin/brave": "brave-bin"})
        with mock.patch.object(gc.os.path, "exists", return_value=True):
            self.assertIsNone(gc.evaluate_event(self._ev("/opt/brave-bin/brave"), owner_fn=own))

    def test_unpackaged_reader_is_critical_even_if_named_like_the_browser(self):
        own = self._owner({"/opt/brave-bin/brave": "brave-bin"})
        with mock.patch.object(gc.os.path, "exists", return_value=True):
            f = gc.evaluate_event(self._ev("/home/u/.cache/brave"), owner_fn=own)
        self.assertEqual(f["severity"], "critical")
        self.assertFalse(f["evidence"]["content_read"])

    def test_other_packaged_program_is_reported_high(self):
        own = self._owner({"/opt/brave-bin/brave": "brave-bin", "/usr/bin/sqlite3": "sqlite"})
        with mock.patch.object(gc.os.path, "exists", return_value=True):
            f = gc.evaluate_event(self._ev("/usr/bin/sqlite3"), owner_fn=own)
        self.assertEqual((f["severity"], f["evidence"]["accessors"][0]["package"]), ("high", "sqlite"))

    def test_replayed_backlog_is_not_reported_twice(self):
        with tempfile.TemporaryDirectory() as td:
            found = []
            state = Path(td) / "last"
            c = gc.AccessEventClient(found.append, evaluate=lambda ev: {"x": ev["time"]}, state_file=state)
            line = json.dumps({"kind": "open", "time": 5.0})
            c.handle_line(line); c.handle_line(line)
            c2 = gc.AccessEventClient(found.append, evaluate=lambda ev: {"x": ev["time"]}, state_file=state)
            c2.handle_line(line)
        self.assertEqual(found, [{"x": 5.0}])

    def test_built_config_never_watches_a_whole_browser_profile(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            prof = home / ".config/BraveSoftware/Brave-Browser/Default"
            (prof / "Network").mkdir(parents=True)
            (prof / "Login Data").write_text("")
            (prof / "History").write_text("")
            (home / ".ssh").mkdir()
            cfg = gc.build_access_config(1000, home)
        by_path = {t["path"]: t for t in cfg["targets"]}
        self.assertEqual(by_path[str(prof)]["names"], ["Login Data"])
        self.assertNotIn(str(prof / "Network"), by_path)  # no Cookies file -> not watched at all
        self.assertIsNone(by_path[str(home / ".ssh")]["names"])
        gm.validate_config(cfg)


class InstallerTests(unittest.TestCase):
    def test_installer_refuses_paths_outside_the_approving_users_home(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("inst", Path(__file__).resolve().parents[1] / "tools/install_guardian_access_monitor.py")
        inst = importlib.util.module_from_spec(spec); spec.loader.exec_module(inst)
        home = Path(os.path.expanduser("~")).resolve()
        uid = os.getuid()
        ok = {"owner_uid": uid, "targets": [{"path": str(home / ".ssh")}, {"path": "/etc/shadow"}]}
        self.assertIs(inst.check_config(ok, uid), ok)
        with self.assertRaises(SystemExit):
            inst.check_config({"owner_uid": uid, "targets": [{"path": "/root/.ssh"}]}, uid)
        with self.assertRaises(SystemExit):
            inst.check_config({"owner_uid": uid + 1, "targets": []}, uid)


if __name__ == "__main__":
    unittest.main()
