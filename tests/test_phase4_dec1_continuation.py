"""Focused regression & generalization tests for Phase 4 (Dec 1 continuation):
1. Controlled system administration (admin_policy, privileged_admin, SystemAdminService, rollback, helper build).
2. Weather upgrade (MET Norway fallback, Expires/304, SQLite 0.01° cache, negative temp format, calendar week vs 7-day, WeatherCard block).
3. News completeness & default source hiding across providers.
4. Complete application removal (target unused deps, app residuals, personal-data protection, post-removal verification).
5. Quota handling (TRT reset time, model-scoped ACP state, zero raw English in chat) & shared local capability routing (0 AI quota).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import MagicMock

from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.admin_policy import (
    AdminError,
    admin_plan_digest,
    apply_admin_operation,
    validate_dropin_content,
    validate_dropin_target,
    validate_permission_target,
)
from yaver_linux.actions.app_cleanup import (
    discover_app_residuals,
    execute_approved_residual_cleanup,
    verify_post_removal,
)
from yaver_linux.actions.privileged_admin import handle_request as handle_admin_request
from yaver_linux.agent.system_admin import SystemAdminService
from yaver_linux.controller import Controller
from yaver_linux.intents import network_intent, weather_query_options
from yaver_linux.local_router import classify_local_capability
from yaver_linux.network.ready_agenda import (
    _format_english_technical_item,
    _render_entries,
    build_category_entries,
)
from yaver_linux.network.research_cache import ResearchCache, cached_forecast, store_weather_forecast, weather_key
from yaver_linux.network.services import forecast, format_temp_range, met_norway_forecast
from yaver_linux.presentation import message_html
from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider
from yaver_linux.providers.failure import format_turkish_quota_message, parse_quota_reset
from yaver_linux.rich_content import parse_rich_blocks
from yaver_linux.security import Mode
from yaver_linux.time_format import TURKEY_TZ


def _pump(ms: int = 120) -> None:
    deadline = time.monotonic() + ms / 1000.0
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.01)


def _wait_for(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        _pump(20)
    return predicate()


class TestControlledSystemAdministration(unittest.TestCase):
    def test_dropin_validation_blocks_unsafe_paths_and_injection(self):
        # Allowed managed drop-ins
        p, k = validate_dropin_target("sysctl", "vm-swappiness")
        self.assertEqual(p, "/etc/sysctl.d/90-yaver-vm-swappiness.conf")
        self.assertEqual(k, "sysctl")
        p2, _ = validate_dropin_target("udev", "usb-keyboard")
        self.assertEqual(p2, "/etc/udev/rules.d/90-yaver-usb-keyboard.rules")
        p3, _ = validate_dropin_target("systemd", "limits", unit="bluetooth.service")
        self.assertEqual(p3, "/etc/systemd/system/bluetooth.service.d/90-yaver-limits.conf")

        # Forbidden traversal / bad slugs / unsafe content
        with self.assertRaises(AdminError):
            validate_dropin_target("sysctl", "../passwd")
        with self.assertRaises(AdminError):
            validate_dropin_content("udev", 'ACTION=="add", RUN+="/bin/sh -c id"\n')
        with self.assertRaises(AdminError):
            validate_dropin_content("systemd", "[Service]\nExecStart=/bin/sh -c id\n")
        with self.assertRaises(AdminError):
            validate_dropin_content("modprobe", "install usbcore /bin/true\n")
        with self.assertRaises(AdminError):
            validate_dropin_content("sysctl", "kernel.core_pattern = |/tmp/x\n")

    def test_permission_validation_blocks_critical_paths_and_suid(self):
        for bad in ("/", "/boot/limine.conf", "/usr/bin/python", "/etc/sudoers", "/etc/shadow", "/home/user/.ssh/id_ed25519"):
            with self.assertRaises(AdminError):
                validate_permission_target(bad, mode_octal="0644")
        with self.assertRaises(AdminError):
            validate_permission_target("/tmp/safe-test.txt", mode_octal="4755")
        spec = validate_permission_target("/tmp/safe-test.txt", mode_octal="0640")
        self.assertEqual(spec["mode_octal"], "0640")

    def test_isolated_rootfs_dropin_apply_verify_and_rollback(self):
        with TemporaryDirectory(prefix="jarvis-admin-rootfs-") as td:
            root = Path(td)
            (root / "etc" / "udev" / "rules.d").mkdir(parents=True)
            (root / "etc" / "sysctl.d").mkdir(parents=True)
            (root / "proc" / "sys" / "vm").mkdir(parents=True)
            (root / "proc" / "sys" / "vm" / "swappiness").write_text("60\n", encoding="utf-8")

            svc = SystemAdminService(audit_dir=root / "audit", root_prefix=root)

            # 1. Valid udev rule (verified by real /usr/bin/udevadm verify!)
            valid_rule = 'ACTION=="add", SUBSYSTEM=="usb", ATTR{idVendor}=="1a2c", ATTR{power/control}="on"\n'
            prev = svc.apply_dropin("udev", "usb-kbd", valid_rule, preview_only=True)
            self.assertTrue(prev["preview"])
            self.assertIn("90-yaver-usb-kbd.rules", prev["path"])
            self.assertIn("+ACTION==", prev["diff"])

            applied = svc.apply_dropin("udev", "usb-kbd", valid_rule, reload=False)
            self.assertTrue(applied["ok"], applied)
            self.assertTrue(applied["verified"])
            target_file = root / "etc" / "udev" / "rules.d" / "90-yaver-usb-kbd.rules"
            self.assertTrue(target_file.is_file())

            # 2. Rollback removes newly created drop-in cleanly and verifies absence
            rb = svc.rollback(applied["op_id"])
            self.assertTrue(rb["ok"], rb)
            self.assertTrue(rb["verified"])
            self.assertFalse(target_file.exists())

            # 3. Invalid udev rule is auto-reverted by udevadm verify
            if Path("/usr/bin/udevadm").is_file():
                with self.assertRaises(AdminError):
                    svc.apply_dropin("udev", "broken-rule", 'INVALID_KEY=="bad", ==="oops"\n', reload=False)
                self.assertFalse((root / "etc" / "udev" / "rules.d" / "90-yaver-broken-rule.rules").exists())

            # 4. Runtime sysctl + persistent drop-in + rollback restores original value & deletes drop-in
            s_res = svc.set_sysctl("vm.swappiness", "10", persist_slug="swap-tune")
            self.assertTrue(s_res["ok"])
            self.assertEqual((root / "proc" / "sys" / "vm" / "swappiness").read_text().strip(), "10")
            self.assertTrue((root / "etc" / "sysctl.d" / "90-yaver-swap-tune.conf").is_file())
            rb2 = svc.rollback(s_res["op_id"])
            self.assertTrue(rb2["ok"])
            self.assertEqual((root / "proc" / "sys" / "vm" / "swappiness").read_text().strip(), "60")
            self.assertFalse((root / "etc" / "sysctl.d" / "90-yaver-swap-tune.conf").exists())

            # 5. Audit log recorded all operations
            ops = svc.list_operations(limit=10)
            self.assertGreaterEqual(ops["count"], 4)

    def test_privileged_envelope_rejects_tampering_advice_and_expiry(self):
        with TemporaryDirectory(prefix="jarvis-admin-env-") as td:
            root = Path(td)
            plan = {"op": "apply_dropin", "op_id": "cfg-12345678", "mode": "Root", "kind": "sysctl", "name": "test", "content": "vm.swappiness = 20\n"}
            dig = admin_plan_digest(plan)
            # Tampered digest rejected
            with self.assertRaises(AdminError):
                handle_admin_request({"plan": plan, "digest": "0" * 64, "issued": time.time(), "nonce": "a" * 32}, root_prefix=root)
            # Expired TTL rejected
            with self.assertRaises(AdminError):
                handle_admin_request({"plan": plan, "digest": dig, "issued": time.time() - 180, "nonce": "a" * 32}, root_prefix=root)
            # Advice mode rejected
            adv_plan = dict(plan, mode="Sadece Öneri")
            with self.assertRaises(AdminError):
                handle_admin_request({"plan": adv_plan, "digest": admin_plan_digest(adv_plan), "issued": time.time(), "nonce": "a" * 32}, root_prefix=root)

    def test_build_admin_helper_zipapp_check(self):
        with TemporaryDirectory(prefix="jarvis-admin-zip-") as td:
            out = Path(td) / "admin-helper"
            script = Path(__file__).resolve().parents[1] / "tools" / "build_admin_helper.py"
            built = subprocess.run([sys.executable, str(script), "--output", str(out)], capture_output=True, text=True, check=True)
            self.assertTrue(out.is_file())
            chk = subprocess.run([str(out), "--check"], capture_output=True, text=True, check=True)
            self.assertIn("Yaver admin helper protocol 1", chk.stdout)


class TestWeatherUpgrade(unittest.TestCase):
    def test_negative_temperature_formatting_is_unambiguous(self):
        self.assertEqual(format_temp_range(-4.5, -3.2), "-4,5 °C / -3,2 °C")
        self.assertEqual(format_temp_range(-1.3, 2.3), "-1,3 °C / 2,3 °C")
        self.assertEqual(format_temp_range(3, 11), "3–11°C")

    def test_calendar_week_vs_next_seven_days_and_direct_snow_answer(self):
        # Tuesday Dec 1, 2026: calendar week = Tue Dec 1 .. Sun Dec 6 (6 days), next 7 days = Tue Dec 1 .. Mon Dec 7 (7 days)
        tue = datetime(2026, 12, 1, 21, 0, tzinfo=TURKEY_TZ)
        sample_om = {
            "current": {"temperature_2m": -1.2, "apparent_temperature": -4.9, "relative_humidity_2m": 82, "weather_code": 1, "wind_speed_10m": 7.0},
            "daily": {
                "time": [f"2026-12-0{d}" for d in range(1, 8)],
                "temperature_2m_min": [-1.3, -1.8, -1.2, -3.9, -4.5, -4.5, -8.5],
                "temperature_2m_max": [2.3, 2.3, 1.3, 0.2, -3.2, -2.0, 0.0],
                "precipitation_probability_max": [75, 3, 52, 60, 15, 25, 45],
                "snowfall_sum": [2.4, 0.0, 1.1, 3.0, 0.5, 0.8, 1.5],
                "precipitation_sum": [3.0, 0.0, 1.5, 4.0, 0.6, 1.0, 2.0],
                "weather_code": [73, 3, 71, 73, 71, 71, 85],
                "wind_speed_10m_max": [14, 10, 12, 18, 15, 16, 32],
            },
        }
        place = {"name": "Palandöken, Erzurum", "latitude": 39.874, "longitude": 41.278}

        # Intent options distinguish "bu hafta" vs "önümüzdeki 7 gün"
        self.assertTrue(weather_query_options("bu hafta kar yağacak mı")["calendar_week"])
        self.assertFalse(weather_query_options("önümüzdeki 7 gün hava nasıl")["calendar_week"])
        self.assertEqual(network_intent("önümüzdeki 7 günde hava nasıl"), ("weather", "", 7))

        # Calendar week stops on Sunday Dec 6 (6 days, NOT Monday Dec 7)
        cal = forecast(place, days=7, fetch=lambda *a: sample_om, calendar_week=True, question="bu hafta kar yağacak mı", now=tue)
        self.assertEqual(cal["days"], 6)
        self.assertEqual(cal["weather"][-1]["date"], "2026-12-06")
        self.assertTrue(cal["text"].startswith("Evet, Palandöken, Erzurum'da bu hafta"))
        self.assertIn("```jarvis-weather", cal["text"])
        blocks = parse_rich_blocks(cal["text"])
        weather_blocks = [b for b in blocks if b["type"] == "weather"]
        self.assertEqual(len(weather_blocks), 1)
        self.assertEqual(len(weather_blocks[0]["days"]), 6)
        self.assertTrue(weather_blocks[0]["days"][0]["isSnow"])

        # Rolling 7 days includes Monday Dec 7
        rolling = forecast(place, days=7, fetch=lambda *a: sample_om, calendar_week=False, question="önümüzdeki 7 gün hava nasıl", now=tue)
        self.assertEqual(rolling["days"], 7)
        self.assertEqual(rolling["weather"][-1]["date"], "2026-12-07")

    def test_met_norway_fallback_expires_304_and_sqlite_cache(self):
        tue = datetime(2026, 12, 1, 21, 0, tzinfo=TURKEY_TZ)
        met_payload = {
            "properties": {
                "timeseries": [
                    {
                        "time": f"2026-12-0{d}T12:00:00Z",
                        "data": {
                            "instant": {"details": {"air_temperature": -2.0 + d * 0.5, "wind_speed": 3.0, "relative_humidity": 78}},
                            "next_6_hours": {"summary": {"symbol_code": "lightsnow" if d % 2 else "cloudy"}, "details": {"precipitation_amount": 1.2 if d % 2 else 0.0}},
                        },
                    }
                    for d in range(1, 8)
                ]
            }
        }
        calls = []

        def fake_met(host, path, params, extra_headers=None):
            calls.append((host, path, params, dict(extra_headers or {})))
            if extra_headers and extra_headers.get("If-Modified-Since"):
                return 304, None, {"expires": "Wed, 02 Dec 2026 02:00:00 GMT", "last-modified": "Tue, 01 Dec 2026 18:00:00 GMT"}
            return 200, met_payload, {"expires": "Wed, 02 Dec 2026 00:00:00 GMT", "last-modified": "Tue, 01 Dec 2026 18:00:00 GMT"}

        with TemporaryDirectory(prefix="jarvis-weather-cache-") as td:
            cache = ResearchCache(Path(td) / "cache.sqlite3")
            place = {"name": "Palandöken, Erzurum", "latitude": 39.8741, "longitude": 41.2789}
            # 0.01° coord rounding produces identical key for nearby coords
            self.assertEqual(weather_key(place), weather_key({"latitude": 39.8722, "longitude": 41.2811}))

            def failing_om(*args):
                raise TimeoutError("open-meteo down")

            res = forecast(place, days=7, fetch=failing_om, met_fetch=fake_met, allow_fallback=True, cache=cache, question="bu hafta kar var mı", now=tue)
            self.assertEqual(res["provider"], "MET Norway")
            self.assertEqual(len(calls), 1)
            self.assertTrue(store_weather_forecast(cache, place, res))

            # Persistent SQLite cache hits for 7-day & calendar-week queries with 0 network calls
            hit = cached_forecast(cache, place, days=7, calendar_week=True, question="bu hafta kar yağacak mı", now=tue)
            self.assertIsNotNone(hit)
            self.assertTrue(hit["cache_hit"])
            self.assertEqual(hit["provider"], "MET Norway")
            self.assertEqual(hit["days"], 6)

            # Force expires check -> 304 revalidation sends If-Modified-Since
            met_key = f"met:{round(place['latitude'], 2):.2f}:{round(place['longitude'], 2):.2f}"
            stored, _ = cache.get("weather_met", met_key)
            stored["expires_ts"] = time.time() - 10
            cache.put("weather_met", met_key, stored)
            met_norway_forecast(place, days=7, fetch_headers=fake_met, cache=cache, now=tue)
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1][3].get("If-Modified-Since"), "Tue, 01 Dec 2026 18:00:00 GMT")


class TestNewsCompletenessAndHiddenSources(unittest.TestCase):
    def test_english_linux_items_preserved_and_spam_rejected(self):
        now = datetime(2026, 12, 1, 21, 30, tzinfo=TURKEY_TZ)
        rows = [
            {"url": "https://www.phoronix.com/news/KDE-Plasma-6.8.4", "title": "KDE Plasma 6.8.4 Released With Wayland Fixes", "text": "KDE Plasma 6.8.4 brings Wayland crash fixes and polish.", "published": "2026-12-01T10:00:00+03:00", "retrieved": "2026-12-01T21:00:00+03:00", "publisher_id": "phoronix", "publisher_name": "Phoronix"},
            {"url": "https://www.phoronix.com/news/Linux-7.5-QUIC", "title": "Linux 7.5 To Introduce An In-Kernel QUIC Implementation", "text": "The upcoming Linux 7.5 kernel is set to merge in-kernel QUIC support.", "published": "2026-12-01T11:00:00+03:00", "retrieved": "2026-12-01T21:00:00+03:00", "publisher_id": "phoronix", "publisher_name": "Phoronix"},
            {"url": "https://www.phoronix.com/news/Linux-5.10-EOL", "title": "Linux 5.10 LTS & 5.15 LTS Kernels Reach End Of Life", "text": "Long term support for Linux 5.10 and 5.15 LTS kernels has ended.", "published": "2026-12-01T09:00:00+03:00", "retrieved": "2026-12-01T21:00:00+03:00", "publisher_id": "phoronix", "publisher_name": "Phoronix"},
            {"url": "https://linuxiac.com/arch-linux-dec-2026-iso/", "title": "Arch Linux Releases December 2026 ISO Powered by Linux Kernel 7.3.6", "text": "Arch Linux released its December 2026 installation ISO with kernel 7.3.6.", "published": "2026-12-01T17:00:00+03:00", "retrieved": "2026-12-01T21:00:00+03:00", "publisher_id": "linuxiac", "publisher_name": "Linuxiac"},
            {"url": "https://www.phoronix.com/news/Black-Friday-Deal", "title": "Reminder: Black Friday Deal & Ad Network Situation", "text": "Subscribe to Phoronix Premium for Black Friday ad-free viewing.", "published": "2026-12-01T08:00:00+03:00", "retrieved": "2026-12-01T21:00:00+03:00", "publisher_id": "phoronix", "publisher_name": "Phoronix"},
        ]
        entries = build_category_entries("linux", rows, None, now, period="today", max_pool=10)
        self.assertGreaterEqual(len(entries), 4)
        self.assertFalse(any("Black Friday" in e["headline"] for e in entries))

        # Default rendering hides [Kaynak N] while preserving full internal sources
        blocks_default, srcs = _render_entries(entries, include_citations=False)
        self.assertEqual(len(srcs), len(entries))
        joined_default = "\n".join(blocks_default)
        self.assertNotIn("[Kaynak", joined_default)
        self.assertNotIn("https://", joined_default)

        # Explicit request includes [Kaynak N]
        blocks_cited, _ = _render_entries(entries, include_citations=True)
        self.assertIn("[Kaynak 1]", "\n".join(blocks_cited))

    def test_presentation_hides_sources_and_citation_markers_by_default(self):
        md = "KDE Plasma 6.8.4 yayımlandı [Kaynak 1] ([Kaynak](https://kde.org/news/plasma)) [2].\n\n### Kaynaklar\n- https://kde.org/news/plasma"
        srcs = [{"url": "https://kde.org/news/plasma", "title": "KDE"}]
        html_hidden = message_html(md, show_sources=False, source_items=srcs)
        self.assertNotIn("Kaynak 1", html_hidden)
        self.assertNotIn("https://kde.org", html_hidden)
        self.assertNotIn("Kaynaklar", html_hidden)
        self.assertNotIn("[2]", html_hidden)
        html_shown = message_html(md, show_sources=True, source_items=srcs)
        self.assertIn("https://kde.org/news/plasma", html_shown)


class TestCompleteAppRemoval(unittest.TestCase):
    def test_residual_discovery_cleanup_and_personal_data_preservation(self):
        with TemporaryDirectory(prefix="jarvis-app-clean-") as td:
            home = Path(td)
            # App-specific artifacts
            (home / ".config" / "protonvpn").mkdir(parents=True)
            (home / ".config" / "protonvpn" / "settings.json").write_text("{}", encoding="utf-8")
            (home / ".cache" / "protonvpn").mkdir(parents=True)
            (home / ".cache" / "protonvpn" / "cache.bin").write_bytes(b"123456")
            (home / ".local" / "share" / "applications").mkdir(parents=True)
            (home / ".local" / "share" / "applications" / "protonvpn.desktop").write_text(
                "[Desktop Entry]\nName=Proton VPN\nExec=protonvpn-app\n", encoding="utf-8"
            )
            (home / ".config" / "systemd" / "user").mkdir(parents=True)
            (home / ".config" / "systemd" / "user" / "protonvpn.service").write_text("[Service]\nExecStart=/usr/bin/protonvpn-app\n", encoding="utf-8")

            # Protected personal data & unrelated apps (MUST NEVER BE TOUCHED)
            (home / "Documents").mkdir()
            personal_doc = home / "Documents" / "protonvpn-notes.txt"
            personal_doc.write_text("my notes", encoding="utf-8")
            (home / ".config" / "unrelated-app").mkdir(parents=True)
            unrelated = home / ".config" / "unrelated-app" / "cfg.ini"
            unrelated.write_text("keep", encoding="utf-8")
            # Symlink trap inside .cache pointing to Documents (MUST BE IGNORED)
            (home / ".cache" / "proton-vpn").symlink_to(home / "Documents")

            res = discover_app_residuals("proton-vpn-gtk-app", provider="pacman", home=home, runner=lambda *a, **k: MagicMock(returncode=1, stdout=""))
            self.assertEqual(res["total_items"], 4)
            cleaned = execute_approved_residual_cleanup(res, home=home, runner=lambda *a, **k: MagicMock(returncode=0, stdout=""))
            self.assertTrue(cleaned["ok"])
            self.assertEqual(len(cleaned["cleaned"]), 4)
            self.assertFalse((home / ".config" / "protonvpn").exists())
            self.assertFalse((home / ".cache" / "protonvpn").exists())
            self.assertFalse((home / ".local" / "share" / "applications" / "protonvpn.desktop").exists())
            self.assertFalse((home / ".config" / "systemd" / "user" / "protonvpn.service").exists())

            # Protected personal files & unrelated configs 100% preserved!
            self.assertTrue(personal_doc.is_file())
            self.assertTrue(unrelated.is_file())
            self.assertTrue((home / ".cache" / "proton-vpn").is_symlink())


class TestQuotaAndProviderIndependentRouting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def test_trt_quota_reset_parser_and_acp_model_scoped_handling(self):
        base_now = datetime(2026, 12, 1, 21, 40, 0, tzinfo=TURKEY_TZ)
        parsed = parse_quota_reset("⚠ Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 40m53s.", now=base_now)
        self.assertEqual(parsed["reset_trt"], "22:20 TSİ")
        self.assertIn("41 dakika", parsed["remaining_tr"])

        fmt = format_turkish_quota_message(
            provider_label="Google AI Pro",
            model_label="Gemini 4 Hydrogen (Medium)",
            raw_error="⚠ Individual quota reached. Resets in 40m53s.",
            is_model_scoped=True,
            now=base_now,
        )
        self.assertIn("Gemini 4 Hydrogen (Medium)", fmt["message_tr"])
        self.assertIn("22:20 TSİ", fmt["message_tr"])
        self.assertNotIn("Individual quota reached", fmt["message_tr"])
        self.assertIn("Individual quota reached", fmt["technical_detail"])

        # Simulate ACP streaming inline English quota warning
        prov = AntigravityAcpProvider()
        prov.ready = True
        prov.authenticated = True
        prov.tier_name = "Google AI Pro"
        prov._available_models = [
            {"id": "gemini-4-hydrogen-medium", "name": "Gemini 4 Hydrogen (Medium)", "default": False},
            {"id": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)", "default": True},
        ]
        prov.configured_model = "gemini-4-hydrogen-medium"
        prov.requested_model = "gemini-4-hydrogen-medium"
        prov.session_id = "sess-1"
        prov.busy = True

        deltas: list[str] = []
        errors: list[str] = []
        prov.delta.connect(deltas.append)
        prov.error.connect(errors.append)

        prov._dispatch({
            "method": "session/update",
            "params": {
                "sessionId": "sess-1",
                "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "⚠ Individual quota reached. Please upgrade your subscription. Resets in 40m53s."},
                },
            },
        })
        # Raw English warning MUST NOT have been streamed to chat deltas!
        self.assertEqual(deltas, [])

        prov._prompt_completed({"stopReason": "end_turn"})
        self.assertTrue(prov.authenticated)  # Connection stays alive!
        self.assertTrue(prov.ready)
        self.assertEqual(prov.failure_category, "model_quota")
        self.assertEqual(len(errors), 1)
        self.assertIn("Gemini 4 Hydrogen (Medium)", errors[0])
        self.assertNotIn("Individual quota reached", errors[0])
        self.assertIsNotNone(prov.active_model_quota_info("gemini-4-hydrogen-medium"))
        self.assertIsNone(prov.active_model_quota_info("gemini-4-neon-high"))

        # Switching to another usable model clears stale quota state cleanly
        prov.clear_stale_model_quota("gemini-4-neon-high")
        self.assertEqual(prov.failure_category, "")

    def test_shared_local_router_generalization_and_offline_execution(self):
        # Varied natural Turkish cleanup inspection phrasings
        for q in (
            "bilgisayarımda gereksiz dosyalar var mı kontrol et",
            "sistemde artık paket veya önbellek birikmiş mi bak",
            "yetim paketleri ve önbellek boyutunu incele",
            "çöp kutusu ve cache ne kadar yer kaplıyor?",
        ):
            r = classify_local_capability(q)
            self.assertIsNotNone(r, q)
            self.assertEqual(r.capability, "packages.inspect_cleanup", q)

        # Mutating cleanup MUST NOT route to read-only inspection
        self.assertIsNone(classify_local_capability("gereksiz dosyaları sil ve önbelleği temizle"))

        # Varied natural Turkish memory recall phrasings (generalized, not hardcoded)
        for q, expected_term in (
            ("klavye hatasıyla ilgili sana neyi hatırlamanı söylemiştim", "klavye"),
            ("terminal kabuğu hakkında hafızanda ne kayıtlı?", "terminal"),
            ("daha önce python projesiyle ilgili ne not almıştın", "python"),
            ("hafızamda neler kayıtlı göster", None),
        ):
            r = classify_local_capability(q)
            self.assertIsNotNone(r, q)
            self.assertEqual(r.capability, "memory.recall", q)
            if expected_term:
                self.assertTrue(any(expected_term in t for t in r.params["topic_terms"]), (q, r.params))

        # Other deterministic local capabilities
        self.assertEqual(classify_local_capability("SSD sağlığı nasıl kontrol et").capability, "system.storage_health")
        self.assertEqual(classify_local_capability("en çok RAM tüketen uygulamalar hangileri").capability, "system.processes_inspect")
        self.assertEqual(classify_local_capability("şu an hangi güç profili aktif").capability, "admin.inspect_state")

        # End-to-end Controller test with ALL AI providers DISCONNECTED (0 AI quota!)
        with TemporaryDirectory(prefix="jarvis-offline-local-") as td:
            d = Path(td)
            ctrl = Controller(d / "rt", auto_connect=False, memory_directory=d / "mem")
            try:
                self.assertTrue(_wait_for(lambda: ctrl.memory.ready))
                self.assertFalse(ctrl._authenticated)
                self.assertEqual(ctrl.providerHealthState, "disconnected")

                # 1. Save a memory note locally (still 0 AI!)
                self.assertTrue(ctrl.sendMessage("Bunu hatırla: bir dahaki klavye hatasında sudo journalctl -k -n 100 çıktısını iste"))
                self.assertTrue(_wait_for(lambda: not ctrl.busy and not ctrl.memory.busy))

                # 2. Topic-filtered memory recall while ALL AI providers are offline
                self.assertTrue(ctrl.sendMessage("klavye hatasıyla ilgili sana neyi hatırlamanı söylemiştim"))
                self.assertTrue(_wait_for(lambda: not ctrl.busy and not ctrl.memory.busy))
                reply_mem = ctrl._messages[-1]["text"]
                self.assertIn("journalctl -k -n 100", reply_mem)

                # 3. Cleanup inspection while ALL AI providers are offline
                self.assertTrue(ctrl.sendMessage("bilgisayarımda gereksiz dosyalar var mı kontrol et"))
                for _ in range(40):
                    _pump(50)
                    if not ctrl.busy:
                        break
                reply_clean = ctrl._messages[-1]["text"]
                self.assertIn("yaver-card", reply_clean)
                self.assertIn("Pacman paket önbelleği", reply_clean)
            finally:
                ctrl.close()


class TestAccountManagement(unittest.TestCase):
    # The Controller's memory/session workers deliver results through queued cross-thread
    # signals, which need an application object. This class runs first in the module
    # (alphabetical order), so it must not rely on another class having created one.
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def test_safe_google_auth_url_validation(self):
        from yaver_linux.security import safe_google_auth_url

        self.assertTrue(safe_google_auth_url("https://accounts.google.com/o/oauth2/v2/auth?client_id=test"))
        self.assertFalse(safe_google_auth_url("http://accounts.google.com/o/oauth2/v2/auth"))
        self.assertFalse(safe_google_auth_url("https://evil.example.com/accounts.google.com"))
        self.assertFalse(safe_google_auth_url("https://user:pass@accounts.google.com/auth"))

    def test_codex_account_identity_switch_and_state_invalidation_preserve_jarvis_data(self):
        from yaver_linux.controller import Controller
        from yaver_linux.providers.codex import CodexProvider

        with TemporaryDirectory(prefix="jarvis-acct-codex-") as td:
            rt = Path(td) / "rt"
            pers = Path(td) / "pers"
            ctrl = Controller(rt, auto_connect=False, memory_directory=pers)
            try:
                self.assertTrue(_wait_for(lambda: ctrl.memory.ready))
                ctrl.setChatProvider("codex")
                self.assertTrue(ctrl.sendMessage("Bunu hatırla: terminal tercihim Konsole"))
                self.assertTrue(_wait_for(lambda: not ctrl.busy and not ctrl.memory.busy))
                saved_msg_count = len(ctrl._messages)

                prov: CodexProvider = ctrl.codex_provider
                prov.ready = True
                prov._threads["chat"] = "old-thread-1"
                prov._quota_reset_hint = "22.30"
                prov.last_failure = "stale error"
                sent_methods = []
                def fake_req(method, params, cb, timeout=20, optional=False):
                    sent_methods.append((method, params))
                    if method == "account/logout":
                        cb({})
                    elif method == "account/login/start":
                        cb({"type": "chatgpt", "authUrl": "https://auth.openai.com/oauth/authorize?x=1", "loginId": "login-new"})
                    elif method == "model/list":
                        cb({"data": [{"id": "gpt-5.4", "displayName": "GPT-5.4", "isDefault": True}]})
                    elif method == "account/rateLimits/read":
                        cb({"rateLimits": {"primary": {"usedPercent": 12, "windowDurationMins": 300}}})
                prov._request = fake_req

                # 1. Populate initial account identity & plan
                prov._account({"account": {"type": "chatgpt", "email": "first@example.com", "planType": "plus", "workspaceName": "Personal"}})
                self.assertEqual(ctrl.accountIdentity, "first@example.com")
                self.assertEqual(ctrl.accountPlan, "ChatGPT Plus")
                self.assertEqual(ctrl.accountWorkspace, "Personal")
                self.assertEqual(ctrl.providerHealthState, "connected_usable")

                # 2. Explicitly switch account -> must logout, invalidate stale threads/models/quota, start fresh OAuth login
                ctrl.switchCodexAccount()
                self.assertIn(("account/logout", {}), sent_methods)
                self.assertIn(("account/login/start", {"type": "chatgpt"}), sent_methods)
                self.assertEqual(prov._threads, {})
                self.assertEqual(prov._quota_reset_hint, "")
                self.assertEqual(ctrl.accountIdentity, "")
                self.assertTrue(ctrl.loginAvailable)

                # 3. Complete login with second account -> fresh identity/plan loaded, Yaver memory & history preserved!
                prov._account({"account": {"type": "chatgpt", "email": "second@example.com", "planType": "pro", "workspaceName": ""}})
                self.assertEqual(ctrl.accountIdentity, "second@example.com")
                self.assertEqual(ctrl.accountPlan, "ChatGPT Pro")
                self.assertGreaterEqual(len(ctrl._messages), saved_msg_count)
                self.assertTrue(any("Konsole" in str(m.get("text", "")) for m in ctrl.memory.memories))
            finally:
                ctrl.close()

    def test_acp_account_tier_logout_switch_and_honest_limitation(self):
        from yaver_linux.controller import Controller

        with TemporaryDirectory(prefix="jarvis-acct-acp-") as td:
            rt = Path(td) / "rt"
            pers = Path(td) / "pers"
            ctrl = Controller(rt, auto_connect=False, memory_directory=pers)
            try:
                _pump(150)
                ctrl.setChatProvider("antigravity_acp")
                ctrl.sendMessage("Bunu hatırla: tarayıcı tercihim Firefox")
                self.assertTrue(_wait_for(lambda: any("Firefox" in str(m.get("text", "")) for m in ctrl.memory.memories)))
                saved_msg_count = len(ctrl._messages)

                acp = ctrl.acp_provider
                acp._initialized({
                    "agentInfo": {"name": "Antigravity ACP Server", "version": "1.5.21"},
                    "agentCapabilities": {"auth": {"logout": {}}},
                })
                acp._session_created({
                    "sessionId": "sid-1",
                    "models": {"availableModels": [{"modelId": "gemini-4", "name": "Gemini 4"}], "currentModelId": "gemini-4"},
                    "_meta": {"antigravity": {"tier": {"name": "Google AI Pro", "id": "g1-pro-tier"}}},
                }, mcp_fp="fp1", for_prompt=False)
                self.assertEqual(ctrl.accountPlan, "Google AI Pro")
                self.assertEqual(ctrl.accountIdentity, "")
                self.assertTrue(ctrl.accountSupportsLogout)
                self.assertIn("paylaşmaz", ctrl.accountLimitation)

                # Inject stale model quota error, then trigger explicit user-initiated switch_account
                acp._model_quota_limits["gemini-4"] = {"reset_trt": "22:30 TSİ"}
                rpc_calls = []
                login_called = []
                acp._request = lambda method, params, cb, timeout=20, optional=False: (rpc_calls.append(method), cb({}))
                acp.login = lambda: login_called.append(True)
                acp.process.state = lambda: __import__("PySide6.QtCore").QtCore.QProcess.ProcessState.Running
                ctrl.switchAntigravityAcpAccount()

                self.assertIn("logout", rpc_calls)
                self.assertEqual(login_called, [True])
                self.assertEqual(acp._model_quota_limits, {})
                self.assertEqual(acp.session_id, "")
                self.assertGreaterEqual(len(ctrl._messages), saved_msg_count)
                self.assertTrue(any("Firefox" in str(m.get("text", "")) for m in ctrl.memory.memories))
            finally:
                ctrl.close()


if __name__ == "__main__":
    unittest.main()
