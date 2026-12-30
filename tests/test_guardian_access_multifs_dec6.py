"""Dec 6 real install: on btrfs, /home (@home) and / (@) are different subvolumes with different fsids. One FID-mode
fanotify group refuses marks across fsids (EXDEV), so /etc/shadow, /etc/gshadow and /etc/sudoers were skipped.
The monitor must open one fanotify group per filesystem and read all of them."""
from __future__ import annotations

import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.actions import guardian_access_monitor as gm


class FakeLib:
    """fanotify that, like the kernel, rejects a mark whose filesystem differs from the group's first mark."""

    def __init__(self, devs):
        self.devs = devs
        self.next_fd = 100
        self.group_dev: dict[int, int] = {}
        self.marks: list[tuple[int, str]] = []

    def fanotify_init(self, flags, event_flags):
        self.next_fd += 1
        return self.next_fd

    def fanotify_mark(self, fan, flags, mask, dirfd, path):
        path = os.path.realpath(path.decode())
        dev = self.devs[str(Path(path).parent) if Path(path).is_file() else path]
        if self.group_dev.setdefault(fan, dev) != dev:
            gm.ctypes.set_errno(errno.EXDEV)
            return -1
        self.marks.append((fan, path))
        return 0


class MultiFilesystemTests(unittest.TestCase):
    def test_targets_on_two_filesystems_are_both_watched(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            (Path(b) / "shadow").write_text("")
            devs = {a: 1, b: 2}
            lib = FakeLib(devs)
            cfg = {"owner_uid": 1000, "targets": [
                {"path": a, "category": "password_store", "label": "kwallet", "names": None},
                {"path": str(Path(b) / "shadow"), "category": "system_secrets", "label": "system", "names": None}]}
            m = gm.AccessMonitor(cfg, lib=lib)
            with mock.patch.object(gm, "dir_handle_key", side_effect=lambda _l, p: os.path.realpath(p).encode()), \
                    mock.patch.object(gm, "filesystem_key", side_effect=lambda p: devs[os.path.realpath(p)]), \
                    mock.patch.object(gm.AccessMonitor, "_open_socket", lambda self: None):
                m.start()
            self.assertEqual(m.skipped, [])
            self.assertEqual(len(m.fans), 2)
            self.assertEqual(len({fan for fan, _ in lib.marks}), 2)
            self.assertEqual(sorted(r["label"] for e in m.by_handle.values() for r in e["rules"]), ["kwallet", "system"])


if __name__ == "__main__":
    unittest.main()
