"""Structured Workspace Awareness for Yaver Linux (KDE Plasma Wayland + Git + Filesystem).

Design Principles:
- Prefer reliable, low-cost structured metadata over unnecessary screenshots.
- NEVER guess a terminal's working directory when it cannot be legitimately verified.
- NEVER scan the entire home directory or touch unrelated projects/sensitive files.
- Strictly read-only (R0) and respects Advice/Root boundaries.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .contracts import CapabilitySpec, RiskLevel


_SENSITIVE_DIR_NAMES = frozenset({
    ".ssh", ".gnupg", ".gpg", ".aws", ".kube", ".docker", ".password-store",
    "kdewallet", "keyrings", ".pki", ".mozilla", ".config",
})
_SKIP_LIST_NAMES = frozenset({
    ".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".runtime", ".dev", "dist", "build", "target",
})
_TERMINAL_APPS = ("konsole", "kitty", "alacritty", "wezterm", "foot", "ghostty", "xterm", "yakuake", "tilix")
_IDE_OR_EDITOR_APPS = ("kate", "kwrite", "code", "codium", "antigravity", "cursor", "zed", "pycharm", "idea", "nvim", "vim", "sublime")
_FILE_MANAGER_APPS = ("dolphin", "nautilus", "thunar", "pcmanfm", "krusader")
_SHELL_NAMES = frozenset({"bash", "zsh", "fish", "sh", "dash", "nu", "xonsh"})


def _is_sensitive_dir(path: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return True
    parts = {p.casefold() for p in resolved.parts}
    if parts & _SENSITIVE_DIR_NAMES:
        return True
    if str(resolved).startswith(("/etc", "/root", "/var/lib/polkit", "/proc", "/sys")):
        return True
    return False


def _read_proc_cwd(pid: int) -> Path | None:
    """Safely read `/proc/<pid>/cwd` ONLY if owned by current user and non-sensitive."""
    try:
        proc_dir = Path(f"/proc/{int(pid)}")
        st = proc_dir.stat()
        if st.st_uid != os.getuid():
            return None
        cwd = os.readlink(proc_dir / "cwd")
        p = Path(cwd).resolve()
        if not p.is_dir() or _is_sensitive_dir(p):
            return None
        return p
    except (OSError, ValueError):
        return None


def _find_child_shell_cwds(parent_pid: int) -> list[Path]:
    """Inspect direct/grandchild shells of a verified terminal PID to find its actual working directory."""
    cwds: list[Path] = []
    my_uid = os.getuid()
    children_map: dict[int, list[tuple[int, str]]] = {}
    try:
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            try:
                if entry.stat().st_uid != my_uid:
                    continue
                stat_txt = (entry / "stat").read_text(encoding="utf-8", errors="replace")
                lp = stat_txt.find("(")
                rp = stat_txt.rfind(")")
                if lp < 0 or rp < 0:
                    continue
                comm = stat_txt[lp + 1 : rp].strip()
                ppid = int(stat_txt[rp + 2 :].split()[1])
                children_map.setdefault(ppid, []).append((pid, comm))
            except (OSError, ValueError, IndexError):
                continue
    except OSError:
        return []

    # BFS up to depth 2 under the terminal window PID
    queue: list[tuple[int, int]] = [(int(parent_pid), 0)]
    seen: set[int] = {int(parent_pid)}
    while queue:
        cur, depth = queue.pop(0)
        if depth >= 2:
            continue
        for cpid, comm in children_map.get(cur, ()):
            if cpid in seen:
                continue
            seen.add(cpid)
            if comm.casefold() in _SHELL_NAMES or depth == 1:
                p = _read_proc_cwd(cpid)
                if p is not None and p not in cwds:
                    cwds.append(p)
            queue.append((cpid, depth + 1))
    return cwds[:4]


def _extract_verified_path_from_title(title: str) -> Path | None:
    """Extract an explicitly written directory/file path from a window title ONLY if it exists on disk."""
    home = Path.home()
    # Match explicit absolute or ~/ paths
    for m in re.finditer(r"(?:~|/home/[^\s|—–\-:()]+)(?:/[^\s|—–:()]+)*", str(title or "")):
        raw = m.group(0).rstrip(".,;:")
        try:
            cand = Path(raw).expanduser().resolve()
        except OSError:
            continue
        if cand == home or not cand.is_relative_to(home) or _is_sensitive_dir(cand):
            continue
        if cand.is_file():
            return cand.parent
        if cand.is_dir():
            return cand
    return None


def inspect_git_repo(directory: Path) -> dict[str, Any]:
    """Read-only Git metadata for a verified directory (zero mutations, bounded timeout)."""
    git_bin = "/usr/bin/git"
    if not Path(git_bin).is_file() or not directory.is_dir():
        return {"is_git_repo": False}

    def _run_git(args: list[str], *, timeout: float = 2.0) -> tuple[bool, str]:
        try:
            res = subprocess.run(
                [git_bin, "-C", str(directory), *args],
                capture_output=True, text=True, timeout=timeout,
            )
            return res.returncode == 0, (res.stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            return False, ""

    ok_root, root_out = _run_git(["rev-parse", "--show-toplevel"])
    if not ok_root or not root_out:
        return {"is_git_repo": False}
    repo_root = Path(root_out).resolve()
    if _is_sensitive_dir(repo_root):
        return {"is_git_repo": False}

    _, branch = _run_git(["branch", "--show-current"])
    if not branch:
        _, branch = _run_git(["rev-parse", "--short", "HEAD"])
    _, status_raw = _run_git(["status", "--short", "--branch"])
    status_lines = status_raw.splitlines()
    branch_header = status_lines[0] if status_lines and status_lines[0].startswith("##") else ""
    changed_files = [ln for ln in status_lines[1:] if ln.strip()]
    _, log_raw = _run_git(["log", "-n", "5", "--pretty=format:%h %ad %s", "--date=short"])
    recent_commits = [ln for ln in log_raw.splitlines() if ln.strip()][:5]
    _, diff_stat = _run_git(["diff", "--stat"])
    diff_stat_lines = [ln for ln in diff_stat.splitlines() if ln.strip()][-12:]

    return {
        "is_git_repo": True,
        "repo_root": str(repo_root),
        "repo_name": repo_root.name,
        "branch": branch or "(detached)",
        "branch_tracking": branch_header,
        "dirty": bool(changed_files),
        "changed_count": len(changed_files),
        "changed_files_sample": changed_files[:20],
        "recent_commits": recent_commits,
        "diff_stat_tail": diff_stat_lines,
    }


def list_bounded_dir(directory: Path, *, max_entries: int = 35) -> list[dict[str, Any]]:
    """Bounded non-recursive listing of a verified working directory (never scans entire home)."""
    home = Path.home().resolve()
    try:
        resolved = directory.resolve()
    except OSError:
        return []
    if resolved == home or _is_sensitive_dir(resolved) or not resolved.is_dir():
        return []
    items: list[dict[str, Any]] = []
    try:
        entries = sorted(resolved.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))
    except OSError:
        return []
    for p in entries:
        name = p.name
        if name in _SKIP_LIST_NAMES or name.startswith(".env"):
            continue
        try:
            is_dir = p.is_dir()
            size = 0 if is_dir else int(p.stat().st_size)
        except OSError:
            continue
        items.append({"name": name, "kind": "dir" if is_dir else "file", "size_bytes": size})
        if len(items) >= max_entries:
            break
    return items


class WorkspaceAwarenessService:
    """Combines active window, verified process CWD, directory summary, and Git metadata."""

    def __init__(self, *, desktop_backend=None, file_service=None) -> None:
        self.desktop_backend = desktop_backend
        self.file_service = file_service

    def inspect_workspace(
        self,
        *,
        path: str = "",
        include_git: bool = True,
        include_files: bool = True,
        workspace_root: str = "",
    ) -> dict[str, Any]:
        home = Path.home().resolve()
        focused: dict[str, Any] = {}
        open_windows: list[dict[str, Any]] = []
        if self.desktop_backend is not None:
            try:
                fw = self.desktop_backend.focused_window(fresh=True)
                if fw.get("ok") and isinstance(fw.get("window"), dict):
                    focused = fw["window"]
            except Exception:
                pass
            try:
                lw = self.desktop_backend.list_windows(limit=30)
                if lw.get("ok") and isinstance(lw.get("windows"), list):
                    for w in lw["windows"]:
                        if isinstance(w, dict):
                            open_windows.append({
                                "app_id": str(w.get("app_id") or w.get("wm_class") or ""),
                                "title": str(w.get("title") or "")[:140],
                                "pid": int(w.get("pid") or 0),
                            })
            except Exception:
                pass

        # Resolve verified target directory strictly from legitimate sources (NEVER guess!)
        verified_dir: Path | None = None
        dir_source = ""
        terminal_cwd_verified = False

        # 1) Explicit user/tool path argument
        if path and path.strip():
            try:
                cand = Path(path.strip()).expanduser()
                if not cand.is_absolute() and workspace_root:
                    cand = Path(workspace_root) / cand
                cand = cand.resolve()
                if cand.is_dir() and cand.is_relative_to(home) and cand != home and not _is_sensitive_dir(cand):
                    verified_dir = cand
                    dir_source = "explicit_path"
            except OSError:
                pass

        # 2) Inspect active/open IDE, terminal, or file manager windows (excluding Yaver itself)
        relevant_windows: list[dict[str, Any]] = []
        if focused and "yaver" not in str(focused.get("app_id") or focused.get("wm_class") or "").casefold():
            relevant_windows.append({
                "app_id": str(focused.get("app_id") or focused.get("wm_class") or ""),
                "title": str(focused.get("title") or "")[:140],
                "pid": int(focused.get("pid") or 0),
            })
        for w in open_windows:
            aid = w["app_id"].casefold()
            if "yaver" in aid:
                continue
            if any(k in aid for k in (*_IDE_OR_EDITOR_APPS, *_TERMINAL_APPS, *_FILE_MANAGER_APPS)):
                if not any(r["pid"] == w["pid"] and r["title"] == w["title"] for r in relevant_windows):
                    relevant_windows.append(w)

        detected_contexts: list[dict[str, Any]] = []
        for w in relevant_windows[:6]:
            aid_low = w["app_id"].casefold()
            pid = w["pid"]
            ctx_entry: dict[str, Any] = {
                "app_id": w["app_id"],
                "title": w["title"],
                "pid": pid,
                "cwd": "",
                "cwd_verified": False,
            }
            if any(t in aid_low for t in _TERMINAL_APPS) and pid > 0:
                cwds = _find_child_shell_cwds(pid)
                non_home = [c for c in cwds if c != home and c.is_relative_to(home)]
                picked = non_home[0] if non_home else (cwds[0] if cwds else None)
                if picked is not None:
                    ctx_entry["cwd"] = str(picked)
                    ctx_entry["cwd_verified"] = True
                    terminal_cwd_verified = True
                    if verified_dir is None and picked != home and picked.is_relative_to(home):
                        verified_dir = picked
                        dir_source = f"terminal_proc_cwd:{w['app_id']}"
            else:
                from_title = _extract_verified_path_from_title(w["title"])
                if from_title is not None:
                    ctx_entry["cwd"] = str(from_title)
                    ctx_entry["cwd_verified"] = True
                    if verified_dir is None:
                        verified_dir = from_title
                        dir_source = f"window_title_verified:{w['app_id']}"
                elif pid > 0:
                    pcwd = _read_proc_cwd(pid)
                    if pcwd is not None and pcwd != home and pcwd.is_relative_to(home):
                        ctx_entry["cwd"] = str(pcwd)
                        ctx_entry["cwd_verified"] = True
                        if verified_dir is None:
                            verified_dir = pcwd
                            dir_source = f"app_proc_cwd:{w['app_id']}"
            detected_contexts.append(ctx_entry)

        # 3) Explicit Yaver workspace_root fallback (only when not plain home dir)
        if verified_dir is None and workspace_root:
            try:
                ws = Path(workspace_root).resolve()
                if ws.is_dir() and ws != home and ws.is_relative_to(home) and not _is_sensitive_dir(ws):
                    verified_dir = ws
                    dir_source = "jarvis_workspace_root"
            except OSError:
                pass

        git_info = inspect_git_repo(verified_dir) if (include_git and verified_dir is not None) else {"is_git_repo": False}
        entries = list_bounded_dir(verified_dir) if (include_files and verified_dir is not None) else []

        project_name = ""
        if git_info.get("is_git_repo"):
            project_name = str(git_info.get("repo_name") or "")
        elif verified_dir is not None:
            project_name = verified_dir.name

        if verified_dir is not None:
            git_note = (
                f" · Git: {git_info['branch']} ({git_info['changed_count']} değişiklik)"
                if git_info.get("is_git_repo")
                else ""
            )
            summary = f"Doğrulanan çalışma alanı: {verified_dir} (kaynak: {dir_source}, {len(entries)} öğe{git_note})."
        else:
            summary = (
                "Aktif pencereler incelendi ancak doğrulanabilir bir proje/terminal çalışma dizini bulunamadı "
                "(tahmin yapılmadı)."
            )

        return {
            "ok": True,
            "verified": verified_dir is not None or bool(focused or open_windows),
            "project_name": project_name,
            "working_directory": str(verified_dir) if verified_dir is not None else "",
            "working_directory_verified": verified_dir is not None,
            "directory_source": dir_source,
            "terminal_cwd_verified": terminal_cwd_verified,
            "focused_window": focused,
            "workspace_windows": detected_contexts,
            "git": git_info,
            "entries": entries,
            "summary": summary,
        }

    def register_capabilities(self, registry) -> None:
        registry.register(
            CapabilitySpec(
                name="workspace.inspect",
                title_tr="Aktif çalışma alanını ve projeyi incele",
                description_tr=(
                    "Aktif uygulama/pencere, doğrulanabilir terminal/IDE/dosya yöneticisi çalışma dizini, "
                    "sınırlı klasör içeriği ve salt okunur Git bilgisini (dal, durum, son commit'ler, diff özeti) "
                    "ekran görüntüsü almadan yapısal olarak birleştirir. Doğrulanamayan dizini tahmin etmez."
                ),
                category="files",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "maxLength": 300},
                        "include_git": {"type": "boolean"},
                        "include_files": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_workspace(
                    path=str(p.get("path") or ""),
                    include_git=bool(p.get("include_git", True)),
                    include_files=bool(p.get("include_files", True)),
                    workspace_root=str((ctx or {}).get("workspace_root") or ""),
                ),
                source="workspace",
            )
        )
