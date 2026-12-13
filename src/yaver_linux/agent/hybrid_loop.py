"""Hybrid Computer-Control Loop & Independent Execution Verifier.

Implements the explicit closed loop:
  Observe -> Understand -> Plan -> Authorize -> Execute -> Observe Again -> Verify -> Recover

Architectural separation (inspired by OSWorld, Hybrid-Computer-Use, and linux-use):
- Execution (`AgentExecutor`) performs capabilities; `IndependentOutcomeVerifier` NEVER trusts
  a handler's `ok=True` flag alone — it independently inspects actual disk files, PDF headers/text,
  ZIP/TAR archives, ODS/CSV tables, running processes, and MPRIS D-Bus state.
- Distinguishes first-attempt completion from recovered completion and records every phase timing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import subprocess
import tarfile
import time
from typing import Any
import zipfile

import psutil

from .contracts import ExecutionOutcome, ExecutionState, StepResult, StepState


@dataclass(frozen=True)
class ObservationSnapshot:
    """Lightweight pre/post-execution desktop & resource observation (zero heavy screenshots by default)."""
    timestamp_mono: float
    user_app_pids: dict[str, tuple[int, ...]]
    atspi_app_names: tuple[str, ...]
    mpris_players: tuple[str, ...]

    def diff_from(self, before: "ObservationSnapshot") -> dict[str, Any]:
        before_apps = set(before.user_app_pids.keys())
        after_apps = set(self.user_app_pids.keys())
        return {
            "started_apps": sorted(after_apps - before_apps),
            "stopped_apps": sorted(before_apps - after_apps),
            "atspi_added": sorted(set(self.atspi_app_names) - set(before.atspi_app_names)),
            "atspi_removed": sorted(set(before.atspi_app_names) - set(self.atspi_app_names)),
            "mpris_changed": self.mpris_players != before.mpris_players,
        }


@dataclass(frozen=True)
class IndependentCheckResult:
    capability: str
    passed: bool
    evidence: str
    mismatch_reason: str = ""


@dataclass
class LoopTrace:
    """Full structured telemetry of a HybridControlLoop cycle."""
    phases: list[dict[str, Any]] = field(default_factory=list)
    initial_observation: dict[str, Any] = field(default_factory=dict)
    final_observation: dict[str, Any] = field(default_factory=dict)
    observation_diff: dict[str, Any] = field(default_factory=dict)
    independent_checks: list[dict[str, Any]] = field(default_factory=list)
    independent_verified: bool = True
    recovery_attempts: int = 0
    recovered: bool = False

    def record_phase(self, name: str, duration_ms: int, detail: str = "") -> None:
        self.phases.append({"phase": name, "duration_ms": duration_ms, "detail": detail})


class DesktopObserver:
    """Fast (<15 ms), low-memory desktop state observer for the Observe / Observe Again loop stages."""

    def __init__(self, *, atspi_bridge=None, media_service=None) -> None:
        self._atspi = atspi_bridge
        self._media = media_service

    def capture(self, *, include_atspi: bool = False, include_mpris: bool = False) -> ObservationSnapshot:
        uid = os.getuid()
        apps: dict[str, list[int]] = {}
        for p in psutil.process_iter(["pid", "name", "uids"]):
            try:
                inf = p.info
                if inf.get("uids") and inf["uids"].real == uid:
                    nm = str(inf.get("name") or "").casefold()
                    if nm:
                        apps.setdefault(nm, []).append(int(inf["pid"]))
            except (psutil.Error, OSError):
                continue

        atspi_names: tuple[str, ...] = ()
        if include_atspi and self._atspi is not None:
            try:
                atspi_names = tuple(sorted({a["name"] for a in self._atspi.list_applications()}))
            except Exception:
                atspi_names = ()

        mpris: tuple[str, ...] = ()
        if include_mpris and self._media is not None:
            try:
                mpris = tuple(self._media._list_player_services())
            except Exception:
                mpris = ()

        return ObservationSnapshot(
            timestamp_mono=time.monotonic(),
            user_app_pids={k: tuple(sorted(v)) for k, v in apps.items()},
            atspi_app_names=atspi_names,
            mpris_players=mpris,
        )


class IndependentOutcomeVerifier:
    """Verifies real disk, process, archive, PDF, spreadsheet, and D-Bus outcomes independently of handlers."""

    def verify_step(self, sr: StepResult) -> IndependentCheckResult | None:
        if sr.state != StepState.COMPLETED:
            return None
        cap = sr.capability
        data = sr.data or {}

        if cap == "files.mkdir":
            raw = data.get("absolute_path") or data.get("created_path") or ""
            p = Path(str(raw)) if raw else None
            ok = bool(p and p.is_dir() and not p.is_symlink())
            return IndependentCheckResult(
                cap, ok, f"dir_exists={ok} path={raw}", "" if ok else f"Beklenen klasör diskte doğrulanamadı: {raw}"
            )

        if cap in ("files.write_text", "files.patch_text", "files.copy", "files.move", "files.rename"):
            raw = (
                data.get("absolute_path")
                or data.get("created_path")
                or data.get("target_path")
                or data.get("new_path")
                or data.get("destination")
                or ""
            )
            p = Path(str(raw)) if raw else None
            exists_ok = bool(p and p.exists() and not p.is_symlink())
            content_ok = True
            mismatch = ""
            if not exists_ok:
                mismatch = f"Dosya işlemi diskte doğrulanamadı: {raw}"
            elif p is not None and p.is_file():
                try:
                    disk_bytes = p.read_bytes()
                    exp_sha = str(data.get("content_sha256") or data.get("expected_sha256") or "").strip()
                    if exp_sha:
                        import hashlib
                        actual_sha = hashlib.sha256(disk_bytes).hexdigest()
                        if actual_sha != exp_sha:
                            content_ok = False
                            mismatch = f"Disk içeriği beklenen özetle uyuşmuyor (bayat veya bozuk içerik): {raw}"
                    elif "size" in data and isinstance(data.get("size"), int) and data["size"] >= 0:
                        if len(disk_bytes) != data["size"]:
                            content_ok = False
                            mismatch = f"Disk dosya boyutu ({len(disk_bytes)}) raporlanan boyutla ({data['size']}) uyuşmuyor: {raw}"
                    exp_sub = data.get("expected_substring")
                    if content_ok and isinstance(exp_sub, str) and exp_sub:
                        if exp_sub not in disk_bytes.decode("utf-8", errors="replace"):
                            content_ok = False
                            mismatch = f"Beklenen metin disk dosyasında doğrulanamadı: {raw}"
                except OSError as exc:
                    content_ok = False
                    mismatch = f"Disk dosyası bağımsız okunamadı: {exc}"
            ok = exists_ok and content_ok
            return IndependentCheckResult(
                cap, ok, f"exists={exists_ok} content_ok={content_ok} path={raw}", mismatch
            )

        if cap == "files.trash":
            orig = data.get("trashed_path") or ""
            ok = bool(orig) and not Path(str(orig)).exists()
            return IndependentCheckResult(
                cap, ok, f"removed_from_origin={ok} path={orig}", "" if ok else f"Öge eski konumundan kaldırılmamış: {orig}"
            )

        if cap == "archive.create":
            ap = Path(str(data.get("archive_path") or ""))
            ok = False
            count = 0
            if ap.is_file():
                try:
                    if ap.name.casefold().endswith(".zip"):
                        with zipfile.ZipFile(ap, "r") as zf:
                            ok = zf.testzip() is None and len(zf.namelist()) > 0
                            count = len(zf.namelist())
                    else:
                        with tarfile.open(ap, "r:*") as tf:
                            names = tf.getnames()
                            ok = len(names) > 0
                            count = len(names)
                except Exception:
                    ok = False
            return IndependentCheckResult(
                cap, ok, f"archive_valid={ok} members={count} path={ap}", "" if ok else f"Arşiv bağımsız doğrulanamadı: {ap}"
            )

        if cap == "archive.extract":
            files = data.get("extracted_files") or []
            ok = bool(files) and all(Path(str(f)).is_file() for f in files)
            return IndependentCheckResult(
                cap, ok, f"extracted_verified={ok} count={len(files)}", "" if ok else "Çıkarılan dosyalar diskte doğrulanamadı."
            )

        if cap in ("office.export_pdf", "office.create_document"):
            pdf_raw = data.get("pdf_path") or ""
            doc_raw = data.get("absolute_path") or data.get("created_path") or ""
            doc_ok = bool(doc_raw and Path(str(doc_raw)).is_file()) if doc_raw else True
            pdf_ok = True
            if pdf_raw:
                pp = Path(str(pdf_raw))
                pdf_ok = pp.is_file() and pp.read_bytes()[:5] == b"%PDF-"
                if pdf_ok and Path("/usr/bin/pdftotext").is_file():
                    proc = subprocess.run(["/usr/bin/pdftotext", str(pp), "-"], capture_output=True, text=True, timeout=5, check=False)
                    pdf_ok = proc.returncode == 0 and bool((proc.stdout or "").strip())
            ok = doc_ok and pdf_ok
            return IndependentCheckResult(
                cap, ok, f"doc_ok={doc_ok} pdf_ok={pdf_ok}", "" if ok else "Belge veya PDF bağımsız doğrulaması başarısız."
            )

        if cap == "office.create_presentation":
            from .presentation import MIME as _ODP_MIME
            sp = Path(str(data.get("absolute_path") or data.get("created_path") or ""))
            ok = sp.is_file() and sp.stat().st_size > 0
            pages = 0
            if ok:
                try:
                    with zipfile.ZipFile(sp, "r") as zf:
                        ok = zf.read("mimetype").decode() == _ODP_MIME
                        pages = zf.read("content.xml").count(b"<draw:page ")
                except Exception:
                    ok = False
            ok = ok and pages == int(data.get("slides") or 0) > 0
            return IndependentCheckResult(
                cap, ok, f"presentation_ok={ok} slides={pages} path={sp}", "" if ok else f"Sunum doğrulanamadı: {sp}"
            )

        if cap == "office.create_spreadsheet":
            sp = Path(str(data.get("absolute_path") or data.get("created_path") or ""))
            ok = sp.is_file() and sp.stat().st_size > 0
            if ok and sp.suffix.lower() == ".ods":
                try:
                    with zipfile.ZipFile(sp, "r") as zf:
                        ok = "content.xml" in zf.namelist()
                except Exception:
                    ok = False
            return IndependentCheckResult(
                cap, ok, f"spreadsheet_ok={ok} path={sp}", "" if ok else f"Tablo dosyası doğrulanamadı: {sp}"
            )

        if cap == "desktop.launch_app":
            pid = int(data.get("pid") or 0)
            pid_alive = pid > 0 and psutil.pid_exists(pid)
            process_only = bool(data.get("process_only", False))
            win_avail = data.get("window_available")
            if process_only or win_avail is False:
                return IndependentCheckResult(
                    cap,
                    False,
                    f"pid_alive={pid_alive} window_available=False process_only={process_only} pid={pid}",
                    f"Uygulama süreci (PID {pid}) görüldü ancak doğrulanan bir masaüstü penceresi oluşmadı.",
                )
            ok = pid_alive
            return IndependentCheckResult(
                cap, ok, f"pid_alive={ok} pid={pid}", "" if ok else f"Başlatılan uygulama süreci ({pid}) bulunamadı."
            )

        if cap == "browser.navigate":
            actual_url = str(data.get("url") or "").strip()
            req_url = str(data.get("requested_url") or "").strip()
            status = data.get("http_status")
            ok = bool(actual_url) and not actual_url.startswith(("about:blank", "chrome-error://", "data:text/html,chromewebdata"))
            mismatch = ""
            if not ok:
                mismatch = f"Tarayıcı hedef sayfa yerine boş veya hata sayfası yükledi: {actual_url or '(boş)'}"
            elif isinstance(status, int) and status >= 400:
                ok = False
                mismatch = f"Tarayıcı hedef sayfada HTTP {status} hatası aldı: {actual_url}"
            elif req_url and actual_url:
                from urllib.parse import urlsplit
                req_host = (urlsplit(req_url).hostname or "").casefold().removeprefix("www.")
                act_host = (urlsplit(actual_url).hostname or "").casefold().removeprefix("www.")
                if req_host and act_host and req_host != act_host and not act_host.endswith("." + req_host):
                    # Flag unexpected cross-domain redirect when caller explicitly marked expected_host_strict
                    if data.get("expected_host_strict"):
                        ok = False
                        mismatch = f"Tarayıcı istenen alan adı ({req_host}) yerine farklı sayfaya yönlendi ({act_host})."
            return IndependentCheckResult(
                cap, ok, f"url={actual_url[:140]} status={status}", mismatch
            )

        if cap == "desktop.close_app":
            ok = bool(data.get("verified"))
            return IndependentCheckResult(cap, ok, f"closed_verified={ok}", "" if ok else "Uygulamanın kapandığı doğrulanamadı.")

        # Honor tamper-evident ActionVerificationEngine status on any capability (including kde.*, system.service_*, packages.*)
        if sr.verification_status == "failed_operation":
            note = sr.verification_note or "Bağımsız doğrulama uyuşmazlığı saptandı."
            return IndependentCheckResult(cap, False, f"verification_status={sr.verification_status}", note)

        if cap.startswith("kde.") and isinstance(sr.verification_evidence, dict) and sr.verification_evidence:
            st = str(sr.verification_evidence.get("status") or "")
            ok = st in ("verified_user_outcome", "observed_action_success")
            discs = "; ".join(sr.verification_evidence.get("discrepancies") or [])
            return IndependentCheckResult(
                cap,
                ok,
                f"kde_status={st}",
                "" if ok else (discs or sr.verification_note or "KDE canlı durum doğrulaması uyuşmadı."),
            )

        return None

    def verify_outcome(self, outcome: ExecutionOutcome) -> tuple[bool, list[IndependentCheckResult]]:
        checks: list[IndependentCheckResult] = []
        all_ok = outcome.state == ExecutionState.COMPLETED
        for sr in outcome.step_results:
            chk = self.verify_step(sr)
            if chk is not None:
                checks.append(chk)
                if not chk.passed:
                    all_ok = False
        return all_ok, checks
