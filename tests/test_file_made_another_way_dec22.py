"""22 Aralık: istenen yola yazamayan grafik aracı çalışma alanında üretip kopyalayınca iş yine "Kısmen tamamlandı" görünüyordu."""
import tempfile
import unittest
from pathlib import Path

from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.service import AgentService
from yaver_linux.agent.turn_outcome import assess_turn_outcome
from yaver_linux.security import PolicyError

WANTED = "/home/u/veri/grafik.png"


def record(capability, ok, targets=(), produced=()):
    return RuntimeToolRecord(capability + str(ok), capability, capability.replace(".", "_"), "mcp", ok=ok, verified=ok, summary_tr="",
                             targets=targets, produced_targets=produced)


class FileMadeAnotherWay(unittest.TestCase):
    def outcome(self, copied_to):
        return assess_turn_outcome([
            record("video.render_motion_graphic", False, (WANTED,)),
            record("video.render_motion_graphic", True, ("/ws/grafik.png",), ("/ws/grafik.png",)),
            record("files.copy", True, (copied_to,), (copied_to,)),
        ], is_read_only=lambda cap: False)

    def test_the_named_file_exists_now(self):
        done = self.outcome(WANTED)
        self.assertEqual((done.status, done.unresolved), ("completed", []))

    def test_a_file_somewhere_else_is_not_the_named_one(self):
        self.assertTrue(self.outcome("/home/u/veri/baska.png").unresolved)

    def test_a_picture_for_another_folder_is_rendered_once(self):
        with tempfile.TemporaryDirectory() as td:
            ws, wanted = Path(td) / "ws", Path(td) / "veri" / "grafik.png"
            ws.mkdir()
            studio = AgentService(Path(td) / "rt", workspace_root=ws).video_studio
            made = studio.render_motion_graphic(html="<h1>Aylar</h1>", output_path=str(wanted), width=400, height=300,
                                                ctx={"workspace_root": str(ws)})
            self.assertTrue((ws / "grafik.png").is_file(), made)
            self.assertFalse(wanted.exists(), "the tool itself never writes outside its folders")
            self.assertFalse(made["ok"], "the file is not where it was asked for yet")
            self.assertIn(str(wanted), made["error"])
            for path in ("/etc/shadow", str(Path.home() / ".ssh" / "a.png")):
                with self.assertRaises(PolicyError):
                    studio.render_motion_graphic(html="<h1>Aylar</h1>", output_path=path, ctx={"workspace_root": str(ws)})


if __name__ == "__main__":
    unittest.main()
