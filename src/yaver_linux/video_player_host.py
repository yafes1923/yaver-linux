"""Single-instance isolated video player process manager for Yaver Linux.

Guarantees:
- Zero QtWebEngine initialization in the main Yaver process.
- At most ONE isolated video player subprocess tree runs at a time.
- Closing playback, switching conversations, hiding to tray, or closing Yaver kills
  the entire isolated process group (`os.killpg`) so 100% of Chromium's ~250 MiB RAM
  and helper processes are immediately returned to the OS.
- Clean fallback signals (`playbackError`, `playbackNotice`) so the chat VideoEmbedCard
  offers "Tarayıcıda Aç" whenever embedded playback fails.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Callable

from PySide6.QtCore import QObject, Signal

from .video_player_worker import is_allowed_embed_url


def _terminate_process_group(proc: subprocess.Popen, *, grace_s: float = 0.45) -> None:
    """Terminate an isolated subprocess and its entire process group (including Chromium children)."""
    if proc is None:
        return
    try:
        if proc.stdin is not None:
            try:
                proc.stdin.write('{"cmd":"quit"}\n')
                proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.stdin.close()
            except Exception:
                pass
    except Exception:
        pass

    pid = getattr(proc, "pid", None)
    if proc.poll() is None:
        deadline = time.monotonic() + min(0.25, grace_s)
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)

    if proc.poll() is None and pid:
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        deadline = time.monotonic() + max(0.2, grace_s)
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)

    if proc.poll() is None and pid:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    try:
        proc.wait(timeout=1.5)
    except Exception:
        pass


class VideoPlayerHost(QObject):
    """Manages a single ephemeral, off-the-record QtWebEngine video player subprocess."""

    activeVideoChanged = Signal(str)
    playbackLoaded = Signal(str)
    playbackError = Signal(str, str)
    playbackNotice = Signal(str, str)
    playbackClosed = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        popen_factory: Callable[..., subprocess.Popen] | None = None,
    ) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._active_video_id: str = ""
        self._generation: int = 0
        self._popen_factory = popen_factory or subprocess.Popen

    @property
    def active_video_id(self) -> str:
        with self._lock:
            return self._active_video_id

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def worker_pid(self) -> int | None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return int(self._proc.pid)
            return None

    def start(self, video_id: str, embed_url: str, *, title: str = "", source_url: str = "") -> bool:
        """Start isolated video playback for `video_id`, terminating any previous player first."""
        vid = str(video_id or "").strip()
        url = str(embed_url or "").strip()
        if not vid:
            return False
        if not is_allowed_embed_url(url):
            self.playbackError.emit(
                vid,
                "Bu video adresi gömülü oynatma izin listesinde değil. Tarayıcıda açabilirsiniz.",
            )
            return False

        # Strictly enforce single active player by stopping any previous worker first.
        self.stop(reason="switch_video")

        cmd = [
            sys.executable,
            "-m",
            "yaver_linux.video_player_worker",
            "--video-id",
            vid,
            "--embed-url",
            url,
            "--title",
            " ".join(str(title or "Video").split())[:120] or "Video",
        ]
        src_clean = str(source_url or "").strip()
        if src_clean.startswith(("https://", "http://")):
            cmd.extend(["--source-url", src_clean])
        env = dict(os.environ)
        env.pop("YAVER_DISABLE_WEBENGINE", None)

        try:
            proc = self._popen_factory(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                start_new_session=True,
                env=env,
            )
        except Exception as exc:
            self.playbackError.emit(
                vid,
                f"Gömülü video oynatıcı başlatılamadı ({type(exc).__name__}). Tarayıcıda açabilirsiniz.",
            )
            return False

        with self._lock:
            self._generation += 1
            gen = self._generation
            self._proc = proc
            self._active_video_id = vid

        self.activeVideoChanged.emit(vid)

        reader = threading.Thread(
            target=self._watch_worker,
            args=(proc, vid, gen),
            name=f"yaver-video-watch-{gen}",
            daemon=True,
        )
        reader.start()
        return True

    def stop(self, *, video_id: str = "", reason: str = "") -> None:
        """Stop the isolated video player subprocess group and free 100% of its resources."""
        proc_to_kill: subprocess.Popen | None = None
        stopped_vid = ""
        with self._lock:
            if video_id and self._active_video_id and self._active_video_id != str(video_id):
                return
            proc_to_kill = self._proc
            stopped_vid = self._active_video_id
            self._proc = None
            self._active_video_id = ""
            self._generation += 1

        if proc_to_kill is not None:
            _terminate_process_group(proc_to_kill)

        if stopped_vid:
            self.activeVideoChanged.emit("")
            self.playbackClosed.emit(stopped_vid)

    def _watch_worker(self, proc: subprocess.Popen, video_id: str, gen: int) -> None:
        saw_error = False
        try:
            if proc.stdout is not None:
                for raw in proc.stdout:
                    with self._lock:
                        if self._generation != gen:
                            break
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        evt = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(evt, dict):
                        continue
                    kind = str(evt.get("event") or "")
                    if kind == "loaded":
                        self.playbackLoaded.emit(video_id)
                    elif kind == "error":
                        saw_error = True
                        msg = str(evt.get("message") or "Gömülü video oynatılamadı. Tarayıcıda açabilirsiniz.")
                        self.playbackError.emit(video_id, msg)
                    elif kind == "nav_blocked":
                        msg = str(evt.get("message") or "Harici sayfa engellendi. Tarayıcıda açabilirsiniz.")
                        self.playbackNotice.emit(video_id, msg)
                    elif kind == "closed":
                        break
        except Exception:
            pass
        finally:
            rc = proc.poll()
            if rc is None:
                _terminate_process_group(proc, grace_s=0.25)
                rc = proc.poll()
            should_clear = False
            with self._lock:
                if self._generation == gen:
                    self._proc = None
                    self._active_video_id = ""
                    should_clear = True
            if should_clear:
                if not saw_error and rc not in (None, 0, -signal.SIGTERM):
                    self.playbackError.emit(
                        video_id,
                        "Gömülü oynatıcı beklenmedik biçimde kapandı. Videoyu tarayıcıda açabilirsiniz.",
                    )
                self.activeVideoChanged.emit("")
                self.playbackClosed.emit(video_id)
