"""Faz 6 (14 Aralık 2026) — Otonom Karar Alma, Genel Görsel Aktarımı,
Video İçerik Denetimi, Dinamik Model Keşfi ve Medya Güvenilirliği Testleri."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from yaver_linux.agent.continuation import CompletionLedger, _policy_limited
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.agent.media_generation import (
    MediaGenerationService,
    _is_strict_agy_image_generator_call,
    _select_agy_permission_option,
    probe_subscription_media_capabilities,
)
from yaver_linux.agent.video_studio import VideoStudioService
from yaver_linux.providers.model_discovery import (
    ModelDiscoveryService,
    ProviderDiscoveryState,
    select_best_compatible_model,
)
from yaver_linux.security import PolicyError


@dataclass
class _Rec:
    capability: str
    ok: bool = True
    verified: bool | None = True
    denied: bool = False
    summary_tr: str = ""
    data: dict = field(default_factory=dict)
    arguments_digest: str = ""
    targets: tuple = ()


class TestPhase6AutonomyMediaDiscovery(unittest.TestCase):
    # 1. Continuation: recoverable PolicyError vs true policy_boundary + placeholders + static video
    def test_recoverable_workspace_policy_error_does_not_abort_as_policy_boundary(self):
        rec = _Rec(
            capability="desktop.paste_image",
            ok=False,
            verified=False,
            summary_tr="PolicyError: Görsel yapıştırmak için etkin çalışma alanı gerekiyor.",
        )
        self.assertFalse(_policy_limited(rec))
        hard = _Rec(
            capability="desktop.click",
            ok=False,
            verified=False,
            summary_tr="PolicyError: Güvenlik anayasası engelledi.",
            data={"denial_source": "yaver_policy", "policy_limited": True},
        )
        self.assertTrue(_policy_limited(hard))

        ledger = CompletionLedger(user_prompt="THT ve Techolay taslaklarını görsellerle hazırla")
        dec = ledger.evaluate(
            "Techolay eklendi ama THT'de KAPAK_GORSELI_BURAYA yer tutucusu kaldı.",
            [rec],
            unresolved_items=[{"capability": "desktop.paste_image"}],
        )
        self.assertTrue(dec.should_continue)
        self.assertEqual(dec.reason, "incomplete_without_blocker")
        self.assertTrue(any("KAPAK_GORSELI_BURAYA" in i for i in dec.detected_issues))

    def test_static_video_verify_triggers_continuation_and_no_infinite_loop(self):
        ledger = CompletionLedger(user_prompt="Yaver tanıtım videosu çek")
        vrec = _Rec(
            capability="video.verify_output",
            ok=True,
            verified=False,
            data={"static_screen_detected": True, "scene_changes": 0},
        )
        d1 = ledger.evaluate("Video üretildi.", [vrec])
        self.assertTrue(d1.should_continue)
        self.assertTrue(any("hareketsiz ekran" in i for i in d1.detected_issues))
        # Quota critically low stops cleanly (no infinite loop)
        d_low_q = ledger.evaluate("Video üretildi.", [vrec, vrec], remaining_quota_pct=3.0)
        self.assertFalse(d_low_q.should_continue)

    # 2. General image transfer: paste_image works without explicit workspace_root and supports JPEG/WEBP
    def test_portal_paste_image_resolves_default_workspace_and_converts_webp_and_blocks_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "workspace"
            gen = ws / "uretilen-gorseller"
            gen.mkdir(parents=True)
            img_webp = gen / "kapak.webp"
            Image.new("RGB", (640, 360), (20, 120, 180)).save(img_webp, format="WEBP")

            captured = {}

            class _FakePortal:
                active = True
                pending = False
                _shared_session = True

                def paste_png(self, payload, **kw):
                    captured["bytes"] = payload
                    return {"ok": True, "verified": True}

            backend = DesktopBackendAdapter(enable_mcp=False, portal_input=_FakePortal())
            backend._default_workspace_getter = lambda: str(ws)
            backend._guard_input_target = lambda **kw: ""
            backend._ensure_target_focused = lambda *a, **kw: {"window_id": 42, "app_id": "brave", "title": "THT"}
            backend.focused_target = lambda *a, **kw: {"window_id": 42, "app_id": "brave", "title": "THT"}
            backend.record_observed_window_title({"window_id": 42, "app_id": "brave", "title": "THT"})

            res = backend.portal_paste_image(
                path=str(img_webp),
                app_id="brave",
                window_id=42,
                workspace_root="",  # empty active workspace!
                file_service=None,
            )
            self.assertTrue(res.get("ok"))
            self.assertEqual(res.get("source_format"), "webp")
            self.assertEqual(res.get("transferred_format"), "png")
            self.assertTrue(captured.get("bytes", b"").startswith(b"\x89PNG"))

            # Security boundary: sensitive path must still be blocked
            with self.assertRaises(PolicyError):
                backend.portal_paste_image(
                    path="/etc/passwd",
                    app_id="brave",
                    window_id=42,
                    workspace_root="",
                    file_service=None,
                )

    # 3. Safe Yaver showcase navigation + preserved self-window physical input refusal
    def test_yaver_showcase_navigation_allows_readonly_pages_and_blocks_settings(self):
        visited = []
        backend = DesktopBackendAdapter(enable_mcp=False)
        backend._yaver_showcase_navigator = lambda page, mask: (visited.append((page, mask)) or {"ok": True})

        ok_res = backend.navigate_yaver_showcase(page="security", privacy_mask=True)
        self.assertTrue(ok_res.get("ok"))
        self.assertTrue(ok_res.get("verified"))
        self.assertEqual(visited, [("security", True)])

        bad_res = backend.navigate_yaver_showcase(page="settings", privacy_mask=False)
        self.assertFalse(bad_res.get("ok"))
        self.assertTrue(bad_res.get("blocked_by_policy"))

        # Physical input to Yaver's own window is STILL refused, with helpful alternative_tool
        # A game that happens to be running on the test machine is refused earlier, with its own reason.
        with patch("yaver_linux.agent.portal_input.detect_active_fullscreen_game", return_value=""):
            refusal = backend._dispatch_portal_input(lambda p: None, app_id="yaver-linux")
        self.assertFalse(refusal.get("ok"))
        self.assertEqual(refusal.get("alternative_tool"), "desktop.navigate_yaver_showcase")

    # 4. Video verify_output detects static 10s video vs real multi-scene 10s video
    def test_video_verify_output_detects_static_vs_dynamic_scenes(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            static_mp4 = ws / "static.mp4"
            dynamic_mp4 = ws / "dynamic.mp4"
            # Generate 9s solid static MP4
            subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x1e293b:s=640x360:d=9:r=10",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(static_mp4),
                ],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            # Generate 9s multi-scene MP4 (3 distinct colored scenes)
            subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", "color=c=0x1d4ed8:s=640x360:d=3:r=10",
                    "-f", "lavfi", "-i", "color=c=0x0ea5e9:s=640x360:d=3:r=10",
                    "-f", "lavfi", "-i", "color=c=0x10b981:s=640x360:d=3:r=10",
                    "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
                    "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(dynamic_mp4),
                ],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            svc = VideoStudioService(workspace_root_fn=lambda: ws)
            r_static = svc.verify_output(video_path="static.mp4", ctx={"workspace_root": str(ws)})
            self.assertTrue(r_static["static_screen_detected"])
            self.assertFalse(r_static["verified"])

            r_dyn = svc.verify_output(video_path="dynamic.mp4", ctx={"workspace_root": str(ws)})
            self.assertFalse(r_dyn["static_screen_detected"])
            self.assertTrue(r_dyn["verified"])
            self.assertGreaterEqual(r_dyn["scene_changes"], 2)

    # 5. Dynamic model & capability discovery
    def test_dynamic_model_selection_and_cached_discovery(self):
        models = [
            {"id": "gpt-5.4", "name": "GPT-5.4", "default": False},
            {"id": "gpt-6.1-terra", "name": "GPT-6.1 Terra", "default": True},
            {"id": "gpt-6.2-alpha-nightly", "name": "GPT-6.2 Nightly", "default": False},
            {"id": "text-embedding-3-large", "name": "Embedding", "default": False},
        ]
        # Auto selects latest compatible stable
        best = select_best_compatible_model(models)
        self.assertEqual(best["model_id"], "gpt-6.1-terra")
        self.assertEqual(best["source"], "dynamic_discovery")

        # Explicit user preference is preserved
        pref = select_best_compatible_model(models, user_preferred="gpt-5.4")
        self.assertEqual(pref["model_id"], "gpt-5.4")
        self.assertEqual(pref["source"], "user_preference")

        with tempfile.TemporaryDirectory() as td:
            cache_p = Path(td) / "model-discovery-cache.json"
            audits = []
            svc = ModelDiscoveryService(
                cache_p,
                audit_callback=lambda k, d: audits.append((k, d)),
                codex_prober=lambda: ProviderDiscoveryState(
                    provider="codex", verified=True, probed_at=9999999999.0,
                    models=models, recommended_model="gpt-6.1-terra", reported_model_id="gpt-6.1-terra",
                    image_generation=True, image_editing=True, video_generation=False,
                ),
            )
            st = svc.refresh_provider("codex", force=True)
            self.assertTrue(st.verified)
            self.assertTrue(st.image_generation)
            self.assertFalse(st.video_generation)
            self.assertEqual(stat.S_IMODE(cache_p.stat().st_mode), 0o600)
            self.assertTrue(any(k == "model_kesfi" and "gpt-6.1-terra" in d for k, d in audits))

    # 6. Media generation reliability (all 5 fixes)
    def test_media_generation_reliability_fixes(self):
        # (1) Binary existence alone is NOT capability proof
        with tempfile.TemporaryDirectory() as td:
            fake_bin = Path(td) / "codex"
            fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
            rep_unverified = probe_subscription_media_capabilities(
                codex_binary=str(fake_bin), agy_binary="", probe_live=False,
            )
            self.assertFalse(rep_unverified.codex_image_generation)
            self.assertFalse(rep_unverified.codex_verified)

            # (2) Dynamic video capability from protocol discovery (not hardcoded False)
            disc = ModelDiscoveryService(Path(td) / "cache.json")
            disc._states["codex"] = ProviderDiscoveryState(
                provider="codex", verified=True, probed_at=9999999999.0,
                image_generation=True, video_generation=True, gif_generation=True,
            )
            rep_proto = probe_subscription_media_capabilities(discovery_service=disc, probe_live=False)
            self.assertTrue(rep_proto.codex_image_generation)
            self.assertTrue(rep_proto.direct_generative_video)
            self.assertTrue(rep_proto.gif_generation)

            # (3) Preview verification failure NEVER returns verified=True
            tiny_bad = Path(td) / "tiny.png"
            Image.new("RGB", (32, 32), (255, 0, 0)).save(tiny_bad, format="PNG")
            svc = MediaGenerationService(
                workspace_root_getter=lambda: Path(td),
                codex_generator=lambda *a, **kw: (tiny_bad, "tiny"),
                agy_generator=lambda *a, **kw: (tiny_bad, "tiny"),
            )
            out = svc.generate_image(prompt="Test infografik")
            self.assertFalse(out["ok"])
            self.assertFalse(out["verified"])

        # (5) Strict AGY permission check: reject broad 'image' title & never default to last option
        self.assertFalse(_is_strict_agy_image_generator_call({
            "name": "run_command", "title": "Delete image.png with rm", "rawInput": {"CommandLine": "rm image.png"}
        }))
        self.assertFalse(_is_strict_agy_image_generator_call({
            "name": "invoke_subagent", "rawInput": {"TypeName": "self", "Prompt": "hack"}
        }))
        self.assertTrue(_is_strict_agy_image_generator_call({
            "name": "invoke_subagent", "rawInput": {"TypeName": "image-generator", "Prompt": "cover"}
        }))
        opts_only_allow = [{"kind": "allow_once", "optionId": "allow_1"}]
        self.assertIsNone(_select_agy_permission_option(opts_only_allow, allow=False))
        opts_both = [{"kind": "allow_once", "optionId": "a1"}, {"kind": "reject_once", "optionId": "r1"}]
        self.assertEqual(_select_agy_permission_option(opts_both, allow=False), "r1")
        self.assertEqual(_select_agy_permission_option(opts_both, allow=True), "a1")

    # 7. Holistic multi-section visual coverage across forum, PDF, and presentation (no fixed image count)
    def test_holistic_visual_coverage_contract_and_ledger_across_domains(self):
        from yaver_linux.agent.preference_contract import resolve_active_preferences

        for domain_query in (
            "Linux'ta oyun teknolojileri hakkında kapsamlı rehber hazırla; kapak görseli ve ilgili bölümler arasına açıklayıcı görseller, teknik şemalar yerleştir.",
            "CachyOS performans analizi için kapsamlı PDF raporu hazırla; ilgili bölümlere teknik şemalar ve açıklayıcı görseller ekle.",
            "KDE Wayland mimarisi hakkında sunum slaytları hazırla; bölümler arasına açıklayıcı görseller ve şemalar yerleştir.",
        ):
            contract = resolve_active_preferences(conversation_id="c-vis", user_query=domain_query)
            kinds = {c.kind for c in contract.criteria}
            self.assertIn("visual_coverage", kinds, f"Missing visual_coverage for: {domain_query}")
            self.assertIn("bölüm", contract.to_prompt_block().lower())

        # Ledger detects when a multi-section draft only produced cover + 1 diagram
        contract = resolve_active_preferences(
            conversation_id="c-vis-2",
            user_query="Kapsamlı rehber hazırla; kapak görseli ve ilgili bölümler arasına açıklayıcı görseller, teknik şemalar yerleştir.",
        )
        ledger = CompletionLedger(user_prompt=contract.goal_summary)
        ledger.attach_contract_criteria([{"criterion_id": c.criterion_id, "kind": c.kind, "description_tr": c.description_tr} for c in contract.criteria])
        minimal_recs = [
            _Rec("media.generate_image", ok=True, verified=True),
            _Rec("media.generate_image", ok=True, verified=True),
            _Rec("files.write_text", ok=True, verified=True),
        ]
        dec_short = ledger.evaluate("Rehber hazırlandı.", minimal_recs)
        self.assertTrue(dec_short.should_continue)
        self.assertIn("query:visual_coverage", ledger.open)

        # Once agent adds section-appropriate visuals (generated + trusted source search), criterion closes
        enriched_recs = minimal_recs + [
            _Rec("web.search_images", ok=True, verified=True),
            _Rec("media.generate_image", ok=True, verified=True),
        ]
        dec_ok = ledger.evaluate("Bölümler için şema ve kaynak görselleri yerleştirildi.", enriched_recs)
        self.assertFalse(dec_ok.should_continue)
        self.assertEqual(dec_ok.reason, "complete")
        self.assertIn("query:visual_coverage", ledger.met)


if __name__ == "__main__":
    unittest.main()
