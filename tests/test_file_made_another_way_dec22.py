"""22 Aralık: istenen yola yazamayan grafik aracı çalışma alanında üretip kopyalayınca iş yine "Kısmen tamamlandı" görünüyordu."""
import unittest

from yaver_linux.agent.runtime import RuntimeToolRecord
from yaver_linux.agent.turn_outcome import assess_turn_outcome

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


if __name__ == "__main__":
    unittest.main()
