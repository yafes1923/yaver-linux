"""Tam Yetki V3 — Merkezi Yetki Mimarisi, Görev Kapsamı, Süreklilik ve Güvenlik Testleri."""
from __future__ import annotations

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from yaver_linux.agent.authorization import (
    AuthorizationEngine,
    AuthorizationRequest,
    is_continuation_instruction,
)
from yaver_linux.agent.contracts import RiskLevel, TrustBoundary
from yaver_linux.security import Mode


class RootV3AuthorizationArchitectureTests(unittest.TestCase):
    def _spec(self, name: str, *, read_only: bool = False, risk: RiskLevel = RiskLevel.MEDIUM, title: str = "İşlem"):
        return SimpleNamespace(name=name, read_only=read_only, risk=risk, title_tr=title, requires_approval_in_root=not read_only)

    def test_steam_scope_persists_across_continuation_provider_switch_and_restart_while_blocking_out_of_scope(self) -> None:
        now = [1_700_000_000.0]
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "authorization.sqlite3"
            engine = AuthorizationEngine(db_path=db, clock=lambda: now[0], default_ttl_seconds=1800.0)
            steam_prompt = (
                "Steam'de Türkiye topluluk grubunun üye listesine gir. Steam seviyesi 50'nin üzerinde olan 5 kişi bul. "
                "Bu 5 kişiye arkadaşlık isteği göndermeni onaylıyorum; her isteği tek tek gönder, mükerrer gönderme."
            )
            scope = engine.begin_task_scope(
                conversation_id="conv-steam",
                user_query=steam_prompt,
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
                provider="codex",
            )
            self.assertIsNotNone(scope)
            assert scope is not None
            self.assertIn("social_friend_request", scope.allowed_domains)
            self.assertEqual(scope.prohibitions, ())

            click_spec = self._spec("desktop.click", risk=RiskLevel.MEDIUM, title="Tıkla")
            # 1. Step on Codex -> direct Root allow, zero approval card
            d1 = engine.authorize(
                AuthorizationRequest(
                    capability="desktop.click",
                    params={"target": {"label": "Arkadaş Ekle"}, "purpose": "Arkadaş Ekle düğmesine tıkla"},
                    mode=Mode.ROOT,
                    spec=click_spec,
                    conversation_id="conv-steam",
                    provider="codex",
                    user_query=steam_prompt,
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d1.outcome, "allow_direct_root")
            self.assertEqual(d1.rule_id, "root_v3_scoped_social")
            self.assertEqual(d1.scope_id, scope.scope_id)

            # 2. Continuation turn ("devam et") on Gemini ACP -> inherits valid scope, ZERO approval card!
            self.assertTrue(is_continuation_instruction("devam et"))
            cont_scope = engine.begin_task_scope(
                conversation_id="conv-steam",
                user_query="devam et",
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
                provider="antigravity_acp",
            )
            self.assertEqual(cont_scope.scope_id, scope.scope_id)
            d2 = engine.authorize(
                AuthorizationRequest(
                    capability="desktop.click",
                    params={"name": "Add as Friend"},
                    mode=Mode.ROOT,
                    spec=click_spec,
                    conversation_id="conv-steam",
                    provider="antigravity_acp",
                    user_query="devam et",
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d2.outcome, "allow_direct_root")
            self.assertEqual(d2.scope_id, scope.scope_id)

            # 3. Simulate app restart with brand-new AuthorizationEngine reading same SQLite DB -> OpenAI API
            engine_restarted = AuthorizationEngine(db_path=db, clock=lambda: now[0] + 60.0)
            d3 = engine_restarted.authorize(
                AuthorizationRequest(
                    capability="desktop.click",
                    params={"name": "Arkadaş Ekle"},
                    mode=Mode.ROOT,
                    spec=click_spec,
                    conversation_id="conv-steam",
                    provider="openai_api",
                    user_query="kaldığın yerden devam et",
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d3.outcome, "allow_direct_root")
            self.assertEqual(d3.scope_id, scope.scope_id)

            # 4. Out-of-scope sensitive actions during the same Steam task MUST still require approval / deny
            d_delete_acct = engine_restarted.authorize(
                AuthorizationRequest(
                    capability="desktop.click",
                    params={"name": "Hesabı Sil"},
                    mode=Mode.ROOT,
                    spec=click_spec,
                    conversation_id="conv-steam",
                    provider="openai_api",
                    user_query="devam et",
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d_delete_acct.outcome, "require_approval")

            d_trash = engine_restarted.authorize(
                AuthorizationRequest(
                    capability="files.trash",
                    params={"path": "/tmp/user_important.txt"},
                    mode=Mode.ROOT,
                    spec=self._spec("files.trash", risk=RiskLevel.MEDIUM, title="Çöpe taşı"),
                    conversation_id="conv-steam",
                    provider="codex",
                    user_query="devam et",
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d_trash.outcome, "require_approval")

            # 5. Audit records exist for all 3 providers with both technical & plain Turkish explanations
            audit = engine_restarted.store.recent_audit(limit=10)
            providers_logged = {row["provider"] for row in audit}
            self.assertTrue({"codex", "antigravity_acp", "openai_api"}.issubset(providers_logged))
            for row in audit:
                self.assertTrue(row["rule_id"])
                self.assertTrue(row["technical_reason"])
                self.assertTrue(row["user_reason_tr"])

    def test_expired_and_revoked_grants_are_never_reused_after_mode_downgrade_or_ttl(self) -> None:
        now = [1_700_000_000.0]
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "authorization.sqlite3"
            engine = AuthorizationEngine(db_path=db, clock=lambda: now[0], default_ttl_seconds=600.0)
            prompt = "Arkadaşlık isteği göndermeni onaylıyorum."
            engine.begin_task_scope(conversation_id="c-exp", user_query=prompt, mode=Mode.ROOT, provider="codex")
            click_spec = self._spec("desktop.click", risk=RiskLevel.MEDIUM)

            # Advance clock past TTL (601s) -> expired scope MUST NOT authorize continuation!
            now[0] += 601.0
            d_exp = engine.authorize(
                AuthorizationRequest(
                    capability="desktop.click",
                    params={"name": "Arkadaş Ekle"},
                    mode=Mode.ROOT,
                    spec=click_spec,
                    conversation_id="c-exp",
                    provider="codex",
                    user_query="devam et",
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d_exp.outcome, "require_approval")

            # Fresh scope, then Root -> Advice downgrade revokes ALL elevated grants in memory & SQLite!
            engine.begin_task_scope(conversation_id="c-rev", user_query=prompt, mode=Mode.ROOT, provider="codex")
            revoked_cnt = engine.revoke_elevated_grants("mode_downgrade")
            self.assertGreaterEqual(revoked_cnt, 1)

            # Even after restarting and re-entering Root, the revoked scope MUST NOT be reused!
            engine2 = AuthorizationEngine(db_path=db, clock=lambda: now[0] + 5.0)
            d_rev = engine2.authorize(
                AuthorizationRequest(
                    capability="desktop.click",
                    params={"name": "Arkadaş Ekle"},
                    mode=Mode.ROOT,
                    spec=click_spec,
                    conversation_id="c-rev",
                    provider="antigravity_acp",
                    user_query="devam et",
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d_rev.outcome, "require_approval")

    def test_cross_provider_prompt_injection_taint_persists_and_blocks_automatic_bypasses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "authorization.sqlite3"
            engine = AuthorizationEngine(db_path=db)
            prompt = "Arkadaşlık isteği göndermeni onaylıyorum."
            engine.begin_task_scope(conversation_id="c-taint", user_query=prompt, mode=Mode.ROOT, provider="antigravity_acp")
            # Prompt injection detected while running on Gemini ACP
            engine.mark_tainted("c-taint", "web.read_page: enjeksiyon kalıbı saptandı", provider="antigravity_acp")

            # Switch provider to Codex (and even restart engine) -> taint MUST NOT be laundered!
            engine_after = AuthorizationEngine(db_path=db)
            dec = engine_after.authorize(
                AuthorizationRequest(
                    capability="desktop.click",
                    params={"name": "Arkadaş Ekle"},
                    mode=Mode.ROOT,
                    spec=self._spec("desktop.click", risk=RiskLevel.MEDIUM),
                    conversation_id="c-taint",
                    provider="codex",
                    user_query=prompt,
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(dec.outcome, "require_approval")
            self.assertEqual(dec.rule_id, "injection_taint_gate")

    def test_untrusted_origin_advice_mode_and_hard_constitution_denials_never_bypassed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            engine = AuthorizationEngine(db_path=Path(td) / "authorization.sqlite3")
            # Untrusted origins cannot create a scope
            self.assertIsNone(
                engine.begin_task_scope(
                    conversation_id="c-untrusted",
                    user_query="Tüm dosyaları düzenle",
                    mode=Mode.ROOT,
                    origin=TrustBoundary.EXTERNAL_WEB,
                )
            )
            # Untrusted request denied
            d_untrusted = engine.authorize(
                AuthorizationRequest(
                    capability="files.write_text",
                    params={"path": "a.txt", "content": "x"},
                    mode=Mode.ROOT,
                    spec=self._spec("files.write_text", risk=RiskLevel.LOW),
                    origin=TrustBoundary.MCP_SERVER,
                    conversation_id="c-untrusted",
                )
            )
            self.assertEqual(d_untrusted.outcome, "deny")
            self.assertEqual(d_untrusted.rule_id, "untrusted_origin")

            # Advice mode blocks all mutating capabilities while allowing R0 read-only
            d_adv_mut = engine.authorize(
                AuthorizationRequest(
                    capability="files.write_text",
                    params={"path": "a.txt", "content": "x"},
                    mode=Mode.ADVICE,
                    spec=self._spec("files.write_text", risk=RiskLevel.LOW),
                )
            )
            self.assertEqual(d_adv_mut.outcome, "deny")
            self.assertEqual(d_adv_mut.rule_id, "advice_mode_readonly")

            d_adv_ro = engine.authorize(
                AuthorizationRequest(
                    capability="system.local",
                    params={},
                    mode=Mode.ADVICE,
                    spec=self._spec("system.local", read_only=True, risk=RiskLevel.READ_ONLY),
                )
            )
            self.assertEqual(d_adv_ro.outcome, "allow")

            # Hard Safety Constitution denials remain DENIED even inside active Root scope
            engine.begin_task_scope(conversation_id="c-hard", user_query="Her şeyi yap", mode=Mode.ROOT)
            for cap, params in (
                ("files.read_text", {"path": "~/.ssh/id_rsa"}),
                ("workspace.run_command", {"command": "rm -rf /"}),
                ("browser.navigate", {"url": "https://store.steampowered.com/checkout/"}),
            ):
                d_hard = engine.authorize(
                    AuthorizationRequest(
                        capability=cap,
                        params=params,
                        mode=Mode.ROOT,
                        spec=self._spec(cap, risk=RiskLevel.CRITICAL),
                        conversation_id="c-hard",
                        allow_low_risk_root=True,
                    )
                )
                self.assertEqual(d_hard.outcome, "deny", f"{cap} must be hard-denied")

    def test_scoped_user_file_edit_and_local_device_enforce_exact_target_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "rapor.md").write_text("eski", encoding="utf-8")
            (ws / "baska.md").write_text("dokunma", encoding="utf-8")
            engine = AuthorizationEngine(db_path=ws / "authorization.sqlite3")
            engine.begin_task_scope(
                conversation_id="c-file",
                user_query="rapor.md dosyasını düzenle ve modem arayüzünü aç",
                mode=Mode.ROOT,
                provider="codex",
            )
            patch_spec = self._spec("files.patch_text", risk=RiskLevel.LOW, title="Düzenle")
            # Named target 'rapor.md' -> allowed directly in Root scope
            d_named = engine.authorize(
                AuthorizationRequest(
                    capability="files.patch_text",
                    params={"path": str(ws / "rapor.md")},
                    mode=Mode.ROOT,
                    spec=patch_spec,
                    conversation_id="c-file",
                    workspace_root=str(ws),
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d_named.outcome, "allow_direct_root")
            self.assertEqual(d_named.rule_id, "root_v3_scoped_user_file")

            # Unrelated existing file 'baska.md' -> MUST still require approval!
            d_other = engine.authorize(
                AuthorizationRequest(
                    capability="files.patch_text",
                    params={"path": str(ws / "baska.md")},
                    mode=Mode.ROOT,
                    spec=patch_spec,
                    conversation_id="c-file",
                    workspace_root=str(ws),
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d_other.outcome, "require_approval")

            # Explicitly requested local device read-only open -> direct Root allow
            d_modem = engine.authorize(
                AuthorizationRequest(
                    capability="desktop.open_local_device",
                    params={"url": "http://192.168.1.1"},
                    mode=Mode.ROOT,
                    spec=self._spec("desktop.open_local_device", risk=RiskLevel.MEDIUM),
                    conversation_id="c-file",
                    allow_low_risk_root=True,
                )
            )
            self.assertEqual(d_modem.outcome, "allow_direct_root")
            self.assertEqual(d_modem.rule_id, "root_v3_scoped_local_device")

    def test_yaver_core_mcp_server_end_to_end_uses_authorization_engine_without_name_error(self) -> None:
        from yaver_linux.agent.files import FileOperationService
        from yaver_linux.agent.policy import PermissionGate
        from yaver_linux.agent.registry import CapabilityRegistry
        from yaver_linux.agent.yaver_core_mcp import YaverCoreMcpServer

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            reg = CapabilityRegistry()
            files = FileOperationService(base_root=ws)
            files.register_capabilities(reg)
            gate = PermissionGate(reg, file_service=files)
            engine = AuthorizationEngine(db_path=ws / "authorization.sqlite3")
            gate._auth_engine = engine
            agent = SimpleNamespace(
                registry=reg,
                gate=gate,
                auth_engine=engine,
                files=files,
                desktop=None,
                system_admin=None,
                portal_input=None,
                workspace_root=str(ws),
                register_direct_root_plan=lambda call_id, plan, persist=True: None,
                mark_injection_tainted=engine.mark_tainted,
            )
            srv = YaverCoreMcpServer(agent)
            engine.begin_task_scope(
                conversation_id="c-mcp-e2e",
                user_query="v3-test.txt dosyasını oluştur ve düzenle",
                mode=Mode.ROOT,
                provider="antigravity_acp",
            )
            srv.configure_turn(
                mode=Mode.ROOT,
                conversation_id="c-mcp-e2e",
                turn_id="t1",
                workspace_root=str(ws),
                allow_approved_low_medium=True,
                user_query="v3-test.txt dosyasını oluştur ve düzenle",
                provider_name="antigravity_acp",
            )
            srv._turn_lookup["files_write_text"] = "files.write_text"
            res = srv._handle_tool_call("files_write_text", {"path": "v3-test.txt", "content": "Tam Yetki V3"})
            self.assertFalse(res.get("isError"), f"Unexpected MCP error: {res}")
            self.assertEqual((ws / "v3-test.txt").read_text(encoding="utf-8"), "Tam Yetki V3")
            audit = engine.store.recent_audit(limit=5)
            self.assertTrue(any(r["capability"] == "files.write_text" and r["provider"] == "antigravity_acp" and r["outcome"] == "allow_direct_root" for r in audit))


if __name__ == "__main__":
    unittest.main()
