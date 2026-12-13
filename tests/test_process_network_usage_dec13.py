"""Per-process network usage without the screen (2026-12-13 live network acceptance).

Root cause: Yaver had no headless per-process traffic tool, so it opened KDE System Monitor and read the numbers
off the screen. The owner asked for a headless measurement. `ss -tinp` exposes per-socket TCP byte counters for
the user's own processes without privileges; two samples give real per-process rates.
"""
import unittest

from yaver_linux.agent.process_network import parse_ss_tcp, summarize_process_traffic

SAMPLE_A = """0      0      192.0.2.10:36136  198.51.100.7:443   users:(("brave",pid=132149,fd=38))
\t cubic wscale:7,10 rtt:65.1/15.2 bytes_sent:2772 bytes_acked:2773 bytes_received:17674 segs_out:21
0      0      192.0.2.10:40000  203.0.113.5:443   users:(("steam",pid=93526,fd=12))
\t cubic bytes_sent:100 bytes_acked:100 bytes_received:5000 segs_out:3
0      0      192.0.2.10:40001  198.51.100.20:443
\t cubic bytes_sent:10 bytes_received:20
"""
SAMPLE_B = """0      0      192.0.2.10:36136  198.51.100.7:443   users:(("brave",pid=132149,fd=38))
\t cubic wscale:7,10 bytes_sent:12772 bytes_acked:12773 bytes_received:1017674 segs_out:40
0      0      192.0.2.10:40000  203.0.113.5:443   users:(("steam",pid=93526,fd=12))
\t cubic bytes_sent:100 bytes_acked:100 bytes_received:5000 segs_out:3
0      0      192.0.2.10:40002  203.0.113.9:443   users:(("brave",pid=132149,fd=40))
\t cubic bytes_sent:500 bytes_received:2000
"""


class ProcessNetworkTests(unittest.TestCase):
    def test_parse_attributes_sockets_to_processes(self):
        rows = parse_ss_tcp(SAMPLE_A)
        self.assertEqual(rows[("192.0.2.10:36136", "198.51.100.7:443", 132149)], ("brave", 2772, 17674))
        self.assertEqual(len(rows), 2)  # the socket without an owner process is skipped

    def test_rates_from_two_samples(self):
        out = summarize_process_traffic(parse_ss_tcp(SAMPLE_A), parse_ss_tcp(SAMPLE_B), seconds=2.0)
        top = out["processes"][0]
        self.assertEqual((top["name"], top["pid"]), ("brave", 132149))
        # 1,000,000 + 2,000 bytes received over 2 s; new socket counted from zero.
        self.assertEqual(top["rx_bytes"], 1002000)
        self.assertEqual(top["tx_bytes"], 10500)
        self.assertAlmostEqual(top["rx_bps"], 1002000 * 8 / 2.0)
        self.assertEqual(out["processes"][1]["rx_bytes"], 0)
        self.assertTrue(out["tcp_only"])

    def test_counter_reset_is_not_negative(self):
        b = parse_ss_tcp(SAMPLE_A.replace("bytes_received:17674", "bytes_received:10"))
        out = summarize_process_traffic(parse_ss_tcp(SAMPLE_A), b, seconds=1.0)
        self.assertTrue(all(p["rx_bytes"] >= 0 for p in out["processes"]))


    def test_capability_is_registered_read_only(self):
        from pathlib import Path
        src = (Path(__file__).resolve().parents[1] / "src/yaver_linux/agent/system_ops.py").read_text(encoding="utf-8")
        block = src.split('name="system.process_network_usage"', 1)[1].split("CapabilitySpec(", 1)[0]
        self.assertIn("risk=RiskLevel.READ_ONLY", block)
        self.assertIn("read_only=True", block)


if __name__ == "__main__":
    unittest.main()
