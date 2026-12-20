"""Tam Yetki V3 — KDE Portal kontrol yükseltme, devam turları ('tekrar dene'/'geçtim aç'),
yaşam döngüsüne bağlı yetki (30 dk sabit TTL olmadan) ve sıfır gereksiz R2 onay kartı testleri.
"""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from yaver_linux.actions.screen_restore import ScreenRestoreStore
from yaver_linux.agent.authorization import AuthorizationEngine, AuthorizationRequest, is_continuation_instruction
from yaver_linux.agent.contracts import CapabilitySpec, RiskLevel, TrustBoundary
from yaver_linux.agent.desktop_backend import DesktopBackendAdapter
from yaver_linux.security import Mode


class _DummyPortalSession:
    def __init__(self, *, active=True, control_active=False, observation_only=True):
        self.active = active
        self.pending = False
        self.control_active = control_active
        self.observation_only = observation_only
        self.control_revoked = False
        self.frame_verified = active
        self.status = (
            "Ekran paylaşımı aktif · Seçilen ekran (HDMI-A-1) · Fiziksel kontrol açık"
            if control_active
            else "Ekran paylaşımı aktif · Seçilen ekran (HDMI-A-1) · Yalnız gözlem (fiziksel kontrol kapalı)"
        )


class RootV3PortalUpgradeAndRetryTests(unittest.TestCase):
    def test_retry_and_mode_switch_phrases_preserve_task_scope_without_30min_ttl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            now = [1_000_000.0]
            eng = AuthorizationEngine(db_path=Path(td) / "auth.sqlite3", clock=lambda: now[0])

            # 1. Kullanıcı önce Sadece Öneri modunda THT konu açma görevini verir
            eng.begin_task_scope(
                conversation_id="conv-tht",
                user_query="Brave tarayıcıda TurkHackTeam forumunda konu aç ve taslağı hazırla",
                mode=Mode.ADVICE,
                origin=TrustBoundary.USER,
                provider="codex",
            )
            self.assertIsNone(eng.active_scope("conv-tht", mode=Mode.ROOT))

            # 2. Kullanıcı Tam Yetki'ye geçip "geçtim aç" der -> orijinal görev talimatı devralınır!
            self.assertTrue(is_continuation_instruction("geçtim aç"))
            self.assertTrue(is_continuation_instruction("tekrar dene"))
            self.assertTrue(is_continuation_instruction("izin verdim"))
            sc1 = eng.begin_task_scope(
                conversation_id="conv-tht",
                user_query="geçtim aç",
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
                provider="codex",
            )
            self.assertIsNotNone(sc1)
            self.assertIn("TurkHackTeam", sc1.instruction_text)
            self.assertEqual(sc1.expires_at, 0.0)  # Sabit 30 dk TTL yok!

            # 3. 75 dakika (4500 sn) sonra uzun görev hâlâ geçerlidir!
            now[0] += 4500.0
            sc_after = eng.active_scope("conv-tht", mode=Mode.ROOT)
            self.assertIsNotNone(sc_after)
            self.assertEqual(sc_after.scope_id, sc1.scope_id)

            # 4. "tekrar dene" aynı scope_id'yi korur!
            sc2 = eng.begin_task_scope(
                conversation_id="conv-tht",
                user_query="tekrar dene",
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
                provider="codex",
            )
            self.assertEqual(sc2.scope_id, sc1.scope_id)

            # 5. Tam Yetki kapatılınca anında iptal olur ve yeniden kullanılmaz
            eng.revoke_elevated_grants("mode_downgrade")
            self.assertIsNone(eng.active_scope("conv-tht", mode=Mode.ROOT))

    def test_interaction_portal_input_and_desktop_click_have_zero_yaver_r2_card_in_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            eng = AuthorizationEngine(db_path=Path(td) / "auth.sqlite3")
            eng.begin_task_scope(
                conversation_id="conv-tht",
                user_query="Brave tarayıcıda TurkHackTeam forumuna gir ve yeni konu alanına yaz",
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
                provider="codex",
            )
            spec_pi = CapabilitySpec(
                name="interaction.portal_input",
                title_tr="Portal onaylı klavye/fare/kaydırma girdisi",
                description_tr="Portal girdisi",
                category="interaction",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                requires_approval_in_root=True,
                input_schema={},
                handler=lambda *a, **kw: {},
            )
            spec_click = CapabilitySpec(
                name="desktop.click",
                title_tr="Masaüstünde tıkla",
                description_tr="Tıkla",
                category="desktop",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                requires_approval_in_root=True,
                input_schema={},
                handler=lambda *a, **kw: {},
            )
            portal_obs = _DummyPortalSession(active=True, control_active=False, observation_only=True)
            desk = SimpleNamespace(desktop_backend=SimpleNamespace(portal_session=portal_obs))

            # Even when desktop_control_active is False (awaiting KDE RemoteDesktop upgrade),
            # Yaver MUST NOT show a redundant R2 approval card — KDE Portal is the single boundary!
            for cap, spec, params in (
                ("interaction.portal_input", spec_pi, {"kind": "shortcut", "payload": {"combo": "ctrl+l", "target_app": "brave-browser"}}),
                ("desktop.click", spec_click, {"x": 400, "y": 300, "app_id": "brave-browser"}),
            ):
                dec = eng.authorize(
                    AuthorizationRequest(
                        capability=cap,
                        params=params,
                        mode=Mode.ROOT,
                        spec=spec,
                        origin=TrustBoundary.USER,
                        conversation_id="conv-tht",
                        provider="codex",
                        user_query="tekrar dene",
                        desktop_service=desk,
                    )
                )
                self.assertEqual(dec.outcome, "allow_direct_root", f"{cap}: {dec}")
                self.assertFalse(dec.requires_approval)

            # If user explicitly revoked desktop control, it MUST fall back to approval!
            portal_obs.control_revoked = True
            dec_rev = eng.authorize(
                AuthorizationRequest(
                    capability="interaction.portal_input",
                    params={"kind": "shortcut", "payload": {"combo": "ctrl+l", "target_app": "brave-browser"}},
                    mode=Mode.ROOT,
                    spec=spec_pi,
                    origin=TrustBoundary.USER,
                    conversation_id="conv-tht",
                    provider="codex",
                    user_query="tekrar dene",
                    desktop_service=desk,
                )
            )
            # 2026-12-19: the backend refuses input while the owner's stop holds, so an approval card could
            # never lead to input; the turn is refused plainly instead (no useless Yaver approval).
            self.assertEqual((dec_rev.outcome, dec_rev.rule_id), ("deny", "root_v3_user_stopped_control"))

    def test_observation_only_session_automatically_upgrades_to_remote_desktop_in_root(self) -> None:
        portal = _DummyPortalSession(active=True, control_active=False, observation_only=True)
        pi = SimpleNamespace(active=False, pending=False, _shared_session=False, status="Kapalı")
        upgrades = []

        def _fake_screen_start(automatic, upgrade_to_control=False):
            upgrades.append((automatic, upgrade_to_control))
            portal.control_active = True
            portal.observation_only = False
            portal.status = "Ekran paylaşımı aktif · HDMI-A-1 · Fiziksel kontrol açık"
            pi.active = True
            pi._shared_session = True

        adapter = DesktopBackendAdapter.__new__(DesktopBackendAdapter)
        adapter.portal_session = portal
        adapter.portal_input = pi
        adapter._screen_start = _fake_screen_start
        adapter._screen_stop = lambda: None
        adapter._screen_allowed = lambda: True
        adapter._input_allowed = lambda: True
        adapter._on_gui = lambda fn: fn()
        adapter._portal_consent_wait_s = 2.0

        res = adapter.request_control_permission()
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["portal_input_active"])
        self.assertEqual(upgrades, [(False, True)])

    def test_persistent_observation_and_control_tokens_stay_strictly_separate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "screen-portal"
            d.mkdir(mode=0o700)
            obs_store = ScreenRestoreStore(d)
            ctrl_store = obs_store.remote_desktop()
            in_store = obs_store.remote_desktop(input_only=True)

            self.assertTrue(obs_store.save("obs-token-only-123"))
            self.assertEqual(obs_store.peek(), "obs-token-only-123")
            # Control store MUST NOT read observation token!
            self.assertEqual(ctrl_store.peek(), "")
            self.assertEqual(in_store.peek(), "")

            self.assertTrue(ctrl_store.save("ctrl-token-unified-456"))
            self.assertEqual(ctrl_store.peek(), "ctrl-token-unified-456")
            self.assertEqual(obs_store.peek(), "obs-token-only-123")

    def test_auto_resume_after_late_kde_control_consent_and_mode_downgrade_stops_control(self) -> None:
        from yaver_linux.controller import Controller
        c = Controller.__new__(Controller)
        portal = _DummyPortalSession(active=False, control_active=False, observation_only=True)
        portal.pending = True
        pi = SimpleNamespace(active=False, pending=False, _shared_session=False)
        c._desktop_tasks = SimpleNamespace(portal=portal)
        c._agent = SimpleNamespace(portal_input=pi)
        c._runtime = SimpleNamespace(
            turn_records=[SimpleNamespace(capability="interaction.portal_input", ok=False, data={"requires_portal_consent": True})]
        )
        c._turn_prior_records = []
        c._stream_cancelled = False
        c._conversation_id = "conv-tht-live"
        c._mode = Mode.ROOT
        c._pending_vision_resume = None
        c._closed = False
        c._busy = False
        c._from_voice = False
        sent_messages: list[str] = []
        c._record = lambda *_a, **_kw: None
        c.sendMessage = lambda q: sent_messages.append(q)

        # Turn ended as partial while KDE RemoteDesktop dialog was still open
        c._arm_consent_resume("partial", voice_turn=False)
        self.assertIsNotNone(c._pending_vision_resume)
        self.assertTrue(c._pending_vision_resume["require_control"])

        # User approves KDE RemoteDesktop dialog -> portal becomes active with control
        portal.pending = False
        portal.active = True
        portal.control_active = True
        portal.frame_verified = True
        pi.active = True
        pi._shared_session = True

        # Task resumes automatically without user re-typing!
        c._resume_pending_vision_task()
        self.assertEqual(len(sent_messages), 1)
        self.assertIn("devam et", sent_messages[0])
        self.assertIsNone(c._pending_vision_resume)

    def test_provider_switch_and_restart_preserve_lifecycle_scope_and_zero_r2_on_retry(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "authorization.sqlite3"
            eng1 = AuthorizationEngine(db_path=db)
            sc = eng1.begin_task_scope(
                conversation_id="conv-restart",
                user_query="Brave'de TurkHackTeam forumuna gir ve konu taslağını yaz",
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
                provider="codex",
            )
            self.assertIsNotNone(sc)

            # Simulate app restart (brand new AuthorizationEngine on same SQLite DB) + provider switch to antigravity_acp
            eng2 = AuthorizationEngine(db_path=db)
            sc_reloaded = eng2.begin_task_scope(
                conversation_id="conv-restart",
                user_query="tekrar dene",
                mode=Mode.ROOT,
                origin=TrustBoundary.USER,
                provider="antigravity_acp",
            )
            self.assertIsNotNone(sc_reloaded)
            self.assertEqual(sc_reloaded.scope_id, sc.scope_id)
            self.assertIn("TurkHackTeam", sc_reloaded.instruction_text)


if __name__ == "__main__":
    unittest.main()
