"""30 Aralık masaüstü motoru yönlendirme, MCP aracı, stderr, soru sonrası ve adım dökümü sınamaları.

Gerçek masaüstü, gerçek ağ, gerçek model ve gerçek ~/.local/share/applications KULLANILMAZ.
"""
from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from yaver_linux.agent.desktop_engine import (
    DESKTOP_ENGINE_FOLLOWUP_WINDOW_S,
    DESKTOP_ENGINE_STDERR_MAX_BYTES,
    DESKTOP_RUN_TASK_DESCRIPTION_TR,
    DesktopEngine,
    format_followup_prompt,
    format_step_turkish,
    is_cancel_followup,
    is_desktop_engine_task,
    is_new_unrelated_task,
)
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.security import Mode


def _import_mcp_server():
    try:
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
        return YaverCoreMcpServer
    except ModuleNotFoundError as exc:
        if exc.name != "PySide6":
            raise
        import types
        qt_mod = types.ModuleType("PySide6")
        qtcore = types.ModuleType("PySide6.QtCore")
        qtcore.QObject = object
        qtcore.Qt = SimpleNamespace(QueuedConnection=2)
        qtcore.Signal = lambda *a, **kw: None
        qt_mod.QtCore = qtcore
        sys.modules.setdefault("PySide6", qt_mod)
        sys.modules.setdefault("PySide6.QtCore", qtcore)
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer
        return YaverCoreMcpServer


YaverCoreMcpServer = _import_mcp_server()

_FAKE_MOTOR_STDERR_SCRIPT = r"""
import json, os, sys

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
    if "gorev" in d:
        if mode == "spam_stderr":
            # 1.2 MB'tan fazla stderr yazarak boruyu doldurmaya çalış.
            chunk = "H" * 16384 + "\n"
            for _ in range(85):
                sys.stderr.write(chunk)
            sys.stderr.flush()
            send({"sonuc": {"durum": "bitti", "yanit": "Tamam", "adim": ['tus("ctrl+l")'], "kanit": "", "durduruldu": False}})
        elif mode == "ask":
            send({"sonuc": {"durum": "sordu", "yanit": "Hangi klasöre kaydedeyim?", "adim": [], "kanit": "", "durduruldu": False}})
        elif mode == "code_steps":
            send({"adim": {"ad": "tus", "satir": 'tus("ctrl+l")', "b": 0, "s": 0}})
            send({"adim": {"ad": "yaz", "satir": 'yaz("GIZLI_METIN_987")', "b": 0, "s": 0}})
            send({"adim": {"ad": "parola", "satir": 'yaz("COK_GIZLI_PAROLA_456")', "parola": True, "b": 0, "s": 0}})
            send({"adim": {"ad": "tikla", "satir": "tikla(42, 84)", "etiket": "Kaydet", "b": 0, "s": 0}})
            send({"sonuc": {"durum": "bitti", "yanit": "Tamam", "adim": ['tus("ctrl+l")', 'yaz("GIZLI_METIN_987")'], "kanit": "", "durduruldu": False}})
        else:
            send({"sonuc": {"durum": "bitti", "yanit": f"Yapıldı: {d['metin']}", "adim": [], "kanit": "", "durduruldu": False}})
"""


class RoutingAndBridgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="yaver-motor-route-")
        self.tmp = Path(self._tmp.name)
        self.home_dir = self.tmp / "home"
        self.apps_dir = self.home_dir / ".local" / "share" / "applications"
        self.log_dir = self.tmp / "logs"
        self.motor_dir = self.tmp / "motor"
        (self.motor_dir / "rust" / "target" / "release").mkdir(parents=True)
        self.fake_bin = self.motor_dir / "rust" / "target" / "release" / "yk-cekirdek"
        self.fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        os.chmod(self.fake_bin, 0o700)
        self.fake_motor = self.tmp / "fake_motor.py"
        self.fake_motor.write_text(_FAKE_MOTOR_STDERR_SCRIPT, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _make_engine(self, fake_mode: str = "ok") -> DesktopEngine:
        old = os.environ.get("FAKE_MOTOR_MODE")
        os.environ["FAKE_MOTOR_MODE"] = fake_mode
        self.addCleanup(
            lambda: os.environ.pop("FAKE_MOTOR_MODE", None)
            if old is None
            else os.environ.__setitem__("FAKE_MOTOR_MODE", old)
        )
        return DesktopEngine(
            motor_dir=self.motor_dir,
            log_dir=self.log_dir,
            home_dir=self.home_dir,
            applications_dir=self.apps_dir,
            command_builder=lambda *a: [sys.executable, "-B", str(self.fake_motor)],
        )

    def _make_mcp(self, *, on_req=None):
        agent = SimpleNamespace(
            registry=CapabilityRegistry(),
            workspace_root=str(self.tmp),
            on_desktop_task_requested=on_req,
        )
        return YaverCoreMcpServer(agent)

    def test_unrelated_and_questions_never_bypass_to_engine(self):
        for text in (
            "menü için yemek öner",
            "bu metni özetle ve kaydet",
            "pencere temizliği nasıl yapılır",
            "düğme nasıl dikilir",
            "hesap makinesi nasıl açılır?",
            "ayarlar nedir",
            "neden çalışmıyor",
            "hava nasıl",
            "saat kaç",
        ):
            self.assertFalse(is_desktop_engine_task(text), f"Must go to main model, not fast-bypass: {text!r}")

    def test_only_very_explicit_ui_commands_bypass(self):
        self.assertTrue(is_desktop_engine_task("Kate uygulamasında merhaba yaz ve kaydet"))
        self.assertTrue(is_desktop_engine_task("Kaydet düğmesine bas"))
        self.assertTrue(is_desktop_engine_task("Menüden Farklı Kaydet seç"))
        # Daha doğal / belirsiz masaüstü istekleri ana modele (`desktop.run_task`) gider.
        self.assertFalse(is_desktop_engine_task("vlc'de sesi kıs"))
        self.assertFalse(is_desktop_engine_task("ayarlardan karanlık temayı aç"))
        self.assertFalse(is_desktop_engine_task("whatsapp'tan Ayşe'ye geliyorum yaz"))

    def test_mcp_tool_visibility_and_advice_mode(self):
        server = self._make_mcp()
        server.configure_turn(mode=Mode.ADVICE, conversation_id="c1", turn_id="t1", user_query="vlc'de sesi kıs")
        tools_advice, _ = server._build_mcp_tools(strict=True)
        self.assertNotIn("desktop_run_task", [t["name"] for t in tools_advice])
        res = server._handle_tool_call("desktop_run_task", {})
        self.assertTrue(res.get("isError"))

        server.configure_turn(mode=Mode.ROOT, conversation_id="c1", turn_id="t2", user_query="vlc'de sesi kıs")
        tools_root, _ = server._build_mcp_tools(strict=True)
        dt = next((t for t in tools_root if t["name"] == "desktop_run_task"), None)
        self.assertIsNotNone(dt)
        self.assertEqual(dt["inputSchema"].get("properties"), {})
        self.assertEqual(dt["description"], DESKTOP_RUN_TASK_DESCRIPTION_TR)

    def test_mcp_tool_rejects_args_and_non_user_turns_and_marks_once(self):
        calls: list[dict] = []
        server = self._make_mcp(on_req=lambda **kw: calls.append(kw))

        # Metin argümanı reddedilir.
        server.configure_turn(mode=Mode.ROOT, conversation_id="c1", turn_id="t1", user_query="ayarlardan karanlık temayı aç")
        res_arg = server._handle_tool_call("desktop_run_task", {"text": "başka bir iş"})
        self.assertTrue(res_arg.get("isError"))
        self.assertEqual(calls, [])

        # Otomasyon / zamanlanmış / boş kullanıcı metni turları reddedilir.
        for scope, uq in (("automation", "otomasyon"), ("scheduled", "zamanlanmış"), ("chat", "")):
            server.configure_turn(mode=Mode.ROOT, conversation_id="c1", turn_id=f"t-{scope}-{uq}", scope=scope, user_query=uq)
            res_auto = server._handle_tool_call("desktop_run_task", {})
            self.assertTrue(res_auto.get("isError"))
        self.assertEqual(calls, [])

        # Normal kullanıcı turu: tek kez işaretler, işi o an yapmaz.
        server.configure_turn(mode=Mode.ROOT, conversation_id="c1", turn_id="t-ok", scope="chat", user_query="ekrandaki tamam düğmesine bas")
        r1 = server._handle_tool_call("desktop_run_task", {})
        self.assertFalse(r1.get("isError"))
        self.assertIn("yanıt bitince başlayacak", r1["content"][0]["text"])
        r2 = server._handle_tool_call("desktop_run_task", {})
        self.assertFalse(r2.get("isError"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["user_query"], "ekrandaki tamam düğmesine bas")

    def test_stderr_is_drained_to_0600_capped_file(self):
        eng = self._make_engine(fake_mode="spam_stderr")
        eng.set_mode("tam")
        eng.set_permission_enabled(True)
        try:
            eng.start(socket_path=str(self.tmp / "unused.sock"))
            res = eng.run_task("Kate uygulamasında dene", timeout_s=10.0)
            self.assertTrue(res.ok)
            stderr_path = eng.stderr_log_path
            self.assertTrue(stderr_path.is_file())
            self.assertEqual(stat.S_IMODE(stderr_path.stat().st_mode), 0o600)
            self.assertLessEqual(stderr_path.stat().st_size, DESKTOP_ENGINE_STDERR_MAX_BYTES)
        finally:
            eng.close()

    def test_followup_after_sordu_cancel_and_unrelated(self):
        eng = self._make_engine(fake_mode="ask")
        eng.set_mode("tam")
        eng.set_permission_enabled(True)
        try:
            eng.start(socket_path=str(self.tmp / "unused.sock"))
            res = eng.run_task("dosyayı kaydet")
            self.assertEqual(res.status, "sordu")
            pending = eng.get_pending_question()
            self.assertIsNotNone(pending)
            self.assertEqual(pending["initial_request"], "dosyayı kaydet")
            self.assertEqual(pending["question"], "Hangi klasöre kaydedeyim?")

            prompt = format_followup_prompt(pending["initial_request"], pending["question"], "Belgeler klasörüne")
            self.assertIn("dosyayı kaydet", prompt)
            self.assertIn("[Motorun sorusu (veri)]: Hangi klasöre kaydedeyim?", prompt)
            self.assertIn("Belgeler klasörüne", prompt)

            # 5 dakika sınırı dolunca düşer.
            with patch("yaver_linux.agent.desktop_engine.time.monotonic", return_value=pending["asked_at"] + DESKTOP_ENGINE_FOLLOWUP_WINDOW_S + 1.0):
                self.assertIsNone(eng.get_pending_question())
        finally:
            eng.close()

        self.assertTrue(is_cancel_followup("vazgeç"))
        self.assertTrue(is_cancel_followup("iptal"))
        self.assertFalse(is_cancel_followup("Belgeler"))
        self.assertTrue(is_new_unrelated_task("hava nasıl"))
        self.assertTrue(is_new_unrelated_task("kruler paketini kur"))
        self.assertFalse(is_new_unrelated_task("Belgeler klasörüne"))

    def test_step_formatting_hides_code_text_and_password(self):
        self.assertEqual(format_step_turkish('tus("ctrl+l")'), "Klavye kısayolu kullanıldı (Ctrl+L).")
        self.assertEqual(format_step_turkish('yaz("cok_gizli_sifre_123")'), "Metin yazıldı.")
        self.assertNotIn("cok_gizli_sifre_123", format_step_turkish('yaz("cok_gizli_sifre_123")'))
        self.assertEqual(
            format_step_turkish({"ad": "parola", "satir": 'yaz("supersecret")', "parola": True}),
            "Parola alanına yazıldı.",
        )
        self.assertEqual(
            format_step_turkish({"ad": "tikla", "satir": "tikla(10, 20)", "etiket": "Kaydet"}),
            "Kaydet düğmesine basıldı.",
        )

        eng = self._make_engine(fake_mode="code_steps")
        eng.set_mode("tam")
        eng.set_permission_enabled(True)
        try:
            eng.start(socket_path=str(self.tmp / "unused.sock"))
            res = eng.run_task("giriş yap")
            self.assertTrue(res.ok)
            joined = "\n".join(res.steps)
            self.assertNotIn('tus("ctrl+l")', joined)
            self.assertNotIn("GIZLI_METIN_987", joined)
            self.assertNotIn("COK_GIZLI_PAROLA_456", joined)
            self.assertIn("Kaydet düğmesine basıldı.", joined)
            self.assertIn('tus("ctrl+l")', res.raw_steps)
        finally:
            eng.close()

    def test_cargo_build_uses_locked_flag(self):
        rust_dir = self.motor_dir / "rust"
        (rust_dir / "Cargo.toml").write_text("[package]\nname = 'yk-cekirdek'\n", encoding="utf-8")
        seen_cmds: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            seen_cmds.append(list(cmd))
            return SimpleNamespace(returncode=0, stdout="")

        eng = self._make_engine()
        with patch("yaver_linux.agent.desktop_engine.shutil.which", return_value="/usr/bin/cargo"), patch(
            "yaver_linux.agent.desktop_engine.subprocess.run", side_effect=fake_run
        ):
            eng.start_build_in_background(force=True)
            for _ in range(50):
                if eng.build_status.state != "building" and eng.build_status.state != "idle":
                    break
                import time as _t
                _t.sleep(0.02)
        self.assertEqual(len(seen_cmds), 1)
        self.assertIn("--locked", seen_cmds[0])


if __name__ == "__main__":
    unittest.main()
