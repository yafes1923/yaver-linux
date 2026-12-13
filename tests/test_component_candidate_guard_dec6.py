"""Dec 6 GUI: after a successful packaging update in an isolated profile the scheduler started a Computer Use
comparison against an unverified ('') installed version and showed a raw `[Errno 2] …/current` failure."""
from __future__ import annotations

import unittest

from yaver_linux.component_update_bridge import computer_use_candidate_ready
from yaver_linux.computer_use import DIGESTS


class CandidateGuardTests(unittest.TestCase):
    def setUp(self):
        self.tag = sorted(DIGESTS)[-1]

    def test_unknown_installed_version_is_never_a_candidate(self):
        for installed in ("", None, "doğrulanamadı"):
            self.assertFalse(computer_use_candidate_ready(
                {"available": self.tag, "digest": DIGESTS[self.tag], "installed": installed}))

    def test_verified_older_version_still_gets_a_candidate(self):
        self.assertTrue(computer_use_candidate_ready(
            {"available": self.tag, "digest": DIGESTS[self.tag], "installed": "v0.0.1"}))
        self.assertFalse(computer_use_candidate_ready(
            {"available": self.tag, "digest": DIGESTS[self.tag], "installed": self.tag}))


class FailureMessageTests(unittest.TestCase):
    def test_errno_and_paths_stay_off_screen(self):
        from yaver_linux.component_update_bridge import component_failure_message
        msg = component_failure_message(FileNotFoundError(2, "Böyle bir dosya yok", "/tmp/x/managed-components/current"))
        self.assertNotIn("Errno", msg); self.assertNotIn("/tmp", msg)
        self.assertIn("gerekli bir dosya bulunamadı", msg)
        self.assertIn("Pocket", component_failure_message(ValueError("Pocket TTS ayrı Python sanal ortamı bulunamadı.")))


if __name__ == "__main__":
    unittest.main()
