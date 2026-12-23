"""Tests for Google AI Pro / Antigravity ACP official authorization-code account-switching flow."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine

from yaver_linux.controller import Controller
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider, check_agy_availability
from yaver_linux.security import redact


def _app() -> QCoreApplication:
    app = QCoreApplication.instance()
    if app is None:
        app = QGuiApplication(sys.argv[:1])
    return app


def _pump(ms: int = 80) -> None:
    _app()
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _wait_until(predicate, timeout_s: float = 5.0, step_ms: int = 30) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        _pump(step_ms)
    return bool(predicate())


def _write_fake_agy(directory: Path, state_file: Path) -> Path:
    """Create an executable fake `agy` script implementing the official `agy acp --login` and `--stdio` protocol."""
    script = directory / "agy"
    script.write_text(
        f"""#!{sys.executable}
import json, os, sys, time

STATE_FILE = {str(state_file)!r}

def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {{"account": "acct-a", "tier": "Google AI Pro", "models": [
            {{"modelId": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"}},
        ], "received_codes": []}}

def save_state(st):
    with open(STATE_FILE, "w", encoding="utf-8") as fh:
        json.dump(st, fh)

args = sys.argv[1:]
if "acp" in args and "--login" in args:
    print("Open this link in a browser to log in with Google:", flush=True)
    print("", flush=True)
    print("  https://accounts.google.com/o/oauth2/auth?access_type=offline&client_id=test-client&code_challenge=abc123&code_challenge_method=S256&prompt=consent&redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback&response_type=code&state=teststate123", flush=True)
    print("", flush=True)
    print("Then paste the authorization code, or the full URL of the page you land on, and press Enter:", flush=True)
    line = sys.stdin.readline()
    if not line:
        print("login cancelled: no authorization code was entered", flush=True)
        sys.exit(1)
    code = line.strip()
    st = load_state()
    st.setdefault("received_codes", []).append(code)
    save_state(st)
    if "EXPIRED" in code:
        print('couldn\\'t log in: token exchange failed: oauth2: "invalid_grant" "Code has expired."', flush=True)
        sys.exit(1)
    if "INVALID" in code:
        print('couldn\\'t log in: token exchange failed: oauth2: "invalid_grant" "Malformed auth code."', flush=True)
        sys.exit(1)
    if "NETWORK" in code:
        print("couldn't log in: Post https://oauth2.googleapis.com/token: dial tcp: no such host", flush=True)
        sys.exit(1)
    if "HANG" in code:
        time.sleep(30)
        sys.exit(1)
    if "VALID" in code or "code=4/0A-URL-VALID" in code:
        st["account"] = "acct-b"
        st["tier"] = "Google AI Ultra"
        st["models"] = [
            {{"modelId": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"}},
            {{"modelId": "gemini-4-ultra-high", "name": "Gemini 4 Ultra (High)"}},
        ]
        st["logged_out"] = False
        save_state(st)
        print("Successfully logged in with Google.", flush=True)
        sys.exit(0)
    print('couldn\\'t log in: token exchange failed: oauth2: "invalid_grant" "Bad Request"', flush=True)
    sys.exit(1)

if "acp" in args and "--stdio" in args:
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except Exception:
            continue
        rid = msg.get("id")
        method = msg.get("method")
        if method == "initialize":
            resp = {{
                "jsonrpc": "2.0",
                "id": rid,
                "result": {{
                    "protocolVersion": 1,
                    "agentInfo": {{"name": "Antigravity ACP Server", "version": "1.5.21"}},
                    "agentCapabilities": {{"auth": {{"logout": {{}}}}}},
                }},
            }}
            print(json.dumps(resp), flush=True)
        elif method == "session/new":
            st = load_state()
            if st.get("logged_out"):
                resp = {{"jsonrpc": "2.0", "id": rid, "error": {{"code": -32000, "message": "Unauthenticated: please login"}}}}
            else:
                models = st.get("models") or []
                resp = {{
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {{
                        "sessionId": "sid-" + str(st.get("account", "a")),
                        "models": {{
                            "availableModels": models,
                            "currentModelId": models[0]["modelId"] if models else "",
                        }},
                        "_meta": {{"antigravity": {{"tier": {{"name": st.get("tier", "Google AI Pro"), "id": "tier-id"}}}}}},
                    }},
                }}
            print(json.dumps(resp), flush=True)
        elif method == "logout":
            st = load_state()
            st["logout_count"] = int(st.get("logout_count", 0)) + 1
            if st.get("fail_logout"):
                save_state(st)
                print(json.dumps({{"jsonrpc": "2.0", "id": rid, "error": {{"code": -32000, "message": "logout error"}}}}), flush=True)
            else:
                st["logged_out"] = True
                save_state(st)
                print(json.dumps({{"jsonrpc": "2.0", "id": rid, "result": {{}}}}), flush=True)
    sys.exit(0)

sys.exit(2)
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def _assert_secret_absent(test_case: unittest.TestCase, secret: str, ctrl: Controller, root_dir: Path) -> None:
    """Verify the authorization code is never exposed in controller state, provider fields, or persisted files."""
    for label, value in (
        ("ctrl.status", ctrl.status),
        ("ctrl.errorMessage", ctrl.errorMessage),
        ("ctrl.quota", ctrl.quota),
        ("ctrl._login_url", ctrl._login_url),
        ("acp.last_failure", ctrl.acp_provider.last_failure),
        ("acp.last_technical_error", ctrl.acp_provider.last_technical_error),
        ("acp._auth_login_url", ctrl.acp_provider._auth_login_url),
    ):
        test_case.assertNotIn(secret, str(value or ""), f"Secret leaked into {label}")
    for path in root_dir.rglob("*"):
        if not path.is_file() or path.name == "fake_state.json":
            continue
        raw = path.read_bytes()
        test_case.assertNotIn(secret.encode("utf-8"), raw, f"Secret persisted in {path}")


class AcpAccountSwitchingTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        self._prev_skip_probe = os.environ.get("YAVER_SKIP_AGY_METADATA_PROBE")
        os.environ["YAVER_SKIP_AGY_METADATA_PROBE"] = "1"

    def tearDown(self) -> None:
        if self._prev_skip_probe is None:
            os.environ.pop("YAVER_SKIP_AGY_METADATA_PROBE", None)
        else:
            os.environ["YAVER_SKIP_AGY_METADATA_PROBE"] = self._prev_skip_probe

    def _make_controller(self, td: str, fake_agy: Path) -> Controller:
        rt = Path(td) / "runtime"
        pers = Path(td) / "memory"
        ctrl = Controller(rt, auto_connect=False, memory_directory=pers)
        # Bypass bwrap in unit tests so our temp fake_agy script runs directly
        ctrl.acp_provider._build_launch_command = staticmethod(
            lambda binary, cwd: (str(binary), ["acp", "--stdio", "--disable-telemetry"])
        )
        return ctrl

    def test_redact_masks_google_auth_codes_and_oauth_params(self):
        sample = (
            "https://antigravity.google/oauth-callback?code=4/0A-SECRET-CODE-1234567890&state=xyz987654 "
            "ya29.a0AfH6SMB_secret_token 1//0g_refresh_secret_1234567"
        )
        cleaned = redact(sample)
        self.assertNotIn("4/0A-SECRET-CODE-1234567890", cleaned)
        self.assertNotIn("xyz987654", cleaned)
        self.assertNotIn("ya29.a0AfH6SMB_secret_token", cleaned)
        self.assertNotIn("1//0g_refresh_secret_1234567", cleaned)

    def test_full_account_switch_with_code_exchange_reconnect_and_data_preservation(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-acp-switch-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            fake_agy = _write_fake_agy(root, state_file)
            secret_code = "4/0A-VALID-SECRET-CODE-987654321"

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                ctrl = self._make_controller(td, fake_agy)
                try:
                    _pump(120)
                    ctrl.setChatProvider("antigravity_acp")
                    ctrl.sendMessage("Bunu hatırla: masaüstü temam koyu")
                    _pump(150)
                    saved_msg_count = len(ctrl._messages)
                    saved_conv_id = ctrl._conversation_id

                    ctrl.connectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.authenticated and ctrl.accountPlan == "Google AI Pro"))
                    self.assertEqual(ctrl.providerHealthState, "connected_usable")
                    self.assertEqual(len(ctrl.models), 1)
                    # Inject stale quota limit on old account
                    ctrl.acp_provider._model_quota_limits["gemini-4-neon-high"] = {"reset_trt": "23:59 TSİ"}

                    # 1. Start account switch: old session MUST NOT appear authenticated while pending!
                    ctrl.switchAntigravityAcpAccount()
                    self.assertFalse(ctrl.authenticated)
                    self.assertTrue(ctrl.loginPending)
                    self.assertEqual(ctrl.providerHealthState, "auth_pending")
                    self.assertEqual(ctrl.accountPlan, "")
                    self.assertEqual(ctrl.models, [])

                    # Wait for fake `agy acp --login` to emit OAuth URL and wait for code
                    self.assertTrue(_wait_until(lambda: ctrl.loginAvailable and ctrl.loginCodeRequired))
                    self.assertFalse(ctrl.authenticated)
                    self.assertEqual(ctrl.providerHealthState, "auth_pending")
                    self.assertIn("accounts.google.com", ctrl._login_url)

                    # Auto-reconnect MUST NOT reconnect old session while login is pending
                    ctrl._retry_auto_reconnect()
                    self.assertFalse(ctrl.authenticated)
                    self.assertTrue(ctrl.loginCodeRequired)

                    # 2. Submit real authorization code via controller slot
                    ctrl.submitLoginCode(secret_code)

                    # 3. Wait for exchange + automatic ACP reconnect + refreshed account/models/quota
                    self.assertTrue(
                        _wait_until(
                            lambda: ctrl.authenticated and ctrl.accountPlan == "Google AI Ultra",
                            timeout_s=8.0,
                        )
                    )
                    self.assertFalse(ctrl.loginPending)
                    self.assertFalse(ctrl.loginCodeRequired)
                    self.assertFalse(ctrl.loginVerifying)
                    self.assertEqual(ctrl.providerHealthState, "connected_usable")
                    self.assertEqual(len(ctrl.models), 2)
                    self.assertEqual(ctrl.acp_provider._model_quota_limits, {})
                    self.assertIn("Google AI Ultra", ctrl.quota)

                    # Verify fake agy actually received the code and logged out prior account
                    st = json.loads(state_file.read_text(encoding="utf-8"))
                    self.assertEqual(st.get("logout_count"), 1)
                    self.assertEqual(st.get("received_codes"), [secret_code])

                    # Verify Yaver conversation history, memory, and settings were preserved
                    self.assertEqual(ctrl._conversation_id, saved_conv_id)
                    self.assertGreaterEqual(len(ctrl._messages), saved_msg_count)
                    self.assertTrue(any("koyu" in str(m.get("text", "")) for m in ctrl.memory.memories))

                    # Verify authorization code was NEVER logged, persisted, or exposed
                    _assert_secret_absent(self, secret_code, ctrl, root)
                finally:
                    ctrl.close()

    def test_full_redirect_url_code_exchange_succeeds_without_leaking_url(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-acp-url-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            fake_agy = _write_fake_agy(root, state_file)
            secret_url = "https://antigravity.google/oauth-callback?code=4/0A-URL-VALID-7777&state=secretstate999"

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                ctrl = self._make_controller(td, fake_agy)
                try:
                    _pump(100)
                    ctrl.setChatProvider("antigravity_acp")
                    ctrl.loginAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.loginCodeRequired))
                    ctrl.submitLoginCode(secret_url)
                    self.assertTrue(_wait_until(lambda: ctrl.authenticated and ctrl.accountPlan == "Google AI Ultra", timeout_s=8.0))
                    _assert_secret_absent(self, "4/0A-URL-VALID-7777", ctrl, root)
                    _assert_secret_absent(self, "secretstate999", ctrl, root)
                finally:
                    ctrl.close()

    def test_invalid_and_expired_codes_and_validation_errors(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-acp-err-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            fake_agy = _write_fake_agy(root, state_file)

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                ctrl = self._make_controller(td, fake_agy)
                try:
                    _pump(100)
                    ctrl.setChatProvider("antigravity_acp")

                    # Submitting when no login is active fails cleanly
                    ctrl.submitLoginCode("4/0A-NO-SESSION-CODE")
                    self.assertFalse(ctrl.authenticated)
                    self.assertIn("Etkin bir Google giriş oturumu yok", ctrl.errorMessage)
                    _assert_secret_absent(self, "4/0A-NO-SESSION-CODE", ctrl, root)

                    # Start login, test empty & multiline rejection (stays awaiting_code)
                    ctrl.loginAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.loginCodeRequired))
                    ctrl.submitLoginCode("   ")
                    self.assertTrue(ctrl.loginCodeRequired)
                    self.assertIn("yapıştır", ctrl.errorMessage)

                    ctrl.submitLoginCode("line1\nline2")
                    self.assertTrue(ctrl.loginCodeRequired)
                    self.assertIn("geçersiz biçimde", ctrl.errorMessage)

                    # Invalid code -> process exits non-zero, clear Turkish message, stays unauthenticated
                    bad_code = "4/0A-INVALID-SECRET-1111"
                    ctrl.submitLoginCode(bad_code)
                    self.assertTrue(_wait_until(lambda: not ctrl.loginPending and "geçersiz" in ctrl.errorMessage.lower()))
                    self.assertFalse(ctrl.authenticated)
                    self.assertEqual(ctrl.providerHealthState, "failed")
                    _assert_secret_absent(self, bad_code, ctrl, root)

                    # Expired code -> distinct Turkish expired message
                    ctrl.loginAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.loginCodeRequired))
                    exp_code = "4/0A-EXPIRED-SECRET-2222"
                    ctrl.submitLoginCode(exp_code)
                    self.assertTrue(_wait_until(lambda: not ctrl.loginPending and "süresi dolmuş" in ctrl.errorMessage.lower()))
                    self.assertFalse(ctrl.authenticated)
                    self.assertEqual(ctrl.providerHealthState, "failed")
                    _assert_secret_absent(self, exp_code, ctrl, root)

                    # Network error during code exchange -> distinct Turkish network message
                    ctrl.loginAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.loginCodeRequired))
                    net_code = "4/0A-NETWORK-SECRET-3333"
                    ctrl.submitLoginCode(net_code)
                    self.assertTrue(_wait_until(lambda: not ctrl.loginPending and "sunucusuna ulaşılamadı" in ctrl.errorMessage.lower()))
                    self.assertFalse(ctrl.authenticated)
                    _assert_secret_absent(self, net_code, ctrl, root)
                finally:
                    ctrl.close()

    def test_cancellation_and_logout_error_fallback_and_timeout(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-acp-cancel-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            state_file.write_text(json.dumps({"account": "acct-a", "tier": "Google AI Pro", "fail_logout": True, "models": [{"modelId": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"}]}), encoding="utf-8")
            fake_agy = _write_fake_agy(root, state_file)

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                ctrl = self._make_controller(td, fake_agy)
                try:
                    _pump(100)
                    ctrl.setChatProvider("antigravity_acp")
                    ctrl.connectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.authenticated))

                    # Even if ACP `logout` RPC returns an error, switch_account must still proceed to `agy acp --login`!
                    ctrl.switchAntigravityAcpAccount()
                    self.assertFalse(ctrl.authenticated)
                    self.assertTrue(_wait_until(lambda: ctrl.loginCodeRequired))
                    self.assertFalse(ctrl.authenticated)

                    # Cancel while awaiting code: must NOT restore old authenticated state
                    ctrl.cancelLogin()
                    _pump(80)
                    self.assertFalse(ctrl.authenticated)
                    self.assertFalse(ctrl.loginPending)
                    self.assertFalse(ctrl.loginAvailable)
                    self.assertFalse(ctrl.loginCodeRequired)
                    self.assertEqual(ctrl.accountPlan, "")
                    self.assertIn("iptal", ctrl.status.lower())

                    # Timeout during verification terminates hanging process cleanly
                    ctrl.loginAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.loginCodeRequired))
                    ctrl.submitLoginCode("4/0A-HANG-SECRET-4444")
                    self.assertTrue(ctrl.loginVerifying)
                    # Trigger timeout directly (fast deterministic check)
                    ctrl.acp_provider._on_login_timeout()
                    _pump(80)
                    self.assertFalse(ctrl.authenticated)
                    self.assertFalse(ctrl.loginPending)
                    self.assertIn("zaman aşımı", ctrl.errorMessage.lower())
                    _assert_secret_absent(self, "4/0A-HANG-SECRET-4444", ctrl, root)
                finally:
                    ctrl.close()

    def test_real_installed_agy_cli_rejects_invalid_code_without_logging_out_owner(self):
        # Live: contacts Google with an invalid code. Opt-in only, and never opens the owner's browser.
        if os.environ.get("YAVER_LIVE_AGY_TESTS") != "1":
            self.skipTest("Canlı AGY/Google testi: YAVER_LIVE_AGY_TESTS=1 ile çalıştırılır.")
        ok, _ = check_agy_availability()
        if not ok:
            self.skipTest("agy CLI not installed")
        with tempfile.TemporaryDirectory(prefix="jarvis-acp-real-invalid-") as td:
            root = Path(td)
            ctrl = Controller(root / "runtime", auto_connect=False, memory_directory=root / "memory")
            try:
                _pump(100)
                ctrl.setChatProvider("antigravity_acp")
                ctrl._launch_external_auth_url = lambda url: True  # Never open the owner's real browser.
                # Start official `agy acp --login` ONLY (does NOT call logout on owner's session!)
                ctrl.loginAntigravityAcp()
                self.assertTrue(_wait_until(lambda: ctrl.loginAvailable and ctrl.loginCodeRequired, timeout_s=8.0))
                self.assertFalse(ctrl.authenticated)
                self.assertEqual(ctrl.providerHealthState, "auth_pending")
                self.assertTrue(ctrl._login_url.startswith("https://accounts.google.com/"))

                # Submit an intentionally invalid code to verify real Google OAuth error handling
                invalid_probe = "INVALID_YAVER_TEST_CODE_DO_NOT_LOG"
                ctrl.submitLoginCode(invalid_probe)
                self.assertTrue(
                    _wait_until(lambda: not ctrl.loginPending and bool(ctrl.errorMessage), timeout_s=10.0)
                )
                self.assertFalse(ctrl.authenticated)
                self.assertEqual(ctrl.providerHealthState, "failed")
                self.assertIn("geçersiz", ctrl.errorMessage.lower())
                _assert_secret_absent(self, invalid_probe, ctrl, root)
            finally:
                ctrl.close()

    def test_qml_settings_page_verification_code_controls_and_pending_state(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-acp-qml-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            fake_agy = _write_fake_agy(root, state_file)
            warnings = []

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                ctrl = self._make_controller(td, fake_agy)
                engine = QQmlApplicationEngine()
                engine.warnings.connect(lambda ws: warnings.extend(str(w.toString()) for w in ws))
                try:
                    _pump(100)
                    ctrl.setChatProvider("antigravity_acp")
                    engine.rootContext().setContextProperty("backend", ctrl)
                    qml_path = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "Main.qml"
                    engine.load(QUrl.fromLocalFile(str(qml_path)))
                    _pump(150)
                    self.assertTrue(engine.rootObjects(), f"QML failed to load: {warnings}")
                    win = engine.rootObjects()[0]
                    win.setProperty("page", win.property("settingsIndex"))
                    win.findChild(QObject, "settingsCategory").setProperty("currentIndex", 1)  # built when it is first shown
                    _pump(80)

                    code_input = win.findChild(QObject, "acpAuthCodeInput")
                    submit_btn = win.findChild(QObject, "submitAcpAuthCodeButton")
                    cancel_btn = win.findChild(QObject, "cancelLoginButton")
                    banner = win.findChild(QObject, "providerLoginBanner")
                    top_status = win.findChild(QObject, "providerTopStatusText")
                    health_label = win.findChild(QObject, "accountHealthLabel")
                    identity_text = win.findChild(QObject, "accountIdentityText")
                    error_text = win.findChild(QObject, "accountAuthErrorText")

                    self.assertIsNotNone(code_input)
                    self.assertIsNotNone(submit_btn)
                    self.assertIsNotNone(cancel_btn)
                    self.assertIsNotNone(banner)
                    self.assertIsNotNone(top_status)
                    self.assertIsNotNone(health_label)
                    self.assertIsNotNone(identity_text)
                    self.assertIsNotNone(error_text)

                    # Connect first -> authenticated
                    ctrl.connectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.authenticated))
                    _pump(60)
                    self.assertIn("ACP bağlı", str(top_status.property("text")))

                    # Trigger account switch -> must NOT show ACP bağlı, must show code input & Doğrula ve bağlan
                    ctrl.switchAntigravityAcpAccount()
                    self.assertTrue(_wait_until(lambda: ctrl.loginCodeRequired))
                    _pump(80)
                    self.assertNotIn("ACP bağlı", str(top_status.property("text")))
                    self.assertIn("Doğrulama bekleniyor", str(top_status.property("text")))
                    self.assertIn("doğrulaması bekleniyor", str(health_label.property("text")).lower())
                    self.assertIn("doğrulaması bekleniyor", str(identity_text.property("text")).lower())
                    self.assertEqual(str(submit_btn.property("text")), "Doğrula ve bağlan")
                    self.assertFalse(bool(submit_btn.property("enabled")))

                    # Enter code -> submit button enables
                    secret_code = "4/0A-VALID-QML-SECRET-5555"
                    code_input.setProperty("text", secret_code)
                    _pump(40)
                    self.assertTrue(bool(submit_btn.property("enabled")))

                    # Click "Doğrula ve bağlan" -> input clears immediately and full exchange succeeds!
                    submit_btn.clicked.emit()
                    _pump(40)
                    self.assertEqual(str(code_input.property("text")), "")
                    self.assertTrue(_wait_until(lambda: ctrl.authenticated and ctrl.accountPlan == "Google AI Ultra", timeout_s=8.0))
                    _pump(60)
                    self.assertIn("ACP bağlı", str(top_status.property("text")))
                    _assert_secret_absent(self, secret_code, ctrl, root)
                    self.assertEqual(warnings, [], f"Unexpected QML warnings: {warnings}")
                finally:
                    engine.deleteLater()
                    _pump(50)
                    ctrl.close()

    def test_codex_and_acp_account_identity_custom_labels_and_stale_clearing(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-acct-identity-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            fake_agy = _write_fake_agy(root, state_file)

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                ctrl = self._make_controller(td, fake_agy)
                try:
                    _pump(100)
                    # --- 1. Codex verified identity & switch clearing ---
                    ctrl.setChatProvider("codex")
                    codex = ctrl.codex_provider
                    codex.ready = True
                    codex._request = lambda method, params, cb, timeout=20, optional=False: None
                    codex._account({
                        "account": {
                            "type": "chatgpt",
                            "email": "alpha@example.com",
                            "name": "Alpha User",
                            "planType": "promax",
                            "workspaceName": "Core Team",
                            "avatarUrl": "https://untrusted.example/avatar.png",
                        },
                        "userId": "user-123",
                    })
                    self.assertTrue(ctrl.authenticated)
                    self.assertTrue(ctrl.accountIdentityVerified)
                    self.assertEqual(ctrl.accountEmail, "alpha@example.com")
                    self.assertEqual(ctrl.accountName, "Alpha User")
                    self.assertEqual(ctrl.accountDisplayTitle, "Alpha User")
                    self.assertEqual(ctrl.accountInitials, "AU")
                    self.assertEqual(ctrl.accountPlan, "ChatGPT Pro Max")
                    self.assertEqual(ctrl.accountWorkspace, "Core Team")
                    # Remote untrusted URL must NOT be exposed to QML Image.source
                    self.assertEqual(ctrl.accountAvatar, "")

                    # Switching Codex account immediately clears old verified identity while pending
                    ctrl.switchCodexAccount()
                    self.assertFalse(ctrl.authenticated)
                    self.assertTrue(ctrl.loginPending)
                    self.assertEqual(ctrl.accountEmail, "")
                    self.assertEqual(ctrl.accountName, "")
                    self.assertEqual(ctrl.accountPlan, "")
                    self.assertEqual(ctrl.providerHealthState, "auth_pending")

                    # New Codex account completes login -> fresh identity displayed
                    codex._account({
                        "account": {
                            "type": "chatgpt",
                            "email": "beta@example.com",
                            "planType": "plus",
                        },
                    })
                    self.assertTrue(ctrl.authenticated)
                    self.assertTrue(ctrl.accountIdentityVerified)
                    self.assertEqual(ctrl.accountEmail, "beta@example.com")
                    self.assertEqual(ctrl.accountDisplayTitle, "beta@example.com")
                    self.assertEqual(ctrl.accountInitials, "B")
                    self.assertEqual(ctrl.accountPlan, "ChatGPT Plus")
                    self.assertEqual(ctrl.accountWorkspace, "")

                    # --- 2. ACP unverified identity -> user-defined label -> cleared on switch ---
                    ctrl.setChatProvider("antigravity_acp")
                    ctrl.connectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.authenticated))
                    self.assertFalse(ctrl.accountIdentityVerified)
                    self.assertEqual(ctrl.accountEmail, "")
                    self.assertEqual(ctrl.accountCustomLabel, "")
                    self.assertEqual(ctrl.accountDisplayTitle, "Yerel resmî Google oturumu")
                    self.assertEqual(ctrl.accountInitials, "G")

                    # User defines a local label -> clearly distinguished from verified identity
                    ctrl.setAccountLabel("Kişisel Google Hesabım")
                    self.assertFalse(ctrl.accountIdentityVerified)
                    self.assertEqual(ctrl.accountCustomLabel, "Kişisel Google Hesabım")
                    self.assertEqual(ctrl.accountDisplayTitle, "Kişisel Google Hesabım")
                    self.assertEqual(ctrl.accountInitials, "KG")
                finally:
                    ctrl.close()

                # Restart controller on same profile -> custom label persists for SAME session
                ctrl2 = self._make_controller(td, fake_agy)
                try:
                    _pump(100)
                    ctrl2.setChatProvider("antigravity_acp")
                    ctrl2.connectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl2.authenticated))
                    self.assertEqual(ctrl2.accountCustomLabel, "Kişisel Google Hesabım")
                    self.assertFalse(ctrl2.accountIdentityVerified)

                    # Switch ACP account -> stale custom label MUST be cleared immediately!
                    ctrl2.switchAntigravityAcpAccount()
                    self.assertEqual(ctrl2.accountCustomLabel, "")
                    self.assertEqual(ctrl2.preferences.values.get("accountLabels", {}).get("antigravity_acp", ""), "")
                    self.assertTrue(_wait_until(lambda: ctrl2.loginCodeRequired))

                    # Complete switch -> Account B must NOT inherit Account A's old label
                    ctrl2.submitLoginCode("4/0A-VALID-SWITCH-IDENTITY-0001")
                    self.assertTrue(_wait_until(lambda: ctrl2.authenticated and ctrl2.accountPlan == "Google AI Ultra", timeout_s=8.0))
                    self.assertEqual(ctrl2.accountCustomLabel, "")
                    self.assertEqual(ctrl2.accountDisplayTitle, "Yerel resmî Google oturumu")

                    # If ACP officially returns user metadata in _meta.antigravity.user, verified identity activates!
                    ctrl2.acp_provider._session_created({
                        "sessionId": "sid-verified",
                        "models": {"availableModels": [{"modelId": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"}], "currentModelId": "gemini-4-neon-high"},
                        "_meta": {
                            "antigravity": {
                                "tier": {"name": "Google AI Ultra", "id": "ultra"},
                                "user": {"email": "verified.owner@gmail.com", "name": "Owner Name"},
                            }
                        },
                    }, mcp_fp="fp-v", for_prompt=False)
                    self.assertTrue(ctrl2.accountIdentityVerified)
                    self.assertEqual(ctrl2.accountEmail, "verified.owner@gmail.com")
                    self.assertEqual(ctrl2.accountName, "Owner Name")
                    self.assertEqual(ctrl2.accountDisplayTitle, "Owner Name")
                    self.assertEqual(ctrl2.accountInitials, "ON")
                finally:
                    ctrl2.close()

    def test_qml_compact_account_card_badges_and_custom_label_editor(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-acct-card-qml-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            fake_agy = _write_fake_agy(root, state_file)
            warnings = []

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                ctrl = self._make_controller(td, fake_agy)
                engine = QQmlApplicationEngine()
                engine.warnings.connect(lambda ws: warnings.extend(str(w.toString()) for w in ws))
                try:
                    _pump(100)
                    ctrl.setChatProvider("antigravity_acp")
                    engine.rootContext().setContextProperty("backend", ctrl)
                    qml_path = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui" / "Main.qml"
                    engine.load(QUrl.fromLocalFile(str(qml_path)))
                    _pump(150)
                    self.assertTrue(engine.rootObjects(), f"QML failed: {warnings}")
                    win = engine.rootObjects()[0]
                    win.setProperty("page", win.property("settingsIndex"))
                    win.findChild(QObject, "settingsCategory").setProperty("currentIndex", 1)  # built when it is first shown
                    _pump(80)

                    badge_txt = win.findChild(QObject, "accountVerificationBadgeText")
                    plan_txt = win.findChild(QObject, "accountPlanText")
                    initials_txt = win.findChild(QObject, "accountInitialsText")
                    label_input = win.findChild(QObject, "accountLabelInput")
                    save_label_btn = win.findChild(QObject, "saveAccountLabelButton")
                    sign_in_btn = win.findChild(QObject, "signInAccountButton")
                    switch_btn = win.findChild(QObject, "switchAccountButton")
                    test_btn = win.findChild(QObject, "testAccountConnectionButton")
                    logout_btn = win.findChild(QObject, "compactLogoutButton")
                    details_check = win.findChild(QObject, "accountDetails")

                    self.assertIsNotNone(badge_txt)
                    self.assertIsNotNone(plan_txt)
                    self.assertIsNotNone(initials_txt)
                    self.assertIsNotNone(label_input)
                    self.assertIsNotNone(save_label_btn)
                    self.assertIsNotNone(sign_in_btn)
                    self.assertIsNotNone(switch_btn)
                    self.assertIsNotNone(test_btn)
                    self.assertIsNotNone(logout_btn)
                    self.assertIsNotNone(details_check)
                    # Redundant connect/reconnect/disconnect buttons must be removed!
                    for removed in (
                        "connectAcpButton", "reconnectAcpButton", "disconnectAcpButton",
                        "connectCodexButton", "reconnectCodexButton", "disconnectCodexButton",
                    ):
                        self.assertIsNone(win.findChild(QObject, removed), f"Redundant button still present: {removed}")
                    # Technical details collapsed by default; signed-out shows Giriş yap
                    self.assertFalse(bool(details_check.property("checked")))
                    self.assertEqual(str(sign_in_btn.property("text")), "Giriş yap")
                    self.assertEqual(str(switch_btn.property("text")), "Hesap değiştir")
                    self.assertEqual(str(test_btn.property("text")), "Bağlantıyı test et")
                    self.assertEqual(str(logout_btn.property("text")), "Çıkış yap")

                    ctrl.connectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.authenticated))
                    _pump(80)
                    self.assertEqual(str(badge_txt.property("text")), "Kimlik paylaşılmıyor")
                    self.assertEqual(str(plan_txt.property("text")), "Google AI Pro")
                    self.assertEqual(str(initials_txt.property("text")), "G")

                    # Save user-defined label via QML controls
                    label_input.setProperty("text", "Yedek Google")
                    save_label_btn.clicked.emit()
                    _pump(60)
                    self.assertEqual(str(badge_txt.property("text")), "Kullanıcı etiketi · Doğrulanmadı")
                    self.assertEqual(str(initials_txt.property("text")), "YG")

                    # Switch to Codex with verified email -> badge switches to "Doğrulandı"
                    ctrl.setChatProvider("codex")
                    ctrl.codex_provider.ready = True
                    ctrl.codex_provider._request = lambda method, params, cb, timeout=20, optional=False: None
                    ctrl.codex_provider._account({
                        "account": {"type": "chatgpt", "email": "owner@example.com", "planType": "plus"}
                    })
                    _pump(60)
                    self.assertEqual(str(badge_txt.property("text")), "Doğrulandı")
                    self.assertEqual(str(plan_txt.property("text")), "ChatGPT Plus")
                    self.assertEqual(str(initials_txt.property("text")), "O")
                    self.assertEqual(warnings, [], f"Unexpected QML warnings: {warnings}")
                finally:
                    engine.deleteLater()
                    _pump(50)
                    ctrl.close()

    def test_single_browser_tab_no_duplicate_and_kde_fallback(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-acp-browser-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            fake_agy = _write_fake_agy(root, state_file)
            launched_urls: list[str] = []

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                ctrl = self._make_controller(td, fake_agy)
                try:
                    _pump(100)
                    ctrl.setChatProvider("antigravity_acp")
                    # Case 1: Desktop with xdg-open + WAYLAND_DISPLAY -> `agy acp --login` opens the single tab itself,
                    # so Yaver MUST NOT launch a duplicate second tab!
                    with patch.object(QGuiApplication, "platformName", return_value="wayland"), \
                         patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}, clear=False), \
                         patch("shutil.which", side_effect=lambda name: "/usr/bin/xdg-open" if name == "xdg-open" else None), \
                         patch.object(ctrl, "_launch_external_auth_url", side_effect=lambda u: (launched_urls.append(u), True)[1]):
                        ctrl.switchAntigravityAcpAccount()
                        self.assertTrue(_wait_until(lambda: ctrl.loginCodeRequired and ctrl.loginBrowserOpened))
                        _pump(80)
                        self.assertEqual(len(launched_urls), 0, "Yaver opened a duplicate tab when agy already opens via xdg-open!")

                    # Case 2: xdg-open absent -> Yaver falls back and opens EXACTLY ONE tab!
                    with patch.object(QGuiApplication, "platformName", return_value="wayland"), \
                         patch("shutil.which", return_value=None), \
                         patch.object(ctrl, "_launch_external_auth_url", side_effect=lambda u: (launched_urls.append(u), True)[1]):
                        ctrl.loginAntigravityAcp()
                        self.assertTrue(_wait_until(lambda: len(launched_urls) == 1 and ctrl.loginCodeRequired))
                        self.assertTrue(ctrl.loginBrowserOpened)
                        self.assertTrue(launched_urls[0].startswith("https://accounts.google.com/"))

                    # Case 3: Codex never opens browser itself -> Yaver opens EXACTLY ONE tab!
                    ctrl.setChatProvider("codex")
                    with patch.object(QGuiApplication, "platformName", return_value="wayland"), \
                         patch.object(ctrl, "_launch_external_auth_url", side_effect=lambda u: (launched_urls.append(u), True)[1]):
                        ctrl._auto_open_login_browser = True
                        ctrl._login_ready("https://auth.openai.com/oauth/authorize?client_id=test")
                        self.assertTrue(_wait_until(lambda: len(launched_urls) == 2 and ctrl.loginBrowserOpened))

                    # Verify KDE fallback when QDesktopServices.openUrl returns False
                    ctrl._login_url = "https://accounts.google.com/o/oauth2/auth?client_id=test"
                    detached_calls = []
                    with patch("yaver_linux.controller.QDesktopServices.openUrl", return_value=False), \
                         patch("shutil.which", side_effect=lambda name: "/usr/bin/kde-open" if name == "kde-open" else None), \
                         patch("PySide6.QtCore.QProcess.startDetached", side_effect=lambda prog, args: (detached_calls.append((prog, args)), True)[1]):
                        self.assertTrue(ctrl._launch_external_auth_url(ctrl._login_url))
                        self.assertEqual(detached_calls, [("/usr/bin/kde-open", [ctrl._login_url])])

                    # Unsafe URL must be rejected
                    self.assertFalse(ctrl._launch_external_auth_url("https://evil.example/oauth"))
                finally:
                    ctrl.close()

    def test_official_quota_buckets_and_zero_token_connection_testing(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-acp-quota-test-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            fake_agy = _write_fake_agy(root, state_file)

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                ctrl = self._make_controller(td, fake_agy)
                try:
                    _pump(100)
                    ctrl.setChatProvider("antigravity_acp")
                    ctrl.connectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl.authenticated))

                    # Deliver official statusLine metadata/quota snapshot
                    gen = ctrl.acp_provider._metadata_probe_gen
                    ctrl.acp_provider._on_metadata_probe_finished(gen, {
                        "email": "real.owner@gmail.com",
                        "plan_tier": "Google AI Pro",
                        "quota": {
                            "gemini-5h": {"remaining_fraction": 0.76, "reset_time": "2026-12-02T00:21:09Z", "reset_in_seconds": 12000},
                            "gemini-weekly": {"remaining_fraction": 0.68, "reset_time": "2026-12-08T14:21:09Z", "reset_in_seconds": 580000},
                            "3p-5h": {"remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z", "reset_in_seconds": 0},
                            "3p-weekly": {"remaining_fraction": 0.0, "reset_time": "2026-12-04T07:09:25Z", "reset_in_seconds": 209355},
                        },
                    })
                    self.assertTrue(ctrl.accountIdentityVerified)
                    self.assertEqual(ctrl.accountEmail, "real.owner@gmail.com")
                    self.assertIn("%76 kalan", ctrl.accountQuotaSummary)
                    self.assertIn("%68 kalan", ctrl.accountQuotaSummary)
                    self.assertEqual(ctrl.providerHealthState, "connected_usable")

                    # Zero-token connection test on usable Gemini model -> ok
                    ctrl.testAccountConnection()
                    self.assertTrue(_wait_until(lambda: ctrl.accountTestState == "ok"))
                    self.assertIn("0 token", ctrl.accountTestMessage)
                    self.assertIn("%76 kalan", ctrl.accountTestMessage)

                    # Switch active model to a Claude model whose 3p-weekly bucket is 0% -> quota_limited!
                    ctrl._model = "claude-sonnet-5-5-high"
                    self.assertIn("Claude", ctrl.accountQuotaSummary)
                    self.assertIn("%0 kalan", ctrl.accountQuotaSummary)
                    self.assertEqual(ctrl.providerHealthState, "connected_quota_limited")

                    ctrl.testAccountConnection()
                    self.assertTrue(_wait_until(lambda: ctrl.accountTestState == "quota_limited"))
                    self.assertIn("kota sınırında", ctrl.accountTestMessage.lower())

                    # Stale metadata generation after switch must be ignored!
                    old_gen = ctrl.acp_provider._metadata_probe_gen
                    ctrl.acp_provider._clear_identity()
                    ctrl.acp_provider._on_metadata_probe_finished(old_gen, {"email": "stale@gmail.com", "quota": {}})
                    self.assertEqual(ctrl.acp_provider.account_email, "")

                    # Codex zero-token connection test: ok vs quota_limited vs auth_error
                    ctrl.setChatProvider("codex")
                    codex = ctrl.codex_provider
                    codex.ready = True
                    codex.process.state = lambda: __import__("PySide6.QtCore").QtCore.QProcess.ProcessState.Running
                    def _codex_rpc_ok(method, params, cb, timeout=20, optional=False):
                        if method == "account/read":
                            cb({"account": {"type": "chatgpt", "email": "codex@example.com", "planType": "plus"}})
                        elif method == "model/list":
                            cb({"data": [{"id": "gpt-6", "displayName": "GPT-6", "isDefault": True}]})
                        elif method == "account/rateLimits/read":
                            cb({"ordinaryUsageAllowed": True, "rateLimits": {"primary": {"usedPercent": 15, "windowDurationMins": 300}, "secondary": {"usedPercent": 40, "windowDurationMins": 10080}}})
                    codex._request = _codex_rpc_ok
                    ctrl.testAccountConnection()
                    self.assertEqual(ctrl.accountTestState, "ok")
                    self.assertIn("%85 kalan", ctrl.accountQuotaSummary)
                    self.assertIn("%60 kalan", ctrl.accountQuotaSummary)
                    self.assertIn("0 token", ctrl.accountTestMessage)

                    # Codex quota exhausted -> quota_limited
                    def _codex_rpc_limited(method, params, cb, timeout=20, optional=False):
                        if method == "account/read":
                            cb({"account": {"type": "chatgpt", "email": "codex@example.com", "planType": "plus"}})
                        elif method == "model/list":
                            cb({"data": [{"id": "gpt-6", "displayName": "GPT-6", "isDefault": True}]})
                        elif method == "account/rateLimits/read":
                            cb({"ordinaryUsageAllowed": False, "rateLimits": {"primary": {"usedPercent": 100, "windowDurationMins": 300}}})
                    codex._request = _codex_rpc_limited
                    ctrl.testAccountConnection()
                    self.assertEqual(ctrl.accountTestState, "quota_limited")

                    # Codex unauthenticated -> auth_error
                    codex._request = lambda method, params, cb, timeout=20, optional=False: cb({"account": None}) if method == "account/read" else None
                    ctrl.testAccountConnection()
                    self.assertEqual(ctrl.accountTestState, "auth_error")
                finally:
                    ctrl.close()

    def test_verified_identity_persistence_reconnect_restart_and_invalidation(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-id-persist-") as td:
            root = Path(td)
            state_file = root / "fake_state.json"
            fake_agy = _write_fake_agy(root, state_file)

            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch("yaver_linux.controller.check_agy_availability", return_value=(True, str(fake_agy))):
                # Process #1: authenticate ACP, verify email persists across status updates, model changes, empty probe, reconnect
                ctrl1 = self._make_controller(td, fake_agy)
                try:
                    _pump(100)
                    ctrl1.setChatProvider("antigravity_acp")
                    ctrl1.connectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl1.authenticated))

                    gen = ctrl1.acp_provider._metadata_probe_gen
                    ctrl1.acp_provider._on_metadata_probe_finished(gen, {
                        "email": "persist.user@gmail.com",
                        "plan_tier": "Google AI Pro",
                        "quota": {"gemini-5h": {"remaining_fraction": 0.8, "reset_time": "", "reset_in_seconds": 0}},
                    })
                    self.assertTrue(ctrl1.accountIdentityVerified)
                    self.assertEqual(ctrl1.accountEmail, "persist.user@gmail.com")

                    # Empty metadata update MUST NOT overwrite valid email!
                    gen2 = ctrl1.acp_provider._metadata_probe_gen
                    ctrl1.acp_provider._on_metadata_probe_finished(gen2, {"email": "", "plan_tier": "", "quota": {}})
                    self.assertEqual(ctrl1.accountEmail, "persist.user@gmail.com")
                    self.assertTrue(ctrl1.accountIdentityVerified)

                    # Status update & model selection MUST preserve verified email!
                    ctrl1.acp_provider.statusChanged.emit("Gemini yanıt hazırlıyor…")
                    ctrl1.selectModel("gemini-4-neon-high")
                    self.assertEqual(ctrl1.accountEmail, "persist.user@gmail.com")
                    self.assertTrue(ctrl1.accountIdentityVerified)

                    # Reconnect MUST preserve verified email (never disappears!)
                    ctrl1.reconnectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl1.authenticated))
                    self.assertEqual(ctrl1.accountEmail, "persist.user@gmail.com")
                    self.assertTrue(ctrl1.accountIdentityVerified)
                finally:
                    ctrl1.close()

                # Process #2 (Yaver restart on same profile): verified email MUST NOT show while disconnected,
                # and MUST restore seamlessly once ACP authenticates — and detect external account replacement!
                ctrl2 = self._make_controller(td, fake_agy)
                try:
                    _pump(100)
                    ctrl2.setChatProvider("antigravity_acp")
                    # While disconnected, never display cached email as verified
                    self.assertFalse(ctrl2.authenticated)
                    self.assertFalse(ctrl2.accountIdentityVerified)
                    self.assertEqual(ctrl2.accountEmail, "")

                    ctrl2.connectAntigravityAcp()
                    self.assertTrue(_wait_until(lambda: ctrl2.authenticated))
                    # Immediately restored for verified active session across restart
                    self.assertTrue(ctrl2.accountIdentityVerified)
                    self.assertEqual(ctrl2.accountEmail, "persist.user@gmail.com")

                    # External session replacement detected by live probe -> replaces email immediately!
                    gen3 = ctrl2.acp_provider._metadata_probe_gen
                    ctrl2.acp_provider._on_metadata_probe_finished(gen3, {
                        "email": "second.account@gmail.com",
                        "plan_tier": "Google AI Pro",
                        "quota": {},
                    })
                    self.assertEqual(ctrl2.accountEmail, "second.account@gmail.com")
                    self.assertEqual(ctrl2.preferences.values["accountProfiles"]["antigravity_acp"]["email"], "second.account@gmail.com")

                    # Logout MUST purge persisted identity completely!
                    ctrl2.logoutAntigravityAcp()
                    _pump(120)
                    self.assertFalse(ctrl2.authenticated)
                    self.assertEqual(ctrl2.accountEmail, "")
                    self.assertNotIn("antigravity_acp", ctrl2.preferences.values.get("accountProfiles", {}))

                    # Codex same lifecycle: sparse update doesn't wipe email; replacement updates; logout purges!
                    ctrl2.setChatProvider("codex")
                    codex = ctrl2.codex_provider
                    codex.ready = True
                    codex._request = lambda method, params, cb, timeout=20, optional=False: None
                    codex._account({"account": {"type": "chatgpt", "email": "first@codex.example", "planType": "plus"}})
                    self.assertEqual(ctrl2.accountEmail, "first@codex.example")
                    self.assertEqual(ctrl2.preferences.values["accountProfiles"]["codex"]["email"], "first@codex.example")

                    # Sparse account/read missing email -> preserves valid email
                    codex._account({"account": {"type": "chatgpt", "email": "", "planType": "plus"}})
                    self.assertEqual(ctrl2.accountEmail, "first@codex.example")

                    # External session replacement -> replaces with new email
                    codex._account({"account": {"type": "chatgpt", "email": "second@codex.example", "planType": "pro"}})
                    self.assertEqual(ctrl2.accountEmail, "second@codex.example")
                    self.assertEqual(ctrl2.accountPlan, "ChatGPT Pro")
                    self.assertEqual(ctrl2.preferences.values["accountProfiles"]["codex"]["email"], "second@codex.example")

                    # Logout purges persisted Codex profile
                    ctrl2.logoutCodex()
                    self.assertNotIn("codex", ctrl2.preferences.values.get("accountProfiles", {}))
                finally:
                    ctrl2.close()

    def test_unified_google_session_fallback_to_agy_login_no_browser(self):
        """Real agy v1.5.30 regression: when a unified Google session is active, `agy acp --login` exits 1 with
        'Error: unified Google session is active; run agy login to sign in again'. Provider must seamlessly
        launch `agy login --no-browser` and complete OAuth URL + code exchange without failing."""
        with tempfile.TemporaryDirectory() as td:
            fake_agy = Path(td) / "agy"
            fake_agy.write_text(
                "#!/usr/bin/env python3\n"
                "import sys\n"
                "args = sys.argv[1:]\n"
                "if args == ['acp', '--login']:\n"
                "    print(\"Error: unified Google session is active; run 'agy login' to sign in again\", flush=True)\n"
                "    sys.exit(1)\n"
                "if args == ['login', '--no-browser']:\n"
                "    print('Open this URL in a browser to sign in with Google:', flush=True)\n"
                "    print('  https://accounts.google.com/o/oauth2/auth?client_id=test&state=unified123', flush=True)\n"
                "    code = sys.stdin.readline().strip()\n"
                "    if code == 'GOOD-UNIFIED-CODE':\n"
                "        print('Signed in as unified.owner@example.com (Google OAuth).', flush=True)\n"
                "        sys.exit(0)\n"
                "    print('Error: invalid_grant', flush=True)\n"
                "    sys.exit(1)\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            fake_agy.chmod(0o755)
            prov = AntigravityAcpProvider()
            urls = []
            errs = []
            succeeded = []
            prov.loginReady.connect(lambda u: urls.append(u) if u else None)
            prov.error.connect(lambda e: errs.append(e))
            prov.loginSucceeded.connect(lambda: succeeded.append(prov.account_email))
            with patch("yaver_linux.providers.antigravity_acp.find_agy_binary", return_value=fake_agy), \
                 patch.object(prov, "connect_service"):
                prov.login()
                self.assertTrue(_wait_until(lambda: bool(urls) and prov.auth_flow_state == "awaiting_code", 4000))
                self.assertEqual(prov._login_cmd_mode, "unified")
                self.assertEqual(errs, [])
                self.assertTrue(prov.submit_login_code("GOOD-UNIFIED-CODE"))
                self.assertTrue(_wait_until(lambda: bool(succeeded), 4000))
                self.assertEqual(succeeded[-1], "unified.owner@example.com")
                self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
