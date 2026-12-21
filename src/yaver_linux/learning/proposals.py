"""Controlled Self-Improvement Proposal Manager (6.5 — Isolated Sandbox · Rollback · Owner Approval).

Security invariants:
- Default OFF (`self_improvement_research = False`).
- NEVER modifies production code, system settings, security rules, or permissions without owner approval.
- Hard-denies any proposal touching immutable security files (`safety_constitution.py`, `policy.py`, etc.).
- Paid API (`openai_api`) is strictly prohibited.
- Mandatory rollback patch (`rollback_patch`) required before any proposal can be applied.
- Supports isolated `git worktree` verification without touching the live working tree.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any
import uuid

from .presenter import proposal_status_tr
from .store import LearningStore

_DIFF_HEADER_RE = re.compile(
    r"^(?:diff --git a/(\S+)\s+b/(\S+)|(?:---|\+\+\+)\s+(?:[ab]/)?([^\t\r\n]+))",
    re.MULTILINE,
)


def _extract_diff_paths(diff_text: str) -> list[str]:
    paths: list[str] = []
    for m in _DIFF_HEADER_RE.finditer(diff_text or ""):
        for g in m.groups():
            if g and g != "/dev/null":
                paths.append(g.strip())
    return list(dict.fromkeys(paths))


class ControlledProposalManager:
    """Manages versioned, isolated-verified, owner-approved self-improvement proposals with rollback."""

    def __init__(self, store: LearningStore, *, repo_root: Path | None = None) -> None:
        self.store = store
        self.repo_root = Path(repo_root) if repo_root else _yaver_root()

    def can_run_research_now(
        self,
        *,
        provider: str,
        remaining_quota_pct: float | None,
        uses_model: bool = True,
    ) -> dict[str, Any]:
        settings = self.store.get_settings()
        if not settings["enabled"] or not settings["self_improvement_research"]:
            return {"allowed": False, "code": "disabled", "reason_tr": "Otonom araştırma varsayılan olarak kapalıdır."}
        if str(provider or "").strip().lower() == "openai_api":
            return {"allowed": False, "code": "paid_api_forbidden", "reason_tr": "Ücretli API otonom araştırmada kesinlikle yasaktır."}
        reserve = int(settings["min_quota_reserve_pct"])
        if uses_model:
            if remaining_quota_pct is None:
                return {
                    "allowed": False,
                    "code": "unknown_quota",
                    "reason_tr": "Kalan abonelik kotası bilinmediği için model kullanan otonom araştırma başlatılmadı.",
                }
            if float(remaining_quota_pct) < reserve:
                return {
                    "allowed": False,
                    "code": "below_quota_reserve",
                    "reason_tr": f"Abonelik kotası koruma eşiğinin (%{reserve}) altında; araştırma ertelendi.",
                }
        week_ago = time.time() - 7 * 86400
        with self.store._lock:
            weekly_cnt = int(
                self.store._conn.execute(
                    "SELECT COUNT(*) FROM improvement_proposals WHERE created_at >= ?",
                    (week_ago,),
                ).fetchone()[0]
            )
        cap = int(settings["max_weekly_research_runs"])
        if weekly_cnt >= cap:
            return {
                "allowed": False,
                "code": "weekly_cap_reached",
                "reason_tr": f"Haftalık geliştirme önerisi bütçesi ({cap}) doldu.",
            }
        return {"allowed": True, "code": "ok", "weekly_used": weekly_cnt, "weekly_cap": cap}

    def verify_diff_in_isolated_worktree(
        self,
        *,
        diff_text: str,
        target_files: list[str],
        test_targets: list[str] | None = None,
        timeout_s: float = 90.0,
    ) -> dict[str, Any]:
        """Apply a candidate diff inside an isolated temporary git worktree, verify tests, and generate rollback info."""
        all_paths = list(dict.fromkeys([*target_files, *_extract_diff_paths(diff_text)]))
        blocked = [f for f in all_paths if self.store.guard.is_immutable_security_target(f)]
        if blocked:
            return {
                "ok": False,
                "regression_passed": False,
                "security_passed": False,
                "blocked_files": blocked,
                "reason_tr": "Değişmez güvenlik dosyaları yalıtılmış test alanında dahi değiştirilemez.",
            }
        if not (self.repo_root / ".git").exists() or not shutil.which("git"):
            return {
                "ok": False,
                "regression_passed": False,
                "security_passed": True,
                "reason_tr": "Git deposu bulunamadığı için yalıtılmış worktree testi çalıştırılamadı.",
            }

        wt_parent = Path(tempfile.mkdtemp(prefix="jarvis-p6-wt-"))
        wt_dir = wt_parent / "worktree"
        try:
            add = subprocess.run(
                ["git", "-C", str(self.repo_root), "worktree", "add", "--detach", str(wt_dir), "HEAD"],
                capture_output=True, text=True, timeout=25.0, check=False,
            )
            if add.returncode != 0:
                return {
                    "ok": False,
                    "regression_passed": False,
                    "security_passed": True,
                    "reason_tr": "Yalıtılmış test alanı açılamadı.",
                    "technical_error": (add.stderr or add.stdout).strip()[:240],
                }
            if diff_text.strip():
                ap = subprocess.run(
                    ["git", "-C", str(wt_dir), "apply", "--check", "-"],
                    input=diff_text, capture_output=True, text=True, timeout=15.0, check=False,
                )
                if ap.returncode != 0:
                    return {
                        "ok": False,
                        "regression_passed": False,
                        "security_passed": True,
                        "reason_tr": "Önerilen değişiklik mevcut dosyalarla uyuşmadığı için uygulanamadı.",
                        "technical_error": (ap.stderr or ap.stdout).strip()[:240],
                    }
                subprocess.run(
                    ["git", "-C", str(wt_dir), "apply", "-"],
                    input=diff_text, capture_output=True, text=True, timeout=15.0, check=True,
                )
            # Generate exact reverse rollback patch inside isolated worktree
            rev = subprocess.run(
                ["git", "-C", str(wt_dir), "diff", "-R"],
                capture_output=True, text=True, timeout=15.0, check=False,
            )
            rollback_patch = rev.stdout or ""

            # Run targeted pytest inside isolated worktree using project venv if present
            py_bin = self.repo_root / ".venv" / "bin" / "python"
            py_cmd = str(py_bin) if py_bin.is_file() else "python3"
            targets = [t for t in (test_targets or []) if isinstance(t, str) and (wt_dir / t).exists()]
            if targets:
                pr = subprocess.run(
                    [py_cmd, "-m", "unittest", *targets],
                    cwd=str(wt_dir),
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
                reg_ok = pr.returncode == 0
                summary = (pr.stdout or pr.stderr or "").strip().splitlines()[-1:] or [""]
                test_summary = summary[0][:200]
            else:
                # Syntax & security compile check on touched Python files
                py_files = [str(wt_dir / p) for p in all_paths if p.endswith(".py") and (wt_dir / p).is_file()]
                if py_files:
                    pr = subprocess.run(
                        [py_cmd, "-m", "py_compile", *py_files],
                        cwd=str(wt_dir), capture_output=True, text=True, timeout=20.0, check=False,
                    )
                    reg_ok = pr.returncode == 0
                    test_summary = "Sözdizimi doğrulaması geçti" if reg_ok else (pr.stderr or "")[:180]
                else:
                    reg_ok = True
                    test_summary = "Yama temiz uygulandı"

            return {
                "ok": reg_ok,
                "isolated_worktree": True,
                "regression_passed": reg_ok,
                "security_passed": True,
                "test_summary": test_summary,
                "rollback_patch": rollback_patch,
                "worktree_branch": "detached-isolated-sandbox",
            }
        finally:
            subprocess.run(
                ["git", "-C", str(self.repo_root), "worktree", "remove", "--force", str(wt_dir)],
                capture_output=True, text=True, timeout=20.0, check=False,
            )
            shutil.rmtree(wt_parent, ignore_errors=True)

    def create_proposal(
        self,
        *,
        kind: str,
        title_tr: str,
        summary_tr: str,
        impact_risk_tr: str,
        target_files: list[str],
        diff_text: str,
        test_report: dict[str, Any],
        sources: list[dict[str, str]] | None = None,
        compatibility_tr: str = "",
        license_name: str = "",
        security_risk_tr: str = "",
        worktree_branch: str = "",
        rollback_patch: str = "",
        provider_used: str = "codex",
    ) -> dict[str, Any]:
        """Register a proposal ONLY if learning is enabled, zero immutable security files are touched, and verification passed."""
        if not self.store.get_settings()["enabled"]:
            return {"ok": False, "reason": "Öğrenme kapalı; geliştirme önerisi oluşturulmadı."}
        if str(provider_used or "").strip().lower() == "openai_api":
            return {"ok": False, "reason": "Ücretli API kaynaklı öneri kabul edilmez."}

        all_candidate_paths = list(dict.fromkeys([*target_files, *_extract_diff_paths(diff_text)]))
        blocked_files = [
            f for f in all_candidate_paths
            if self.store.guard.is_immutable_security_target(f)
        ]
        if blocked_files:
            return {
                "ok": False,
                "blocked_immutable_security": True,
                "blocked_files": blocked_files,
                "reason": (
                    "Değişmez güvenlik dosyaları otomatik geliştirme kapsamı dışındadır: "
                    + ", ".join(blocked_files)
                ),
            }

        # Sanitize all proposal narrative fields
        v_text = self.store.guard.inspect_text(
            f"{title_tr} {summary_tr} {impact_risk_tr} {compatibility_tr} {security_risk_tr}",
            max_len=2400,
        )
        if not v_text.allowed:
            return {"ok": False, "blocked_security": True, "reason": v_text.reason}

        passed_reg = bool(test_report.get("regression_passed", False))
        passed_sec = bool(test_report.get("security_passed", False))
        has_rollback = bool(rollback_patch.strip()) or not bool(diff_text.strip())
        status = "verified_awaiting_owner" if (passed_reg and passed_sec and has_rollback) else "failed_verification"

        pid = f"prop-{uuid.uuid4().hex[:10]}"
        now = time.time()
        diff_sha = hashlib.sha256((diff_text or "").encode("utf-8")).hexdigest()

        with self.store._lock:
            with self.store._conn:
                self.store._conn.execute(
                    """
                    INSERT INTO improvement_proposals(
                        id, kind, title_tr, summary_tr, impact_risk_tr,
                        compatibility_tr, license_name, security_risk_tr,
                        sources_json, worktree_branch, target_files_json, diff_text, diff_sha256,
                        test_report_json, rollback_patch, status, provider_used,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        str(kind or "optimization")[:40],
                        title_tr[:160],
                        summary_tr[:600],
                        impact_risk_tr[:400],
                        compatibility_tr[:300],
                        license_name[:80],
                        security_risk_tr[:300],
                        json.dumps(sources or [], ensure_ascii=False),
                        worktree_branch[:120],
                        json.dumps(target_files, ensure_ascii=False),
                        diff_text[:32000],
                        diff_sha,
                        json.dumps(test_report, ensure_ascii=False),
                        rollback_patch[:32000],
                        status,
                        str(provider_used or "local")[:40],
                        now,
                        now,
                    ),
                )
        return {"ok": True, "id": pid, "status": status, "diff_sha256": diff_sha, "has_rollback": has_rollback}

    def transition_proposal(
        self,
        proposal_id: str,
        action: str,
        *,
        owner_physical_confirmed: bool = False,
        apply_to_disk: bool = False,
    ) -> dict[str, Any]:
        """State transitions: `approve_apply` requires `verified_awaiting_owner`, `owner_physical_confirmed=True`, and rollback info.

        When `apply_to_disk=True`, genuinely verifies SHA-256 + immutable security blocklist and applies/rolls back
        via `git apply` on `self.repo_root` atomically.
        """
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM improvement_proposals WHERE id=?",
                (proposal_id,),
            ).fetchone()
            if row is None:
                return {"ok": False, "reason": "Öneri bulunamadı."}
            cur_status = row["status"]
            diff_text = str(row["diff_text"] or "")
            rollback_patch = str(row["rollback_patch"] or "")
            target_files = json.loads(row["target_files_json"] or "[]")

            if action == "approve_apply":
                if not owner_physical_confirmed:
                    return {"ok": False, "reason": "Fiziksel sahip onayı olmadan öneri uygulanamaz."}
                if cur_status != "verified_awaiting_owner":
                    return {
                        "ok": False,
                        "reason": f"Yalnızca doğrulanmış öneriler uygulanabilir (mevcut durum: {proposal_status_tr(cur_status)}).",
                    }
                if diff_text.strip() and not rollback_patch.strip():
                    return {"ok": False, "reason": "Geri alma yaması eksik; güvenli uygulama reddedildi."}
                # Re-verify SHA-256 integrity and immutable security files right before apply!
                expected_sha = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()
                if str(row["diff_sha256"] or "") and expected_sha != str(row["diff_sha256"]):
                    return {"ok": False, "reason": "Öneri kod farkı bütünlüğü (SHA-256) uyuşmadı; uygulama engellendi."}
                all_paths = list(dict.fromkeys([*target_files, *_extract_diff_paths(diff_text)]))
                blocked = [f for f in all_paths if self.store.guard.is_immutable_security_target(f)]
                if blocked:
                    return {"ok": False, "blocked_immutable_security": True, "reason": "Değişmez güvenlik dosyası engellendi."}
                if apply_to_disk and diff_text.strip():
                    chk = subprocess.run(
                        ["git", "-C", str(self.repo_root), "apply", "--check", "-"],
                        input=diff_text, capture_output=True, text=True, timeout=15.0, check=False,
                    )
                    if chk.returncode != 0:
                        return {
                            "ok": False,
                            "reason": "Önerilen değişiklik mevcut dosyalarla uyuşmadığı için uygulanamadı.",
                            "technical_error": (chk.stderr or chk.stdout).strip()[:240],
                        }
                    ap = subprocess.run(
                        ["git", "-C", str(self.repo_root), "apply", "-"],
                        input=diff_text, capture_output=True, text=True, timeout=15.0, check=False,
                    )
                    if ap.returncode != 0:
                        return {
                            "ok": False,
                            "reason": "Değişiklik uygulanırken beklenmeyen bir hata oluştu.",
                            "technical_error": (ap.stderr or ap.stdout).strip()[:240],
                        }
                new_status = "applied"
            elif action == "reject":
                new_status = "rejected"
            elif action == "rollback":
                if cur_status != "applied":
                    return {"ok": False, "reason": "Yalnızca uygulanmış öneri geri alınabilir."}
                if apply_to_disk and rollback_patch.strip():
                    chk = subprocess.run(
                        ["git", "-C", str(self.repo_root), "apply", "--check", "-"],
                        input=rollback_patch, capture_output=True, text=True, timeout=15.0, check=False,
                    )
                    if chk.returncode != 0:
                        return {
                            "ok": False,
                            "reason": "Önceki sürüme geri dönülemedi; dosya başka bir değişiklikle değişmiş olabilir.",
                            "technical_error": (chk.stderr or chk.stdout).strip()[:240],
                        }
                    rb = subprocess.run(
                        ["git", "-C", str(self.repo_root), "apply", "-"],
                        input=rollback_patch, capture_output=True, text=True, timeout=15.0, check=False,
                    )
                    if rb.returncode != 0:
                        return {
                            "ok": False,
                            "reason": "Geri alma işlemi sırasında beklenmeyen bir hata oluştu.",
                            "technical_error": (rb.stderr or rb.stdout).strip()[:240],
                        }
                new_status = "rolled_back"
            else:
                return {"ok": False, "reason": "Geçersiz öneri işlemi."}

            with self.store._conn:
                self.store._conn.execute(
                    "UPDATE improvement_proposals SET status=?, updated_at=? WHERE id=?",
                    (new_status, time.time(), proposal_id),
                )
        return {"ok": True, "id": proposal_id, "status": new_status, "applied_on_disk": bool(apply_to_disk)}

    def delete_proposal(self, proposal_id: str) -> bool:
        with self.store._lock:
            with self.store._conn:
                cur = self.store._conn.execute("DELETE FROM improvement_proposals WHERE id=?", (str(proposal_id),))
                return cur.rowcount > 0

    def list_proposals(self) -> list[dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM improvement_proposals ORDER BY created_at DESC"
            ).fetchall()
        return [
            {
                "id": r["id"],
                "kind": r["kind"],
                "title_tr": r["title_tr"],
                "summary_tr": r["summary_tr"],
                "impact_risk_tr": r["impact_risk_tr"],
                "compatibility_tr": r["compatibility_tr"],
                "license_name": r["license_name"],
                "security_risk_tr": r["security_risk_tr"],
                "sources": json.loads(r["sources_json"] or "[]"),
                "worktree_branch": r["worktree_branch"],
                "target_files": json.loads(r["target_files_json"] or "[]"),
                "diff_text": r["diff_text"],
                "diff_sha256": r["diff_sha256"],
                "rollback_patch": r["rollback_patch"],
                "has_rollback": bool(str(r["rollback_patch"] or "").strip()),
                "test_report": json.loads(r["test_report_json"] or "{}"),
                "status": r["status"],
                "provider_used": r["provider_used"],
                "created_at": float(r["created_at"]),
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]
