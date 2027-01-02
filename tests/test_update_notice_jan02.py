"""The update notice: an optional update can be declined for good, a mandatory one closes the old version."""
from datetime import datetime, timezone
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

from test_lab_command_palette_dec23 import CODE as PALETTE, ROOT
from yaver_linux import app_updates as au

START = PALETTE[:PALETTE.index("def press(")]
CODE = START + r'''
from PySide6.QtCore import QPointF
from yaver_linux.app_updates import AppReleaseInfo
import yaver_linux.app_updates as au
shots = os.environ.get("NOTICE_SHOTS", "")
def find(name): return window.findChild(QObject, name)
def shot(name):
    if shots: window.grabWindow().save(f"{shots}/{name}.png")
def click(name):
    item = find(name); assert item.property("visible") and item.property("enabled"), name
    centre = item.mapToScene(QPointF(item.property("width") / 2, item.property("height") / 2)).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, centre); spin()
updates = backend.appUpdates
def release(level="normal", version="9.1.0", **more):
    data = dict(current_version=updates.manager.current_version, available_version=version, update_available=True, level=level,
                level_label_tr=au.UPDATE_LEVEL_LABELS_TR[level], signature_verified=True, mandatory_verified=level == "mandatory", archive_size=9_840_000,
                notes_tr="# Yaver\n## Yenilikler\n- Yaver sekmesinde canlı sahne\n- Daha kısa yanıtlar\n## Güvenlik\n- Sorulmadan yanıt gönderilmez\n- Dördüncü madde")
    info = AppReleaseInfo(**{**data, **more})
    updates.manager.state["last_check"] = info.to_dict(); updates._on_check_finished(info); spin(0.6)
window.resize(1180, 760); spin(1)
notice, card = find("appUpdateNotice"), find("appUpdateBanner")
assert not notice.property("visible")
release(); shot("istege-bagli")
assert notice.property("shown") and not notice.property("blocking")
assert find("appUpdateBannerMeta").property("text").startswith("Normal Güncelleme  ·  9,8 MB"), find("appUpdateBannerMeta").property("text")
points = list(updates.property("summaryPoints")); assert points == ["Sorulmadan yanıt gönderilmez", "Dördüncü madde", "Yaver sekmesinde canlı sahne"], points
assert card.property("x") + card.property("width") <= window.width() and card.property("height") < 330, card.property("height")
click("bannerSkipVersion"); assert not notice.property("shown")
release(); assert not notice.property("shown")              # the same version is not asked about again
assert updates.updateAvailable                              # Settings can still install it
release(version="9.2.0"); assert notice.property("shown")   # a newer one is
click("bannerUpdateLaterBtn"); assert not notice.property("shown")
backend._busy = True; backend.stateChanged.emit()
release("mandatory", "9.3.0"); assert not notice.property("blocking")  # a running task is finished first
backend._busy = False; backend.stateChanged.emit(); spin(0.6); shot("zorunlu")
assert notice.property("blocking") and find("updateBlocker").property("width") == window.width()
assert not find("bannerUpdateLaterBtn").property("visible") and not find("bannerSkipVersion").property("visible")
updates.skipVersion(); updates.dismissForNow(); assert notice.property("blocking")
page = window.property("page")
QTest.keyClick(window, Qt.Key_K, Qt.ControlModifier); spin(); assert find("commandPalette") is None or not find("commandPalette").property("opened")
QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPointF(90, 200).toPoint()); spin(); assert window.property("page") == page
assert backend.sendMessage("notlarımı aç") and "güncellemen" in backend._messages[-1]["text"]
updates._error_message = "İndirme yarıda kaldı."; updates.changed.emit(); spin()
assert find("bannerUpdateNowBtn").property("text") == "Yeniden dene"
window.resize(760, 560); spin(0.5); shot("zorunlu-dar"); assert 0 <= card.property("x") and card.property("y") >= 0
release("mandatory", "9.3.0", offline=True, update_available=False, mandatory_verified=False); assert not notice.property("blocking")
backend.close(); app.processEvents(); print("tamam", flush=True); os._exit(0)
'''


class MissingOpensslTests(unittest.TestCase):
    def test_without_openssl_the_update_is_refused_and_the_real_reason_is_said(self):
        from unittest import mock
        from yaver_linux import release_trust_root as root
        with mock.patch.object(root, "find_openssl", side_effect=RuntimeError("yok")):
            ok, why = root.verify_manifest_signature(b'{"version": "9"}', b"x", trusted_keys={"a": "pem"})
        self.assertFalse(ok)
        self.assertIn("openssl", why)
        self.assertNotIn("bozuk", why)


class UpdateNoticeTests(unittest.TestCase):
    def test_notice_in_the_real_window(self):
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "PYTHONPATH": str(ROOT / "src"),
               "YAVER_NO_DESKTOP_SIDE_EFFECTS": "1"}
        with tempfile.TemporaryDirectory() as home:
            run = subprocess.run([sys.executable, "-c", CODE, home], env=env, capture_output=True, text=True, timeout=100)
        self.assertIn("tamam", run.stdout, run.stderr[-3000:])
        self.assertNotIn("UpdateNotice.qml", run.stderr, run.stderr[-3000:])

    def test_a_declined_version_stays_declined_after_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            def manager():
                return au.AppUpdateManager(app_root=ROOT, state_dir=Path(folder))
            first = manager()
            first.skip_version("9.1.0")
            again = manager()
            self.assertTrue(again.is_deferred("9.1.0"))
            self.assertFalse(again.is_deferred("9.1.1"))
            info = au.AppReleaseInfo(current_version=again.current_version, available_version="9.1.0", update_available=True, signature_verified=True,
                                     checked_at=datetime.now(timezone.utc).isoformat())
            sent = []
            self.assertFalse(again.notify_available_update(info, send_fn=lambda *a, **k: sent.append(a) or True))
            self.assertEqual(sent, [])

    def test_summary_and_size_are_short(self):
        self.assertEqual(au.note_points("Tek cümlelik **not**."), ["Tek cümlelik not."])
        self.assertEqual(au.note_points(""), [])
        self.assertEqual([au.size_text(n) for n in (0, 45_000, 9_840_000)], ["", "45 KB", "9,8 MB"])


if __name__ == "__main__":
    unittest.main()
