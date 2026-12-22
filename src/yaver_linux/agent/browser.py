"""Isolated Browser Automation Service: Playwright (Chromium) primary + ephemeral QtWebEngineCore fallback.

Design & Safety:
- Primary engine: Playwright with project-local Chromium (`.playwright-browsers`), running in an
  isolated, short-lived subprocess (`playwright_worker.py`) with an ephemeral in-memory
  `BrowserContext` (zero cookies, zero personal Brave/Chrome/Firefox profile access, zero saved credentials).
- Fallback engine: `PySide6.QtWebEngineCore` in an isolated subprocess (`browser_worker.py`) with an
  off-the-record `QWebEngineProfile` if Playwright or Chromium is unavailable.
- Enforces timeouts, immediate cancellation, deterministic idle & close cleanup, CAPTCHA/anti-bot
  refusal, password-field refusal, tab limits, and UntrustedContent(TrustBoundary.BROWSER_DOM) wrapping.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

import importlib.util
from importlib.metadata import PackageNotFoundError
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import threading
import time
import uuid
from typing import Any

from ..security import PolicyError, require_normal_user
from .contracts import CapabilitySpec, RiskLevel, TrustBoundary, UntrustedContent
from .registry import CapabilityRegistry


def _find_playwright_browsers_dir() -> Path | None:
    candidates: list[Path] = []
    env_dir = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if env_dir:
        candidates.append(Path(env_dir).expanduser())
    project_root = _yaver_root()
    candidates.append(project_root / ".playwright-browsers")
    candidates.append(Path.home() / ".cache" / "ms-playwright")
    for cand in candidates:
        if cand.is_dir() and any(cand.glob("chromium*")):
            return cand
    return None


def evaluate_browser_backends() -> dict[str, Any]:
    """Truthfully evaluate Playwright (Chromium) and isolated QtWebEngineCore availability."""
    pw_installed = importlib.util.find_spec("playwright") is not None
    pw_browsers = _find_playwright_browsers_dir() if pw_installed else None
    pw_ready = bool(pw_installed and pw_browsers is not None)
    qtwe_installed = importlib.util.find_spec("PySide6.QtWebEngineCore") is not None
    brave_path = "/usr/bin/brave" if Path("/usr/bin/brave").is_file() else ""
    if pw_ready:
        active = "playwright_chromium"
        note_tr = f"Playwright + Chromium kurulu ve hazır ({pw_browsers})."
    elif pw_installed:
        active = "qtwebengine_ephemeral" if qtwe_installed else "unavailable"
        note_tr = "Playwright paketi kurulu ancak Chromium ikilisi bulunamadı; izole QtWebEngineCore yedeği aktif."
    else:
        active = "qtwebengine_ephemeral" if qtwe_installed else "unavailable"
        note_tr = (
            "Playwright kurulu değil; izole QtWebEngineCore yedeği kullanılabilir."
            if qtwe_installed
            else "Tarayıcı otomasyon motoru kurulu değil."
        )
    return {
        "playwright_installed": pw_installed,
        "playwright_ready": pw_ready,
        "playwright_browsers_path": str(pw_browsers) if pw_browsers else "",
        "playwright_requires_download": not pw_ready,
        "playwright_note_tr": note_tr,
        "qtwebengine_available": qtwe_installed,
        "active_isolated_backend": active,
        "fallback_backend": "qtwebengine_ephemeral" if (pw_ready and qtwe_installed) else "",
        "system_brave_binary": brave_path,
        "personal_session_isolated": True,
    }


class BrowserAutomationService:
    """Short-lived, isolated browser automation adapter with deterministic resource cleanup."""

    def __init__(
        self,
        *,
        allow_local_test: bool = False,
        idle_timeout_s: float = 30.0,
        backend: str = "auto",
        workspace_root: str | Path | None = None,
    ) -> None:
        self.allow_local_test = allow_local_test
        self._wrote = False  # a field of the open page was filled in
        self.idle_timeout_s = idle_timeout_s
        self.preferred_backend = backend  # "auto" | "playwright" | "qtwebengine"
        self.workspace_root: Path | None = Path(workspace_root).resolve() if workspace_root else None
        # Yaver's own output folder. It may live under a dot directory (.runtime), which is not a private folder.
        self.default_workspace: Path | None = None
        self._active_backend: str = ""
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._last_used = 0.0
        self._idle_timer: threading.Timer | None = None

    @property
    def session_active(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def active_backend(self) -> str:
        return self._active_backend or self._resolve_backend()

    @property
    def worker_pid(self) -> int:
        return int(self._proc.pid) if self.session_active and self._proc else 0

    def _resolve_backend(self) -> str:
        info = evaluate_browser_backends()
        if self.preferred_backend == "playwright":
            if info["playwright_ready"]:
                return "playwright"
            raise RuntimeError("Playwright + Chromium hazır değil.")
        if self.preferred_backend == "qtwebengine":
            if info["qtwebengine_available"]:
                return "qtwebengine"
            raise RuntimeError("QtWebEngineCore hazır değil.")
        # Auto: prefer Playwright Chromium, fall back to QtWebEngine
        if info["playwright_ready"]:
            return "playwright"
        if info["qtwebengine_available"]:
            return "qtwebengine"
        raise RuntimeError("Kullanılabilir izole tarayıcı motoru bulunamadı.")

    def _ensure_worker_locked(self) -> None:
        require_normal_user()
        if self.session_active:
            return
        self._close_locked()
        chosen = self._resolve_backend()
        env = {
            k: os.environ[k]
            for k in ("HOME", "PATH", "LANG", "LC_ALL", "XDG_RUNTIME_DIR")
            if k in os.environ
        }
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        if chosen == "playwright":
            from ..playwright_updates import active_browsers, read_active
            try:
                site, _ = read_active()
                paired = active_browsers()
            except PackageNotFoundError:
                site, paired = None, None
            if site is not None:
                env["PYTHONPATH"] = str(site) + os.pathsep + env["PYTHONPATH"]
                env["PYTHONDONTWRITEBYTECODE"] = "1"
            # A driver that needs a newer Chromium runs only with the browsers installed for it.
            pw_dir = paired or _find_playwright_browsers_dir()
            if pw_dir is not None:
                env["PLAYWRIGHT_BROWSERS_PATH"] = str(pw_dir)
            module = "yaver_linux.agent.playwright_worker"
        else:
            env["QT_QPA_PLATFORM"] = "offscreen"
            module = "yaver_linux.agent.browser_worker"

        self._proc = subprocess.Popen(
            [sys.executable, "-m", module],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
            shell=False,
        )
        self._active_backend = chosen
        self._last_used = time.monotonic()

    def _schedule_idle_cleanup(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        if self.idle_timeout_s > 0:
            t = threading.Timer(self.idle_timeout_s, self._idle_check)
            t.daemon = True
            t.start()
            self._idle_timer = t

    def _idle_check(self) -> None:
        with self._lock:
            if self.session_active and (time.monotonic() - self._last_used) >= self.idle_timeout_s:
                self._close_locked()

    def _call(self, op: str, params: dict[str, Any], *, timeout_s: float = 15.0, cancel_event=None) -> dict[str, Any]:
        with self._lock:
            self._ensure_worker_locked()
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
            req_id = uuid.uuid4().hex
            payload = {"id": req_id, "op": op, "params": params}
            try:
                self._proc.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                self._proc.stdin.flush()
            except OSError as exc:
                self._close_locked()
                raise RuntimeError(f"İzole tarayıcı işçisine yazılamadı: {exc}") from None

            deadline = time.monotonic() + max(1.0, float(timeout_s))
            buf = bytearray()
            fd = self._proc.stdout.fileno()
            with selectors.DefaultSelector() as sel:
                sel.register(fd, selectors.EVENT_READ)
                while True:
                    if cancel_event and cancel_event.is_set():
                        self._close_locked()
                        raise PolicyError("Tarayıcı otomasyonu kullanıcı tarafından iptal edildi.")
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        self._close_locked()
                        raise TimeoutError(f"Tarayıcı işlemi zaman aşımına uğradı ({timeout_s:.1f} sn).")
                    if not sel.select(min(0.1, rem)):
                        if self._proc.poll() is not None:
                            code = self._proc.returncode
                            self._close_locked()
                            raise RuntimeError(f"İzole tarayıcı işçisi beklenmedik biçimde sonlandı (kod {code}).")
                        continue
                    chunk = os.read(fd, 8192)
                    if not chunk:
                        self._close_locked()
                        raise RuntimeError("İzole tarayıcı işçisi bağlantıyı kapattı.")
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
                            self._schedule_idle_cleanup()
                            return msg

    def navigate(self, url: str, *, allow_local_test: bool | None = None, timeout_s: float = 12.0, cancel_event=None) -> dict[str, Any]:
        use_local = self.allow_local_test if allow_local_test is None else bool(allow_local_test)
        t0 = time.monotonic()
        self._wrote = False
        res = self._call(
            "navigate",
            {"url": url, "allow_local_test": use_local, "timeout_ms": int(timeout_s * 1000)},
            timeout_s=timeout_s + 4.0,
            cancel_event=cancel_event,
        )
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        if not res.get("ok"):
            return {
                "ok": False,
                "verified": False,
                "backend": self._active_backend,
                "blocked_by_captcha": bool(res.get("blocked_by_captcha")),
                "duration_ms": elapsed_ms,
                "error": res.get("error", "Sayfa açılamadı."),
                "summary": res.get("error", "Sayfa açılamadı."),
            }
        preview_text = str(res.get("text_preview") or "")
        wrapped = UntrustedContent.wrap(
            TrustBoundary.BROWSER_DOM,
            preview_text,
            origin_label=str(res.get("url") or url),
            max_chars=2400,
        ) if preview_text else None
        return {
            "ok": True,
            "verified": True,
            "backend": self._active_backend,
            "duration_ms": elapsed_ms,
            "tab_id": res.get("tab_id", ""),
            "nav_generation": res.get("nav_generation", 0),
            "title": res.get("title", ""),
            "url": res.get("url", url),
            "text_preview": wrapped.text if wrapped else "",
            "links": res.get("links") or [],
            "images": res.get("images") or [],
            "instruction_pattern_detected": bool(wrapped and wrapped.contains_instruction_pattern),
            "summary": f"İzole tarayıcıda ({self._active_backend}) sayfa açıldı: {res.get('title') or res.get('url')} ({elapsed_ms} ms)",
        }

    def batch_inspect_pages(
        self,
        urls: list[str],
        *,
        allow_local_test: bool | None = None,
        extract_patterns: list[str] | None = None,
        include_images: bool = True,
        include_links: bool = False,
        max_chars_per_page: int = 900,
        per_page_timeout_ms: int = 8000,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Deterministically inspect up to 15 unique read-only pages in ONE bounded worker call."""
        if self._resolve_backend() != "playwright":
            return {"ok": False, "verified": False, "error": "Toplu sayfa incelemesi yalnızca Playwright izole motorunda desteklenir."}
        use_local = self.allow_local_test if allow_local_test is None else bool(allow_local_test)
        clean_urls = [str(u).strip() for u in (urls or []) if str(u).strip()][:15]
        if not clean_urls:
            return {"ok": False, "verified": False, "error": "İncelenecek en az bir geçerli URL verilmelidir."}
        t0 = time.monotonic()
        total_timeout = min(75.0, max(18.0, len(clean_urls) * (per_page_timeout_ms / 1000.0) + 10.0))
        res = self._call(
            "batch_inspect_pages",
            {
                "urls": clean_urls,
                "allow_local_test": use_local,
                "extract_patterns": list(extract_patterns or [])[:6],
                "include_images": bool(include_images),
                "include_links": bool(include_links),
                "max_chars_per_page": max(200, min(2000, int(max_chars_per_page))),
                "per_page_timeout_ms": max(2000, min(10000, int(per_page_timeout_ms))),
            },
            timeout_s=total_timeout,
            cancel_event=cancel_event,
        )
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        if not res.get("ok"):
            return {
                "ok": False,
                "verified": False,
                "backend": self._active_backend,
                "duration_ms": elapsed_ms,
                "error": res.get("error", "Toplu sayfa incelemesi başarısız."),
                "summary": res.get("error", "Toplu sayfa incelemesi başarısız."),
            }
        raw_items = res.get("results") or []
        safe_items: list[dict[str, Any]] = []
        any_inj = False
        lines: list[str] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            if item.get("ok"):
                wrapped = UntrustedContent.wrap(
                    TrustBoundary.BROWSER_DOM,
                    str(item.get("text_snippet") or ""),
                    origin_label=str(item.get("final_url") or item.get("url") or "batch"),
                    max_chars=max(200, min(2000, int(max_chars_per_page))),
                )
                if wrapped.contains_instruction_pattern:
                    any_inj = True
                entry = {
                    "url": item.get("url", ""),
                    "final_url": item.get("final_url", ""),
                    "ok": True,
                    "title": item.get("title", ""),
                    "text_snippet": wrapped.text,
                    "matched_patterns": item.get("matched_patterns") or {},
                    "images": item.get("images") or [],
                    "links": item.get("links") or [],
                }
                safe_items.append(entry)
                pats = f" | eşleşmeler={entry['matched_patterns']}" if entry["matched_patterns"] else ""
                lines.append(f"• [OK] {entry['title'] or entry['url']}{pats}")
            else:
                safe_items.append(item)
                lines.append(f"• [ATLANDI] {item.get('url')}: {item.get('error', 'hata')}")
        succ = sum(1 for it in safe_items if it.get("ok"))
        return {
            "ok": True,
            "verified": True,
            "backend": self._active_backend,
            "duration_ms": elapsed_ms,
            "requested_count": len(safe_items),
            "succeeded_count": succ,
            "pages": safe_items,
            "instruction_pattern_detected": any_inj,
            "summary": (
                f"Toplu sayfa incelemesi tamamlandı ({succ}/{len(safe_items)} başarılı, {elapsed_ms} ms):\n"
                + "\n".join(lines[:15])
            ),
        }

    def discover_and_filter(
        self,
        seed_urls: list[str],
        *,
        link_filter_regex: str = "",
        require_all_patterns: list[str] | None = None,
        extract_patterns: list[str] | None = None,
        next_page_regex: str = "",
        max_candidates: int = 12,
        allow_local_test: bool | None = None,
        include_images: bool = True,
        max_chars_per_page: int = 900,
        per_page_timeout_ms: int = 8000,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Discover unique candidate links across seed/paginated listing pages and filter them in ONE bounded turn."""
        if self._resolve_backend() != "playwright":
            return {"ok": False, "verified": False, "error": "Çoklu sayfa keşfi ve filtreleme yalnızca Playwright izole motorunda desteklenir."}
        use_local = self.allow_local_test if allow_local_test is None else bool(allow_local_test)
        clean_seeds = [str(u).strip() for u in (seed_urls or []) if str(u).strip()][:3]
        if not clean_seeds:
            return {"ok": False, "verified": False, "error": "Keşif için en az bir geçerli başlangıç URL'si verilmelidir."}
        cand_lim = max(1, min(15, int(max_candidates)))
        t0 = time.monotonic()
        total_timeout = min(85.0, max(22.0, (cand_lim + len(clean_seeds)) * (per_page_timeout_ms / 1000.0) + 12.0))
        res = self._call(
            "discover_and_filter",
            {
                "seed_urls": clean_seeds,
                "link_filter_regex": str(link_filter_regex or "").strip()[:160],
                "require_all_patterns": list(require_all_patterns or [])[:5],
                "extract_patterns": list(extract_patterns or [])[:6],
                "next_page_regex": str(next_page_regex or "").strip()[:120],
                "max_candidates": cand_lim,
                "allow_local_test": use_local,
                "include_images": bool(include_images),
                "max_chars_per_page": max(200, min(2000, int(max_chars_per_page))),
                "per_page_timeout_ms": max(2000, min(10000, int(per_page_timeout_ms))),
            },
            timeout_s=total_timeout,
            cancel_event=cancel_event,
        )
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        if not res.get("ok"):
            return {
                "ok": False,
                "verified": False,
                "backend": self._active_backend,
                "duration_ms": elapsed_ms,
                "error": res.get("error", "Çoklu sayfa keşfi başarısız."),
                "summary": res.get("error", "Çoklu sayfa keşfi başarısız."),
            }
        raw_matched = res.get("matched_candidates") or []
        safe_matched: list[dict[str, Any]] = []
        any_inj = False
        lines: list[str] = []
        for item in raw_matched:
            if not isinstance(item, dict):
                continue
            wrapped = UntrustedContent.wrap(
                TrustBoundary.BROWSER_DOM,
                str(item.get("text_snippet") or ""),
                origin_label=str(item.get("final_url") or item.get("url") or "discover"),
                max_chars=max(200, min(2000, int(max_chars_per_page))),
            )
            if wrapped.contains_instruction_pattern:
                any_inj = True
            entry = {
                "url": item.get("url", ""),
                "final_url": item.get("final_url", ""),
                "title": item.get("title", ""),
                "text_snippet": wrapped.text,
                "matched_patterns": item.get("matched_patterns") or {},
                "images": item.get("images") or [],
            }
            safe_matched.append(entry)
            lines.append(f"• [EŞLEŞTİ] {entry['title'] or entry['url']} ({entry['final_url']})")
        disc_n = int(res.get("discovered_links_count", 0))
        sample_urls = list(res.get("discovered_sample_urls") or [])[:8]
        insp_n = int(res.get("inspected_count", 0))
        non_n = int(res.get("non_matching_count", 0))
        skip_errs = list(res.get("skipped_errors") or [])
        empty_note = (
            "• Koşulları sağlayan eşleşme bulunamadı."
            + (f" Örnek incelenen bağlantılar: {', '.join(sample_urls[:5])}" if sample_urls else "")
        )
        return {
            "ok": True,
            "verified": True,
            "backend": self._active_backend,
            "duration_ms": elapsed_ms,
            "seed_urls_visited": res.get("seed_urls_visited") or [],
            "seed_errors": res.get("seed_errors") or [],
            "discovered_links_count": disc_n,
            "discovered_sample_urls": sample_urls,
            "inspected_count": insp_n,
            "matched_count": len(safe_matched),
            "non_matching_count": non_n,
            "skipped_errors": skip_errs,
            "matched_candidates": safe_matched,
            "instruction_pattern_detected": any_inj,
            "summary": (
                f"Çoklu sayfa keşfi ve filtreleme tamamlandı ({disc_n} aday bağlantı, {insp_n} incelendi, "
                f"{len(safe_matched)} eşleşti, {non_n} elendi, {len(skip_errs)} atlandı, {elapsed_ms} ms):\n"
                + ("\n".join(lines[:15]) if lines else empty_note)
            ),
        }

    def discover_elements(self, *, cancel_event=None) -> dict[str, Any]:
        res = self._call("discover_elements", {}, timeout_s=8.0, cancel_event=cancel_event)
        if not res.get("ok"):
            return {"ok": False, "verified": False, "error": res.get("error", "DOM ögeleri okunamadı.")}
        elems = res.get("elements", [])
        lines = [f"• <{e.get('tag')}> {e.get('label') or e.get('selector')} ({e.get('selector')})" for e in elems[:20]]
        return {
            "ok": True,
            "verified": True,
            "backend": self._active_backend,
            "tab_id": res.get("tab_id", ""),
            "nav_generation": res.get("nav_generation", 0),
            "url": res.get("url", ""),
            "elements": elems,
            "summary": f"Sayfada {len(elems)} DOM ögesi bulundu:\n" + "\n".join(lines[:12]),
        }

    def read_content(self, *, max_chars: int = 12000, cancel_event=None) -> dict[str, Any]:
        res = self._call("read_content", {"max_chars": max_chars}, timeout_s=8.0, cancel_event=cancel_event)
        if not res.get("ok"):
            return {"ok": False, "verified": False, "error": res.get("error", "Sayfa içeriği okunamadı.")}
        wrapped = UntrustedContent.wrap(
            TrustBoundary.BROWSER_DOM,
            str(res.get("text") or ""),
            origin_label=str(res.get("url") or "isolated-browser"),
            max_chars=max_chars,
        )
        warn = f"\nUyarı: {wrapped.to_safe_dict()['warning']}" if wrapped.contains_instruction_pattern else ""
        return {
            "ok": True,
            "verified": True,
            "backend": self._active_backend,
            "tab_id": res.get("tab_id", ""),
            "nav_generation": res.get("nav_generation", 0),
            "title": res.get("title", ""),
            "url": res.get("url", ""),
            "text": wrapped.text,
            "untrusted": wrapped,
            "instruction_pattern_detected": wrapped.contains_instruction_pattern,
            "summary": f"Sayfa içeriği okundu ({res.get('title') or res.get('url')}):{warn}\n{wrapped.text[:1500]}",
        }

    def fill_input(
        self,
        selector: str,
        value: str,
        *,
        expected_nav_generation: int | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"selector": selector, "value": value}
        if expected_nav_generation is not None:
            params["expected_nav_generation"] = int(expected_nav_generation)
        self._wrote = True
        res = self._call("fill_input", params, timeout_s=8.0, cancel_event=cancel_event)
        if not res.get("ok"):
            return {
                "ok": False,
                "verified": False,
                "stale_element": bool(res.get("stale_element", False)),
                "error": res.get("error", "Form alanı doldurulamadı."),
            }
        matched = bool(res.get("matched")) if "matched" in res else (res.get("value") == value)
        return {
            "ok": True,
            "verified": matched,
            "require_verified": True,
            "backend": self._active_backend,
            "kind": res.get("kind", "text"),
            "value": res.get("value", ""),
            **({"selected_label": res["selected_label"]} if res.get("selected_label") else {}),
            "tab_id": res.get("tab_id", ""),
            "nav_generation": res.get("nav_generation", 0),
            "url": res.get("url", ""),
            "selector": selector,
            "summary": f"Form alanı dolduruldu ve doğrulandı ({selector} = {res.get('selected_label') or res.get('value', '')}).",
        }

    def _validate_upload_path(self, file_path: str, *, workspace_root: str | Path | None = None) -> Path:
        raw = str(file_path or "").strip()
        if not raw or any(ch in raw for ch in ("\x00", "\r", "\n")):
            raise PolicyError("Geçersiz dosya yolu.")
        ws = Path(workspace_root).resolve() if workspace_root else self.workspace_root
        cand = Path(raw).expanduser()
        if not cand.is_absolute():
            if ws is None:
                raise PolicyError("Göreli dosya yolu için aktif çalışma alanı gerekli.")
            cand = ws / cand
        # Block symlinks and credential/system paths strictly
        if cand.is_symlink():
            raise PolicyError("Sembolik bağlantı dosyaları tarayıcıya yüklenemez.")
        resolved = cand.resolve(strict=True)
        low = str(resolved).casefold()
        blocked_tokens = (
            "/.ssh/", "/.gnupg/", "/.aws/", "/.kube/", "/.pki/", "/.codex/",
            "/.gemini/", "/keyrings/", "/kwalletd/", "/etc/", "/proc/", "/sys/",
            "/.env", "id_rsa", "id_ed25519", "credentials", "secrets", "shadow", "passwd",
        )
        if any(tok in low for tok in blocked_tokens):
            raise PolicyError("Hassas veya kimlik bilgisi içeren dosya tarayıcıya yüklenemez.")
        if ws is not None:
            default_yaver_ws = (Path.home() / ".local" / "share" / "yaver-linux" / "workspace").resolve()
            allowed_roots = [ws]
            if default_yaver_ws.exists() and default_yaver_ws not in allowed_roots:
                allowed_roots.append(default_yaver_ws)
            for extra in (self.workspace_root, self.default_workspace.resolve() if self.default_workspace else None):
                if extra and extra not in allowed_roots:
                    allowed_roots.append(extra)
            if not any(resolved == root or root in resolved.parents for root in allowed_roots):
                raise PolicyError(f"Tarayıcı dosya yüklemesi yalnızca aktif çalışma alanı ({ws}) veya Yaver üretim klasöründeki dosyalara izin verir.")
        if not resolved.is_file():
            raise PolicyError("Yüklenecek hedef normal bir dosya değil.")
        size = resolved.stat().st_size
        if size <= 0 or size > 10 * 1024 * 1024:
            raise PolicyError("Yüklenecek dosya boş olmamalı ve 10 MiB sınırını aşmamalıdır.")
        return resolved

    _LOCAL_PREVIEW_SUFFIXES = (".html", ".htm")
    _LOCAL_PREVIEW_MAX_BYTES = 2 * 1024 * 1024

    def _validate_local_preview_path(self, file_path: str, *, workspace_root: str | Path | None = None) -> Path:
        raw = str(file_path or "").strip().strip("\"'")
        if not raw or len(raw) > 500 or any(ch in raw for ch in ("\x00", "\r", "\n")):
            raise PolicyError("Geçersiz önizleme dosyası yolu.")
        ws = Path(workspace_root).resolve() if workspace_root else self.workspace_root
        cand = Path(raw).expanduser()
        if not cand.is_absolute():
            if ws is None:
                raise PolicyError("Göreli önizleme yolu için aktif çalışma alanı gerekli.")
            cand = ws / cand
        if cand.is_symlink():
            raise PolicyError("Sembolik bağlantı önizleme olarak açılmaz.")
        if cand.suffix.lower() not in self._LOCAL_PREVIEW_SUFFIXES:
            raise PolicyError("Yerel önizleme yalnız .html veya .htm dosyası olabilir.")
        try:
            resolved = cand.resolve(strict=True)
        except (OSError, RuntimeError):
            raise PolicyError("Önizleme dosyası bulunamadı.") from None
        home_resolved = Path.home().resolve()
        default_yaver_ws = home_resolved / ".local" / "share" / "yaver-linux" / "workspace"
        own_ws = self.default_workspace.resolve() if self.default_workspace else None
        allowed_roots = [r for r in (ws, own_ws, default_yaver_ws if default_yaver_ws.exists() else None, home_resolved)
                         if r is not None]
        inside = [resolved.relative_to(root) for root in allowed_roots if resolved.is_relative_to(root)]
        if not inside:
            raise PolicyError("Yerel önizleme yalnız çalışma alanındaki veya ev klasöründeki dosyaları açar.")
        # Hidden is judged inside the folder the file belongs to: a workspace may itself sit below a dot directory.
        if all(any(part.startswith(".") for part in rel.parts) for rel in inside):
            raise PolicyError("Gizli klasördeki dosyalar önizleme olarak açılmaz.")
        st = resolved.stat()
        if not resolved.is_file() or st.st_uid != os.getuid():
            raise PolicyError("Önizleme size ait normal bir dosya olmalı.")
        if st.st_size <= 0 or st.st_size > self._LOCAL_PREVIEW_MAX_BYTES:
            raise PolicyError("Önizleme dosyası boş olmamalı ve 2 MiB sınırını aşmamalı.")
        return resolved

    _LOCAL_PREVIEW_IMG_MIMES = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }

    def _inline_local_preview_images(self, html: str, *, base_dir: Path) -> tuple[str, int]:
        """Safely inline relative workspace images into isolated preview HTML as data: URLs.

        Strict security boundary: relative paths only (no file://, no symlinks, no dot-dirs,
        no traversal outside base_dir, owner-owned regular files <= 4 MiB each, max 8 images).
        `file://` stays strictly disabled in Playwright.
        """
        import base64
        import re
        base_resolved = base_dir.resolve()
        inlined = 0
        total_bytes = 0

        def _repl(match: re.Match[str]) -> str:
            nonlocal inlined, total_bytes
            prefix, quote, raw_src, suffix_q = match.group(1), match.group(2), match.group(3), match.group(4)
            src = raw_src.strip()
            if (
                not src
                or inlined >= 8
                or src.startswith(("http://", "https://", "data:", "file:", "//", "/"))
                or any(ch in src for ch in ("\x00", "\r", "\n", "\\"))
            ):
                return match.group(0)
            cand = base_resolved / src
            if cand.is_symlink():
                return match.group(0)
            mime = self._LOCAL_PREVIEW_IMG_MIMES.get(cand.suffix.lower())
            if not mime:
                return match.group(0)
            try:
                res_img = cand.resolve(strict=True)
                rel = res_img.relative_to(base_resolved)
            except (OSError, RuntimeError, ValueError):
                return match.group(0)
            if any(part.startswith(".") for part in rel.parts):
                return match.group(0)
            try:
                st = res_img.stat()
                if not res_img.is_file() or st.st_uid != os.getuid():
                    return match.group(0)
                if st.st_size <= 0 or st.st_size > 4 * 1024 * 1024 or (total_bytes + st.st_size) > 16 * 1024 * 1024:
                    return match.group(0)
                raw = res_img.read_bytes()
            except OSError:
                return match.group(0)
            total_bytes += len(raw)
            inlined += 1
            b64 = base64.b64encode(raw).decode("ascii")
            return f"{prefix}{quote}data:{mime};base64,{b64}{suffix_q}"

        out_html = re.sub(
            r'(<img\b[^>]*?\bsrc\s*=\s*)(["\'])([^"\']+)(\2)',
            _repl,
            html,
            flags=re.IGNORECASE,
        )
        return out_html, inlined

    def open_local_preview(
        self, file_path: str, *, workspace_root: str | Path | None = None, timeout_s: float = 15.0, cancel_event=None,
    ) -> dict[str, Any]:
        """Load a user's local HTML draft preview into the isolated tab as content (never a file:// page).

        Remote images keep going through the worker's SSRF route guard; verified relative local images
        in the same workspace folder are safely inlined as data URLs so Playwright renders them without
        ever enabling file:// access.
        """
        resolved = self._validate_local_preview_path(file_path, workspace_root=workspace_root)
        if self._resolve_backend() != "playwright":
            return {"ok": False, "verified": False, "error": "Yerel önizleme için izole Playwright tarayıcısı gerekli."}
        html = resolved.read_text(encoding="utf-8", errors="replace")
        html, inlined_count = self._inline_local_preview_images(html, base_dir=resolved.parent)
        t0 = time.monotonic()
        res = self._call(
            "set_content", {"html": html, "timeout_ms": int(timeout_s * 1000)},
            timeout_s=timeout_s + 4.0, cancel_event=cancel_event,
        )
        elapsed_ms = int(round((time.monotonic() - t0) * 1000))
        if not res.get("ok"):
            return {"ok": False, "verified": False, "error": str(res.get("error") or "Önizleme açılamadı."),
                    "duration_ms": elapsed_ms}
        self._active_backend = "playwright"
        images = int(res.get("image_count") or 0)
        return {
            "ok": True,
            "verified": True,
            "backend": "playwright",
            "path": str(resolved),
            "title": str(res.get("title") or ""),
            "image_count": images,
            "inlined_local_images": inlined_count,
            "tab_id": res.get("tab_id", ""),
            "nav_generation": res.get("nav_generation", 0),
            "duration_ms": elapsed_ms,
            "summary": (
                f"Yerel önizleme izole tarayıcıda açıldı: {resolved.name} ({images} görsel"
                + (f", {inlined_count} yerel görsel gömüldü" if inlined_count else "")
                + f", {elapsed_ms} ms). Görselleri browser.verify_preview_images ile denetle."
            ),
        }

    def upload_file(
        self,
        selector: str,
        file_path: str,
        *,
        workspace_root: str | Path | None = None,
        expected_nav_generation: int | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        if self._resolve_backend() != "playwright":
            return {"ok": False, "verified": False, "error": "Dosya yükleme yalnızca Playwright izole motorunda desteklenir."}
        try:
            resolved = self._validate_upload_path(file_path, workspace_root=workspace_root)
        except (PolicyError, OSError, ValueError) as exc:
            return {"ok": False, "verified": False, "error": str(exc)}
        params: dict[str, Any] = {"selector": selector, "file_path": str(resolved)}
        if expected_nav_generation is not None:
            params["expected_nav_generation"] = int(expected_nav_generation)
        res = self._call("upload_file", params, timeout_s=10.0, cancel_event=cancel_event)
        if not res.get("ok"):
            return {
                "ok": False,
                "verified": False,
                "stale_element": bool(res.get("stale_element", False)),
                "error": res.get("error", "Dosya tarayıcı formuna yüklenemedi."),
            }
        files = list(res.get("files") or [])
        return {
            "ok": True,
            "verified": bool(res.get("verified")),
            "require_verified": True,
            "backend": self._active_backend,
            "selector": selector,
            "file_name": resolved.name,
            "files": files,
            "tab_id": res.get("tab_id", ""),
            "nav_generation": res.get("nav_generation", 0),
            "url": res.get("url", ""),
            "summary": f"Dosya ekleme doğrulandı ({selector}: {resolved.name}, {resolved.stat().st_size} bayt).",
        }

    def describe_element(self, selector: str) -> dict[str, Any]:
        """What this element says and whether pressing it sends a filled-in form; {} without an open page."""
        if not selector or self._proc is None:
            return {}
        from .boundaries import holds_personal_data

        res = self._call("describe_element", {"selector": selector}, timeout_s=4.0)
        if not res.get("ok"):  # it may appear, or answer, just before the click: not read is not the same as harmless
            return {"label": "", "button": "Okunamayan öğe", "typed": True} if self._wrote else {}
        return {"label": str(res.get("label") or ""), "submits": bool(res.get("submits")), "typed": bool(res.get("typed")),
                "button": bool(res.get("button")), "personal": bool(res.get("secret")) or holds_personal_data(str(res.get("written") or ""))}

    def click_element(
        self,
        selector: str,
        *,
        expected_nav_generation: int | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"selector": selector}
        if expected_nav_generation is not None:
            params["expected_nav_generation"] = int(expected_nav_generation)
        res = self._call("click_element", params, timeout_s=10.0, cancel_event=cancel_event)
        if not res.get("ok"):
            return {
                "ok": False,
                "verified": False,
                "stale_element": bool(res.get("stale_element", False)),
                "error": res.get("error", "Öge tıklanamadı."),
            }
        raw_prev = str(res.get("text_preview") or "")
        wrapped = UntrustedContent.wrap(
            TrustBoundary.BROWSER_DOM,
            raw_prev,
            origin_label=str(res.get("url") or "isolated-browser:click"),
            max_chars=900,
        ) if raw_prev else None
        return {
            "ok": True,
            "verified": True,
            "backend": self._active_backend,
            "tab_id": res.get("tab_id", ""),
            "nav_generation": res.get("nav_generation", 0),
            "url": res.get("url", ""),
            "title": res.get("title", ""),
            "navigated": bool(res.get("navigated", False)),
            "selector": selector,
            "clicked_text": res.get("text", ""),
            "text_preview": wrapped.text if wrapped else "",
            "summary": f"DOM ögesine tıklandı: {res.get('text') or selector} (URL: {res.get('url', '')}).",
        }

    def manage_tabs(self, action: str = "list", index: int = 0, *, cancel_event=None) -> dict[str, Any]:
        if self._resolve_backend() != "playwright":
            return {
                "ok": False,
                "verified": False,
                "error": "Çoklu sekme yönetimi yalnızca Playwright izole motorunda desteklenir (QtWebEngine tek sekme yedeğidir).",
            }
        res = self._call("tabs", {"action": action, "index": int(index)}, timeout_s=8.0, cancel_event=cancel_event)
        if not res.get("ok"):
            return {"ok": False, "verified": False, "error": res.get("error", "Sekme işlemi başarısız.")}
        if action == "list":
            tabs = res.get("tabs", [])
            lines = [f"• [{t['index']}] {'(aktif) ' if t.get('active') else ''}{t.get('title') or t.get('url') or 'Boş sekme'}" for t in tabs]
            return {"ok": True, "verified": True, "tabs": tabs, "summary": f"İzole tarayıcıda {len(tabs)} sekme açık:\n" + "\n".join(lines)}
        return {
            "ok": True,
            "verified": True,
            **{k: v for k, v in res.items() if k not in ("id", "ok")},
            "summary": f"Sekme işlemi tamamlandı ({action}; aktif sekme: {res.get('active_index', 0)}).",
        }

    def aria_snapshot(self, *, max_chars: int = 8000, cancel_event=None) -> dict[str, Any]:
        if self._resolve_backend() != "playwright":
            return self.read_content(max_chars=max_chars, cancel_event=cancel_event)
        res = self._call("aria_snapshot", {"max_chars": max_chars}, timeout_s=10.0, cancel_event=cancel_event)
        if not res.get("ok"):
            return {"ok": False, "verified": False, "error": res.get("error", "ARIA anlık görünümü alınamadı.")}
        wrapped = UntrustedContent.wrap(
            TrustBoundary.BROWSER_DOM,
            str(res.get("snapshot") or ""),
            origin_label=str(res.get("url") or "isolated-browser:aria"),
            max_chars=max_chars,
        )
        return {
            "ok": True,
            "verified": True,
            "backend": self._active_backend,
            "title": res.get("title", ""),
            "url": res.get("url", ""),
            "transfer_candidates": res.get("transfer_candidates", {}),
            "snapshot": wrapped.text,
            "untrusted": wrapped,
            "instruction_pattern_detected": wrapped.contains_instruction_pattern,
            "summary": f"ARIA erişilebilirlik görünümü ({res.get('title') or res.get('url')}):\n{wrapped.text[:2500]}",
        }

    def extract_structured(self, *, max_items: int = 60, cancel_event=None) -> dict[str, Any]:
        if self._resolve_backend() != "playwright":
            return self.read_content(cancel_event=cancel_event)
        res = self._call("extract_structured", {"max_items": max_items}, timeout_s=10.0, cancel_event=cancel_event)
        if not res.get("ok"):
            return {"ok": False, "verified": False, "error": res.get("error", "Yapısal sayfa verisi çıkarılamadı.")}
        payload = {
            "title": res.get("title", ""),
            "url": res.get("url", ""),
            "headings": res.get("headings", []),
            "links": res.get("links", []),
            "images": res.get("images", []),
            "tables": res.get("tables", []),
            "meta": res.get("meta", {}),
            "text_preview": res.get("text_preview", ""),
        }
        wrapped = UntrustedContent.wrap(
            TrustBoundary.BROWSER_DOM,
            json.dumps(payload, ensure_ascii=False),
            origin_label=str(res.get("url") or "isolated-browser:structured"),
            max_chars=14000,
        )
        return {
            "ok": True,
            "verified": True,
            "backend": self._active_backend,
            **payload,
            "untrusted": wrapped,
            "instruction_pattern_detected": wrapped.contains_instruction_pattern,
            "summary": (
                f"Yapısal veri çıkarıldı ({payload['title'] or payload['url']}): "
                f"{len(payload['headings'])} başlık, {len(payload['links'])} bağlantı, "
                f"{len(payload['tables'])} tablo, {len(payload['images'])} görsel."
            ),
        }

    def screenshot(self, *, save_path: str = "", workspace_root: str | Path | None = None, cancel_event=None) -> dict[str, Any]:
        if self._resolve_backend() != "playwright":
            return {"ok": False, "verified": False, "error": "Tarayıcı ekran görüntüsü yalnızca Playwright motorunda desteklenir."}
        res = self._call("screenshot", {}, timeout_s=12.0, cancel_event=cancel_event)
        if not res.get("ok"):
            return {"ok": False, "verified": False, "error": res.get("error", "Tarayıcı ekran görüntüsü alınamadı.")}
        import base64 as _b64
        from ..actions.portal import prepare_vision_png
        raw_png = _b64.b64decode(str(res.get("png_b64") or ""), validate=True)
        prepared = prepare_vision_png(raw_png)
        saved_abs = ""
        if str(save_path or "").strip():
            ws = Path(workspace_root).resolve() if workspace_root else self.workspace_root
            if ws is None:
                return {"ok": False, "verified": False, "error": "Ekran görüntüsünü kaydetmek için aktif çalışma alanı gerekli."}
            rel = str(save_path).strip()
            if not rel.lower().endswith(".png"):
                rel += ".png"
            dest = (ws / rel).resolve() if not Path(rel).is_absolute() else Path(rel).resolve()
            try:
                dest.relative_to(ws)
            except ValueError:
                return {"ok": False, "verified": False, "error": "Ekran görüntüsü yalnızca aktif çalışma alanı içine kaydedilebilir."}
            if dest.is_symlink():
                return {"ok": False, "verified": False, "error": "Sembolik bağlantı üzerine ekran görüntüsü yazılamaz."}
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw_png)
            saved_abs = str(dest)
        out = {
            "ok": True,
            "verified": True,
            "backend": self._active_backend,
            "title": res.get("title", ""),
            "url": res.get("url", ""),
            "width": prepared["width"],
            "height": prepared["height"],
            "bytes": prepared["bytes"],
            "image_data_url": prepared["data_url"],
            "summary": (
                f"İzole tarayıcı ekran görüntüsü alındı ve kaydedildi: {saved_abs} ({prepared['width']}×{prepared['height']})."
                if saved_abs
                else f"İzole tarayıcı ekran görüntüsü alındı ({prepared['width']}×{prepared['height']}, {max(1, prepared['bytes']//1024)} KB)."
            ),
        }
        if saved_abs:
            out["saved_path"] = saved_abs
            out["path"] = saved_abs
        return out

    def verify_preview_images(
        self, selector: str, expected_count: int, *, checks: list[str] | None = None, cancel_event=None,
    ) -> dict[str, Any]:
        if self.active_backend != "playwright":
            return {"ok": False, "verified": False, "error": "Önce izole Playwright sekmesinde önizlemeyi aç."}
        result = self._call(
            "verify_preview_images", {"selector": selector, "expected_count": expected_count, "checks": checks or []},
            timeout_s=8.0, cancel_event=cancel_event,
        )
        if not result.get("ok"):
            return {"ok": False, "verified": False, "error": str(result.get("error") or "Önizleme okunamadı.")}
        if not result.get("preview_visible"):
            summary = "Seçici tek bir görünür, düzenlenmeyen önizleme alanıyla eşleşmedi."
        else:
            count = result.get("image_count", 0)
            loaded = len(result.get("loaded_indexes") or [])
            summary = f"Önizlemede {count} görsel bulundu, {loaded} tanesi yüklenip çizildi. Beklenen sayı {expected_count}."
        result["summary"] = summary
        return {key: value for key, value in result.items() if key != "id"}

    def wait_for(self, *, selector: str = "", text: str = "", timeout_ms: int = 5000, cancel_event=None) -> dict[str, Any]:
        if self._resolve_backend() != "playwright":
            return {"ok": True, "verified": True, "summary": "Sayfa hazır."}
        res = self._call("wait_for", {"selector": selector, "text": text, "timeout_ms": timeout_ms}, timeout_s=max(6.0, timeout_ms / 1000.0 + 3.0), cancel_event=cancel_event)
        if not res.get("ok"):
            return {"ok": False, "verified": False, "error": res.get("error", "Beklenen öge zamanında görünmedi.")}
        return {"ok": True, "verified": True, "matched": res.get("matched", ""), "url": res.get("url", ""), "summary": f"Sayfa durumu doğrulandı ({res.get('matched')})."}

    def close_session(self) -> dict[str, Any]:
        with self._lock:
            was_active = self.session_active
            backend = self._active_backend
            self._close_locked()
        return {
            "ok": True,
            "verified": not self.session_active,
            "summary": (
                f"İzole tarayıcı oturumu ({backend or 'worker'}) kapatıldı ve bellek serbest bırakıldı."
                if was_active
                else "Aktif izole tarayıcı oturumu yok."
            ),
        }

    def _close_locked(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None
        proc = self._proc
        self._proc = None
        self._active_backend = ""
        if proc is None:
            return
        if proc.poll() is None and proc.stdin:
            try:
                proc.stdin.write((json.dumps({"id": "close", "op": "close", "params": {}}) + "\n").encode("utf-8"))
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
                        proc.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        pass

    def close(self) -> None:
        self.close_session()

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        def avail() -> tuple[bool, str]:
            info = evaluate_browser_backends()
            if info["playwright_ready"]:
                return True, "Playwright + Chromium hazır"
            if info["qtwebengine_available"]:
                return True, "İzole QtWebEngineCore hazır"
            return False, "Tarayıcı otomasyon motoru kurulu değil"

        specs = [
            CapabilitySpec(
                name="browser.inspect_backend",
                title_tr="Tarayıcı otomasyon altyapısını denetle",
                description_tr="Playwright (Chromium) ve izole QtWebEngineCore kullanılabilirliğini raporlar.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: {
                    "ok": True,
                    "verified": True,
                    "backends": evaluate_browser_backends(),
                    "summary": (
                        f"Aktif izole tarayıcı motoru: {evaluate_browser_backends()['active_isolated_backend']}. "
                        f"{evaluate_browser_backends()['playwright_note_tr']}"
                    ),
                },
                source="browser",
            ),
            CapabilitySpec(
                name="browser.navigate",
                title_tr="İzole tarayıcıda sayfa aç",
                description_tr="Kişisel çerez ve oturumlardan tamamen yalıtılmış geçici bağlamda sayfa yükler. Kullanıcı bunu görmez: “tarayıcıda aç” dediyse desktop.open_url kullan.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=20.0,
                input_schema={
                    "type": "object",
                    "required": ["url"],
                    "properties": {
                        "url": {"type": "string", "minLength": 8, "maxLength": 500},
                        "allow_local_test": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.navigate(
                    p["url"],
                    allow_local_test=bool(self.allow_local_test and p.get("allow_local_test", True)),
                    cancel_event=h.cancel_event,
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.open_local_preview",
                title_tr="Yerel taslak önizlemesini izole tarayıcıda aç",
                description_tr=(
                    "Çalışma alanındaki veya ev klasöründeki (gizli olmayan) kendi .html taslak önizlemeni "
                    "kişisel tarayıcıya dokunmadan izole Playwright sekmesine içerik olarak yükler. Ardından "
                    "browser.verify_preview_images ile görsel sayısı, boyut ve başlık rengini denetle. "
                    "Forum/belge önizlemesi için ekran paylaşımı veya kişisel tarayıcı gerekmez."
                ),
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=20.0,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 500}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.open_local_preview(
                    p["path"],
                    workspace_root=(ctx.get("workspace_root") if isinstance(ctx, dict) else getattr(ctx, "workspace_root", None)) or self.workspace_root,
                    cancel_event=h.cancel_event,
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.batch_inspect_pages",
                title_tr="Birden çok sayfayı tek adımda toplu incele",
                description_tr="En fazla 15 benzersiz salt okunur HTTPS sayfasını (profil, haber, belge) tek bounded turda tarar, metin/görsel/kalıp çıkarır.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=75.0,
                input_schema={
                    "type": "object",
                    "required": ["urls"],
                    "properties": {
                        "urls": {
                            "type": "array",
                            "items": {"type": "string", "minLength": 8, "maxLength": 500},
                            "minItems": 1,
                            "maxItems": 15,
                        },
                        "extract_patterns": {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 120},
                            "maxItems": 6,
                        },
                        "include_images": {"type": "boolean"},
                        "include_links": {"type": "boolean"},
                        "max_chars_per_page": {"type": "integer", "minimum": 200, "maximum": 2000},
                        "allow_local_test": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.batch_inspect_pages(
                    list(p["urls"]),
                    allow_local_test=p.get("allow_local_test"),
                    extract_patterns=list(p.get("extract_patterns") or []),
                    include_images=bool(p.get("include_images", True)),
                    include_links=bool(p.get("include_links", False)),
                    max_chars_per_page=int(p.get("max_chars_per_page", 900)),
                    cancel_event=h.cancel_event,
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.discover_and_filter",
                title_tr="Liste/sayfalanmış sayfalardan aday keşfet ve filtrele",
                description_tr="1-3 başlangıç/sayfalanmış listeden regex ile benzersiz bağlantıları keşfeder, en fazla 15 aday sayfayı tek turda açıp tüm gerekli kalıplara göre filtreler.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=85.0,
                input_schema={
                    "type": "object",
                    "required": ["seed_urls"],
                    "properties": {
                        "seed_urls": {
                            "type": "array",
                            "items": {"type": "string", "minLength": 8, "maxLength": 500},
                            "minItems": 1,
                            "maxItems": 3,
                        },
                        "link_filter_regex": {"type": "string", "maxLength": 160},
                        "require_all_patterns": {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 120},
                            "maxItems": 5,
                        },
                        "extract_patterns": {
                            "type": "array",
                            "items": {"type": "string", "maxLength": 120},
                            "maxItems": 6,
                        },
                        "next_page_regex": {"type": "string", "maxLength": 120},
                        "max_candidates": {"type": "integer", "minimum": 1, "maximum": 15},
                        "include_images": {"type": "boolean"},
                        "max_chars_per_page": {"type": "integer", "minimum": 200, "maximum": 2000},
                        "allow_local_test": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.discover_and_filter(
                    list(p["seed_urls"]),
                    link_filter_regex=str(p.get("link_filter_regex", "")),
                    require_all_patterns=list(p.get("require_all_patterns") or []),
                    extract_patterns=list(p.get("extract_patterns") or []),
                    next_page_regex=str(p.get("next_page_regex", "")),
                    max_candidates=int(p.get("max_candidates", 12)),
                    allow_local_test=p.get("allow_local_test"),
                    include_images=bool(p.get("include_images", True)),
                    max_chars_per_page=int(p.get("max_chars_per_page", 900)),
                    cancel_event=h.cancel_event,
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.discover_elements",
                title_tr="Sayfadaki DOM ögelerini keşfet",
                description_tr="İzole tarayıcıdaki açık sayfanın bağlantı, düğme ve form alanlarını listeler.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.discover_elements(cancel_event=h.cancel_event),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.read_content",
                title_tr="İzole tarayıcı sayfa içeriğini oku",
                description_tr="Açık sayfanın görünür metnini güvenilmeyen veri sınırıyla okur.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"max_chars": {"type": "integer", "minimum": 100, "maximum": 16000}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.read_content(
                    max_chars=int(p.get("max_chars", 12000)), cancel_event=h.cancel_event
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.fill_input",
                title_tr="İzole sayfada test form alanını doldur",
                description_tr="Parola dışı güvenli form alanına metin yazar.",
                category="browser",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["selector", "value"],
                    "properties": {
                        "selector": {"type": "string", "minLength": 1, "maxLength": 200},
                        "value": {"type": "string", "maxLength": 2000},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.fill_input(p["selector"], p["value"], cancel_event=h.cancel_event),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.upload_file",
                title_tr="İzole tarayıcı formuna dosya ekle",
                description_tr="Çalışma alanındaki güvenli dosyayı <input type='file'> alanına ekler ve DOM'dan doğrular.",
                category="browser",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["selector", "file_path"],
                    "properties": {
                        "selector": {"type": "string", "minLength": 1, "maxLength": 200},
                        "file_path": {"type": "string", "minLength": 1, "maxLength": 400},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.upload_file(
                    p["selector"],
                    p["file_path"],
                    workspace_root=(ctx.get("workspace_root") if isinstance(ctx, dict) else getattr(ctx, "workspace_root", None)) or self.workspace_root,
                    cancel_event=h.cancel_event,
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.click_element",
                title_tr="İzole sayfada DOM ögesine tıkla",
                description_tr="Seçici ile belirtilen düğme veya bağlantıya tıklar (CAPTCHA/bot kapısı hariç).",
                category="browser",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=False,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["selector"],
                    "properties": {"selector": {"type": "string", "minLength": 1, "maxLength": 200}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.click_element(p["selector"], cancel_event=h.cancel_event),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.tabs",
                title_tr="İzole tarayıcı sekmelerini yönet",
                description_tr="Playwright izole bağlamında sekmeleri listeler, açar, değiştirir veya kapatır.",
                category="browser",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["action"],
                    "properties": {
                        "action": {"type": "string", "enum": ["list", "new", "switch", "close"]},
                        "index": {"type": "integer", "minimum": 0, "maximum": 10},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.manage_tabs(
                    str(p["action"]), int(p.get("index", 0)), cancel_event=h.cancel_event
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.aria_snapshot",
                title_tr="Sayfanın ARIA erişilebilirlik ağacını al",
                description_tr="Playwright'ın yapılandırılmış ARIA erişilebilirlik görünümünü döndürür (düşük token, görsel gerekmeden yapısal anlayış).",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"max_chars": {"type": "integer", "minimum": 500, "maximum": 14000}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.aria_snapshot(
                    max_chars=int(p.get("max_chars", 8000)), cancel_event=h.cancel_event
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.extract_structured",
                title_tr="Sayfadan yapısal veri çıkar (tablo/bağlantı/görsel)",
                description_tr="Açık sayfadaki başlıkları, bağlantıları, tabloları, görsel alt etiketlerini ve veri özniteliklerini çıkarır.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"max_items": {"type": "integer", "minimum": 10, "maximum": 100}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.extract_structured(
                    max_items=int(p.get("max_items", 60)), cancel_event=h.cancel_event
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.screenshot",
                title_tr="İzole tarayıcı ekran görüntüsü al",
                description_tr="Açık izole tarayıcı sekmesinin PNG görüntüsünü alır; save_path verilirse çalışma alanına kaydeder.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "save_path": {"type": "string", "maxLength": 240},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.screenshot(
                    save_path=str(p.get("save_path", "")),
                    workspace_root=(ctx.get("workspace_root") if isinstance(ctx, dict) else getattr(ctx, "workspace_root", None)) or self.workspace_root,
                    cancel_event=h.cancel_event,
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.verify_preview_images",
                title_tr="Tarayıcı önizlemesindeki görselleri doğrula",
                description_tr=(
                    "İzole Playwright sekmesinde tek bir görünür önizleme alanının CSS seçicisini kullanır. "
                    "Görsel sayısı ve yüklenme ile seçilen boyut, kaynak, başlık rengi ve emoji ölçütlerini denetler."
                ),
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["selector", "expected_count"],
                    "properties": {
                        "selector": {"type": "string", "minLength": 1, "maxLength": 300},
                        "expected_count": {"type": "integer", "minimum": 1, "maximum": 40},
                        "checks": {"type": "array", "maxItems": 4, "uniqueItems": True, "items": {
                            "type": "string", "enum": ["equal_size", "different_sources", "no_emoji", "colored_headings"],
                        }},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.verify_preview_images(
                    p["selector"], p["expected_count"], checks=p.get("checks"), cancel_event=h.cancel_event,
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.wait_for",
                title_tr="Sayfada öge veya metin bekle",
                description_tr="Belirli bir seçicinin veya metnin görünmesini sınırlı süreyle bekler.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "selector": {"type": "string", "maxLength": 200},
                        "text": {"type": "string", "maxLength": 200},
                        "timeout_ms": {"type": "integer", "minimum": 200, "maximum": 12000},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.wait_for(
                    selector=str(p.get("selector", "")),
                    text=str(p.get("text", "")),
                    timeout_ms=int(p.get("timeout_ms", 5000)),
                    cancel_event=h.cancel_event,
                ),
                availability_check=avail,
                source="browser",
            ),
            CapabilitySpec(
                name="browser.close_session",
                title_tr="İzole tarayıcı oturumunu kapat",
                description_tr="Geçici tarayıcı işçisini sonlandırır ve belleği temizler.",
                category="browser",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.close_session(),
                source="browser",
            ),
        ]
        for spec in specs:
            registry.register(spec, replace=True)
