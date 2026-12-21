"""Çekirdek yama güncellemesi öğrenilmiş yöntemleri topluca yeniden doğrulamaya düşürmemeli."""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.learning import store as store_mod
from yaver_linux.learning.maintenance import LearningMaintenanceEngine
from yaver_linux.learning.store import LearningStore


def _legacy(release: str, desktop: str = "KDE", session: str = "wayland") -> str:
    return hashlib.sha256(f"Linux|{release}|{desktop}|{session}".encode()).hexdigest()[:12]


ENV = {"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland"}


class KernelPatchFingerprintTest(unittest.TestCase):
    def _store(self, td: str, release: str = "7.3.10-1-cachyos") -> LearningStore:
        with mock.patch.dict("os.environ", ENV), \
                mock.patch.object(store_mod.platform, "system", return_value="Linux"), \
                mock.patch.object(store_mod.platform, "release", return_value=release):
            return LearningStore(Path(td) / "learning" / "learning.sqlite3")

    def test_patch_update_matches_but_minor_desktop_session_change_do_not(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = self._store(td)
            try:
                self.assertTrue(st.os_fingerprint_matches(st.os_fingerprint))
                self.assertTrue(st.os_fingerprint_matches(_legacy("7.3.7")))
                self.assertTrue(st.os_fingerprint_matches(_legacy("7.3.10")))
                self.assertFalse(st.os_fingerprint_matches(_legacy("7.2.9")))
                self.assertFalse(st.os_fingerprint_matches(_legacy("7.3.7", desktop="GNOME")))
                self.assertFalse(st.os_fingerprint_matches(_legacy("7.3.7", session="x11")))
                self.assertFalse(st.os_fingerprint_matches(""))
            finally:
                st.close()

    def test_maintenance_restores_patch_only_flags_and_keeps_real_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            st = self._store(td)
            try:
                ids = []
                for i in range(3):
                    les = st.upsert_lesson(kind="working_method", scope_key=f"app:dolphin{i}",
                                           title_tr=f"Dolphin yöntemi {i}",
                                           lesson_tr=f"Dolphin penceresinde {i}. klasörü erişilebilirlik ağacıyla aç.")
                    self.assertTrue(les["ok"], les)
                    ids.append(les["id"])
                patch_fp, gnome_fp = _legacy("7.3.7"), _legacy("7.3.7", desktop="GNOME")
                with st._conn:
                    st._conn.execute("UPDATE learned_lessons SET os_fingerprint=?, validity_status='needs_revalidation' WHERE id=?", (patch_fp, ids[0]))
                    st._conn.execute("UPDATE learned_lessons SET os_fingerprint=?, validity_status='valid' WHERE id=?", (gnome_fp, ids[1]))
                    st._conn.execute("UPDATE learned_lessons SET os_fingerprint=?, validity_status='needs_revalidation', app_version_compat='dolphin:24.1' WHERE id=?", (patch_fp, ids[2]))
                LearningMaintenanceEngine(st)._check_disproven_and_revalidation(now_ts=1.0)
                vs = {r["id"]: r["validity_status"] for r in st._conn.execute("SELECT id, validity_status FROM learned_lessons")}
                self.assertEqual(vs[ids[0]], "valid")
                self.assertEqual(vs[ids[1]], "needs_revalidation")
                self.assertEqual(vs[ids[2]], "needs_revalidation")  # uygulama sürümü bilinmiyor: koru
            finally:
                st.close()


if __name__ == "__main__":
    unittest.main()
