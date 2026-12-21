"""YouTube isteği 36 sn sürdü (2026-12-22): iki web araması 4,5 sn, açılan sayfanın başlığını boşuna bekleme 7,5 sn."""
import json
import unittest
from unittest import mock

from yaver_linux.agent import desktop_control
from yaver_linux.agent.video_research import search_videos


def page(n):
    rows = [{"videoRenderer": {"videoId": f"abcdefghi{i:02d}", "title": {"runs": [{"text": f"Btrfs anlatım {i}"}]},
                               "ownerText": {"runs": [{"text": "Kanal"}]}, "lengthText": {"simpleText": "5:00"}}} for i in range(n)]
    return "<script>var ytInitialData = " + json.dumps({"contents": rows}) + ";</script>"


class VideoSearchTests(unittest.TestCase):
    def test_youtube_answers_without_web_search(self):
        web = mock.Mock(return_value=[])
        found = search_videos("Btrfs", search_fn=web, fetch_fn=lambda url: page(6))
        self.assertGreaterEqual(len(found["videos"]), 3)
        web.assert_not_called()

    def test_web_search_still_covers_a_youtube_failure(self):
        web = mock.Mock(return_value=[{"url": "https://www.youtube.com/watch?v=abcdefghi00", "title": "Btrfs"}])
        found = search_videos("Btrfs", search_fn=web, fetch_fn=mock.Mock(side_effect=OSError("ağ yok")))
        self.assertTrue(found["ok"])
        web.assert_called()


class OpenedPageTests(unittest.TestCase):
    def test_page_title_from_kwin_ends_the_wait(self):
        service = desktop_control.DesktopControlService.__new__(desktop_control.DesktopControlService)
        service.desktop_backend = mock.Mock()
        window = {"app_id": "brave-browser", "pid": 5, "title": "Big Buck Bunny - YouTube - Brave", "window_id": 9}
        target = {"id": "brave-browser.desktop", "program": "/usr/bin/brave", "name": "Brave"}
        with mock.patch.multiple(
            service, create=True, _has_window_backend=lambda: True, _snapshot_all_window_keys=lambda: {("brave-browser", 5, "Yeni sekme")},
            _file_handler_command=lambda *a, **k: (target, ["/usr/bin/brave", "x"]),
            _kwin_matching_windows=lambda *a, **k: [window],
            _matching_windows=lambda *a, **k: [{**window, "title": "Brave"}],
            _ensure_opened_window_foreground=lambda *a, **k: {"focus_verified": True},
        ), mock.patch.object(desktop_control.subprocess, "Popen") as popen, \
                mock.patch.object(desktop_control.time, "sleep", side_effect=AssertionError("boşuna bekledi")):
            popen.return_value.wait.return_value = 0
            opened = service._launch_validated_url("https://www.youtube.com/watch?v=YE7VzlLtp-4", browser="brave")
        self.assertTrue(opened["page_verified"])


if __name__ == "__main__":
    unittest.main()
