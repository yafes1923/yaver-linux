"""Regression tests for offline intent scope separation and verified user-space software lifecycle."""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import tarfile
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent import external_sources as ext
from yaver_linux.agent.app_install import AppInstallService
from yaver_linux.agent.registry import CapabilityRegistry
from yaver_linux.agent.task_context import active_task_constraints, extract_user_constraints
from yaver_linux.intents import explicit_web_access, no_web_search


def _tar_zst_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:zst") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class OfflineIntentScopeTests(unittest.TestCase):
    def test_true_offline_instructions_still_block_web_search(self):
        cases = [
            "internete çıkmadan benimki kaç",
            "internetsiz yap ramim nasıl",
            "internete cikmadan bak",
            "cevrimdisi anlat",
            "çevrimdışı olarak yanıtla",
            "İnternete çıkma. İlk grupta en az 100 puan.",
            "İnterneti kullanmadan kontrol et",
            "İnterneti kullanma",
            "webde arama yapma, bildiğinle açıkla",
            "sadece yerel kaynaklarla kontrol et",
            "çevrimdışı modda çalış",
            "internetsiz: ramim kaç?",
        ]
        for q in cases:
            self.assertTrue(no_web_search(q), f"Expected offline ban for: {q!r}")

    def test_offline_property_of_target_software_does_not_block_research(self):
        cases = [
            "Daha önce kurulu olmayan küçük bir çevrimdışı metin aracını araştır ve güvenilir resmî kaynaktan seç.",
            "Araştırma ve kurulum sırasında interneti kullanabilirsin. Yalnızca kurduğun araç sonrasında çevrimdışı çalışabilsin.",
            "Tamamen internetsiz çalışabilen açık kaynak bir sözlük uygulaması öner ve kur.",
            "Çevrimdışı çalışan bir not defteri araştır ve resmî kaynağını göster.",
            "İnternetsiz oynanan Linux oyunları nelerdir?",
            "Çevrimdışı çeviri uygulaması kur.",
            "Yalnızca yerel çalışan bir müzik çalar araştır.",
        ]
        for q in cases:
            self.assertFalse(no_web_search(q), f"False positive web ban for: {q!r}")
            self.assertNotIn("network:local_only", extract_user_constraints(q), q)

    def test_explicit_web_access_ignores_negated_usage_and_clears_inherited_ban(self):
        self.assertFalse(explicit_web_access("İnterneti kullanma"))
        self.assertFalse(explicit_web_access("İnterneti kullanmadan kontrol et"))
        self.assertTrue(explicit_web_access("Araştırma ve kurulum sırasında interneti kullanabilirsin."))
        self.assertTrue(explicit_web_access("Devam et, çözümü internetten araştır"))
        inherited = active_task_constraints(
            ["İnternete çıkmadan bu günlükleri incele"],
            "Devam et. Araştırma ve kurulum sırasında interneti kullanabilirsin; kurduğun araç sonrasında çevrimdışı çalışabilsin.",
        )
        self.assertNotIn("network:local_only", inherited)

    def test_read_only_constraint_uses_word_boundaries_and_is_scoped(self):
        self.assertIn("read_only_no_system_mutation", extract_user_constraints("Sistemi değiştirme, paket kurma."))
        self.assertIn("read_only_no_system_mutation", extract_user_constraints("Güncelleme başlatma, sadece incele."))
        self.assertIn("read_only_no_system_mutation", extract_user_constraints("Dosyaları silme."))
        # Must NOT false-positive on Turkish infinitives or user-space scoped install requests
        self.assertNotIn("read_only_no_system_mutation", extract_user_constraints("Bir uygulama kurmak istiyorum."))
        self.assertNotIn("read_only_no_system_mutation", extract_user_constraints("Gereksiz dosyaları silmek istiyorum."))
        self.assertNotIn(
            "read_only_no_system_mutation",
            extract_user_constraints(
                "Sisteme ve pacman'e dokunmadan yalnızca kullanıcı alanına SHA-256 doğrulamasıyla kur, çalıştır ve kaldır."
            ),
        )
        # Must NOT leak into a brand new non-continuation turn in the same conversation
        from yaver_linux.agent.task_context import TaskContextStore
        with tempfile.TemporaryDirectory() as td:
            store = TaskContextStore(Path(td) / "ctx.db")
            store.begin_run("conv1", run_id="r1", request="Sistemi değiştirme, sadece incele.", mode="Root")
            text, _ = store.build_prompt_context("conv1", current_request="Yeni bir araç kurmak istiyorum.")
            payload = json.loads(text.splitlines()[1])
            self.assertNotIn("read_only_no_system_mutation", payload.get("constraints", []))


class ExternalSourcesEnhancedTests(unittest.TestCase):
    def test_sibling_checksum_file_and_tar_zst_install_and_sandboxed_run(self):
        script = b"#!/bin/sh\necho \"MERHABA:$1\"\n"
        archive = _tar_zst_bytes({"demo/demo-cli": script})
        digest = hashlib.sha256(archive).hexdigest()
        asset_name = "demo-linux-x86_64.tar.zst"
        sums_text = f"{digest}  {asset_name}\n".encode("utf-8")

        release_json = {
            "tag_name": "v1.2.3",
            "published_at": "2026-12-10T00:00:00Z",
            "draft": False,
            "prerelease": False,
            "html_url": "https://github.com/acme/demo/releases/tag/v1.2.3",
            "assets": [
                {
                    "name": asset_name,
                    "size": len(archive),
                    "digest": "",
                    "browser_download_url": f"https://github.com/acme/demo/releases/download/v1.2.3/{asset_name}",
                },
                {
                    "name": "SHA256SUMS",
                    "size": len(sums_text),
                    "digest": "",
                    "browser_download_url": "https://github.com/acme/demo/releases/download/v1.2.3/SHA256SUMS",
                },
            ],
        }

        def fake_read(url: str, limit: int) -> bytes:
            if url.endswith("/releases/latest"):
                return json.dumps(release_json).encode("utf-8")
            if url.endswith("/SHA256SUMS"):
                return sums_text
            if url.endswith(f"/{asset_name}"):
                return archive
            raise AssertionError(f"Unexpected URL: {url}")

        rel = ext.github_latest_release("acme/demo", read=fake_read)
        self.assertEqual(rel["recommended_asset"], asset_name)
        row = next(a for a in rel["assets"] if a["name"] == asset_name)
        self.assertEqual(row["sha256"], digest)
        self.assertEqual(row.get("sha256_source"), "SHA256SUMS")

        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as ws:
            inst = ext.install_user_release("acme/demo", read=fake_read, home=Path(home))
            self.assertTrue(inst["ok"])
            self.assertTrue(inst["verified"])
            if shutil.which("bwrap"):
                run_res = ext.run_user_release("acme/demo", ["deneme"], workspace_root=Path(ws), home=Path(home))
                self.assertTrue(run_res["ok"], run_res)
                self.assertEqual(run_res["exit_code"], 0)
                self.assertIn("MERHABA:deneme", run_res["stdout"])
                self.assertEqual(run_res["sandbox"], "bubblewrap-offline")
            rem = ext.remove_user_release(
                "acme/demo",
                home=Path(home),
                trash=lambda p: shutil.rmtree(p) if p.is_dir() else p.unlink(),
            )
            self.assertTrue(rem["ok"])
            self.assertIsNone(ext.find_user_release("demo", home=Path(home)))

    def test_run_user_release_capability_policy(self):
        reg = CapabilityRegistry()
        AppInstallService().register_capabilities(reg)
        spec = reg.get("packages.run_user_release")
        self.assertIsNotNone(spec)
        self.assertTrue(spec.requires_approval_in_root)
        self.assertFalse(spec.read_only)

    def test_case_insensitive_repo_matching_and_foreign_arch_filtering(self):
        self.assertLess(ext.asset_score("tool-1.0-x86_64.pkg.tar.zst", arch="x86_64"), 0)
        self.assertLess(ext.asset_score("tool-1.0-linux_mips64.tar.gz", arch="x86_64"), 0)
        self.assertLess(ext.asset_score("tool-1.0-linux_riscv64.tar.gz", arch="x86_64"), 0)
        self.assertLess(ext.asset_score("tool-1.0-armv6.tar.gz", arch="x86_64"), 0)
        self.assertLess(ext.asset_score("tool-1.0-x86_64-w64.zip", arch="x86_64"), 0)
        self.assertGreater(ext.asset_score("tool_1.0_linux_x86_64.tar.gz", arch="x86_64"), 50)

        release_json = {
            "tag_name": "v2.0.0",
            "published_at": "2026-12-10T00:00:00Z",
            "draft": False,
            "prerelease": False,
            "html_url": "https://github.com/acme/mytool/releases/tag/v2.0.0",
            "assets": [
                {
                    "name": "mytool-2.0.0-1-x86_64.pkg.tar.zst",
                    "size": 1000,
                    "digest": "sha256:" + "a" * 64,
                    "browser_download_url": "https://github.com/acme/mytool/releases/download/v2.0.0/mytool-2.0.0-1-x86_64.pkg.tar.zst",
                },
                {
                    "name": "mytool_2.0.0_linux_x86_64.tar.gz",
                    "size": 2000,
                    "digest": "sha256:" + "b" * 64,
                    "browser_download_url": "https://github.com/acme/mytool/releases/download/v2.0.0/mytool_2.0.0_linux_x86_64.tar.gz",
                },
            ],
        }
        rel = ext.github_latest_release(
            "Acme/MyTool",
            read=lambda url, limit: json.dumps(release_json).encode("utf-8"),
        )
        self.assertEqual(rel["repo"], "acme/mytool")
        self.assertEqual(rel["recommended_asset"], "mytool_2.0.0_linux_x86_64.tar.gz")


if __name__ == "__main__":
    unittest.main()
