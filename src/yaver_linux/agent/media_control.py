"""Native Wayland MPRIS2 D-Bus Media Controller (Haruna, mpv, Brave, Firefox, Elisa, VLC, etc.).

Zero X11 dependencies; communicates directly over session D-Bus `org.mpris.MediaPlayer2.Player`
with independent post-action state verification.
"""
from __future__ import annotations

import json
import subprocess
import time
from typing import Any

from .. import dbus_wait
from ..security import PolicyError, require_normal_user
from .contracts import CapabilitySpec, RiskLevel
from .registry import CapabilityRegistry


def _unwrap_dbus(val: Any) -> Any:
    if hasattr(val, "variant"):
        try:
            return val.variant()
        except Exception:
            pass
    return val


class MprisMediaService:
    """Application-independent MPRIS2 media inspection and playback control over session D-Bus."""

    PREFIX = "org.mpris.MediaPlayer2."
    OBJ_PATH = "/org/mpris/MediaPlayer2"
    PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
    ROOT_IFACE = "org.mpris.MediaPlayer2"
    PROPS_IFACE = "org.freedesktop.DBus.Properties"

    def _bus(self):
        from PySide6.QtDBus import QDBusConnection
        return QDBusConnection.sessionBus()

    def _list_player_services(self) -> list[str]:
        from PySide6.QtDBus import QDBusMessage
        bus = self._bus()
        if not bus.isConnected():
            return []
        rep = dbus_wait.call(
            bus, QDBusMessage.createMethodCall(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames"
            ),
            1500,
        )
        if rep.type() == QDBusMessage.MessageType.ErrorMessage or not rep.arguments():
            return []
        return sorted(str(n) for n in rep.arguments()[0] if str(n).startswith(self.PREFIX))

    def _get_prop(self, service: str, iface: str, prop: str) -> Any:
        from PySide6.QtDBus import QDBusMessage
        bus = self._bus()
        msg = QDBusMessage.createMethodCall(service, self.OBJ_PATH, self.PROPS_IFACE, "Get")
        msg.setArguments([iface, prop])
        rep = dbus_wait.call(bus, msg, 1500)
        if rep.type() == QDBusMessage.MessageType.ErrorMessage or not rep.arguments():
            return None
        return _unwrap_dbus(rep.arguments()[0])

    def _inspect_service(self, service: str) -> dict[str, Any]:
        identity = str(self._get_prop(service, self.ROOT_IFACE, "Identity") or service[len(self.PREFIX):])
        status = str(self._get_prop(service, self.PLAYER_IFACE, "PlaybackStatus") or "Unknown")
        meta = self._get_prop(service, self.PLAYER_IFACE, "Metadata")
        title = ""
        artist = ""
        if isinstance(meta, dict):
            title = str(_unwrap_dbus(meta.get("xesam:title") or ""))
            art = _unwrap_dbus(meta.get("xesam:artist") or "")
            if isinstance(art, (list, tuple)):
                artist = ", ".join(str(x) for x in art if x)
            else:
                artist = str(art or "")
        vol = self._get_prop(service, self.PLAYER_IFACE, "Volume")
        volume = round(float(vol), 2) if isinstance(vol, (int, float)) else None
        return {
            "service": service,
            "name": service[len(self.PREFIX):],
            "identity": identity,
            "status": status,
            "title": title,
            "artist": artist,
            "volume": volume,
        }

    def list_players(self, *, player_filter: str = "") -> dict[str, Any]:
        require_normal_user()
        services = self._list_player_services()
        needle = player_filter.strip().casefold()
        players = []
        for svc in services:
            info = self._inspect_service(svc)
            if needle and needle not in info["name"].casefold() and needle not in info["identity"].casefold():
                continue
            players.append(info)
        if not players:
            return {
                "ok": True,
                "verified": True,
                "players": [],
                "summary": (
                    f"'{player_filter}' ile eşleşen aktif MPRIS medya oynatıcısı bulunamadı."
                    if needle
                    else "Şu anda MPRIS üzerinden yayın yapan aktif medya oynatıcısı yok."
                ),
            }
        lines = []
        for p in players:
            track = f" — {p['artist']}: {p['title']}" if p["artist"] and p["title"] else (f" — {p['title']}" if p["title"] else "")
            lines.append(f"• {p['identity']} ({p['status']}){track}")
        return {
            "ok": True,
            "verified": True,
            "players": players,
            "summary": f"Aktif medya oynatıcıları ({len(players)}):\n" + "\n".join(lines),
        }

    def _seek(self, target: dict[str, Any], seconds: float) -> dict[str, Any]:
        def position() -> float | None:
            value = self._get_prop(target["service"], self.PLAYER_IFACE, "Position")
            return float(value) / 1e6 if isinstance(value, (int, float)) else None

        before, at = position(), time.monotonic()
        track, length = self._track(target["service"]) if before is not None else ("", 0.0)
        goal = None if before is None else max(0.0, before + seconds)
        if goal is not None and length:
            goal = min(goal, max(0.0, length - 1.0))
        # Brave answers Seek with a fixed 5 s jump whatever the offset is; an absolute position is exact.
        sent = bool(track) and self._player_call(target["service"], "SetPosition", "ox", track, str(int(goal * 1_000_000)))
        if not sent and not self._send_seek(target["service"], seconds):
            return {"ok": False, "verified": False, "summary": f"{target['identity']} ileri/geri sarmayı desteklemiyor."}
        after = None
        for wait_s in (0.15, 0.25, 0.4, 0.6):
            time.sleep(wait_s)
            after = position()
            if goal is not None and after is not None:
                played = (time.monotonic() - at) if target["status"] == "Playing" else 0.0
                # Near the goal, and nearer to it than to where playback would be without any jump (small steps).
                if -2.5 <= after - goal <= 2.5 + played and abs(after - goal - played) < abs(after - before - played):
                    return {"ok": True, "verified": True, "require_verified": True, "title": target["title"], "position_s": round(after),
                            "summary": f"{target['identity']} {abs(seconds):.0f} saniye {'ileri' if seconds > 0 else 'geri'} sardı (şimdi {after:.0f}. saniye)."}
        if before is not None and after is not None and abs(after - before) > 1.0:
            return {"ok": False, "verified": False, "position_s": round(after),
                    "summary": f"{target['identity']} istenen kadar sarmadı; şimdi {after:.0f}. saniyede."}
        return {"ok": False, "verified": False, "summary": "Sarma komutu gönderildi ama konumun değiştiği doğrulanamadı."}

    def _track(self, service: str) -> tuple[str, float]:
        """Id and length (s) of what is playing; an absolute position needs both."""
        try:
            out = subprocess.run(["busctl", "--user", "--timeout=2", "--json=short", "get-property", service, self.OBJ_PATH,
                                  self.PLAYER_IFACE, "Metadata"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3)
            data = json.loads(out.stdout).get("data") or {}
            track = str((data.get("mpris:trackid") or {}).get("data") or "")
            return (track if track.startswith("/") else ""), float((data.get("mpris:length") or {}).get("data") or 0) / 1e6
        except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError, TypeError):
            return "", 0.0

    def _player_call(self, service: str, method: str, signature: str, *args: str) -> bool:
        """PySide sends a Python int as 32 bits and players refuse it, so busctl sends the 64-bit values."""
        try:
            return subprocess.run(
                ["busctl", "--user", "--timeout=2", "call", service, self.OBJ_PATH, self.PLAYER_IFACE, method, signature, "--", *args],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def _send_seek(self, service: str, seconds: float) -> bool:
        return self._player_call(service, "Seek", "x", str(int(seconds * 1_000_000)))

    def control(self, action: str, *, player_filter: str = "", seconds: float = 0) -> dict[str, Any]:
        require_normal_user()
        action_map = {
            "seek": "Seek",
            "play": "Play",
            "pause": "Pause",
            "play_pause": "PlayPause",
            "stop": "Stop",
            "next": "Next",
            "previous": "Previous",
        }
        method = action_map.get(action.strip().casefold())
        if not method:
            raise PolicyError(f"Desteklenmeyen medya komutu: {action}")
        listed = self.list_players(player_filter=player_filter)
        players = listed.get("players", [])
        if not players:
            return {
                "ok": False,
                "verified": False,
                "error": "Kontrol edilecek aktif MPRIS medya oynatıcısı bulunamadı.",
                "summary": "Aktif bir medya oynatıcısı (Haruna, mpv, Brave vb.) bulunamadı.",
            }
        # Several players may be open: act on the one that plays, or for "devam et" on a paused one.
        order = ("Paused", "Playing") if method == "Play" else ("Playing", "Paused")
        target = min(players, key=lambda p: order.index(p["status"]) if p["status"] in order else len(order))
        before_status = target["status"]
        if method == "Seek":
            return self._seek(target, seconds)

        from PySide6.QtDBus import QDBusMessage
        bus = self._bus()
        msg = QDBusMessage.createMethodCall(target["service"], self.OBJ_PATH, self.PLAYER_IFACE, method)
        rep = dbus_wait.call(bus, msg, 2000)
        if rep.type() == QDBusMessage.MessageType.ErrorMessage:
            return {
                "ok": False,
                "verified": False,
                "error": f"MPRIS komutu reddedildi: {rep.errorMessage()[:200]}",
                "summary": f"{target['identity']} medya komutu uygulanamadı.",
            }

        # Independent post-action state check over D-Bus
        after_status = before_status
        expected_statuses = {
            "play": {"Playing"},
            "pause": {"Paused"},
            "stop": {"Stopped"},
        }.get(action.strip().casefold())
        for wait_s in (0.08, 0.15, 0.25):
            time.sleep(wait_s)
            after_status = str(self._get_prop(target["service"], self.PLAYER_IFACE, "PlaybackStatus") or "Unknown")
            if not expected_statuses or after_status in expected_statuses:
                break

        verified = True if not expected_statuses else (after_status in expected_statuses)
        return {
            "ok": verified,
            "verified": verified,
            "require_verified": True,
            "service": target["service"],
            "identity": target["identity"],
            "title": target["title"],
            "action": action,
            "before_status": before_status,
            "after_status": after_status,
            "summary": (
                f"{target['identity']} medya durumu güncellendi ve doğrulandı: {before_status} → {after_status}."
                if verified
                else f"{target['identity']} için '{action}' gönderildi ancak beklenen durum doğrulanamadı (görülen: {after_status})."
            ),
            "error": "" if verified else f"Beklenen medya durumu doğrulanamadı (görülen: {after_status}).",
        }

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        specs = [
            CapabilitySpec(
                name="media.status",
                title_tr="Medya oynatıcı durumunu denetle",
                description_tr="MPRIS2 D-Bus üzerinden aktif medya oynatıcılarını (Haruna, mpv, Brave vb.) ve oynatma durumunu okur.",
                category="media",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"player": {"type": "string", "maxLength": 80}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.list_players(player_filter=str(p.get("player", ""))),
                source="media",
            ),
            CapabilitySpec(
                name="media.control",
                title_tr="Medya oynatımını kontrol et",
                description_tr="MPRIS2 D-Bus üzerinden aktif oynatıcıda oynat, duraklat, durdur, sonraki/önceki ve `seek` + `seconds` ile ileri/geri sarma işlemlerini uygular ve doğrular.",
                category="media",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["action"],
                    "properties": {
                        "action": {"type": "string", "enum": ["play", "pause", "play_pause", "stop", "next", "previous", "seek"]},
                        "seconds": {"type": "number", "minimum": -7200, "maximum": 7200},
                        "player": {"type": "string", "maxLength": 80},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.control(
                    str(p["action"]), player_filter=str(p.get("player", "")), seconds=float(p.get("seconds") or 0)),
                source="media",
            ),
        ]
        for spec in specs:
            registry.register(spec, replace=True)
