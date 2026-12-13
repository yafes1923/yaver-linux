"""Session-scoped PipeWire WebRTC acoustic echo cancellation (AEC) helper.

Uses PipeWire's built-in `module-echo-cancel` (`libpipewire-module-echo-cancel.so`
+ `libspa-aec-webrtc.so`) via `pactl`, creating isolated per-process virtual
AEC source/sink nodes while continuous full-duplex voice is active and cleanly
unloading them on stop/close/exit. Zero system packages or persistent system
configuration changes.
"""
from __future__ import annotations

import atexit
import os
import re
import shutil
import subprocess
import weakref

_SAFE_NODE_RE = re.compile(r"^[A-Za-z0-9_.:@/-]{1,180}$")
_LIVE_CANCELLERS: weakref.WeakSet = weakref.WeakSet()


def _cleanup_live_cancellers() -> None:
    for item in list(_LIVE_CANCELLERS):
        try:
            item.stop()
        except Exception:
            pass


atexit.register(_cleanup_live_cancellers)


def decode_qt_device_id(hex_id: str) -> str:
    """Decode Yaver's hex-encoded Qt device id back to a PipeWire/Pulse node name if valid."""
    raw = str(hex_id or "").strip()
    if not raw:
        return ""
    try:
        decoded = bytes.fromhex(raw).decode("utf-8", errors="strict").strip()
    except (ValueError, UnicodeDecodeError):
        return ""
    if _SAFE_NODE_RE.fullmatch(decoded) and not decoded.startswith("-"):
        return decoded
    return ""


def cleanup_worker_aec(worker_pid: int) -> None:
    """Release only echo-cancel nodes created by a terminated audio worker."""
    if worker_pid <= 0 or not (pactl := shutil.which("pactl")):
        return
    try:
        result = subprocess.run([pactl, "list", "short", "modules"], capture_output=True, text=True,
                                timeout=1.5, check=True)
        source = re.compile(rf"(?:^|\s)source_name=jarvis_aec_src_{worker_pid}_(\d+)(?:\s|$)")
        for line in result.stdout.splitlines():
            fields = line.split("\t", 3)
            if len(fields) < 3 or not fields[0].isdigit() or fields[1] != "module-echo-cancel":
                continue
            match = source.search(fields[2])
            if match and f"sink_name=jarvis_aec_sink_{worker_pid}_{match[1]}" in fields[2].split():
                subprocess.run([pactl, "unload-module", fields[0]], capture_output=True,
                               timeout=1.5, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


class PipeWireEchoCanceller:
    """Manage a session-scoped PipeWire WebRTC echo-cancel virtual source/sink pair."""

    def __init__(self) -> None:
        self.module_id: str = ""
        self.source_name: str = ""
        self.sink_name: str = ""
        self.source_master: str = ""
        self.sink_master: str = ""
        self.method: str = "none"
        self.last_error: str = ""
        self._pid = os.getpid()
        self._seq = 0

    @property
    def active(self) -> bool:
        return bool(self.module_id and self.source_name and self.sink_name)

    def start(self, *, source_master: str = "", sink_master: str = "") -> bool:
        """Load session-scoped PipeWire WebRTC AEC; return True on success, False on graceful fallback."""
        if os.environ.get("YAVER_DISABLE_PIPEWIRE_AEC", "").strip().lower() in ("1", "true", "yes"):
            self.last_error = "disabled_by_env"
            return False
        pactl = shutil.which("pactl")
        if not pactl:
            self.last_error = "pactl_missing"
            return False

        src_m = source_master if (source_master and _SAFE_NODE_RE.fullmatch(source_master)) else ""
        sink_m = sink_master if (sink_master and _SAFE_NODE_RE.fullmatch(sink_master)) else ""
        if self.active and src_m == self.source_master and sink_m == self.sink_master:
            return True
        self.stop()

        self._seq += 1
        src_name = f"jarvis_aec_src_{self._pid}_{self._seq}"
        sink_name = f"jarvis_aec_sink_{self._pid}_{self._seq}"
        cmd = [
            pactl, "load-module", "module-echo-cancel",
            "use_master_format=1",
            "aec_method=webrtc",
            f"source_name={src_name}",
            f"sink_name={sink_name}",
            "source_properties=device.description=Yaver_AEC_Mic",
            "sink_properties=device.description=Yaver_AEC_Speaker",
        ]
        if src_m:
            cmd.append(f"source_master={src_m}")
        if sink_m:
            cmd.append(f"sink_master={sink_m}")
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3.0, check=False)
        except Exception as exc:
            self.last_error = type(exc).__name__
            return False
        mod_id = proc.stdout.strip()
        if proc.returncode != 0 or not mod_id.isdigit():
            # Retry without explicit masters (let PipeWire route to current defaults)
            if src_m or sink_m:
                return self.start(source_master="", sink_master="")
            self.last_error = (proc.stderr.strip() or f"rc={proc.returncode}")[:120]
            return False

        self.module_id = mod_id
        self.source_name = src_name
        self.sink_name = sink_name
        self.source_master = src_m
        self.sink_master = sink_m
        self.method = "pipewire-webrtc"
        self.last_error = ""
        _LIVE_CANCELLERS.add(self)
        return True

    def stop(self) -> None:
        mod_id, self.module_id = self.module_id, ""
        self.source_name = ""
        self.sink_name = ""
        self.source_master = ""
        self.sink_master = ""
        self.method = "none"
        _LIVE_CANCELLERS.discard(self)
        if not mod_id:
            return
        pactl = shutil.which("pactl")
        if not pactl:
            return
        try:
            subprocess.run([pactl, "unload-module", mod_id], capture_output=True, text=True, timeout=2.5, check=False)
        except Exception:
            pass

    def __del__(self) -> None:
        try:
            self.stop()
        except Exception:
            pass
