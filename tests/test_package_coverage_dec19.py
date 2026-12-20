"""Packages outside the Arch tracker: a source must prove itself, and doubt is never shown as safe."""
import tempfile
import unittest
import urllib.error
from pathlib import Path

from yaver_linux.agent import package_coverage as pc

SHA = "a" * 40


def not_found(url):
    raise urllib.error.HTTPError(url, 404, "yok", {}, None)


class FakeNet:
    def __init__(self, osv=(), advisories=(), relation=None, kernel=None, date="2026-06-01"):
        self.osv, self.advisories, self.relation, self.kernel, self.date = osv, advisories, relation or {}, kernel or {}, date
        self.calls = []

    def __call__(self, url, body=None, **_):
        self.calls.append(url)
        if url.endswith("releases.json"):
            return {"releases": [{"moniker": "stable", "version": "7.3.10", "iseol": False},
                                 {"moniker": "longterm", "version": "6.18.69", "iseol": False}]}
        if url.endswith("querybatch"):
            out = []
            for q in body["queries"]:
                pages = self.kernel.get(q["version"], [[]])
                n = int(q.get("page_token") or 0)
                out.append({"vulns": [{"id": i} for i in pages[n]],
                            **({"next_page_token": str(n + 1)} if n + 1 < len(pages) else {})})
            return {"results": out}
        if url.endswith("/v1/query"):
            return {"vulns": list(self.osv)}
        if "security-advisories" in url:
            return list(self.advisories)
        if "/compare/" in url:
            return {"status": self.relation[url.split("/compare/")[1].split("...")[0]]}
        if "/commits/" in url:
            return {"sha": SHA, "commit": {"committer": {"date": self.date + "T00:00:00Z"}}}
        return not_found(url)


def osv(ident, **event):
    return {"id": ident, "affected": [{"ranges": [{"type": "GIT", "repo": "https://github.com/a/b",
                                                   "events": [{"introduced": "0"}, event]}]}]}


class Repositories(unittest.TestCase):
    def status(self, net, version="1.2.0-1"):
        return pc.check_repo("a/b", version, net)

    def test_fix_commit_decides(self):
        record = osv("CVE-1", fixed="b" * 40)
        for relation, expected in (("ahead", "audited"), ("identical", "audited"), ("behind", "affected"), ("diverged", "unverified")):
            self.assertEqual(self.status(FakeNet([record], relation={"b" * 40: relation}))["status"], expected, relation)

    def test_last_affected_and_open_ended(self):
        record = osv("CVE-1", last_affected="b" * 40)
        for relation, expected in (("ahead", "audited"), ("identical", "affected"), ("behind", "affected")):
            self.assertEqual(self.status(FakeNet([record], relation={"b" * 40: relation}))["status"], expected, relation)
        self.assertEqual(self.status(FakeNet([osv("CVE-2")]))["status"], "unverified")

    def test_no_record_is_not_called_safe(self):
        row = self.status(FakeNet())
        self.assertEqual(row["status"], "advisories_only")
        self.assertIn(row["status"], pc.GAP_STATUSES)

    def test_advisory_range_and_date(self):
        def adv(**v):
            return {"ghsa_id": "GHSA-1", "cve_id": None, "vulnerabilities": [v]}
        rng = adv(vulnerable_version_range="<= 4.19.4", patched_versions=None)
        self.assertEqual(self.status(FakeNet(advisories=[rng]), "4.19.5-1")["status"], "audited")
        self.assertEqual(self.status(FakeNet(advisories=[rng]), "4.19.4-1")["status"], "affected")
        dated = adv(vulnerable_version_range="unknown", patched_versions="2026-05-28")
        self.assertEqual(self.status(FakeNet(advisories=[dated]), "r12.abcdef1-1")["status"], "audited")
        self.assertEqual(self.status(FakeNet(advisories=[dated], date="2026-05-28"), "r12.abcdef1-1")["status"], "unverified")

    def test_version_ranges(self):
        for version, expr, expected in (("1:1.10-2", "< 1.9", False), ("1.9.0", "< 1.9", False), ("1.4", ">= 1.0, < 1.5", True),
                                        ("2.0", ">= 1.0, < 1.5", False), ("1.0rc1", "< 2", None), ("1.0", "kısmen", None), ("1.0", "", None)):
            self.assertIs(pc.in_version_range(version, expr), expected, (version, expr))


class Kernels(unittest.TestCase):
    KERNEL = {"6.1.1": [["CVE-0"]], "6.18.68": [[], ["CVE-1", "CVE-2"], ["CVE-3"]], "6.18.69": [["CVE-3"]]}

    def test_all_pages_are_read_and_fixable_split(self):
        rows = pc.check_kernels({"linux-cachyos": "7.3.9-2", "linux-cachyos-lts": "6.18.68-1", "linux-cachyos-rc": "7.4.rc7-1"},
                                FakeNet(kernel=self.KERNEL))
        self.assertEqual((rows["linux-cachyos"]["status"], rows["linux-cachyos"]["open"]), ("audited", []))
        lts = rows["linux-cachyos-lts"]
        self.assertEqual((lts["status"], lts["open"], lts["fixable"], lts["fixed_version"]),
                         ("affected", ["CVE-3", "CVE-2", "CVE-1"], ["CVE-2", "CVE-1"], "6.18.69"))
        self.assertEqual(rows["linux-cachyos-rc"]["status"], "unverified")

    def test_silent_source_is_refused(self):
        with self.assertRaises(ValueError):
            pc.check_kernels({"linux-cachyos": "7.3.9-2"}, FakeNet(kernel={}))


class Storage(unittest.TestCase):
    INST = {"linux-cachyos": "7.3.9-2", "linux-cachyos-headers": "7.3.9-2", "tema": "1-1", "arac": "1.0-1", "yabanci": "3-1"}
    FACTS = {"tema": {"repo": "a/t", "signed": True, "has_code": False}, "arac": {"repo": "a/b", "signed": True, "has_code": True},
             "yabanci": {"repo": "", "signed": False, "has_code": False}}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / pc.FILE_NAME

    def refresh(self, net, now=1000.0, **kw):
        return pc.refresh(self.path, kw.pop("installed", self.INST), fetch=net, facts=self.FACTS.__getitem__, now=now, **kw)

    def test_rows_and_schedule(self):
        data = self.refresh(FakeNet(kernel={"6.1.1": [["CVE-0"]]}))
        self.assertEqual({n: r["status"] for n, r in data["packages"].items()},
                         {"linux-cachyos": "audited", "linux-cachyos-headers": "covered_by", "tema": "data_only",
                          "arac": "advisories_only", "yabanci": "unverified"})
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(pc.is_due(self.path, self.INST, now=1000 + 5 * 3600))
        self.assertTrue(pc.is_due(self.path, self.INST, now=1000 + 25 * 3600))
        self.assertTrue(pc.is_due(self.path, {**self.INST, "tema": "2-1"}, now=1000 + 2 * 3600))

    def test_version_change_or_age_drops_the_old_verdict(self):
        self.refresh(FakeNet(kernel={"6.1.1": [["CVE-0"]]}))
        rows = pc.current_rows(self.path, {**self.INST, "linux-cachyos": "7.3.11-1"}, now=2000)
        self.assertEqual(rows["linux-cachyos"]["status"], "unverified")
        self.assertEqual(pc.current_rows(self.path, self.INST, now=1000 + 8 * 86400)["linux-cachyos"]["status"], "unverified")

    def test_outage_keeps_a_recent_verdict_then_retries(self):
        self.refresh(FakeNet(kernel={"6.1.1": [["CVE-0"]]}))

        def down(url, body=None, **_):
            raise OSError("ağ yok")
        data = self.refresh(down, now=1000 + 26 * 3600)
        self.assertEqual(data["packages"]["linux-cachyos"]["status"], "audited")
        self.assertEqual(data["packages"]["linux-cachyos"]["checked_at"], 1000.0)
        self.assertIn("linux-cachyos", data["failed"])
        self.assertTrue(pc.is_due(self.path, self.INST, now=1000 + 28 * 3600))
        fresh = self.refresh(down, installed={"linux-cachyos": "7.3.12-1"}, now=1000 + 30 * 3600)
        self.assertEqual(fresh["packages"]["linux-cachyos"]["status"], "unverified")

    def test_retry_asks_only_what_failed(self):
        inst = {"linux-cachyos-lts": "6.18.69-1", "linux-cachyos-lts-headers": "6.18.69-1", "arac": "1.0-1"}

        def half(url, body=None, **_):
            if "api.github.com" in url:
                raise urllib.error.HTTPError(url, 403, "sınır", {}, None)
            return FakeNet(kernel={"6.1.1": [["CVE-0"]]})(url, body)
        first = self.refresh(half, installed=inst)
        self.assertEqual((first["failed"], first["packages"]["linux-cachyos-lts-headers"]["status"]), (["arac"], "covered_by"))
        self.assertIn("sınır", first["packages"]["arac"]["reason_tr"])
        net = FakeNet()
        second = self.refresh(net, installed=inst, now=1000 + 2 * 3600)
        self.assertFalse([u for u in net.calls if "querybatch" in u or "kernel.org" in u])
        self.assertEqual((second["failed"], second["packages"]["arac"]["status"]), ([], "advisories_only"))
        self.assertEqual(second["packages"]["linux-cachyos-lts"]["status"], "audited")

    def test_only_listed_https_hosts(self):
        for url in ("http://api.osv.dev/v1/query", "https://evil.example/x", "https://u:p@api.github.com/x"):
            with self.assertRaises(ValueError):
                pc.fetch_json(url)


if __name__ == "__main__":
    unittest.main()
