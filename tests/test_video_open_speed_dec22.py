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


    def test_subject_comes_before_language(self):
        def rows(*titles):
            return "<script>var ytInitialData = " + json.dumps({"contents": [
                {"videoRenderer": {"videoId": f"{abs(hash(t)) % 10**11:011d}", "title": {"runs": [{"text": t}]}}} for t in titles]}) + ";</script>"

        def fetch(url):
            if "rk%C3%A7e" in url:
                return rows("Linux kurulumu için Türkçe anlatım ve öneriler", "BTRFS snapshot nasıl alınır, Türkçe anlatım")
            return rows("Btrfs snapshot guide")

        found = [v["title"] for v in search_videos("Btrfs snapshot", search_fn=mock.Mock(return_value=[]), fetch_fn=fetch)["videos"]]
        self.assertEqual(found, ["BTRFS snapshot nasıl alınır, Türkçe anlatım", "Btrfs snapshot guide",
                                 "Linux kurulumu için Türkçe anlatım ve öneriler"])


class SeekTests(unittest.TestCase):
    def test_seek_sends_a_64_bit_offset(self):
        from yaver_linux.agent.media_control import MprisMediaService

        service = MprisMediaService.__new__(MprisMediaService)
        positions = iter([10_000_000, 40_100_000])
        with mock.patch.object(service, "_get_prop", side_effect=lambda *a: next(positions)), \
                mock.patch("yaver_linux.agent.media_control.subprocess.run") as run, \
                mock.patch("yaver_linux.agent.media_control.time.sleep"):
            run.return_value.returncode = 0
            done = service._seek({"service": "org.mpris.MediaPlayer2.x", "identity": "X", "status": "Paused", "title": ""}, 30)
        self.assertTrue(done["verified"], done)
        self.assertEqual(run.call_args.args[0][-4:], ["Seek", "x", "--", "30000000"])


    def seek(self, positions, seconds, *, track="/x/1", length=500.0, status="Paused"):
        from yaver_linux.agent.media_control import MprisMediaService

        service = MprisMediaService.__new__(MprisMediaService)
        values = iter([p * 1_000_000 for p in positions])
        last = [0]

        def position(*_):
            last[0] = next(values, last[0])
            return last[0]

        with mock.patch.object(service, "_get_prop", side_effect=position), \
                mock.patch.object(service, "_track", return_value=(track, length)), \
                mock.patch.object(service, "_player_call", return_value=True) as call, \
                mock.patch("yaver_linux.agent.media_control.time.sleep"):
            return service._seek({"service": "s", "identity": "Brave", "status": status, "title": ""}, seconds), call

    def test_seek_uses_an_exact_position(self):
        done, call = self.seek([63, 93], 30)
        self.assertTrue(done["verified"])
        self.assertEqual(call.call_args.args[1:], ("SetPosition", "ox", "/x/1", "93000000"))

    def test_a_small_jump_that_never_happened_is_not_reported_as_done(self):
        """Review finding: two seconds lie inside the tolerance, so a player that ignored them looked right."""
        done, _ = self.seek([63, 63], 2)
        self.assertFalse(done["ok"])
        done, _ = self.seek([63, 65], 2)
        self.assertTrue(done["ok"])

    def test_a_shorter_jump_is_not_reported_as_done(self):
        """Brave answered "30 saniye ileri" with 5 seconds and Yaver said it was done."""
        done, _ = self.seek([63, 68], 30, track="")
        self.assertFalse(done["ok"])
        self.assertIn("istenen kadar sarmadı", done["summary"])

    def test_seek_stays_inside_the_video(self):
        self.assertEqual(self.seek([490, 499], 30)[1].call_args.args[-1], "499000000")
        self.assertEqual(self.seek([5, 0], -30)[1].call_args.args[-1], "0")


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

    def opened(self, titles, before):
        """Launch with a window whose title follows `titles`, one per look; returns the result and the seconds waited."""
        service = desktop_control.DesktopControlService.__new__(desktop_control.DesktopControlService)
        service.desktop_backend = mock.Mock()
        target = {"id": "brave-browser.desktop", "program": "/usr/bin/brave", "name": "Brave"}
        clock, looks = [100.0], iter(titles)
        last = [titles[0]]

        def windows(*_a, **_k):
            last[0] = next(looks, last[0])
            return [{"app_id": "brave-browser", "pid": 5, "title": last[0], "window_id": 9}]

        with mock.patch.multiple(
            service, create=True, _has_window_backend=lambda: True,
            _snapshot_all_window_keys=lambda: {("brave-browser", 5, t) for t in before},
            _file_handler_command=lambda *a, **k: (target, ["/usr/bin/brave", "x"]),
            _kwin_matching_windows=windows, _ensure_opened_window_foreground=lambda *a, **k: {"focus_verified": True},
        ), mock.patch.object(desktop_control.subprocess, "Popen") as popen, \
                mock.patch.object(desktop_control.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(desktop_control.time, "sleep", side_effect=lambda s: clock.__setitem__(0, clock[0] + s)):
            popen.return_value.wait.return_value = 0
            result = service._launch_validated_url("https://www.reddit.com/r/LinuxTurkey/submit", browser="brave")
        return result, clock[0] - 100.0

    def test_a_title_without_the_site_name_does_not_cost_the_full_wait(self):
        """Reddit's editor is titled "Şuraya gönder: r/LinuxTurkey": every open took 8 seconds."""
        page = "Şuraya gönder: r/LinuxTurkey - Brave"
        result, waited = self.opened(["Adsız - Brave"] * 6 + [page], ["Eski sayfa - Brave"])
        self.assertEqual(result["window_title"], page)
        self.assertFalse(result["page_verified"])
        self.assertLess(waited, 2.6)
        # The same page is already open in another tab.
        result, waited = self.opened(["Adsız - Brave"] * 2 + [page], [page])
        self.assertEqual(result["window_title"], page)
        self.assertLess(waited, 2.0)

    def test_the_default_browser_does_not_wait_for_a_name_the_title_never_has(self):
        service = desktop_control.DesktopControlService.__new__(desktop_control.DesktopControlService)
        clock = [100.0]
        rows = [{"app_id": "org.kde.kate", "pid": 3, "title": "yeni.md — Kate", "window_id": 2},
                {"app_id": "brave-browser", "pid": 5, "title": "Donanım | Test - Brave", "window_id": 9}]
        service.desktop_backend = mock.Mock(list_windows=lambda **k: {"windows": rows})
        with mock.patch.multiple(
            service, create=True, _has_window_backend=lambda: True,
            _snapshot_all_window_keys=lambda: {("brave-browser", 5, "Eski - Brave")},
            _ensure_opened_window_foreground=lambda *a, **k: {"focus_verified": True},
        ), mock.patch.object(desktop_control.subprocess, "Popen") as popen, \
                mock.patch.object(desktop_control.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(desktop_control.time, "sleep", side_effect=lambda s: clock.__setitem__(0, clock[0] + s)):
            popen.return_value.wait.return_value = 0
            result = service._launch_validated_url("https://ornek.org/forums/donanim/")
        self.assertEqual(result["window_title"], "Donanım | Test - Brave")
        self.assertLess(clock[0] - 100.0, 1.5)

    def test_a_general_word_means_the_default_browser_and_an_unknown_name_is_refused(self):
        from yaver_linux.security import PolicyError
        service = desktop_control.DesktopControlService.__new__(desktop_control.DesktopControlService)
        service.desktop_backend = mock.Mock(list_windows=lambda **k: {"windows": []})
        handler = mock.Mock(side_effect=PolicyError("Bu adla kurulu uygulama bulamadım."))
        with mock.patch.multiple(service, create=True, _has_window_backend=lambda: False, _file_handler_command=handler,
                                 _browser_profile_root=None), \
                mock.patch.object(desktop_control.subprocess, "Popen") as popen, \
                mock.patch.object(desktop_control.time, "sleep"):
            popen.return_value.wait.return_value = 0
            opened = lambda: [c.args[0] for c in popen.call_args_list if "https://ornek.org/" in c.args[0]]
            service._launch_validated_url("https://ornek.org/", browser="Default_Browser")
            handler.assert_not_called()
            self.assertEqual(len(opened()), 1)
            # A browser asked for by name is never replaced silently.
            for name, isolated in (("tor browser", False), ("default", True)):
                with self.assertRaisesRegex(PolicyError, "boş bırak"):
                    service._launch_validated_url("https://ornek.org/", browser=name, isolated=isolated)
            self.assertEqual(len(opened()), 1)

    def test_another_tab_of_the_same_site_is_not_the_opened_page(self):
        old, new = "r/LinuxTurkey : reddit - Brave", "Gönderi oluştur : reddit - Brave"
        result, _ = self.opened([old] * 3 + ["Adsız - Brave"] * 2 + [new], [old])
        self.assertEqual(result["window_title"], new)
        # The page was already in front and only came to the front again: its title is right after a short look.
        result, waited = self.opened([old], [old])
        self.assertEqual(result["window_title"], old)
        self.assertLess(waited, 2.2)

    def test_an_empty_tab_or_the_old_page_is_not_taken_for_the_opened_page(self):
        self.assertGreater(self.opened(["Adsız - Brave"], ["Eski sayfa - Brave"])[1], 7)
        result, waited = self.opened(["Eski sayfa - Brave"], ["Eski sayfa - Brave"])
        self.assertFalse(result["window_verified"])
        self.assertGreater(waited, 7)


if __name__ == "__main__":
    unittest.main()
