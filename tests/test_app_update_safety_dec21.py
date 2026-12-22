"""Yaver Linux — uygulama güncelleme güvenliği uçtan uca senaryoları (2026-12-21).

Her senaryo geçici dizinde sahte bir ``app_root`` ve testte üretilen geçici Ed25519
anahtarıyla, yerel döngü adresindeki (127.0.0.1) test sunucusu üzerinden koşar.
Gerçek kullanıcı ``.runtime`` verisine, gerçek üretim anahtarına veya ağa dokunulmaz.
"""
from __future__ import annotations

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (REPO_ROOT / "src", REPO_ROOT / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from yaver_linux import app_updates as au  # noqa: E402
from yaver_linux.app_updates import (  # noqa: E402
    AppUpdateManager,
    MANIFEST_ASSET_NAME,
    MANIFEST_SIG_ASSET_NAME,
    WHEEL_INSTALL_GUIDANCE_TR,
)
from yaver_linux.release_trust_root import generate_ed25519_keypair  # noqa: E402
from prepare_release import prepare_release_bundle  # noqa: E402

USER_DATA = {
    ".runtime/preferences.json": b'{"theme":"obsidian","addressName":"Deneme"}\n',
    ".runtime/accounts/accounts.json": b'{"provider":"test","token_ref":"keyring"}\n',
    ".runtime/learning/learning.sqlite3": b"SQLITE-LEARNING-PRESERVED",
    ".runtime/conversations.sqlite3": b"SQLITE-CHAT-PRESERVED",
}


def _make_app_tree(root: Path, version: str, *, init_extra: str = "", extra_files: dict[str, str] | None = None) -> Path:
    pkg = root / "src" / "yaver_linux"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text(f'"""Mini Yaver."""\n__version__ = "{version}"\n{init_extra}', encoding="utf-8")
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "yaver-linux"\nversion = "{version}"\ndependencies = ["PySide6>=6.8,<7"]\n',
        encoding="utf-8",
    )
    for rel, text in (extra_files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def _add_user_data(root: Path) -> None:
    for rel, data in USER_DATA.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(data)


def _snapshot(root: Path) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            out[p.relative_to(root).as_posix()] = p.read_bytes()
    return out


class _QuietHandler(SimpleHTTPRequestHandler):
    truncate_archives = False

    def log_message(self, format, *args):  # noqa: A002
        return

    def do_GET(self):  # noqa: N802
        if self.truncate_archives and self.path.endswith(".tar.gz"):
            data = (Path(self.directory) / self.path.lstrip("/")).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data[: len(data) // 2])  # bağlantı yarıda kesilir
            self.wfile.flush()
            self.close_connection = True
            return
        super().do_GET()


class _Server:
    def __init__(self, directory: Path, *, truncate: bool = False) -> None:
        handler_cls = type("H", (_QuietHandler,), {"truncate_archives": truncate})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), lambda *a, **k: handler_cls(*a, directory=str(directory), **k))
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "_Server":
        self.thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class AppUpdateSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="yaver-upd-safety-")
        self.base = Path(self._td.name)
        self.app = _make_app_tree(self.base / "app", "0.1.0")
        _add_user_data(self.app)
        self.priv, pub = generate_ed25519_keypair(
            self.base / "keys" / "priv.pem", self.base / "keys" / "pub.pem", repo_root=self.app
        )
        self.pub_pem = pub.read_text(encoding="utf-8")
        self.pub = pub
        self.serve = self.base / "serve"
        self.serve.mkdir()

    def tearDown(self) -> None:
        self._td.cleanup()

    # -- yardımcılar -------------------------------------------------------
    def _release(self, srv_base: str, *, src_tree: Path | None = None, version: str = "0.2.0",
                 notes: str = "• Daha hızlı açılış\n• Türkçe ses iyileştirmeleri", priv: Path | None = None,
                 valid_days: int = 0) -> dict:
        if src_tree is None:
            src_tree = _make_app_tree(self.base / f"rel-{version}", version)
        bundle = prepare_release_bundle(
            repo_root=src_tree, version=version, level="normal", notes_tr=notes,
            private_key_path=priv or self.priv, public_key_path=None, output_dir=self.serve,
            key_id="test-key", base_download_url=srv_base, allow_empty_trust_root=True,
            valid_days=valid_days,
        )
        names = [Path(bundle["archive"]).name, MANIFEST_ASSET_NAME, MANIFEST_SIG_ASSET_NAME, Path(bundle["sbom"]).name]
        (self.serve / "latest.json").write_text(json.dumps({
            "tag_name": f"v{version}", "draft": False, "prerelease": False,
            "html_url": f"{srv_base}/releases/tag/v{version}", "published_at": "2026-12-21T10:00:00Z",
            "body": "GitHub gövde metni",
            "assets": [{"name": n, "browser_download_url": f"{srv_base}/{n}"} for n in names],
        }), encoding="utf-8")
        return bundle

    def _mgr(self, srv_base: str, **kw) -> AppUpdateManager:
        params = dict(
            app_root=self.app, state_dir=self.base / "state", release_api_url=f"{srv_base}/latest.json",
            trusted_public_keys={"test-key": self.pub_pem}, allow_local_test_urls=True, run_kur_sh=False,
        )
        params.update(kw)
        return AppUpdateManager(**params)

    def _assert_user_data_intact(self) -> None:
        for rel, data in USER_DATA.items():
            self.assertEqual((self.app / rel).read_bytes(), data, rel)

    # -- senaryolar --------------------------------------------------------
    def test_notification_turkish_notes_and_no_install_without_consent(self) -> None:
        with _Server(self.serve) as srv:
            self._release(srv.base)
            before = _snapshot(self.app)
            downloads: list[str] = []
            mgr = self._mgr(srv.base, download_file_fn=lambda url, *a, **k: downloads.append(url) or 0)
            info = mgr.check_for_updates()
        self.assertTrue(info.update_available)
        self.assertTrue(info.signature_verified)
        self.assertEqual(info.available_version, "0.2.0")
        self.assertIn("Türkçe ses iyileştirmeleri", info.notes_tr)  # imzalı manifestodaki Türkçe not
        self.assertEqual(info.level_label_tr, "Normal Güncelleme")
        # Bildirim kurulum DEĞİLDİR: hiçbir indirme, yedek veya dosya değişikliği yok.
        self.assertEqual(downloads, [])
        self.assertEqual(_snapshot(self.app), before)
        self.assertFalse(mgr.has_rollback_backup())

    def test_app_update_is_separate_from_system_pacman_updates(self) -> None:
        source = Path(au.__file__).read_text(encoding="utf-8")
        code_lines = [ln for ln in source.splitlines() if not ln.strip().startswith(("#", "-", '"', "'"))]
        self.assertFalse(any("pacman" in ln or "checkupdates" in ln or "pkexec" in ln for ln in code_lines))
        calls: list[list[str]] = []
        real_run = subprocess.run

        def _spy(cmd, *a, **k):
            calls.append([str(c) for c in cmd])
            return real_run(cmd, *a, **k)

        with _Server(self.serve) as srv:
            self._release(srv.base)
            mgr = self._mgr(srv.base)
            info = mgr.check_for_updates()
            with mock.patch.object(au.subprocess, "run", side_effect=_spy):
                res = mgr.install_update(info)
        self.assertTrue(res.ok, res.error)
        flat = " ".join(" ".join(c) for c in calls)
        self.assertNotIn("pacman", flat)
        self.assertNotIn("pkexec", flat)
        self.assertNotIn("sudo", flat)

    def test_success_creates_backup_and_preserves_runtime_user_data(self) -> None:
        with _Server(self.serve) as srv:
            self._release(srv.base)
            mgr = self._mgr(srv.base)
            res = mgr.install_update(mgr.check_for_updates())
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.old_version, "0.1.0")
        self.assertIn('"0.2.0"', (self.app / "src/yaver_linux/__init__.py").read_text(encoding="utf-8"))
        self._assert_user_data_intact()
        backup = Path(res.backup_dir)
        meta = json.loads((backup / "backup-meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["previous_version"], "0.1.0")
        self.assertIn("src", meta["entries"])
        self.assertFalse((backup / "files" / ".runtime").exists())
        self.assertIn('"0.1.0"', (backup / "files/src/yaver_linux/__init__.py").read_text(encoding="utf-8"))
        self.assertFalse(any(p.name.endswith(".part") for p in self.app.rglob("*")))

    def test_a_foreign_address_is_not_even_asked(self) -> None:
        """A redirect to a host that is not on the list is refused before the request goes there, not after."""
        asked = []

        class Elsewhere(_QuietHandler):
            def do_GET(self) -> None:
                asked.append(self.path)
                self.send_response(302)
                self.send_header("Location", home)
                self.end_headers()
        with _Server(self.serve) as srv:
            home = f"{srv.base}/latest.json"
            (self.serve / "latest.json").write_text("{}", encoding="utf-8")
            other = ThreadingHTTPServer(("127.0.0.2", 0), lambda *a, **k: Elsewhere(*a, directory=str(self.serve), **k))
            threading.Thread(target=other.serve_forever, daemon=True).start()
            self.addCleanup(other.server_close)
            self.addCleanup(other.shutdown)
            there = f"http://127.0.0.2:{other.server_address[1]}/x"
            hop = ThreadingHTTPServer(("127.0.0.1", 0), type("Hop", (_QuietHandler,), {"do_GET": lambda s: (
                s.send_response(302), s.send_header("Location", there), s.end_headers())}))
            threading.Thread(target=hop.serve_forever, daemon=True).start()
            self.addCleanup(hop.server_close)
            self.addCleanup(hop.shutdown)
            start = f"http://127.0.0.1:{hop.server_address[1]}/a"
            with self.assertRaises(ValueError):
                au._default_fetch_bytes(start, allow_local_test_urls=True)
            with self.assertRaises(ValueError):
                au._default_download_file(start, self.base / "indir", allow_local_test_urls=True)
        self.assertEqual(asked, [])

    def test_a_version_that_became_old_while_waiting_is_not_installed(self) -> None:
        with _Server(self.serve) as srv:
            self._release(srv.base)
            mgr = self._mgr(srv.base)
            info, out = mgr.check_for_updates(), []
            waits = threading.Event()
            real = mgr.self_update_support
            mgr.self_update_support = lambda: (waits.set(), real())[1]
            with mgr._lock:  # another update is being installed
                second = threading.Thread(target=lambda: out.append(mgr.install_update(info)))
                second.start()
                self.assertTrue(waits.wait(5))
                time.sleep(.3)
                mgr.current_version = "0.3.0"
            second.join(30)
        self.assertFalse(out[0].ok)
        self.assertIn('"0.1.0"', (self.app / "src/yaver_linux/__init__.py").read_text(encoding="utf-8"))
    def test_expired_manifest_is_refused_on_check_and_before_install(self) -> None:
        for days, accepted in ((30, True), (-1, False)):
            with _Server(self.serve) as srv:
                self._release(srv.base, valid_days=days)
                info = self._mgr(srv.base).check_for_updates()
            self.assertEqual(info.update_available, accepted, info.error)
        self.assertIn("süresi", info.error)
        with _Server(self.serve) as srv:
            self._release(srv.base, valid_days=30)
            mgr = self._mgr(srv.base)
            info = mgr.check_for_updates()
            with mock.patch.object(au, "manifest_expired", return_value=True):
                res = mgr.install_update(info)
        self.assertFalse(res.ok)
        self.assertIn("süresi", res.error)
        self.assertIn('"0.1.0"', (self.app / "src/yaver_linux/__init__.py").read_text(encoding="utf-8"))
        for bad in ("yarın", 5, None, "", "2030-01-01T00:00:00"):
            self.assertTrue(au.manifest_expired({"expires_at": bad}), bad)
        self.assertFalse(au.manifest_expired({}))  # releases signed before the field existed

    def test_sha256_mismatch_never_installs(self) -> None:
        with _Server(self.serve) as srv:
            bundle = self._release(srv.base)
            mgr = self._mgr(srv.base)
            info = mgr.check_for_updates()
            before = _snapshot(self.app)
            archive = Path(bundle["archive"])
            data = bytearray(archive.read_bytes())
            data[len(data) // 2] ^= 0xFF  # aynı ad ve boyut, tek bayt bozuk
            archive.write_bytes(bytes(data))
            res = mgr.install_update(info)
        self.assertFalse(res.ok)
        self.assertIn("SHA-256", res.error)
        self.assertFalse(res.rolled_back)
        self.assertEqual(_snapshot(self.app), before)
        self.assertFalse(mgr.has_rollback_backup())

    def test_untrusted_or_invalid_signature_rejected(self) -> None:
        other_priv, _ = generate_ed25519_keypair(
            self.base / "keys2" / "priv.pem", self.base / "keys2" / "pub.pem", repo_root=self.app
        )
        with _Server(self.serve) as srv:
            self._release(srv.base, priv=other_priv)  # güvenilmeyen anahtarla imzalı
            mgr = self._mgr(srv.base)
            info = mgr.check_for_updates()
            self.assertFalse(info.update_available)
            self.assertFalse(info.signature_verified)
            self.assertIn("imza", info.error.lower())
            # Bozuk imza (geçerli base64, yanlış bayt)
            self._release(srv.base)
            (self.serve / MANIFEST_SIG_ASSET_NAME).write_text("QUJDREVGR0g=\n", encoding="ascii")
            info2 = mgr.check_for_updates()
            self.assertFalse(info2.signature_verified)
            # Elle "doğrulandı" işaretlenmiş sahte bilgi de kurulamaz.
            forged = au.AppReleaseInfo(
                current_version="0.1.0", available_version="0.2.0", update_available=True,
                signature_verified=True, archive_name="yaver-linux-0.2.0.tar.gz",
                archive_url=f"{srv.base}/yaver-linux-0.2.0.tar.gz", archive_sha256="0" * 64,
                manifest_url=f"{srv.base}/{MANIFEST_ASSET_NAME}", signature_url=f"{srv.base}/{MANIFEST_SIG_ASSET_NAME}",
            )
            before = _snapshot(self.app)
            res = mgr.install_update(forged)
        self.assertFalse(res.ok)
        self.assertIn("imza", res.error.lower())
        self.assertEqual(_snapshot(self.app), before)

    def test_tampered_state_sha_rejected_by_install_time_reverification(self) -> None:
        with _Server(self.serve) as srv:
            bundle = self._release(srv.base)
            mgr = self._mgr(srv.base)
            info = mgr.check_for_updates()
            evil_tree = _make_app_tree(self.base / "evil", "0.2.0", init_extra="EVIL = True\n")
            from prepare_release import build_release_archive
            from yaver_linux.release_trust_root import sha256_file
            build_release_archive(evil_tree, "0.2.0", Path(bundle["archive"]))
            info.archive_sha256 = sha256_file(Path(bundle["archive"]))  # durum dosyası kurcalanmış gibi
            before = _snapshot(self.app)
            res = mgr.install_update(info)
        self.assertFalse(res.ok)
        self.assertIn("imzalı manifestoyla uyuşmuyor", res.error)
        self.assertEqual(_snapshot(self.app), before)

    def test_unsafe_archive_name_in_signed_manifest_rejected(self) -> None:
        with _Server(self.serve) as srv:
            self._release(srv.base)
            manifest = json.loads((self.serve / MANIFEST_ASSET_NAME).read_text(encoding="utf-8"))
            manifest["archive"]["filename"] = "../../evil.tar.gz"
            from yaver_linux.release_trust_root import canonical_manifest_bytes, sign_ed25519_bytes
            import base64
            raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            (self.serve / MANIFEST_ASSET_NAME).write_bytes(raw)
            sig = sign_ed25519_bytes(canonical_manifest_bytes(manifest), self.priv)
            (self.serve / MANIFEST_SIG_ASSET_NAME).write_text(base64.b64encode(sig).decode() + "\n", encoding="ascii")
            latest = json.loads((self.serve / "latest.json").read_text(encoding="utf-8"))
            latest["assets"].append({"name": "../../evil.tar.gz", "browser_download_url": f"{srv.base}/x.tar.gz"})
            (self.serve / "latest.json").write_text(json.dumps(latest), encoding="utf-8")
            info = self._mgr(srv.base).check_for_updates()
        self.assertFalse(info.update_available)

    def test_network_cut_during_download_keeps_current_app(self) -> None:
        with _Server(self.serve, truncate=True) as srv:
            self._release(srv.base)
            mgr = self._mgr(srv.base)
            info = mgr.check_for_updates()
            before = _snapshot(self.app)
            res = mgr.install_update(info)  # sunucu arşivi yarıda keser
        self.assertFalse(res.ok)
        self.assertFalse(res.rolled_back)
        self.assertEqual(_snapshot(self.app), before)
        self.assertFalse(mgr.has_rollback_backup())

        # Sahte indirme: yarım veri yazıp bağlantı hatası verir.
        def _partial(url, dest, **_k):
            Path(dest).write_bytes(b"\x1f\x8b yarim")
            raise ConnectionResetError("bağlantı koptu")

        with _Server(self.serve) as srv:
            self._release(srv.base)
            mgr2 = self._mgr(srv.base, download_file_fn=_partial, state_dir=self.base / "state2")
            res2 = mgr2.install_update(mgr2.check_for_updates())
        self.assertFalse(res2.ok)
        self.assertIn("bağlantı koptu", res2.error)
        self.assertEqual(_snapshot(self.app), before)

        # Sahte indirme: hata vermeden eksik bayt döndürür (boyut denetimi yakalar).
        def _short(url, dest, **_k):
            Path(dest).write_bytes(b"\x1f\x8b kisa")
            return 7

        with _Server(self.serve) as srv:
            self._release(srv.base)
            mgr3 = self._mgr(srv.base, download_file_fn=_short, state_dir=self.base / "state3")
            res3 = mgr3.install_update(mgr3.check_for_updates())
        self.assertFalse(res3.ok)
        self.assertIn("yarım", res3.error)
        self.assertEqual(_snapshot(self.app), before)

    def test_offline_check_does_not_touch_app(self) -> None:
        before = _snapshot(self.app)
        mgr = self._mgr("http://127.0.0.1:9")  # kapalı port
        info = mgr.check_for_updates(timeout=2.0)
        self.assertTrue(info.offline)
        self.assertFalse(info.update_available)
        self.assertFalse(mgr.is_mandatory_restriction_active)
        self.assertEqual(_snapshot(self.app), before)

    def test_failed_import_verification_auto_rolls_back(self) -> None:
        broken = _make_app_tree(
            self.base / "broken", "0.2.0",
            init_extra='raise RuntimeError("bozuk sürüm")\n',
            extra_files={"CHANGELOG.md": "# yeni dosya\n"},
        )
        before = _snapshot(self.app)
        with _Server(self.serve) as srv:
            self._release(srv.base, src_tree=broken)
            mgr = self._mgr(srv.base)  # gerçek import doğrulaması (post_install_hook yok)
            res = mgr.install_update(mgr.check_for_updates())
        self.assertFalse(res.ok)
        self.assertTrue(res.rolled_back, res.error)
        self.assertIn("doğrulaması başarısız", res.error)
        self.assertEqual(_snapshot(self.app), before)  # yeni eklenen CHANGELOG.md de kaldırıldı
        self.assertEqual(mgr.current_version, "0.1.0")

    def test_partial_apply_failure_rolls_back(self) -> None:
        before = _snapshot(self.app)
        with _Server(self.serve) as srv:
            self._release(srv.base)
            mgr = self._mgr(srv.base)
            info = mgr.check_for_updates()
            real_apply = mgr._apply_extracted_tree

            def _half(staged_root):
                real_apply(staged_root)  # src değiştirildi…
                raise OSError("disk dolu")  # …ardından kurulum yarıda kaldı

            with mock.patch.object(mgr, "_apply_extracted_tree", side_effect=_half):
                res = mgr.install_update(info)
        self.assertFalse(res.ok)
        self.assertTrue(res.rolled_back, res.error)
        self.assertEqual(_snapshot(self.app), before)

    def test_wheel_install_refuses_with_turkish_guidance(self) -> None:
        with _Server(self.serve) as srv:
            self._release(srv.base)
            # 1) Wheel veri kökü: kaynak ağacı yok
            data_root = self.base / "xdg-data" / "yaver-linux"
            (data_root / ".runtime").mkdir(parents=True)
            (data_root / ".runtime" / "preferences.json").write_text("{}", encoding="utf-8")
            # Kaynak ağacı olmayan kurulumda sürüm çalışan paketten gelir; sınama yayımlanan sürüme bağlı kalmasın.
            with mock.patch.object(au, "APP_VERSION", "0.1.0"):
                mgr = self._mgr(srv.base, app_root=data_root)
            info = mgr.check_for_updates()
            self.assertTrue(info.update_available)  # bildirim yine gösterilir
            before = _snapshot(data_root)
            res = mgr.install_update(info)
            self.assertFalse(res.ok)
            self.assertIn("pip", res.error)
            self.assertIn("site-packages", res.error)
            self.assertEqual(_snapshot(data_root), before)
            self.assertEqual(mgr.self_update_support(), (False, WHEEL_INSTALL_GUIDANCE_TR))
            # 2) site-packages altındaki ağaç kaynak düzenine benzese bile reddedilir
            sp = _make_app_tree(self.base / "venv/lib/python3.12/site-packages/fake", "0.1.0")
            mgr2 = self._mgr(srv.base, app_root=sp, state_dir=self.base / "state-sp")
            res2 = mgr2.install_update(mgr2.check_for_updates())
            self.assertFalse(res2.ok)
            self.assertIn("pip", res2.error)
        # 3) Varsayılan kök + kaynak deposu değil (wheel) → desteklenmez
        with mock.patch.dict(os.environ, {"YAVER_HOME": ""}), mock.patch.object(au, "is_source_checkout", return_value=False), \
                mock.patch.object(au, "project_root", return_value=self.app):
            mgr3 = AppUpdateManager(state_dir=self.base / "state-default", run_kur_sh=False)
            self.assertFalse(mgr3.self_update_support()[0])
        # Kaynak deposu (sahte app_root) desteklenir
        self.assertTrue(self._mgr("http://127.0.0.1:9").self_update_support()[0])

    def test_bridge_start_update_requires_click_and_respects_wheel_guard(self) -> None:
        try:
            from PySide6.QtCore import QCoreApplication
            from yaver_linux.app_update_bridge import AppUpdateBridge
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"PySide6 yok: {exc}")
        _app = QCoreApplication.instance() or QCoreApplication([])
        data_root = self.base / "wheel-root"
        data_root.mkdir()
        mgr = self._mgr("http://127.0.0.1:9", app_root=data_root)
        mgr.install_update = mock.MagicMock(name="install_update")
        bridge = AppUpdateBridge(mgr)
        bridge._info = au.AppReleaseInfo(available_version="0.2.0", update_available=True, signature_verified=True)
        bridge._on_check_finished(bridge._info)
        mgr.install_update.assert_not_called()  # bildirim kendiliğinden kurmaz
        self.assertFalse(bridge.selfUpdateSupported)
        bridge.startUpdate()  # kullanıcı tıklasa bile wheel kurulumunda engellenir
        mgr.install_update.assert_not_called()
        self.assertIn("pip", bridge.errorMessage)
        bridge.close()


if __name__ == "__main__":
    unittest.main()
