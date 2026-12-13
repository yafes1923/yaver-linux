"""Local device (router) opening and measured network quality (2026-12-12)."""
import json
import unittest
from unittest import mock

from yaver_linux.agent import local_devices as ld
from yaver_linux.security import PolicyError


def runner(gateway="192.168.1.1", neigh=("192.168.1.1", "192.168.1.50")):
    def run(argv):
        if argv[2:] == ["route", "show", "default"]:
            return json.dumps([{"dst": "default", "gateway": gateway, "dev": "eth0"}] if gateway else [])
        if argv[2:] == ["addr", "show"]:
            return json.dumps([{"ifname": "lo", "addr_info": [{"local": "127.0.0.1", "prefixlen": 8}]},
                               {"ifname": "eth0", "addr_info": [{"local": "192.168.1.108", "prefixlen": 24}]}])
        if argv[2:] == ["neigh", "show"]:
            return json.dumps([{"dst": n, "state": ["REACHABLE"]} for n in neigh])
        return ""
    return run


class LocalDeviceTests(unittest.TestCase):
    def test_gateway_and_seen_neighbour_are_allowed(self):
        self.assertEqual(ld.resolve_local_device_url("gateway", run=runner()), "http://192.168.1.1/")
        self.assertEqual(ld.resolve_local_device_url("modem", run=runner()), "http://192.168.1.1/")
        self.assertEqual(ld.resolve_local_device_url("https://192.168.1.50:8443/admin", run=runner()),
                         "https://192.168.1.50:8443/admin")

    def test_refusals_keep_ssrf_boundary(self):
        for target in ("http://127.0.0.1", "http://8.8.8.8", "http://169.254.169.254/latest",
                       "http://192.168.1.77", "http://10.0.0.1", "http://router.local",
                       "http://admin:pw@192.168.1.1", "http://192.168.1.1/?pw=1", "ftp://192.168.1.1",
                       "http://192.168.1.1/../../etc"):
            with self.subTest(target=target), self.assertRaises(PolicyError):
                ld.resolve_local_device_url(target, run=runner())
        with self.assertRaises(PolicyError):
            ld.resolve_local_device_url("gateway", run=runner(gateway=""))

    def test_open_url_still_refuses_private_targets(self):
        from yaver_linux.agent.desktop_control import DesktopControlService
        svc = DesktopControlService.__new__(DesktopControlService)
        with mock.patch("yaver_linux.agent.desktop_control.require_normal_user"), \
                self.assertRaisesRegex(PolicyError, "desktop_open_local_device"):
            svc.open_url("https://192.168.1.1/")


class NetworkQualityParseTests(unittest.TestCase):
    def test_turkish_and_english_ping_output_are_parsed_and_unmeasured_is_honest(self):
        from yaver_linux.agent.system_ops import SystemOpsService
        outputs = {
            "route": '[{"gateway":"192.168.1.1","dev":"enp7s0"}]',
            "192.168.1.1": "10 paket iletildi, 9 alındı, 10% packet loss, time 1807ms\nrtt min/avg/max/mdev = 0.4/0.5/0.6/0.1 ms",
            "1.1.1.1": "10 packets transmitted, 10 received, 0% packet loss, time 1800ms\nrtt min/avg/max/mdev = 22.0/22.7/23.0/0.3 ms",
        }

        def fake(argv, **kw):
            if argv[:2] == ["/usr/bin/ip", "-j"]:
                return {"exit_code": 0, "output": outputs["route"]}
            if argv[0] == "/usr/bin/ping":
                return {"exit_code": 0, "output": outputs[argv[-1]]}
            if argv[0] == "/usr/bin/getent":
                return {"exit_code": 0, "output": "1.1.1.1 STREAM cloudflare.com"}
            return {"exit_code": 28, "output": "curl: (28) timeout"}

        svc = SystemOpsService.__new__(SystemOpsService)
        with mock.patch("yaver_linux.agent.system_ops.run_safe_argv", side_effect=fake):
            r = svc.measure_network_quality(download=True)
        self.assertEqual(r["gateway"]["loss_pct"], 10.0)
        self.assertEqual(r["gateway"]["received"], 9)
        self.assertEqual(r["internet"]["rtt_avg_ms"], 22.7)
        self.assertFalse(r["download"]["measured"])
        self.assertIn("ölçülmedi", r["summary"])


class OpenThenReadIsAgentTaskTests(unittest.TestCase):
    def test_open_then_read_is_not_a_current_screen_request(self):
        from yaver_linux.actions.screen_language import vision_intent
        for text in ("modemin yönetim sayfasını aç ve ana ekranda görünen bağlantı durumunu oku",
                     "modem arayüzüne gir ve ekranda yazanı oku", "tarayıcıyı açıp ekranda ne yazdığını oku"):
            self.assertIsNone(vision_intent(text), text)
        for text in ("ekranda ne görüyorsun", "ekrandaki hatayı incele", "şu an ekranda ne açık"):
            self.assertTrue(vision_intent(text), text)


if __name__ == "__main__":
    unittest.main()
