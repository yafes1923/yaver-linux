"""Read-only KDE / WirePlumber / PipeWire mixer state inspection for Yaver audio output.

Strictly read-only: NEVER mutates system/application audio volume, mute state, or default devices.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any


_STREAM_MATCH_TOKENS = (
    "device_worker.py",
    "yaver-linux",
    "yaver linux",
    "yaver_linux",
)


@dataclass(frozen=True)
class OutputMixerState:
    muted: bool = False
    low_volume: bool = False
    volume_pct: int = 100
    system_muted: bool = False
    source: str = ""
    stream_label: str = "device_worker.py"
    warning_tr: str = ""


def wireplumber_stream_properties_path() -> Path:
    state_home = os.environ.get("XDG_STATE_HOME")
    base = Path(state_home) if state_home else (Path.home() / ".local" / "state")
    return base / "wireplumber" / "stream-properties"


def _linear_to_perceptual_pct(linear: float) -> int:
    val = max(0.0, float(linear))
    if val <= 0.0:
        return 0
    return int(round((val ** (1.0 / 3.0)) * 100.0))


def _format_warning(
    *,
    muted: bool,
    low_volume: bool,
    volume_pct: int,
    system_muted: bool,
    stream_label: str,
) -> str:
    if muted:
        vol_note = f" (düzey %{volume_pct})" if volume_pct < 15 else ""
        return (
            f"Yaver ses çıkışı ({stream_label}) KDE Ses Karıştırıcısı'nda sessizde{vol_note}. "
            "Sesli yanıtları duymak için sistem ses karıştırıcısından açabilirsin."
        )
    if low_volume:
        return (
            f"Yaver ses çıkışı ({stream_label}) KDE Ses Karıştırıcısı'nda çok kısık (%{volume_pct}). "
            "Sesli yanıtlar duyulmayabilir; ses karıştırıcısından yükseltebilirsin."
        )
    if system_muted:
        return (
            "Sistem ses çıkışı şu an sessizde. Sesli yanıtları duymak için "
            "KDE Ses Karıştırıcısı'ndan hoparlör sesini açabilirsin."
        )
    return ""


def parse_wireplumber_stream_properties(text: str) -> OutputMixerState | None:
    """Parse WirePlumber stream-properties text for Yaver's Output/Audio entry."""
    best: OutputMixerState | None = None
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or not line.startswith("Output/Audio:"):
            continue
        if "=" not in line:
            continue
        key, val_raw = line.split("=", 1)
        key_low = key.casefold()
        if not any(tok in key_low for tok in _STREAM_MATCH_TOKENS):
            continue
        try:
            data = json.loads(val_raw.strip())
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        muted = bool(data.get("mute", False))
        ch_vols = data.get("channelVolumes")
        if isinstance(ch_vols, list) and ch_vols:
            try:
                linear = max(float(v) for v in ch_vols)
            except (TypeError, ValueError):
                linear = float(data.get("volume", 1.0) or 1.0)
        else:
            try:
                linear = float(data.get("volume", 1.0) or 1.0)
            except (TypeError, ValueError):
                linear = 1.0
        pct = _linear_to_perceptual_pct(linear)
        low_vol = (not muted) and (linear < 0.001 or pct < 10)
        label = key.rsplit(":", 1)[-1].strip() or "device_worker.py"
        candidate = OutputMixerState(
            muted=muted,
            low_volume=low_vol,
            volume_pct=pct,
            system_muted=False,
            source="wireplumber",
            stream_label=label,
            warning_tr=_format_warning(
                muted=muted,
                low_volume=low_vol,
                volume_pct=pct,
                system_muted=False,
                stream_label=label,
            ),
        )
        # Prefer device_worker.py match or any muted/low-volume match
        if best is None or "device_worker.py" in key_low or (candidate.muted and not best.muted):
            best = candidate
    return best


def _inspect_live_pactl(*, worker_pid: int | None = None, timeout_s: float = 0.35) -> OutputMixerState | None:
    if not shutil.which("pactl"):
        return None
    try:
        proc = subprocess.run(
            ["pactl", "--format=json", "list", "sink-inputs"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except Exception:
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        items = json.loads(proc.stdout)
    except Exception:
        return None
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        props = item.get("properties") if isinstance(item.get("properties"), dict) else {}
        media_name = str(props.get("media.name") or "")
        app_name = str(props.get("application.name") or "")
        pid_str = str(props.get("application.process.id") or "")
        matched = False
        if worker_pid is not None and pid_str.isdigit() and int(pid_str) == int(worker_pid):
            matched = True
        else:
            combined = f"{media_name} {app_name}".casefold()
            matched = any(tok in combined for tok in _STREAM_MATCH_TOKENS)
        if not matched:
            continue
        muted = bool(item.get("mute", False))
        vol_map = item.get("volume") if isinstance(item.get("volume"), dict) else {}
        pcts: list[int] = []
        for ch in vol_map.values():
            if isinstance(ch, dict):
                m = re.search(r"(\d+)\s*%", str(ch.get("value_percent") or ""))
                if m:
                    pcts.append(int(m.group(1)))
        pct = max(pcts) if pcts else (0 if muted else 100)
        low_vol = (not muted) and pct < 10
        label = media_name or app_name or "device_worker.py"
        return OutputMixerState(
            muted=muted,
            low_volume=low_vol,
            volume_pct=pct,
            system_muted=False,
            source="pactl",
            stream_label=label,
            warning_tr=_format_warning(
                muted=muted,
                low_volume=low_vol,
                volume_pct=pct,
                system_muted=False,
                stream_label=label,
            ),
        )
    return None


def _inspect_system_default_sink_muted(timeout_s: float = 0.25) -> bool:
    if not shutil.which("wpctl"):
        return False
    try:
        proc = subprocess.run(
            ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except Exception:
        return False
    if proc.returncode != 0:
        return False
    out = proc.stdout or ""
    if "[MUTED]" in out:
        return True
    m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", out)
    if m:
        try:
            return float(m.group(1)) <= 0.001
        except ValueError:
            pass
    return False


def inspect_yaver_output_mixer_state(
    *,
    stream_properties_path: Path | None = None,
    check_live: bool = False,
    check_system_sink: bool = False,
    worker_pid: int | None = None,
) -> OutputMixerState:
    """Inspect Yaver's KDE/WirePlumber output stream mute & volume strictly read-only."""
    live: OutputMixerState | None = None
    if check_live:
        live = _inspect_live_pactl(worker_pid=worker_pid)
    if live is not None:
        return live

    path = stream_properties_path or wireplumber_stream_properties_path()
    wp_state: OutputMixerState | None = None
    try:
        if path.is_file():
            wp_state = parse_wireplumber_stream_properties(path.read_text(encoding="utf-8", errors="ignore"))
    except OSError:
        wp_state = None
    if wp_state is not None and (wp_state.muted or wp_state.low_volume):
        return wp_state

    sys_muted = _inspect_system_default_sink_muted() if check_system_sink else False
    if sys_muted:
        return OutputMixerState(
            muted=False,
            low_volume=False,
            volume_pct=wp_state.volume_pct if wp_state else 100,
            system_muted=True,
            source="wpctl",
            stream_label=wp_state.stream_label if wp_state else "device_worker.py",
            warning_tr=_format_warning(
                muted=False,
                low_volume=False,
                volume_pct=wp_state.volume_pct if wp_state else 100,
                system_muted=True,
                stream_label=wp_state.stream_label if wp_state else "device_worker.py",
            ),
        )
    return wp_state or OutputMixerState()
