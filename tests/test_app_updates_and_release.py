"""Yaver Linux — Uygulama güncelleme sistemi ve sürüm yayınlama altyapısı testleri."""
from __future__ import annotations

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))

from yaver_linux.app_updates import (
    AppUpdateManager,
    MANIFEST_ASSET_NAME,
    MANIFEST_SIG_ASSET_NAME,
    is_newer_stable,
    parse_semver,
)
from yaver_linux.release_trust_root import (
    generate_ed25519_keypair,
    verify_manifest_signature,
)
from prepare_release import build_cyclonedx_sbom, prepare_release_bundle


def _make_mini_app_tree(root: Path, version: str = "0.1.0") -> Path:
    (root / "src" / "yaver_linux").mkdir(parents=True, exist_ok=True)
    (root / "src" / "yaver_linux" / "__init__.py").write_text(
        f'"""Mini Yaver."""\n__version__ = "{version}"\n',
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "yaver-linux"\nversion = "{version}"\ndependencies = ["PySide6>=6.8,<7"]\n',
        encoding="utf-8",
    )
    # Protected user data that MUST survive update & rollback untouched
    (root / ".runtime").mkdir(exist_ok=True, mode=0o700)
    (root / ".runtime" / "preferences.json").write_text('{"theme":"obsidian","addressName":"TestUser"}\n', encoding="utf-8")
    (root / ".runtime" / "memory.sqlite3").write_bytes(b"SQLITE-USER-MEMORY-PRESERVED")
    return root


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        return


class _LocalReleaseServer:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        handler = lambda *a, **kw: _QuietHandler(*a, directory=str(directory), **kw)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> "_LocalReleaseServer":
        self.thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class AppUpdatesAndReleaseTests(unittest.TestCase):
    def test_semver_parsing_and_stable_only_comparison(self) -> None:
        self.assertEqual(parse_semver("0.1.0"), (0, 1, 0, ""))
        self.assertEqual(parse_semver("v1.2.3"), (1, 2, 3, ""))
        self.assertTrue(is_newer_stable("0.2.0", "0.1.0"))
        self.assertTrue(is_newer_stable("1.0.0", "0.9.9"))
        self.assertFalse(is_newer_stable("0.1.0", "0.1.0"))
        self.assertFalse(is_newer_stable("0.2.0-beta.1", "0.1.0"))
        self.assertFalse(is_newer_stable("0.2.0-rc1", "0.1.0"))

    def test_private_key_inside_repo_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_repo = Path(td) / "repo"
            fake_repo.mkdir()
            with self.assertRaises(ValueError):
                generate_ed25519_keypair(
                    fake_repo / "private.pem",
                    Path(td) / "public.pem",
                    repo_root=fake_repo,
                )

    def test_full_isolated_release_update_rollback_and_user_data_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            keys_dir = base / "keys"
            priv, pub = generate_ed25519_keypair(
                keys_dir / "priv.pem",
                keys_dir / "pub.pem",
                repo_root=base / "app",
            )
            pub_pem = pub.read_text(encoding="utf-8")

            app_root = _make_mini_app_tree(base / "app", "0.1.0")
            state_dir = base / "state"
            serve_dir = base / "serve"
            serve_dir.mkdir()

            with _LocalReleaseServer(serve_dir) as srv:
                bundle = prepare_release_bundle(
                    repo_root=app_root,
                    version="0.2.0",
                    level="important",
                    notes_tr="• Yeni doğal ses motoru\n• Gelişmiş kararlılık",
                    private_key_path=priv,
                    public_key_path=pub,
                    output_dir=serve_dir,
                    key_id="test-key-1",
                    base_download_url=srv.base_url,
                    allow_empty_trust_root=True,
                )
                # Verify CycloneDX SBOM structure
                sbom = json.loads(Path(bundle["sbom"]).read_text(encoding="utf-8"))
                self.assertEqual(sbom["bomFormat"], "CycloneDX")
                self.assertEqual(sbom["specVersion"], "1.5")
                self.assertEqual(sbom["metadata"]["component"]["version"], "0.2.0")

                # Mock GitHub /releases/latest JSON served over local loopback
                latest_json = {
                    "tag_name": "v0.2.0",
                    "draft": False,
                    "prerelease": False,
                    "html_url": f"{srv.base_url}/releases/tag/v0.2.0",
                    "published_at": "2026-12-14T19:50:00Z",
                    "body": "Türkçe sürüm notları",
                    "assets": [
                        {"name": Path(bundle["archive"]).name, "browser_download_url": f"{srv.base_url}/{Path(bundle['archive']).name}"},
                        {"name": MANIFEST_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_ASSET_NAME}"},
                        {"name": MANIFEST_SIG_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_SIG_ASSET_NAME}"},
                        {"name": Path(bundle["sbom"]).name, "browser_download_url": f"{srv.base_url}/{Path(bundle['sbom']).name}"},
                    ],
                }
                (serve_dir / "latest.json").write_text(json.dumps(latest_json), encoding="utf-8")

                mgr = AppUpdateManager(
                    app_root=app_root,
                    state_dir=state_dir,
                    release_api_url=f"{srv.base_url}/latest.json",
                    trusted_public_keys={"test-key-1": pub_pem},
                    allow_local_test_urls=True,
                    run_kur_sh=False,
                )

                info = mgr.check_for_updates()
                self.assertTrue(info.update_available)
                self.assertTrue(info.signature_verified)
                self.assertEqual(info.available_version, "0.2.0")
                self.assertEqual(info.level, "important")
                self.assertFalse(mgr.is_mandatory_restriction_active)

                # Active task MUST block update start
                blocked = mgr.install_update(info, active_task_check=lambda: True)
                self.assertFalse(blocked.ok)
                self.assertIn("Aktif görev", blocked.error)

                # One-click update succeeds with progress callbacks
                progress_events: list[tuple[float, str]] = []
                res = mgr.install_update(info, progress_cb=lambda p, m: progress_events.append((p, m)))
                self.assertTrue(res.ok, res.error)
                self.assertEqual(res.new_version, "0.2.0")
                self.assertTrue(res.restart_required)
                self.assertGreaterEqual(len(progress_events), 5)
                self.assertIn('__version__ = "0.2.0"', (app_root / "src" / "yaver_linux" / "__init__.py").read_text(encoding="utf-8"))
                # User data completely untouched!
                self.assertEqual((app_root / ".runtime" / "memory.sqlite3").read_bytes(), b"SQLITE-USER-MEMORY-PRESERVED")
                self.assertIn("TestUser", (app_root / ".runtime" / "preferences.json").read_text(encoding="utf-8"))

                # Manual rollback back to 0.1.0 works and keeps user data
                rb = mgr.rollback_last_update()
                self.assertTrue(rb.ok, rb.error)
                self.assertEqual(rb.new_version, "0.1.0")
                self.assertIn('__version__ = "0.1.0"', (app_root / "src" / "yaver_linux" / "__init__.py").read_text(encoding="utf-8"))
                self.assertEqual((app_root / ".runtime" / "memory.sqlite3").read_bytes(), b"SQLITE-USER-MEMORY-PRESERVED")

    def test_corrupted_signature_and_tampered_mandatory_rejected_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            priv, pub = generate_ed25519_keypair(base / "k" / "priv.pem", base / "k" / "pub.pem")
            pub_pem = pub.read_text(encoding="utf-8")
            app_root = _make_mini_app_tree(base / "app", "0.1.0")
            serve_dir = base / "serve"
            serve_dir.mkdir()

            with _LocalReleaseServer(serve_dir) as srv:
                bundle = prepare_release_bundle(
                    repo_root=app_root,
                    version="0.3.0",
                    level="mandatory",
                    notes_tr="Kritik güvenlik güncellemesi",
                    private_key_path=priv,
                    public_key_path=pub,
                    output_dir=serve_dir,
                    key_id="test-key-1",
                    base_download_url=srv.base_url,
                    allow_empty_trust_root=True,
                )
                # Tamper the signature!
                (serve_dir / MANIFEST_SIG_ASSET_NAME).write_text("AAAA" * 22 + "\n", encoding="ascii")
                latest_json = {
                    "tag_name": "v0.3.0",
                    "draft": False,
                    "prerelease": False,
                    "html_url": f"{srv.base_url}/releases/tag/v0.3.0",
                    "assets": [
                        {"name": Path(bundle["archive"]).name, "browser_download_url": f"{srv.base_url}/{Path(bundle['archive']).name}"},
                        {"name": MANIFEST_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_ASSET_NAME}"},
                        {"name": MANIFEST_SIG_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_SIG_ASSET_NAME}"},
                    ],
                }
                (serve_dir / "latest.json").write_text(json.dumps(latest_json), encoding="utf-8")

                mgr = AppUpdateManager(
                    app_root=app_root,
                    state_dir=base / "state",
                    release_api_url=f"{srv.base_url}/latest.json",
                    trusted_public_keys={"test-key-1": pub_pem},
                    allow_local_test_urls=True,
                    run_kur_sh=False,
                )
                info = mgr.check_for_updates()
                self.assertFalse(info.signature_verified)
                self.assertFalse(info.update_available)
                self.assertFalse(info.mandatory_verified)
                self.assertFalse(mgr.is_mandatory_restriction_active)
                res = mgr.install_update(info)
                self.assertFalse(res.ok)

    def test_failed_install_and_interrupted_update_auto_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            priv, pub = generate_ed25519_keypair(base / "k" / "priv.pem", base / "k" / "pub.pem")
            pub_pem = pub.read_text(encoding="utf-8")
            app_root = _make_mini_app_tree(base / "app", "0.1.0")
            serve_dir = base / "serve"
            serve_dir.mkdir()

            with _LocalReleaseServer(serve_dir) as srv:
                bundle = prepare_release_bundle(
                    repo_root=app_root,
                    version="0.2.5",
                    level="mandatory",
                    notes_tr="Zorunlu yama",
                    private_key_path=priv,
                    public_key_path=pub,
                    output_dir=serve_dir,
                    key_id="test-key-1",
                    base_download_url=srv.base_url,
                    allow_empty_trust_root=True,
                )
                latest_json = {
                    "tag_name": "v0.2.5",
                    "draft": False,
                    "prerelease": False,
                    "html_url": f"{srv.base_url}/releases/tag/v0.2.5",
                    "assets": [
                        {"name": Path(bundle["archive"]).name, "browser_download_url": f"{srv.base_url}/{Path(bundle['archive']).name}"},
                        {"name": MANIFEST_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_ASSET_NAME}"},
                        {"name": MANIFEST_SIG_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_SIG_ASSET_NAME}"},
                    ],
                }
                (serve_dir / "latest.json").write_text(json.dumps(latest_json), encoding="utf-8")

                # Simulate failure after swap (post_install_hook fails)
                def _boom(_root, _ver):
                    raise RuntimeError("Simüle edilmiş kurulum sonrası çökme")

                mgr = AppUpdateManager(
                    app_root=app_root,
                    state_dir=base / "state",
                    release_api_url=f"{srv.base_url}/latest.json",
                    trusted_public_keys={"test-key-1": pub_pem},
                    allow_local_test_urls=True,
                    run_kur_sh=False,
                    post_install_hook=_boom,
                )
                info = mgr.check_for_updates()
                self.assertTrue(info.mandatory_verified)
                self.assertTrue(mgr.is_mandatory_restriction_active)

                # Interrupted before completion via cancel_event
                cancel = threading.Event()
                cancel.set()
                res_cancel = mgr.install_update(info, cancel_event=cancel)
                self.assertFalse(res_cancel.ok)
                self.assertIn('__version__ = "0.1.0"', (app_root / "src" / "yaver_linux" / "__init__.py").read_text(encoding="utf-8"))

                # Failure after file swap triggers AUTOMATIC rollback!
                res_fail = mgr.install_update(info)
                self.assertFalse(res_fail.ok)
                self.assertTrue(res_fail.rolled_back)
                self.assertIn('__version__ = "0.1.0"', (app_root / "src" / "yaver_linux" / "__init__.py").read_text(encoding="utf-8"))
                self.assertEqual((app_root / ".runtime" / "memory.sqlite3").read_bytes(), b"SQLITE-USER-MEMORY-PRESERVED")

    def test_offline_never_locks_out_user(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            app_root = _make_mini_app_tree(base / "app", "0.1.0")
            mgr = AppUpdateManager(
                app_root=app_root,
                state_dir=base / "state",
                release_api_url="http://127.0.0.1:1/unreachable.json",
                allow_local_test_urls=True,
                run_kur_sh=False,
            )
            info = mgr.check_for_updates(timeout=1.0)
            self.assertTrue(info.offline)
            self.assertFalse(mgr.is_mandatory_restriction_active)

    def test_security_hardening_rules_reject_empty_trust_root_bad_level_fallback_and_secrets(self) -> None:
        import base64
        import tarfile
        from yaver_linux.release_trust_root import canonical_manifest_bytes, sign_ed25519_bytes

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            priv, pub = generate_ed25519_keypair(base / "k" / "priv.pem", base / "k" / "pub.pem")
            pub_pem = pub.read_text(encoding="utf-8")
            app_root = _make_mini_app_tree(base / "app", "0.1.0")
            # Sensitive files inside src/ MUST never enter release tarball
            (app_root / "src" / "yaver_linux" / ".env").write_text("API_KEY=secret\n", encoding="utf-8")
            (app_root / "src" / "yaver_linux" / "preferences.json").write_text('{"secret":1}\n', encoding="utf-8")
            (app_root / "src" / "yaver_linux" / "state.db").write_bytes(b"SQLITE")
            (app_root / "src" / "yaver_linux" / "k.hmac_key").write_bytes(b"HMAC")

            # 1. allow_empty_trust_root=False blocks empty trust root key
            with self.assertRaises(ValueError):
                prepare_release_bundle(
                    repo_root=app_root,
                    version="0.4.0",
                    level="normal",
                    notes_tr="Test",
                    private_key_path=priv,
                    public_key_path=pub,
                    output_dir=base / "blocked-out",
                    key_id="test-empty-key",
                    allow_empty_trust_root=False,
                )

            # 2. Secret files excluded from archive
            serve_dir = base / "serve"
            serve_dir.mkdir()
            with _LocalReleaseServer(serve_dir) as srv:
                bundle = prepare_release_bundle(
                    repo_root=app_root,
                    version="0.4.0",
                    level="normal",
                    notes_tr="Test",
                    private_key_path=priv,
                    public_key_path=pub,
                    output_dir=serve_dir,
                    key_id="test-key-1",
                    base_download_url=srv.base_url,
                    allow_empty_trust_root=True,
                )
                with tarfile.open(bundle["archive"], "r:gz") as tf:
                    names = tf.getnames()
                for forbidden in (".env", "preferences.json", "state.db", "k.hmac_key"):
                    self.assertFalse(any(n.endswith("/" + forbidden) for n in names), f"Leaked {forbidden}")

                # 3. archive.url fallback rejected when archive asset is missing from release assets
                latest_missing_asset = {
                    "tag_name": "v0.4.0",
                    "draft": False,
                    "prerelease": False,
                    "html_url": f"{srv.base_url}/releases/tag/v0.4.0",
                    "assets": [
                        {"name": MANIFEST_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_ASSET_NAME}"},
                        {"name": MANIFEST_SIG_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_SIG_ASSET_NAME}"},
                    ],
                }
                (serve_dir / "latest.json").write_text(json.dumps(latest_missing_asset), encoding="utf-8")
                mgr = AppUpdateManager(
                    app_root=app_root,
                    state_dir=base / "state-fallback",
                    release_api_url=f"{srv.base_url}/latest.json",
                    trusted_public_keys={"test-key-1": pub_pem},
                    allow_local_test_urls=True,
                    run_kur_sh=False,
                )
                info_no_asset = mgr.check_for_updates()
                self.assertFalse(info_no_asset.update_available)

                # 4. Unknown update_level rejected fail-closed even with valid signature
                manifest_obj = json.loads((serve_dir / MANIFEST_ASSET_NAME).read_text(encoding="utf-8"))
                manifest_obj["update_level"] = "critical_unknown"
                canon = canonical_manifest_bytes(manifest_obj)
                (serve_dir / MANIFEST_ASSET_NAME).write_text(json.dumps(manifest_obj, ensure_ascii=False), encoding="utf-8")
                (serve_dir / MANIFEST_SIG_ASSET_NAME).write_text(
                    base64.b64encode(sign_ed25519_bytes(canon, priv)).decode("ascii") + "\n",
                    encoding="ascii",
                )
                latest_bad_level = {
                    "tag_name": "v0.4.0",
                    "draft": False,
                    "prerelease": False,
                    "html_url": f"{srv.base_url}/releases/tag/v0.4.0",
                    "assets": [
                        {"name": Path(bundle["archive"]).name, "browser_download_url": f"{srv.base_url}/{Path(bundle['archive']).name}"},
                        {"name": MANIFEST_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_ASSET_NAME}"},
                        {"name": MANIFEST_SIG_ASSET_NAME, "browser_download_url": f"{srv.base_url}/{MANIFEST_SIG_ASSET_NAME}"},
                    ],
                }
                (serve_dir / "latest.json").write_text(json.dumps(latest_bad_level), encoding="utf-8")
                info_bad_level = mgr.check_for_updates()
                self.assertFalse(info_bad_level.update_available)
                self.assertFalse(info_bad_level.signature_verified)
                self.assertIn("tanınmayan güncelleme türü", info_bad_level.error)


if __name__ == "__main__":
    unittest.main()
