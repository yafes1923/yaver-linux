"""2026-12-14 canlı: Yaver'in kendi zamanlayıcı kurulumu dört "Başlangıç öğesi eklendi; kaynağı
doğrulanamadı" uyarısı üretti (birim dosyası, atomik yazma geçici dosyası, `timers.target.wants`, keşif
işareti). Kök neden: gerçek zamanlı izleyici olayı oluşturulduğu anda değerlendiriyordu; Yaver dosyayı
yazıp içerik defterine kaydetmeden önce. Atfedilemeyen kullanıcı kalıcılık olayları kısa bir yerleşme
süresinden sonra dosyanın son içeriğiyle (SHA-256 defteri) doğrulanır; doğrulanamayan değişiklik yine
uyarı üretir ve şüpheli süreç atfedilebiliyorsa anında bildirilir."""
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yaver_linux.agent import realtime_guardian as rg


class PersistenceSettleTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.units = Path(td.name) / "systemd" / "user"
        self.units.mkdir(parents=True)
        self.ledger: dict[str, str] = {}
        self.findings: list = []
        self.g = rg.RealtimeGuardianMonitor(on_finding=self.findings.append, enable_process_watcher=False,
                                            managed_ledger_fn=lambda: dict(self.ledger))
        self.g._wd_map[3] = {"path": self.units, "category": "persistence", "tag": "systemd_user",
                             "label_tr": "Kullanıcı systemd birimleri", "is_dir": True}

    def _event(self, name, mask=rg.IN_CREATE, accessors=()):
        with mock.patch.object(rg, "find_accessors_for_path", return_value=list(accessors)):
            self.g._handle_inotify_event(3, mask, name)

    def _settle(self):
        with mock.patch.object(rg.time, "monotonic", return_value=rg.time.monotonic() + 60):
            self.g._process_pending_settle_checks()

    def _record(self, path: Path):
        self.ledger[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()

    def test_own_unit_created_then_recorded_is_not_alerted(self):
        unit = self.units / "yaver-zamanlayici.service"
        unit.write_text("")
        self._event(unit.name)                       # IN_CREATE before content/ledger exist
        unit.write_text("[Service]\nExecStart=/x/yaver --run-due-jobs\n")
        self._record(unit)
        self._settle()
        self.assertEqual(self.findings, [])

    def test_transient_atomic_temp_file_is_not_alerted(self):
        tmp = self.units / "tmplb951ri0"
        tmp.write_text("x")
        self._event(tmp.name)
        tmp.unlink()                                 # renamed into place by the writer
        self._settle()
        self.assertEqual(self.findings, [])

    def test_wants_dir_linking_only_verified_units_is_not_alerted(self):
        unit = self.units / "yaver-zamanlayici.timer"
        unit.write_text("[Timer]\n"); self._record(unit)
        wants = self.units / "timers.target.wants"
        wants.mkdir()
        self._event(wants.name, mask=rg.IN_CREATE | rg.IN_ISDIR)
        os.symlink(unit, wants / unit.name)
        self._settle()
        self.assertEqual(self.findings, [])

    def test_unrecorded_foreign_unit_still_alerts_after_settle(self):
        evil = self.units / "updater.service"
        evil.write_text("[Service]\nExecStart=/tmp/x\n")
        self._event(evil.name)
        self.assertEqual(self.findings, [], "deferred, not dropped")
        self._settle()
        self.assertEqual(len(self.findings), 1)
        self.assertEqual(self.findings[0]["rule_id"], "realtime_persistence_event")

    def test_ledger_listed_file_with_tampered_content_alerts(self):
        unit = self.units / "yaver-muhafiz.service"
        unit.write_text("[Service]\nExecStart=/x/yaver --guardian-daemon\n"); self._record(unit)
        unit.write_text("[Service]\nExecStart=/tmp/evil\n")
        self._event(unit.name, mask=rg.IN_CLOSE_WRITE)
        self._settle()
        self.assertEqual(len(self.findings), 1)

    def test_wants_link_to_unverified_unit_alerts(self):
        unit = self.units / "evil.timer"
        unit.write_text("[Timer]\n")
        wants = self.units / "timers.target.wants"
        wants.mkdir(); os.symlink(unit, wants / unit.name)
        self._event(wants.name, mask=rg.IN_CREATE | rg.IN_ISDIR)
        self._settle()
        self.assertEqual(len(self.findings), 1)


if __name__ == "__main__":
    unittest.main()
