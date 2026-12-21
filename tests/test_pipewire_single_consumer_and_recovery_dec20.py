"""PipeWire tekil tüketici değişmezi, OpenPipeWireRemote kurtarması ve güvenli alternatif yöntem testleri."""
from __future__ import annotations

from contextlib import contextmanager
import io
import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.portal import LivePipeWireStream, PipeWireFrameReadError, PortalSession
from yaver_linux.actions.screen_share import FrameJob, ScreenShareSession
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter


def _make_sample_jpeg(color=(42, 118, 204), size=(64, 48)) -> bytes:
    img = Image.new("RGB", size, color)
    # Uniform tek renk siyah/boş algılamasına takılmaması için belirgin desen çiz
    px = img.load()
    for y in range(0, size[1], 4):
        for x in range(0, size[0], 4):
            px[x, y] = (230, 230, 230)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _make_sample_png(color=(42, 118, 204), size=(64, 48)) -> bytes:
    img = Image.new("RGB", size, color)
    px = img.load()
    for y in range(0, size[1], 4):
        for x in range(0, size[0], 4):
            px[x, y] = (230, 230, 230)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeLongRunningProc:
    """Sürekli pipewiresrc alt sürecini simüle eder ve eşzamanlı aktif süreç sayısını izler."""

    def __init__(self, tracker: dict, initial_bytes: bytes = b""):
        self._tracker = tracker
        self._ended = threading.Event()
        self.returncode = None
        r_fd, w_fd = os.pipe()
        self._w_fd = w_fd
        self.stdout = os.fdopen(r_fd, "rb", buffering=0)
        with tracker["lock"]:
            tracker["starts"] += 1
            tracker["active"] += 1
            tracker["max_active"] = max(tracker["max_active"], tracker["active"])
        if initial_bytes:
            try:
                os.write(w_fd, initial_bytes)
            except OSError:
                pass

    def poll(self):
        return self.returncode

    def _finish(self):
        if self.returncode is not None:
            return
        self.returncode = 0
        self._ended.set()
        if self._w_fd >= 0:
            try:
                os.close(self._w_fd)
            except OSError:
                pass
            self._w_fd = -1
        with self._tracker["lock"]:
            self._tracker["active"] = max(0, self._tracker["active"] - 1)

    def send_signal(self, _sig):
        self._finish()

    def terminate(self):
        self._finish()

    def kill(self):
        self._finish()

    def wait(self, timeout=None):
        self._ended.wait(timeout=timeout)
        return self.returncode if self.returncode is not None else 0


class PipeWireSingleConsumerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def test_live_stream_exclusive_consumer_stops_continuous_and_blocks_restart(self):
        tracker = {"lock": threading.Lock(), "active": 0, "max_active": 0, "starts": 0}
        jpeg = _make_sample_jpeg()
        r_fd, w_fd = os.pipe()
        try:
            stream = LivePipeWireStream(
                r_fd,
                42,
                fps=12,
                process_factory=lambda _fd, _node, _fps: _FakeLongRunningProc(tracker, jpeg),
                autostart=True,
                change_channel=False,
                adaptive_load=False,
            )
            try:
                got = stream.latest_frame(max_age_s=2.0, wait_timeout_s=1.0)
                self.assertIsNotNone(got)
                self.assertEqual(tracker["active"], 1)

                with stream.exclusive_consumer(timeout=1.5) as acquired:
                    self.assertTrue(acquired)
                    self.assertEqual(tracker["active"], 0)
                    # Harici tüketici kilitliyken başka bir çağrı sürekli akışı yeniden başlatamaz.
                    stream.start()
                    stream.touch()
                    time.sleep(0.05)
                    self.assertEqual(tracker["active"], 0)
                    self.assertTrue(stream.has_active_consumer)

                self.assertFalse(stream.has_active_consumer)
                self.assertEqual(tracker["max_active"], 1)

                # Kilit bırakılınca sürekli akış tekrar güvenle uyanabilir.
                stream.start()
                got2 = stream.latest_frame(max_age_s=2.0, wait_after_seq=got[0], wait_timeout_s=1.0)
                self.assertIsNotNone(got2)
                self.assertEqual(tracker["max_active"], 1)
            finally:
                stream.stop()
        finally:
            os.close(r_fd)
            os.close(w_fd)

    def test_live_stream_no_deadlock_when_suspend_races_with_start(self):
        tracker = {"lock": threading.Lock(), "active": 0, "max_active": 0, "starts": 0}
        jpeg = _make_sample_jpeg()
        r_fd, w_fd = os.pipe()
        try:
            stream = LivePipeWireStream(
                r_fd,
                42,
                fps=12,
                process_factory=lambda _fd, _node, _fps: _FakeLongRunningProc(tracker, jpeg),
                autostart=False,
                change_channel=False,
                adaptive_load=False,
            )
            try:
                t0 = time.monotonic()
                for _ in range(5):
                    stream.start()
                    self.assertTrue(stream.suspend_continuous(timeout=1.0))
                    self.assertEqual(tracker["active"], 0)
                elapsed = time.monotonic() - t0
                # Deadlock olsaydı her iterasyon ~1s timeout yerdi (>5s).
                self.assertLess(elapsed, 2.5)
                self.assertLessEqual(tracker["max_active"], 1)
            finally:
                stream.stop()
        finally:
            os.close(r_fd)
            os.close(w_fd)

    def test_scroll_45hz_burst_does_not_trigger_adaptive_ondemand_or_second_consumer(self):
        """desktop.scroll sonrası >45 Hz damage burst penceresi sürekli akışı durdurup 2. tüketici açmamalı."""
        r_fd, w_fd = os.pipe()
        ch_r, ch_w = os.pipe()
        try:
            stream = LivePipeWireStream(
                r_fd,
                42,
                fps=12,
                autostart=False,
                change_channel=True,
                adaptive_load=True,
                load_checker=lambda: False,
            )
            try:
                reader_thread = threading.Thread(target=stream._read_change, args=(ch_r,), daemon=True)
                reader_thread.start()
                frame_size = LivePipeWireStream.CHANGE_SIZE[0] * LivePipeWireStream.CHANGE_SIZE[1]
                gray_frame = b"\x55" * frame_size
                # 50 Hz (~15-18 ms aralıklarla) 18 ardışık kaydırma damage karesi gönder
                for _ in range(18):
                    os.write(ch_w, gray_frame)
                    time.sleep(0.012)
                os.close(ch_w)
                ch_w = -1
                reader_thread.join(timeout=1.5)
                self.assertGreaterEqual(stream._change_seq, 10)
                self.assertFalse(stream._high_load_active(force=True))
                self.assertFalse(stream._adaptive_ondemand)
                self.assertFalse(hasattr(stream, "_burst_high_rate_until"))
            finally:
                stream.stop()
        finally:
            os.close(r_fd)
            os.close(w_fd)
            if ch_w >= 0:
                os.close(ch_w)

    def test_ondemand_serializes_with_continuous_no_concurrent_popen(self):
        """Yüksek GPU yükünde on-demand okuma açılmadan önce sürekli süreç kesin sonlandırılmalı."""
        tracker = {"lock": threading.Lock(), "active": 0, "max_active": 0, "starts": 0}
        jpeg = _make_sample_jpeg()
        r_fd, w_fd = os.pipe()
        try:
            stream = LivePipeWireStream(
                r_fd,
                42,
                fps=12,
                process_factory=lambda _fd, _node, _fps: _FakeLongRunningProc(tracker, jpeg),
                autostart=True,
                change_channel=False,
                adaptive_load=False,
            )
            try:
                self.assertIsNotNone(stream.latest_frame(max_age_s=2.0, wait_timeout_s=1.0))
                self.assertEqual(tracker["active"], 1)

                def fake_popen(cmd, **kwargs):
                    # On-demand Popen başladığında sürekli alt sürecin kesin kapalı olması zorunlu!
                    with tracker["lock"]:
                        self.assertEqual(tracker["active"], 0, "On-demand açılırken sürekli PipeWire tüketici hâlâ aktifti!")
                    p = _FakeLongRunningProc(tracker, jpeg)
                    p._finish()
                    return p

                with patch("yaver_linux.actions.portal.Path.is_file", return_value=True), \
                     patch("yaver_linux.actions.portal.subprocess.Popen", side_effect=fake_popen):
                    got = stream._capture_single_jpeg_ondemand()
                self.assertIsNotNone(got)
                self.assertEqual(tracker["max_active"], 1)
                self.assertEqual(tracker["active"], 0)
            finally:
                stream.stop()
        finally:
            os.close(r_fd)
            os.close(w_fd)


class PortalRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def test_portal_session_recover_uses_open_pipewire_remote_and_closes_old_fd(self):
        old_r, old_w = os.pipe()
        new_r, new_w = os.pipe()
        reopen_calls = []

        class _FakeTransport:
            def __init__(self, fd):
                self.fd = fd
                self.last_error = ""

            def reopen_pipewire_remote(self, handle):
                reopen_calls.append(handle)
                return new_r

            def close(self):
                pass

        try:
            transport = _FakeTransport(old_r)
            session = PortalSession(transport=transport, presence=lambda: True)
            session.active = True
            session.locked = False
            session.handle = "/org/freedesktop/portal/desktop/session/1_42/yaver_test"
            session.streams = [(77, {"source_type": 1})]
            session.fd = old_r

            ok = session.recover()
            self.assertTrue(ok)
            self.assertEqual(reopen_calls, [session.handle])
            self.assertEqual(session.fd, new_r)
            self.assertEqual(transport.fd, new_r)
            # Eski fd kapatılmış olmalı
            with self.assertRaises(OSError):
                os.fstat(old_r)
        finally:
            for fd in (old_r, old_w, new_r, new_w):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def test_screen_share_recover_stream_refreshes_fd_via_open_pipewire_remote(self):
        old_r, old_w = os.pipe()
        new_r, new_w = os.pipe()
        reopen_calls = []
        stopped = []

        class _FakeLive:
            def stop(self):
                stopped.append(True)

        class _FakeTransport:
            def __init__(self, fd):
                self.fd = fd
                self.last_error = ""

            def reopen_pipewire_remote(self, handle):
                reopen_calls.append(handle)
                return new_r

            def close(self):
                pass

        try:
            transport = _FakeTransport(old_r)
            mock_reader = SimpleNamespace(read=lambda *a, **k: _make_sample_png())
            session = ScreenShareSession(transport=transport, presence=lambda: True, frames=mock_reader)
            session.active = True
            session.locked = False
            session.handle = "/org/freedesktop/portal/desktop/session/1_99/yaver_u_test"
            session.streams = [(88, {"source_type": 1})]
            session.fd = old_r
            session._live_stream = _FakeLive()

            ok = session.recover_stream()
            self.assertTrue(ok)
            self.assertEqual(reopen_calls, [session.handle])
            self.assertEqual(stopped, [True])
            self.assertEqual(session.fd, new_r)
            self.assertEqual(transport.fd, new_r)
            self.assertEqual(session.last_recovery_detail, "open_pipewire_remote_fd_refreshed")
            self.assertTrue(session.frame_verified)
            with self.assertRaises(OSError):
                os.fstat(old_r)
        finally:
            for fd in (old_r, old_w, new_r, new_w):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def test_screen_share_recover_stream_falls_back_to_fstat_on_reopen_failure(self):
        cur_r, cur_w = os.pipe()
        jpeg = _make_sample_jpeg()

        class _FakeLive:
            def __init__(self):
                self.recovered = False

            def recover(self):
                self.recovered = True
                return True

            def latest_frame(self, **_kwargs):
                return (1, time.monotonic(), jpeg)

            def stop(self):
                pass

        class _FailingTransport:
            def __init__(self, fd):
                self.fd = fd
                self.last_error = "org.freedesktop.DBus.Error.Failed test"

            def reopen_pipewire_remote(self, _handle):
                return -1

            def close(self):
                pass

        try:
            transport = _FailingTransport(cur_r)
            mock_reader = SimpleNamespace(read=lambda *a, **k: _make_sample_png())
            session = ScreenShareSession(transport=transport, presence=lambda: True, frames=mock_reader)
            session.active = True
            session.locked = False
            session.handle = "/org/freedesktop/portal/desktop/session/1_99/yaver_u_fail"
            session.streams = [(88, {"source_type": 1})]
            session.fd = cur_r
            fake_live = _FakeLive()
            session._live_stream = fake_live

            ok = session.recover_stream()
            self.assertTrue(ok)
            self.assertTrue(fake_live.recovered)
            self.assertIn("open_pipewire_remote_failed_fallback_fstat", session.last_recovery_detail)
            self.assertIn("live_recover_ok", session.last_recovery_detail)
        finally:
            for fd in (cur_r, cur_w):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def test_frame_job_refuses_second_consumer_when_live_stream_busy(self):
        r_fd, w_fd = os.pipe()
        read_calls = []

        class _BusyLive:
            running = True
            has_active_consumer = True

            def latest_frame(self, **_kwargs):
                return None

            @contextmanager
            def exclusive_consumer(self, timeout=1.5):
                yield False

        class _Reader:
            def read(self, *args, **kwargs):
                read_calls.append((args, kwargs))
                return _make_sample_png()

        try:
            emitted = []
            job = FrameJob(1, r_fd, (55, {}), _Reader(), None, live_stream=_BusyLive())
            job.result.connect(lambda ep, res: emitted.append((ep, res)))
            job.run()
            self.assertEqual(read_calls, [], "Canlı akış meşgulken FrameJob 2. PipeWireFrameReader.read() açmamalı!")
            self.assertEqual(len(emitted), 1)
            self.assertIn("error", emitted[0][1])
        finally:
            os.close(r_fd)
            os.close(w_fd)


class DesktopBackendSingleConsumerAndFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def test_grab_live_frame_raw_uses_shared_buffer_never_opens_second_reader(self):
        """wait_after_seq zaman aşımında (statik ekran / sayfa sonu) 2. PipeWireFrameReader.read() açılmamalı."""
        jpeg = _make_sample_jpeg()
        read_calls = []
        r_fd, w_fd = os.pipe()

        class _LivePortal:
            active = True
            locked = False
            generation = 3
            _live_stream = SimpleNamespace(running=True, has_active_consumer=True)

            def latest_frame(self, *, max_age_s=0.9, wait_after_seq=None, wait_timeout_s=0.32, cancel=None):
                if wait_after_seq is not None:
                    return None  # Statik ekran / sayfa sonu simülasyonu
                return (5, time.monotonic(), jpeg)

            def frame_snapshot(self):
                return os.dup(r_fd), 55, None, self.generation

            frames = SimpleNamespace(read=lambda *a, **k: (read_calls.append(a), jpeg)[1])

        try:
            adapter = DesktopBackendAdapter(portal_session=_LivePortal(), enable_mcp=False)
            seq, raw = adapter._grab_live_frame_raw(wait_after_seq=5)
            self.assertEqual(seq, 5)
            self.assertEqual(raw, jpeg)
            self.assertEqual(read_calls, [])
        finally:
            os.close(r_fd)
            os.close(w_fd)

    def test_grab_live_frame_raw_returns_none_without_spawning_second_reader_when_stream_running_empty(self):
        read_calls = []
        r_fd, w_fd = os.pipe()

        class _EmptyRunningPortal:
            active = True
            locked = False
            generation = 4
            _live_stream = SimpleNamespace(running=True, has_active_consumer=True)

            def latest_frame(self, **_kwargs):
                return None

            def frame_snapshot(self):
                return os.dup(r_fd), 55, None, self.generation

            frames = SimpleNamespace(read=lambda *a, **k: (read_calls.append(a), b"")[1])

        try:
            adapter = DesktopBackendAdapter(portal_session=_EmptyRunningPortal(), enable_mcp=False)
            seq, raw = adapter._grab_live_frame_raw(wait_after_seq=2)
            self.assertEqual((seq, raw), (0, None))
            self.assertEqual(read_calls, [], "Canlı akış çalışırken _grab_live_frame_raw 2. okuyucu açmamalı!")
        finally:
            os.close(r_fd)
            os.close(w_fd)

    def test_acquire_authorized_raw_frame_recovers_without_concurrent_oneshot_reader(self):
        jpeg = _make_sample_jpeg()
        read_calls = []
        recover_calls = []
        r_fd, w_fd = os.pipe()

        class _RecoveringPortal:
            active = True
            locked = False
            generation = 7
            streams = [(55, {"logical_size": [1920, 1080], "position": [0, 0]})]
            last_recovery_detail = ""
            _recovered = False
            _live_stream = SimpleNamespace(running=True, has_active_consumer=True, _adaptive_ondemand=False)

            @contextmanager
            def exclusive_pipewire_consumer(self, timeout=1.5):
                # İlk denemede canlı tüketici meşgul -> 2. okuyucu açılmamalı, recover_stream tetiklenmeli.
                yield False

            def latest_frame(self, **_kwargs):
                if self._recovered:
                    return (9, time.monotonic(), jpeg)
                return None

            def recover_stream(self):
                recover_calls.append(True)
                self._recovered = True
                self.last_recovery_detail = "open_pipewire_remote_fd_refreshed"
                return True

            def frame_snapshot(self):
                return os.dup(r_fd), 55, None, self.generation

            frames = SimpleNamespace(read=lambda *a, **k: (read_calls.append(a), jpeg)[1])

        try:
            portal = _RecoveringPortal()
            adapter = DesktopBackendAdapter(portal_session=portal, enable_mcp=False)
            adapter.focused_window = lambda **_k: {
                "ok": True,
                "window": {"app_id": "brave-browser", "title": "Örnek Sayfa", "bounds": {"x": 0, "y": 0, "width": 1200, "height": 800}},
            }
            res = adapter._acquire_authorized_raw_frame(fresh=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["raw_bytes"], jpeg)
            self.assertEqual(res["stream_mode"], "continuous_pipewire_buffer")
            self.assertEqual(recover_calls, [True])
            self.assertEqual(read_calls, [], "exclusive_pipewire_consumer alınmadan PipeWireFrameReader.read() çağrılmamalı!")
        finally:
            os.close(r_fd)
            os.close(w_fd)

    def test_get_app_state_browser_atspi_off_returns_fallback_hint_and_safe_alternatives(self):
        adapter = DesktopBackendAdapter(enable_mcp=False)
        fake_window = {
            "app_id": "brave-browser",
            "wm_class": "brave-browser",
            "title": "Yeni Konu — Tarayıcı",
            "pid": 999999,
            "window_id": 12,
            "bounds": {"x": 0, "y": 0, "width": 1280, "height": 800},
        }
        adapter._call_mcp_json = lambda tool, args, cancel_event=None: (
            True,
            {
                "window_context": fake_window,
                "accessibility_tree": [],
                "accessibility_error": "AT-SPI ağacı boş",
            },
        )
        with patch("yaver_linux.desktop_session_env.chromium_accessibility_state", return_value="off"):
            out = adapter.get_app_state(app_name="brave-browser")
        self.assertTrue(out["ok"])
        self.assertTrue(out["accessibility_unavailable"])
        self.assertEqual(out["browser_accessibility"], "off")
        self.assertIn("fallback_hint", out)
        self.assertIn("browser.aria_snapshot", out["safe_alternatives"])
        self.assertIn("desktop.inspect_region", out["safe_alternatives"])
        self.assertIn("alternative_read_paths", out)

    def test_capture_authorized_screen_failure_returns_fallback_hint_and_no_retry_flag(self):
        class _BrokenPortal:
            active = True
            locked = False
            generation = 2
            streams = [(11, {})]
            last_recovery_detail = "open_pipewire_remote_failed_fallback_fstat: test"

            def latest_frame(self, **_kwargs):
                return None

            @contextmanager
            def exclusive_pipewire_consumer(self, timeout=1.5):
                yield True

            def capture(self, target=None):
                raise PipeWireFrameReadError("PipeWire ekran karesi zaman aşımına uğradı.")

            def recover_stream(self):
                return False

        adapter = DesktopBackendAdapter(portal_session=_BrokenPortal(), enable_mcp=False)
        adapter.focused_window = lambda **_k: {
            "ok": True,
            "window": {"app_id": "brave-browser", "title": "Editör Sayfası"},
        }
        out = adapter.capture_authorized_screen(fresh=True)
        self.assertFalse(out["ok"])
        self.assertTrue(out["do_not_retry_same_method"])
        self.assertIn("fallback_hint", out)
        self.assertIn("browser.aria_snapshot", out["safe_alternatives"])
        self.assertIn("desktop.get_app_state", out["safe_alternatives"])
        self.assertEqual(out["recovery_detail"], "open_pipewire_remote_failed_fallback_fstat: test")

    def test_rich_editor_title_normalization_and_format_fallback_hints(self):
        # Kirli editör/taslak başlık değişiklikleri yanlış pozitif tab_drift üretmemeli
        self.assertEqual(
            DesktopBackendAdapter._normalize_tab_title("* Yeni Konu Oluştur - Taslak kaydedildi"),
            DesktopBackendAdapter._normalize_tab_title("Taslak - Yeni Konu Oluştur"),
        )
        self.assertEqual(
            DesktopBackendAdapter._normalize_tab_title("(2) • Rehber Editörü"),
            DesktopBackendAdapter._normalize_tab_title("Rehber Editörü"),
        )

        # Zengin içerik (renk/görsel/kaynak) yapıştırmasında genel biçimlendirme & alternatif rehberi dönmeli
        adapter = DesktopBackendAdapter(enable_mcp=False)
        adapter._resolve_target_app = lambda app_id="": app_id or "brave-browser"
        adapter._run_portal_input = lambda *_a, **_k: {"ok": True, "verified": False}
        res = adapter.portal_type_text(
            text="Başlık\n[color=#ff0000]Önemli not[/color]\n[url=https://example.org]Kaynak[/url]",
            html='<p><span style="color:#ff0000">Önemli not</span></p>',
            app_id="brave-browser",
        )
        self.assertTrue(res["ok"])
        self.assertIn("format_transfer_hint", res)
        self.assertIn("fallback_hint", res)
        self.assertIn("desktop.capture_screen", res["safe_alternatives"])

        # Editör girdisi başarısız olduğunda sonsuz tekrar yerine fallback_hint dönmeli
        adapter._run_portal_input = lambda *_a, **_k: {"ok": False, "verified": False, "error": "odak kayboldu"}
        res_fail = adapter.portal_type_text(text="Deneme metni", app_id="brave-browser")
        self.assertFalse(res_fail["ok"])
        self.assertIn("fallback_hint", res_fail)
        self.assertIn("desktop.activate_window", res_fail["safe_alternatives"])

    def test_clipboard_protection_preserves_policy_and_suggests_safe_alternatives(self):
        adapter = DesktopBackendAdapter(enable_mcp=False)
        fake_portal = SimpleNamespace(_klipper=lambda _m: "kullanici_gizli_panosu")
        adapter._copy_mark = {"own": "baska_ozet", "at": time.monotonic(), "portal": fake_portal}
        res = adapter.portal_press_key(key="ctrl+v", app_id="brave-browser")
        self.assertFalse(res["ok"])
        self.assertTrue(res["blocked_by_policy"])
        self.assertFalse(res["input_sent"])
        self.assertIn("desktop.type_text", res["safe_alternatives"])
        self.assertIn("fallback_hint", res)


if __name__ == "__main__":
    unittest.main()
