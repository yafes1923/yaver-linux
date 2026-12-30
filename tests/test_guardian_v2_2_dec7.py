"""Tests for Guardian v2.2 hardening: separate counters, HMAC self-integrity, engine update trust/rollback, scan progress."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from yaver_linux.agent.guardian_feeds import (
    GuardianFeedManager,
    count_clamav_signatures,
)
from yaver_linux.venv_updater import (
    VenvComponentUpdater,
    assess_venv_compatibility,
    fetch_pypi_latest_release,
)


def _make_dummy_yara_x_wheel(wheel_dir: Path, version: str, *, broken: bool = False) -> Path:
    """Build a valid pure-Python test wheel named yara_x-<version>-py3-none-any.whl for isolated venv rollback tests."""
    whl = wheel_dir / f"yara_x-{version}-py3-none-any.whl"
    dist_info = f"yara_x-{version}.dist-info"
    if broken:
        mod_src = "raise ImportError('simulated broken yara_x engine build')\n"
    else:
        mod_src = (
            "class _Match:\n"
            "    def __init__(self, ident): self.identifier = ident\n"
            "class _Res:\n"
            "    def __init__(self, hits): self.matching_rules = hits\n"
            "class Compiler:\n"
            "    def __init__(self, **kw): self._src = ''\n"
            "    def add_source(self, s): self._src += s\n"
            "    def build(self): return self._src\n"
            "class Scanner:\n"
            "    def __init__(self, rules): self._rules = rules\n"
            "    def scan(self, data):\n"
            "        eicar = b'X5O!P%@AP[4\\\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'\n"
            "        return _Res([_Match('EICAR')] if eicar in data else [])\n"
        )
    metadata = f"Metadata-Version: 2.1\nName: yara-x\nVersion: {version}\n"
    wheel_meta = "Wheel-Version: 1.0\nGenerator: jarvis-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    with zipfile.ZipFile(whl, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("yara_x/__init__.py", mod_src)
        zf.writestr(f"{dist_info}/METADATA", metadata)
        zf.writestr(f"{dist_info}/WHEEL", wheel_meta)
        zf.writestr(f"{dist_info}/RECORD", "")
    return whl


class GuardianV22HardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis-g22-")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_clamav_cvd_header_counter_and_separate_ui_counters(self) -> None:
        cdb = self.root / "clamav"
        cdb.mkdir(parents=True)
        # Standard 512-byte ClamAV CVD header format
        main_hdr = b"ClamAV-VDB:07 Dec 2026 08-00 +0000:62:6647427:90:md5:dsig:builder:1796630400".ljust(512, b"\x00")
        daily_hdr = b"ClamAV-VDB:07 Dec 2026 12-00 +0000:27500:2071234:90:md5:dsig:builder:1796644800".ljust(512, b"\x00")
        (cdb / "main.cvd").write_bytes(main_hdr)
        (cdb / "daily.cld").write_bytes(daily_hdr)

        parsed = count_clamav_signatures([cdb])
        self.assertEqual(parsed["total"], 6647427 + 2071234)
        self.assertIn("main.cvd", parsed["files"])
        self.assertIn("daily.cld", parsed["files"])

        fm = GuardianFeedManager(self.root)
        # Override clamav dir cleanly
        fm.clamav_user_db_dir = lambda: cdb  # type: ignore[method-assign]
        st = fm.get_state_raw()
        st["feeds"]["yara_forge_core"] = {"version": "20261206", "count": 5075, "status": "ok"}
        st["feeds"]["arch_security"] = {"version": "2026-12-07", "count": 2444, "status": "ok"}
        st["feeds"]["cisa_kev"] = {"version": "2026.12.04", "count": 1814, "status": "ok"}
        (fm.current_dir / "yara_forge_core.yrx").write_bytes(b"yrx")
        (fm.current_dir / "cisa_kev.json").write_text(json.dumps({"cves": {"CVE-2026-0001": {}}}), encoding="utf-8")
        fm.state_file.write_text(json.dumps(st), encoding="utf-8")

        sigs = fm.signature_summary()
        self.assertEqual(sigs["clamav_signatures"], 6647427 + 2071234)
        self.assertEqual(sigs["malware_signatures"], 6647427 + 2071234 + sigs["builtin_rules"])
        self.assertEqual(sigs["yara_rules"], 5075)
        self.assertEqual(sigs["ioc_records"], 1)  # EICAR baseline
        self.assertEqual(sigs["cve_records"], 2444 + 1814)
        self.assertEqual(
            sigs["total_signatures"],
            sigs["malware_signatures"] + sigs["yara_rules"] + sigs["ioc_records"] + sigs["cve_records"],
        )

    def test_hmac_self_integrity_blocks_integrity_json_forgery_and_deletion(self) -> None:
        secret_key = secrets.token_bytes(32)
        fm = GuardianFeedManager(self.root, integrity_key_provider=lambda _create: secret_key)
        cfg_ok = {"enabled": True, "realtime_enabled": True}
        rec = fm.record_self_integrity(config_snapshot=cfg_ok)
        self.assertTrue(rec["hmac_protected"])
        self.assertEqual(rec["mac_scheme"], "hmac-sha256-keyring")

        chk_ok = fm.check_self_integrity(config_snapshot=cfg_ok)
        self.assertTrue(chk_ok["ok"])
        self.assertTrue(chk_ok["hmac_protected"])

        # 1. Attacker tampers with rules.json AND rewrites integrity.json hashes to match!
        rules_p = fm.current_dir / "rules.json"
        rules_p.write_text('{"patterns": [], "sha256_iocs": {}}', encoding="utf-8")
        mp = fm._integrity_manifest_path()
        forged = json.loads(mp.read_text(encoding="utf-8"))
        forged["files"][str(rules_p)] = hashlib.sha256(rules_p.read_bytes()).hexdigest()
        mp.write_text(json.dumps(forged), encoding="utf-8")
        chk_forge = fm.check_self_integrity(config_snapshot=cfg_ok)
        self.assertFalse(chk_forge["ok"])
        self.assertTrue(any("HMAC-SHA256" in t["reason"] for t in chk_forge["tampered"]))

        # 2. Attacker tries to downgrade mac_scheme to unauthenticated
        forged["mac_scheme"] = "sha256-local-unauthenticated"
        forged["mac_hmac_sha256"] = ""
        mp.write_text(json.dumps(forged), encoding="utf-8")
        chk_down = fm.check_self_integrity(config_snapshot=cfg_ok)
        self.assertFalse(chk_down["ok"])
        self.assertTrue(any("kaldırılmış" in t["reason"] for t in chk_down["tampered"]))

        # 3. Restore clean integrity, then tamper with Guardian config snapshot (e.g., disabled via SQLite)
        fm.record_self_integrity(config_snapshot=cfg_ok)
        chk_cfg = fm.check_self_integrity(config_snapshot={"enabled": False, "realtime_enabled": False})
        self.assertFalse(chk_cfg["ok"])
        self.assertTrue(any("ayarları" in t["reason"] for t in chk_cfg["tampered"]))

        # 4. Attacker weakens integrity.json permissions to world-readable
        os.chmod(mp, 0o644)
        chk_perm = fm.check_self_integrity(config_snapshot=cfg_ok)
        self.assertFalse(chk_perm["ok"])
        self.assertTrue(any("0600" in t["reason"] for t in chk_perm["tampered"]))

        # 5. Attacker deletes integrity.json completely
        mp.unlink()
        chk_del = fm.check_self_integrity(config_snapshot=cfg_ok)
        self.assertFalse(chk_del["ok"])
        self.assertTrue(any("silinmiş" in t["reason"] for t in chk_del["tampered"]))

    def test_engine_update_publisher_trust_compat_and_isolated_venv_rollback(self) -> None:
        # 1. Verify publisher anchor and Python ABI rejection without touching real .venv
        untrusted_meta = json.dumps({
            "info": {
                "version": "1.26.0",
                "requires_python": ">=3.10",
                "yanked": False,
                "project_urls": {"Homepage": "https://evil-mirror.example/yara-x"},
            },
            "urls": [],
        }).encode("utf-8")
        rel_bad = fetch_pypi_latest_release("yara-x", reader=lambda _u: untrusted_meta)
        self.assertFalse(rel_bad["publisher_verified"])

        trusted_meta = json.dumps({
            "info": {
                "version": "1.26.0",
                "requires_python": ">=3.99",
                "yanked": False,
                "project_urls": {"Repository": "https://github.com/VirusTotal/yara-x"},
            },
            "urls": [],
        }).encode("utf-8")
        rel_incompat = fetch_pypi_latest_release("yara-x", reader=lambda _u: trusted_meta)
        self.assertTrue(rel_incompat["publisher_verified"])
        # Create isolated venv first so compatibility check runs against a real venv (not system /usr/bin/python3)
        venv_dir = self.root / "iso-venv"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv_dir)], check=True, timeout=30)
        venv_py = venv_dir / "bin" / "python"

        compat_bad = assess_venv_compatibility(
            "yara-x", "1.25.0", "1.26.0", requires_python=rel_incompat["requires_python"],
            python_exe=venv_py,
        )
        self.assertFalse(compat_bad["auto_eligible"])
        self.assertEqual(compat_bad["tier"], "blocked_compat")

        # 2. Real isolated virtualenv transactional update + forced failure -> automatic rollback!
        wheels_dir = self.root / "wheels"
        wheels_dir.mkdir()
        whl_old = _make_dummy_yara_x_wheel(wheels_dir, "1.0.0", broken=False)
        whl_good = _make_dummy_yara_x_wheel(wheels_dir, "1.0.1", broken=False)
        whl_broken = _make_dummy_yara_x_wheel(wheels_dir, "1.0.2", broken=True)

        # Install 1.0.0 into isolated venv
        r_init = subprocess.run(
            [sys.executable, "-m", "pip", "--python", str(venv_py), "install", "--no-index", "--no-deps", str(whl_old)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(r_init.returncode, 0, r_init.stderr)

        fm = GuardianFeedManager(self.root)

        # 2a. Untrusted publisher blocked before touching venv
        res_untrusted = fm.update_guardian_engine(
            python_exe=venv_py,
            backup_root=self.root / "backups",
            pypi_reader=lambda _u: untrusted_meta,
            local_find_links=wheels_dir,
        )
        self.assertFalse(res_untrusted["ok"])
        self.assertEqual(res_untrusted["reason"], "untrusted_publisher")

        # 2b. Trusted 1.0.1 succeeds + passes real EICAR/benign smoke probe!
        good_meta = json.dumps({
            "info": {
                "version": "1.0.1",
                "requires_python": ">=3.10",
                "yanked": False,
                "project_urls": {"Homepage": "https://github.com/VirusTotal/yara-x"},
            },
            "urls": [],
        }).encode("utf-8")
        res_ok = fm.update_guardian_engine(
            python_exe=venv_py,
            backup_root=self.root / "backups",
            pypi_reader=lambda _u: good_meta,
            local_find_links=wheels_dir,
        )
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertEqual(res_ok["engine_update"]["status"], "updated")
        self.assertEqual(res_ok["engine_update"]["yara_x_version"], "1.0.1")

        # 2c. Broken 1.0.2 fails EICAR/import smoke probe -> AUTOMATIC ROLLBACK to 1.0.1!
        broken_meta = json.dumps({
            "info": {
                "version": "1.0.2",
                "requires_python": ">=3.10",
                "yanked": False,
                "project_urls": {"Homepage": "https://github.com/VirusTotal/yara-x"},
            },
            "urls": [],
        }).encode("utf-8")
        res_rb = fm.update_guardian_engine(
            python_exe=venv_py,
            backup_root=self.root / "backups",
            pypi_reader=lambda _u: broken_meta,
            local_find_links=wheels_dir,
        )
        self.assertFalse(res_rb["ok"])
        self.assertTrue(res_rb.get("rolled_back"))
        self.assertEqual(res_rb["engine_update"]["status"], "rolled_back")
        self.assertEqual(res_rb["engine_update"]["yara_x_version"], "1.0.1")

        # Confirm venv still cleanly executes yara_x 1.0.1 after rollback
        check_ver = subprocess.run(
            [str(venv_py), "-c", "import importlib.metadata as m, yara_x; print(m.version('yara-x'))"],
            capture_output=True, text=True, timeout=15, check=True,
        )
        self.assertEqual(check_ver.stdout.strip(), "1.0.1")

    def test_scan_progress_callback_avoids_full_on_changed_refresh(self) -> None:
        from yaver_linux.agent.guardian import GuardianService
        g = GuardianService(self.root / "actions")
        try:
            target_dir = self.root / "scan_target"
            target_dir.mkdir()
            for i in range(5):
                (target_dir / f"doc_{i}.txt").write_text(f"zararsiz belge {i}\n", encoding="utf-8")

            prog_events: list[dict] = []
            changed_calls = [0]
            g._on_scan_progress = lambda p: prog_events.append(p)
            g._on_changed = lambda: changed_calls.__setitem__(0, changed_calls[0] + 1)

            res = g.run_malware_scan("custom", custom_paths=[target_dir], use_worker=False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["scanned_files"], 5)
            # Progress updates went to lightweight _on_scan_progress, while _on_changed fired ONLY once at scan end!
            self.assertGreaterEqual(len(prog_events), 2)
            self.assertEqual(changed_calls[0], 1)
        finally:
            g.close()


if __name__ == "__main__":
    unittest.main()
