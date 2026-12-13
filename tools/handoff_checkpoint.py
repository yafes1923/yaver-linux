#!/usr/bin/env python3
"""Quota-resilient cross-agent handoff checkpoint utility for Claude Code, Codex, and AGY.

Guarantees:
- Never fabricates quota numbers when live verified quota telemetry is unavailable.
- Never reads or writes API keys, OAuth tokens, passwords, or personal user home paths.
- Records verified git state, Claude plugin activation status, and structured Turkish task status
  into both `.dev/handoff/checkpoints.jsonl` (local log) and `DEVIR_DURUMU.md` (canonical handoff).
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
from zoneinfo import ZoneInfo

TZ_TR = ZoneInfo("Europe/Istanbul")
_SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{20,}|"
    r"ya29\.[A-Za-z0-9._-]+|Bearer\s+\S+|/home/[A-Za-z0-9._-]+)",
    re.I,
)


def sanitize_public_text(text: str) -> str:
    """Strip any accidental secrets or developer home paths before writing handoff records."""
    out = re.sub(r"/home/[A-Za-z0-9._-]+", "~", str(text or ""))
    out = _SECRET_RE.sub("[GİZLENDİ]", out)
    return out.strip()


def inspect_claude_plugins(home: Path | None = None) -> dict[str, Any]:
    """Read-only audit of Claude Code plugin activation & install directory presence (never reads credentials)."""
    base = (home or Path.home()) / ".claude"
    settings_path = base / "settings.json"
    installed_path = base / "plugins" / "installed_plugins.json"
    result: dict[str, Any] = {
        "claude_cli": bool(shutil.which("claude")),
        "rtk_cli": bool(shutil.which("rtk")),
        "plugins": [],
        "hooks": [],
        "status_tr": "Claude yapılandırması bulunamadı.",
    }
    if not settings_path.is_file():
        return result
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        result["status_tr"] = "Claude settings.json okunamadı."
        return result

    hooks = settings.get("hooks")
    if isinstance(hooks, dict):
        result["hooks"] = sorted(str(k) for k in hooks.keys())

    installed_map: dict[str, Any] = {}
    if installed_path.is_file():
        try:
            raw_inst = json.loads(installed_path.read_text(encoding="utf-8"))
            if isinstance(raw_inst, dict) and isinstance(raw_inst.get("plugins"), dict):
                installed_map = raw_inst["plugins"]
        except (OSError, ValueError):
            pass

    enabled_map = settings.get("enabledPlugins") or {}
    plugins_out: list[dict[str, Any]] = []
    if isinstance(enabled_map, dict):
        for pid, is_enabled in sorted(enabled_map.items()):
            entries = installed_map.get(pid) if isinstance(installed_map.get(pid), list) else []
            versions = [str(e.get("version") or "") for e in entries if isinstance(e, dict)]
            dirs_exist = [
                bool(e.get("installPath")) and Path(str(e["installPath"])).is_dir()
                for e in entries
                if isinstance(e, dict)
            ]
            plugins_out.append({
                "id": str(pid),
                "enabled": bool(is_enabled),
                "versions": versions,
                "installed_on_disk": bool(dirs_exist and all(dirs_exist)),
            })
    result["plugins"] = plugins_out
    active_cnt = sum(1 for p in plugins_out if p["enabled"] and p["installed_on_disk"])
    result["status_tr"] = (
        f"{active_cnt}/{len(plugins_out)} eklenti etkin ve diskte doğrulandı"
        if plugins_out else "Etkin eklenti kaydı yok"
    )
    return result


def inspect_verified_quota(quota_note: str = "") -> dict[str, Any]:
    """Return ONLY explicitly verified quota information; NEVER invent or estimate percentages."""
    note = sanitize_public_text(quota_note)
    if note:
        return {"verified": True, "summary_tr": note}
    return {
        "verified": False,
        "summary_tr": "Doğrulanabilir canlı kota verisi okunamadı (uydurulmadı; düzenli ara kayıt politikası etkin).",
    }


def git_snapshot(repo_root: Path) -> dict[str, Any]:
    def _run(*args: str) -> str:
        try:
            r = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, text=True, timeout=5, check=False)
            return r.stdout.strip() if r.returncode == 0 else ""
        except OSError:
            return ""

    status_lines = [ln for ln in _run("status", "--short").splitlines() if ln.strip()]
    return {
        "branch": _run("rev-parse", "--abbrev-ref", "HEAD") or "bilinmiyor",
        "commit": _run("rev-parse", "--short", "HEAD") or "bilinmiyor",
        "dirty_count": len(status_lines),
    }


def write_handoff_checkpoint(
    repo_root: Path,
    *,
    agent: str,
    phase: str,
    summary_tr: str,
    completed: list[str] | None = None,
    partial: list[str] | None = None,
    failed: list[str] | None = None,
    blocked: list[str] | None = None,
    next_steps: list[str] | None = None,
    evidence: list[str] | None = None,
    quota_note: str = "",
    home: Path | None = None,
) -> dict[str, Any]:
    repo_root = Path(repo_root)
    now_tr = datetime.now(TZ_TR).strftime("%Y-%m-%d %H:%M:%S %Z")
    git_info = git_snapshot(repo_root)
    plugins = inspect_claude_plugins(home=home)
    quota = inspect_verified_quota(quota_note)

    clean_list = lambda items: [sanitize_public_text(x) for x in (items or []) if str(x).strip()]
    record = {
        "timestamp_tr": now_tr,
        "agent": sanitize_public_text(agent) or "bilinmiyor",
        "phase": sanitize_public_text(phase) or "Faz 6",
        "git": git_info,
        "quota": quota,
        "claude_plugins": plugins,
        "summary_tr": sanitize_public_text(summary_tr),
        "completed": clean_list(completed),
        "partial": clean_list(partial),
        "failed": clean_list(failed),
        "blocked": clean_list(blocked),
        "next_steps": clean_list(next_steps),
        "evidence": clean_list(evidence),
    }

    log_dir = repo_root / ".dev" / "handoff"
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "checkpoints.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def _bullets(items: list[str]) -> str:
        return "\n".join(f"- {it}" for it in items) if items else "- Yok."

    plugin_lines = [
        f"- `{p['id']}` (v{', '.join(p['versions']) or '?'}): "
        f"{'etkin ve diskte doğrulandı' if p['enabled'] and p['installed_on_disk'] else ('etkin fakat dizin eksik' if p['enabled'] else 'devre dışı')}"
        for p in plugins.get("plugins") or []
    ]
    md = (
        "# Yaver Linux — Ortak Ajan Devir Durumu (Claude Code / Codex / AGY)\n\n"
        f"- **Son güncelleme:** {record['timestamp_tr']}\n"
        f"- **Son çalışan ajan:** {record['agent']}\n"
        f"- **Etkin faz:** {record['phase']} (Faz 6 tamamlanmadan Faz 7'ye geçilmez)\n"
        f"- **Git durumu:** dal `{git_info['branch']}`, son kayıt `{git_info['commit']}`, bekleyen değişiklik `{git_info['dirty_count']}`\n"
        f"- **Kota durumu:** {quota['summary_tr']}\n"
        f"- **Claude Code eklentileri:** {plugins['status_tr']} (RTK: {'var' if plugins['rtk_cli'] else 'yok'}, kancalar: {', '.join(plugins['hooks']) or 'yok'})\n\n"
        "## Özet\n\n"
        f"{record['summary_tr']}\n\n"
        "## Tamamlananlar\n\n"
        f"{_bullets(record['completed'])}\n\n"
        "## Kısmi Tamamlananlar\n\n"
        f"{_bullets(record['partial'])}\n\n"
        "## Başarısızlar\n\n"
        f"{_bullets(record['failed'])}\n\n"
        "## Kullanıcı / Politika Engellileri\n\n"
        f"{_bullets(record['blocked'])}\n\n"
        "## Sonraki Ajanın Başlayacağı Nokta\n\n"
        f"{_bullets(record['next_steps'])}\n\n"
        "## Kanıt Yolları\n\n"
        f"{_bullets(record['evidence'])}\n\n"
        "## Claude Eklenti Denetimi\n\n"
        + ("\n".join(plugin_lines) if plugin_lines else "- Eklenti kaydı yok.")
        + "\n"
    )
    (repo_root / "DEVIR_DURUMU.md").write_text(md, encoding="utf-8")
    return record


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ortak Türkçe ajan devir ara kaydı oluşturur.")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--agent", required=True, help="Claude Code | Codex | AGY")
    ap.add_argument("--phase", default="Faz 6")
    ap.add_argument("--summary", required=True)
    ap.add_argument("--completed", action="append", default=[])
    ap.add_argument("--partial", action="append", default=[])
    ap.add_argument("--failed", action="append", default=[])
    ap.add_argument("--blocked", action="append", default=[])
    ap.add_argument("--next", dest="next_steps", action="append", default=[])
    ap.add_argument("--evidence", action="append", default=[])
    ap.add_argument("--quota-note", default="")
    ns = ap.parse_args(argv)
    rec = write_handoff_checkpoint(
        Path(ns.repo),
        agent=ns.agent,
        phase=ns.phase,
        summary_tr=ns.summary,
        completed=ns.completed,
        partial=ns.partial,
        failed=ns.failed,
        blocked=ns.blocked,
        next_steps=ns.next_steps,
        evidence=ns.evidence,
        quota_note=ns.quota_note,
    )
    print(json.dumps({"ok": True, "timestamp_tr": rec["timestamp_tr"], "quota_verified": rec["quota"]["verified"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
