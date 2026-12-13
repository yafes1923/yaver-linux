"""The Software page 'Güncellemeleri önizle' button must stop at the preview, even in Root mode: a full system
update reaches Polkit only after the owner approves the shown plan (chat requests keep their own route)."""
from __future__ import annotations

import unittest
from types import SimpleNamespace

from yaver_linux.controller import Controller
from yaver_linux.security import Mode


class _Pkgs:
    busy = False

    def __init__(self):
        self.calls = []
        self.next_direct = None

    def set_next_direct_polkit(self, v):
        self.next_direct = v

    def prepare(self, *a, **kw):
        self.calls.append((a, kw))
        return True


class PreviewButtonTests(unittest.TestCase):
    def test_root_mode_preview_does_not_go_straight_to_polkit(self):
        pk = _Pkgs()
        fake = SimpleNamespace(_packages=pk, _mode=Mode.ROOT, _record=lambda *a: None,
                               stateChanged=SimpleNamespace(emit=lambda: None))
        Controller.requestSystemUpdatePreview(fake)
        self.assertEqual(len(pk.calls), 1)
        args, kw = pk.calls[0]
        self.assertEqual(args[0], "update")
        self.assertIs(kw.get("direct_polkit"), False)
        self.assertNotEqual(pk.next_direct, True)


class RecordedStatesAreStorableTests(unittest.TestCase):
    def test_every_state_packages_records_is_accepted_by_the_store(self):
        import re
        from pathlib import Path
        from yaver_linux.actions.store import STATES
        src = (Path(__file__).resolve().parents[1] / "src/yaver_linux/actions/packages.py").read_text(encoding="utf-8")
        literals = set(re.findall(r"self\._record\('([^']+)'", src))
        literals |= set(re.findall(r"self\._finish\('([^']+)'", src))
        literals |= set(re.findall(r"'([^']+)' if direct else", src))
        self.assertTrue(literals)
        self.assertEqual(sorted(literals - set(STATES)), [])


if __name__ == "__main__":
    unittest.main()
