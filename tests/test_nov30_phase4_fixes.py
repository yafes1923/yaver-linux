"""Focused regression tests for the November 30, 2026 Phase 4 owner acceptance fixes."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from yaver_linux.actions.catalog import recognize
from yaver_linux.actions.portal import LivePipeWireStream
from yaver_linux.agent.app_install import AppInstallService
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.desktop_control import DesktopControlService
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.generated_app import GeneratedApplicationService
from yaver_linux.agent.policy import should_bypass_redundant_root_approval
from yaver_linux.agent.runtime import collect_runtime_sources
from yaver_linux.agent.visual_perception import analyze_frame_health
from yaver_linux.audio.conversation import VoiceConversation
from yaver_linux.audio.providers import FasterWhisperSTT, TECHNICAL_TERMS
from yaver_linux.local_system import classify_local_query, execute_local_query
from yaver_linux.network.exa import parse as parse_exa
from yaver_linux.network.news_outcome import resolve_news_sources
from yaver_linux.providers.openai_api import OpenAIProvider
from yaver_linux.providers.openai_usage import normalize_reasoning_effort, uses_responses_api
from yaver_linux.security import Mode
from yaver_linux.system_events import _classify_os_event, read_system_events
from yaver_linux.telemetry import all_temperature_sensors, friendly_sensors


def _png_bytes(color=(30, 60, 120), *, draw_ui=True, size=(640, 400)) -> bytes:
    img = Image.new("RGB", size, color)
    if draw_ui:
        d = ImageDraw.Draw(img)
        d.rectangle((20, 20, size[0] - 20, 70), fill=(220, 230, 245))
        d.rectangle((40, 100, 260, 220), fill=(40, 180, 120))
        d.rectangle((290, 100, 580, 320), fill=(240, 240, 240))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class OpenAIApiCompatTests(unittest.TestCase):
    """Item #1: OpenAI API endpoint & reasoning_effort compatibility without paid calls."""

    def test_reasoning_models_route_to_responses_api_and_preserve_sanitized_diag(self):
        self.assertTrue(uses_responses_api("gpt-6-luna"))
        self.assertTrue(uses_responses_api("gpt-6-astra"))
        self.assertTrue(uses_responses_api("gpt-5.4"))
        self.assertTrue(uses_responses_api("o4-mini"))
        self.assertFalse(uses_responses_api("gpt-4.1-mini"))
        self.assertFalse(uses_responses_api("gpt-4o"))

        # gpt-6-astra / o3 / o4-mini reject 'none' -> omitted (None) or mapped to a supported effort
        self.assertNotEqual(normalize_reasoning_effort("gpt-6-astra", "none"), "none")
        self.assertNotEqual(normalize_reasoning_effort("o4-mini", "none"), "none")
        self.assertEqual(normalize_reasoning_effort("gpt-6-luna", "medium"), "medium")

        class _FakeResp:
            def __init__(self, status=200, body=b"", headers=None):
                self.status = status
                self._body = body
                self._headers = headers or {}

            def getheader(self, name, default=None):
                for k, v in self._headers.items():
                    if k.lower() == name.lower():
                        return v
                return default

            def read(self, n=-1):
                return self._body

        captured = {}

        class _FakeConn:
            def request(self, method, path, body=None, headers=None):
                captured["method"] = method
                captured["path"] = path
                captured["body"] = json.loads(body.decode("utf-8"))

            def getresponse(self):
                payload = json.dumps({
                    "id": "resp_test_1",
                    "model": "gpt-6-luna",
                    "status": "completed",
                    "output": [
                        {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Hazır."}]}
                    ],
                    "usage": {"input_tokens": 20, "output_tokens": 5, "input_tokens_details": {"cached_tokens": 4}},
                }).encode("utf-8")
                return _FakeResp(200, payload, {"Content-Type": "application/json"})

            def close(self):
                pass

        with tempfile.TemporaryDirectory(prefix="jarvis-oai-test-") as td:
            prov = OpenAIProvider(
                Path(td),
                connection_factory=lambda *a, **kw: _FakeConn(),
            )
            payload = {
                "model": "gpt-6-luna",
                "instructions": "Sistem",
                "input": [{"role": "user", "content": [{"type": "input_text", "text": "Merhaba"}]}],
                "tools": OpenAIProvider._responses_tools(
                    [{"name": "files_list", "description": "List", "inputSchema": {"type": "object", "properties": {}}}]
                ),
                "reasoning": {"effort": normalize_reasoning_effort("gpt-6-luna", "medium")},
                "store": False,
                "stream": False,
            }
            self.assertNotIn("reasoning_effort", payload)
            self.assertEqual(payload["reasoning"], {"effort": "medium"})
            self.assertFalse(payload["store"])
            text, calls, finish, usage, _ = prov._responses_round(1, payload, "sk-test-never-logged", threading.Event())
            self.assertEqual(captured["path"], "/v1/responses")
            self.assertEqual(text, "Hazır.")
            self.assertEqual(calls, [])
            self.assertEqual(usage.get("cached_input_tokens"), 4)

            err_body = json.dumps({
                "error": {"type": "invalid_request_error", "param": "reasoning_effort", "message": "sk-secret1234567890"}
            }).encode("utf-8")
            cat, base_msg = prov._classify_http_error(400, err_body)
            self.assertEqual(cat, "invalid_request")
            diag = prov._format_invalid_request_diag(
                base_msg,
                payload,
                _FakeResp(400, err_body, {"x-request-id": "req_71c5060a9f3e46dc8c8857a95f54ff29"}),
                "/v1/responses",
            )
            self.assertIn("req_71c5060a9f3e46dc8c8857a95f54ff29", diag)
            self.assertIn("reasoning_effort", diag)
            self.assertIn("/v1/responses", diag)
            self.assertNotIn("sk-secret1234567890", diag)


class RootAuthorizationTests(unittest.TestCase):
    """Item #2: Eliminate redundant approvals in Root while preserving critical/Advice/destructive gates."""

    def test_created_file_revision_and_low_risk_root_bypass_without_weakening_critical_gates(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-root-auth-") as td:
            root = Path(td)
            fops = FileOperationService(base_root=root)
            created = fops.create_text_file(
                str(root / "arac_bakim_rota.py"),
                "print('v1')\n",
                conversation_id="conv-1",
            )
            self.assertTrue(created["ok"])
            self.assertTrue(fops.is_created_in_conversation(str(root / "arac_bakim_rota.py"), "conv-1"))
            self.assertFalse(fops.is_created_in_conversation(str(root / "arac_bakim_rota.py"), "conv-other"))

            from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel
            from types import SimpleNamespace

            v_approve = SimpleNamespace(decision="require_approval", allowed=False, requires_approval=True, risk=RiskLevel.LOW)
            spec_low = CapabilitySpec(
                name="files.patch_text", title_tr="t", description_tr="d", category="files",
                risk=RiskLevel.LOW, read_only=False, input_schema={}, handler=lambda *a: {},
            )
            # In Root mode, revising a file Yaver created in this conversation needs ZERO redundant approval
            self.assertTrue(
                should_bypass_redundant_root_approval(
                    "files.patch_text",
                    {"path": str(root / "arac_bakim_rota.py")},
                    mode=Mode.ROOT,
                    verdict=v_approve,
                    spec=spec_low,
                    file_service=fops,
                    conversation_id="conv-1",
                    allow_low_risk_root=False,
                )
            )
            # Direct user-requested Root turn: verify_gui_app / desktop.open_path bypass,
            # while files.patch_text on an unowned pre-existing file MUST retain explicit approval (Dec 8 H1 hardening).
            v_allow = SimpleNamespace(decision="allow", allowed=True, requires_approval=False, risk=RiskLevel.LOW)
            self.assertFalse(
                should_bypass_redundant_root_approval(
                    "files.patch_text", {"path": str(root / "other.py")}, mode=Mode.ROOT,
                    verdict=v_approve, spec=spec_low, allow_low_risk_root=True,
                ),
            )
            for cap in ("system.verify_gui_app", "desktop.open_path"):
                self.assertTrue(
                    should_bypass_redundant_root_approval(
                        cap, {"path": str(root / "other.py")}, mode=Mode.ROOT,
                        verdict=v_allow, spec=spec_low, allow_low_risk_root=True,
                    ),
                    cap,
                )
            # files.revise_created_text requires file_service + matching conversation_id
            self.assertTrue(
                should_bypass_redundant_root_approval(
                    "files.revise_created_text",
                    {"path": str(root / "arac_bakim_rota.py")},
                    mode=Mode.ROOT,
                    verdict=v_approve,
                    spec=spec_low,
                    file_service=fops,
                    conversation_id="conv-1",
                    allow_low_risk_root=True,
                )
            )
            # Advice mode NEVER bypasses
            self.assertFalse(
                should_bypass_redundant_root_approval(
                    "files.patch_text",
                    {"path": str(root / "arac_bakim_rota.py")},
                    mode=Mode.ADVICE,
                    verdict=v_approve,
                    spec=spec_low,
                    file_service=fops,
                    conversation_id="conv-1",
                    allow_low_risk_root=True,
                )
            )
            # Destructive / privileged / sensitive operations NEVER bypass
            spec_high = CapabilitySpec(
                name="files.trash", title_tr="t", description_tr="d", category="files",
                risk=RiskLevel.CRITICAL, read_only=False, input_schema={}, handler=lambda *a: {},
            )
            v_high = SimpleNamespace(decision="require_approval", allowed=False, requires_approval=True, risk=RiskLevel.CRITICAL)
            for critical_cap in ("files.trash", "files.move", "packages.prepare_install", "system.run_command"):
                self.assertFalse(
                    should_bypass_redundant_root_approval(
                        critical_cap, {}, mode=Mode.ROOT,
                        verdict=v_high, spec=spec_high, allow_low_risk_root=True,
                    ),
                    critical_cap,
                )


class GeneratedAppVerificationTests(unittest.TestCase):
    """Item #3: Safe isolated real GUI verification (resize, maximize, fullscreen, persistence, reopen, defect detection)."""

    def test_verify_gui_app_passes_responsive_persistent_app_and_catches_black_defect(self):
        import hashlib
        with tempfile.TemporaryDirectory(prefix="jarvis-gui-verify-") as td:
            root = Path(td)
            fops = FileOperationService(base_root=root)
            svc = GeneratedApplicationService(root / "data", fops)
            good_app = root / "good_app.py"
            good_code = (
                "import json, os, pathlib, tkinter as tk\n"
                "state_path = pathlib.Path(os.environ.get('XDG_DATA_HOME', '.')) / 'good_app_state.json'\n"
                "state_path.parent.mkdir(parents=True, exist_ok=True)\n"
                "data = json.loads(state_path.read_text()) if state_path.exists() else {'runs': 0}\n"
                "data['runs'] += 1\n"
                "state_path.write_text(json.dumps(data))\n"
                "root = tk.Tk()\n"
                "root.title('Responsive Test App')\n"
                "root.geometry('900x600')\n"
                "root.configure(bg='#1e293b')\n"
                "hdr = tk.Label(root, text=f\"Run {data['runs']}\", bg='#0ea5e9', fg='white', font=('Sans', 20))\n"
                "hdr.pack(fill='x', padx=16, pady=16)\n"
                "body = tk.Frame(root, bg='#f8fafc')\n"
                "body.pack(fill='both', expand=True, padx=16, pady=16)\n"
                "btn = tk.Button(body, text='Kaydet', bg='#10b981', fg='white', font=('Sans', 16))\n"
                "btn.pack(pady=24)\n"
                "root.mainloop()\n"
            )
            good_app.write_text(good_code, encoding="utf-8")
            good_sha = hashlib.sha256(good_code.encode("utf-8")).hexdigest()
            res = svc.verify_gui_application(str(good_app), good_sha, root=root)
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["verified"], res)
            self.assertTrue(res["reopen_ok"], res)
            self.assertTrue(res["persistence_ok"], res)
            self.assertEqual(res["defects"], [], res)

            bad_app = root / "black_app.py"
            bad_code = (
                "import tkinter as tk\n"
                "root = tk.Tk()\n"
                "root.title('Blank Defect App')\n"
                "root.geometry('800x500')\n"
                "root.configure(bg='#000000')\n"
                "root.mainloop()\n"
            )
            bad_app.write_text(bad_code, encoding="utf-8")
            bad_sha = hashlib.sha256(bad_code.encode("utf-8")).hexdigest()
            bad_res = svc.verify_gui_application(str(bad_app), bad_sha, root=root)
            self.assertFalse(bad_res["ok"], bad_res)
            self.assertTrue(any("black" in d or "blank" in d for d in bad_res.get("defects", [])), bad_res)


class ExaNewsResearchTests(unittest.TestCase):
    """Item #4: Exa news direct URLs, publication dates, runtime source preservation & incomplete guard."""

    def test_exa_parse_and_runtime_source_preserve_dates_and_urls(self):
        payload = {
            "results": [
                {
                    "title": "Yeni Linux Çekirdeği Yayınlandı",
                    "url": "https://example.org/news/2026/12/linux-kernel-release",
                    "publishedDate": "2026-12-01T11:30:00Z",
                    "text": "Yeni Linux çekirdeği performans iyileştirmeleri içeriyor.",
                }
            ]
        }
        parsed = parse_exa(payload, "news")
        hits = parsed["hits"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["url"], "https://example.org/news/2026/12/linux-kernel-release")
        self.assertEqual(hits[0]["published"], "2026-12-01T11:30:00Z")
        self.assertEqual(parsed["provider"], "Exa")

        # Simulate search_lead followed by page_read with no <meta> date -> MUST keep Exa date!
        sources = []
        seen = set()
        collect_runtime_sources(
            sources,
            seen,
            {
                "results": [
                    {
                        "title": hits[0]["title"],
                        "url": hits[0]["url"],
                        "published": hits[0]["published"],
                        "published_source": "provider_metadata",
                        "provider": "Exa",
                    }
                ]
            },
            "web.search",
        )
        collect_runtime_sources(
            sources,
            seen,
            {"title": hits[0]["title"], "url": hits[0]["url"], "published": "", "ok": True},
            "web.read_page",
        )
        self.assertEqual(len(sources), 1)
        self.assertTrue(sources[0]["published"].startswith("2026-12-01T14:30:00"), sources[0])

        # resolve_news_sources accepts verified direct article URL + provider_metadata date
        md = (
            "### 1. Yeni Linux Çekirdeği\n"
            "Güncelleme bugün yayınlandı. "
            "[Kaynak](https://example.org/news/2026/12/linux-kernel-release)"
        )
        resolved_text, selected = resolve_news_sources(md, sources)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["url"], "https://example.org/news/2026/12/linux-kernel-release")
        self.assertTrue(selected[0]["published"].startswith("2026-12-01T14:30:00"), selected[0])
        self.assertIn("https://example.org/news/2026/12/linux-kernel-release", resolved_text)


class PackageDiscoveryTests(unittest.TestCase):
    """Item #5: Natural-language package resolution (Proton VPN) using real distro/repo metadata."""

    def test_proton_vpn_resolves_to_verified_official_package_without_hardcoding(self):
        self.assertEqual(recognize("Proton VPN kur"), ("package.install", {"package": "proton vpn"}))
        # Multi-step install+open should NOT be hijacked into standalone one-shot install
        self.assertIsNone(recognize("Proton VPN kur ve aç"))

        svc = AppInstallService()
        res = svc.resolve_package_candidates("Proton VPN")
        self.assertTrue(res["ok"])
        self.assertIsNotNone(res["recommended"])
        self.assertEqual(res["recommended"]["package"], "proton-vpn-gtk-app")
        self.assertFalse(res["ambiguous"])

        # Prepare secure install preview (STRICTLY read-only / preview only, never installs!)
        prev = svc.prepare_secure_install("Proton VPN")
        self.assertTrue(prev["ok"], prev)
        self.assertFalse(prev["executed"])
        self.assertEqual(prev["package"], "proton-vpn-gtk-app")
        self.assertEqual(prev["resolved_from"], "Proton VPN")


class DesktopReliabilityAndEventsTests(unittest.TestCase):
    """Item #6 + Owner Log Addendum: Focus fresh=True, Yaver own window, blank-view detection, PipeWire hygiene, Steam severity, UFW-resilient journal."""

    def test_frame_health_detects_black_and_healthy_views(self):
        black = _png_bytes((0, 0, 0), draw_ui=False)
        healthy = _png_bytes((30, 60, 120), draw_ui=True)
        h_bad = analyze_frame_health(black, window_bounds={"x": 0, "y": 0, "width": 640, "height": 400})
        h_good = analyze_frame_health(healthy, window_bounds={"x": 0, "y": 0, "width": 640, "height": 400})
        self.assertFalse(h_bad["healthy"])
        self.assertEqual(h_bad["issue"], "all_black_view")
        self.assertTrue(h_good["healthy"])

    def test_activate_window_uses_fresh_focus_and_kwin_fallback(self):
        be = DesktopBackendAdapter()
        calls = []

        def fake_focused(cancel_event=None, fresh=False):
            calls.append(fresh)
            return {"ok": True, "window": {"window_id": 42, "pid": os.getpid(), "app_id": "yaver-linux", "title": "Yaver Linux"}}

        with patch.object(be, "_call_mcp_json", return_value=(True, {})), patch.object(be, "focused_window", side_effect=fake_focused):
            res = be.activate_window(pid=os.getpid(), title="Yaver")
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertTrue(all(calls), f"expected fresh=True on focus checks, got {calls}")

    def test_focus_app_recognizes_jarvis_own_window(self):
        be = DesktopBackendAdapter()
        dc = DesktopControlService(desktop_backend=be)
        with patch.object(be, "activate_window", return_value={"ok": True, "verified": True}) as act:
            res = dc.focus_app("Yaver")
        self.assertTrue(res["ok"])
        self.assertTrue(res["verified"])
        self.assertEqual(res["app_id"], "yaver-linux")
        act.assert_called_once()

    def test_pipewire_command_uses_eos_on_shutdown(self):
        stream = LivePipeWireStream(-1, 123, autostart=False)
        cmd = stream._build_command(7)
        self.assertIn("-e", cmd)

    def test_steam_not_running_severity_and_ufw_resilient_journal_collection(self):
        cls = _classify_os_event(
            "steam-runtime-steam-remote",
            "",
            "E: Steam is not running: No such device or address",
            "3",
        )
        self.assertEqual(cls["severity"], "Bilgilendirme")
        self.assertFalse(cls["needs_action"])

        # Simulate 160 UFW lines filling main query while real KWin/systemd error sits in user/err slices
        ufw_lines = "\n".join(
            json.dumps({
                "__CURSOR": f"ufw-{i}",
                "__REALTIME_TIMESTAMP": str(1764500000000000 + i),
                "SYSLOG_IDENTIFIER": "kernel",
                "PRIORITY": "4",
                "MESSAGE": "[UFW BLOCK] IN=enp5s0 OUT= SRC=1.2.3.4 DST=5.6.7.8",
            })
            for i in range(160)
        )
        user_kwin = json.dumps({
            "__CURSOR": "kwin-1",
            "__REALTIME_TIMESTAMP": "1764500000000500",
            "SYSLOG_IDENTIFIER": "kwin_wayland",
            "PRIORITY": "4",
            "MESSAGE": "Failed to allocate a graphics buffer for a swapchain",
        })
        err_line = json.dumps({
            "__CURSOR": "err-1",
            "__REALTIME_TIMESTAMP": "1764500000000600",
            "SYSLOG_IDENTIFIER": "systemd-coredump",
            "PRIORITY": "2",
            "MESSAGE": "Process 1234 (demo) dumped core.",
        })

        def fake_runner(argv):
            if "--failed" in argv:
                return ""
            if "--user" in argv:
                return user_kwin
            if "err..emerg" in argv:
                return err_line
            if "limine-snapper-sync.service" in argv:
                return ""
            return ufw_lines

        report = read_system_events(runner=fake_runner)
        events = report["events"] if isinstance(report, dict) else report
        titles = " ".join(ev.get("title", "") for ev in events)
        self.assertIn("Grafik görüntü tamponu", titles)
        self.assertIn("beklenmedik şekilde sonlandı", titles)


class VoiceOutcomesTests(unittest.TestCase):
    """Item #7: Broader Turkish terms, uncertain transcript handling, spoken failure & completion outcomes."""

    def test_technical_terms_general_and_spoken_failure_announced_in_voice_session(self):
        self.assertNotIn("Palandöken", TECHNICAL_TERMS)
        self.assertIn("Proton", TECHNICAL_TERMS)
        self.assertIn("CachyOS", TECHNICAL_TERMS)

        class _Prefs:
            def __init__(self):
                self.values = {
                    "spokenReplies": True,
                    "voiceResponseLength": "short",
                    "sttModel": "",
                    "ttsModel": "",
                    "speechRate": 1.0,
                    "addressName": "",
                    "wakeWordEnabled": False,
                }

            def set(self, **kw):
                self.values.update(kw)

        class _DummyWorker:
            def __init__(self):
                self.submitted = []
                _sig = type("_Sig", (), {"connect": lambda self, fn: None})()
                self.result = _sig
                self.error = _sig
                self.failed = _sig
                self.crashed = _sig

            def submit(self, payload, timeout=None):
                self.submitted.append(payload)
                return True

            def cancel(self):
                pass

            def close(self):
                pass

        tts = _DummyWorker()
        stt = _DummyWorker()
        vc = VoiceConversation(_Prefs(), audio=None, stt=stt, tts=tts)
        vc._ensure_audio = lambda: None
        vc._active = True
        vc._continuous = True
        vc.awaiting_reply = True
        vc._state = "thinking"

        # Failed turn with speak_failure=True MUST speak concise Turkish failure outcome!
        vc.reply("Paket deposu bulunamadı.", successful=False, voice_turn=True, speak_failure=True)
        self.assertEqual(len(tts.submitted), 1)
        self.assertIn("Paket deposu bulunamadı", tts.submitted[0]["text"])

        # Very low confidence uncertain Turkish transcript asks for clarification instead of firing actions
        emitted = []
        vc.message.connect(lambda m: emitted.append(m))
        vc._state = "transcribing"
        vc._transcribed({
            "text": "mırıl mırıl",
            "confidence": {"avgLogprob": -0.98, "noSpeechProb": 0.55, "uncertain": True, "veryLowConfidence": True},
        })
        self.assertEqual(emitted, [])
        self.assertEqual(len(tts.submitted), 2)
        self.assertIn("Tam anlayamadım", tts.submitted[1]["text"])


class SystemInfoTests(unittest.TestCase):
    """Item #8: Broad system-health summary + all relevant available temperature sensors."""

    def test_broad_health_and_all_relevant_sensors(self):
        self.assertEqual(classify_local_query("sistem sağlığım nasıl?"), ("system.local", {"aspect": "summary"}))
        self.assertEqual(classify_local_query("sistem durumu nasıl"), ("system.local", {"aspect": "summary"}))
        self.assertEqual(classify_local_query("sıcaklıklarım nasıl?"), ("system.local", {"aspect": "temps"}))

        summary = execute_local_query("summary")
        for token in ("İşlemci (CPU)", "Ekran kartı (GPU)", "Bellek (RAM)", "Depolama", "Sıcaklık sensörleri", "Fanlar"):
            self.assertIn(token, summary)

        temps = execute_local_query("temps")
        self.assertIn("İşlemci sıcaklığı", temps)
        self.assertIn("Ekran kartı sıcaklığı", temps)

        # Verify friendly_sensors keeps junction, Tccd1, RAM (spd5118), chipset (prom21_xhci), NVMe Sensor 2
        sample_raw = [
            {"name": "k10temp", "label": "Tctl", "value": 45.0, "source": "/s/1", "device": "/d/cpu"},
            {"name": "k10temp", "label": "Tccd1", "value": 38.0, "source": "/s/2", "device": "/d/cpu"},
            {"name": "amdgpu", "label": "edge", "value": 34.0, "source": "/s/3", "device": "/d/gpu"},
            {"name": "amdgpu", "label": "junction", "value": 36.0, "source": "/s/4", "device": "/d/gpu"},
            {"name": "amdgpu", "label": "mem", "value": 31.0, "source": "/s/5", "device": "/d/gpu"},
            {"name": "nvme", "label": "Composite", "value": 33.0, "source": "/s/6", "device": "/d/nvme"},
            {"name": "nvme", "label": "Sensor 2", "value": 70.0, "source": "/s/7", "device": "/d/nvme"},
            {"name": "spd5118", "label": "temp1", "value": 29.0, "source": "/s/8", "device": "/d/ram"},
            {"name": "prom21_xhci", "label": "temp1", "value": 51.0, "source": "/s/9", "device": "/d/chip"},
        ]
        mapped = all_temperature_sensors(sample_raw)
        self.assertEqual(len(mapped), 9)
        self.assertEqual(len(friendly_sensors(sample_raw)), 4)


class AcpAutoConnectAndDynamicModelsTests(unittest.TestCase):
    """Phase 4 continuation #1: ACP auto-connect on selection/startup & live dynamic model discovery."""

    def test_acp_discovers_live_models_without_hardcoded_retired_defaults(self):
        from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider

        prov = AntigravityAcpProvider()
        seen_models = []
        seen_quota = []
        prov.modelsChanged.connect(seen_models.append)
        prov.quotaChanged.connect(seen_quota.append)

        # Live session/new payload with currentModelId and NO retired gemini-3.8-flash-* models
        prov._session_created(
            {
                "sessionId": "sid-live-1",
                "models": {
                    "availableModels": [
                        {"modelId": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"},
                        {"modelId": "gemini-4-carbon-medium", "name": "Gemini 4 Carbon (Medium)"},
                        {"modelId": "claude-sonnet-5-5-medium", "name": "Claude Sonnet 5.5 (Medium)"},
                    ],
                    "currentModelId": "gemini-4-neon-high",
                },
                "_meta": {"antigravity": {"tier": {"name": "Google AI Pro"}}},
            },
            mcp_fp="fp-1",
            for_prompt=False,
        )
        self.assertTrue(prov.authenticated)
        self.assertEqual(prov.configured_model, "gemini-4-neon-high")
        self.assertEqual(prov.tier_name, "Google AI Pro")
        self.assertEqual(len(seen_models), 1)
        ids = [m["id"] for m in seen_models[0]]
        self.assertEqual(ids, ["gemini-4-neon-high", "gemini-4-carbon-medium", "claude-sonnet-5-5-medium"])
        defaults = [m["id"] for m in seen_models[0] if m["default"]]
        self.assertEqual(defaults, ["gemini-4-neon-high"])
        self.assertIn("Google AI Pro", seen_quota[-1])

        # Fallback to configOptions when models.availableModels is absent
        prov2 = AntigravityAcpProvider()
        seen2 = []
        prov2.modelsChanged.connect(seen2.append)
        prov2._session_created(
            {
                "sessionId": "sid-live-2",
                "configOptions": [
                    {
                        "id": "model",
                        "category": "model",
                        "currentValue": "gemini-4-hydrogen-medium",
                        "options": [
                            {"value": "gemini-4-hydrogen-medium", "name": "Gemini 4 Hydrogen"},
                            {"value": "gemini-4-neon", "name": "Gemini 4 Neon"},
                        ],
                    }
                ],
            },
            mcp_fp="fp-2",
            for_prompt=False,
        )
        self.assertEqual(prov2.configured_model, "gemini-4-hydrogen-medium")
        self.assertEqual([m["id"] for m in seen2[0]], ["gemini-4-hydrogen-medium", "gemini-4-neon"])
        prov.close()
        prov2.close()

    def test_controller_auto_connects_acp_on_provider_selection_and_startup_respecting_manual_disconnect(self):
        from PySide6.QtCore import QCoreApplication
        from yaver_linux.controller import Controller

        # The connection is scheduled on the event loop; without an application instance (when this module
        # runs alone) the timer never fires. Earlier modules used to provide one in the full suite.
        _app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory(prefix="jarvis-acp-auto-") as td:
            rt = Path(td) / "rt"
            mem = Path(td) / "mem"
            ctrl = Controller(rt, auto_connect=True, memory_directory=mem)
            try:
                with patch("yaver_linux.controller.check_agy_availability", return_value=(True, "/usr/bin/agy")), \
                     patch.object(ctrl.acp_provider, "connect_service") as mock_conn:
                    ctrl.setChatProvider("antigravity_acp")
                    for _ in range(5):
                        QCoreApplication.processEvents()
                    mock_conn.assert_called_once()
                    self.assertEqual(ctrl.chatProvider, "antigravity_acp")
            finally:
                ctrl.close()

            # Restart with saved chatProvider='antigravity_acp' -> MUST auto-connect on startup!
            ctrl2 = Controller(rt, auto_connect=True, memory_directory=mem)
            try:
                with patch("yaver_linux.controller.check_agy_availability", return_value=(True, "/usr/bin/agy")), \
                     patch.object(ctrl2.acp_provider, "connect_service") as mock_conn2:
                    ctrl2._retry_auto_reconnect()
                    mock_conn2.assert_called_once()

                # Explicit manual disconnect MUST prevent startup auto-reconnect
                ctrl2.disconnectAntigravityAcp()
                with patch("yaver_linux.controller.check_agy_availability", return_value=(True, "/usr/bin/agy")), \
                     patch.object(ctrl2.acp_provider, "connect_service") as mock_conn3:
                    ctrl2._retry_auto_reconnect()
                    mock_conn3.assert_not_called()
            finally:
                ctrl2.close()


class RealDesktopRecoveryAndContextTests(unittest.TestCase):
    """Phase 4 continuation #2 & #3: Cooperative blank-view recovery resuming original task + persistent recovery context."""

    def test_blank_view_triggers_cooperative_restart_resumes_task_and_persists_recovery_context(self):
        from types import SimpleNamespace
        from yaver_linux.agent.task_context import TaskContextStore

        black_png = _png_bytes((0, 0, 0), draw_ui=False)
        healthy_png = _png_bytes((30, 60, 120), draw_ui=True)
        frames = iter([black_png, healthy_png])

        def _capture(target=None):
            return next(frames, healthy_png)

        with tempfile.TemporaryDirectory(prefix="jarvis-rec-ctx-") as td:
            tstore = TaskContextStore(Path(td) / "ctx.db")
            tstore.begin_run("conv-rec-1", run_id="run-1", request="Steam üzerinden kütüphaneyi kontrol et", mode="Root")

            portal_session = SimpleNamespace(active=True, capture=_capture)
            portal_input = SimpleNamespace(_stream_size=(640, 400), _stream_position=(0, 0))
            be = DesktopBackendAdapter(
                portal_session=portal_session,
                portal_input=portal_input,
                input_allowed=lambda: True,
            )
            restarts = []

            class _FakeDesktopControl:
                def restart_app(self, app_query, *, cancel_event=None, verify_screen=True):
                    restarts.append(app_query)
                    return {"ok": True, "verified": True, "app_id": app_query}

            be._desktop_control = _FakeDesktopControl()
            be._task_context_store = tstore
            be._conversation_id_getter = lambda: "conv-rec-1"

            win_info = {"window_id": 99, "pid": 4321, "app_id": "steam", "title": "Steam", "bounds": {"x": 0, "y": 0, "width": 640, "height": 400}}
            with patch.object(be, "focused_window", return_value={"ok": True, "window": win_info}), \
                 patch("yaver_linux.agent.kwin_window.change_window", return_value={"ok": False, "verified": False}), \
                 patch("yaver_linux.agent.desktop_backend.time.sleep", return_value=None):
                res = be.capture_authorized_screen(fresh=True)

            self.assertTrue(res["ok"])
            self.assertEqual(restarts, ["steam"])
            self.assertEqual(res["recovery_method"], "cooperative_restart")
            self.assertTrue(res["recovery_succeeded"])
            self.assertTrue(res["resume_original_task"])
            self.assertFalse(res["blank_view_detected"])

            # Verify recovery context is preserved in TaskContextStore for follow-up turns!
            ctx_text, _ = tstore.build_prompt_context("conv-rec-1", current_request="şimdi devam et", compact=True)
            self.assertIn("recovery_events", ctx_text)
            self.assertIn("cooperative_restart", ctx_text)
            self.assertIn("steam", ctx_text)

    def test_stop_generated_app_bypasses_redundant_root_approval_but_stays_blocked_in_advice(self):
        from types import SimpleNamespace
        from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel

        spec = CapabilitySpec(
            name="desktop.stop_generated_app", title_tr="t", description_tr="d",
            category="desktop", risk=RiskLevel.LOW, read_only=False, input_schema={}, handler=lambda *a: {},
        )
        v_allow = SimpleNamespace(decision="allow", risk=RiskLevel.LOW)
        self.assertTrue(
            should_bypass_redundant_root_approval(
                "desktop.stop_generated_app", {"path": "app.py"},
                mode=Mode.ROOT, verdict=v_allow, spec=spec, allow_low_risk_root=True,
            )
        )
        self.assertFalse(
            should_bypass_redundant_root_approval(
                "desktop.stop_generated_app", {"path": "app.py"},
                mode=Mode.ADVICE, verdict=v_allow, spec=spec, allow_low_risk_root=True,
            )
        )


if __name__ == "__main__":
    unittest.main()
