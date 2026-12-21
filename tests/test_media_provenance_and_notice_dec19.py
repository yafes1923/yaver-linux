"""Faz 6 Görev 4/11 (2026-12-19, modelsiz).

- Aynı kota engeli için "Kota nedeniyle ertelendi" bildirimi her yeniden denemede tekrar çıkıyordu.
- Görsel modelinin kendi 429'u kaydediliyor ama sonraki denemeyi engellemiyordu.
- Görsel sonucunda sağlayıcı/model/sürüm/süre/kullanım türü gösterilir; bildirilmeyen model uydurulmaz.
"""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import yaver_linux.agent.automation as A
import yaver_linux.agent.media_generation as M
from yaver_linux.providers import quota_state as Q

IMAGE_429 = ("transport error (ResourceExhausted, HTTP 429): You have exhausted your capacity on this model. "
             "Your quota will reset after 4h43m30s.")


class QuotaDeferralNoticeTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        p = mock.patch.object(A, "check_network_online", lambda *a, **k: True)
        p.start()
        self.addCleanup(p.stop)
        self.calls = []
        self.wall = [True, "Kota dolu", time.time() + 45 * 3600]

    def _svc(self):
        return A.AutomationService(
            Path(self.td.name), agent_service=None, mode_getter=lambda: "Root",
            on_notify=lambda *a: self.calls.append(a) or True, quota_checker=lambda: tuple(self.wall))

    def _run(self, svc, tid):
        # 3 sn'lik aynı-metin süzgeci tekrarı gizlemesin: gerçek yeniden denemeler dakikalar sonra olur.
        svc._recent_notifications.clear()
        return svc.execute_task(tid, trigger_source="background_timer")

    def test_one_notice_per_quota_wall_even_after_restart(self):
        svc = self._svc()
        t = svc.store.create_task(title="Günlük özet", task_type="recurring", schedule={"kind": "interval", "interval_seconds": 3600}, notify_desktop=True,
                                  steps=[{"id": "ai", "capability": "agent.draft_text", "arguments": {}}])
        self.assertEqual(self._run(svc, t["id"])["status"], "deferred_quota")
        self.assertEqual(self._run(svc, t["id"])["status"], "deferred_quota")
        self.assertEqual(self._run(self._svc(), t["id"])["status"], "deferred_quota")
        self.assertEqual(len(self.calls), 1, self.calls)
        # Engel kalkıp yeniden oluşursa bu yeni bir olaydır.
        svc.store.release_claim(t["id"], status="active", next_run_at="")
        self._run(svc, t["id"])
        self.assertEqual(len(self.calls), 2)

    def test_research_summary_does_not_wait_for_the_quota(self):
        # Since b5c0e29 the summary is optional: the search itself runs, so a full quota must not hold the task back.
        svc = self._svc()
        t = svc.store.create_task(title="Özet", task_type="one_time", notify_desktop=True,
                                  steps=[{"id": "ai", "capability": "agent.research_summary", "arguments": {}}])
        self.assertNotEqual(self._run(svc, t["id"])["status"], "deferred_quota")

    def test_retry_waits_for_the_real_reset(self):
        svc = self._svc()
        t = svc.store.create_task(title="Özet", task_type="one_time", notify_desktop=True,
                                  steps=[{"id": "ai", "capability": "agent.draft_text", "arguments": {}}])
        self._run(svc, t["id"])
        nxt = A.parse_iso_dt(svc.store.get_task(t["id"])["next_run_at"]).timestamp()
        self.assertAlmostEqual(nxt, self.wall[2], delta=2)


class MediaQuotaScopeTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.led = Q.ledger_for(Path(self.td.name))
        Q.set_default_ledger(self.led)
        self.addCleanup(Q.set_default_ledger, None)

    def test_reset_after_wording(self):
        self.assertEqual(Q.classify_quota_text(IMAGE_429).reset_seconds, 4 * 3600 + 43 * 60 + 30)

    def test_image_model_wall_blocks_images_but_not_chat(self):
        M._record_media_quota("antigravity_acp", Q.ProviderQuotaError("antigravity_acp", IMAGE_429))
        self.assertTrue(M._quota_blocked_reason("antigravity_acp"))
        self.assertFalse(self.led.is_exhausted("antigravity_acp", model="gemini-4-hydrogen-medium")[0])

    def test_codex_image_limit_uses_reported_reset(self):
        ts = time.time() + 7200
        err = M._codex_image_failure({"type": "usageLimitExceeded", "limitId": "image", "resetsAt": int(ts)})
        M._record_media_quota("codex", err)
        self.assertTrue(M._quota_blocked_reason("codex"))
        self.assertFalse(self.led.is_exhausted("codex")[0], "sohbet kotası ayrı")
        self.assertAlmostEqual(self.led.active()[0]["reset_ts"], ts, delta=2)


class ProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.ws = Path(self.td.name)
        from PIL import Image
        self.sample = self.ws / "s.png"
        Image.effect_noise((640, 640), 80).convert("RGB").save(self.sample)

    def _svc(self, meta=None):
        def gen(prompt, **_k):
            time.sleep(0.05)
            return (self.sample, prompt, meta) if meta is not None else (self.sample, prompt)
        return M.MediaGenerationService(workspace_root_getter=lambda: self.ws, codex_generator=gen, agy_generator=gen)

    def test_unreported_model_is_never_invented(self):
        for prov in ("codex", "antigravity_acp"):
            r = self._svc().generate_image(prompt="Mavi bir fener", provider=prov)
            g, text = r["generation"], "\n".join(r["images"][0]["generation_info"])
            self.assertEqual((g["model"], g["model_version"]), ("", ""))
            self.assertIn("sağlayıcı bildirmedi", text)
            self.assertNotRegex(text + r["summary"] + r["provider_label"], r"(?i)banana|gpt-image|dall|plus|pro\b")
            self.assertIn("doğrulanamadı", text)
            self.assertGreaterEqual(g["duration_ms"], 50)

    def test_reported_values_are_shown_for_generate_edit_and_batch(self):
        meta = {"model": "image-x", "model_version": "7", "auth": "chatgpt", "plan": "ChatGPT Plus"}
        svc = self._svc(meta)
        gen = svc.generate_image(prompt="Mavi bir fener", provider="codex")
        edit = svc.edit_image(source_path=str(self.sample), instruction="Arka planı sil", provider="codex")
        batch = svc.generate_images_batch(items=[{"prompt": "Kırmızı bir fener"}], provider="codex")
        for r in (gen, edit, batch):
            text = "\n".join(r["images"][0]["generation_info"])
            for part in ("Codex", "image-x", "Sürüm: 7", "sn", "ChatGPT Plus", "Abonelik"):
                self.assertIn(part, text)

    def test_only_image_model_names_are_taken_from_agy(self):
        self.assertEqual(M._agy_image_model({"rawOutput": {"model": "claude-sonnet-5-5-medium"}}), "")
        self.assertEqual(M._agy_image_model({"rawOutput": {"modelId": "gemini-nano-banana-3"}}), "gemini-nano-banana-3")
        self.assertEqual(M._agy_image_model({"content": {"text": "model: gemini-nano-banana-3"}}), "",
                         "serbest metin kanıt değildir")


_FAKE_CODEX = """#!%s
import json, sys, time, base64
open(sys.argv[0] + ".argv", "w").write(json.dumps(sys.argv[1:]))
def out(*objs):
    sys.stdout.write("".join(json.dumps(o) + "\\n" for o in objs)); sys.stdout.flush()
for line in sys.stdin:
    m = json.loads(line); i = m.get("id"); meth = m.get("method")
    if meth == "initialize": out({"id": i, "result": {}})
    elif meth == "modelProvider/capabilities/read": out({"id": i, "result": {"imageGeneration": True}})
    elif meth == "account/read": out({"id": i, "result": {"account": {"type": "%s", "planType": "plus"}}})
    elif meth == "thread/start": out({"id": i, "result": {"thread": {"id": "t"}}})
    elif meth == "turn/start":
        # Tek yazımda üç satır, sonra sessizlik: tamponda kalan satır da işlenmeli.
        out({"id": i, "result": {}},
            {"method": "item/completed", "params": {"item": {"type": "imageGeneration", "id": "x",
             "result": base64.b64encode(b"png" * 200000).decode(), "imageMetadata": {"model": "image-x"}}}},
            {"method": "turn/completed", "params": {}})
        time.sleep(60)
"""


class CodexImageProcessTests(unittest.TestCase):
    """Gerçek alt süreç + sahte Codex (model çağrısı yok)."""

    def _generate(self, auth):
        import json
        import sys
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        exe = Path(td.name) / "codex"
        exe.write_text(_FAKE_CODEX % (sys.executable, auth))
        exe.chmod(0o755)
        work = Path(td.name) / "w"
        work.mkdir()
        t0 = time.monotonic()
        try:
            with mock.patch.object(M.shutil, "which", lambda _n: str(exe)):
                out = M._generate_via_codex_subscription("fener", work_dir=work, timeout_s=12.0)
        finally:
            self.argv = json.loads(Path(str(exe) + ".argv").read_text())
        return out, time.monotonic() - t0

    def test_result_is_taken_as_soon_as_the_turn_ends_and_no_second_notice(self):
        (path, _revised, meta), secs = self._generate("chatgpt")
        self.assertTrue(path.is_file())
        self.assertLess(secs, 6.0, "tamponda bekleyen turn/completed zaman aşımına kadar görülmüyordu")
        self.assertEqual((meta["model"], meta["plan"]), ("image-x", "ChatGPT Plus"))
        self.assertIn("notify=[]", self.argv, "kullanıcının Codex notify betiği iç adımlarda çalışmamalı")

    def test_paid_api_key_login_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "ücretli API"):
            self._generate("apiKey")


if __name__ == "__main__":
    unittest.main()
