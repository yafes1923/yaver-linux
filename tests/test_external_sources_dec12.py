"""Out-of-repo software (2026-12-12): AUR/GitHub discovery, verified user-space install, AI escalation."""
import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from yaver_linux.agent import external_sources as ext
from yaver_linux.agent.app_install import PackageNotInOfficialRepos


def _zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o100755 << 16)
            zf.writestr(info, data)
    return buf.getvalue()


class FakeNet:
    def __init__(self, asset_bytes, digest=None, asset_name="Tool-linux-x64.zip"):
        self.asset = asset_bytes
        self.calls = []
        digest = hashlib.sha256(asset_bytes).hexdigest() if digest is None else digest
        self.release = {
            "tag_name": "v2.1.0", "published_at": "2026-12-10T10:00:00Z", "draft": False, "prerelease": False,
            "html_url": "https://github.com/acme/tool/releases/tag/v2.1.0",
            "assets": [
                {"name": "Tool-win-x64.zip", "size": 10, "digest": "sha256:" + "a" * 64,
                 "browser_download_url": "https://github.com/acme/tool/releases/download/v2.1.0/Tool-win-x64.zip"},
                {"name": "Tool-linux-arm64.zip", "size": 10, "digest": "sha256:" + "b" * 64,
                 "browser_download_url": "https://github.com/acme/tool/releases/download/v2.1.0/Tool-linux-arm64.zip"},
                {"name": asset_name, "size": len(asset_bytes), "digest": ("sha256:" + digest) if digest else "",
                 "browser_download_url": f"https://github.com/acme/tool/releases/download/v2.1.0/{asset_name}"},
                {"name": "evil.zip", "size": 10, "digest": "sha256:" + "c" * 64,
                 "browser_download_url": "https://evil.example/evil.zip"},
            ],
        }
        self.aur = {"results": [
            {"Name": "tool-plugin-x", "Version": "1-1", "Description": "Plugin for Tool", "NumVotes": 30,
             "URL": "https://github.com/acme/tool", "Maintainer": "m", "LastModified": 1765000000},
            {"Name": "tool", "Version": "2.1.0-1", "Description": "The Tool farmer", "NumVotes": 21,
             "URL": "https://github.com/acme/tool", "Maintainer": "m", "LastModified": 1765000000},
            {"Name": "oldtool", "Version": "0.1-1", "Description": "tool fork", "NumVotes": 90, "OutOfDate": 1,
             "URL": "", "Maintainer": None, "LastModified": 1500000000},
        ]}

    def __call__(self, url, limit):
        self.calls.append(url)
        if url.startswith(ext.AUR_RPC):
            return json.dumps(self.aur).encode()
        if url == f"{ext.GITHUB_API}/repos/acme/tool/releases/latest":
            return json.dumps(self.release).encode()
        if url.startswith("https://github.com/acme/tool/releases/download/"):
            return self.asset
        raise AssertionError("unexpected url " + url)


class DiscoveryTests(unittest.TestCase):
    def test_exact_aur_name_ranks_first_and_upstream_release_is_found(self):
        net = FakeNet(_zip_bytes({"tool/Tool": b"#!/bin/sh\n"}))
        res = ext.discover_external_sources("tool", read=net)
        self.assertEqual(res["aur"][0]["name"], "tool")
        self.assertTrue(res["aur"][-1]["out_of_date"] and res["aur"][-1]["orphaned"])
        self.assertEqual(res["release"]["repo"], "acme/tool")
        self.assertEqual(res["release"]["recommended_asset"], "Tool-linux-x64.zip")
        self.assertNotIn("evil.zip", [a["name"] for a in res["release"]["assets"]])
        self.assertIn("otomatik derlenmez", res["summary"])

    def test_asset_score_rejects_other_platforms(self):
        self.assertLess(ext.asset_score("App-win-x64.zip", "x86_64"), 0)
        self.assertLess(ext.asset_score("App-osx-arm64.zip", "x86_64"), 0)
        self.assertLess(ext.asset_score("App-linux-arm64.zip", "x86_64"), 0)
        self.assertLess(ext.asset_score("SHA512SUMS", "x86_64"), 0)
        self.assertGreater(ext.asset_score("App-linux-x64.zip", "x86_64"),
                           ext.asset_score("App-generic.zip", "x86_64"))
        self.assertGreaterEqual(ext.asset_score("App-x86_64.AppImage", "x86_64"), 0)

    def test_github_repo_from_url(self):
        self.assertEqual(ext.github_repo_from_url("https://github.com/JustArchiNET/ArchiSteamFarm"),
                         "JustArchiNET/ArchiSteamFarm")
        self.assertEqual(ext.github_repo_from_url("https://gitlab.com/a/b"), "")
        self.assertEqual(ext.github_repo_from_url("https://github.com/a"), "")


class UserReleaseInstallTests(unittest.TestCase):
    def test_verified_install_extracts_into_user_space_and_does_not_run(self):
        net = FakeNet(_zip_bytes({"tool/Tool": b"#!/bin/sh\necho hi\n", "tool/README": b"x"}))
        with tempfile.TemporaryDirectory() as home:
            res = ext.install_user_release("acme/tool", read=net, home=Path(home))
            dest = Path(res["path"])
            self.assertTrue(str(dest).startswith(str(Path(home) / ".local/opt/yaver-releases/acme-tool")))
            self.assertTrue((dest / "tool/Tool").is_file())
            manifest = json.loads((dest / ".yaver-release.json").read_text())
            self.assertEqual(manifest["tag"], "v2.1.0")
            self.assertTrue(res["executables"][0].endswith("tool/Tool"))
            self.assertIn("çalıştırılmadı", res["summary"])
            again = ext.install_user_release("acme/tool", read=net, home=Path(home))
            self.assertTrue(again["already_installed"])
            self.assertEqual(len(ext.list_user_releases(Path(home))), 1)

    def test_digest_mismatch_installs_nothing(self):
        net = FakeNet(_zip_bytes({"a": b"1"}), digest="d" * 64)
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaisesRegex(ext.ExternalSourceError, "eşleşmedi"):
                ext.install_user_release("acme/tool", read=net, home=Path(home))
            self.assertEqual(list((Path(home) / ".local/opt/yaver-releases/acme-tool").glob("v*")), [])

    def test_missing_publisher_digest_is_refused(self):
        net = FakeNet(_zip_bytes({"a": b"1"}), digest="")
        with tempfile.TemporaryDirectory() as home, self.assertRaisesRegex(ext.ExternalSourceError, "özeti"):
            ext.install_user_release("acme/tool", read=net, home=Path(home))

    def test_path_traversal_archive_is_refused(self):
        net = FakeNet(_zip_bytes({"../../escape": b"x"}))
        with tempfile.TemporaryDirectory() as home:
            with self.assertRaisesRegex(ext.ExternalSourceError, "güvenli olmayan"):
                ext.install_user_release("acme/tool", read=net, home=Path(home))
            self.assertFalse((Path(home) / ".local/opt/escape").exists())

    def test_asset_not_listed_in_release_is_refused(self):
        net = FakeNet(_zip_bytes({"a": b"1"}))
        with tempfile.TemporaryDirectory() as home, self.assertRaisesRegex(ext.ExternalSourceError, "resmî dosyaları"):
            ext.install_user_release("acme/tool", "evil.zip", read=net, home=Path(home))

    def test_fetch_refuses_non_allowlisted_hosts(self):
        with self.assertRaises(ext.ExternalSourceError):
            ext._fetch("https://evil.example/x")
        with self.assertRaises(ext.ExternalSourceError):
            ext._fetch("http://github.com/x")


class EscalationTests(unittest.TestCase):
    def test_not_in_official_repos_escalates_install_to_ai(self):
        from yaver_linux.controller import package_escalation_note
        exc = PackageNotInOfficialRepos("'asf' için resmî CachyOS / Arch depolarında uyumlu paket bulunamadı.")
        note = package_escalation_note(exc, ("package.install", {"package": "asf"}), "asf kur", can_escalate=True)
        self.assertIn("packages_discover_external_sources", note)
        self.assertIn("önceki sohbet", note)
        self.assertEqual(package_escalation_note(exc, ("package.install", {}), "x", can_escalate=False), "")
        self.assertEqual(package_escalation_note(ValueError("x"), ("package.install", {}), "x", can_escalate=True), "")
        self.assertEqual(package_escalation_note(exc, ("package.remove", {}), "x", can_escalate=True), "")

    def test_user_release_install_requires_root_approval(self):
        from yaver_linux.agent.app_install import AppInstallService
        from yaver_linux.agent.registry import CapabilityRegistry
        reg = CapabilityRegistry()
        AppInstallService().register_capabilities(reg)
        spec = reg.get("packages.install_user_release")
        self.assertTrue(spec.requires_approval_in_root)
        self.assertFalse(spec.read_only)
        self.assertTrue(reg.get("packages.discover_external_sources").read_only)


if __name__ == "__main__":
    unittest.main()
