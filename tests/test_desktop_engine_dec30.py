"""30 Aralık masaüstü motoru entegrasyon sınamaları.

Gerçek masaüstü, gerçek ağ, gerçek model ve gerçek ~/.local/share/applications KULLANILMAZ.
"""
from __future__ import annotations

import json
import os
import socket
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from yaver_linux.actions.catalog import CATALOG
from yaver_linux.agent.authorization import (
    AuthorizationEngine,
    AuthorizationRequest,
    derive_request_source,
)
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel, TrustBoundary
from yaver_linux.agent.desktop_engine import (
    DESKTOP_ENGINE_MODEL,
    DesktopEngine,
    ModelLineBridge,
    desktop_permission_path,
    is_desktop_engine_task,
    is_rust_binary_outdated,
)
from yaver_linux.security import Mode
from yaver_linux.providers.quota_state import ProviderQuotaLedger

_FAKE_MOTOR_SCRIPT = r"""
import json, os, sys, time

mode = os.environ.get("FAKE_MOTOR_MODE", "ok")

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

send({"hazir": True})

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    d = json.loads(line)
    if d.get("kapat"):
        break
    if d.get("yeni"):
        send({"hazir": True})
        continue
    if d.get("dur"):
        send({"sonuc": {"durum": "yarım", "yanit": "Görev durduruldu.", "adim": ["duruldu"], "kanit": "", "durduruldu": True}})
        continue
    if "gorev" in d:
        if mode == "crash":
            sys.exit(17)
        if mode == "slow":
            send({"adim": {"ad": "bekle", "satir": "Hazırlanıyor", "b": 0, "s": 0}})
            for _ in range(100):
                line2 = sys.stdin.readline()
                if not line2:
                    break
                d2 = json.loads(line2)
                if d2.get("dur"):
                    send({"sonuc": {"durum": "yarım", "yanit": "Görev durduruldu.", "adim": ["Hazırlanıyor"], "kanit": "", "durduruldu": True}})
                    break
                if d2.get("kapat"):
                    sys.exit(0)
            continue
        send({"adim": {"ad": "tikla", "satir": "Kaydet düğmesine tıklandı", "b": 1, "s": 2}})
        send({"sonuc": {"durum": "bitti", "yanit": f"Yapıldı: {d['metin']}", "adim": ["Kaydet düğmesine tıklandı"], "kanit": "etki", "durduruldu": False}})
"""

_FAKE_AGY_SCRIPT = r"""
import json, sys, os
mode = os.environ.get("FAKE_AGY_MODE", "ok")
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method", "")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": 1}}
    elif method == "session/new":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"sessionId": "fake-sess-1"}}
    elif method == "session/set_model":
        if mode == "quota":
            resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "Individual quota reached. Resets in 2h."}}
        elif mode == "no_model":
            resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "Model gemini-helium-low unavailable"}}
        else:
            resp = {"jsonrpc": "2.0", "id": mid, "result": {"ok": True}}
    else:
        resp = {"jsonrpc": "2.0", "id": mid, "result": {}}
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
"""


class DesktopEngineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="yaver-motor-test-")
        self.tmp = Path(self._tmp.name)
        self.home_dir = self.tmp / "home"
        self.apps_dir = self.home_dir / ".local" / "share" / "applications"
        self.runtime_dir = self.tmp / "run"
        self.log_dir = self.tmp / "logs"
        self.motor_dir = self.tmp / "motor"
        (self.motor_dir / "rust" / "target" / "release").mkdir(parents=True)
        self.fake_bin = self.motor_dir / "rust" / "target" / "release" / "yk-cekirdek"
        self.fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        os.chmod(self.fake_bin, 0o700)

        self.fake_motor = self.tmp / "fake_motor.py"
        self.fake_motor.write_text(_FAKE_MOTOR_SCRIPT, encoding="utf-8")

        self.fake_agy = self.tmp / "fake_agy.py"
        self.fake_agy.write_text(_FAKE_AGY_SCRIPT, encoding="utf-8")
        os.chmod(self.fake_agy, 0o700)

        self.audit_events: list[tuple[str, str]] = []

    def tearDown(self):
        self._tmp.cleanup()

    def _make_engine(self, *, fake_mode: str = "ok", idle_timeout_s: float = 5.0, can_start_agy=None, quota_ledger=None):
        def cmd_builder(sock_path, model, log_dir, mode, sure):
            return [sys.executable, "-B", str(self.fake_motor)]

        old = os.environ.get("FAKE_MOTOR_MODE")
        os.environ["FAKE_MOTOR_MODE"] = fake_mode
        self.addCleanup(lambda: os.environ.pop("FAKE_MOTOR_MODE", None) if old is None else os.environ.__setitem__("FAKE_MOTOR_MODE", old))

        return DesktopEngine(
            motor_dir=self.motor_dir,
            log_dir=self.log_dir,
            runtime_dir=self.runtime_dir,
            home_dir=self.home_dir,
            applications_dir=self.apps_dir,
            idle_timeout_s=idle_timeout_s,
            command_builder=cmd_builder,
            can_start_agy=can_start_agy,
            quota_ledger=quota_ledger,
            memory_pressure=lambda: False,
            audit_log=lambda c, m: self.audit_events.append((c, m)),
        )

    def test_catalog_capability_constant(self):
        from yaver_linux.agent import desktop_engine
        self.assertTrue(hasattr(desktop_engine, "DesktopEngine"))
        self.assertEqual(desktop_engine.DESKTOP_ENGINE_MODEL, "gemini-helium-low")

    def test_start_task_stop_close_lifecycle(self):
        eng = self._make_engine(fake_mode="ok")
        eng.set_mode("tam")
        eng.set_permission_enabled(True)
        try:
            eng.start(socket_path=str(self.tmp / "unused.sock"))
            self.assertTrue(eng.running)
            res = eng.run_task("Kate uygulamasında merhaba yaz ve kaydet")
            self.assertTrue(res.ok)
            self.assertEqual(res.status, "bitti")
            self.assertIn("merhaba", res.reply_tr)
            self.assertEqual(res.steps, ["Kaydet düğmesine tıklandı"])
            self.assertGreaterEqual(res.duration_s, 0.0)
        finally:
            eng.close()
        self.assertFalse(eng.running)

    def test_stop_interrupts_running_task(self):
        eng = self._make_engine(fake_mode="slow")
        eng.set_mode("tam")
        eng.set_permission_enabled(True)
        try:
            eng.start(socket_path=str(self.tmp / "unused.sock"))
            holder: list = []
            t = threading.Thread(target=lambda: holder.append(eng.run_task("Not defterinde düğmeye bas")))
            t.start()
            time.sleep(0.15)
            self.assertTrue(eng.busy)
            self.assertTrue(eng.stop())
            t.join(timeout=3.0)
            self.assertEqual(len(holder), 1)
            self.assertTrue(holder[0].stopped)
        finally:
            eng.close()

    def test_crash_reports_clear_turkish_error(self):
        eng = self._make_engine(fake_mode="crash")
        eng.set_mode("tam")
        eng.set_permission_enabled(True)
        try:
            eng.start(socket_path=str(self.tmp / "unused.sock"))
            res = eng.run_task("Kate uygulamasında kaydet")
            self.assertFalse(res.ok)
            self.assertEqual(res.status, "hata")
            self.assertIn("beklenmedik biçimde kapandı", res.reply_tr)
        finally:
            eng.close()

    def test_mode_advice_never_starts_and_change_closes(self):
        eng = self._make_engine(fake_mode="ok")
        eng.set_permission_enabled(True)
        eng.set_mode("oneri")
        with self.assertRaises(RuntimeError):
            eng.start(socket_path=str(self.tmp / "unused.sock"))
        res = eng.run_task("Kate uygulamasında yaz")
        self.assertFalse(res.ok)
        self.assertEqual(res.status, "kip_kapali")
        self.assertFalse(eng.running)

        eng.set_mode("tam")
        eng.start(socket_path=str(self.tmp / "unused.sock"))
        self.assertTrue(eng.running)
        eng.set_mode("oneri")
        self.assertFalse(eng.running)

    def test_idle_timeout_closes_process(self):
        eng = self._make_engine(fake_mode="ok", idle_timeout_s=0.15)
        eng.set_mode("tam")
        eng.set_permission_enabled(True)
        try:
            eng.start(socket_path=str(self.tmp / "unused.sock"))
            self.assertTrue(eng.running)
            time.sleep(0.35)
            self.assertFalse(eng.running)
        finally:
            eng.close()

    def test_permission_toggle_uses_temp_home_only(self):
        eng = self._make_engine()
        path = desktop_permission_path(home_dir=self.home_dir, applications_dir=self.apps_dir)
        self.assertFalse(eng.permission_enabled())
        self.assertFalse(path.exists())

        eng.set_permission_enabled(True)
        self.assertTrue(eng.permission_enabled())
        self.assertTrue(path.is_file())
        content = path.read_text(encoding="utf-8")
        self.assertIn("X-KDE-Wayland-Interfaces=org_kde_kwin_fake_input", content)
        self.assertIn("X-KDE-DBUS-Restricted-Interfaces=org.kde.KWin.ScreenShot2", content)
        self.assertIn(f"Exec={self.fake_bin.resolve()}", content)
        self.assertIn("NoDisplay=true", content)

        eng.set_permission_enabled(False)
        self.assertFalse(eng.permission_enabled())
        self.assertFalse(path.exists())

    def test_second_agy_not_started_when_first_busy(self):
        bridge = ModelLineBridge(
            model=DESKTOP_ENGINE_MODEL,
            runtime_dir=self.runtime_dir,
            find_agy=lambda: self.fake_agy,
            build_launch=lambda b, cwd: (sys.executable, ["-B", str(b)]),
            can_start_agy=lambda: (False, "Birinci agy şu an meşgul."),
        )
        with self.assertRaises(RuntimeError) as ctx:
            bridge.start()
        self.assertIn("meşgul", str(ctx.exception))

    def test_hydrogen_model_rejected(self):
        bridge = ModelLineBridge(
            model="gemini-4-hydrogen",
            runtime_dir=self.runtime_dir,
            find_agy=lambda: self.fake_agy,
            build_launch=lambda b, cwd: (sys.executable, ["-B", str(b)]),
        )
        with self.assertRaises(RuntimeError) as ctx:
            bridge.start()
        self.assertIn("Hydrogen", str(ctx.exception))

    def test_model_socket_is_0600_single_connection_and_quota_stops(self):
        ledger = ProviderQuotaLedger(self.tmp / "quota.json")
        quota_msgs: list[str] = []
        old = os.environ.get("FAKE_AGY_MODE")
        os.environ["FAKE_AGY_MODE"] = "quota"
        self.addCleanup(lambda: os.environ.pop("FAKE_AGY_MODE", None) if old is None else os.environ.__setitem__("FAKE_AGY_MODE", old))

        bridge = ModelLineBridge(
            model=DESKTOP_ENGINE_MODEL,
            runtime_dir=self.runtime_dir,
            find_agy=lambda: self.fake_agy,
            build_launch=lambda b, cwd: (sys.executable, ["-B", str(b)]),
            quota_ledger=ledger,
            on_quota_exhausted=quota_msgs.append,
        )
        sock_path = bridge.start()
        try:
            mode = stat.S_IMODE(sock_path.stat().st_mode)
            self.assertEqual(mode, 0o600)
            self.assertTrue(str(sock_path).startswith(str(self.runtime_dir)))

            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.connect(str(sock_path))
            client.settimeout(3.0)
            client.sendall(b'{"jsonrpc":"2.0","id":1,"method":"session/set_model","params":{}}\n')
            resp = client.recv(4096)
            self.assertIn(b"quota", resp.lower())
            client.close()
            time.sleep(0.15)
            self.assertTrue(bridge.quota_hit)
            self.assertEqual(len(quota_msgs), 1)
            hit, _ = ledger.is_exhausted("antigravity_acp", model=DESKTOP_ENGINE_MODEL)
            self.assertTrue(hit)
        finally:
            bridge.close()

    def test_routing_desktop_engine_vs_fast_path(self):
        # Masaüstü motoruna gitmesi gerekenler
        self.assertTrue(is_desktop_engine_task("Kate uygulamasında merhaba yaz ve kaydet"))
        self.assertTrue(is_desktop_engine_task("Kaydet düğmesine bas"))
        self.assertTrue(is_desktop_engine_task("Menüden Farklı Kaydet seç"))
        self.assertTrue(is_desktop_engine_task("LibreOffice Writer uygulamasında başlık ekle"))

        # Eski hızlı yolda kalması gerekenler
        self.assertFalse(is_desktop_engine_task("hava nasıl"))
        self.assertFalse(is_desktop_engine_task("saat kaç"))
        self.assertFalse(is_desktop_engine_task("kruler paketini kur"))
        self.assertFalse(is_desktop_engine_task("vlc uygulamasını kaldır"))
        self.assertFalse(is_desktop_engine_task("rapor.txt dosyasını çöpe taşı"))
        self.assertFalse(is_desktop_engine_task("hesap makinesi aç"))

    def test_request_source_blocks_file_mutations_on_weather_query(self):
        existing = self.tmp / "notlar.txt"
        existing.write_text("eski içerik", encoding="utf-8")

        for cap, params in (
            ("files.rename", {"source": str(existing), "destination": str(self.tmp / "yeni.txt")}),
            ("files.move", {"source": str(existing), "destination": str(self.tmp / "arsiv" / "notlar.txt")}),
            ("files.write_text", {"path": str(existing), "content": "üzerine yaz"}),
        ):
            src = derive_request_source(
                origin=TrustBoundary.USER,
                user_query="hava nasıl",
                capability=cap,
                params=params,
                workspace_root=str(self.tmp),
            )
            self.assertEqual(src, "model", f"{cap} should be downgraded to model for 'hava nasıl'")

        # New non-existing file still not treated as existing-file overwrite
        new_file = self.tmp / "olmayan.txt"
        src_new = derive_request_source(
            origin=TrustBoundary.USER,
            user_query="hava nasıl",
            capability="files.write_text",
            params={"path": str(new_file), "content": "x"},
            workspace_root=str(self.tmp),
        )
        self.assertEqual(src_new, "user")

        # AuthorizationEngine must explicitly deny files.rename/move/write_text(existing) on "hava nasıl"
        engine = AuthorizationEngine(db_path=self.tmp / "auth.db")
        for cap in ("files.rename", "files.move", "files.write_text"):
            spec = CapabilitySpec(
                name=cap,
                category="files",
                title_tr=cap,
                description_tr=cap,
                risk=RiskLevel.LOW,
                input_schema={},
                handler=lambda *a, **k: {},
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
            )
            params = (
                {"path": str(existing), "content": "x"}
                if cap == "files.write_text"
                else {"source": str(existing), "destination": str(self.tmp / "hedef.txt")}
            )
            dec = engine.authorize(
                AuthorizationRequest(
                    capability=cap,
                    params=params,
                    mode=Mode.ROOT,
                    spec=spec,
                    origin=TrustBoundary.USER,
                    user_query="hava nasıl",
                    workspace_root=str(self.tmp),
                )
            )
            self.assertEqual(dec.outcome, "deny", f"{cap} must be denied for 'hava nasıl'")

    def test_rust_outdated_detection(self):
        src = self.motor_dir / "rust" / "src"
        src.mkdir(parents=True)
        rs = src / "main.rs"
        rs.write_text("fn main() {}\n", encoding="utf-8")
        # Make source newer than binary
        future = self.fake_bin.stat().st_mtime + 10
        os.utime(rs, (future, future))
        self.assertTrue(is_rust_binary_outdated(self.motor_dir, self.fake_bin))


if __name__ == "__main__":
    unittest.main()
