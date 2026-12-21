"""Odaklı testler: GitHub Releases uygulama güncelleme KDE bildirim akışı ve Muhafız entegrasyonu."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from yaver_linux.agent.guardian_daemon import check_daemon_app_update
from yaver_linux.app_updates import (
    APP_UPDATE_NOTIFICATION_REPLACE_KEY,
    AppReleaseInfo,
    AppUpdateManager,
    MANIFEST_ASSET_NAME,
    MANIFEST_SIG_ASSET_NAME,
)
from yaver_linux.release_trust_root import generate_ed25519_keypair, sign_ed25519_bytes


def _generate_signed_release(
    work_dir: Path,
    version: str,
    *,
    notes_tr: str = "Bildirim akışı iyileştirildi.\nEk kararlılık düzeltmeleri.",
    level: str = "normal",
    prerelease: bool = False,
    archive_bytes: bytes = b"fake-tar-gz-content",
) -> tuple[dict[str, str], dict[str, bytes]]:
    key_dir = work_dir / f"keys-{version}"
    key_dir.mkdir(parents=True, exist_ok=True)
    priv_path = key_dir / "priv.pem"
    pub_path = key_dir / "pub.pem"
    generate_ed25519_keypair(priv_path, pub_path)
    pub_pem = pub_path.read_text(encoding="utf-8")
    archive_name = f"yaver-linux-{version}.tar.gz"
    manifest = {
        "schema_version": 1,
        "version": version,
        "update_level": level,
        "published_at": "2026-12-21T18:00:00Z",
        "key_id": "test-key",
        "notes_tr": notes_tr,
        "archive": {
            "filename": archive_name,
            "sha256": hashlib.sha256(archive_bytes).hexdigest(),
            "size": len(archive_bytes),
        },
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
    sig_bytes = base64.b64encode(sign_ed25519_bytes(manifest_bytes, priv_path))
    api_url = "http://127.0.0.1/api/releases/latest"
    manifest_url = f"http://127.0.0.1/assets/{MANIFEST_ASSET_NAME}"
    sig_url = f"http://127.0.0.1/assets/{MANIFEST_SIG_ASSET_NAME}"
    archive_url = f"http://127.0.0.1/assets/{archive_name}"
    release_payload = {
        "tag_name": f"v{version}",
        "draft": False,
        "prerelease": prerelease,
        "published_at": "2026-12-21T18:00:00Z",
        "html_url": f"https://github.com/yafes1923/yaver-linux/releases/tag/v{version}",
        "body": notes_tr,
        "assets": [
            {"name": MANIFEST_ASSET_NAME, "browser_download_url": manifest_url},
            {"name": MANIFEST_SIG_ASSET_NAME, "browser_download_url": sig_url},
            {"name": archive_name, "browser_download_url": archive_url},
        ],
    }
    assets = {
        api_url: json.dumps(release_payload).encode("utf-8"),
        manifest_url: manifest_bytes,
        sig_url: sig_bytes,
        archive_url: archive_bytes,
    }
    return {"test-key": pub_pem}, assets


def _make_manager(
    base: Path,
    keys: dict[str, str],
    assets: dict[str, bytes],
    current: str = "0.1.0",
) -> AppUpdateManager:
    def _fetch(url: str, **_kw) -> bytes:
        if url not in assets:
            raise URLError("not found")
        return assets[url]

    return AppUpdateManager(
        app_root=base / "app",
        state_dir=base / "state",
        current_version=current,
        release_api_url="http://127.0.0.1/api/releases/latest",
        trusted_public_keys=keys,
        allow_local_test_urls=True,
        fetch_bytes_fn=_fetch,
        run_kur_sh=False,
    )


class AppUpdateNotificationsTests(unittest.TestCase):
    def test_notify_sends_once_per_version_with_notes_and_route(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            keys, assets = _generate_signed_release(
                base,
                "0.2.0",
                notes_tr="Yeni bildirim yönlendirmesi eklendi.\nİkinci satır.",
            )
            mgr = _make_manager(base, keys, assets, current="0.1.0")
            info = mgr.check_for_updates()
            self.assertTrue(info.update_available)
            self.assertTrue(info.signature_verified)

            sent: list[dict[str, object]] = []

            def _sender(title: str, body: str, **kwargs) -> bool:
                sent.append({"title": title, "body": body, **kwargs})
                return True

            self.assertTrue(mgr.notify_available_update(info, send_fn=_sender))
            self.assertEqual(len(sent), 1)
            self.assertIn("0.2.0", str(sent[0]["title"]))
            self.assertIn("Yeni bildirim yönlendirmesi eklendi.", str(sent[0]["body"]))
            self.assertEqual(sent[0]["category"], "jarvis.updates")
            self.assertEqual(sent[0]["route_page"], "settings")
            self.assertEqual(sent[0]["detail_id"], "app-update")
            self.assertEqual(sent[0]["replace_key"], APP_UPDATE_NOTIFICATION_REPLACE_KEY)

            # Aynı sürüm için tekrar bildirim gönderilmez.
            self.assertFalse(mgr.notify_available_update(info, send_fn=_sender))
            self.assertEqual(len(sent), 1)

            # Yeni bir yönetici (yeniden başlatma/Muhafız) aynı state ile tekrar bildirmez.
            mgr_reloaded = _make_manager(base, keys, assets, current="0.1.0")
            self.assertFalse(mgr_reloaded.notify_available_update(info, send_fn=_sender))
            self.assertEqual(len(sent), 1)

    def test_notify_retries_when_send_fails_and_notifies_newer_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            keys, assets = _generate_signed_release(base, "0.2.0", notes_tr="Önemli hata düzeltmesi.")
            mgr = _make_manager(base, keys, assets, current="0.1.0")
            info = mgr.check_for_updates()

            self.assertFalse(mgr.notify_available_update(info, send_fn=lambda *a, **k: False))
            self.assertEqual(mgr.state.get("notified_version"), "")

            calls = 0

            def _ok_sender(*_a, **_k) -> bool:
                nonlocal calls
                calls += 1
                return True

            self.assertTrue(mgr.notify_available_update(info, send_fn=_ok_sender))
            self.assertEqual(calls, 1)

            # Daha yeni bir sürüm (0.3.0) için yeniden bildirim gönderilir.
            keys2, assets2 = _generate_signed_release(base, "0.3.0", notes_tr="Yeni kararlı sürüm.")
            mgr2 = AppUpdateManager(
                app_root=base / "app",
                state_dir=base / "state",
                current_version="0.1.0",
                release_api_url="http://127.0.0.1/api/releases/latest",
                trusted_public_keys=keys2,
                allow_local_test_urls=True,
                fetch_bytes_fn=lambda url, **_kw: assets2[url],
                run_kur_sh=False,
            )
            info2 = mgr2.check_for_updates()
            self.assertTrue(mgr2.notify_available_update(info2, send_fn=_ok_sender))
            self.assertEqual(calls, 2)

    def test_no_notification_for_offline_prerelease_unsigned_or_same_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            sent: list[str] = []

            def _sender(title: str, _body: str, **_kw) -> bool:
                sent.append(title)
                return True

            def _fail(_url: str, **_kw) -> bytes:
                raise URLError("offline")

            mgr_off = AppUpdateManager(
                app_root=base / "app",
                state_dir=base / "s1",
                current_version="0.1.0",
                release_api_url="http://127.0.0.1/api/releases/latest",
                allow_local_test_urls=True,
                fetch_bytes_fn=_fail,
                run_kur_sh=False,
            )
            info_off = mgr_off.check_for_updates()
            self.assertTrue(info_off.offline)
            self.assertFalse(mgr_off.notify_available_update(info_off, send_fn=_sender))

            keys, assets = _generate_signed_release(base, "0.2.0-beta.1", prerelease=True)
            mgr_pre = _make_manager(base / "pre", keys, assets, current="0.1.0")
            info_pre = mgr_pre.check_for_updates()
            self.assertFalse(info_pre.update_available)
            self.assertFalse(mgr_pre.notify_available_update(info_pre, send_fn=_sender))

            keys_same, assets_same = _generate_signed_release(base, "0.2.0")
            mgr_same = _make_manager(base / "same", keys_same, assets_same, current="0.2.0")
            info_same = mgr_same.check_for_updates()
            self.assertFalse(info_same.update_available)
            self.assertFalse(mgr_same.notify_available_update(info_same, send_fn=_sender))

            fake = AppReleaseInfo(
                current_version="0.1.0",
                available_version="9.9.9",
                update_available=True,
                signature_verified=False,
            )
            self.assertFalse(mgr_same.notify_available_update(fake, send_fn=_sender))
            self.assertEqual(sent, [])

    def test_guardian_daemon_checks_throttled_and_dedupes_with_gui(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            keys, assets = _generate_signed_release(base, "0.2.0", notes_tr="Muhafız üzerinden bildirildi.")
            runtime = base / "runtime"
            runtime.mkdir(parents=True)
            mgr = AppUpdateManager(
                app_root=base / "app",
                state_dir=runtime / "app-updates",
                current_version="0.1.0",
                release_api_url="http://127.0.0.1/api/releases/latest",
                trusted_public_keys=keys,
                allow_local_test_urls=True,
                fetch_bytes_fn=lambda url, **_kw: assets[url],
                run_kur_sh=False,
            )
            sent: list[dict[str, object]] = []

            def _sender(title: str, body: str, **kwargs) -> bool:
                sent.append({"title": title, "body": body, **kwargs})
                return True

            res1 = check_daemon_app_update(runtime, manager=mgr, send_fn=_sender)
            self.assertTrue(res1["ok"])
            self.assertTrue(res1["notified"])
            self.assertEqual(res1["available_version"], "0.2.0")
            self.assertEqual(len(sent), 1)

            # Aralık dolmadığı için ağ isteği atlanır.
            res2 = check_daemon_app_update(runtime, manager=mgr, send_fn=_sender)
            self.assertTrue(res2["skipped"])
            self.assertEqual(res2["reason"], "not_due")

            # Zorlansa bile aynı sürüm tekrar bildirilmez.
            res3 = check_daemon_app_update(runtime, manager=mgr, send_fn=_sender, force=True)
            self.assertFalse(res3["notified"])
            self.assertEqual(len(sent), 1)

            # Eski checked_at -> is_check_due True döner.
            past = (datetime.now(timezone.utc) - timedelta(hours=7)).isoformat(timespec="seconds")
            mgr.state["last_check"]["checked_at"] = past
            self.assertTrue(mgr.is_check_due())

    def test_app_update_bridge_respects_desktop_notifications_pref(self) -> None:
        try:
            from yaver_linux.app_update_bridge import AppUpdateBridge
        except ImportError:
            self.skipTest("PySide6 kullanılamıyor")
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            keys, assets = _generate_signed_release(base, "0.2.0", notes_tr="Köprü bildirimi testi.")
            mgr = _make_manager(base, keys, assets, current="0.1.0")
            info = mgr.check_for_updates()

            with patch.object(mgr, "notify_available_update", return_value=True) as mock_notify:
                bridge_off = AppUpdateBridge(mgr, preferences_getter=lambda: {"desktopNotifications": False})
                bridge_off._on_check_finished(info)
                mock_notify.assert_not_called()
                bridge_off.close()

                bridge_on = AppUpdateBridge(mgr, preferences_getter=lambda: {"desktopNotifications": True})
                bridge_on._on_check_finished(info)
                mock_notify.assert_called_once_with(info)
                bridge_on.close()


if __name__ == "__main__":
    unittest.main()
