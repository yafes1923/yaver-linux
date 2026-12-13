"""Phase 4 reliable screen vision pipeline, lifecycle, recovery, cleanup batch & browser fallback tests."""
from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw
from PySide6.QtCore import QCoreApplication

from yaver_linux.actions.portal import LivePipeWireStream, prepare_vision_image
from yaver_linux.actions.screen_share import ScreenShareSession
from yaver_linux.agent.continuation import assess_turn_completion
from yaver_linux.agent.files import FileOperationService
from yaver_linux.agent.visual_perception import analyze_frame_health
from yaver_linux.controller import Controller
from yaver_linux.security import Mode


def _make_png(color=(30, 60, 110), label: str = "") -> bytes:
    img = Image.new("RGB", (640, 360), color)
    draw = ImageDraw.Draw(img)
    if label:
        draw.rectangle((40, 40, 600, 160), fill=(245, 245, 245))
        draw.rectangle((60, 190, 560, 310), fill=(20, 180, 120))
        draw.text((70, 80), label, fill=(10, 10, 10))
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class Phase4VisionPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QCoreApplication.instance() or QCoreApplication([])

    def test_1_black_and_healthy_frame_health_detection(self):
        black_png = _make_png(color=(0, 0, 0), label="")
        h_black = analyze_frame_health(black_png)
        self.assertFalse(h_black["healthy"])
        self.assertEqual(h_black["issue"], "all_black_view")

        healthy_png = _make_png(color=(25, 45, 90), label="CANLI EKRAN 42")
        h_ok = analyze_frame_health(healthy_png)
        self.assertTrue(h_ok["healthy"])

    def test_2_vision_readiness_distinguishes_sharing_from_model_vision(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = Controller(Path(tmp), auto_connect=False)
            try:
                portal = ctrl._desktop_tasks.portal
                self.assertFalse(ctrl.screenActive)
                self.assertFalse(ctrl.visionReady)

                # Sharing active, but frame not yet verified and not authenticated -> visionReady MUST be False
                portal.active = True
                portal.locked = False
                portal.frame_verified = False
                portal.stream_health = "warming"
                self.assertTrue(ctrl.screenActive)
                self.assertFalse(ctrl.visionReady)
                self.assertIn("İlk kare doğrulanıyor", ctrl.visionReadyDetail)

                # Frame verified, still not authenticated -> visionReady MUST be False
                portal.frame_verified = True
                portal.stream_health = "healthy"
                self.assertFalse(ctrl.visionReady)
                self.assertIn("Sağlayıcı bağlı değil", ctrl.visionReadyDetail)

                # Authenticated with image-capable model -> visionReady becomes True!
                ctrl._authenticated = True
                ctrl.provider.ready = True
                ctrl.provider.authenticated = True
                ctrl._models = [{"id": "gpt-5.4", "inputModalities": ["text", "image"]}]
                ctrl._model = "gpt-5.4"
                self.assertTrue(ctrl.visionReady)
                self.assertIn("Model görüşü hazır", ctrl.visionReadyDetail)

                # Text-only model -> visionReady drops to False while sharing remains active!
                ctrl._models = [{"id": "text-only", "inputModalities": ["text"]}]
                ctrl._model = "text-only"
                self.assertTrue(ctrl.screenActive)
                self.assertFalse(ctrl.visionReady)
                self.assertIn("görüntü girdisini desteklemiyor", ctrl.visionReadyDetail)
            finally:
                ctrl.close()

    def test_3_proactive_permission_offer_and_auto_resume_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = Controller(Path(tmp), auto_connect=False)
            try:
                ctrl._authenticated = True
                ctrl.provider.ready = True
                ctrl.provider.authenticated = True
                ctrl._models = [{"id": "gpt-5.4", "inputModalities": ["text", "image"]}]
                ctrl._model = "gpt-5.4"
                ctrl._mode = Mode.ROOT
                ctrl.preferences.set(screenSharingAllowed=True)

                # 1. Screen sharing is OFF; user asks a visual task -> proactive explanation & offer (0 AI calls)
                with patch.object(ctrl, "_deliver_model") as mock_deliver:
                    sent = ctrl.sendMessage("Ekranda ne var?")
                    self.assertTrue(sent)
                    mock_deliver.assert_not_called()
                self.assertTrue(ctrl.visionOfferPending)
                last_msg = ctrl._messages[-1]["text"]
                self.assertIn("ekran paylaşımı kapalı", last_msg)
                self.assertIn("otomatik sürdüreceğim", last_msg)

                # 2. User accepts ("evet") -> calls startScreenShare & promotes pending resume
                with patch.object(ctrl, "startScreenShare") as mock_start:
                    ctrl.sendMessage("evet")
                    mock_start.assert_called_once()
                self.assertIsNotNone(ctrl._pending_vision_resume)
                self.assertEqual(ctrl._pending_vision_resume["query"], "Ekranda ne var?")

                # 3. Once Portal authorizes and frame is verified, original task auto-resumes WITHOUT repeating!
                portal = ctrl._desktop_tasks.portal
                portal.active = True
                portal.locked = False
                portal.frame_verified = True
                portal.stream_health = "healthy"
                with patch.object(ctrl, "sendMessage", return_value=True) as mock_resume_send:
                    ctrl._resume_pending_vision_task()
                    mock_resume_send.assert_called_once_with("Ekranda ne var?")
                self.assertIsNone(ctrl._pending_vision_resume)
            finally:
                ctrl.close()

    def test_4_native_visual_capture_rejects_black_frame_never_hallucinates(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctrl = Controller(Path(tmp), auto_connect=False)
            try:
                ctrl._authenticated = True
                ctrl.provider.ready = True
                ctrl.provider.authenticated = True
                ctrl._models = [{"id": "gpt-5.4", "inputModalities": ["text", "image"]}]
                ctrl._model = "gpt-5.4"
                ctrl._busy = True
                ctrl._turn_id = "t-black"
                ctrl._messages.append({"role": "assistant", "text": "", "time": "14:00", "status": ""})
                ctrl._assistant_index = 0
                portal = ctrl._desktop_tasks.portal
                portal.active = True
                portal.locked = False
                portal.generation = 7
                ctrl._native_visual_pending = {
                    "epoch": 7, "turn_id": "t-black", "conversation_id": ctrl._conversation_id,
                    "model": "gpt-5.4", "mode": ctrl._mode, "outgoing": "Ekranda ne var?",
                    "context": [], "include_live": True, "workspace_root": None, "retries": 1, "focused_window": {},
                }
                with patch.object(ctrl, "_deliver_model") as mock_deliver:
                    ctrl._native_visual_captured(7, {
                        "data_url": "data:image/png;base64," + base64.b64encode(_make_png((0, 0, 0))).decode(),
                        "width": 640, "height": 360,
                        "frame_health": {"healthy": False, "issue": "all_black_view"},
                    })
                    mock_deliver.assert_not_called()
                self.assertFalse(portal.frame_verified)
                self.assertIn("ekranı gördüğümü iddia edemem", ctrl._messages[0]["text"])
            finally:
                ctrl.close()

    def test_5_approved_batch_trash_and_autonomous_browser_fallback_continuation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f1 = root / "temp_a.log"
            f2 = root / "temp_b.log"
            f1.write_text("a", encoding="utf-8")
            f2.write_text("b", encoding="utf-8")
            fs = FileOperationService(root, allow_gio_trash=False)
            res = fs.trash_batch([str(f1), str(f2)])
            self.assertTrue(res["ok"])
            self.assertEqual(res["trashed_count"], 2)
            self.assertFalse(f1.exists())
            self.assertFalse(f2.exists())

            # Browser fallback continuation when web.* failed and browser.* was not tried
            rec_fail = SimpleNamespace(capability="web.search", ok=False, denied=False, data={}, summary_tr="Arama zaman aşımı")
            dec = assess_turn_completion(
                "Web araması başarısız oldu, sonuç bulunamadı.",
                [rec_fail],
                continuation_round=0,
            )
            self.assertTrue(dec.should_continue)
            self.assertIn("tarayıcı yedeği", dec.detected_issues[0])


if __name__ == "__main__":
    unittest.main()
