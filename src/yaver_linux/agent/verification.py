"""General Action Verification, Classification, Settling, and Verified Rollback Architecture.

Addresses the systemic class of false-success defects where a successful exit code, D-Bus reply,
matching config file, click dispatch, or write call does not prove the actual user-visible outcome.

Lifecycle:
  1. Classify capability (`ReversibilityClass`, `VerificationContract`).
  2. Capture fresh pre-action baseline & targeted backup (`PreActionBaseline`).
  3. Execute authorized action through the single existing `AgentExecutor`.
  4. Perform bounded readiness settling (`wait_for_settling`) — no arbitrary blind sleeps.
  5. Perform independent post-action observation & expected-vs-actual comparison.
  6. Detect partial completion, runtime type/identity mismatches, and unintended side effects.
  7. Support concurrent-change-aware rollback with independent post-rollback verification.
  8. Produce tamper-evident `ActionVerificationEvidence` that the model cannot fabricate or override.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tarfile
import time
from typing import Any, Callable
import zipfile

import psutil

from .contracts import CapabilitySpec, ExecutionOutcome, ExecutionState, RiskLevel, StepResult, StepState


class ReversibilityClass(str, Enum):
    READ_ONLY = "read_only"
    REVERSIBLE_MUTATION = "reversible_mutation"
    PARTIALLY_REVERSIBLE = "partially_reversible"
    IRREVERSIBLE_EXTERNAL = "irreversible_external"
    ASYNC_OPERATION = "async_operation"
    REQUIRES_HUMAN_CONFIRMATION = "requires_human_confirmation"

    @property
    def label_tr(self) -> str:
        return {
            ReversibilityClass.READ_ONLY: "Salt okunur",
            ReversibilityClass.REVERSIBLE_MUTATION: "Geri alınabilir değişiklik",
            ReversibilityClass.PARTIALLY_REVERSIBLE: "Kısmen geri alınabilir değişiklik",
            ReversibilityClass.IRREVERSIBLE_EXTERNAL: "Geri alınamaz / dışa görünür işlem",
            ReversibilityClass.ASYNC_OPERATION: "Asenkron / yerleşim gerektiren işlem",
            ReversibilityClass.REQUIRES_HUMAN_CONFIRMATION: "İnsan onayı gerektiren işlem",
        }[self]


class VerificationOutcomeStatus(str, Enum):
    INVOCATION_SUCCESS = "invocation_success"
    OBSERVED_ACTION_SUCCESS = "observed_action_success"
    VERIFIED_USER_OUTCOME = "verified_user_outcome"
    PARTIAL_COMPLETION = "partial_completion"
    UNVERIFIED_OUTCOME = "unverified_outcome"
    FAILED_OPERATION = "failed_operation"
    VERIFIED_ROLLBACK = "verified_rollback"
    FAILED_ROLLBACK = "failed_rollback"
    PENDING_USER_CONFIRMATION = "pending_user_confirmation"

    @property
    def label_tr(self) -> str:
        return {
            VerificationOutcomeStatus.INVOCATION_SUCCESS: "Çağrı iletildi (sonuç henüz doğrulanmadı)",
            VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS: "İşlem gözlemlendi",
            VerificationOutcomeStatus.VERIFIED_USER_OUTCOME: "Kullanıcı sonucu bağımsız doğrulandı",
            VerificationOutcomeStatus.PARTIAL_COMPLETION: "Kısmen tamamlandı",
            VerificationOutcomeStatus.UNVERIFIED_OUTCOME: "Sonuç bağımsız doğrulanamadı",
            VerificationOutcomeStatus.FAILED_OPERATION: "İşlem başarısız / doğrulama uyuşmadı",
            VerificationOutcomeStatus.VERIFIED_ROLLBACK: "Geri alma bağımsız doğrulandı",
            VerificationOutcomeStatus.FAILED_ROLLBACK: "Geri alma başarısız veya eksik",
            VerificationOutcomeStatus.PENDING_USER_CONFIRMATION: "Kullanıcı onayı bekleniyor",
        }[self]

    @property
    def is_verified_success(self) -> bool:
        return self in {
            VerificationOutcomeStatus.VERIFIED_USER_OUTCOME,
            VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS,
        }


@dataclass(frozen=True)
class VerificationContract:
    capability: str
    family: str
    reversibility: ReversibilityClass
    requires_pre_baseline: bool = False
    settling_timeout_s: float = 0.0
    poll_interval_s: float = 0.1
    supports_independent_verification: bool = True
    supports_rollback: bool = False
    expected_outcome_desc_tr: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "family": self.family,
            "reversibility": self.reversibility.value,
            "reversibility_tr": self.reversibility.label_tr,
            "requires_pre_baseline": self.requires_pre_baseline,
            "settling_timeout_s": self.settling_timeout_s,
            "supports_independent_verification": self.supports_independent_verification,
            "supports_rollback": self.supports_rollback,
            "expected_outcome_desc_tr": self.expected_outcome_desc_tr,
        }


@dataclass(frozen=True)
class PreActionBaseline:
    capability: str
    captured_at_mono: float
    snapshot: dict[str, Any] = field(default_factory=dict)
    backup_ref: dict[str, Any] = field(default_factory=dict)
    state_fingerprint: str = ""


@dataclass(frozen=True)
class ActionVerificationEvidence:
    capability: str
    family: str
    status: VerificationOutcomeStatus
    reversibility: ReversibilityClass
    invocation_ok: bool
    observed_ok: bool
    verified: bool
    expected_summary: str = ""
    actual_summary: str = ""
    discrepancies: tuple[str, ...] = ()
    unintended_side_effects: tuple[str, ...] = ()
    concurrent_change_detected: bool = False
    settling_attempts: int = 0
    settling_ms: int = 0
    rollback_attempted: bool = False
    rollback_verified: bool = False
    rollback_note: str = ""
    user_contradiction_flagged: bool = False
    evidence_mac: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "family": self.family,
            "status": self.status.value,
            "status_tr": self.status.label_tr,
            "reversibility": self.reversibility.value,
            "invocation_ok": self.invocation_ok,
            "observed_ok": self.observed_ok,
            "verified": self.verified,
            "expected_summary": self.expected_summary,
            "actual_summary": self.actual_summary,
            "discrepancies": list(self.discrepancies),
            "unintended_side_effects": list(self.unintended_side_effects),
            "concurrent_change_detected": self.concurrent_change_detected,
            "settling_attempts": self.settling_attempts,
            "settling_ms": self.settling_ms,
            "rollback_attempted": self.rollback_attempted,
            "rollback_verified": self.rollback_verified,
            "rollback_note": self.rollback_note,
            "user_contradiction_flagged": self.user_contradiction_flagged,
            "evidence_mac": self.evidence_mac,
            "mac_scope": "tamper_detection_only_not_factual_proof",
        }

    def honest_user_note_tr(self) -> str:
        if self.status is VerificationOutcomeStatus.VERIFIED_USER_OUTCOME:
            return f"Bağımsız doğrulandı: {self.actual_summary or self.expected_summary}"
        if self.status is VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS:
            return f"Gözlemlendi: {self.actual_summary or self.expected_summary}"
        if self.status is VerificationOutcomeStatus.UNVERIFIED_OUTCOME:
            return (
                f"İşlem komutu iletildi ancak sonuç bağımsız doğrulanamadı: "
                f"{'; '.join(self.discrepancies) or self.actual_summary or 'bu yetenek için bağımsız doğrulama yok.'}"
            )
        if self.status is VerificationOutcomeStatus.INVOCATION_SUCCESS:
            return (
                "Araç çağrısı hata vermeden döndü ancak hedef durumdaki gerçek kullanıcı sonucu henüz doğrulanmadı."
            )
        if self.status is VerificationOutcomeStatus.PARTIAL_COMPLETION:
            return f"Kısmen tamamlandı: {'; '.join(self.discrepancies) or self.actual_summary}"
        if self.status is VerificationOutcomeStatus.VERIFIED_ROLLBACK:
            return f"Geri alma bağımsız doğrulandı: {self.rollback_note or self.actual_summary}"
        if self.status is VerificationOutcomeStatus.FAILED_ROLLBACK:
            return f"Geri alma tamamlanamadı veya doğrulanamadı: {self.rollback_note or '; '.join(self.discrepancies)}"
        if self.status is VerificationOutcomeStatus.PENDING_USER_CONFIRMATION:
            return f"Kullanıcı onayı bekleniyor: {self.actual_summary}"
        return f"Doğrulama başarısız: {'; '.join(self.discrepancies) or self.actual_summary}"


# Process-local HMAC key for tamper-detection integrity ONLY: verifies that an
# ActionVerificationEvidence record was produced by ActionVerificationEngine and not
# altered by untrusted model text. A valid MAC is NEVER proof that an observation
# is factually correct — factual correctness requires fresh independent observation.
_EVIDENCE_HMAC_KEY = secrets.token_bytes(32)


def sign_evidence(ev: ActionVerificationEvidence) -> ActionVerificationEvidence:
    payload = json.dumps(
        {
            "capability": ev.capability,
            "status": ev.status.value,
            "invocation_ok": ev.invocation_ok,
            "observed_ok": ev.observed_ok,
            "verified": ev.verified,
            "expected": ev.expected_summary[:240],
            "actual": ev.actual_summary[:240],
            "discrepancies": list(ev.discrepancies),
            "rollback_verified": ev.rollback_verified,
        },
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
    mac = hmac.new(_EVIDENCE_HMAC_KEY, payload, hashlib.sha256).hexdigest()[:24]
    return ActionVerificationEvidence(
        capability=ev.capability,
        family=ev.family,
        status=ev.status,
        reversibility=ev.reversibility,
        invocation_ok=ev.invocation_ok,
        observed_ok=ev.observed_ok,
        verified=ev.verified,
        expected_summary=ev.expected_summary,
        actual_summary=ev.actual_summary,
        discrepancies=ev.discrepancies,
        unintended_side_effects=ev.unintended_side_effects,
        concurrent_change_detected=ev.concurrent_change_detected,
        settling_attempts=ev.settling_attempts,
        settling_ms=ev.settling_ms,
        rollback_attempted=ev.rollback_attempted,
        rollback_verified=ev.rollback_verified,
        rollback_note=ev.rollback_note,
        user_contradiction_flagged=ev.user_contradiction_flagged,
        evidence_mac=mac,
    )


def verify_evidence_mac(ev: ActionVerificationEvidence) -> bool:
    if not ev.evidence_mac:
        return False
    expected = sign_evidence(ev).evidence_mac
    return hmac.compare_digest(ev.evidence_mac, expected)


def _file_fingerprint(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False, "path": str(path)}
    try:
        st = path.lstat()
        is_link = path.is_symlink()
        digest = ""
        if path.is_file() and not is_link and st.st_size <= 2_000_000:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()[:24]
        return {
            "exists": True,
            "path": str(path),
            "is_file": path.is_file(),
            "is_dir": path.is_dir(),
            "is_symlink": is_link,
            "size": int(st.st_size),
            "mtime_ns": int(st.st_mtime_ns),
            "sha256": digest,
        }
    except OSError as exc:
        return {"exists": False, "path": str(path), "error": str(exc)}


def _state_hash(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8", errors="ignore")
    ).hexdigest()[:20]


def classify_capability_contract(spec: CapabilitySpec) -> VerificationContract:
    """Deterministically classify every registered capability into its verification & reversibility contract."""
    name = spec.name
    cat = spec.category

    if spec.read_only or spec.risk == RiskLevel.READ_ONLY:
        family = (
            "kde_personalize" if name.startswith("kde.")
            else "browser" if name.startswith("browser.")
            else "desktop_app" if name.startswith(("desktop.", "interaction."))
            else "file_ops" if name.startswith(("files.", "archive."))
            else "system_service" if "service" in name
            else "readonly_system"
        )
        return VerificationContract(
            capability=name,
            family=family,
            reversibility=ReversibilityClass.READ_ONLY,
            requires_pre_baseline=False,
            supports_independent_verification=True,
            supports_rollback=False,
            expected_outcome_desc_tr="Salt okunur gözlem; sistem durumu değiştirilmez.",
        )

    if name.startswith("kde."):
        return VerificationContract(
            capability=name,
            family="kde_personalize",
            reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
            requires_pre_baseline=True,
            settling_timeout_s=1.5,
            poll_interval_s=0.15,
            supports_independent_verification=True,
            supports_rollback=True,
            expected_outcome_desc_tr="Canlı Plasma durumu, kalıcı ayarlar, kimlik ve veri tipi (QStringList) eşleşmeli.",
        )

    if name in ("packages.prepare_install", "packages.install", "packages.remove", "app.install") or cat == "packages":
        return VerificationContract(
            capability=name,
            family="package_mgmt",
            reversibility=ReversibilityClass.REQUIRES_HUMAN_CONFIRMATION,
            requires_pre_baseline=True,
            settling_timeout_s=2.0,
            poll_interval_s=0.25,
            supports_independent_verification=True,
            supports_rollback=False,
            expected_outcome_desc_tr="Paket işlemi sonrası ikili/uygulama kurulu ve kullanılabilir olmalı.",
        )

    if name.startswith("system.service") or "service" in name:
        return VerificationContract(
            capability=name,
            family="system_service",
            reversibility=ReversibilityClass.PARTIALLY_REVERSIBLE,
            requires_pre_baseline=True,
            settling_timeout_s=2.5,
            poll_interval_s=0.2,
            supports_independent_verification=True,
            supports_rollback=True,
            expected_outcome_desc_tr="Servis hedef duruma (active/inactive/enabled) yerleşmeli.",
        )

    if name in ("files.write_text", "files.patch_text", "files.mkdir", "files.copy", "files.move", "files.rename", "files.trash", "files.trash_batch", "web.download_file"):
        rev = ReversibilityClass.REVERSIBLE_MUTATION if name not in ("files.trash", "files.trash_batch") else ReversibilityClass.PARTIALLY_REVERSIBLE
        return VerificationContract(
            capability=name,
            family="file_ops",
            reversibility=rev,
            requires_pre_baseline=True,
            settling_timeout_s=0.5,
            poll_interval_s=0.05,
            supports_independent_verification=True,
            supports_rollback=(name in ("files.write_text", "files.patch_text", "files.mkdir", "files.rename", "files.move")),
            expected_outcome_desc_tr="Hedef dosya/dizin diskte beklenen içerik ve bütünlükle doğrulanmalı.",
        )

    if name.startswith(("office.", "archive.")):
        return VerificationContract(
            capability=name,
            family="document_gen",
            reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
            requires_pre_baseline=True,
            settling_timeout_s=1.0,
            poll_interval_s=0.1,
            supports_independent_verification=True,
            supports_rollback=True,
            expected_outcome_desc_tr="Üretilen belge/arşiv biçim başlığı ve içerik bütünlüğü doğrulanmalı.",
        )

    if name in ("desktop.launch_app", "desktop.close_app", "desktop.close_window", "desktop.activate_window", "desktop.move_window", "desktop.resize_window", "desktop.set_window_state", "desktop.restart_app"):
        return VerificationContract(
            capability=name,
            family="desktop_app",
            reversibility=ReversibilityClass.ASYNC_OPERATION if name in ("desktop.launch_app", "desktop.close_app") else ReversibilityClass.REVERSIBLE_MUTATION,
            requires_pre_baseline=True,
            settling_timeout_s=2.0,
            poll_interval_s=0.15,
            supports_independent_verification=True,
            supports_rollback=(name in ("desktop.move_window", "desktop.resize_window", "desktop.launch_app")),
            expected_outcome_desc_tr="Hedef pencere/süreç canlı masaüstünde beklenen duruma ulaşmalı.",
        )

    if name in ("desktop.click", "desktop.type_text", "desktop.press_key", "desktop.scroll", "desktop.drag", "desktop.perform_action", "desktop.set_value") or name.startswith("interaction."):
        return VerificationContract(
            capability=name,
            family="physical_input",
            reversibility=ReversibilityClass.IRREVERSIBLE_EXTERNAL,
            requires_pre_baseline=True,
            settling_timeout_s=0.6,
            poll_interval_s=0.1,
            supports_independent_verification=True,
            supports_rollback=False,
            expected_outcome_desc_tr="Girdi iletimi tek başına yetmez; odak/içerik/UI değişimi gözlemlenmeli.",
        )

    if name.startswith("browser."):
        is_external = name in ("browser.click_element", "browser.fill_input", "browser.upload_file", "browser.submit_form")
        return VerificationContract(
            capability=name,
            family="browser",
            reversibility=ReversibilityClass.IRREVERSIBLE_EXTERNAL if is_external else ReversibilityClass.ASYNC_OPERATION,
            requires_pre_baseline=False,
            settling_timeout_s=1.5,
            poll_interval_s=0.15,
            supports_independent_verification=True,
            supports_rollback=False,
            expected_outcome_desc_tr="Tarayıcı URL/başlık/DOM durumu hedefle eşleşmeli.",
        )

    if name.startswith("media."):
        return VerificationContract(
            capability=name,
            family="media",
            reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
            requires_pre_baseline=False,
            settling_timeout_s=0.6,
            poll_interval_s=0.1,
            supports_independent_verification=True,
            supports_rollback=False,
            expected_outcome_desc_tr="MPRIS oynatıcı durumu değişmeli.",
        )

    # Generic fallback (e.g. MCP external or custom tools) — never pretend verification exists if unsupported
    rev = (
        ReversibilityClass.REQUIRES_HUMAN_CONFIRMATION
        if spec.requires_approval_in_root or spec.risk >= RiskLevel.CRITICAL
        else ReversibilityClass.PARTIALLY_REVERSIBLE if spec.reversible
        else ReversibilityClass.IRREVERSIBLE_EXTERNAL
    )
    return VerificationContract(
        capability=name,
        family=cat or "other",
        reversibility=rev,
        requires_pre_baseline=False,
        supports_independent_verification=False,
        supports_rollback=False,
        expected_outcome_desc_tr="Bağımsız doğrulama adaptörü tanımlı değil; sonuç doğrulanmamış olarak bildirilir.",
    )


def wait_for_settling(
    probe_fn: Callable[[], tuple[bool, Any]],
    *,
    timeout_s: float = 1.5,
    poll_interval_s: float = 0.1,
    cancel_event=None,
    clock: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[bool, Any, int, int]:
    """Bounded readiness polling instead of arbitrary fixed sleeps.

    Returns `(ready, last_observation, attempts, elapsed_ms)`.
    """
    t0 = clock()
    deadline = t0 + max(0.0, float(timeout_s))
    step_s = max(0.01, float(poll_interval_s))
    attempts = 0
    last_obs: Any = None
    while True:
        if cancel_event is not None and cancel_event.is_set():
            break
        attempts += 1
        try:
            ready, last_obs = probe_fn()
        except Exception as exc:
            ready, last_obs = False, {"probe_error": str(exc)}
        if ready:
            return True, last_obs, attempts, max(0, int(round((clock() - t0) * 1000)))
        now = clock()
        if now >= deadline:
            break
        sleep_fn(min(step_s, max(0.0, deadline - now)))
    return False, last_obs, attempts, max(0, int(round((clock() - t0) * 1000)))


def verify_kde_state_consistency(
    *,
    expected: dict[str, Any],
    persisted_state: dict[str, Any],
    live_state: dict[str, Any],
    visual_check: dict[str, Any] | None = None,
) -> tuple[VerificationOutcomeStatus, list[str], str]:
    """KDE-specific independent verification distinguishing persisted config from live Plasma state.

    Explicitly verifies:
    - Panel/widget identity (`panel_id`, `widget_id`, `plugin`)
    - Runtime data types (`launchers` MUST be a real `list`/QStringList, NEVER a flat comma-joined `str`!)
    - Launcher ordering & membership
    - Panel geometry (`location`, `height`, `alignment`, `hiding`, `floating`)
    - Live vs persisted consistency
    - Optional visual verification evidence
    """
    discrepancies: list[str] = []

    # 1) Runtime data type guard (prevents QString vs QStringList silent visual breakage)
    for label, state in (("canlı Plasma", live_state), ("kalıcı yapılandırma", persisted_state)):
        if "launchers" in state:
            val = state["launchers"]
            if isinstance(val, str):
                discrepancies.append(
                    f"Veri tipi uyuşmazlığı ({label}): `launchers` dizi (QStringList) yerine tek metin (QString) olarak okundu."
                )
            elif not isinstance(val, (list, tuple)):
                discrepancies.append(
                    f"Veri tipi uyuşmazlığı ({label}): `launchers` beklenmeyen türde ({type(val).__name__})."
                )

    # 2) Panel & widget identity guard
    for id_key in ("panel_id", "widget_id", "plugin"):
        if id_key in expected and expected[id_key] not in (None, ""):
            exp_id = expected[id_key]
            live_id = live_state.get(id_key)
            if live_id != exp_id:
                discrepancies.append(
                    f"Kimlik uyuşmazlığı (`{id_key}`): beklenen={exp_id!r}, canlı={live_id!r}."
                )

    # 3) Launcher exact order & membership
    if "launchers" in expected and isinstance(expected["launchers"], (list, tuple)):
        exp_launchers = list(expected["launchers"])
        live_launchers = live_state.get("launchers")
        pers_launchers = persisted_state.get("launchers")
        if isinstance(live_launchers, (list, tuple)) and list(live_launchers) != exp_launchers:
            discrepancies.append(
                f"Canlı görev çubuğu başlatıcı sırası uyuşmuyor (beklenen {len(exp_launchers)}, canlı {len(live_launchers)})."
            )
        if isinstance(pers_launchers, (list, tuple)) and isinstance(live_launchers, (list, tuple)):
            if list(pers_launchers) != list(live_launchers):
                discrepancies.append(
                    "Kalıcı Plasma yapılandırması ile canlı görev çubuğu durumu birbiriyle uyuşmuyor."
                )

    # 4) Panel geometry / layout attributes
    for geo_key in ("location", "height", "alignment", "hiding", "floating", "width", "length_mode"):
        if geo_key in expected and expected[geo_key] is not None:
            exp_v = expected[geo_key]
            live_v = live_state.get(geo_key)
            pers_v = persisted_state.get(geo_key)
            if live_v != exp_v:
                discrepancies.append(
                    f"Canlı panel geometrisi uyuşmuyor (`{geo_key}`: beklenen={exp_v!r}, canlı={live_v!r})."
                )
            elif pers_v is not None and pers_v != live_v:
                discrepancies.append(
                    f"Kalıcı ve canlı panel geometrisi farklı (`{geo_key}`: kalıcı={pers_v!r}, canlı={live_v!r})."
                )

    # 5) Visual evidence check when available
    if isinstance(visual_check, dict):
        if visual_check.get("matched") is False:
            discrepancies.append(
                f"Görsel masaüstü doğrulaması uyuşmadı: {visual_check.get('reason') or 'ekran görünümü beklenenle örtüşmüyor.'}"
            )

    if discrepancies:
        # Distinguish persisted-only vs total failure
        persisted_matched = all(
            persisted_state.get(k) == v for k, v in expected.items() if k in persisted_state
        ) if expected and persisted_state else False
        status = (
            VerificationOutcomeStatus.FAILED_OPERATION
            if not persisted_matched or any("Veri tipi" in d or "Kimlik" in d or "Görsel" in d or "uyuşmuyor" in d for d in discrepancies)
            else VerificationOutcomeStatus.PARTIAL_COMPLETION
        )
        return status, discrepancies, "; ".join(discrepancies)

    if not live_state:
        return (
            VerificationOutcomeStatus.UNVERIFIED_OUTCOME,
            ["Canlı Plasma durumu okunamadı; yalnızca kalıcı dosyaya güvenilmedi."],
            "Canlı Plasma durumu doğrulanamadı.",
        )

    return (
        VerificationOutcomeStatus.VERIFIED_USER_OUTCOME,
        [],
        "Canlı Plasma durumu, kalıcı ayarlar, kimlik ve veri tipleri bağımsız doğrulandı.",
    )


class ActionVerificationEngine:
    """Shared verification & rollback engine integrated with CapabilityRegistry, AgentExecutor, and TaskContextStore."""

    def __init__(
        self,
        *,
        backup_root: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.backup_root = Path(backup_root) if backup_root else None
        self.clock = clock
        self.sleep_fn = sleep_fn
        self._active_conversation_id: str = ""
        self._conv_state: dict[str, dict[str, Any]] = {}
        self._last_evidence: ActionVerificationEvidence | None = None
        self._last_baseline: PreActionBaseline | None = None
        self._file_backups: dict[str, dict[str, Any]] = {}
        self._last_rollback_spec: dict[str, Any] | None = None

    def set_active_conversation(self, conversation_id: str) -> None:
        """Strictly isolate verification evidence, baselines, and rollback backups per conversation."""
        cid = str(conversation_id or "").strip()
        if cid == self._active_conversation_id:
            return
        # Persist outgoing conversation state
        self._conv_state[self._active_conversation_id] = {
            "last_evidence": self._last_evidence,
            "last_baseline": self._last_baseline,
            "file_backups": dict(self._file_backups),
            "last_rollback_spec": dict(self._last_rollback_spec) if self._last_rollback_spec else None,
        }
        # Bound cached conversation buckets
        if len(self._conv_state) > 32:
            oldest = next(iter(self._conv_state))
            if oldest != cid:
                self._conv_state.pop(oldest, None)
        self._active_conversation_id = cid
        bucket = self._conv_state.get(cid)
        if bucket is not None:
            self._last_evidence = bucket.get("last_evidence")
            self._last_baseline = bucket.get("last_baseline")
            self._file_backups = dict(bucket.get("file_backups") or {})
            rb = bucket.get("last_rollback_spec")
            self._last_rollback_spec = dict(rb) if isinstance(rb, dict) else None
        else:
            self._last_evidence = None
            self._last_baseline = None
            self._file_backups = {}
            self._last_rollback_spec = None

    @property
    def last_evidence(self) -> ActionVerificationEvidence | None:
        return self._last_evidence

    @property
    def last_baseline(self) -> PreActionBaseline | None:
        return self._last_baseline

    def contract_for(self, spec: CapabilitySpec) -> VerificationContract:
        return classify_capability_contract(spec)

    def record_step_failure(self, spec: CapabilitySpec, error_msg: str) -> ActionVerificationEvidence:
        """Record a signed FAILED_OPERATION evidence whenever a step fails or times out before post-check."""
        contract = self.contract_for(spec)
        msg = str(error_msg or "Adım başarısız oldu.")[:240]
        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=spec.name,
                family=contract.family,
                status=VerificationOutcomeStatus.FAILED_OPERATION,
                reversibility=contract.reversibility,
                invocation_ok=False,
                observed_ok=False,
                verified=False,
                expected_summary=contract.expected_outcome_desc_tr,
                actual_summary=msg,
                discrepancies=(msg,),
            )
        )
        self._last_evidence = ev
        return ev

    def audit_registry(self, registry) -> list[dict[str, Any]]:
        """Return classification matrix for every registered capability in CapabilityRegistry."""
        return [self.contract_for(spec).to_dict() for spec in registry.list_capabilities()]

    def capture_pre_baseline(
        self,
        spec: CapabilitySpec,
        params: dict[str, Any],
        context: dict[str, Any],
        *,
        custom_probe: Callable[[], dict[str, Any]] | None = None,
    ) -> PreActionBaseline:
        contract = self.contract_for(spec)
        snap: dict[str, Any] = {}
        backup_ref: dict[str, Any] = {}

        if custom_probe is not None:
            try:
                snap["live"] = custom_probe()
            except Exception as exc:
                snap["probe_error"] = str(exc)

        if contract.family in ("file_ops", "document_gen"):
            raw_path = (
                params.get("path")
                or params.get("target")
                or params.get("destination")
                or params.get("output_path")
                or params.get("filename")
                or ""
            )
            ws_root = str(context.get("workspace_root") or "")
            if raw_path:
                p = Path(str(raw_path))
                if not p.is_absolute() and ws_root:
                    p = Path(ws_root) / p
                fp = _file_fingerprint(p)
                snap["target_file"] = fp
                # Preserve lightweight in-memory / temp backup for reversible text edits
                if fp.get("exists") and fp.get("is_file") and not fp.get("is_symlink") and fp.get("size", 0) <= 512_000:
                    try:
                        raw_bytes = p.read_bytes()
                        backup_ref = {
                            "kind": "file_bytes",
                            "path": str(p),
                            "existed": True,
                            "sha256": fp.get("sha256", ""),
                            "content_bytes": raw_bytes,
                        }
                    except OSError:
                        pass
                elif not fp.get("exists"):
                    backup_ref = {"kind": "file_created", "path": str(p), "existed": False}

        elif contract.family == "desktop_app":
            snap["process_count"] = len(psutil.pids())

        base = PreActionBaseline(
            capability=spec.name,
            captured_at_mono=self.clock(),
            snapshot=snap,
            backup_ref=backup_ref,
            state_fingerprint=_state_hash(snap),
        )
        self._last_baseline = base
        if backup_ref.get("path"):
            self._file_backups[str(backup_ref["path"])] = backup_ref
        return base

    def verify_post_action(
        self,
        spec: CapabilitySpec,
        params: dict[str, Any],
        raw: dict[str, Any],
        baseline: PreActionBaseline | None,
        context: dict[str, Any],
        *,
        live_probe: Callable[[], dict[str, Any]] | None = None,
        cancel_event=None,
    ) -> ActionVerificationEvidence:
        """Independently verify post-action state, never trusting `raw['ok']` blindly."""
        contract = self.contract_for(spec)
        invocation_ok = raw.get("ok") is not False

        if not invocation_ok:
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=spec.name,
                    family=contract.family,
                    status=VerificationOutcomeStatus.FAILED_OPERATION,
                    reversibility=contract.reversibility,
                    invocation_ok=False,
                    observed_ok=False,
                    verified=False,
                    expected_summary=contract.expected_outcome_desc_tr,
                    actual_summary=str(raw.get("error") or raw.get("summary") or "Çağrı başarısız oldu."),
                    discrepancies=(str(raw.get("error") or raw.get("summary") or "İşlem başarısız."),),
                )
            )
            self._last_evidence = ev
            return ev

        if raw.get("requires_approval") or raw.get("pending_confirmation"):
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=spec.name,
                    family=contract.family,
                    status=VerificationOutcomeStatus.PENDING_USER_CONFIRMATION,
                    reversibility=contract.reversibility,
                    invocation_ok=True,
                    observed_ok=False,
                    verified=False,
                    expected_summary=contract.expected_outcome_desc_tr,
                    actual_summary=str(raw.get("summary") or "Kullanıcı onayı bekleniyor."),
                )
            )
            self._last_evidence = ev
            return ev

        # Read-only capabilities: invocation success with non-empty structured payload is observed success
        if contract.reversibility is ReversibilityClass.READ_ONLY:
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=spec.name,
                    family=contract.family,
                    status=VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS,
                    reversibility=contract.reversibility,
                    invocation_ok=True,
                    observed_ok=True,
                    verified=True,
                    expected_summary=contract.expected_outcome_desc_tr,
                    actual_summary=str(raw.get("summary") or "Salt okunur gözlem tamamlandı.")[:240],
                )
            )
            self._last_evidence = ev
            return ev

        # Unsupported independent verification -> NEVER claim verified user outcome!
        if not contract.supports_independent_verification:
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=spec.name,
                    family=contract.family,
                    status=VerificationOutcomeStatus.UNVERIFIED_OUTCOME,
                    reversibility=contract.reversibility,
                    invocation_ok=True,
                    observed_ok=False,
                    verified=False,
                    expected_summary=contract.expected_outcome_desc_tr,
                    actual_summary="Araç çağrısı tamamlandı ancak bu yetenek için bağımsız doğrulama desteklenmiyor.",
                    discrepancies=("Bağımsız doğrulama adaptörü bu yetenek için desteklenmiyor.",),
                )
            )
            self._last_evidence = ev
            return ev

        # ---- Family 1: KDE Personalization ----
        if contract.family == "kde_personalize":
            expected = dict(raw.get("expected_state") or {})
            persisted = dict(raw.get("persisted_state") or {})
            visual = raw.get("visual_check") if isinstance(raw.get("visual_check"), dict) else None
            settling_attempts = 0
            settling_ms = 0
            if live_probe is not None:
                def _kde_ready():
                    obs = live_probe() or {}
                    st, _, _ = verify_kde_state_consistency(
                        expected=expected,
                        persisted_state=persisted or obs.get("persisted_state", {}),
                        live_state=obs.get("live_state", obs),
                        visual_check=visual or obs.get("visual_check"),
                    )
                    return st is VerificationOutcomeStatus.VERIFIED_USER_OUTCOME, obs

                _, last_obs, settling_attempts, settling_ms = wait_for_settling(
                    _kde_ready,
                    timeout_s=contract.settling_timeout_s,
                    poll_interval_s=contract.poll_interval_s,
                    cancel_event=cancel_event,
                    clock=self.clock,
                    sleep_fn=self.sleep_fn,
                )
                live_state = (last_obs or {}).get("live_state", last_obs or {}) if isinstance(last_obs, dict) else {}
                if not persisted and isinstance(last_obs, dict) and isinstance(last_obs.get("persisted_state"), dict):
                    persisted = last_obs["persisted_state"]
            else:
                live_state = dict(raw.get("live_state") or {})
                if not live_state and raw.get("verified") is True:
                    # Legacy kde handler already ran its own live Plasma D-Bus readback
                    ev = sign_evidence(
                        ActionVerificationEvidence(
                            capability=spec.name,
                            family=contract.family,
                            status=VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS,
                            reversibility=contract.reversibility,
                            invocation_ok=True,
                            observed_ok=True,
                            verified=True,
                            expected_summary=contract.expected_outcome_desc_tr,
                            actual_summary=str(raw.get("verification_note") or raw.get("summary") or "KDE canlı okuması doğrulandı.")[:240],
                        )
                    )
                    self._last_evidence = ev
                    return ev

            status, discs, note = verify_kde_state_consistency(
                expected=expected,
                persisted_state=persisted,
                live_state=live_state,
                visual_check=visual,
            )
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=spec.name,
                    family=contract.family,
                    status=status,
                    reversibility=contract.reversibility,
                    invocation_ok=True,
                    observed_ok=(status is VerificationOutcomeStatus.VERIFIED_USER_OUTCOME),
                    verified=(status is VerificationOutcomeStatus.VERIFIED_USER_OUTCOME),
                    expected_summary=contract.expected_outcome_desc_tr,
                    actual_summary=note[:240],
                    discrepancies=tuple(discs),
                    settling_attempts=settling_attempts,
                    settling_ms=settling_ms,
                )
            )
            self._last_evidence = ev
            return ev

        # ---- Family 2: File Operations ----
        if contract.family == "file_ops":
            return self._verify_file_op(spec, contract, params, raw, baseline)

        # ---- Family 3: Document & Archive Generation ----
        if contract.family == "document_gen":
            return self._verify_document_op(spec, contract, raw)

        # ---- Family 4: Desktop & App Management ----
        if contract.family == "desktop_app":
            return self._verify_desktop_app(spec, contract, params, raw, live_probe=live_probe, cancel_event=cancel_event)

        # ---- Family 5: Physical Mouse/Keyboard Interaction ----
        if contract.family == "physical_input":
            return self._verify_physical_input(spec, contract, raw, baseline, live_probe=live_probe)

        # ---- Family 6: System Services ----
        if contract.family == "system_service":
            return self._verify_service_op(spec, contract, params, raw, live_probe=live_probe, cancel_event=cancel_event)

        # ---- Family 7: Package Management ----
        if contract.family == "package_mgmt":
            return self._verify_package_op(spec, contract, params, raw, live_probe=live_probe)

        # ---- Family 8: Browser Interaction ----
        if contract.family == "browser":
            return self._verify_browser_op(spec, contract, params, raw)

        # ---- Family 9: Media ----
        if contract.family == "media":
            verified = bool(raw.get("verified", False))
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=spec.name,
                    family=contract.family,
                    status=VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS if verified else VerificationOutcomeStatus.INVOCATION_SUCCESS,
                    reversibility=contract.reversibility,
                    invocation_ok=True,
                    observed_ok=verified,
                    verified=verified,
                    expected_summary=contract.expected_outcome_desc_tr,
                    actual_summary=str(raw.get("summary") or "")[:240],
                )
            )
            self._last_evidence = ev
            return ev

        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=spec.name,
                family=contract.family,
                status=VerificationOutcomeStatus.UNVERIFIED_OUTCOME,
                reversibility=contract.reversibility,
                invocation_ok=True,
                observed_ok=False,
                verified=False,
                expected_summary=contract.expected_outcome_desc_tr,
                actual_summary="Bağımsız doğrulama sonucu üretilemedi.",
                discrepancies=("Bağımsız doğrulama eksik.",),
            )
        )
        self._last_evidence = ev
        return ev

    def _verify_file_op(
        self,
        spec: CapabilitySpec,
        contract: VerificationContract,
        params: dict[str, Any],
        raw: dict[str, Any],
        baseline: PreActionBaseline | None,
    ) -> ActionVerificationEvidence:
        cap = spec.name
        discs: list[str] = []
        actual = ""
        verified = False

        if cap == "files.mkdir":
            raw_p = raw.get("absolute_path") or raw.get("created_path") or ""
            p = Path(str(raw_p)) if raw_p else None
            verified = bool(p and p.is_dir() and not p.is_symlink())
            actual = f"dir_exists={verified} path={raw_p}"
            if not verified:
                discs.append(f"Beklenen klasör diskte doğrulanamadı: {raw_p}")
        elif cap == "files.trash":
            orig = raw.get("trashed_path") or ""
            verified = bool(orig) and not Path(str(orig)).exists()
            actual = f"removed_from_origin={verified} path={orig}"
            if not verified:
                discs.append(f"Öge eski konumundan kaldırılmamış: {orig}")
        elif cap == "files.trash_batch":
            trashed_list = [str(p) for p in (raw.get("trashed_paths") or []) if str(p)]
            still_there = [p for p in trashed_list if Path(p).exists()]
            failed_list = list(raw.get("failed") or [])
            verified = bool(trashed_list) and not still_there and not failed_list
            actual = f"trashed_count={len(trashed_list)} still_present={len(still_there)} failed={len(failed_list)}"
            if still_there:
                discs.append(f"Bazı ögeler eski konumundan kaldırılmamış: {', '.join(still_there[:5])}")
            elif not trashed_list:
                discs.append("Hiçbir öge çöp kutusuna taşınmadı.")
        else:
            raw_p = (
                raw.get("absolute_path")
                or raw.get("created_path")
                or raw.get("target_path")
                or raw.get("new_path")
                or raw.get("destination")
                or ""
            )
            p = Path(str(raw_p)) if raw_p else None
            exists_ok = bool(p and p.exists() and not p.is_symlink())
            content_ok = True
            if exists_ok and p is not None and p.is_file():
                if cap == "files.write_text" and isinstance(params.get("content"), str):
                    try:
                        disk_text = p.read_text(encoding="utf-8", errors="replace")
                        if disk_text != params["content"]:
                            content_ok = False
                            discs.append("Diskteki dosya içeriği yazılan içerikle birebir eşleşmiyor.")
                    except OSError as exc:
                        content_ok = False
                        discs.append(f"Dosya geri okunamadı: {exc}")
                elif cap == "web.download_file":
                    import hashlib
                    try:
                        with p.open("rb") as stream:
                            content_ok = hashlib.file_digest(stream, "sha256").hexdigest() == raw.get("content_sha256")
                    except OSError:
                        content_ok = False
                elif cap == "files.patch_text" and isinstance(params.get("new_text"), str):
                    try:
                        disk_text = p.read_text(encoding="utf-8", errors="replace")
                        if params["new_text"] and params["new_text"] not in disk_text:
                            content_ok = False
                            discs.append("Yama sonrası beklenen yeni metin dosyada bulunamadı.")
                    except OSError as exc:
                        content_ok = False
                        discs.append(f"Yamalı dosya geri okunamadı: {exc}")
                # Record post-mutation fingerprint for concurrent-edit detection before any later rollback
                after_fp = _file_fingerprint(p)
                if str(p) in self._file_backups:
                    self._file_backups[str(p)]["after_sha256"] = after_fp.get("sha256", "")
                    self._file_backups[str(p)]["after_mtime_ns"] = after_fp.get("mtime_ns", 0)
            elif not exists_ok:
                discs.append(f"Hedef dosya diskte doğrulanamadı: {raw_p}")
            verified = exists_ok and content_ok
            actual = f"exists={exists_ok} content_ok={content_ok} path={raw_p}"

        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=cap,
                family=contract.family,
                status=VerificationOutcomeStatus.VERIFIED_USER_OUTCOME if verified else VerificationOutcomeStatus.FAILED_OPERATION,
                reversibility=contract.reversibility,
                invocation_ok=True,
                observed_ok=verified,
                verified=verified,
                expected_summary=contract.expected_outcome_desc_tr,
                actual_summary=actual,
                discrepancies=tuple(discs),
            )
        )
        self._last_evidence = ev
        return ev

    def _verify_document_op(
        self,
        spec: CapabilitySpec,
        contract: VerificationContract,
        raw: dict[str, Any],
    ) -> ActionVerificationEvidence:
        cap = spec.name
        discs: list[str] = []
        ok = False
        actual = ""

        if cap == "archive.create":
            ap = Path(str(raw.get("archive_path") or ""))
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
                except Exception as exc:
                    discs.append(f"Arşiv bütünlük denetimi başarısız: {exc}")
            if not ok and not discs:
                discs.append(f"Arşiv bağımsız doğrulanamadı: {ap}")
            actual = f"archive_valid={ok} members={count} path={ap}"
        elif cap == "archive.extract":
            files = raw.get("extracted_files") or []
            ok = bool(files) and all(Path(str(f)).is_file() for f in files)
            if not ok:
                discs.append("Çıkarılan dosyalar diskte doğrulanamadı.")
            actual = f"extracted_verified={ok} count={len(files)}"
        elif cap in ("office.export_pdf", "office.create_document"):
            pdf_raw = raw.get("pdf_path") or ""
            doc_raw = raw.get("absolute_path") or raw.get("created_path") or ""
            doc_ok = bool(doc_raw and Path(str(doc_raw)).is_file() and Path(str(doc_raw)).stat().st_size > 0) if doc_raw else True
            pdf_ok = True
            if pdf_raw:
                pp = Path(str(pdf_raw))
                pdf_ok = pp.is_file() and pp.read_bytes()[:5] == b"%PDF-"
                if pdf_ok and Path("/usr/bin/pdftotext").is_file():
                    proc = subprocess.run(["/usr/bin/pdftotext", str(pp), "-"], capture_output=True, text=True, timeout=5, check=False)
                    pdf_ok = proc.returncode == 0 and bool((proc.stdout or "").strip())
            ok = doc_ok and pdf_ok
            if not ok:
                discs.append("Belge veya PDF biçim/içerik doğrulaması başarısız.")
            actual = f"doc_ok={doc_ok} pdf_ok={pdf_ok}"
        elif cap == "office.create_spreadsheet":
            sp = Path(str(raw.get("absolute_path") or raw.get("created_path") or ""))
            ok = sp.is_file() and sp.stat().st_size > 0
            if ok and sp.suffix.lower() == ".ods":
                try:
                    with zipfile.ZipFile(sp, "r") as zf:
                        ok = "content.xml" in zf.namelist()
                except Exception:
                    ok = False
            if not ok:
                discs.append(f"Tablo dosyası biçim doğrulamasından geçemedi: {sp}")
            actual = f"spreadsheet_ok={ok} path={sp}"
        elif cap == "office.create_presentation":
            from .presentation import MIME as _ODP_MIME
            sp = Path(str(raw.get("absolute_path") or raw.get("created_path") or ""))
            ok = sp.is_file() and sp.stat().st_size > 0
            pages = 0
            if ok:
                try:
                    with zipfile.ZipFile(sp, "r") as zf:
                        ok = zf.read("mimetype").decode() == _ODP_MIME
                        pages = zf.read("content.xml").count(b"<draw:page ")
                except Exception:
                    ok = False
            ok = ok and pages == int(raw.get("slides") or 0) > 0
            if not ok:
                discs.append(f"Sunum dosyası biçim veya slayt sayısı doğrulamasından geçemedi: {sp}")
            actual = f"presentation_ok={ok} slides={pages} path={sp}"

        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=cap,
                family=contract.family,
                status=VerificationOutcomeStatus.VERIFIED_USER_OUTCOME if ok else VerificationOutcomeStatus.FAILED_OPERATION,
                reversibility=contract.reversibility,
                invocation_ok=True,
                observed_ok=ok,
                verified=ok,
                expected_summary=contract.expected_outcome_desc_tr,
                actual_summary=actual,
                discrepancies=tuple(discs),
            )
        )
        self._last_evidence = ev
        return ev

    def _verify_desktop_app(
        self,
        spec: CapabilitySpec,
        contract: VerificationContract,
        params: dict[str, Any],
        raw: dict[str, Any],
        *,
        live_probe: Callable[[], dict[str, Any]] | None = None,
        cancel_event=None,
    ) -> ActionVerificationEvidence:
        cap = spec.name
        discs: list[str] = []
        attempts = 0
        settling_ms = 0
        ok = False
        actual = ""

        if cap == "desktop.launch_app":
            pid = int(raw.get("pid") or 0)
            if live_probe is not None:
                ok, obs, attempts, settling_ms = wait_for_settling(
                    lambda: (bool((live_probe() or {}).get("alive")), live_probe()),
                    timeout_s=contract.settling_timeout_s,
                    poll_interval_s=contract.poll_interval_s,
                    cancel_event=cancel_event,
                    clock=self.clock,
                    sleep_fn=self.sleep_fn,
                )
                actual = f"live_probe_alive={ok} obs={obs}"
            else:
                ok = pid > 0 and psutil.pid_exists(pid)
                actual = f"pid_alive={ok} pid={pid}"
            if not ok:
                discs.append(f"Başlatılan uygulama süreci ({pid}) canlı sistemde doğrulanamadı.")
        elif cap in ("desktop.close_app", "desktop.close_window"):
            if live_probe is not None:
                ok, obs, attempts, settling_ms = wait_for_settling(
                    lambda: (not bool((live_probe() or {}).get("alive", True)), live_probe()),
                    timeout_s=contract.settling_timeout_s,
                    poll_interval_s=contract.poll_interval_s,
                    cancel_event=cancel_event,
                    clock=self.clock,
                    sleep_fn=self.sleep_fn,
                )
                actual = f"closed_verified={ok} obs={obs}"
            else:
                ok = bool(raw.get("verified"))
                actual = f"closed_verified={ok}"
            if not ok:
                discs.append("Uygulamanın veya pencerenin gerçekten kapandığı doğrulanamadı.")
        else:
            # activate_window / move_window / resize_window
            if live_probe is not None:
                obs = live_probe() or {}
                ok = bool(obs.get("matched"))
                actual = f"window_state_matched={ok}"
                if not ok:
                    discs.append(str(obs.get("reason") or "Hedef pencere durumu beklenenle eşleşmedi."))
            else:
                ok = bool(raw.get("verified", False))
                actual = str(raw.get("verification_note") or raw.get("summary") or "")[:200]
                if not ok:
                    ev = sign_evidence(
                        ActionVerificationEvidence(
                            capability=cap,
                            family=contract.family,
                            status=VerificationOutcomeStatus.UNVERIFIED_OUTCOME,
                            reversibility=contract.reversibility,
                            invocation_ok=True,
                            observed_ok=False,
                            verified=False,
                            expected_summary=contract.expected_outcome_desc_tr,
                            actual_summary=actual or "Pencere işlemi iletildi ancak canlı pencere konumu/odağı bağımsız doğrulanamadı.",
                            discrepancies=("Canlı pencere durumu bağımsız doğrulanamadı.",),
                        )
                    )
                    self._last_evidence = ev
                    return ev

        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=cap,
                family=contract.family,
                status=VerificationOutcomeStatus.VERIFIED_USER_OUTCOME if ok else VerificationOutcomeStatus.FAILED_OPERATION,
                reversibility=contract.reversibility,
                invocation_ok=True,
                observed_ok=ok,
                verified=ok,
                expected_summary=contract.expected_outcome_desc_tr,
                actual_summary=actual,
                discrepancies=tuple(discs),
                settling_attempts=attempts,
                settling_ms=settling_ms,
            )
        )
        self._last_evidence = ev
        return ev

    def _verify_physical_input(
        self,
        spec: CapabilitySpec,
        contract: VerificationContract,
        raw: dict[str, Any],
        baseline: PreActionBaseline | None,
        *,
        live_probe: Callable[[], dict[str, Any]] | None = None,
    ) -> ActionVerificationEvidence:
        # A click/keystroke dispatch alone is ONLY invocation_success, NEVER verified_user_outcome!
        if live_probe is not None:
            after = live_probe() or {}
            before = (baseline.snapshot.get("live") if baseline else None) or {}
            changed = bool(after.get("state_changed")) or (bool(before) and _state_hash(after) != _state_hash(before))
            if changed:
                ev = sign_evidence(
                    ActionVerificationEvidence(
                        capability=spec.name,
                        family=contract.family,
                        status=VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS,
                        reversibility=contract.reversibility,
                        invocation_ok=True,
                        observed_ok=True,
                        verified=True,
                        expected_summary=contract.expected_outcome_desc_tr,
                        actual_summary="Girdi sonrası hedef uygulama/ekran durumunda değişim gözlemlendi.",
                    )
                )
            else:
                ev = sign_evidence(
                    ActionVerificationEvidence(
                        capability=spec.name,
                        family=contract.family,
                        status=VerificationOutcomeStatus.UNVERIFIED_OUTCOME,
                        reversibility=contract.reversibility,
                        invocation_ok=True,
                        observed_ok=False,
                        verified=False,
                        expected_summary=contract.expected_outcome_desc_tr,
                        actual_summary="Girdi iletildi ancak hedef uygulamada gözlemlenebilir durum değişimi doğrulanamadı.",
                        discrepancies=("Tıklama/yazma sonrası canlı UI/durum değişimi gözlemlenmedi.",),
                    )
                )
            self._last_evidence = ev
            return ev

        if raw.get("state_changed") is True or raw.get("verified_ui_change") is True:
            status = VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS
            verified = True
            note = str(raw.get("verification_note") or "Hedef arayüz değişimi doğrulandı.")
            discs: tuple[str, ...] = ()
        else:
            status = VerificationOutcomeStatus.INVOCATION_SUCCESS
            verified = False
            note = "Girdi portal üzerinden iletildi; hedef uygulamadaki gerçek etki ayrıca doğrulanmadı."
            discs = ("Fiziksel girdi iletimi tek başına kullanıcı sonucunun kanıtı değildir.",)

        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=spec.name,
                family=contract.family,
                status=status,
                reversibility=contract.reversibility,
                invocation_ok=True,
                observed_ok=verified,
                verified=verified,
                expected_summary=contract.expected_outcome_desc_tr,
                actual_summary=note,
                discrepancies=discs,
            )
        )
        self._last_evidence = ev
        return ev

    def _verify_service_op(
        self,
        spec: CapabilitySpec,
        contract: VerificationContract,
        params: dict[str, Any],
        raw: dict[str, Any],
        *,
        live_probe: Callable[[], dict[str, Any]] | None = None,
        cancel_event=None,
    ) -> ActionVerificationEvidence:
        expected_state = str(params.get("expected_state") or raw.get("expected_state") or "").strip().lower()
        attempts = 0
        settling_ms = 0
        if live_probe is not None:
            def _svc_ready():
                obs = live_probe() or {}
                actual_st = str(obs.get("active_state") or "").strip().lower()
                if expected_state:
                    return actual_st == expected_state, obs
                return bool(actual_st), obs

            ready, obs, attempts, settling_ms = wait_for_settling(
                _svc_ready,
                timeout_s=contract.settling_timeout_s,
                poll_interval_s=contract.poll_interval_s,
                cancel_event=cancel_event,
                clock=self.clock,
                sleep_fn=self.sleep_fn,
            )
            actual_st = str((obs or {}).get("active_state") or "bilinmiyor")
            discs = () if ready else (f"Servis beklenen duruma ({expected_state}) geçmedi; mevcut={actual_st}.",)
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=spec.name,
                    family=contract.family,
                    status=VerificationOutcomeStatus.VERIFIED_USER_OUTCOME if ready else VerificationOutcomeStatus.FAILED_OPERATION,
                    reversibility=contract.reversibility,
                    invocation_ok=True,
                    observed_ok=ready,
                    verified=ready,
                    expected_summary=contract.expected_outcome_desc_tr,
                    actual_summary=f"active_state={actual_st}",
                    discrepancies=discs,
                    settling_attempts=attempts,
                    settling_ms=settling_ms,
                )
            )
            self._last_evidence = ev
            return ev

        verified = bool(raw.get("verified"))
        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=spec.name,
                family=contract.family,
                status=VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS if verified else VerificationOutcomeStatus.UNVERIFIED_OUTCOME,
                reversibility=contract.reversibility,
                invocation_ok=True,
                observed_ok=verified,
                verified=verified,
                expected_summary=contract.expected_outcome_desc_tr,
                actual_summary=str(raw.get("summary") or "Servis komutu çalıştırıldı.")[:200],
                discrepancies=() if verified else ("Servisin yeni çalışma durumu bağımsız sorgulanamadı.",),
            )
        )
        self._last_evidence = ev
        return ev

    def _verify_package_op(
        self,
        spec: CapabilitySpec,
        contract: VerificationContract,
        params: dict[str, Any],
        raw: dict[str, Any],
        *,
        live_probe: Callable[[], dict[str, Any]] | None = None,
    ) -> ActionVerificationEvidence:
        if live_probe is not None:
            obs = live_probe() or {}
            usable = bool(obs.get("installed")) and bool(obs.get("usable", True))
            discs = () if usable else (str(obs.get("reason") or "Paket işlemi sonrası uygulama kullanılabilir doğrulanamadı."),)
            status = (
                VerificationOutcomeStatus.VERIFIED_USER_OUTCOME if usable
                else VerificationOutcomeStatus.PARTIAL_COMPLETION if obs.get("installed")
                else VerificationOutcomeStatus.FAILED_OPERATION
            )
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=spec.name,
                    family=contract.family,
                    status=status,
                    reversibility=contract.reversibility,
                    invocation_ok=True,
                    observed_ok=usable,
                    verified=usable,
                    expected_summary=contract.expected_outcome_desc_tr,
                    actual_summary=f"installed={obs.get('installed')} usable={obs.get('usable')}",
                    discrepancies=discs,
                )
            )
            self._last_evidence = ev
            return ev

        # A preview/prepare call is pending user confirmation, not an installed app
        if spec.name == "packages.prepare_install" or raw.get("preview_only"):
            status = VerificationOutcomeStatus.PENDING_USER_CONFIRMATION
            verified = False
        elif raw.get("verified_usable"):
            status = VerificationOutcomeStatus.VERIFIED_USER_OUTCOME
            verified = True
        else:
            status = VerificationOutcomeStatus.UNVERIFIED_OUTCOME
            verified = False
        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=spec.name,
                family=contract.family,
                status=status,
                reversibility=contract.reversibility,
                invocation_ok=True,
                observed_ok=verified,
                verified=verified,
                expected_summary=contract.expected_outcome_desc_tr,
                actual_summary=str(raw.get("summary") or "")[:200],
                discrepancies=() if verified or status is VerificationOutcomeStatus.PENDING_USER_CONFIRMATION else ("Paket sonrası kullanılabilirlik bağımsız doğrulanmadı.",),
            )
        )
        self._last_evidence = ev
        return ev

    def _verify_browser_op(
        self,
        spec: CapabilitySpec,
        contract: VerificationContract,
        params: dict[str, Any],
        raw: dict[str, Any],
    ) -> ActionVerificationEvidence:
        url = str(raw.get("url") or raw.get("final_url") or "")
        title = str(raw.get("title") or "")
        # HTTP 200 / navigation alone is observed_action_success, not proof of factual correctness
        has_obs = bool(url or title or raw.get("items") or raw.get("matched"))
        status = VerificationOutcomeStatus.OBSERVED_ACTION_SUCCESS if has_obs else VerificationOutcomeStatus.UNVERIFIED_OUTCOME
        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=spec.name,
                family=contract.family,
                status=status,
                reversibility=contract.reversibility,
                invocation_ok=True,
                observed_ok=has_obs,
                verified=has_obs,
                expected_summary=contract.expected_outcome_desc_tr,
                actual_summary=f"url={url[:100]} title={title[:80]}" if has_obs else "Tarayıcı sonucu gözlemlenemedi.",
                discrepancies=() if has_obs else ("Tarayıcı etkileşimi sonrası beklenen sayfa/DOM gözlemi yok.",),
            )
        )
        self._last_evidence = ev
        return ev

    def attempt_verified_rollback(
        self,
        *,
        capability: str,
        family: str,
        baseline: PreActionBaseline,
        rollback_fn: Callable[[], dict[str, Any]],
        verify_fn: Callable[[], tuple[bool, str]],
        current_state_probe: Callable[[], dict[str, Any]] | None = None,
        expected_post_action_fingerprint: str = "",
    ) -> ActionVerificationEvidence:
        """Safely rollback only if no unrelated concurrent user changes would be overwritten, then independently verify."""
        # 1) Concurrent user change protection
        if current_state_probe is not None and expected_post_action_fingerprint:
            try:
                cur = current_state_probe() or {}
                cur_fp = _state_hash(cur)
                if cur_fp != expected_post_action_fingerprint and cur_fp != baseline.state_fingerprint:
                    ev = sign_evidence(
                        ActionVerificationEvidence(
                            capability=capability,
                            family=family,
                            status=VerificationOutcomeStatus.FAILED_ROLLBACK,
                            reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
                            invocation_ok=False,
                            observed_ok=False,
                            verified=False,
                            concurrent_change_detected=True,
                            rollback_attempted=False,
                            rollback_verified=False,
                            rollback_note=(
                                "İşlemden sonra kullanıcı tarafından ilgisiz bir değişiklik yapıldığı saptandı; "
                                "verini ezmemek için otomatik geri alma durduruldu."
                            ),
                            discrepancies=("Eşzamanlı kullanıcı değişikliği tespit edildi; geri alma uygulanmadı.",),
                        )
                    )
                    self._last_evidence = ev
                    return ev
            except Exception as exc:
                ev = sign_evidence(
                    ActionVerificationEvidence(
                        capability=capability,
                        family=family,
                        status=VerificationOutcomeStatus.FAILED_ROLLBACK,
                        reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
                        invocation_ok=False,
                        observed_ok=False,
                        verified=False,
                        rollback_attempted=False,
                        rollback_verified=False,
                        rollback_note=f"Geri alma öncesi durum kontrolü başarısız: {exc}",
                        discrepancies=(str(exc),),
                    )
                )
                self._last_evidence = ev
                return ev

        # 2) Execute rollback
        try:
            rb_res = rollback_fn()
            rb_invoked_ok = not (isinstance(rb_res, dict) and rb_res.get("ok") is False)
        except Exception as exc:
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=capability,
                    family=family,
                    status=VerificationOutcomeStatus.FAILED_ROLLBACK,
                    reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
                    invocation_ok=False,
                    observed_ok=False,
                    verified=False,
                    rollback_attempted=True,
                    rollback_verified=False,
                    rollback_note=f"Geri alma yürütülemedi: {exc}",
                    discrepancies=(str(exc),),
                )
            )
            self._last_evidence = ev
            return ev

        # 3) Independent post-rollback verification (NEVER falsely claim rollback succeeded!)
        try:
            v_ok, v_note = verify_fn()
        except Exception as exc:
            v_ok, v_note = False, f"Geri alma doğrulaması hata verdi: {exc}"

        verified_rb = bool(rb_invoked_ok and v_ok)
        ev = sign_evidence(
            ActionVerificationEvidence(
                capability=capability,
                family=family,
                status=VerificationOutcomeStatus.VERIFIED_ROLLBACK if verified_rb else VerificationOutcomeStatus.FAILED_ROLLBACK,
                reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
                invocation_ok=rb_invoked_ok,
                observed_ok=verified_rb,
                verified=verified_rb,
                actual_summary=v_note[:240],
                discrepancies=() if verified_rb else (v_note or "Geri alma sonrası durum özgün hal ile eşleşmedi.",),
                rollback_attempted=True,
                rollback_verified=verified_rb,
                rollback_note=v_note[:240],
            )
        )
        self._last_evidence = ev
        return ev

    def rollback_file_change(self, path: str | Path) -> ActionVerificationEvidence:
        """Safely rollback a previously backed-up workspace file edit/creation with concurrent-edit guard."""
        p = Path(str(path))
        rec = self._file_backups.get(str(p))
        if not rec:
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability="files.rollback",
                    family="file_ops",
                    status=VerificationOutcomeStatus.FAILED_ROLLBACK,
                    reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
                    invocation_ok=False,
                    observed_ok=False,
                    verified=False,
                    rollback_attempted=False,
                    rollback_verified=False,
                    rollback_note=f"Bu dosya için kaydedilmiş geri alma yedeği bulunamadı: {p}",
                    discrepancies=("Geri alma yedeği yok.",),
                )
            )
            self._last_evidence = ev
            return ev

        # Check concurrent external modification before touching user file!
        cur_fp = _file_fingerprint(p)
        expected_after_sha = rec.get("after_sha256", "")
        if expected_after_sha and cur_fp.get("exists") and cur_fp.get("sha256") != expected_after_sha:
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability="files.rollback",
                    family="file_ops",
                    status=VerificationOutcomeStatus.FAILED_ROLLBACK,
                    reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
                    invocation_ok=False,
                    observed_ok=False,
                    verified=False,
                    concurrent_change_detected=True,
                    rollback_attempted=False,
                    rollback_verified=False,
                    rollback_note=(
                        f"{p.name} dosyası işlemden sonra dışarıdan değiştirilmiş görünüyor; "
                        "sonraki değişikliklerini kaybetmemek için geri alma yapılmadı."
                    ),
                    discrepancies=("Eşzamanlı dosya değişikliği tespit edildi.",),
                )
            )
            self._last_evidence = ev
            return ev

        try:
            if rec.get("existed"):
                raw_bytes = rec.get("content_bytes", b"")
                p.write_bytes(raw_bytes)
                after = _file_fingerprint(p)
                ok = after.get("exists") and after.get("sha256") == rec.get("sha256")
                note = f"{p.name} özgün içeriğine geri yüklendi ve SHA-256 ile doğrulandı." if ok else f"{p.name} geri yükleme doğrulaması uyuşmadı."
            else:
                if p.exists():
                    if p.is_dir() and not p.is_symlink():
                        shutil.rmtree(p)
                    else:
                        p.unlink()
                ok = not p.exists()
                note = f"Yeni oluşturulan {p.name} kaldırıldı ve diskte olmadığı doğrulandı." if ok else f"{p.name} kaldırılamadı."
        except OSError as exc:
            ok = False
            note = f"Dosya geri alınamadı: {exc}"

        if ok:
            self._file_backups.pop(str(p), None)
        self._last_rollback_spec = {
            "kind": "file",
            "path": str(p),
            "existed": bool(rec.get("existed")),
            "expected_sha256": str(rec.get("sha256") or ""),
            "rolled_back_at": self.clock(),
        }
        ev = sign_evidence(
            ActionVerificationEvidence(
                capability="files.rollback",
                family="file_ops",
                status=VerificationOutcomeStatus.VERIFIED_ROLLBACK if ok else VerificationOutcomeStatus.FAILED_ROLLBACK,
                reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
                invocation_ok=ok,
                observed_ok=ok,
                verified=ok,
                actual_summary=note,
                discrepancies=() if ok else (note,),
                rollback_attempted=True,
                rollback_verified=ok,
                rollback_note=note,
            )
        )
        self._last_evidence = ev
        return ev

    def fresh_verify_rollback(self) -> ActionVerificationEvidence | None:
        """Perform a FRESH independent observation of the last rollback target in the active conversation.

        NEVER replays stale cached `last_evidence` — re-reads actual disk state and SHA-256!
        """
        spec = self._last_rollback_spec
        if not isinstance(spec, dict) or spec.get("kind") != "file" or not spec.get("path"):
            return None
        p = Path(str(spec["path"]))
        fp = _file_fingerprint(p)
        if spec.get("existed"):
            exp_sha = str(spec.get("expected_sha256") or "")
            ok = bool(fp.get("exists") and fp.get("is_file") and (not exp_sha or fp.get("sha256") == exp_sha))
            note = (
                f"Taze disk kontrolü: {p.name} mevcut ve özgün SHA-256 içeriğiyle birebir eşleşiyor."
                if ok
                else f"Taze disk kontrolü uyuşmazlık buldu: {p.name} eksik veya özgün içeriğinden farklı (mevcut={fp.get('exists')})."
            )
        else:
            ok = not bool(fp.get("exists"))
            note = (
                f"Taze disk kontrolü: geri alınan {p.name} diskte gerçekten yok."
                if ok
                else f"Taze disk kontrolü uyuşmazlık buldu: kaldırılması gereken {p.name} diskte hâlâ görünüyor ({fp.get('size', 0)} bayt)."
            )
        ev = sign_evidence(
            ActionVerificationEvidence(
                capability="files.rollback",
                family="file_ops",
                status=VerificationOutcomeStatus.VERIFIED_ROLLBACK if ok else VerificationOutcomeStatus.FAILED_ROLLBACK,
                reversibility=ReversibilityClass.REVERSIBLE_MUTATION,
                invocation_ok=True,
                observed_ok=ok,
                verified=ok,
                actual_summary=note,
                discrepancies=() if ok else (note,),
                rollback_attempted=True,
                rollback_verified=ok,
                rollback_note=note,
            )
        )
        self._last_evidence = ev
        return ev

    def handle_user_contradiction(
        self,
        *,
        prior_evidence: ActionVerificationEvidence | None,
        fresh_check_fn: Callable[[], tuple[bool, str]],
    ) -> ActionVerificationEvidence:
        """When the user reports that the visible outcome contradicts Yaver's claim, always re-observe fresh."""
        cap = prior_evidence.capability if prior_evidence else "unknown"
        family = prior_evidence.family if prior_evidence else "general"
        rev = prior_evidence.reversibility if prior_evidence else ReversibilityClass.PARTIALLY_REVERSIBLE
        try:
            fresh_ok, fresh_note = fresh_check_fn()
        except Exception as exc:
            fresh_ok, fresh_note = False, f"Taze doğrulama çalıştırılamadı: {exc}"

        if not fresh_ok:
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=cap,
                    family=family,
                    status=VerificationOutcomeStatus.FAILED_OPERATION,
                    reversibility=rev,
                    invocation_ok=bool(prior_evidence.invocation_ok) if prior_evidence else True,
                    observed_ok=False,
                    verified=False,
                    expected_summary=prior_evidence.expected_summary if prior_evidence else "",
                    actual_summary=fresh_note[:240],
                    discrepancies=(f"Kullanıcı bildirimi sonrası taze kontrol başarısız: {fresh_note}",),
                    user_contradiction_flagged=True,
                )
            )
        else:
            # Even if our probe still sees nominal state, acknowledge user's visible contradiction honestly!
            ev = sign_evidence(
                ActionVerificationEvidence(
                    capability=cap,
                    family=family,
                    status=VerificationOutcomeStatus.UNVERIFIED_OUTCOME,
                    reversibility=rev,
                    invocation_ok=True,
                    observed_ok=True,
                    verified=False,
                    expected_summary=prior_evidence.expected_summary if prior_evidence else "",
                    actual_summary=(
                        f"Taze teknik kontrol '{fresh_note}' döndürdü ancak gördüğün sonuçla çeliştiği için "
                        "işlem doğrulanmış sayılmıyor; canlı ekran/durumu birlikte kontrol etmeliyiz."
                    )[:240],
                    discrepancies=("Kullanıcının gözlemlediği görünür sonuç teknik kontrolle çelişiyor.",),
                    user_contradiction_flagged=True,
                )
            )
        self._last_evidence = ev
        return ev
