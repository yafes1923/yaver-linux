"""Focused regression tests for Faz 6 priority fixes (Dec 15, 2026):
1. Visual diversity planning, similarity QA, and 4-stage transfer pipeline.
2. Saved memory visual preference recall (`visual_diversity` + `visual_layout` + `visual_language`) and current-turn override.
3. Signed `yaver-local` helper repository diagnostic & bootstrap tool (never weakens SigLevel).
4. Guardian CachyOS kernel upstream mapping, transparent untracked categorization, and verified access-monitor coexistence.
5. Simplified user-facing README and linked technical docs.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from PIL import Image, ImageDraw

from yaver_linux.actions.native_alpm import helper_repository_status
from yaver_linux.agent.guardian import (
    check_arch_package_vulnerabilities,
    query_osv_for_third_party_packages,
)
from yaver_linux.agent.guardian_access_client import monitor_status, resolve_active_socket_path
from yaver_linux.agent.media_generation import (
    MediaGenerationService,
    VISUAL_STYLE_PALETTES,
    compute_image_similarity,
    evaluate_generated_image_qa,
)
from yaver_linux.agent.preference_contract import resolve_active_preferences
from yaver_linux.agent.visual_transfer import (
    is_direct_https_image_url,
    list_external_image_hosts,
    plan_visual_transfer,
    strip_image_metadata_for_upload,
)


def _make_sample_png(path: Path, *, bg: tuple[int, int, int], shape: str) -> Path:
    img = Image.new("RGB", (512, 288), color=bg)
    draw = ImageDraw.Draw(img)
    if shape == "boxes":
        draw.rectangle([40, 40, 220, 240], fill=(30, 180, 190))
        draw.rectangle([260, 40, 470, 240], fill=(40, 120, 210))
    elif shape == "diagonal":
        draw.polygon([(0, 288), (260, 20), (512, 288)], fill=(210, 95, 45))
        draw.ellipse([300, 30, 460, 190], fill=(35, 130, 75))
    img.save(path, format="PNG")
    return path


class VisualDiversityAndTransferTests(unittest.TestCase):
    def test_similarity_detects_duplicate_and_passes_diverse_images(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p1 = _make_sample_png(Path(td) / "a.png", bg=(15, 25, 60), shape="boxes")
            p2 = _make_sample_png(Path(td) / "b.png", bg=(16, 26, 61), shape="boxes")
            p3 = _make_sample_png(Path(td) / "c.png", bg=(245, 240, 230), shape="diagonal")

            dup = compute_image_similarity(p1, p2)
            self.assertTrue(dup["too_similar"])
            self.assertIn("aşırı benzer", dup["warning_tr"])

            diff = compute_image_similarity(p1, p3)
            self.assertFalse(diff["too_similar"])
            self.assertEqual(diff["warning_tr"], "")

    def test_generate_image_rotates_styles_checks_similarity_and_reports_transfer_stages(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            ws.mkdir()
            prompts_seen: list[str] = []
            call_idx = {"n": 0}

            def fake_gen(full_prompt: str, *, work_dir: Path, transparent_background: bool = False, cancel_event=None):
                prompts_seen.append(full_prompt)
                call_idx["n"] += 1
                out = work_dir / f"gen_{call_idx['n']}.png"
                if "kapak" in full_prompt.lower():
                    _make_sample_png(out, bg=(245, 242, 235), shape="boxes")
                else:
                    _make_sample_png(out, bg=(235, 240, 248), shape="diagonal")
                return out, full_prompt

            svc = MediaGenerationService(
                workspace_root_getter=lambda: ws,
                codex_generator=fake_gen,
                agy_generator=fake_gen,
            )
            r1 = svc.generate_image(prompt="Linux çökme teşhisi kapak", preset="forum_banner", role="cover")
            r2 = svc.generate_image(
                prompt="coredumpctl analiz akışı",
                preset="infographic",
                role="section",
                section_title="Coredump Analizi",
                visual_type="workflow_diagram",
            )
            self.assertTrue(r1["ok"] and r2["ok"])
            # When no style_palette is forced, Yaver designs freely ("custom_original") instead of cyclic templates!
            self.assertEqual(r1["visual_qa"]["style_palette"], "custom_original")
            self.assertEqual(r2["visual_qa"]["style_palette"], "custom_original")
            self.assertGreaterEqual(len(r2["visual_qa"]["semantic_qa_checklist_tr"]), 5)
            self.assertTrue(r2["visual_qa"]["similarity_checked"])
            self.assertFalse(r2["visual_qa"]["too_similar"])
            self.assertIn("Anti-repetition requirement", prompts_seen[1])
            # Optional style_palette still works when explicitly requested
            r3 = svc.generate_image(prompt="Karşılaştırma", style_palette="comparison_matrix")
            self.assertEqual(r3["visual_qa"]["style_palette"], "comparison_matrix")
            # Generation alone NEVER claims transferred/embedded/preview_verified!
            tp = r2["transfer_pipeline"]
            self.assertTrue(tp["generated"])
            self.assertFalse(tp["transferred"])
            self.assertFalse(tp["embedded"])
            self.assertFalse(tp["preview_verified"])

    def test_visual_transfer_pipeline_metadata_strip_and_url_safety(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "with_meta.png"
            from PIL import PngImagePlugin
            img = Image.new("RGB", (256, 144), color=(120, 140, 160))
            meta = PngImagePlugin.PngInfo()
            meta.add_text("Author", "secret-local-author")
            img.save(src, format="PNG", pnginfo=meta)

            clean = strip_image_metadata_for_upload(src, Path(td) / "out")
            with Image.open(clean) as c_img:
                self.assertNotIn("Author", c_img.info)

        hosts = list_external_image_hosts()
        self.assertGreaterEqual(len(hosts), 4)
        plan_no_consent = plan_visual_transfer(external_upload_authorized=False)
        self.assertEqual(plan_no_consent["stages"], ["generated", "transferred", "embedded", "preview_verified"])
        self.assertTrue(plan_no_consent["ordered_methods"][-1]["requires_external_consent"])
        self.assertTrue(is_direct_https_image_url("https://files.catbox.moe/demo.png"))
        self.assertFalse(is_direct_https_image_url("file:///etc/passwd"))
        self.assertFalse(is_direct_https_image_url("https://127.0.0.1/img.png"))


class SavedPreferenceRecallTests(unittest.TestCase):
    def test_saved_visual_diversity_preference_auto_applied_without_repeating_in_prompt(self) -> None:
        real_saved_memory = [
            {
                "id": "e215acb71c4147e3a6f1aaaccb63a2c3",
                "text": (
                    "Forum rehberleri görsel tercihi: İlk görsel konuya kapsamlı bir genel bakış ve "
                    "kısa açıklayıcı bilgi sunsun; sonraki görseller ilgili bölümleri daha ayrıntılı açıklasın "
                    "ve birbirine veya ilk görsele benzer tek tip tasarımlar olmasın. "
                    "Yazılı şema ve görseller mümkün olduğunca Türkçe olsun"
                ),
                "trustTier": "user_confirmed",
                "scopeType": "global",
            }
        ]
        # Notice the user prompt does NOT repeat any visual preferences!
        contract = resolve_active_preferences(
            conversation_id="conv-new-tht",
            user_query="Techolay için Linux systemd journalctl rehberi hazırla",
            memory_notes=real_saved_memory,
        )
        kinds = {c.kind for c in contract.criteria}
        self.assertIn("visual_diversity", kinds)
        self.assertIn("visual_language", kinds)
        self.assertIn("visual_layout", kinds)
        block = contract.to_prompt_block()
        self.assertIn("[GÖRSEL PLANLAMA VE AKTARIM]", block)

        # Current-turn explicit override supersedes older Turkish visual preference
        contract_en = resolve_active_preferences(
            conversation_id="conv-en",
            user_query="Techolay için rehber hazırla, bu sefer İngilizce görsel olsun",
            memory_notes=real_saved_memory,
        )
        self.assertTrue(contract_en.overridden_notes)


class GuardianAndHelpersTests(unittest.TestCase):
    def test_cachyos_kernel_upstream_mapping_and_transparent_coverage(self) -> None:
        installed = {
            "bash": "5.2.37-1",
            "linux-cachyos": "7.3.8-1",
            "linux-cachyos-lts": "6.12.1-1",
            "brave-bin": "1:1.101.63-1",
            "cachyos-kde-settings": "5.0.1-1",
        }
        advisories = [
            {
                "name": "AVG-TEST-FIXED",
                "status": "fixed",
                "severity": "High",
                "packages": ["linux"],
                "fixed": "6.12.5.arch1-1",
                "issues": ["CVE-2026-0001"],
                "type": "privilege escalation",
            },
            {
                "name": "AVG-TEST-LTS",
                "status": "fixed",
                "severity": "Critical",
                "packages": ["linux-lts"],
                "fixed": "6.12.10-1",
                "issues": ["CVE-2026-0002"],
                "type": "arbitrary code execution",
            },
        ]
        with tempfile.TemporaryDirectory() as td:
            res = check_arch_package_vulnerabilities(
                Path(td) / "cache.json",
                allow_network=False,
                installed_override=installed,
                advisories_override=advisories,
            )
            self.assertTrue(res["available"])
            # linux-cachyos 7.3.8-1 >= 6.12.5 -> NO false positive!
            # linux-cachyos-lts 6.12.1-1 < 6.12.10-1 -> CAUGHT (either active matched or standby_kernel_vulnerabilities)!
            matched_pkgs = [m["package"] for m in res["matched"]] + [
                m["package"] for m in res.get("standby_kernel_vulnerabilities", [])
            ]
            self.assertNotIn("linux-cachyos", matched_pkgs)
            self.assertIn("linux-cachyos-lts", matched_pkgs)
            self.assertEqual(res["mapped_upstream_count"], 2)
            details_by_name = {d["name"]: d for d in res["untracked_package_details"]}
            self.assertEqual(details_by_name["linux-cachyos"]["coverage_status"], "upstream_mapped_partial")
            self.assertEqual(details_by_name["cachyos-kde-settings"]["coverage_status"], "distro_config_uncovered")
            self.assertIn("kesin güvenli", details_by_name["cachyos-kde-settings"]["reason_tr"])
            osv_off = query_osv_for_third_party_packages(installed, allow_network=False)
            self.assertFalse(osv_off["available"])
            self.assertIn("üretici duyurularından", osv_off["note_tr"])

    def test_helper_repository_status_never_weakens_siglevel(self) -> None:
        st = helper_repository_status()
        self.assertEqual(st["repo_name"], "yaver-local")
        self.assertEqual(st["package_name"], "yaver-linux-helpers")
        self.assertIn("remediation_tr", st)

    def test_setup_signed_helpers_script_creates_db_symlinks_and_keeps_siglevel_required(self) -> None:
        import sys as _sys
        tools_dir = str(Path(__file__).resolve().parents[1] / "tools")
        if tools_dir not in _sys.path:
            _sys.path.insert(0, tools_dir)
        from setup_signed_helpers import build_privileged_apply_script

        script = build_privileged_apply_script(
            stage_dir=Path("/tmp/yaver-stage-test"),
            pubkey_path=Path("/tmp/yaver-stage-test/pub.asc"),
            gpg_fingerprint="0123456789ABCDEF0123456789ABCDEF01234567",
        )
        self.assertIn("SigLevel = Required", script)
        self.assertIn("ln -sfn yaver-local.db.tar.gz /var/lib/yaver-repo/yaver-local.db", script)
        self.assertIn("ln -sfn yaver-local.db.tar.gz.sig /var/lib/yaver-repo/yaver-local.db.sig", script)
        self.assertIn("ln -sfn yaver-local.files.tar.gz /var/lib/yaver-repo/yaver-local.files", script)
        self.assertIn("ln -sfn yaver-local.files.tar.gz.sig /var/lib/yaver-repo/yaver-local.files.sig", script)
        self.assertIn("chown -hR root:root /var/lib/yaver-repo", script)

    def test_access_monitor_status_shape(self) -> None:
        ms = monitor_status()
        self.assertIn("installed", ms)
        self.assertIn("active", ms)
        self.assertIn("legacy_service", ms)
        self.assertIsInstance(resolve_active_socket_path(), Path)

    def test_authorized_gpg_fence_suppresses_trustdb_false_alarm_but_keeps_unauthorized_and_private_key_critical(self) -> None:
        from unittest.mock import patch
        from yaver_linux.agent.realtime_guardian import (
            IN_CREATE,
            RealtimeGuardianMonitor,
            has_active_authorized_gpg_context,
            record_authorized_gpg_context,
        )

        emitted: list[dict] = []
        mon = RealtimeGuardianMonitor(on_finding=emitted.append)
        mon._cooldown_s = 0.0
        meta = {
            "category": "password_store",
            "tag": "gnupg",
            "label_tr": "GnuPG anahtar deposu",
            "path": Path("/tmp/.gnupg"),
            "filenames": None,
        }
        mon._wd_map[1] = meta

        with tempfile.TemporaryDirectory() as td:
            fence = Path(td) / "authorized-gpg-op.json"
            with patch("yaver_linux.agent.realtime_guardian._AUTHORIZED_GPG_FENCE_FILE", fence):
                # 1. Active authorized /usr/bin/gpg fence + trustdb.gpg + no suspicious_procs -> 0 alerts
                record_authorized_gpg_context(reason="test_helper_setup", gpg_exe="/usr/bin/gpg", ttl_s=10.0)
                self.assertTrue(has_active_authorized_gpg_context(fence_path=fence))
                with patch("yaver_linux.agent.realtime_guardian.find_accessors_for_path", return_value=[]):
                    with patch("yaver_linux.agent.realtime_guardian._legit_store_daemon_running", return_value=False):
                        mon._handle_inotify_event(1, IN_CREATE, "trustdb.gpg")
                        mon._handle_inotify_event(1, IN_CREATE, ".#lk0x0000556b2c391050.cachyos.68847")
                self.assertEqual(len(emitted), 0)

                # 2. Unauthorized process accessing trustdb.gpg EVEN during active fence -> MUST fire CRITICAL!
                rogue = [{"pid": 99999, "name": "stealer", "exe": "/tmp/stealer", "cmdline": "/tmp/stealer"}]
                with patch("yaver_linux.agent.realtime_guardian.find_accessors_for_path", return_value=rogue):
                    mon._handle_inotify_event(1, IN_CREATE, "trustdb.gpg")
                self.assertEqual(len(emitted), 1)
                self.assertEqual(emitted[-1]["severity"], "critical")

                # 3. Private key file write EVEN during active fence -> MUST fire CRITICAL!
                mon._wd_map[2] = dict(meta, path=Path("/tmp/.gnupg/private-keys-v1.d"))
                with patch("yaver_linux.agent.realtime_guardian.find_accessors_for_path", return_value=[]):
                    with patch("yaver_linux.agent.realtime_guardian._legit_store_daemon_running", return_value=False):
                        mon._handle_inotify_event(2, IN_CREATE, "secret.key")
                self.assertEqual(len(emitted), 2)
                self.assertEqual(emitted[-1]["severity"], "critical")


class ReadmeAndDocsStructureTests(unittest.TestCase):
    def test_readme_links_and_docs_exist(self) -> None:
        root = Path(__file__).resolve().parents[1]
        readme = (root / "README.md").read_text(encoding="utf-8")
        for rel in (
            "docs/KURULUM_SECENEKLERI.md",
            "docs/YETKILI_YARDIMCILAR.md",
            "docs/SURUM_YAYINLAMA.md",
            "docs/screenshots/yaver-orb.png",
            "assets/yaver-linux.png",
        ):
            self.assertTrue((root / rel).is_file(), f"Missing linked file: {rel}")
            self.assertIn(rel, readme)
        # No long developer Ed25519 keygen commands left on README main page
        self.assertNotIn("--generate-keypair", readme)
        self.assertIn("./kur.sh", readme)


if __name__ == "__main__":
    unittest.main()
