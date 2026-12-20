"""Transient paste keeps the owner's clipboard: images/files/text are restored, a newer copy made
by the owner during the paste is never overwritten, password-manager content stays out of history."""
from __future__ import annotations

import subprocess
import unittest

from yaver_linux.agent.portal_input import _restore_clipboard, _snapshot_clipboard

TEXT_ALIASES = ("text/plain", "text/plain;charset=utf-8", "UTF8_STRING", "TEXT", "STRING")


class FakeClipboard:
    def __init__(self, offers):
        self.offers = dict(offers)
        self.copies = []

    def run(self, argv, input=None, **kw):
        if argv[0] == "wl-paste":
            if "--list-types" in argv:
                return subprocess.CompletedProcess(argv, 0, "\n".join(self.offers).encode(), b"")
            t = argv[argv.index("--type") + 1]
            if t in self.offers:
                return subprocess.CompletedProcess(argv, 0, self.offers[t], b"")
            return subprocess.CompletedProcess(argv, 1, b"", b"no")
        if argv == ["wl-copy", "--clear"]:
            self.offers = {}
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        if argv[0] == "wl-copy":
            t = argv[argv.index("--type") + 1]
            self.copies.append((t, input, "--sensitive" in argv))
            self.offers = {a: input for a in TEXT_ALIASES} if t.startswith("text/plain") else {t: input}
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        if argv[-1].endswith("clipboard_owner.py"):
            from yaver_linux.agent.clipboard_owner import decode_payload
            self.owner_calls = getattr(self, "owner_calls", 0) + 1
            self.offers = dict(decode_payload(input))
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        raise AssertionError(argv)


class ClipboardRestoreTests(unittest.TestCase):
    def roundtrip(self, offers, *, user_copies_meanwhile=None):
        cb = FakeClipboard(offers)
        snap = _snapshot_clipboard("wl-paste", run=cb.run)
        ours = "Merhaba dünya".encode()
        cb.run(["wl-copy", "--sensitive", "--type", "text/plain;charset=utf-8"], input=ours)
        if user_copies_meanwhile is not None:
            cb.offers = dict(user_copies_meanwhile)
        _restore_clipboard("wl-copy", "wl-paste", snap, ours, "text/plain;charset=utf-8", run=cb.run)
        return cb

    def test_nothing_of_ours_stays_when_the_clipboard_was_empty(self):
        self.assertEqual(self.roundtrip({}).offers, {})

    def test_our_own_leftover_is_not_taken_for_the_owners_secret(self):
        from yaver_linux.agent import portal_input as pi
        hint = {"x-kde-passwordManagerHint": b"secret"}
        pi._OWN_PAYLOADS.append(pi._payload_digest("Yaver metni".encode()))
        self.assertTrue(_snapshot_clipboard("wl-paste", run=FakeClipboard({"text/plain": "Yaver metni".encode(), **hint}).run)["own"])
        cb = self.roundtrip({"text/plain": "Yaver metni".encode(), **hint})
        self.assertEqual(cb.offers, {})
        # A real password-manager entry is still the owner's: recognised as sensitive and given back with its hint.
        cb = self.roundtrip({"text/plain": b"sahibin-parolasi", **hint})
        self.assertEqual(cb.offers.get("text/plain"), b"sahibin-parolasi")
        self.assertIn("x-kde-passwordManagerHint", cb.offers)

    def test_image_is_restored_as_image(self):
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
        cb = self.roundtrip({"image/png": png})
        self.assertEqual(cb.offers, {"image/png": png})

    def test_file_list_is_restored(self):
        uris = b"file:///home/u/Belgeler/a.pdf\r\n"
        cb = self.roundtrip({"text/uri-list": uris, "x-special/gnome-copied-files": b"copy\nfile:///home/u/Belgeler/a.pdf"})
        self.assertEqual(cb.offers.get("text/uri-list"), uris)

    def test_plain_text_is_restored(self):
        cb = self.roundtrip({a: b"eski metin" for a in TEXT_ALIASES})
        self.assertEqual(cb.offers["text/plain"], b"eski metin")

    def test_newer_copy_by_the_owner_is_left_alone(self):
        newer = {a: b"kullanicinin yeni kopyasi" for a in TEXT_ALIASES}
        cb = self.roundtrip({"image/png": b"\x89PNGx"}, user_copies_meanwhile=newer)
        self.assertEqual(cb.offers["text/plain"], b"kullanicinin yeni kopyasi")
        self.assertEqual(len(cb.copies), 1)  # only our own paste payload

    def test_password_manager_content_is_restored_as_sensitive(self):
        offers = {a: b"s3cret" for a in TEXT_ALIASES}
        offers["x-kde-passwordManagerHint"] = b"secret"
        cb = self.roundtrip(offers)
        self.assertEqual(cb.offers["x-kde-passwordManagerHint"], b"secret")  # hint kept -> Klipper skips history
        self.assertEqual(cb.offers["text/plain"], b"s3cret")

    def test_rich_text_keeps_every_representation(self):
        offers = {"text/html": b"<b>kal\xc4\xb1n</b>", "text/plain;charset=utf-8": "kalın".encode(),
                  "application/x-qt-richtext": b"<b>kal\xc4\xb1n</b>", "TARGETS": b"x"}
        cb = self.roundtrip(offers)
        self.assertEqual(cb.owner_calls, 1)
        self.assertEqual(set(cb.offers), {"text/html", "text/plain;charset=utf-8", "application/x-qt-richtext"})
        self.assertEqual(cb.offers["text/html"], offers["text/html"])

    def test_empty_clipboard_is_not_restored(self):
        cb = self.roundtrip({})
        self.assertEqual(len(cb.copies), 1)


if __name__ == "__main__":
    unittest.main()
