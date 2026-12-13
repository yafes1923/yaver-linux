"""'Bilgisayarımda şüpheli çalışan bi uygulama veya ağ bağlantısı var mı bak.' answered with an internet
connectivity check (local network rule matched 'ağ bağlantısı … var mı'). Security questions get a real,
read-only investigation that separates suspicious findings, legitimate activity and unknowns."""
from __future__ import annotations

import unittest

from yaver_linux.agent.security_investigation import classify_findings, format_report_tr
from yaver_linux.local_system import classify_local_query


class SecurityRoutingTests(unittest.TestCase):
    def test_security_questions_are_not_connectivity_checks(self):
        for q in ("Bilgisayarımda şüpheli çalışan bi uygulama veya ağ bağlantısı var mı bak.",
                  "pc de virüs var mı kontrol et", "bilgisayarımı biri izliyor mu, garip bağlantı var mı",
                  "zararlı yazılım çalışıyor mu bak", "açık portlarım güvenli mi"):
            self.assertEqual(classify_local_query(q), ("system.local", {"aspect": "security"}), q)

    def test_connectivity_questions_stay_connectivity(self):
        self.assertEqual(classify_local_query("internet bağlantım var mı"), ("system.local", {"aspect": "network"}))


def _proc(pid, name, exe, owner="pkg", user="u", deleted=False):
    return {"pid": pid, "name": name, "exe": exe, "package": owner if owner != "pkg" else "firefox",
            "user": user, "exe_deleted": deleted}


class ClassifyFindingsTests(unittest.TestCase):
    def _data(self, procs, conns=(), listening=(), autostart=()):
        return {"processes": list(procs), "connections": list(conns), "listening": list(listening),
                "autostart": list(autostart), "visibility": {"root": False, "hidden_processes": 3}}

    def test_tmp_and_deleted_executables_are_suspicious(self):
        data = self._data([
            _proc(10, "kworkerd", "/tmp/.x/kworkerd", owner=None),
            _proc(11, "updater", "/home/u/.cache/upd/updater", owner=None, deleted=True),
            _proc(12, "firefox", "/usr/lib/firefox/firefox"),
        ])
        out = classify_findings(data)
        sus = {f["pid"] for f in out["suspicious"]}
        self.assertEqual(sus, {10, 11})
        self.assertIn(12, {f["pid"] for f in out["legitimate"]})

    def test_real_user_installed_cli_tools_are_not_suspicious(self):
        # Real desktop, 2026-12-05: claude and codex run from per-user installs under hidden dirs.
        data = self._data([
            _proc(8252, "claude", "/home/u/.local/share/claude/versions/2.1.337", owner=None),
            _proc(64444, "codex", "/home/u/.codex/packages/app-server-daemon/releases/0.174.0/bin/codex", owner=None)],
            conns=[{"pid": 8252, "raddr": "160.79.104.10", "rport": 443, "status": "ESTABLISHED"}] * 3)
        out = classify_findings(data)
        self.assertFalse(out["suspicious"])
        self.assertEqual({f["pid"] for f in out["unknown"] if f["kind"] == "process"}, {8252, 64444})

    def test_masquerading_or_cache_binaries_are_suspicious(self):
        data = self._data([_proc(30, "kworker/0:1", "/home/u/.local/share/.k/kworker", owner=None),
                           _proc(31, "upd", "/home/u/.cache/x/upd", owner=None)])
        self.assertEqual({f["pid"] for f in classify_findings(data)["suspicious"]}, {30, 31})

    def test_duplicate_connections_are_reported_once(self):
        data = self._data([_proc(10, "kworkerd", "/tmp/.x/kworkerd", owner=None)],
                          conns=[{"pid": 10, "raddr": "203.0.113.5", "rport": 4444, "status": "ESTABLISHED"}] * 4)
        self.assertEqual(len([f for f in classify_findings(data)["suspicious"] if f["kind"] == "connection"]), 1)

    def test_unpackaged_user_apps_are_unknown_not_suspicious(self):
        data = self._data([_proc(20, "steam", "/home/u/.local/share/Steam/ubuntu12_32/steam", owner=None),
                           _proc(21, "MyApp", "/opt/myapp/MyApp", owner=None)])
        out = classify_findings(data)
        self.assertFalse(out["suspicious"])
        self.assertEqual({f["pid"] for f in out["unknown"]}, {20, 21})

    def test_connection_from_suspicious_process_and_odd_port_are_reported(self):
        data = self._data(
            [_proc(10, "kworkerd", "/tmp/.x/kworkerd", owner=None), _proc(12, "firefox", "/usr/lib/firefox/firefox")],
            conns=[{"pid": 10, "raddr": "203.0.113.5", "rport": 4444, "status": "ESTABLISHED"},
                   {"pid": 12, "raddr": "198.51.100.7", "rport": 443, "status": "ESTABLISHED"}])
        out = classify_findings(data)
        kinds = [f["kind"] for f in out["suspicious"]]
        self.assertIn("connection", kinds)
        self.assertTrue(any(f.get("rport") == 4444 for f in out["suspicious"] if f["kind"] == "connection"))
        self.assertFalse(any(f.get("rport") == 443 for f in out["suspicious"] if f["kind"] == "connection"))

    def test_autostart_from_hidden_or_tmp_path_is_suspicious(self):
        data = self._data([], autostart=[{"path": "/home/u/.config/autostart/x.desktop", "exec": "/tmp/.x/run"},
                                         {"path": "/home/u/.config/autostart/discord.desktop", "exec": "/usr/bin/discord"}])
        out = classify_findings(data)
        self.assertEqual(len([f for f in out["suspicious"] if f["kind"] == "autostart"]), 1)

    def test_report_never_claims_complete_safety(self):
        data = self._data([_proc(12, "firefox", "/usr/lib/firefox/firefox")])
        text = format_report_tr(classify_findings(data), data)
        self.assertNotRegex(text.casefold(), r"tamamen güvenli|kesinlikle güvenli|hiçbir tehdit yok")
        self.assertIn("görünmeyen", text)
        self.assertIn("Şüpheli bulgu yok", text)


if __name__ == "__main__":
    unittest.main()
