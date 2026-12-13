"""Regression tests for memory lifecycle, idle worker retirement, ListView scroll stability, and memory diagnostics."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from PySide6.QtCore import QCoreApplication, QProcess

from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.process import AudioProcess
from yaver_linux.audio.synthesis import PocketJob, SpeechSynthesis
from yaver_linux.controller import Controller
from yaver_linux.diagnostics import MemoryDiagnosticsMonitor, report
from yaver_linux.integrations import IntegrationSettings
from yaver_linux.network.images import ImageService
from yaver_linux.network import news_feeds, web
from yaver_linux.preferences import Preferences


def _ensure_app():
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication(["jarvis-memory-tests"])
    return app


def _pump(app, ms=120):
    end = time.monotonic() + ms / 1000.0
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


class MemoryLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.app = _ensure_app()
        self.tmp = tempfile.TemporaryDirectory(prefix="jarvis-mem-test-")
        self.runtime = Path(self.tmp.name) / "runtime"
        self.runtime.mkdir(mode=0o700, parents=True)
        self.prefs = Preferences(self.runtime / "preferences.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_worker_idle_timeouts_configured(self):
        vc = VoiceConversation(self.prefs, audio=MagicMock())
        try:
            self.assertGreater(vc.stt.idle_timer.interval(), 0)
            self.assertGreater(vc.api_stt.idle_timer.interval(), 0)
            self.assertGreater(vc.tts.pocket.idle_timer.interval(), 0)
            self.assertGreater(vc.tts.piper.idle_timer.interval(), 0)
        finally:
            vc.close()

        imgs = ImageService()
        try:
            self.assertGreater(imgs.worker.idle_timer.interval(), 0)
        finally:
            imgs.close()

        integ = IntegrationSettings(self.prefs)
        try:
            self.assertGreater(integ.worker.idle_timer.interval(), 0)
        finally:
            integ.close()

    def test_pocket_job_retires_idle_process(self):
        script = (
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    req = json.loads(line)\n"
            "    sys.stdout.write(json.dumps({'id': req['id'], 'pcm': 'AA==', 'sampleRate': 24000}) + '\\n')\n"
            "    sys.stdout.flush()\n"
        )
        job = PocketJob(idle_ms=120)
        job.command = [sys.executable, "-u", "-c", script]
        got = []
        job.result.connect(got.append)
        try:
            self.assertTrue(job.submit({"op": "tts", "text": "test"}))
            deadline = time.monotonic() + 5.0
            while not got and time.monotonic() < deadline:
                _pump(self.app, 20)
            self.assertEqual(len(got), 1)
            self.assertEqual(job.process.state(), QProcess.ProcessState.Running)
            # Wait past idle_ms (120ms) and verify process retires cleanly
            deadline = time.monotonic() + 2.0
            while job.process.state() != QProcess.ProcessState.NotRunning and time.monotonic() < deadline:
                _pump(self.app, 30)
            self.assertEqual(job.process.state(), QProcess.ProcessState.NotRunning)
        finally:
            job.close()

    def test_audio_process_retires_idle_and_restarts_cleanly(self):
        script = (
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    req = json.loads(line)\n"
            "    sys.stdout.write(json.dumps({'event': 'ack', 'id': req['id']}) + '\\n')\n"
            "    if req.get('op') == 'refresh':\n"
            "        sys.stdout.write(json.dumps({'event': 'devices', 'inputs': [], 'outputs': []}) + '\\n')\n"
            "    sys.stdout.flush()\n"
        )
        proc = AudioProcess(command=[sys.executable, "-u", "-c", script], idle_ms=120)
        dev_hits = []
        proc.devices.connect(lambda i, o: dev_hits.append((i, o)))
        try:
            proc.refresh()
            deadline = time.monotonic() + 5.0
            while not dev_hits and time.monotonic() < deadline:
                _pump(self.app, 20)
            self.assertEqual(len(dev_hits), 1)
            # Wait for idle retirement
            deadline = time.monotonic() + 2.0
            while proc.process.state() != QProcess.ProcessState.NotRunning and time.monotonic() < deadline:
                _pump(self.app, 30)
            self.assertEqual(proc.process.state(), QProcess.ProcessState.NotRunning)
            # Seamless restart on next command
            proc.refresh()
            deadline = time.monotonic() + 5.0
            while len(dev_hits) < 2 and time.monotonic() < deadline:
                _pump(self.app, 20)
            self.assertEqual(len(dev_hits), 2)
        finally:
            proc.close()

    def test_image_service_prunes_and_clears_cache_on_invalidate(self):
        worker = MagicMock()
        svc = ImageService(worker=worker)
        try:
            svc.cache["https://example.org/old.jpg"] = (time.monotonic() - 400.0, {"data": "old"})
            svc.cache["https://example.org/fresh.jpg"] = (time.monotonic(), {"data": "fresh"})
            svc._prune_cache()
            self.assertNotIn("https://example.org/old.jpg", svc.cache)
            self.assertIn("https://example.org/fresh.jpg", svc.cache)
            svc.invalidate()
            self.assertEqual(svc.cache, {})
        finally:
            svc.close()

    def test_codex_runtime_releases_turn_buffers_and_clears_pending_approvals(self):
        ctrl = Controller(self.runtime, auto_connect=False, memory_directory=self.runtime / "personal")
        try:
            rt = ctrl._runtime
            rt._active = True
            rt._turn_sources.append({"title": "Başlık", "url": "https://example.org/item", "domain": "example.org", "snippet": "ok"})
            rt._seen_source_urls.add("https://example.org/item")
            rt.notify_turn_finished("completed")
            self.assertFalse(rt.active)
            self.assertEqual(rt.pending_approvals, [])
            # New conversation clears state cleanly
            ctrl.clearConversation()
            self.assertFalse(rt.active)
        finally:
            ctrl.close()

    def test_memory_diagnostics_monitor_sustained_detection_and_bounds(self):
        log_path = self.runtime / "memory-diagnostics.jsonl"
        fake_mem = {"rss": 260.0, "pd": 150.0, "tree_rss": 260.0}

        def fake_sampler():
            return {
                "main": {
                    "rss_mib": fake_mem["rss"], "pss_mib": fake_mem["rss"] - 10.0,
                    "uss_mib": fake_mem["rss"] - 15.0, "private_dirty_mib": fake_mem["pd"],
                    "private_clean_mib": 50.0, "shared_clean_mib": 15.0, "swap_mib": 0.0,
                },
                "tree": {
                    "rss_mib": fake_mem["tree_rss"], "pss_mib": fake_mem["tree_rss"] - 10.0,
                    "uss_mib": fake_mem["tree_rss"] - 15.0, "private_dirty_mib": fake_mem["pd"],
                    "worker_count": 1,
                },
                "workers": [{"role": "audio_stt_tts", "rss_mib": 0.0, "uss_mib": 0.0, "private_dirty_mib": 0.0}],
                "cgroup": {"current_mib": 220.0, "peak_mib": 300.0},
            }

        mon = MemoryDiagnosticsMonitor(log_path, sampler=fake_sampler, clock=lambda: "2026-11-25T20:30:00+03:00")
        # 1. Brief legitimate voice/research spikes must NOT trigger false alarms
        fake_mem.update(rss=300.0, tree_rss=2200.0, pd=200.0)
        self.assertEqual(mon.sample("voice")["anomaly"], "")
        self.assertEqual(mon.sample("research")["anomaly"], "")
        self.assertEqual(mon.summary()["toplam_uyarı"], 0)

        # 2. Sustained high idle memory (5 consecutive idle samples, past 3m voice warm window) MUST trigger
        fake_mem.update(rss=720.0, tree_rss=1050.0, pd=500.0)
        for _ in range(4):
            self.assertEqual(mon.sample("idle")["anomaly"], "")
        self.assertEqual(mon.sample("idle")["anomaly"], "sustained_high_idle_memory")
        self.assertEqual(mon.summary()["toplam_uyarı"], 1)

        # 3. Sustained monotonic idle Private_Dirty growth (+180 MiB across 5 samples)
        fake_mem.update(rss=400.0, tree_rss=420.0, pd=150.0)
        mon.sample("idle")
        for pd_val in (195.0, 240.0, 285.0, 330.0):
            fake_mem["pd"] = pd_val
            last = mon.sample("idle")
        self.assertEqual(last["anomaly"], "sustained_idle_private_dirty_growth")

        # 4. Bounded log rotation & 0600 permissions & inclusion in diagnostics.report()
        fake_mem.update(rss=250.0, tree_rss=250.0, pd=140.0)
        for _ in range(135):
            mon.sample("idle")
        lines = log_path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), MemoryDiagnosticsMonitor.MAX_ENTRIES)
        self.assertEqual(stat.S_IMODE(log_path.stat().st_mode), 0o600)
        rep = report({}, {"available": True}, [], {}, memory_summary=mon.summary())
        self.assertIn("bellek_tanılama", rep)
        self.assertIn("ana_süreç_rss_mib", rep)

    def test_chat_listview_follow_tail_no_runaway_storm(self):
        repo_root = Path(__file__).resolve().parents[1]
        script = f"""
import sys, tempfile, time
from pathlib import Path
from PySide6.QtCore import QUrl, QObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller

QQuickStyle.setStyle("Basic")
app = QGuiApplication(["storm-test"])
with tempfile.TemporaryDirectory(prefix="jarvis-storm-") as td:
    rt = Path(td) / "rt"; rt.mkdir()
    ctrl = Controller(rt, auto_connect=False, memory_directory=Path(td) / "pers")
    engine = QQmlApplicationEngine()
    engine.addImageProvider("screen-preview", ctrl.visionImages)
    engine.rootContext().setContextProperty("backend", ctrl)
    engine.load(QUrl.fromLocalFile({str(repo_root / 'src' / 'yaver_linux' / 'ui' / 'Main.qml')!r}))
    assert engine.rootObjects()
    window = engine.rootObjects()[0]
    lv = window.findChild(QObject, "messageHistory")
    assert lv is not None
    ch_hits = [0]; min_cy = [0.0]
    def _on_ch():
        ch_hits[0] += 1
        cy = float(lv.property("contentY") or 0.0)
        if cy < min_cy[0]: min_cy[0] = cy
    lv.contentHeightChanged.connect(_on_ch)
    for _ in range(10): app.processEvents(); time.sleep(0.01)
    chunk = "Linux çekirdeği bellek alt sistemi ve RSS PSS USS ölçümleri. "
    code_tail = "\\n\\n```bash\\ncat /proc/self/smaps_rollup\\n```\\n"
    for t in range(25):
        ch_hits[0] = 0
        ctrl._messages.append({{"role": "user", "text": f"Soru {{t}}", "time": "20:00", "status": "", "source": "typed"}})
        ctrl._messages.append({{"role": "assistant", "text": "", "time": "20:00", "status": "Yanıtlanıyor", "source": "typed", "sources": [], "showSources": False}})
        for c in range(4):
            ctrl._messages[-1]["text"] += chunk + (code_tail if c == 3 else "")
            ctrl.messagesChanged.emit()
            if c == 3: app.processEvents()
        ctrl._messages[-1]["status"] = ""
        ctrl.messagesChanged.emit()
        for _ in range(3): app.processEvents(); time.sleep(0.008)
        assert ch_hits[0] < 50, f"Runaway storm on turn {{t+1}}: {{ch_hits[0]}}"
    assert min_cy[0] >= -200.0, f"Negative contentY drift: {{min_cy[0]}}"
    lv.contentHeightChanged.disconnect(_on_ch)
    delete(engine); ctrl.close()
"""
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(repo_root / "src"))
        completed = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(completed.returncode, 0, f"stdout={completed.stdout}\nstderr={completed.stderr}")


if __name__ == "__main__":
    unittest.main()
