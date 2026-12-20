"""Faz 6 Görev 5/11 (2026-12-19, modelsiz): dosya/klasör/konum niyeti ve toplu masaüstü adımının gerçek sonucu."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.actions.catalog import recognize
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.turn_outcome import assess_turn_outcome
from yaver_linux.path_intent import path_purpose


class PurposeTests(unittest.TestCase):
    def test_object_of_the_verb_decides(self):
        for text, want in (
            ("resimlerin dosya yolunu aç", "location"), ("Raporun konumunu açar mısın", "location"),
            ("bu fotoğrafların bulunduğu klasörü aç", "location"), ("onu klasöründe göster", "location"),
            ("İNDİRDİĞİN DOSYANIN DİZİNİNİ AÇ LÜTFEN", "location"),
            ("Resimler klasöründeki logoyu aç", "open"), ("masaüstü konumundaki tabloyu aç", "open"),
            ("bütçe tablosunu aç", "open"), ("afişi görüntüle", "view"), ("notları düzenle", "edit"),
            ("dosya yolunu yaz", ""), ("resim düzenleyicisi öner", ""), ("raporu aç ve klasörünü göster", ""),
        ):
            self.assertEqual(path_purpose(text), want, text)


class RouterTests(unittest.TestCase):
    def test_path_objects_are_not_app_names(self):
        for text in ("resimlerin dosya yolunu aç", "notlar.txt dosyasını aç", "bütçe.xlsx aç", "raporları aç",
                     "oluşturduğun dosyayı aç"):
            self.assertNotEqual((recognize(text) or ("",))[0], "desktop.open", text)

    def test_apps_still_open_directly(self):
        for text, app in (("dolphin aç", "dolphin"), ("Gwenview'i aç", "gwenview"), ("Kate aç", "kate")):
            self.assertEqual(recognize(text), ("desktop.open", {"app": app}))

    def test_literal_and_standard_folders_need_no_model(self):
        with tempfile.TemporaryDirectory(dir=Path.home(), prefix="yaver-test-") as td:
            f = Path(td) / "a.svg"
            f.write_text("<svg/>")
            self.assertEqual(recognize(f"{f} dosyasının konumunu aç"), ("path.open", {"path": td}))
            self.assertEqual(recognize(f"{td} klasörünü aç"), ("path.open", {"path": td}))
        with tempfile.TemporaryDirectory() as td, mock.patch(
                "yaver_linux.agent.xdg_paths.resolve_xdg_dir", return_value=Path(td)):
            self.assertEqual(recognize("Belgeler klasörümü aç"), ("path.open", {"path": td}))
        self.assertNotEqual((recognize("/etc klasörünü aç") or ("",))[0], "path.open")


class LocalPlaceTests(unittest.TestCase):
    def test_standard_folder_opens_without_model_only_in_root(self):
        from yaver_linux.agent.local_fast_path import classify_desktop_fast_path, execute_desktop_fast_path
        with tempfile.TemporaryDirectory(dir=Path.home(), prefix="yaver-test-") as td:
            text = f"{td.replace(str(Path.home()), '~')} klasörünü aç"
            self.assertIsNone(classify_desktop_fast_path(text, mode_is_root=False))
            route = classify_desktop_fast_path(text, mode_is_root=True)
            self.assertEqual((route.kind, route.target), ("open_place", td))
            agent = mock.Mock()
            for verified, word in ((True, "açıldı"), (False, "doğrulayamadım")):
                agent.desktop.open_path.return_value = {"ok": True, "verified": verified}
                out = execute_desktop_fast_path(route, agent)
                self.assertIn(word, out[0])
            agent.desktop.launch_app.assert_not_called()
        self.assertIsNone(classify_desktop_fast_path("~/.ssh klasörünü aç", mode_is_root=True))


class OpenPathTests(unittest.TestCase):
    def setUp(self):
        from yaver_linux.agent.desktop_control import DesktopControlService
        from yaver_linux.agent.files import FileOperationService
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name).resolve()
        for n in ("a.svg", "b.svg", "betik.sh", "c.py"):
            (self.root / n).write_text("x")
        self.dc = DesktopControlService(file_service=FileOperationService(self.root))
        self.spawned, self.shown = [], []
        real = mock.Mock(returncode=0)
        real.communicate.return_value = ("", "")
        for p in (mock.patch("yaver_linux.agent.desktop_control.subprocess.Popen",
                             side_effect=lambda cmd, **k: self.spawned.append(cmd) or real),
                  mock.patch.object(type(self.dc), "_show_in_file_manager",
                                    side_effect=lambda files: self.shown.append(files) or True)):
            p.start()
            self.addCleanup(p.stop)

    def _open(self, path, **kw):
        return self.dc.open_path(path, root_override=self.root, wait_window_s=0, **kw)

    def test_location_shows_the_folder_and_never_the_file(self):
        r = self._open("a.svg", purpose="location", paths=["b.svg"])
        self.assertEqual(self.shown, [[self.root / "a.svg", self.root / "b.svg"]])
        self.assertEqual(r["target_path"], str(self.root))
        self.assertFalse(any(".svg" in " ".join(c) for c in self.spawned), self.spawned)

    def test_location_of_scripts_is_allowed_but_running_them_is_not(self):
        from yaver_linux.security import PolicyError
        for n in ("betik.sh", "c.py"):
            self.assertEqual(self._open(n, purpose="location")["target_path"], str(self.root))
        with self.assertRaises(PolicyError):
            self._open("betik.sh")

    def test_open_still_opens_the_file(self):
        self._open("a.svg")
        self.assertFalse(self.shown)
        self.assertIn(str(self.root / "a.svg"), " ".join(self.spawned[0]))


class RequestedWindowStaysOpenTests(unittest.TestCase):
    def setUp(self):
        from yaver_linux.agent.desktop_control import DesktopControlService
        self.dc = DesktopControlService()
        self.closed = []
        for p in (mock.patch.object(self.dc, "_close_tracked_entry",
                                    side_effect=lambda e: self.closed.append(e["title"]) or {"ok": True}),
                  mock.patch("psutil.pid_exists", return_value=True)):
            p.start()
            self.addCleanup(p.stop)

    def _opened(self, title="afisler", pid=4_100_001, tool="desktop.open_path"):
        self.dc._record_jarvis_opened_window(app_id="org.kde.dolphin", app_name="org.kde.dolphin", pid=pid,
                                             title=title, source_tool=tool)

    def test_requested_folder_survives_this_and_later_turns(self):
        for text in ("Afişlerin dosya yolunu aç", "raporu aç ve klasörünü göster"):
            self._opened()
            self.dc.cleanup_temporary_helper_windows(text)
            self.dc.cleanup_temporary_helper_windows("bugün hava nasıl?")
            self.assertEqual(self.closed, [], text)
            self._opened("başka sekme")  # aynı süreç yeniden kaydedilse de kullanıcının penceresidir
            self.dc.cleanup_temporary_helper_windows("en büyük klasör hangisi?")
            self.assertEqual(self.closed, [], text)

    def test_helper_window_of_a_question_is_still_closed(self):
        self._opened()
        self.dc.cleanup_temporary_helper_windows("Ev dizinimde en büyük klasör hangisi?")
        self.assertEqual(self.closed, ["afisler"])

    def test_locally_opened_window_is_kept(self):
        from yaver_linux.agent.local_fast_path import DesktopFastPathRoute, execute_desktop_fast_path

        for kind, method in (("open_place", "open_path"), ("app_launch", "launch_app")):
            def opened(*_a, _tool=f"desktop.{method}", **_k):
                self._opened(tool=_tool)
                return {"ok": True, "verified": True, "summary": "Açıldı."}
            with (mock.patch.object(self.dc, method, side_effect=opened),
                  mock.patch.object(self.dc, "resolve_app", return_value={"id": "x"}, create=True)):
                self.assertTrue(execute_desktop_fast_path(DesktopFastPathRoute(kind=kind, target=str(Path.home())),
                                                          mock.Mock(desktop=self.dc)))
            self.dc.cleanup_temporary_helper_windows("bugün hava nasıl?")
            self.assertEqual(self.closed, [], kind)
            self.dc._jarvis_opened_windows.clear()


class BatchOutcomeTests(unittest.TestCase):
    OK = {"ok": True, "verified": True, "snapshot_id": "s"}
    SENT = {"ok": True, "verified": False}

    def _batch(self, *steps, state=None):
        b = DesktopBackendAdapter()
        with (mock.patch.object(b, "portal_type_text", return_value=dict(self.SENT)),
              mock.patch.object(b, "portal_press_key", return_value=dict(self.SENT)),
              mock.patch.object(b, "get_app_state", return_value=dict(state or self.OK)),
              mock.patch.object(b, "activate_window", return_value=dict(self.OK)),
              mock.patch("yaver_linux.agent.desktop_backend.DesktopInputLease")):
            return b.portal_run_batch(steps=list(steps), delay_ms=0)

    FOCUS = {"action": "focus_app", "args": {"app_id": "kate"}}
    TYPE = {"action": "type_text", "args": {"text": "x"}}
    LOOK = {"action": "get_app_state", "args": {"app_id": "kate"}}

    def test_observation_is_reported_but_never_called_proof(self):
        r = self._batch(self.FOCUS, self.TYPE, self.LOOK)
        self.assertTrue(r["observed_after_input"])
        self.assertFalse(r["verified"], "girdi sonrası bakmak tek başına kanıt değildir")

    def test_unobserved_or_failed_steps(self):
        for steps in ((self.FOCUS, self.TYPE), (self.LOOK, self.TYPE), (self.TYPE, {"sleep_ms": 1})):
            self.assertFalse(self._batch(*steps)["observed_after_input"])
        r = self._batch(self.TYPE, self.LOOK, state={"ok": False, "error": "yok"})
        self.assertFalse(r["ok"] or r["observed_after_input"])

    @staticmethod
    def _turn_status(*recs):
        rs = [RuntimeToolRecord(f"c{i}", c, c, "n", ok=ok, summary_tr=c, verified=v) for i, (c, ok, v) in enumerate(recs)]
        ro = {"clipboard.read", "web.search", "files.read_text"}
        return assess_turn_outcome(rs, is_read_only=lambda c: c in ro).status

    def test_typed_text_read_back_from_clipboard_completes_the_turn(self):
        batch = ("desktop.run_batch", True, False)
        self.assertEqual(self._turn_status(batch, ("clipboard.read", True, True)), "completed")
        self.assertEqual(self._turn_status(batch, ("files.read_text", True, True)), "completed")
        self.assertEqual(self._turn_status(batch), "failed")
        for seen, want in ((True, "completed"), (False, "failed")):
            r = RuntimeToolRecord("c", "desktop.run_batch", "t", "n", ok=True, summary_tr="", verified=False,
                                  data={"observed_after_input": seen})
            self.assertEqual(assess_turn_outcome([r], is_read_only=lambda c: False).status, want)
        self.assertEqual(self._turn_status(batch, ("web.search", True, True)), "failed", "ilgisiz kanıt sayılmaz")
        self.assertEqual(self._turn_status(("desktop.run_batch", False, False), ("clipboard.read", True, True)), "failed")


if __name__ == "__main__":
    unittest.main()
