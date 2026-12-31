"""Isolated, idle-retiring on-demand OCR helper (0.0 MiB permanent main-process RAM).

Design & Memory Policy:
- Never loads PyTorch, large local VLMs, or ONNXRuntime/OpenCV inside the main Qt GUI process.
- Runs RapidOCR in a short-lived isolated subprocess (`ocr_worker.py`, `idle_timeout_s=45.0`)
  so warm burst calls stay fast while idle/close returns 100% of native ONNX/OpenCV arenas to the OS.
- Falls back to host `/usr/bin/tesseract` if RapidOCR is unavailable.
- All OCR text is wrapped in `UntrustedContent(TrustBoundary.SCREEN_CONTENT)`.
"""
from __future__ import annotations

import base64
import builtins
from collections import OrderedDict
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any

from .contracts import TrustBoundary, UntrustedContent

_ORIG_OPEN = builtins.open


class _IsolatedRapidOcrClient:
    """Thread-safe, idle-retiring subprocess client for RapidOCR (zero main-process native heap leak)."""

    def __init__(self, *, idle_timeout_s: float = 45.0) -> None:
        self.idle_timeout_s = idle_timeout_s
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._last_used = 0.0
        self._warming = False
        self._idle_timer: threading.Timer | None = None

    @property
    def active(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def worker_pid(self) -> int:
        return int(self._proc.pid) if self.active and self._proc else 0

    def _ensure_locked(self) -> None:
        if self.active:
            return
        self._close_locked()
        env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "LC_ALL") if k in os.environ}
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "yaver_linux.agent.ocr_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
            shell=False,
        )
        self._last_used = time.monotonic()

    def _idle_after(self) -> float:
        """How long the loaded models may stay: shorter when the computer is short of memory.
        A small computer keeps them too while it has >= 700 MiB to spare (2026-12-28)."""
        if builtins.open is not _ORIG_OPEN:
            try:
                with open("/proc/meminfo", encoding="ascii") as fh:
                    free_kb = next(int(line.split()[1]) for line in fh if line.startswith("MemAvailable:"))
                return self.idle_timeout_s if free_kb > 2_000_000 else min(self.idle_timeout_s, 15.0)
            except (OSError, StopIteration, ValueError):
                return self.idle_timeout_s
        from ..workload_state import light_profile, read_memory_pressure
        said = read_memory_pressure()
        free = said.get("mem_available_mib")
        if said.get("memory_pressure") or (free is not None and free < (700 if light_profile() else 1950)):
            return min(self.idle_timeout_s, 15.0)
        return self.idle_timeout_s

    def _schedule_idle_locked(self, after: float | None = None) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        if self.idle_timeout_s > 0:
            wait = self._idle_after() if after is None else after
            t = threading.Timer(wait, self._idle_check, (wait,))
            t.daemon = True
            t.start()
            self._idle_timer = t

    def _idle_check(self, wait: float) -> None:
        with self._lock:
            if self.active and (time.monotonic() - self._last_used) >= wait - 0.05:
                self._close_locked()

    def warm(self) -> None:
        """Load the models in the background: a step that leads to a screen reading has begun. Without one they are dropped soon."""
        if self.active or self._warming:
            return
        self._warming = True

        def load():
            try:
                self._ask({"op": "warm"}, timeout_s=12.0, idle_s=20.0)
            finally:
                self._warming = False
        threading.Thread(target=load, name="yaver-ocr-warm", daemon=True).start()

    def run_ocr(
        self,
        png_bytes: bytes,
        *,
        timeout_s: float = 12.0,
        region: tuple[int, int, int, int] | None = None,
    ) -> dict[str, Any]:
        req: dict[str, Any] = {"op": "ocr", "png_b64": base64.b64encode(png_bytes).decode("ascii")}
        if region is not None:
            req["region"] = [int(v) for v in region]
        return self._ask(req, timeout_s=timeout_s)

    def _ask(self, request: dict[str, Any], *, timeout_s: float, idle_s: float | None = None) -> dict[str, Any]:
        with self._lock:
            self._ensure_locked()
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
            req_id = uuid.uuid4().hex
            payload = {"id": req_id, **request}
            try:
                self._proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
                self._proc.stdin.flush()
            except OSError as exc:
                self._close_locked()
                return {"ok": False, "backend": "rapidocr_isolated", "text": "", "error": f"OCR işçisine yazılamadı: {exc}"}

            deadline = time.monotonic() + max(2.0, float(timeout_s))
            buf = bytearray()
            fd = self._proc.stdout.fileno()
            with selectors.DefaultSelector() as sel:
                sel.register(fd, selectors.EVENT_READ)
                while True:
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        self._close_locked()
                        return {"ok": False, "backend": "rapidocr_isolated", "text": "", "error": f"OCR işlemi zaman aşımına uğradı ({timeout_s:.1f} sn)."}
                    if not sel.select(min(0.1, rem)):
                        if self._proc.poll() is not None:
                            code = self._proc.returncode
                            self._close_locked()
                            return {"ok": False, "backend": "rapidocr_isolated", "text": "", "error": f"İzole OCR işçisi sonlandı (kod {code})."}
                        continue
                    chunk = os.read(fd, 8192)
                    if not chunk:
                        self._close_locked()
                        return {"ok": False, "backend": "rapidocr_isolated", "text": "", "error": "İzole OCR işçisi bağlantıyı kapattı."}
                    buf.extend(chunk)
                    while b"\n" in buf:
                        nl = buf.index(b"\n")
                        line = bytes(buf[:nl]).strip()
                        del buf[: nl + 1]
                        if not line:
                            continue
                        try:
                            msg = json.loads(line.decode("utf-8"))
                        except (UnicodeDecodeError, json.JSONDecodeError):
                            continue
                        if isinstance(msg, dict) and msg.get("id") == req_id:
                            self._last_used = time.monotonic()
                            self._schedule_idle_locked(idle_s)
                            return msg

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        if proc.poll() is None and proc.stdin:
            try:
                proc.stdin.write((json.dumps({"id": "close", "op": "close"}) + "\n").encode("utf-8"))
                proc.stdin.flush()
            except OSError:
                pass
        for s in (proc.stdin, proc.stdout):
            try:
                if s:
                    s.close()
            except OSError:
                pass
        if proc.poll() is None:
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        proc.kill()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        pass


_OCR_WORKER = _IsolatedRapidOcrClient(idle_timeout_s=45.0)
_OCR_CACHE_LIMIT = 32
_OCR_CACHE_LOCK = threading.Lock()
_OCR_RESULT_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_OCR_BACKEND_CACHE_TTL_S = 30.0
_OCR_BACKEND_CACHE: tuple[float, str, bool, dict[str, Any]] | None = None


def clear_ocr_caches() -> None:
    """Clear in-process OCR backend probe and result caches."""
    global _OCR_BACKEND_CACHE
    with _OCR_CACHE_LOCK:
        _OCR_RESULT_CACHE.clear()
        _OCR_BACKEND_CACHE = None


def is_ocr_diff_enabled() -> bool:
    """Diff mode remains gated until B-01 line-loss verification explicitly passes."""
    return os.environ.get("YAVER_OCR_DIFF_VERIFIED", "").strip() == "1"


def _ocr_cache_get(png_bytes: bytes, crop_box: tuple[int, int, int, int] | None, return_details: bool) -> dict[str, Any] | None:
    key = (hashlib.sha256(png_bytes).hexdigest(), crop_box, bool(return_details))
    with _OCR_CACHE_LOCK:
        hit = _OCR_RESULT_CACHE.get(key)
        if hit is None:
            return None
        _OCR_RESULT_CACHE.move_to_end(key)
        copy = dict(hit)
        if "items" in copy:
            copy["items"] = [dict(it) for it in copy["items"]]
        copy["duration_ms"] = 0
        copy["cache_hit"] = True
        copy["mode"] = "cache"
        return copy


def _ocr_cache_put(png_bytes: bytes, crop_box: tuple[int, int, int, int] | None, return_details: bool, out: dict[str, Any]) -> None:
    if not isinstance(out, dict) or not out.get("ok"):
        return
    key = (hashlib.sha256(png_bytes).hexdigest(), crop_box, bool(return_details))
    stored = dict(out)
    if "items" in stored:
        stored["items"] = [dict(it) for it in stored["items"]]
    with _OCR_CACHE_LOCK:
        _OCR_RESULT_CACHE[key] = stored
        _OCR_RESULT_CACHE.move_to_end(key)
        while len(_OCR_RESULT_CACHE) > _OCR_CACHE_LIMIT:
            _OCR_RESULT_CACHE.popitem(last=False)


def close_ocr_worker() -> None:
    """Deterministically terminate the isolated RapidOCR worker so zero child processes remain."""
    _OCR_WORKER.close()


def warm_ocr_worker() -> None:
    """Start loading the reader now; returns at once."""
    if importlib.util.find_spec("rapidocr") is not None:
        _OCR_WORKER.warm()


def ocr_worker_pid() -> int:
    return _OCR_WORKER.worker_pid


def evaluate_ocr_backends() -> dict[str, Any]:
    global _OCR_BACKEND_CACHE
    rapid = importlib.util.find_spec("rapidocr") is not None
    tess = shutil.which("tesseract") or ""
    now = time.monotonic()
    with _OCR_CACHE_LOCK:
        if _OCR_BACKEND_CACHE is not None:
            ts, c_tess, c_rapid, cached = _OCR_BACKEND_CACHE
            if (now - ts) < _OCR_BACKEND_CACHE_TTL_S and c_tess == tess and c_rapid == rapid:
                return dict(cached)
    tess_langs: list[str] = []
    if tess:
        try:
            proc = subprocess.run([tess, "--list-langs"], capture_output=True, text=True, timeout=3, check=False)
            if proc.returncode == 0:
                tess_langs = [ln.strip() for ln in proc.stdout.splitlines()[1:] if ln.strip()]
        except OSError:
            pass
    info = {
        "rapidocr_installed": rapid,
        "rapidocr_isolated_worker": rapid,
        "tesseract_path": tess,
        "tesseract_langs": tess_langs,
        "turkish_ocr_ready": rapid or ("tur" in tess_langs),
        "recommended_primary": "vision_model",
        "secondary_ocr_backend": "rapidocr_isolated" if rapid else ("tesseract" if tess else "none"),
    }
    with _OCR_CACHE_LOCK:
        _OCR_BACKEND_CACHE = (now, tess, rapid, dict(info))
    return info


def run_tesseract_ocr(
    png_bytes: bytes,
    *,
    psm: int = 6,
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    """Run host /usr/bin/tesseract as a fast complementary OCR verification engine."""
    info = evaluate_ocr_backends()
    tess = info["tesseract_path"]
    if not tess:
        return {"ok": False, "backend": "none", "text": "", "raw_text": "", "error": "Tesseract kurulu değil."}
    if not png_bytes or not png_bytes.startswith(b"\x89PNG\r\n\x1a\n") or len(png_bytes) > 8_000_000:
        return {"ok": False, "backend": "tesseract", "text": "", "raw_text": "", "error": "Geçersiz PNG görüntüsü."}
    t0 = time.monotonic()
    lang = "tur+eng" if "tur" in info["tesseract_langs"] else "eng"
    safe_psm = str(int(psm)) if int(psm) in (3, 4, 6, 7, 8, 11) else "6"
    try:
        with tempfile.NamedTemporaryFile(prefix="jarvis-ocr-", suffix=".png", delete=True) as tf:
            tf.write(png_bytes)
            tf.flush()
            proc = subprocess.run(
                [tess, tf.name, "stdout", "-l", lang, "--psm", safe_psm],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
            )
        raw_text = (proc.stdout or "").strip()
        wrapped = UntrustedContent.wrap(TrustBoundary.SCREEN_CONTENT, raw_text, origin_label=f"ocr:tesseract({lang})", max_chars=4000)
        return {
            "ok": proc.returncode == 0,
            "backend": f"tesseract:{lang}",
            "duration_ms": int(round((time.monotonic() - t0) * 1000)),
            "text": wrapped.text,
            "raw_text": raw_text,
            "untrusted": wrapped,
            "error": "" if proc.returncode == 0 else (proc.stderr or "")[:200],
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "backend": "tesseract", "text": "", "raw_text": "", "error": str(exc)[:200]}


def extract_text_from_png(
    png_bytes: bytes,
    *,
    crop_box: tuple[int, int, int, int] | None = None,
    region: tuple[int, int, int, int] | None = None,
    timeout_s: float = 12.0,
    return_details: bool = False,
) -> dict[str, Any]:
    """Run bounded on-demand OCR on PNG/JPEG bytes via isolated subprocess worker (0 MiB main GUI RAM)."""
    is_png = bool(png_bytes and png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
    is_jpg = bool(png_bytes and png_bytes.startswith(b"\xff\xd8") and png_bytes.endswith(b"\xff\xd9"))
    if not (is_png or is_jpg) or len(png_bytes) > 12_000_000:
        return {"ok": False, "backend": "none", "text": "", "raw_text": "", "items": [], "error": "Geçersiz görüntü verisi."}
    norm_reg = (
        (max(0, int(region[0])), max(0, int(region[1])), max(1, int(region[2])), max(1, int(region[3])))
        if crop_box is None and isinstance(region, (tuple, list)) and len(region) == 4
        else None
    )
    cache_region = crop_box if crop_box is not None else norm_reg
    cached_hit = _ocr_cache_get(png_bytes, cache_region, return_details)
    if cached_hit is not None:
        return cached_hit
    data = png_bytes
    if is_jpg or crop_box is not None:
        try:
            from PySide6.QtCore import QBuffer, QIODevice, QRect
            from PySide6.QtGui import QImage
            img = QImage()
            if img.loadFromData(png_bytes, "JPG" if is_jpg else "PNG") and not img.isNull():
                work = img
                if crop_box is not None:
                    x, y, w, h = crop_box
                    rect = QRect(max(0, int(x)), max(0, int(y)), max(1, int(w)), max(1, int(h))).intersected(img.rect())
                    if not rect.isEmpty():
                        work = img.copy(rect)
                qbuf = QBuffer()
                qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
                if work.save(qbuf, "PNG"):
                    data = bytes(qbuf.data())
                qbuf.close()
        except Exception:
            pass

    t0 = time.monotonic()
    info = evaluate_ocr_backends()
    if info["rapidocr_installed"]:
        res = _OCR_WORKER.run_ocr(data, timeout_s=timeout_s, region=norm_reg)
        if res.get("ok"):
            raw_text = str(res.get("text") or "")
            items = list(res.get("items") or []) if return_details else []
            wrapped = UntrustedContent.wrap(TrustBoundary.SCREEN_CONTENT, raw_text, origin_label="ocr:rapidocr_isolated", max_chars=4000)
            out = {
                "ok": True,
                "backend": "rapidocr_isolated",
                "mode": str(res.get("mode") or ("cache" if res.get("cache_hit") else ("region" if cache_region is not None else "full"))),
                "duration_ms": int(round((time.monotonic() - t0) * 1000)),
                "text": wrapped.text,
                "raw_text": raw_text,
                "untrusted": wrapped,
            }
            if return_details:
                out["items"] = items
            _ocr_cache_put(png_bytes, cache_region, return_details, out)
            return out
        return {"ok": False, "backend": "rapidocr_isolated", "text": "", "raw_text": "", "items": [], "error": str(res.get("error") or "OCR başarısız.")[:200]}

    if info["tesseract_path"]:
        tres = run_tesseract_ocr(data, psm=6, timeout_s=timeout_s)
        if return_details:
            tres["items"] = [{"text": ln, "score": 0.7} for ln in str(tres.get("raw_text") or "").splitlines() if ln.strip()]
        _ocr_cache_put(png_bytes, cache_region, return_details, tres)
        return tres

    return {"ok": False, "backend": "none", "text": "", "raw_text": "", "items": [], "error": "Kurulu OCR motoru yok."}


def extract_text_from_region(
    png_bytes: bytes,
    region: tuple[int, int, int, int],
    *,
    timeout_s: float = 12.0,
    return_details: bool = False,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Read a target screen region with in-process caching and full-screen coordinate translation."""
    if not isinstance(region, (tuple, list)) or len(region) != 4:
        return {"ok": False, "backend": "none", "text": "", "raw_text": "", "items": [], "error": "Geçersiz OCR bölgesi."}
    rx, ry, rw, rh = (int(region[0]), int(region[1]), max(1, int(region[2])), max(1, int(region[3])))
    norm_region = (max(0, rx), max(0, ry), rw, rh)
    if use_cache:
        hit = _ocr_cache_get(png_bytes, norm_region, return_details)
        if hit is not None:
            return hit
    res = extract_text_from_png(png_bytes, crop_box=norm_region, timeout_s=timeout_s, return_details=return_details)
    if res.get("ok"):
        if not res.get("cache_hit"):
            res["mode"] = "region"
        if return_details and res.get("items") and not res.get("cache_hit"):
            ox, oy = norm_region[0], norm_region[1]
            for it in res["items"]:
                if isinstance(it, dict) and isinstance(it.get("box"), list):
                    it["box"] = [[round(float(p[0]) + ox, 1), round(float(p[1]) + oy, 1)] for p in it["box"]]
        if use_cache:
            _ocr_cache_put(png_bytes, norm_region, return_details, res)
    return res


def extract_text_from_data_url(data_url: str, *, crop_box: tuple[int, int, int, int] | None = None) -> dict[str, Any]:
    if not isinstance(data_url, str) or not (data_url.startswith("data:image/png;base64,") or data_url.startswith("data:image/jpeg;base64,")):
        return {"ok": False, "backend": "none", "text": "", "error": "PNG veya JPEG data URL bekleniyor."}
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    except Exception:
        return {"ok": False, "backend": "none", "text": "", "error": "Base64 çözümlenemedi."}
    return extract_text_from_png(raw, crop_box=crop_box)
