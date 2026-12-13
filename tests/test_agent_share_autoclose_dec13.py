"""A screen share the model opened by itself for another task is closed when the task ends (2026-12-13 live)."""
import unittest
from types import SimpleNamespace as R

from yaver_linux.controller import _agent_opened_share_to_close


class AgentShareAutoCloseTests(unittest.TestCase):
    def test_share_opened_for_network_diagnosis_is_closed(self):
        recs = [R(capability="system.network_quality", ok=True), R(capability="desktop.screen_share_start", ok=True)]
        self.assertTrue(_agent_opened_share_to_close(recs, "İnternetim yavaş, yükleme hızını da ölç", "completed"))
        self.assertTrue(_agent_opened_share_to_close(recs, "İnternetim yavaş", "partial"))

    def test_owner_requested_share_stays_open(self):
        recs = [R(capability="desktop.screen_share_start", ok=True)]
        self.assertFalse(_agent_opened_share_to_close(recs, "Ekranımı paylaş ve Brave'deki sayfaya bak", "completed"))

    def test_failed_start_or_waiting_approval_changes_nothing(self):
        self.assertFalse(_agent_opened_share_to_close([R(capability="desktop.screen_share_start", ok=False)], "hız ölç", "completed"))
        self.assertFalse(_agent_opened_share_to_close([R(capability="desktop.screen_share_start", ok=True)], "hız ölç", "awaiting_approval"))
        self.assertFalse(_agent_opened_share_to_close([R(capability="desktop.click", ok=True)], "hız ölç", "completed"))


if __name__ == "__main__":
    unittest.main()
