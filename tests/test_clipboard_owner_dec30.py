"""30 Aralık: pano sahibi eski KWin protokolünü de tanır ve panoyu almadan başarı bildirmez. Sahte bir Wayland sunucusuyla, ağsız ve masaüstüsüz."""
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest

from yaver_linux.agent.clipboard_owner import _str, encode_payload

SCRIPT = Path(__file__).resolve().parents[1] / "src/yaver_linux/agent/clipboard_owner.py"


def _server(path: str, managers: tuple[str, ...], seen: list[int]) -> None:
    """Yalnız bu sınamanın gerektirdiği kadar Wayland: kayıt listesi ve sync yanıtı. seen: gelen (nesne, işlem) çiftleri."""
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(path)
    srv.listen(1)

    def run() -> None:
        conn, _ = srv.accept()
        buf = b""
        conn.settimeout(5)
        try:
            while True:
                data = conn.recv(65536)
                if not data:
                    return
                buf += data
                while len(buf) >= 8:
                    obj, op, size = struct.unpack_from("=IHH", buf, 0)
                    if len(buf) < size:
                        break
                    body, buf = buf[8:size], buf[size:]
                    seen.append((obj, op))
                    if (obj, op) == (1, 1):  # get_registry
                        reg = struct.unpack("=I", body)[0]
                        for i, name in enumerate((*managers, "wl_seat"), 1):
                            ev = struct.pack("=I", i) + _str(name) + struct.pack("=I", 1)
                            conn.sendall(struct.pack("=IHH", reg, 0, 8 + len(ev)) + ev)
                    elif (obj, op) == (1, 0):  # sync
                        conn.sendall(struct.pack("=IHHI", struct.unpack("=I", body)[0], 0, 12, 0))
        except OSError:
            pass
        finally:
            conn.close()
            srv.close()

    threading.Thread(target=run, daemon=True).start()


class ClipboardOwnerTests(unittest.TestCase):
    def _run(self, display: str, payload: bytes) -> int:
        env = dict(os.environ, WAYLAND_DISPLAY=display)
        return subprocess.run([sys.executable, "-I", "-S", str(SCRIPT)], input=payload, env=env, timeout=10,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode

    def _with_server(self, *managers: str) -> int:
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "w")
            self.seen: list[tuple[int, int]] = []
            _server(path, managers, self.seen)
            return self._run(path, encode_payload([("text/plain", b"merhaba")]))

    def test_new_and_old_kwin_protocols_are_both_used(self) -> None:
        for name in ("ext_data_control_manager_v1", "zwlr_data_control_manager_v1"):
            self.assertEqual(self._with_server(name), 0, name)

    def test_no_supported_protocol_is_reported_as_failure(self) -> None:
        self.assertNotEqual(self._with_server("wl_compositor"), 0)

    def test_missing_desktop_is_reported_as_failure(self) -> None:
        self.assertNotEqual(self._run("/yok/wayland-0", encode_payload([("text/plain", b"x")])), 0)

    def test_nothing_to_offer_is_code_two(self) -> None:
        self.assertEqual(self._run("/yok/wayland-0", encode_payload([("TARGETS", b"x")])), 2)


if __name__ == "__main__":
    unittest.main()
