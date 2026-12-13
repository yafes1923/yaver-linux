"""2026-12-13: "bundan sonra rehberleri bu tarz hazırla" must be stored as concrete format preferences,
never as a contextless sentence that later means nothing."""
import unittest
from unittest import mock

from yaver_linux.memory_store import standing_preference_with_reference, unresolved_reference


class UnresolvedReferenceTests(unittest.TestCase):
    def test_deictic_notes_without_details_are_unresolved(self):
        for note in ("Rehberleri bu tarz hazırla", "bundan sonra bu şekilde yaz", "Raporları böyle hazırla",
                     "rehberleri bunun gibi yap", "her zaman aynı formatta hazırla", "bu stilde yaz"):
            self.assertTrue(unresolved_reference(note), note)

    def test_concrete_notes_are_resolved(self):
        for note in (
            "Rehber tercihi: renkli bölüm başlıkları, eşit boyutlu farklı görseller, adım adım ayrıntılı anlatım, "
            "sonunda sorun giderme bölümü",
            "Yanıtları kısa ve Türkçe ver",
            "Konumum Ankara",
        ):
            self.assertFalse(unresolved_reference(note), note)

    def test_standing_preference_detection(self):
        self.assertTrue(standing_preference_with_reference("bundan sonra rehberleri bu tarz hazırla"))
        self.assertTrue(standing_preference_with_reference("Artık raporları hep böyle yap"))
        self.assertFalse(standing_preference_with_reference("bu tarz bir rehber hazırla"))  # one-off request
        self.assertFalse(standing_preference_with_reference("bundan sonra yanıtları kısa ver"))  # already concrete


class SaveNoteToolTests(unittest.TestCase):
    def test_tool_refuses_contextless_note_with_guidance(self):
        from yaver_linux.agent.service import AgentService
        svc = AgentService.__new__(AgentService)
        svc._memory_service = mock.Mock(ready=True, enabled=True)
        res = AgentService._memory_save_note_tool(svc, "Rehberleri bu tarz hazırla")
        self.assertFalse(res["ok"])
        self.assertIn("somut", res["error"])
        svc._memory_service.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
