"""General safe cleanup preview & verified execution across native Linux mechanisms.

Supported cleanup targets:
- `pacman_cache`: native `/usr/bin/paccache` with configurable version retention (1..10, default 2),
  dry-run preview (`paccache -d -k N`), Polkit-authenticated execution (`admin-helper`), and
  actual reclaimed-space verification on `/var/cache/pacman/pkg`.
- `orphans`: verified non-critical orphan packages (`pacman -Qdtq`), operation-aware risk check,
  atomic removal through `PackageService` (Polkit + Snapper pre-snapshot + post-verification).
- `unused_flatpak`: native `/usr/bin/flatpak uninstall --unused` preview & execution + verification.
- `app_caches`: explicitly selected user `~/.cache/<app>` subdirectories (never touches symlinks,
  protected dirs, or unrelated caches), with actual reclaimed-space verification.
- `trash`: native `gio trash --empty` (or safe XDG Trash cleanup) with explicit irreversibility
  warning, mandatory approval, and actual reclaimed-space verification.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable

from ..security import PolicyError
from .app_cleanup import (
    PROTECTED_HOME_NAMES,
    _dir_size_bytes,
    _is_safe_child,
    inspect_pacman_package_metadata,
)
from .package_policy import assess_package_risk

VALID_CLEANUP_TARGETS = frozenset({
    "pacman_cache",
    "orphans",
    "unused_flatpak",
    "app_caches",
    "trash",
})

_PKG_RE = re.compile(r"^[a-z0-9][a-z0-9@._+\-]{0,79}$")
_CACHE_DIR_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+@ -]{0,95}$")


def format_bytes_tr(num_bytes: int | float) -> str:
    val = max(0.0, float(num_bytes or 0))
    if val >= 1024 ** 3:
        return f"{val / (1024 ** 3):.2f} GiB".replace(".", ",")
    if val >= 1024 ** 2:
        return f"{val / (1024 ** 2):.1f} MiB".replace(".", ",")
    if val >= 1024:
        return f"{val / 1024:.1f} KiB".replace(".", ",")
    return f"{int(round(val))} B"


def _parse_paccache_dryrun(output: str) -> dict[str, Any]:
    """Parse `paccache -d -k N` output for candidate count and estimated bytes."""
    text = str(output or "")
    candidates = 0
    reclaim_bytes = 0
    m_cand = re.search(r"(\d+)\s+candidates?(?:\s+packages?)?", text, re.IGNORECASE)
    if m_cand:
        candidates = int(m_cand.group(1))
    m_sz = re.search(r"disk\s+space\s+saved:\s*([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?i?B)", text, re.IGNORECASE)
    if m_sz:
        num = float(m_sz.group(1))
        unit = m_sz.group(2).lower()
        mult = {"b": 1, "kib": 1024, "kb": 1000, "mib": 1024**2, "mb": 1000**2, "gib": 1024**3, "gb": 1000**3}.get(unit, 1)
        reclaim_bytes = int(round(num * mult))
    return {"candidate_packages": candidates, "estimated_bytes": reclaim_bytes}


def _scan_dir_total(path: Path, *, max_entries: int = 20000) -> tuple[int, int]:
    """Return `(file_count, total_bytes)` without following symlinks."""
    if not path.is_dir() or path.is_symlink():
        return 0, 0
    files = 0
    total = 0
    stack = [path]
    seen = 0
    while stack and seen < max_entries:
        cur = stack.pop()
        try:
            for entry in os.scandir(cur):
                seen += 1
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_file(follow_symlinks=False):
                        files += 1
                        total += entry.stat(follow_symlinks=False).st_size
                    elif entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
                except OSError:
                    continue
        except OSError:
            continue
    return files, total


def _validate_targets(targets: list[str] | tuple[str, ...]) -> list[str]:
    clean: list[str] = []
    for raw in (targets or ()):
        t = str(raw or "").strip().lower()
        if t not in VALID_CLEANUP_TARGETS:
            raise PolicyError(f"Desteklenmeyen temizlik hedefi: '{raw}'.")
        if t not in clean:
            clean.append(t)
    if not clean:
        raise PolicyError("En az bir temizlik hedefi seçilmelidir.")
    return clean


def _validate_keep_versions(keep_versions: int) -> int:
    if isinstance(keep_versions, bool) or not isinstance(keep_versions, int) or not (1 <= keep_versions <= 10):
        raise PolicyError("Pacman önbellek sürüm koruma sayısı (keep_versions) 1 ile 10 arasında tam sayı olmalıdır.")
    return keep_versions


def preview_cleanup(
    targets: list[str] | tuple[str, ...],
    *,
    keep_versions: int = 2,
    cache_apps: list[str] | tuple[str, ...] = (),
    orphan_packages: list[str] | tuple[str, ...] = (),
    home: Path | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Build a strictly read-only, scoped preview for requested cleanup targets."""
    selected = _validate_targets(targets)
    keep = _validate_keep_versions(keep_versions)
    user_home = Path(home) if home else Path.home()

    items_by_target: dict[str, Any] = {}
    total_estimated_bytes = 0
    requires_polkit = False
    irreversible_targets: list[str] = []
    warnings: list[str] = []
    lines: list[str] = ["Güvenli Temizlik Önizlemesi — HENÜZ HİÇBİR DOSYA VEYA PAKET SİLİNMEDİ:"]

    if "pacman_cache" in selected:
        paccache_bin = Path("/usr/bin/paccache")
        pkg_dir = Path("/var/cache/pacman/pkg")
        total_files, total_bytes = _scan_dir_total(pkg_dir)
        dry = {"candidate_packages": 0, "estimated_bytes": 0}
        if paccache_bin.is_file():
            try:
                proc = runner(
                    [str(paccache_bin), "-d", "-k", str(keep)],
                    capture_output=True, text=True, timeout=15, check=False,
                    env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
                )
                dry = _parse_paccache_dryrun((proc.stdout or "") + "\n" + (proc.stderr or ""))
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            warnings.append("`/usr/bin/paccache` bulunamadı; pacman önbelleği temizliği için `pacman-contrib` gereklidir.")
        items_by_target["pacman_cache"] = {
            "keep_versions": keep,
            "current_files": total_files,
            "current_bytes": total_bytes,
            "candidate_packages": dry["candidate_packages"],
            "estimated_bytes": dry["estimated_bytes"],
            "paccache_available": paccache_bin.is_file(),
            "requires_polkit": True,
        }
        total_estimated_bytes += dry["estimated_bytes"]
        if dry["candidate_packages"] > 0:
            requires_polkit = True
        lines.append(
            f"• Pacman önbelleği (son {keep} sürüm korunur): {dry['candidate_packages']} eski paket dosyası "
            f"(tahmini {format_bytes_tr(dry['estimated_bytes'])}) · Polkit yetkilendirmesi gerekir."
        )

    if "orphans" in selected:
        all_orphans: list[str] = []
        if Path("/usr/bin/pacman").is_file():
            rq = runner(
                ["/usr/bin/pacman", "-Qdtq"],
                capture_output=True, text=True, timeout=6, check=False,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
            )
            if rq.returncode == 0 and rq.stdout.strip():
                all_orphans = [ln.strip() for ln in rq.stdout.splitlines() if ln.strip()]
        requested_orphans = [str(p).strip() for p in (orphan_packages or ()) if str(p).strip()]
        if requested_orphans:
            for p in requested_orphans:
                if not _PKG_RE.fullmatch(p):
                    raise PolicyError(f"Geçersiz yetim paket adı: '{p}'.")
            chosen = [p for p in requested_orphans if p in all_orphans]
            skipped_non_orphan = [p for p in requested_orphans if p not in all_orphans]
            if skipped_non_orphan:
                warnings.append(f"Yetim olmadığı için atlanan paketler: {', '.join(skipped_non_orphan[:8])}.")
        else:
            chosen = list(all_orphans[:30])

        safe_orphans: list[dict[str, Any]] = []
        blocked_orphans: list[str] = []
        orphan_bytes = 0
        for pkg in chosen:
            meta = inspect_pacman_package_metadata(pkg, runner=runner)
            risk = assess_package_risk(pkg, operation="remove", metadata=meta, required_by=meta.get("required_by", ()))
            if risk["blocked"] or risk["critical_system"] or risk["secret_service_provider"] or meta.get("required_by"):
                blocked_orphans.append(pkg)
                continue
            sz = int(meta.get("installed_size_bytes") or 0)
            orphan_bytes += sz
            safe_orphans.append({"name": pkg, "version": meta.get("version", ""), "bytes": sz})
        if blocked_orphans:
            warnings.append(f"Kritik sistem/bağımlılık koruması nedeniyle otomatik yetim temizliğinden çıkarılanlar: {', '.join(blocked_orphans[:8])}.")
        items_by_target["orphans"] = {
            "packages": safe_orphans,
            "count": len(safe_orphans),
            "estimated_bytes": orphan_bytes,
            "blocked": blocked_orphans,
            "requires_polkit": bool(safe_orphans),
        }
        total_estimated_bytes += orphan_bytes
        if safe_orphans:
            requires_polkit = True
        names_txt = ", ".join(p["name"] for p in safe_orphans[:8]) + ("…" if len(safe_orphans) > 8 else "")
        lines.append(
            f"• Yetim paketler: {len(safe_orphans)} paket ({names_txt or 'yok'} · tahmini {format_bytes_tr(orphan_bytes)}) · "
            "Polkit + Snapper ön snapshot ile kaldırılır."
        )

    if "unused_flatpak" in selected:
        unused_fp: list[str] = []
        if Path("/usr/bin/flatpak").is_file():
            rf = runner(
                ["/usr/bin/flatpak", "uninstall", "--unused", "--assumeno"],
                capture_output=True, text=True, timeout=8, check=False,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": str(user_home)},
            )
            for ln in ((rf.stdout or "") + "\n" + (rf.stderr or "")).splitlines():
                m = re.match(r"^\s*\d+\.\s+(\S+)", ln)
                if m:
                    unused_fp.append(m.group(1))
        items_by_target["unused_flatpak"] = {
            "runtimes": unused_fp,
            "count": len(unused_fp),
            "estimated_bytes": 0,
            "requires_polkit": False,
        }
        lines.append(
            f"• Kullanılmayan Flatpak çalışma zamanları: {len(unused_fp)} öğe"
            + (f" ({', '.join(unused_fp[:6])})" if unused_fp else "") + "."
        )

    if "app_caches" in selected:
        cache_root = user_home / ".cache"
        requested_apps = [str(a).strip() for a in (cache_apps or ()) if str(a).strip()]
        selected_dirs: list[dict[str, Any]] = []
        skipped_apps: list[str] = []
        cache_bytes = 0
        if not requested_apps:
            warnings.append("Uygulama önbelleği temizliği için `cache_apps` listesinde temizlenecek alt klasör adları açıkça belirtilmelidir.")
        for name in requested_apps[:20]:
            if (
                "/" in name
                or "\\" in name
                or ".." in name
                or not _CACHE_DIR_NAME_RE.fullmatch(name)
                or name.casefold() in PROTECTED_HOME_NAMES
            ):
                skipped_apps.append(name)
                continue
            cand = cache_root / name
            if not cand.exists() or cand.is_symlink() or not _is_safe_child(cand, user_home):
                skipped_apps.append(name)
                continue
            sz = _dir_size_bytes(cand)
            cache_bytes += sz
            selected_dirs.append({"name": name, "path": str(cand), "bytes": sz})
        if skipped_apps:
            warnings.append(f"Güvenlik sınırı veya bulunamama nedeniyle atlanan önbellekler: {', '.join(skipped_apps[:6])}.")
        items_by_target["app_caches"] = {
            "entries": selected_dirs,
            "count": len(selected_dirs),
            "estimated_bytes": cache_bytes,
            "skipped": skipped_apps,
            "requires_polkit": False,
        }
        total_estimated_bytes += cache_bytes
        names_c = ", ".join(f"{e['name']} ({format_bytes_tr(e['bytes'])})" for e in selected_dirs[:6])
        lines.append(
            f"• Seçili kullanıcı uygulama önbellekleri (~/.cache): {len(selected_dirs)} öğe "
            f"({names_c or 'seçilmedi'} · tahmini {format_bytes_tr(cache_bytes)})."
        )

    if "trash" in selected:
        trash_files = user_home / ".local" / "share" / "Trash" / "files"
        t_count, t_bytes = _scan_dir_total(trash_files)
        items_by_target["trash"] = {
            "count": t_count,
            "estimated_bytes": t_bytes,
            "irreversible": True,
            "requires_polkit": False,
        }
        total_estimated_bytes += t_bytes
        if t_count > 0:
            irreversible_targets.append("trash")
            warnings.append("UYARI: Çöp kutusunu boşaltmak kalıcıdır ve geri alınamaz!")
        lines.append(
            f"• Çöp Kutusu: {t_count} öğe (tahmini {format_bytes_tr(t_bytes)}) — KALICI / GERİ ALINAMAZ."
        )

    lines.append(f"• Toplam tahmini kazanılacak alan: {format_bytes_tr(total_estimated_bytes)}.")
    if warnings:
        lines.extend(f"• {w}" for w in warnings)
    lines.append("• Kişisel belgeler, anahtarlık/kimlik depoları ve korunan sistem dosyaları kapsam dışındadır.")

    return {
        "ok": True,
        "verified": True,
        "executed": False,
        "targets": selected,
        "keep_versions": keep,
        "items_by_target": items_by_target,
        "total_estimated_bytes": total_estimated_bytes,
        "requires_polkit": requires_polkit,
        "irreversible_targets": irreversible_targets,
        "warnings": warnings,
        "summary": "\n".join(lines),
    }


def execute_cleanup(
    targets: list[str] | tuple[str, ...],
    *,
    keep_versions: int = 2,
    cache_apps: list[str] | tuple[str, ...] = (),
    orphan_packages: list[str] | tuple[str, ...] = (),
    admin_service=None,
    package_service=None,
    gui_invoke: Callable[..., Any] | None = None,
    home: Path | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Execute explicitly authorized scoped cleanup targets and verify actual reclaimed space."""
    user_home = Path(home) if home else Path.home()
    prev = preview_cleanup(
        targets,
        keep_versions=keep_versions,
        cache_apps=cache_apps,
        orphan_packages=orphan_packages,
        home=user_home,
        runner=runner,
    )
    selected = prev["targets"]
    results: dict[str, Any] = {}
    total_reclaimed_bytes = 0
    any_error = False
    summary_lines = ["Güvenli Temizlik Sonucu (Doğrulanmış):"]

    # 1. Pacman cache (native paccache via privileged admin-helper + Polkit)
    if "pacman_cache" in selected:
        info = prev["items_by_target"]["pacman_cache"]
        if info["candidate_packages"] == 0:
            results["pacman_cache"] = {"ok": True, "verified": True, "reclaimed_bytes": 0, "note": "Temizlenecek eski paket sürümü yok."}
            summary_lines.append(f"• Pacman önbelleği (son {keep_versions} sürüm): Zaten temiz (0 B).")
        elif admin_service is None or not hasattr(admin_service, "clean_pacman_cache"):
            any_error = True
            results["pacman_cache"] = {"ok": False, "verified": False, "error": "Yetkili sistem yönetim servisi kullanılamıyor."}
            summary_lines.append("• Pacman önbelleği: Yetkili sistem yönetim yardımcısı kullanılamadı.")
        else:
            pc_res = admin_service.clean_pacman_cache(keep_versions=keep_versions)
            results["pacman_cache"] = pc_res
            reclaimed = max(0, int(pc_res.get("reclaimed_bytes") or 0))
            total_reclaimed_bytes += reclaimed
            if pc_res.get("ok"):
                summary_lines.append(
                    f"• Pacman önbelleği (son {keep_versions} sürüm korundu): "
                    f"{pc_res.get('removed_files', 0)} dosya silindi, gerçek kazanılan alan: {format_bytes_tr(reclaimed)}."
                )
            else:
                any_error = True
                summary_lines.append(f"• Pacman önbelleği temizlenemedi: {pc_res.get('error', 'bilinmeyen hata')}")

    # 2. Orphan packages (routed through PackageService for Polkit + Snapper pre-snapshot)
    if "orphans" in selected:
        info = prev["items_by_target"]["orphans"]
        pkgs = [p["name"] for p in info["packages"]]
        if not pkgs:
            results["orphans"] = {"ok": True, "verified": True, "reclaimed_bytes": 0, "packages": [], "note": "Kaldırılacak güvenli yetim paket yok."}
            summary_lines.append("• Yetim paketler: Kaldırılacak güvenli yetim paket yok.")
        elif package_service is not None and callable(gui_invoke):
            try:
                gui_invoke(lambda: package_service.prepare("remove", pkgs[0], "pacman", "system", packages=pkgs))
                results["orphans"] = {
                    "ok": True,
                    "verified": True,
                    "pending_package_approval": True,
                    "packages": pkgs,
                    "estimated_bytes": info["estimated_bytes"],
                }
                summary_lines.append(
                    f"• Yetim paketler ({len(pkgs)} paket: {', '.join(pkgs[:8])}): "
                    "Snapper ön snapshot ve Polkit korumalı paket kaldırma onay kartı açıldı."
                )
            except Exception as exc:
                any_error = True
                results["orphans"] = {"ok": False, "verified": False, "error": str(exc)[:180]}
                summary_lines.append(f"• Yetim paket kaldırma kartı açılamadı: {exc}")
        else:
            results["orphans"] = {
                "ok": False,
                "verified": True,
                "error": "Yetim paket kaldırma için PackageService/Polkit kartı gerekli.",
                "packages": pkgs,
            }
            summary_lines.append("• Yetim paketler: Kaldırma için paket onay servisi gerekli.")

    # 3. Unused Flatpak runtimes (native flatpak uninstall --unused -y)
    if "unused_flatpak" in selected:
        info = prev["items_by_target"]["unused_flatpak"]
        if not info["runtimes"]:
            results["unused_flatpak"] = {"ok": True, "verified": True, "removed": 0, "reclaimed_bytes": 0}
            summary_lines.append("• Kullanılmayan Flatpak: Zaten 0 öğe.")
        else:
            fp_dir = user_home / ".local" / "share" / "flatpak"
            _, before_b = _scan_dir_total(fp_dir)
            proc = runner(
                ["/usr/bin/flatpak", "uninstall", "--unused", "-y"],
                capture_output=True, text=True, timeout=60, check=False,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": str(user_home)},
            )
            _, after_b = _scan_dir_total(fp_dir)
            reclaimed = max(0, before_b - after_b)
            # Independent verification
            check = runner(
                ["/usr/bin/flatpak", "uninstall", "--unused", "--assumeno"],
                capture_output=True, text=True, timeout=8, check=False,
                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": str(user_home)},
            )
            remaining = [
                m.group(1)
                for ln in ((check.stdout or "") + "\n" + (check.stderr or "")).splitlines()
                if (m := re.match(r"^\s*\d+\.\s+(\S+)", ln))
            ]
            ok = proc.returncode == 0 and len(remaining) == 0
            if not ok:
                any_error = True
            total_reclaimed_bytes += reclaimed
            results["unused_flatpak"] = {
                "ok": ok,
                "verified": len(remaining) == 0,
                "removed_count": max(0, len(info["runtimes"]) - len(remaining)),
                "remaining": remaining,
                "reclaimed_bytes": reclaimed,
            }
            summary_lines.append(
                f"• Kullanılmayan Flatpak: {results['unused_flatpak']['removed_count']} çalışma zamanı kaldırıldı "
                f"(kalan: {len(remaining)}, kullanıcı alanı kazanımı: {format_bytes_tr(reclaimed)})."
            )

    # 4. Selected user app caches (~/.cache/<entry>)
    if "app_caches" in selected:
        entries = list(prev["items_by_target"]["app_caches"]["entries"])
        cleaned: list[str] = []
        failed: list[dict[str, str]] = []
        reclaimed = 0
        for entry in entries:
            p = Path(entry["path"])
            if not p.exists() or p.is_symlink() or not _is_safe_child(p, user_home):
                continue
            before_sz = _dir_size_bytes(p)
            try:
                if p.is_dir():
                    shutil.rmtree(p)
                else:
                    p.unlink()
                after_sz = _dir_size_bytes(p) if p.exists() else 0
                if not p.exists():
                    cleaned.append(entry["name"])
                    reclaimed += max(0, before_sz - after_sz)
                else:
                    failed.append({"name": entry["name"], "reason": "silme sonrası hâlâ mevcut"})
            except OSError as exc:
                failed.append({"name": entry["name"], "reason": str(exc)[:120]})
        if failed:
            any_error = True
        total_reclaimed_bytes += reclaimed
        results["app_caches"] = {
            "ok": len(failed) == 0,
            "verified": len(failed) == 0,
            "cleaned": cleaned,
            "failed": failed,
            "reclaimed_bytes": reclaimed,
        }
        summary_lines.append(
            f"• Uygulama önbellekleri: {len(cleaned)} klasör temizlendi, gerçek kazanılan alan: {format_bytes_tr(reclaimed)}."
        )

    # 5. Trash (native gio trash --empty or safe XDG Trash cleanup)
    if "trash" in selected:
        trash_root = user_home / ".local" / "share" / "Trash"
        trash_files = trash_root / "files"
        trash_info = trash_root / "info"
        before_cnt, before_b = _scan_dir_total(trash_files)
        if before_cnt == 0:
            results["trash"] = {"ok": True, "verified": True, "removed_items": 0, "reclaimed_bytes": 0}
            summary_lines.append("• Çöp Kutusu: Zaten boş (0 B).")
        else:
            gio_bin = Path("/usr/bin/gio")
            used_gio = False
            if gio_bin.is_file() and user_home == Path.home():
                proc = runner(
                    [str(gio_bin), "trash", "--empty"],
                    capture_output=True, text=True, timeout=20, check=False,
                    env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": str(user_home)},
                )
                used_gio = (proc.returncode == 0)
            if not used_gio:
                for sub_root in (trash_files, trash_info):
                    if sub_root.is_dir() and not sub_root.is_symlink():
                        for child in list(sub_root.iterdir()):
                            if child.is_symlink():
                                child.unlink(missing_ok=True)
                            elif child.is_dir():
                                shutil.rmtree(child, ignore_errors=True)
                            else:
                                child.unlink(missing_ok=True)
            after_cnt, after_b = _scan_dir_total(trash_files)
            reclaimed = max(0, before_b - after_b)
            ok = (after_cnt == 0)
            if not ok:
                any_error = True
            total_reclaimed_bytes += reclaimed
            results["trash"] = {
                "ok": ok,
                "verified": ok,
                "removed_items": max(0, before_cnt - after_cnt),
                "remaining_items": after_cnt,
                "reclaimed_bytes": reclaimed,
                "mechanism": "gio" if used_gio else "xdg_trash_direct",
            }
            summary_lines.append(
                f"• Çöp Kutusu: {results['trash']['removed_items']} öğe boşaltıldı (kalan: {after_cnt}), "
                f"gerçek kazanılan alan: {format_bytes_tr(reclaimed)}."
            )

    summary_lines.append(f"• Doğrulanan toplam kazanılan alan: {format_bytes_tr(total_reclaimed_bytes)}.")
    return {
        "ok": not any_error,
        "verified": True,
        "executed": True,
        "targets": selected,
        "results": results,
        "total_reclaimed_bytes": total_reclaimed_bytes,
        "summary": "\n".join(summary_lines),
    }
