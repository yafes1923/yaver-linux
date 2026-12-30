"""General-purpose local multimedia & YouTube video production capabilities for Yaver Linux.

Reuses exclusively existing installed infrastructure (zero new packages, zero paid APIs,
zero idle RAM/CPU overhead):
  - `/usr/bin/ffmpeg` & `/usr/bin/ffprobe` (shell=False, bounded args, nice(10), VAAPI + libx264)
  - `/usr/bin/gst-launch-1.0` + existing user-authorized KDE Wayland ScreenCast Portal fd/node
  - Existing local `PiperTTS` / `PocketTTS` (offline Turkish/multilingual narration + timestamps)
  - Existing offline Playwright Chromium (HTML5/CSS/SVG motion graphics, animated titles, thumbnails)
  - Existing `FasterWhisperSTT` (optional audio track speech verification)

Preserves editable project timelines (`project.json`, `timeline.json`, `script.md`,
`attribution.json`, `CREDITS.md`, `assets/`, `audio/`, `subtitles/`) inside the active workspace
so subsequent conversational turns can revise scenes, colors, timing, or audio without starting over.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

import base64
import gc
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time
import wave
from typing import Any, Callable

from .contracts import CapabilitySpec, RiskLevel
from ..safety_constitution import _CREDENTIAL_PATH_RE
from ..security import PolicyError

_FFMPEG = "/usr/bin/ffmpeg"
_FFPROBE = "/usr/bin/ffprobe"
_GST_LAUNCH = "/usr/bin/gst-launch-1.0"

_ALLOWED_XFADE_TRANSITIONS = frozenset({
    "fade", "fadeblack", "fadewhite", "dissolve", "smoothleft", "smoothright",
    "smoothup", "smoothdown", "wipeleft", "wiperight", "wipeup", "wipedown",
    "slideleft", "slideright", "circleopen", "circleclose", "zoomin", "diagtl", "diagbr",
})

# Broadcast / YouTube action-safe & title-safe subtitle styles (1920x1080 base; scaled dynamically).
# MarginV=92 keeps captions cleanly above YouTube's bottom player bar & timeline scrubber,
# and MarginL/R=120 keeps lines comfortably inside the 90% title-safe horizontal area.
_SUBTITLE_STYLES: dict[str, dict[str, Any]] = {
    "youtube_clean": {
        "font": "Noto Sans",
        "size": 46,
        "primary": "&H00FFFFFF",
        "secondary": "&H0067E8F9",
        "outline_col": "&H000D1117",
        "back_col": "&H8C0B0E14",
        "bold": -1,
        "spacing": 0.4,
        "border_style": 3,
        "outline": 10.0,
        "shadow": 0.0,
        "margin_l": 120,
        "margin_r": 120,
        "margin_v": 92,
    },
    "cinematic": {
        "font": "Noto Sans",
        "size": 42,
        "primary": "&H00F2F6FA",
        "secondary": "&H0067E8F9",
        "outline_col": "&H000A0D12",
        "back_col": "&H70000000",
        "bold": 0,
        "spacing": 1.0,
        "border_style": 1,
        "outline": 2.8,
        "shadow": 1.8,
        "margin_l": 130,
        "margin_r": 130,
        "margin_v": 96,
    },
    "minimal": {
        "font": "Noto Sans",
        "size": 40,
        "primary": "&H00FFFFFF",
        "secondary": "&H00FFFFFF",
        "outline_col": "&H00000000",
        "back_col": "&H50000000",
        "bold": 0,
        "spacing": 0.2,
        "border_style": 1,
        "outline": 2.2,
        "shadow": 1.2,
        "margin_l": 120,
        "margin_r": 120,
        "margin_v": 86,
    },
}


def _build_ass_style_line(style_name: str, *, width: int = 1920, height: int = 1080) -> str:
    spec = _SUBTITLE_STYLES.get(style_name, _SUBTITLE_STYLES["youtube_clean"])
    scale_y = max(0.5, float(height) / 1080.0)
    scale_x = max(0.5, float(width) / 1920.0)
    fsize = max(22, int(round(spec["size"] * scale_y)))
    ml = max(40, int(round(spec["margin_l"] * scale_x)))
    mr = max(40, int(round(spec["margin_r"] * scale_x)))
    mv = max(44, int(round(spec["margin_v"] * scale_y)))
    outl = round(spec["outline"] * scale_y, 1)
    shad = round(spec["shadow"] * scale_y, 1)
    return (
        f"Style: Default,{spec['font']},{fsize},{spec['primary']},{spec['secondary']},"
        f"{spec['outline_col']},{spec['back_col']},{spec['bold']},0,0,0,100,100,"
        f"{spec['spacing']},0,{spec['border_style']},{outl},{shad},2,{ml},{mr},{mv},1"
    )


def _nice_preexec() -> None:
    try:
        os.nice(10)
    except OSError:
        pass


def _fmt_srt_time(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000.0)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_ass_time(seconds: float) -> str:
    cs = max(0, int(round(seconds * 100.0)))
    h, rem = divmod(cs, 360_000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    s = " ".join(str(text or "").split()).strip()
    return s.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _escape_ffmpeg_filter_path(path: Path) -> str:
    # Escape characters special to FFmpeg filtergraph arguments (colon, backslash, single quote, brackets)
    s = str(path.resolve())
    for ch in ("\\", ":", "'", "[", "]"):
        s = s.replace(ch, f"\\{ch}")
    return s


def _wrap_subtitle_chunks(text: str, max_chars: int = 44, max_lines: int = 2) -> list[str]:
    """Wrap subtitle text into clean 1-2 line chunks without ever dropping trailing words."""
    words = " ".join(str(text or "").split()).split()
    if not words:
        return []
    lines: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for w in words:
        if cur and cur_len + 1 + len(w) > max_chars:
            lines.append(" ".join(cur))
            cur = [w]
            cur_len = len(w)
        else:
            cur.append(w)
            cur_len += (1 if cur_len else 0) + len(w)
    if cur:
        lines.append(" ".join(cur))
    chunks: list[str] = []
    for i in range(0, len(lines), max(1, int(max_lines))):
        chunks.append("\n".join(lines[i:i + max(1, int(max_lines))]))
    return chunks


def _write_srt_and_ass(
    cues: list[dict[str, Any]],
    srt_path: Path,
    ass_path: Path,
    *,
    width: int = 1920,
    height: int = 1080,
    style_name: str = "youtube_clean",
) -> None:
    srt_lines: list[str] = []
    style_line = _build_ass_style_line(style_name, width=width, height=height)
    ass_lines: list[str] = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {int(width)}",
        f"PlayResY: {int(height)}",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        style_line,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    srt_idx = 0
    for cue in cues:
        chunks = _wrap_subtitle_chunks(str(cue.get("text") or ""), max_chars=44, max_lines=2)
        if not chunks:
            continue
        t0 = float(cue.get("start_s", 0.0))
        t1 = max(t0 + 0.2, float(cue.get("end_s", t0 + 1.0)))
        span = t1 - t0
        weights = [max(1, len(c.replace("\n", " "))) for c in chunks]
        total_w = float(sum(weights))
        cur_t = t0
        for ci, (chunk, w) in enumerate(zip(chunks, weights)):
            sub_t0 = cur_t
            sub_t1 = t1 if ci == len(chunks) - 1 else min(t1, cur_t + span * (w / total_w))
            cur_t = sub_t1
            srt_idx += 1
            srt_lines.append(f"{srt_idx}\n{_fmt_srt_time(sub_t0)} --> {_fmt_srt_time(sub_t1)}\n{chunk}\n")
            ass_txt = _escape_ass_text(chunk.replace("\n", "\\N")).replace("\\\\N", "\\N")
            ass_lines.append(f"Dialogue: 0,{_fmt_ass_time(sub_t0)},{_fmt_ass_time(sub_t1)},Default,,0,0,0,,{ass_txt}")
    srt_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
    ass_path.write_text("\n".join(ass_lines) + "\n", encoding="utf-8")


class OutsideWorkspace(PolicyError):
    """The path is a plain one, only not under a folder the video tools may write to."""


class VideoStudioService:
    """Workspace-bounded, zero-idle-cost multimedia production tools."""

    def __init__(
        self,
        *,
        workspace_root_fn: Callable[[], str],
        default_workspace: Path | None = None,
        screen_share_getter: Callable[[], Any] | None = None,
        tts_model_getter: Callable[[], str] | None = None,
        stt_model_getter: Callable[[], str] | None = None,
        preferences_getter: Callable[[], dict[str, Any]] | None = None,
        file_service=None,
    ) -> None:
        self._workspace_root_fn = workspace_root_fn
        self._default_workspace = default_workspace
        self._screen_share_getter = screen_share_getter
        self._tts_model_getter = tts_model_getter
        self._stt_model_getter = stt_model_getter
        self._preferences_getter = preferences_getter
        self._file_service = file_service
        self._vaapi_usable: bool | None = None

    def _record_artifact(self, path: Path, *, capability: str, ctx: dict[str, Any] | None = None, ws: Path | None = None) -> None:
        fs = self._file_service
        if fs is None or not hasattr(fs, "record_jarvis_artifact"):
            return
        try:
            cid = str((ctx or {}).get("conversation_id") or "")
            fs.record_jarvis_artifact(path, capability=capability, conversation_id=cid, root_override=ws)
        except Exception:
            pass

    # ---- Workspace & Project Helpers ----

    def _workspace(self, ctx: dict[str, Any] | None = None, *, create_default: bool = True) -> Path:
        raw = str((ctx or {}).get("workspace_root") or self._workspace_root_fn() or "").strip()
        if not raw:
            if self._default_workspace is None:
                raise PolicyError("Video üretimi için aktif bir çalışma alanı klasörü tanımlı olmalı.")
            if self._default_workspace.is_symlink():
                raise PolicyError("Video çalışma alanı sembolik bağlantı olamaz.")
            if create_default:
                self._default_workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
            return self._default_workspace.resolve()
        ws = Path(raw).resolve()
        if not ws.is_dir():
            raise PolicyError(f"Çalışma alanı klasörü bulunamadı: {ws}")
        return ws

    @staticmethod
    def _home_dir() -> Path:
        return Path.home()

    @staticmethod
    def _videos_dir() -> Path | None:
        """The owner's XDG Videos folder (e.g. ~/Videolar): the natural place for a finished video."""
        try:
            out = subprocess.run(["xdg-user-dir", "VIDEOS"], capture_output=True, text=True, timeout=2,
                                 check=False).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            out = ""
        cand = Path(out) if out else Path.home() / "Videos"
        home = Path.home()
        # xdg-user-dir falls back to $HOME itself when unset; never widen access to the whole home.
        return cand if cand.is_dir() and cand.resolve() != home.resolve() else None

    def _resolve_ws_path(self, rel_or_abs: str, ws: Path, *, must_exist: bool = False) -> Path:
        raw = str(rel_or_abs or "").strip()
        if not raw:
            raise PolicyError("Dosya yolu boş olamaz.")
        if _CREDENTIAL_PATH_RE.search(raw):
            raise PolicyError("Güvenlik nedeniyle hassas kimlik/sistem yollarına erişilemez.")
        if raw == "~" or raw.startswith("~/"):
            # Never create a literal "~" folder inside the workspace.
            raw = str(self._home_dir() / raw[2:]) if raw != "~" else str(self._home_dir())
        cand = Path(raw)
        if not cand.is_absolute():
            cand = ws / cand
        roots = [ws.resolve()]
        videos = self._videos_dir()
        if videos is not None:
            roots.append(videos.resolve())
        lexical = Path(os.path.normpath(str(cand)))
        root = next((r for r in roots if lexical == r or r in lexical.parents), None)
        if root is None:
            raise OutsideWorkspace("Video araçları yalnızca aktif çalışma alanında veya Videolar klasöründe dosya okuyup yazabilir. "
                              f"Çıktıyı göreli adla üret (ör. {(Path(raw).name or 'gorsel.png')[:60]}), sonra files_copy ile istenen klasöre koy.")
        # Reject symlinks along existing components
        probe = lexical
        while probe != root and probe.parent != probe:
            if probe.is_symlink():
                raise PolicyError(f"Sembolik bağlantı hedefi reddedildi: {probe.name}")
            probe = probe.parent
        resolved = lexical.resolve()
        if not (resolved == root or root in resolved.parents):
            raise PolicyError("Video araçları yalnızca aktif çalışma alanında veya Videolar klasöründe dosya okuyup yazabilir.")
        if must_exist and not resolved.exists():
            raise PolicyError(f"Girdi dosyası bulunamadı: {raw}")
        return resolved

    def _black_fraction(self, path: Path, duration_s: float) -> float:
        """Share of the video that ffmpeg blackdetect reports as black (0.0-1.0)."""
        if duration_s <= 0:
            return 0.0
        _, _, err = self._run_proc(
            [_FFMPEG, "-hide_banner", "-i", str(path), "-vf", "blackdetect=d=0.1:pix_th=0.10", "-an", "-f", "null", "-"],
            timeout_s=60.0,
        )
        total = sum(float(x) for x in re.findall(r"black_duration:\s*([0-9.]+)", err or ""))
        return max(0.0, min(1.0, total / duration_s))

    @staticmethod
    def _rel(path: Path, ws: Path) -> str:
        """Workspace-relative path when inside the workspace, else the absolute path (e.g. ~/Videolar)."""
        try:
            return str(Path(path).relative_to(ws))
        except ValueError:
            return str(path)

    def _project_output(self, value: str, default: str, proj: Path, ws: Path) -> Path:
        """A tool's default output path lives inside the chosen project, not in a fixed folder."""
        if str(value or "").strip() in ("", default):
            rel = Path(default).relative_to("video_project")
            return self._resolve_ws_path(str(proj / rel), ws)
        return self._resolve_ws_path(value, ws)

    def _project_root(self, project_dir: str, ws: Path) -> Path:
        clean = str(project_dir or "video_project").strip() or "video_project"
        p = self._resolve_ws_path(clean, ws, must_exist=False)
        p.mkdir(parents=True, exist_ok=True)
        return p

    def _update_project_manifest(self, proj_dir: Path, patch: dict[str, Any]) -> Path:
        manifest_path = proj_dir / "project.json"
        doc: dict[str, Any] = {
            "schema": "jarvis-video-project-v1",
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "assets": [],
            "recordings": [],
            "audio_tracks": [],
            "subtitles": [],
            "attributions": [],
            "renders": [],
        }
        if manifest_path.is_file():
            try:
                loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    doc.update(loaded)
            except Exception:
                pass
        doc["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        for key, val in patch.items():
            if key in ("assets", "recordings", "audio_tracks", "subtitles", "attributions", "renders", "previous_versions") and isinstance(val, list):
                existing = list(doc.get(key) or [])
                for item in val:
                    if item not in existing:
                        existing.append(item)
                doc[key] = existing[-64:]
            else:
                doc[key] = val
        manifest_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        self._write_credits_md(proj_dir, doc.get("attributions") or [])
        return manifest_path

    @staticmethod
    def _write_credits_md(proj_dir: Path, attributions: list[dict[str, Any]]) -> None:
        if not attributions:
            return
        (proj_dir / "attribution.json").write_text(
            json.dumps(attributions, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        lines = ["# Medya Lisans ve Atıf Kayıtları\n"]
        for a in attributions:
            asset = str(a.get("asset") or "-")
            lic = str(a.get("license") or "Belirtilmedi")
            author = str(a.get("author") or a.get("source") or "Yerel")
            url = str(a.get("url") or "")
            url_part = f" · {url}" if url else ""
            lines.append(f"- **{asset}** — Lisans: `{lic}` · Kaynak/Üretici: {author}{url_part}")
        (proj_dir / "CREDITS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _run_proc(
        self,
        cmd: list[str],
        *,
        timeout_s: float = 180.0,
        cancel_event=None,
        cwd: Path | None = None,
    ) -> tuple[int, str, str]:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(cwd) if cwd else None,
            preexec_fn=_nice_preexec,
        )
        t0 = time.monotonic()
        while True:
            rc = proc.poll()
            if rc is not None:
                out_b, err_b = proc.communicate()
                return rc, out_b.decode("utf-8", errors="replace"), err_b.decode("utf-8", errors="replace")
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise PolicyError("Medya işlemi kullanıcı tarafından iptal edildi.")
            if (time.monotonic() - t0) > timeout_s:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise PolicyError(f"Medya işlemi zaman aşımına uğradı ({int(timeout_s)} sn).")
            time.sleep(0.08)

    def _probe_media(self, path: Path) -> dict[str, Any]:
        if not Path(_FFPROBE).is_file():
            return {"ok": False, "error": "ffprobe kurulu değil."}
        rc, out, err = self._run_proc(
            [_FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            timeout_s=15.0,
        )
        if rc != 0:
            return {"ok": False, "error": err.strip()[:240] or "ffprobe başarısız."}
        try:
            info = json.loads(out)
        except Exception as exc:
            return {"ok": False, "error": f"ffprobe JSON hatası: {exc}"}
        streams = list(info.get("streams") or [])
        fmt = info.get("format") or {}
        v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
        fps_val = 0.0
        if v_stream:
            raw_fps = str(v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "0/1")
            if "/" in raw_fps:
                num, den = raw_fps.split("/", 1)
                if float(den or 0) > 0:
                    fps_val = round(float(num) / float(den), 2)
        return {
            "ok": True,
            "duration_s": round(float(fmt.get("duration") or 0.0), 3),
            "size_bytes": int(fmt.get("size") or (path.stat().st_size if path.is_file() else 0)),
            "bitrate_kbps": round(float(fmt.get("bit_rate") or 0.0) / 1000.0, 1),
            "has_video": v_stream is not None,
            "has_audio": a_stream is not None,
            "video_codec": str(v_stream.get("codec_name") or "") if v_stream else "",
            "width": int(v_stream.get("width") or 0) if v_stream else 0,
            "height": int(v_stream.get("height") or 0) if v_stream else 0,
            "fps": fps_val,
            "audio_codec": str(a_stream.get("codec_name") or "") if a_stream else "",
            "audio_sample_rate": int(a_stream.get("sample_rate") or 0) if a_stream else 0,
        }

    def _can_use_vaapi(self) -> bool:
        if self._vaapi_usable is not None:
            return self._vaapi_usable
        if not Path("/dev/dri/renderD128").exists() or not Path(_FFMPEG).is_file():
            self._vaapi_usable = False
            return False
        try:
            rc, _, _ = self._run_proc(
                [
                    _FFMPEG, "-hide_banner", "-loglevel", "error",
                    "-vaapi_device", "/dev/dri/renderD128",
                    "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.1:r=10",
                    "-vf", "format=nv12,hwupload",
                    "-c:v", "h264_vaapi", "-f", "null", "-",
                ],
                timeout_s=8.0,
            )
            self._vaapi_usable = (rc == 0)
        except Exception:
            self._vaapi_usable = False
        return self._vaapi_usable

    def _resolve_tts_model(self) -> Path:
        candidates: list[str] = []
        if callable(self._tts_model_getter):
            try:
                val = str(self._tts_model_getter() or "").strip()
                if val:
                    candidates.append(val)
            except Exception:
                pass
        repo_models = _yaver_root() / ".models"
        candidates.append(str(repo_models / "tr_TR-dfki-medium.onnx"))
        for c in candidates:
            p = Path(c)
            if p.is_file() and Path(str(p) + ".json").is_file():
                return p
        raise PolicyError("Yerel Piper TTS modeli (.models/tr_TR-dfki-medium.onnx) bulunamadı.")

    # ---- Tool 1: video.record_screen ----

    _stream_ready_wait_s: float = 5.0

    def record_screen(
        self,
        *,
        output_path: str = "video_project/recordings/segment_01.mp4",
        duration_s: float = 10.0,
        fps: int = 30,
        project_dir: str = "video_project",
        segment_name: str = "",
        ctx: dict[str, Any] | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        ws = self._workspace(ctx)
        out_path = self._project_output(output_path, "video_project/recordings/segment_01.mp4", self._project_root(project_dir, ws), ws)
        if out_path.suffix.lower() != ".mp4":
            raise PolicyError("Ekran kaydı çıktı dosyası .mp4 uzantılı olmalıdır.")
        dur = max(1.0, min(300.0, float(duration_s)))
        fps_i = max(15, min(60, int(fps)))

        ss = self._screen_share_getter() if callable(self._screen_share_getter) else None
        # Dec 6: right after a (restored) share is approved the session may report active before
        # its PipeWire fd/stream id arrive; a record call in that window failed in 1 ms. Wait briefly.
        deadline = time.monotonic() + float(self._stream_ready_wait_s)
        while ss is not None and (getattr(ss, "active", False) or getattr(ss, "pending", False)) and not (
            int(getattr(ss, "fd", -1)) >= 0 and list(getattr(ss, "streams", ()) or ())
        ) and time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.wait(0.1):
                break
            if cancel_event is None:
                time.sleep(0.1)
        if ss is None or not getattr(ss, "active", False):
            return {
                "ok": False,
                "verified": False,
                "requires_screen_share": True,
                "error": "KDE Wayland ekran kaydı için önce kullanıcı onaylı ekran paylaşımı (ScreenCast) etkin olmalıdır.",
                "summary": "Aktif KDE ScreenCast oturumu yok; izin atlanmadı. Önce `desktop_screen_share_start` ile ekran paylaşımı açılmalıdır.",
            }
        fd = int(getattr(ss, "fd", -1))
        streams = list(getattr(ss, "streams", ()) or ())
        node_id = int(streams[0][0]) if streams and isinstance(streams[0], (list, tuple)) and streams[0] else 0
        if fd < 0 or node_id <= 0:
            return {
                "ok": False,
                "verified": False,
                "error": "Aktif ScreenCast akışının PipeWire tanıtıcısı doğrulanamadı.",
                "summary": "PipeWire akış kimliği alınamadığı için kayıt başlatılmadı.",
            }
        if not Path(_GST_LAUNCH).is_file() or not Path(_FFMPEG).is_file():
            return {
                "ok": False,
                "verified": False,
                "error": "gst-launch-1.0 veya ffmpeg kurulu değil.",
                "summary": "Gerekli GStreamer/FFmpeg ikilileri bulunamadı.",
            }

        out_path.parent.mkdir(parents=True, exist_ok=True)
        # Pause Yaver's 2-fps vision frame reader so only ONE pipewiresrc consumer reads KWin's node
        live_reader = getattr(ss, "_live_stream", None)
        was_live_running = bool(live_reader is not None and getattr(live_reader, "running", False))
        if was_live_running:
            try:
                live_reader.stop()
                time.sleep(0.15)
            except Exception:
                pass

        dup_fd = os.dup(fd)
        t0 = time.monotonic()
        gst_proc = None
        ff_proc = None
        try:
            os.set_inheritable(dup_fd, True)
            gst_cmd = [
                _GST_LAUNCH, "-q", "-e",
                "pipewiresrc", f"fd={dup_fd}", f"path={node_id}",
                "do-timestamp=true", "always-copy=true", "keepalive-time=100",
                # KWin offers its own (damage-driven) frame rate; forcing framerate straight on
                # pipewiresrc fails negotiation ("no more input formats") and yields a black file.
                # videorate converts whatever KWin sends into a constant-rate stream instead.
                "!", "videorate",
                "!", f"video/x-raw,framerate={fps_i}/1",
                "!", "videoconvert",
                "!", "video/x-raw,format=I420",
                "!", "x264enc", "tune=zerolatency", "speed-preset=veryfast",
                "bitrate=6000", "key-int-max=60", "byte-stream=true",
                "!", "fdsink", "fd=1",
            ]
            ff_cmd = [
                _FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "h264", "-r", str(fps_i), "-i", "pipe:0",
                "-c:v", "copy", "-movflags", "+faststart", str(out_path),
            ]
            gst_proc = subprocess.Popen(
                gst_cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                pass_fds=(dup_fd,),
                preexec_fn=_nice_preexec,
            )
            os.close(dup_fd)
            dup_fd = -1
            ff_proc = subprocess.Popen(
                ff_cmd,
                stdin=gst_proc.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                preexec_fn=_nice_preexec,
            )
            if gst_proc.stdout is not None:
                gst_proc.stdout.close()

            deadline = time.monotonic() + dur
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    break
                if gst_proc.poll() is not None:
                    break
                time.sleep(0.08)

            # Graceful EOS via SIGINT so x264enc flushes and ffmpeg writes clean moov atom
            if gst_proc.poll() is None:
                gst_proc.send_signal(signal.SIGINT)
            try:
                gst_proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                gst_proc.terminate()
                gst_proc.wait(timeout=2.0)
            try:
                _, ff_err = ff_proc.communicate(timeout=10.0)
            except subprocess.TimeoutExpired:
                ff_proc.terminate()
                _, ff_err = ff_proc.communicate(timeout=3.0)
        finally:
            if dup_fd >= 0:
                try:
                    os.close(dup_fd)
                except OSError:
                    pass
            if was_live_running and live_reader is not None:
                try:
                    live_reader.start()
                except Exception:
                    pass

        probe = self._probe_media(out_path) if out_path.is_file() else {"ok": False, "error": "Kayıt dosyası oluşmadı."}
        ok = bool(probe.get("ok") and probe.get("has_video") and float(probe.get("duration_s", 0.0)) >= 0.4)
        black_fraction = self._black_fraction(out_path, float(probe.get("duration_s") or 0.0)) if ok else 0.0
        if ok and black_fraction >= 0.8:
            # A playable file of black frames is not a screen recording: never report it as verified.
            ok = False
            probe = dict(probe, error=(
                f"Kaydın %{round(black_fraction * 100)}'i siyah kare: PipeWire akışı görüntü vermedi "
                "(paylaşılan ekran/pencere kapalı, kilitli veya akış biçimi uyuşmadı). Kayıt doğrulanmadı."))
        elapsed_s = round(time.monotonic() - t0, 2)
        if ok:
            proj = self._project_root(project_dir, ws)
            rel_out = self._rel(out_path, ws)
            manifest = self._update_project_manifest(proj, {
                "recordings": [{
                    "name": segment_name or out_path.stem,
                    "path": rel_out,
                    "duration_s": probe["duration_s"],
                    "width": probe["width"],
                    "height": probe["height"],
                    "fps": probe["fps"],
                }],
                "attributions": [{
                    "asset": rel_out,
                    "source": "KDE Wayland ScreenCast (Yerel ekran kaydı)",
                    "license": "Owner-recorded local screen capture",
                }],
            })
            self._record_artifact(out_path, capability="video.record_screen", ctx=ctx, ws=ws)
            self._record_artifact(proj, capability="video.record_screen", ctx=ctx, ws=ws)
        return {
            "ok": ok,
            "verified": ok,
            "path": str(out_path),
            "relative_path": self._rel(out_path, ws),
            **({"project_dir": str(proj), "project_manifest": str(manifest)} if ok else {}),
            "workspace_root": str(ws),
            "elapsed_s": elapsed_s,
            "probe": probe,
            "summary": (
                f"KDE Wayland ekran kaydı tamamlandı ve doğrulandı: {out_path.name} "
                f"({probe.get('width')}x{probe.get('height')}, {probe.get('duration_s')} sn)."
                if ok else f"Ekran kaydı doğrulanamadı: {probe.get('error', 'boş çıktı')}"
            ),
        }

    # ---- Tool 2: video.tts_export ----

    def _preserve_existing_version(self, out_path: Path, proj_dir: Path, ws: Path) -> str:
        """Archive an existing rendered video into `<proj_dir>/versions/` before overwriting."""
        if not out_path.is_file() or out_path.stat().st_size == 0:
            return ""
        versions_dir = proj_dir / "versions"
        versions_dir.mkdir(parents=True, exist_ok=True)
        existing = sorted(versions_dir.glob(f"{out_path.stem}_v*{out_path.suffix}"))
        next_num = len(existing) + 1
        stamp = time.strftime("%Y%m%d_%H%M%S")
        archive_path = versions_dir / f"{out_path.stem}_v{next_num:03d}_{stamp}{out_path.suffix}"
        shutil.copy2(out_path, archive_path)
        return self._rel(archive_path, ws)

    def _effective_preferences(self) -> dict[str, Any]:
        vals: dict[str, Any] = {}
        if callable(self._preferences_getter):
            try:
                got = self._preferences_getter()
                if isinstance(got, dict):
                    vals.update(got)
            except Exception:
                pass
        if not vals:
            try:
                from ..preferences import Preferences
                vals.update(Preferences().values)
            except Exception:
                pass
        if callable(self._tts_model_getter):
            try:
                tm = str(self._tts_model_getter() or "").strip()
                if tm and not vals.get("ttsModel"):
                    vals["ttsModel"] = tm
            except Exception:
                pass
        return vals

    def tts_export(
        self,
        *,
        segments: list[dict[str, Any]] | None = None,
        text: str = "",
        output_wav: str = "video_project/audio/narration.wav",
        project_dir: str = "video_project",
        speed: float | None = None,
        language: str = "tr",
        pronunciation_overrides: dict[str, str] | None = None,
        generate_subtitles: bool = True,
        subtitle_style: str = "youtube_clean",
        ctx: dict[str, Any] | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        ws = self._workspace(ctx)
        proj = self._project_root(project_dir, ws)
        out_wav = self._project_output(output_wav, "video_project/audio/narration.wav", proj, ws)
        if out_wav.suffix.lower() != ".wav":
            raise PolicyError("TTS ses dışa aktarımı .wav uzantılı olmalıdır.")
        seg_list: list[dict[str, Any]] = []
        if segments:
            for idx, item in enumerate(segments[:40], start=1):
                if not isinstance(item, dict):
                    continue
                t = " ".join(str(item.get("text") or "").split()).strip()
                if not t:
                    continue
                seg_list.append({
                    "id": re.sub(r"[^a-zA-Z0-9_-]+", "_", str(item.get("id") or f"seg_{idx:02d}")).strip("_") or f"seg_{idx:02d}",
                    "text": t,
                    "pause_after_s": max(0.0, min(5.0, float(item.get("pause_after_s", 0.35)))),
                })
        elif str(text or "").strip():
            # Split long single text cleanly by sentences/paragraphs for accurate subtitle cues
            raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n+", str(text).strip()) if p.strip()]
            for idx, part in enumerate(raw_parts[:40], start=1):
                seg_list.append({"id": f"seg_{idx:02d}", "text": part, "pause_after_s": 0.30})
        if not seg_list:
            raise PolicyError("Seslendirilecek en az bir metin veya bölüm verilmelidir.")

        prefs = self._effective_preferences()
        from ..audio.configured_tts import ConfiguredTTSSynthesizer

        out_wav.parent.mkdir(parents=True, exist_ok=True)
        seg_dir = out_wav.parent / "segments"
        seg_dir.mkdir(parents=True, exist_ok=True)

        all_pcm = bytearray()
        sample_rate = 24000
        cues: list[dict[str, Any]] = []
        cursor_s = 0.0
        script_lines = ["# Video Anlatım Metni\n"]
        engine_used = ""
        voice_used = ""

        with ConfiguredTTSSynthesizer(
            prefs,
            language=language or str(prefs.get("defaultLanguage") or "tr"),
            speed=speed,
            pronunciation_overrides=pronunciation_overrides,
        ) as synth:
            for seg in seg_list:
                if cancel_event is not None and cancel_event.is_set():
                    raise PolicyError("TTS dışa aktarımı iptal edildi.")
                pcm, sr, spoken = synth.synthesize(seg["text"], cancel_event=cancel_event)
                engine_used = synth.last_engine
                voice_used = synth.last_voice
                sample_rate = int(sr)
                dur_s = len(pcm) / float(sample_rate * 2)
                seg_wav = seg_dir / f"{seg['id']}.wav"
                with wave.open(str(seg_wav), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(sample_rate)
                    wf.writeframes(pcm)
                start_s = round(cursor_s, 3)
                end_s = round(cursor_s + dur_s, 3)
                # Preserve exact written spelling in `text` (subtitles/script) while recording normalized `spoken_text`
                cues.append({
                    "id": seg["id"],
                    "text": seg["text"],
                    "spoken_text": spoken,
                    "start_s": start_s,
                    "end_s": end_s,
                    "duration_s": round(dur_s, 3),
                    "wav_path": self._rel(seg_wav, ws),
                })
                script_lines.append(f"## {seg['id']} ({start_s:.2f}s – {end_s:.2f}s)\n{seg['text']}\n")
                all_pcm.extend(pcm)
                pause_s = float(seg["pause_after_s"])
                if pause_s > 0:
                    pause_frames = int(round(pause_s * sample_rate))
                    all_pcm.extend(b"\x00\x00" * pause_frames)
                cursor_s += dur_s + pause_s

        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(bytes(all_pcm))

        total_duration_s = round(len(all_pcm) / float(sample_rate * 2), 3)
        script_path = proj / "script.md"
        script_path.write_text("\n".join(script_lines), encoding="utf-8")

        srt_rel = ""
        ass_rel = ""
        if generate_subtitles:
            srt_path = proj / "subtitles" / "captions.srt"
            ass_path = proj / "subtitles" / "captions.ass"
            _write_srt_and_ass(cues, srt_path, ass_path, style_name=subtitle_style)
            srt_rel = self._rel(srt_path, ws)
            ass_rel = self._rel(ass_path, ws)

        rel_wav = self._rel(out_wav, ws)
        engine_label = f"Yaver Yapılandırılmış TTS ({engine_used or 'local'}: {voice_used or 'default'})"
        manifest = self._update_project_manifest(proj, {
            "script_path": self._rel(script_path, ws),
            "audio_tracks": [{
                "kind": "narration",
                "path": rel_wav,
                "engine": engine_used,
                "voice": voice_used,
                "duration_s": total_duration_s,
                "sample_rate": sample_rate,
                "segments": cues,
            }],
            "subtitles": ([srt_rel, ass_rel] if generate_subtitles else []),
            "attributions": [{
                "asset": rel_wav,
                "source": engine_label,
                "license": "Local offline TTS synthesis (configured Yaver voice)",
            }],
        })
        verified_wav = out_wav.is_file() and out_wav.stat().st_size > 44
        if verified_wav:
            self._record_artifact(out_wav, capability="video.tts_export", ctx=ctx, ws=ws)
            self._record_artifact(proj, capability="video.tts_export", ctx=ctx, ws=ws)
            if generate_subtitles:
                self._record_artifact(srt_path, capability="video.tts_export", ctx=ctx, ws=ws)
                self._record_artifact(ass_path, capability="video.tts_export", ctx=ctx, ws=ws)
        return {
            "ok": True,
            "verified": verified_wav,
            "path": str(out_wav),
            "relative_path": rel_wav,
            "engine": engine_used,
            "voice": voice_used,
            "duration_s": total_duration_s,
            "sample_rate": sample_rate,
            "segments": cues,
            "srt_path": srt_rel,
            "ass_path": ass_rel,
            "script_path": self._rel(script_path, ws),
            "project_manifest": self._rel(manifest, ws),
            "project_dir": str(proj),
            "workspace_root": str(ws),
            "summary": (
                f"Yaver sesiyle TTS seslendirme dışa aktarıldı: {out_wav.name} "
                f"({engine_used}/{voice_used}, {total_duration_s:.1f} sn, {len(cues)} bölüm"
                + (f", altyazılar: {ass_rel}" if ass_rel else "")
                + ")."
            ),
        }

    # ---- Tool 3: video.render_motion_graphic ----

    def _inline_local_html_images(self, html_text: str, ws: Path, base_dir: Path) -> str:
        """Inline safe local <img src="..."> assets as base64 data URIs for offline Chromium rendering."""
        import base64
        import html as _html
        from urllib.parse import unquote, urlparse

        img_tag_re = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
        src_attr_re = re.compile(r"""(\bsrc\s*=\s*)(["'])([^"']+)\2""", re.IGNORECASE)
        mime_map = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
        inlined = 0

        def _repl(tag_match: re.Match[str]) -> str:
            nonlocal inlined
            tag = tag_match.group(0)
            src_m = src_attr_re.search(tag)
            if not src_m or inlined >= 16:
                return tag
            raw_ref = _html.unescape(src_m.group(3)).strip()
            if not raw_ref or raw_ref.startswith(("data:", "http://", "https://")):
                return tag
            ref_path = unquote(urlparse(raw_ref).path) if raw_ref.startswith("file://") else raw_ref
            candidates = [Path(ref_path)] if Path(ref_path).is_absolute() else [base_dir / ref_path, ws / ref_path]
            resolved: Path | None = None
            for cand in candidates:
                try:
                    resolved = self._resolve_ws_path(str(cand), ws, must_exist=True)
                    if resolved.is_file():
                        break
                    resolved = None
                except Exception:
                    resolved = None
            if resolved is None:
                return tag
            mime = mime_map.get(resolved.suffix.lower())
            if not mime:
                return tag
            try:
                data = resolved.read_bytes()
                if not data or len(data) > 8 * 1024 * 1024:
                    return tag
            except OSError:
                return tag
            inlined += 1
            b64 = base64.b64encode(data).decode("ascii")
            return src_attr_re.sub(lambda m: f'{m.group(1)}"data:{mime};base64,{b64}"', tag, count=1)

        return img_tag_re.sub(_repl, html_text)

    def render_motion_graphic(
        self,
        *,
        html: str,
        output_path: str,
        width: int = 1920,
        height: int = 1080,
        duration_s: float = 5.0,
        fps: int = 30,
        project_dir: str = "video_project",
        asset_name: str = "",
        license_note: str = "Locally rendered HTML/CSS/SVG graphic (Yaver Video Studio)",
        ctx: dict[str, Any] | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        ws = self._workspace(ctx)
        proj = self._project_root(project_dir, ws)
        wanted = ""
        try:
            out_path = self._resolve_ws_path(output_path, ws, must_exist=False)
        except OutsideWorkspace:
            # Render it here all the same: a refusal made the model write the whole page again (9 seconds). Putting it
            # into the asked folder stays a separate, checked file operation.
            wanted = str(output_path).strip()
            out_path = self._resolve_ws_path(Path(wanted).name, ws, must_exist=False)
        ext = out_path.suffix.lower()
        if ext not in (".png", ".mp4"):
            raise PolicyError("Hareketli grafik/kapak çıktısı .png veya .mp4 olmalıdır.")
        w = max(320, min(3840, int(width)))
        h = max(240, min(2160, int(height)))
        dur = max(0.5, min(30.0, float(duration_s)))
        fps_i = max(15, min(60, int(fps)))
        raw_html = str(html or "").strip()
        if not raw_html or len(raw_html) > 120_000:
            raise PolicyError("HTML içeriği geçersiz veya 120 KB sınırını aşıyor.")

        # Inline safe workspace-local <img src="..."> images as data URIs so strictly offline
        # Chromium (page.route abort) renders local photos cleanly without broken-image icons.
        inlined_html = self._inline_local_html_images(raw_html, ws, out_path.parent)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        html_source_path = out_path.with_suffix(".html")
        html_source_path.write_text(raw_html, encoding="utf-8")

        from .browser import _find_playwright_browsers_dir
        from playwright.sync_api import sync_playwright

        pw_browsers_dir = _find_playwright_browsers_dir()
        if pw_browsers_dir is not None and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(pw_browsers_dir)

        t0 = time.monotonic()
        with sync_playwright() as pw:
            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-gpu-sandbox", "--disable-dev-shm-usage"],
            }
            if pw_browsers_dir is None and Path("/usr/bin/brave").is_file():
                launch_kwargs["executable_path"] = "/usr/bin/brave"
            browser = pw.chromium.launch(**launch_kwargs)
            try:
                if ext == ".png":
                    context = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=1)
                    page = context.new_page()
                    # Strictly OFFLINE: block all external network requests!
                    page.route("**/*", lambda route: route.abort())
                    page.set_content(inlined_html, wait_until="load")
                    page.wait_for_timeout(250)
                    page.screenshot(path=str(out_path), type="png", full_page=False)
                    context.close()
                else:
                    with tempfile.TemporaryDirectory(prefix="jarvis-mg-") as td:
                        context = browser.new_context(
                            viewport={"width": w, "height": h},
                            record_video_dir=td,
                            record_video_size={"width": w, "height": h},
                        )
                        page = context.new_page()
                        page.route("**/*", lambda route: route.abort())
                        page.set_content(inlined_html, wait_until="load")
                        # Let CSS/SVG animations play out for exact duration
                        steps = max(1, int(round(dur / 0.1)))
                        for _ in range(steps):
                            if cancel_event is not None and cancel_event.is_set():
                                break
                            page.wait_for_timeout(100)
                        video_obj = page.video
                        page.close()
                        webm_path = Path(video_obj.path()) if video_obj is not None else None
                        context.close()
                        if webm_path is None or not webm_path.is_file():
                            raise PolicyError("Playwright hareketli grafik video kaydı üretilemedi.")
                        # Transcode cleanly to exact target fps, duration, yuv420p MP4
                        rc, _, err = self._run_proc(
                            [
                                _FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                                "-i", str(webm_path),
                                "-t", f"{dur:.3f}",
                                "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,fps={fps_i}",
                                "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                                "-pix_fmt", "yuv420p", "-an", "-threads", "4",
                                "-movflags", "+faststart", str(out_path),
                            ],
                            timeout_s=60.0,
                            cancel_event=cancel_event,
                        )
                        if rc != 0:
                            raise PolicyError(f"Hareketli grafik MP4 dönüştürme hatası: {err.strip()[:220]}")
            finally:
                browser.close()

        elapsed_s = round(time.monotonic() - t0, 2)
        rel_out = self._rel(out_path, ws)
        rel_html = self._rel(html_source_path, ws)
        if ext == ".png":
            from PIL import Image
            with Image.open(out_path) as im:
                iw, ih = im.size
            ok = iw > 0 and ih > 0
            meta = {"width": iw, "height": ih, "bytes": out_path.stat().st_size}
        else:
            probe = self._probe_media(out_path)
            ok = bool(probe.get("ok") and probe.get("has_video"))
            meta = probe

        if ok:
            self._update_project_manifest(proj, {
                "assets": [{
                    "name": asset_name or out_path.stem,
                    "kind": "thumbnail_or_card" if ext == ".png" else "motion_graphic",
                    "path": rel_out,
                    "editable_source": rel_html,
                    **meta,
                }],
                "attributions": [{
                    "asset": rel_out,
                    "source": "Yaver Video Studio (Çevrimdışı HTML/CSS/SVG)",
                    "license": license_note,
                }],
            })
            self._record_artifact(out_path, capability="video.render_motion_graphic", ctx=ctx, ws=ws)
            self._record_artifact(html_source_path, capability="video.render_motion_graphic", ctx=ctx, ws=ws)
        if ok and wanted:
            # Not done until the copy exists: the turn's outcome check then waits for the file the user named.
            note = (f"Görsel hazır ve doğrulandı, yalnız istenen klasöre yazılamadı. Yeniden üretme; files_copy ile {out_path} "
                    f"dosyasını {wanted} yoluna kopyala.")
            return {"ok": False, "verified": False, "path": str(out_path), "relative_path": rel_out, "editable_source": rel_html,
                    "elapsed_s": elapsed_s, "meta": meta, "error": note, "summary": note}
        return {
            "ok": ok,
            "verified": ok,
            "path": str(out_path),
            "relative_path": rel_out,
            "editable_source": rel_html,
            "elapsed_s": elapsed_s,
            "meta": meta,
            "summary": (
                f"Görsel/hareketli grafik oluşturuldu ve doğrulandı: {out_path.name} ({w}x{h}, kaynak: {html_source_path.name})."
                if ok else "Hareketli grafik çıktısı doğrulanamadı."
            ),
        }

    # ---- Tool 4: video.render_timeline ----

    def render_timeline(
        self,
        *,
        scenes: list[dict[str, Any]],
        output_path: str = "video_project/output/final.mp4",
        project_dir: str = "video_project",
        narration_path: str = "",
        music_path: str = "",
        music_volume: float = 0.16,
        ducking: bool = True,
        subtitle_path: str = "",
        width: int = 1920,
        height: int = 1080,
        fps: int = 30,
        use_hw_encode: bool = True,
        attributions: list[dict[str, Any]] | None = None,
        ctx: dict[str, Any] | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        ws = self._workspace(ctx)
        proj = self._project_root(project_dir, ws)
        out_path = self._project_output(output_path, "video_project/output/final.mp4", proj, ws)
        if out_path.suffix.lower() != ".mp4":
            raise PolicyError("Çıktı video dosyası .mp4 uzantılı olmalıdır.")
        if not scenes or not isinstance(scenes, list):
            raise PolicyError("Zaman çizelgesinde en az bir sahne olmalıdır.")
        if len(scenes) > 40:
            raise PolicyError("Tek zaman çizelgesinde en fazla 40 sahne desteklenir.")

        w = max(640, min(3840, int(width)))
        h = max(360, min(2160, int(height)))
        fps_i = max(24, min(60, int(fps)))
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Preserve previous rendered video version before overwriting
        preserved_version = self._preserve_existing_version(out_path, proj, ws)

        # Persist editable timeline.json before rendering
        timeline_doc = {
            "output_path": self._rel(out_path, ws),
            "width": w,
            "height": h,
            "fps": fps_i,
            "scenes": scenes,
            "narration_path": narration_path,
            "music_path": music_path,
            "music_volume": float(music_volume),
            "ducking": bool(ducking),
            "subtitle_path": subtitle_path,
        }
        timeline_path = proj / "timeline.json"
        timeline_path.write_text(json.dumps(timeline_doc, ensure_ascii=False, indent=2), encoding="utf-8")

        t0 = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="jarvis-render-") as td:
            tmp = Path(td)
            # 1. Normalize each scene to uniform 1080p/30fps intermediate clip (guarantees rock-solid xfade!)
            norm_clips: list[tuple[Path, float, str, float]] = []
            for idx, sc in enumerate(scenes):
                if cancel_event is not None and cancel_event.is_set():
                    raise PolicyError("Render iptal edildi.")
                sc_type = str(sc.get("type") or "").strip().lower()
                src_p = self._resolve_ws_path(str(sc.get("path") or ""), ws, must_exist=True)
                if not sc_type:
                    sc_type = "image" if src_p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else "video"
                dur_s = float(sc.get("duration_s") or 0.0)
                trim_start = max(0.0, float(sc.get("trim_start_s") or 0.0))
                zoom = str(sc.get("zoom") or "none").strip().lower()
                trans = str(sc.get("transition") or "fade").strip().lower()
                if trans != "none" and trans not in _ALLOWED_XFADE_TRANSITIONS:
                    trans = "fade"
                trans_s = max(0.0, min(2.0, float(sc.get("transition_s", 0.5))))
                clip_out = tmp / f"scene_{idx:02d}.mp4"

                if sc_type == "image":
                    dur_s = max(1.0, min(60.0, dur_s or 5.0))
                    frames_n = max(1, int(round(dur_s * fps_i)))
                    if zoom == "in":
                        vf = (
                            f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,"
                            f"crop={w * 2}:{h * 2},"
                            f"zoompan=z='min(zoom+0.0008,1.15)':d={frames_n}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps_i},"
                            f"format=yuv420p"
                        )
                    elif zoom == "out":
                        vf = (
                            f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,"
                            f"crop={w * 2}:{h * 2},"
                            f"zoompan=z='if(lte(on,1),1.15,max(1.0,zoom-0.0008))':d={frames_n}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps_i},"
                            f"format=yuv420p"
                        )
                    elif zoom in ("pan_left", "pan_right"):
                        x_expr = f"(iw-{w})*on/{frames_n}" if zoom == "pan_right" else f"(iw-{w})*(1-on/{frames_n})"
                        vf = (
                            f"scale={int(w * 1.15)}:{int(h * 1.15)}:force_original_aspect_ratio=increase,"
                            f"crop={int(w * 1.15)}:{h},"
                            f"zoompan=z=1.0:d={frames_n}:x='{x_expr}':y='(ih-oh)/2':s={w}x{h}:fps={fps_i},"
                            f"format=yuv420p"
                        )
                    else:
                        # Clean Lanczos contain framing with subtle blurred ambient backdrop when aspect ratios differ
                        vf = (
                            f"split=2[bg][fg];"
                            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},gblur=sigma=24,eq=brightness=-0.18:saturation=0.85[bgb];"
                            f"[fg]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos[fgb];"
                            f"[bgb][fgb]overlay=(W-w)/2:(H-h)/2,fps={fps_i},format=yuv420p"
                        )
                    cmd_sc = [
                        _FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                        "-loop", "1", "-t", f"{dur_s:.3f}", "-i", str(src_p),
                        "-vf", vf,
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                        "-pix_fmt", "yuv420p", "-an", "-threads", "4", str(clip_out),
                    ]
                else:
                    probe_in = self._probe_media(src_p)
                    src_dur = float(probe_in.get("duration_s") or 5.0)
                    eff_dur = min(max(0.5, dur_s), max(0.5, src_dur - trim_start)) if dur_s > 0 else max(0.5, src_dur - trim_start)
                    dur_s = eff_dur
                    vf = (
                        f"split=2[bg][fg];"
                        f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},gblur=sigma=24,eq=brightness=-0.18:saturation=0.85[bgb];"
                        f"[fg]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos[fgb];"
                        f"[bgb][fgb]overlay=(W-w)/2:(H-h)/2,fps={fps_i},setsar=1,format=yuv420p"
                    )
                    cmd_sc = [
                        _FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                        "-ss", f"{trim_start:.3f}", "-t", f"{dur_s:.3f}", "-i", str(src_p),
                        "-vf", vf,
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                        "-pix_fmt", "yuv420p", "-an", "-threads", "4", str(clip_out),
                    ]
                rc, _, err = self._run_proc(cmd_sc, timeout_s=90.0, cancel_event=cancel_event)
                if rc != 0:
                    raise PolicyError(f"Sahne {idx + 1} ({src_p.name}) işlenemedi: {err.strip()[:220]}")
                norm_clips.append((clip_out, dur_s, trans, trans_s))

            # 2. Stitch normalized clips with xfade transitions
            video_cmd: list[str] = [_FFMPEG, "-hide_banner", "-loglevel", "error", "-y"]
            for cp, _, _, _ in norm_clips:
                video_cmd.extend(["-i", str(cp)])

            filter_parts: list[str] = []
            if len(norm_clips) == 1:
                v_label = "[0:v]"
                total_v_dur = norm_clips[0][1]
            else:
                cur_label = "[0:v]"
                cur_dur = norm_clips[0][1]
                for i in range(1, len(norm_clips)):
                    _, d_i, tr, tr_s = norm_clips[i]
                    if tr == "none" or tr_s <= 0.05:
                        out_lbl = f"[vx{i}]"
                        filter_parts.append(f"{cur_label}[{i}:v]concat=n=2:v=1:a=0{out_lbl}")
                        cur_dur += d_i
                    else:
                        eff_tr = min(tr_s, cur_dur * 0.4, d_i * 0.4)
                        offset = max(0.0, cur_dur - eff_tr)
                        out_lbl = f"[vx{i}]"
                        filter_parts.append(
                            f"{cur_label}[{i}:v]xfade=transition={tr}:duration={eff_tr:.3f}:offset={offset:.3f}{out_lbl}"
                        )
                        cur_dur = cur_dur + d_i - eff_tr
                    cur_label = out_lbl
                v_label = cur_label
                total_v_dur = cur_dur

            # Optional burned-in styled subtitles (.ass / .srt)
            if subtitle_path:
                sub_p = self._resolve_ws_path(subtitle_path, ws, must_exist=True)
                esc_sub = _escape_ffmpeg_filter_path(sub_p)
                sub_filter = f"ass='{esc_sub}'" if sub_p.suffix.lower() == ".ass" else f"subtitles='{esc_sub}'"
                filter_parts.append(f"{v_label}{sub_filter}[vsub]")
                v_label = "[vsub]"

            # 3. Audio tracks: narration + optional background music (or royalty-free ambient_synth) + ducking + loudnorm
            next_in_idx = len(norm_clips)
            narr_idx: int | None = None
            music_idx: int | None = None
            narr_dur_s = 0.0
            if narration_path:
                narr_p = self._resolve_ws_path(narration_path, ws, must_exist=True)
                narr_probe = self._probe_media(narr_p)
                narr_dur_s = float(narr_probe.get("duration_s") or 0.0)
                video_cmd.extend(["-i", str(narr_p)])
                narr_idx = next_in_idx
                next_in_idx += 1

            # Narration sync guard: never truncate narration mid-sentence when video scenes are shorter.
            # Extend final frame cleanly via tpad if narration (+0.35s tail) exceeds total_v_dur.
            if narr_dur_s > 0.0 and (narr_dur_s + 0.35) > total_v_dur:
                pad_s = round((narr_dur_s + 0.35) - total_v_dur, 3)
                filter_parts.append(f"{v_label}tpad=stop_mode=clone:stop_duration={pad_s:.3f}[vpad]")
                v_label = "[vpad]"
                total_v_dur = round(total_v_dur + pad_s, 3)

            # Subtle opening/closing fade polish on the composed master video
            if total_v_dur >= 2.0:
                fade_out_st = max(0.5, total_v_dur - 0.45)
                filter_parts.append(f"{v_label}fade=t=in:st=0:d=0.35,fade=t=out:st={fade_out_st:.3f}:d=0.45[vpol]")
                v_label = "[vpol]"
            if music_path:
                if str(music_path).strip().lower() == "ambient_synth":
                    # Very subtle, warm low-passed ambient bed (no harsh guitar-like 110Hz oscillation)
                    synth_wav = tmp / "ambient_pad.wav"
                    synth_dur = max(total_v_dur + 2.0, 10.0)
                    rc_s, _, err_s = self._run_proc(
                        [
                            _FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                            "-f", "lavfi",
                            "-i", f"anoisesrc=color=pink:amplitude=0.018:r=48000:d={synth_dur:.2f}",
                            "-af", f"lowpass=f=280,highpass=f=60,afade=t=in:st=0:d=1.8,afade=t=out:st={max(1.0, synth_dur - 2.5):.2f}:d=2.2",
                            str(synth_wav),
                        ],
                        timeout_s=30.0,
                        cancel_event=cancel_event,
                    )
                    if rc_s == 0 and synth_wav.is_file():
                        video_cmd.extend(["-i", str(synth_wav)])
                        music_idx = next_in_idx
                        next_in_idx += 1
                else:
                    mus_p = self._resolve_ws_path(music_path, ws, must_exist=True)
                    video_cmd.extend(["-stream_loop", "-1", "-i", str(mus_p)])
                    music_idx = next_in_idx
                    next_in_idx += 1

            a_label = ""
            mv = max(0.03, min(0.6, float(music_volume)))
            if narr_idx is not None and music_idx is not None:
                if ducking:
                    filter_parts.append(f"[{narr_idx}:a]aresample=48000,aformat=channel_layouts=stereo,asplit=2[narr_sc][narr_mix]")
                    filter_parts.append(
                        f"[{music_idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={mv:.3f},"
                        f"atrim=0:{total_v_dur:.3f},afade=t=out:st={max(0.5, total_v_dur - 2.0):.3f}:d=1.8[mus_bed]"
                    )
                    filter_parts.append("[mus_bed][narr_sc]sidechaincompress=threshold=0.02:ratio=6:attack=40:release=350[mus_duck]")
                    filter_parts.append("[narr_mix][mus_duck]amix=inputs=2:duration=longest:normalize=0,loudnorm=I=-14:LRA=11:TP=-1.5[aout]")
                else:
                    filter_parts.append(f"[{narr_idx}:a]aresample=48000,aformat=channel_layouts=stereo[narr_mix]")
                    filter_parts.append(f"[{music_idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={mv:.3f},atrim=0:{total_v_dur:.3f}[mus_bed]")
                    filter_parts.append("[narr_mix][mus_bed]amix=inputs=2:duration=longest:normalize=0,loudnorm=I=-14:LRA=11:TP=-1.5[aout]")
                a_label = "[aout]"
            elif narr_idx is not None:
                filter_parts.append(f"[{narr_idx}:a]aresample=48000,aformat=channel_layouts=stereo,loudnorm=I=-14:LRA=11:TP=-1.5[aout]")
                a_label = "[aout]"
            elif music_idx is not None:
                filter_parts.append(
                    f"[{music_idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={mv:.3f},"
                    f"atrim=0:{total_v_dur:.3f},loudnorm=I=-14:LRA=11:TP=-1.5[aout]"
                )
                a_label = "[aout]"

            # Encode: try VAAPI if requested and available, fallback cleanly to libx264
            encoder_used = "libx264"
            hw_ok = bool(use_hw_encode and self._can_use_vaapi())
            final_v_label = v_label
            if hw_ok:
                hw_cmd = [_FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-vaapi_device", "/dev/dri/renderD128"] + video_cmd[5:]
                hw_filters = list(filter_parts) + [f"{v_label}format=nv12,hwupload[vhw]"]
                hw_cmd.extend(["-filter_complex", ";".join(hw_filters), "-map", "[vhw]"])
                if a_label:
                    hw_cmd.extend(["-map", a_label, "-c:a", "aac", "-b:a", "192k", "-ar", "48000"])
                hw_cmd.extend([
                    "-c:v", "h264_vaapi", "-qp", "18",
                    "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                    "-movflags", "+faststart", "-shortest", str(out_path),
                ])
                rc_hw, _, _ = self._run_proc(hw_cmd, timeout_s=240.0, cancel_event=cancel_event)
                if rc_hw == 0 and out_path.is_file() and out_path.stat().st_size > 1024:
                    encoder_used = "h264_vaapi"
                else:
                    hw_ok = False

            if not hw_ok:
                sw_cmd = list(video_cmd)
                if filter_parts:
                    sw_cmd.extend(["-filter_complex", ";".join(filter_parts)])
                sw_cmd.extend(["-map", final_v_label])
                if a_label:
                    sw_cmd.extend(["-map", a_label, "-c:a", "aac", "-b:a", "192k", "-ar", "48000"])
                sw_cmd.extend([
                    "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                    "-pix_fmt", "yuv420p", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                    "-threads", "4", "-movflags", "+faststart",
                    "-shortest", str(out_path),
                ])
                rc_sw, _, err_sw = self._run_proc(sw_cmd, timeout_s=240.0, cancel_event=cancel_event)
                if rc_sw != 0:
                    raise PolicyError(f"FFmpeg render hatası: {err_sw.strip()[:280]}")

        elapsed_s = round(time.monotonic() - t0, 2)
        probe = self._probe_media(out_path)
        ok = bool(probe.get("ok") and probe.get("has_video") and float(probe.get("duration_s", 0.0)) > 0.5)
        rel_out = self._rel(out_path, ws)
        attr_list = list(attributions or [])
        if str(music_path or "").strip().lower() == "ambient_synth":
            attr_list.append({
                "asset": "ambient_synth",
                "source": "Yaver Video Studio (FFmpeg aevalsrc)",
                "license": "Royalty-free procedural synthesis (CC0)",
            })
        manifest_patch: dict[str, Any] = {
            "timeline_path": self._rel(timeline_path, ws),
            "attributions": attr_list,
            "renders": [{
                "path": rel_out,
                "encoder": encoder_used,
                "elapsed_s": elapsed_s,
                **probe,
            }],
        }
        if preserved_version:
            manifest_patch["previous_versions"] = [preserved_version]
        manifest = self._update_project_manifest(proj, manifest_patch)
        if ok:
            self._record_artifact(out_path, capability="video.render_timeline", ctx=ctx, ws=ws)
            self._record_artifact(proj, capability="video.render_timeline", ctx=ctx, ws=ws)
        return {
            "ok": ok,
            "verified": ok,
            "path": str(out_path),
            "relative_path": rel_out,
            "preserved_previous_version": preserved_version,
            "encoder": encoder_used,
            "elapsed_s": elapsed_s,
            "timeline_path": self._rel(timeline_path, ws),
            "project_manifest": self._rel(manifest, ws),
            "project_dir": str(proj),
            "workspace_root": str(ws),
            "probe": probe,
            "summary": (
                f"Video render tamamlandı ve doğrulandı: {out_path.name} "
                f"({probe.get('width')}x{probe.get('height')}, {probe.get('fps')} fps, "
                f"{probe.get('duration_s')} sn, {encoder_used}, {elapsed_s} sn)."
                if ok else "Video render çıktısı doğrulanamadı."
            ),
        }

    # ---- Tool 5: video.verify_output ----

    def verify_output(
        self,
        *,
        video_path: str,
        storyboard_path: str = "",
        check_speech: bool = False,
        ctx: dict[str, Any] | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        ws = self._workspace(ctx, create_default=False)
        vid = self._resolve_ws_path(video_path, ws, must_exist=True)
        probe = self._probe_media(vid)
        if not probe.get("ok") or not probe.get("has_video"):
            return {
                "ok": False,
                "verified": False,
                "probe": probe,
                "error": probe.get("error") or "Geçerli video akışı bulunamadı.",
                "summary": f"Video doğrulanamadı: {vid.name}",
            }

        dur = float(probe.get("duration_s") or 0.0)
        # 1. Automated blackdetect + volumedetect + silencedetect pass
        vf_check = "blackdetect=d=1.2:pix_th=0.10"
        af_check = "volumedetect,silencedetect=noise=-42dB:d=2.5" if probe.get("has_audio") else ""
        chk_cmd = [_FFMPEG, "-hide_banner", "-i", str(vid), "-vf", vf_check]
        if af_check:
            chk_cmd.extend(["-af", af_check])
        chk_cmd.extend(["-f", "null", "-"])
        _, _, chk_err = self._run_proc(chk_cmd, timeout_s=60.0, cancel_event=cancel_event)

        black_intervals = re.findall(r"black_start:([0-9.]+)\s+black_end:([0-9.]+)\s+black_duration:([0-9.]+)", chk_err)
        silence_durs = [float(x) for x in re.findall(r"silence_duration:\s*([0-9.]+)", chk_err)]
        mean_vol_m = re.search(r"mean_volume:\s*([-0-9.]+)\s*dB", chk_err)
        max_vol_m = re.search(r"max_volume:\s*([-0-9.]+)\s*dB", chk_err)
        mean_db = float(mean_vol_m.group(1)) if mean_vol_m else None
        max_db = float(max_vol_m.group(1)) if max_vol_m else None

        warnings: list[str] = []
        if black_intervals:
            warnings.append(f"{len(black_intervals)} uzun siyah ekran aralığı tespit edildi.")
        if probe.get("has_audio") and mean_db is not None and mean_db < -45.0:
            warnings.append(f"Ses düzeyi çok düşük ({mean_db} dB).")
        if probe.get("has_audio") and max_db is not None and max_db > -0.05:
            warnings.append(f"Ses kırpılma (clipping) riski ({max_db} dB).")

        # 2. Extract 6-frame storyboard PNG (3x2 grid) + real visual scene-change analysis
        sb_path = (
            self._resolve_ws_path(storyboard_path, ws, must_exist=False)
            if storyboard_path
            else vid.with_name(f"{vid.stem}_storyboard.png")
        )
        can_write_sb = (not sb_path.exists()) or sb_path.name.endswith("_storyboard.png")
        if can_write_sb:
            sb_path.parent.mkdir(parents=True, exist_ok=True)
        image_data_url = ""
        scene_changes = 0
        mean_scene_diff = 0.0
        static_screen_detected = False
        try:
            from PIL import Image, ImageChops, ImageDraw, ImageStat
            ratios = (0.08, 0.24, 0.40, 0.56, 0.72, 0.88)
            tiles: list[tuple[float, Image.Image]] = []
            with tempfile.TemporaryDirectory(prefix="jarvis-sb-") as td:
                for i, r in enumerate(ratios):
                    ts = max(0.1, min(max(0.1, dur - 0.2), dur * r))
                    frame_p = Path(td) / f"f{i}.png"
                    rc_f, _, _ = self._run_proc(
                        [_FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{ts:.2f}", "-i", str(vid), "-frames:v", "1", "-vf", "scale=640:-2", str(frame_p)],
                        timeout_s=15.0,
                        cancel_event=cancel_event,
                    )
                    if rc_f == 0 and frame_p.is_file():
                        with Image.open(frame_p) as im:
                            tiles.append((ts, im.convert("RGB")))
            if len(tiles) >= 2:
                # Measure real visual content transitions across upper 78% of frame (excluding bottom subtitle strip)
                diffs: list[float] = []
                for idx in range(len(tiles) - 1):
                    a = tiles[idx][1]
                    b = tiles[idx + 1][1].resize(a.size)
                    crop_h = max(32, int(a.height * 0.78))
                    diff_img = ImageChops.difference(a.crop((0, 0, a.width, crop_h)), b.crop((0, 0, b.width, crop_h)))
                    stat = ImageStat.Stat(diff_img)
                    mad = sum(stat.mean) / max(1, len(stat.mean))
                    diffs.append(mad)
                    if mad >= 2.2:
                        scene_changes += 1
                mean_scene_diff = round(sum(diffs) / max(1, len(diffs)), 2)
                if dur >= 8.0 and scene_changes == 0 and mean_scene_diff < 1.2:
                    static_screen_detected = True
                    warnings.append(
                        f"Video boyunca gerçek ekran/menü değişimi algılanmadı (ort. kare farkı={mean_scene_diff}, "
                        "sahne geçişi=0). Teknik olarak geçerli MP4 oluşması yeterli değildir; arayüz gezintisiyle "
                        "başarısız sahneyi yeniden çek ve doğrula."
                    )
            if tiles:
                tw, th = tiles[0][1].size
                grid = Image.new("RGB", (tw * 3, th * 2), (11, 14, 20))
                draw = ImageDraw.Draw(grid)
                for idx, (ts, im) in enumerate(tiles[:6]):
                    gx = (idx % 3) * tw
                    gy = (idx // 3) * th
                    grid.paste(im.resize((tw, th)), (gx, gy))
                    draw.rectangle([gx + 8, gy + 8, gx + 104, gy + 32], fill=(10, 14, 20))
                    draw.text((gx + 14, gy + 14), f"{ts:05.1f}s", fill=(103, 232, 249))
                if can_write_sb:
                    grid.save(sb_path, format="PNG", optimize=True)
                buf = io.BytesIO()
                grid.resize((min(1280, grid.width), int(round(grid.height * min(1280, grid.width) / grid.width)))).save(buf, format="PNG", optimize=True)
                image_data_url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception as exc:
            warnings.append(f"Storyboard üretilemedi: {exc}")

        # 3. Optional speech intelligibility spot-check via local FasterWhisperSTT
        speech_excerpt = ""
        if check_speech and probe.get("has_audio"):
            stt_path = self._stt_model_getter() if callable(self._stt_model_getter) else ""
            if not stt_path:
                cand_stt = _yaver_root() / ".models" / "faster-whisper-large-v3-turbo"
                if cand_stt.is_dir():
                    stt_path = str(cand_stt)
            if stt_path and Path(stt_path).is_dir():
                with tempfile.TemporaryDirectory(prefix="jarvis-vstt-") as td:
                    pcm_p = Path(td) / "sample.pcm"
                    rc_a, _, _ = self._run_proc(
                        [_FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-t", "18", "-i", str(vid), "-ac", "1", "-ar", "16000", "-f", "s16le", str(pcm_p)],
                        timeout_s=20.0,
                        cancel_event=cancel_event,
                    )
                    if rc_a == 0 and pcm_p.is_file():
                        from ..audio.providers import FasterWhisperSTT
                        stt_inst = FasterWhisperSTT()
                        try:
                            speech_excerpt = stt_inst.transcribe(pcm_p.read_bytes()[:640000], stt_path, language="tr")
                        finally:
                            if hasattr(stt_inst, "unload"):
                                try:
                                    stt_inst.unload()
                                except Exception:
                                    pass
                            del stt_inst
                            gc.collect()

        passed = bool(probe.get("has_video") and dur > 0.5 and not black_intervals and not static_screen_detected)
        res: dict[str, Any] = {
            "ok": True,
            "verified": passed,
            "passed": passed,
            "path": str(vid),
            "relative_path": self._rel(vid, ws),
            "storyboard_path": self._rel(sb_path, ws) if sb_path.is_file() else "",
            "probe": probe,
            "black_intervals": len(black_intervals),
            "long_silence_gaps": len(silence_durs),
            "mean_volume_db": mean_db,
            "max_volume_db": max_db,
            "scene_changes": scene_changes,
            "mean_scene_diff": mean_scene_diff,
            "static_screen_detected": static_screen_detected,
            "warnings": warnings,
            "speech_excerpt": speech_excerpt,
            "summary": (
                f"Video {'doğrulandı' if passed else 'doğrulanamadı (hareketsiz ekran veya kusur tespit edildi)'}: "
                f"{vid.name} ({probe.get('width')}x{probe.get('height')}, {probe.get('fps')} fps, "
                f"{dur:.1f} sn, ses={probe.get('audio_codec') or 'yok'}, ort={mean_db} dB, "
                f"siyah={len(black_intervals)}, sahne_geçişi={scene_changes}, ort_fark={mean_scene_diff})."
            ),
        }
        if image_data_url:
            res["image_data_url"] = image_data_url
            res["fresh_image"] = True
        return res

    def find_projects(self, query: str = "", *, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Find existing Yaver manifests within the active workspace; leave original media untouched."""
        from itertools import islice
        from ..network.relevance import fold

        workspace = self._workspace(context, create_default=False)
        needle = fold(query.strip())
        results = []
        inspected = 0
        videos = self._videos_dir()
        # Finished videos may live in the owner's Videos folder as well as the workspace.
        roots = [workspace] + ([videos] if videos is not None and videos.resolve() != workspace.resolve() else [])
        walk = ((root, entry) for root in roots for entry in os.walk(root, followlinks=False))
        for walk_root, (directory, folders, names) in walk:
            inspected += 1
            if inspected > 400:
                break
            depth = len(Path(directory).relative_to(walk_root).parts)
            folders[:] = [name for name in sorted(folders) if depth < 4 and not name.startswith(".")
                          and name not in {"versions", "node_modules", "venv"}]
            if "project.json" not in names:
                continue
            manifest = Path(directory) / "project.json"
            try:
                manifest = self._resolve_ws_path(str(manifest), workspace, must_exist=True)
                if not manifest.is_file() or manifest.stat().st_size > 256_000:
                    continue
                doc = json.loads(manifest.read_text(encoding="utf-8"))
                if doc.get("schema") != "jarvis-video-project-v1":
                    continue
                for render in islice(reversed(doc.get("renders") or []), 8):
                    if not isinstance(render, dict) or not render.get("path"):
                        continue
                    try:
                        output = self._resolve_ws_path(str(render["path"]), workspace, must_exist=True)
                    except PolicyError:
                        continue
                    if output.suffix.lower() not in {".mp4", ".mkv", ".webm", ".mov"} or not output.is_file():
                        continue
                    if needle and needle not in fold(f"{manifest.parent.name} {output.name}"):
                        continue
                    project = {"path": str(output), "project_dir": str(manifest.parent), "project_manifest": str(manifest)}
                    if doc.get("timeline_path"):
                        try:
                            timeline = self._resolve_ws_path(str(doc["timeline_path"]), workspace, must_exist=True)
                            if timeline.is_file():
                                project["timeline_path"] = str(timeline)
                        except PolicyError:
                            pass
                    results.append((output.stat().st_mtime_ns, project))
            except (ValueError, AttributeError, OSError, PolicyError):
                continue
        ordered = [item for _, item in sorted(results, key=lambda row: row[0], reverse=True)[:12]]
        return {"ok": True, "verified": True, "workspace_root": str(workspace), "projects": ordered,
                "summary": f"Çalışma alanında {len(ordered)} doğrulanmış Yaver video çıktısı bulundu."
                           + (" Tarama sınırına ulaşıldı." if inspected > 200 else "")}

    # ---- Registry Registration ----

    def register_capabilities(self, registry) -> None:
        registry.register(CapabilitySpec(
            name="video.find_projects",
            title_tr="Önceki Yaver video projelerini bul",
            description_tr="Önceki video revizyonunda önce çalıştır. Geçerli çalışma alanındaki eski Yaver proje bildirimlerinden mevcut çıktı, proje ve düzenlenebilir zaman çizelgesi yollarını bulur.",
            category="video", risk=RiskLevel.READ_ONLY, read_only=True, idempotent=True,
            input_schema={"type": "object", "properties": {"query": {"type": "string", "maxLength": 120}},
                          "additionalProperties": False},
            handler=lambda p, ctx, h: self.find_projects(str(p.get("query") or ""), context=ctx),
            source="video",
        ))
        registry.register(
            CapabilitySpec(
                name="video.record_screen",
                title_tr="KDE Wayland ekran kaydı al",
                description_tr="İzinli KDE ScreenCast oturumundan çalışma alanına sınırlı süreli MP4 ekran kaydı alır (çoklu segment destekler).",
                category="video",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "output_path": {"type": "string", "maxLength": 240},
                        "duration_s": {"type": "number", "minimum": 1, "maximum": 300},
                        "fps": {"type": "integer", "minimum": 15, "maximum": 60},
                        "project_dir": {"type": "string", "maxLength": 160},
                        "segment_name": {"type": "string", "maxLength": 80},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.record_screen(
                    output_path=str(p.get("output_path") or "video_project/recordings/segment_01.mp4"),
                    duration_s=float(p.get("duration_s", 10.0)),
                    fps=int(p.get("fps", 30)),
                    project_dir=str(p.get("project_dir") or "video_project"),
                    segment_name=str(p.get("segment_name") or ""),
                    ctx=ctx,
                    cancel_event=h.cancel_event,
                ),
                source="video_studio",
            ),
            replace=True,
        )
        registry.register(
            CapabilitySpec(
                name="video.tts_export",
                title_tr="Yaver sesiyle TTS seslendirme ve altyazı dışa aktar",
                description_tr=(
                    "Yaver'in yapılandırılmış TTS motorunu ve sesini (Pocket TTS / Piper yedeği, hız ve çok dilli telaffuz sözlüğü) "
                    "kullanarak bölüm bölüm .wav seslendirme üretir; altyazılarda özgün yazımı korurken konuşma metnini normalize eder. "
                    "Metni okunacağı gibi değil yazıldığı gibi ver (ör. 'WSL 3.1', '1.28.10', 'itch.io', '%15'): sayılar ve "
                    "kısaltmalar seslendirmede otomatik okunur, altyazıda rakamla kalır. Çıktı aktif çalışma alanında veya "
                    "Videolar klasöründe olmalı; başka klasöre sonra files.copy ile kopyala."
                ),
                category="video",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "segments": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "required": ["text"],
                                "properties": {
                                    "id": {"type": "string", "maxLength": 64},
                                    "text": {"type": "string", "minLength": 1, "maxLength": 1500},
                                    "pause_after_s": {"type": "number", "minimum": 0, "maximum": 5},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "text": {"type": "string", "maxLength": 8000},
                        "output_wav": {"type": "string", "maxLength": 240},
                        "project_dir": {"type": "string", "maxLength": 160},
                        "speed": {"type": "number", "minimum": 0.7, "maximum": 1.4},
                        "language": {"type": "string", "maxLength": 12},
                        "pronunciation_overrides": {
                            "type": "object",
                            "additionalProperties": {"type": "string"},
                        },
                        "generate_subtitles": {"type": "boolean"},
                        "subtitle_style": {"type": "string", "enum": ["youtube_clean", "cinematic", "minimal"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.tts_export(
                    segments=p.get("segments"),
                    text=str(p.get("text") or ""),
                    output_wav=str(p.get("output_wav") or "video_project/audio/narration.wav"),
                    project_dir=str(p.get("project_dir") or "video_project"),
                    speed=(float(p["speed"]) if "speed" in p and p["speed"] is not None else None),
                    language=str(p.get("language") or "tr"),
                    pronunciation_overrides=p.get("pronunciation_overrides"),
                    generate_subtitles=bool(p.get("generate_subtitles", True)),
                    subtitle_style=str(p.get("subtitle_style") or "youtube_clean"),
                    ctx=ctx,
                    cancel_event=h.cancel_event,
                ),
                source="video_studio",
            ),
            replace=True,
        )
        registry.register(
            CapabilitySpec(
                name="video.render_motion_graphic",
                title_tr="Hareketli grafik, başlık veya YouTube kapağı üret",
                description_tr="Çevrimdışı Chromium ile yerel HTML/CSS/SVG sahnesini 1080p PNG kapak/kart veya animasyonlu MP4 klibe dönüştürür.",
                category="video",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["html", "output_path"],
                    "properties": {
                        "html": {"type": "string", "minLength": 10, "maxLength": 120000},
                        "output_path": {"type": "string", "maxLength": 240},
                        "width": {"type": "integer", "minimum": 320, "maximum": 3840},
                        "height": {"type": "integer", "minimum": 240, "maximum": 2160},
                        "duration_s": {"type": "number", "minimum": 0.5, "maximum": 30},
                        "fps": {"type": "integer", "minimum": 15, "maximum": 60},
                        "project_dir": {"type": "string", "maxLength": 160},
                        "asset_name": {"type": "string", "maxLength": 80},
                        "license_note": {"type": "string", "maxLength": 200},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.render_motion_graphic(
                    html=str(p["html"]),
                    output_path=str(p["output_path"]),
                    width=int(p.get("width", 1920)),
                    height=int(p.get("height", 1080)),
                    duration_s=float(p.get("duration_s", 5.0)),
                    fps=int(p.get("fps", 30)),
                    project_dir=str(p.get("project_dir") or "video_project"),
                    asset_name=str(p.get("asset_name") or ""),
                    license_note=str(p.get("license_note") or "Locally rendered HTML/CSS/SVG graphic (Yaver Video Studio)"),
                    ctx=ctx,
                    cancel_event=h.cancel_event,
                ),
                source="video_studio",
            ),
            replace=True,
        )
        registry.register(
            CapabilitySpec(
                name="video.render_timeline",
                title_tr="Video zaman çizelgesini kurgula ve MP4 işle",
                description_tr="Sahneler, xfade geçişleri, zoom, altyazı, dahili 'ambient_synth' veya yerel müzik, ses ducking ve EBU R128 ile düzenlenebilir projeden YouTube uyumlu MP4 üretir.",
                category="video",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["scenes"],
                    "properties": {
                        "scenes": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "required": ["path"],
                                "properties": {
                                    "type": {"type": "string", "enum": ["video", "image"]},
                                    "path": {"type": "string", "maxLength": 240},
                                    "duration_s": {"type": "number", "minimum": 0.5, "maximum": 300},
                                    "trim_start_s": {"type": "number", "minimum": 0},
                                    "zoom": {"type": "string", "enum": ["none", "in", "out", "pan_left", "pan_right"]},
                                    "transition": {"type": "string", "maxLength": 32},
                                    "transition_s": {"type": "number", "minimum": 0, "maximum": 2},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "output_path": {"type": "string", "maxLength": 240},
                        "project_dir": {"type": "string", "maxLength": 160},
                        "narration_path": {"type": "string", "maxLength": 240},
                        "music_path": {
                            "type": "string",
                            "maxLength": 240,
                            "description": "İsteğe bağlı arka plan müziği (temiz seslendirme için boş bırakın; istenirse yerel dosya veya 'ambient_synth').",
                        },
                        "music_volume": {"type": "number", "minimum": 0.03, "maximum": 0.6},
                        "ducking": {"type": "boolean"},
                        "subtitle_path": {"type": "string", "maxLength": 240},
                        "width": {"type": "integer", "minimum": 640, "maximum": 3840},
                        "height": {"type": "integer", "minimum": 360, "maximum": 2160},
                        "fps": {"type": "integer", "minimum": 24, "maximum": 60},
                        "use_hw_encode": {"type": "boolean"},
                        "attributions": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "asset": {"type": "string", "maxLength": 240},
                                    "license": {"type": "string", "maxLength": 200},
                                    "author": {"type": "string", "maxLength": 160},
                                    "source": {"type": "string", "maxLength": 200},
                                    "url": {"type": "string", "maxLength": 500},
                                },
                                "additionalProperties": False,
                            },
                        },
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.render_timeline(
                    scenes=list(p["scenes"]),
                    output_path=str(p.get("output_path") or "video_project/output/final.mp4"),
                    project_dir=str(p.get("project_dir") or "video_project"),
                    narration_path=str(p.get("narration_path") or ""),
                    music_path=str(p.get("music_path") or ""),
                    music_volume=float(p.get("music_volume", 0.16)),
                    ducking=bool(p.get("ducking", True)),
                    subtitle_path=str(p.get("subtitle_path") or ""),
                    width=int(p.get("width", 1920)),
                    height=int(p.get("height", 1080)),
                    fps=int(p.get("fps", 30)),
                    use_hw_encode=bool(p.get("use_hw_encode", True)),
                    attributions=p.get("attributions"),
                    ctx=ctx,
                    cancel_event=h.cancel_event,
                ),
                source="video_studio",
            ),
            replace=True,
        )
        registry.register(
            CapabilitySpec(
                name="video.verify_output",
                title_tr="Üretilen videoyu görsel-işitsel doğrula",
                description_tr="ffprobe, siyah ekran/ses analizi, 6 karelik görsel storyboard ve isteğe bağlı STT ile çıktı MP4 kalitesini doğrular.",
                category="video",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                reversible=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["video_path"],
                    "properties": {
                        "video_path": {"type": "string", "maxLength": 240},
                        "storyboard_path": {"type": "string", "maxLength": 240},
                        "check_speech": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.verify_output(
                    video_path=str(p["video_path"]),
                    storyboard_path=str(p.get("storyboard_path") or ""),
                    check_speech=bool(p.get("check_speech", False)),
                    ctx=ctx,
                    cancel_event=h.cancel_event,
                ),
                source="video_studio",
            ),
            replace=True,
        )
