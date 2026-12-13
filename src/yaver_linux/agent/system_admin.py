"""Controlled Linux system administration service (Owner-approved Phase 4 architecture).

Connects Yaver's CapabilityRegistry, PermissionGate, and QML approval flow to:
1. Unprivileged read-only live inspection (`admin.inspect_state`, `admin.list_operations`).
2. Reversible user-scope / session administration (`admin.power_profile`, user `systemd`,
   non-sensitive user-owned file permissions) executable directly in Root mode with
   pre-state backup, verification, audit trail, and one-step rollback.
3. Privileged system-scope administration (`admin.manage_service`, `admin.apply_dropin`,
   `admin.set_sysctl`, `admin.set_permissions`, `admin.rollback`) through the closed-schema
   Polkit helper `/usr/lib/yaver-linux/admin-helper` (`org.yaverlinux.yonetim`, `auth_admin`,
   no `auth_admin_keep`, zero unrestricted shell).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time
from typing import Any, Callable
import uuid

from ..actions.admin_policy import (
    AdminError,
    POWER_PROFILES,
    admin_plan_digest,
    apply_admin_operation,
    is_critical_unit,
    make_unified_diff,
    validate_dropin_content,
    validate_dropin_target,
    validate_permission_target,
    validate_service_action,
    validate_sysctl_key,
    validate_sysctl_value,
    validate_unit_name,
)
from ..security import PolicyError
from .contracts import CapabilitySpec, RiskLevel
from .registry import CapabilityRegistry


class SystemAdminService:
    """Preview-first, backup-backed, verified, auditable system administration."""

    def __init__(
        self,
        *,
        audit_dir: Path | None = None,
        helper_path: Path | None = None,
        root_prefix: Path | None = None,
        runner: Callable[..., Any] | None = None,
    ) -> None:
        self._audit_dir = Path(audit_dir) if audit_dir else (Path.home() / ".local" / "state" / "yaver-linux" / "admin")
        self._helper_path = Path(helper_path) if helper_path else Path("/usr/lib/yaver-linux/admin-helper")
        # Isolated rootfs prefix ONLY for test harnesses; NEVER exposed as a model parameter.
        self._root_prefix = Path(root_prefix) if root_prefix else None
        self._runner = runner or subprocess.run
        self._lock = threading.RLock()

    def _user_backup_dir(self) -> Path:
        d = self._audit_dir / "backups"
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        return d

    def _audit_log_path(self) -> Path:
        self._audit_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        return self._audit_dir / "audit.jsonl"

    def _record_audit(self, entry: dict[str, Any]) -> None:
        with self._lock:
            path = self._audit_log_path()
            rec = dict(entry)
            rec.setdefault("recorded_at", time.strftime("%Y-%m-%dT%H:%M:%S%z"))
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def list_operations(self, *, limit: int = 20) -> dict[str, Any]:
        """Read-only list of recent administration operations and rollback IDs."""
        lim = max(1, min(50, int(limit or 20)))
        path = self._audit_log_path()
        items: list[dict[str, Any]] = []
        if path.is_file():
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                for ln in reversed(lines[-200:]):
                    if not ln.strip():
                        continue
                    try:
                        obj = json.loads(ln)
                        if isinstance(obj, dict):
                            items.append(obj)
                            if len(items) >= lim:
                                break
                    except ValueError:
                        continue
            except OSError:
                pass
        lines_tr = [f"Sistem yönetimi denetim kayıtları ({len(items)} kayıt):"]
        for it in items[:10]:
            lines_tr.append(
                f"• [{it.get('op_id', '?')}] {it.get('op', '?')} · hedef: {it.get('target', '-')} "
                f"· durum: {'doğrulandı' if it.get('verified') else ('başarılı' if it.get('ok') else 'başarısız')}"
                + (" (geri alınabilir)" if it.get("rollback_available") else "")
            )
        if not items:
            lines_tr.append("• Henüz kaydedilmiş sistem yönetimi işlemi yok.")
        return {
            "ok": True,
            "verified": True,
            "count": len(items),
            "operations": items,
            "summary": "\n".join(lines_tr),
        }

    def _helper_trusted(self) -> tuple[bool, str]:
        p = self._helper_path
        if not p.is_file() or not os.access(p, os.X_OK):
            return False, f"Yetkili yönetim yardımcısı kurulu değil ({p})."
        try:
            for node in (p.resolve(), *p.resolve().parents):
                info = node.stat()
                if info.st_uid != 0 or info.st_mode & 0o022:
                    return False, "Yetkili yönetim yardımcısı root sahipli ve yazma korumalı konumda değil."
        except OSError as exc:
            return False, f"Yardımcı doğrulama hatası: {exc}"
        return True, "ok"

    def _invoke_privileged(self, plan: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a privileged admin plan via isolated rootfs (tests) or `/usr/bin/pkexec admin-helper`."""
        if self._root_prefix is not None:
            return apply_admin_operation(
                plan,
                root_prefix=self._root_prefix,
                runner=self._runner,
                backup_base=self._user_backup_dir(),
            )
        ok_helper, helper_msg = self._helper_trusted()
        if not ok_helper:
            return {
                "ok": False,
                "verified": False,
                "executed": False,
                "helper_installed": False,
                "requires_helper_install": True,
                "error": helper_msg,
                "summary": (
                    f"{helper_msg} Ayrıcalıklı sistem değişikliği için güvenlik gereği serbest root kabuğu açılmaz; "
                    "sahip onayıyla `tools/build_admin_helper.py` ve `tools/install_admin_helper.py` kurulduktan "
                    "sonra bu işlem doğrudan Polkit üzerinden yürütülebilir."
                ),
            }
        envelope = {
            "plan": plan,
            "digest": admin_plan_digest(plan),
            "issued": time.time(),
            "nonce": uuid.uuid4().hex,
        }
        env = {k: os.environ[k] for k in ("HOME", "LANG", "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XAUTHORITY") if k in os.environ}
        env["PATH"] = "/usr/bin:/bin"
        try:
            proc = self._runner(
                ["/usr/bin/pkexec", str(self._helper_path)],
                input=json.dumps(envelope, ensure_ascii=False) + "\n",
                capture_output=True,
                text=True,
                timeout=90,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "verified": False, "error": "Polkit yetkilendirme veya işlem zaman aşımına uğradı."}
        if proc.returncode == 126 or proc.returncode == 127:
            return {
                "ok": False,
                "verified": False,
                "cancelled": True,
                "error": "Yönetici yetkilendirmesi (Polkit) reddedildi veya iptal edildi; sistemde değişiklik yapılmadı.",
            }
        raw_out = (proc.stdout or "").strip().splitlines()
        if raw_out:
            try:
                parsed = json.loads(raw_out[-1])
                if isinstance(parsed, dict):
                    return parsed
            except ValueError:
                pass
        return {
            "ok": False,
            "verified": False,
            "error": "Yetkili yönetim yardımcısı geçerli sonuç döndürmedi; sistem durumunu yeniden denetle.",
        }

    # ---- 1. Read-Only Live State Inspection (ALWAYS inspect before proposing mutations!) ----

    def inspect_state(
        self,
        *,
        kind: str = "summary",
        target: str = "",
        scope: str = "system",
    ) -> dict[str, Any]:
        """Read-only live state inspection for power profiles, systemd units, sysctl keys, drop-ins, or permissions."""
        k = str(kind or "summary").strip().lower()
        t = str(target or "").strip()
        sc = str(scope or "system").strip().lower()

        if k == "power":
            active = ""
            available: list[str] = []
            if Path("/usr/bin/powerprofilesctl").is_file():
                p_get = self._runner(["/usr/bin/powerprofilesctl", "get"], capture_output=True, text=True, timeout=5, check=False)
                if p_get.returncode == 0:
                    active = p_get.stdout.strip()
                p_list = self._runner(["/usr/bin/powerprofilesctl", "list"], capture_output=True, text=True, timeout=5, check=False)
                if p_list.returncode == 0:
                    for ln in p_list.stdout.splitlines():
                        m = ln.strip().lstrip("*").strip()
                        if m.endswith(":"):
                            prof = m[:-1].strip()
                            if prof in POWER_PROFILES:
                                available.append(prof)
            gov_path = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
            governor = gov_path.read_text(encoding="utf-8", errors="replace").strip() if gov_path.is_file() else ""
            return {
                "ok": True,
                "verified": True,
                "kind": "power",
                "active_profile": active,
                "available_profiles": available,
                "cpu_governor": governor,
                "summary": (
                    f"Güç profili: {active or 'okunamadı'}"
                    + (f" (kullanılabilir: {', '.join(available)})" if available else "")
                    + (f" · CPU yöneticisi: {governor}" if governor else "")
                ),
            }

        if k == "service":
            unit = validate_unit_name(t)
            base_cmd = ["/usr/bin/systemctl"] + (["--user"] if sc == "user" else [])
            p = self._runner(
                [*base_cmd, "show", unit, "--property=LoadState,ActiveState,SubState,UnitFileState,FragmentPath,DropInPaths"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            props: dict[str, str] = {}
            for ln in (p.stdout or "").splitlines():
                if "=" in ln:
                    pk, pv = ln.split("=", 1)
                    props[pk.strip()] = pv.strip()
            return {
                "ok": True,
                "verified": True,
                "kind": "service",
                "unit": unit,
                "scope": sc,
                "critical": is_critical_unit(unit),
                "properties": props,
                "summary": (
                    f"Servis {unit} ({sc}): aktif={props.get('ActiveState', '?')} ({props.get('SubState', '?')}), "
                    f"başlangıç={props.get('UnitFileState', '?')}"
                    + (" · KRİTİK ÇEKİRDEK BİRİM (R3)" if is_critical_unit(unit) else "")
                ),
            }

        if k == "sysctl":
            key = validate_sysctl_key(t)
            base = self._root_prefix or Path("/")
            proc_node = base / "proc/sys" / key.replace(".", "/")
            val = proc_node.read_text(encoding="utf-8", errors="replace").strip() if proc_node.exists() else ""
            return {
                "ok": bool(proc_node.exists()),
                "verified": True,
                "kind": "sysctl",
                "key": key,
                "value": val,
                "exists": proc_node.exists(),
                "summary": f"sysctl {key} = {val}" if proc_node.exists() else f"sysctl parametresi bulunamadı: {key}",
            }

        if k == "permissions":
            spec = validate_permission_target(t, mode_octal="0644")
            base = self._root_prefix or Path("/")
            p = (base / spec["path"].lstrip("/")) if self._root_prefix else Path(spec["path"])
            if not p.exists():
                return {"ok": False, "verified": True, "kind": "permissions", "path": spec["path"], "error": "Yol bulunamadı."}
            st = p.lstat()
            mode_s = f"{stat.S_IMODE(st.st_mode):04o}"
            return {
                "ok": True,
                "verified": True,
                "kind": "permissions",
                "path": spec["path"],
                "mode_octal": mode_s,
                "uid": st.st_uid,
                "gid": st.st_gid,
                "is_dir": stat.S_ISDIR(st.st_mode),
                "summary": f"{spec['path']}: izin={mode_s}, uid={st.st_uid}, gid={st.st_gid}",
            }

        # Default summary: helper status + power + managed drop-ins
        helper_ok, helper_note = self._helper_trusted()
        power = self.inspect_state(kind="power")
        base = self._root_prefix or Path("/")
        managed_dropins: list[str] = []
        for pattern_dir, glob_pat in (
            ("etc/sysctl.d", "90-yaver-*.conf"),
            ("etc/udev/rules.d", "90-yaver-*.rules"),
            ("etc/modprobe.d", "90-yaver-*.conf"),
        ):
            d = base / pattern_dir
            if d.is_dir():
                for f in sorted(d.glob(glob_pat)):
                    managed_dropins.append("/" + str(f.relative_to(base)))
        return {
            "ok": True,
            "verified": True,
            "kind": "summary",
            "helper_installed": helper_ok,
            "helper_note": helper_note,
            "power": power,
            "managed_dropins": managed_dropins,
            "summary": (
                f"Sistem yönetimi durumu: {power['summary']} · "
                f"Yetkili yardımcı: {'kurulu' if helper_ok else 'kurulu değil (yalnız kullanıcı kapsamı/önizleme etkin)'} · "
                f"Yaver drop-in dosyaları: {len(managed_dropins)}"
            ),
        }

    # ---- 2. Reversible Power Profile Management (Routine safe in Root mode) ----

    def set_power_profile(self, profile: str) -> dict[str, Any]:
        """Switch desktop power profile safely via powerprofilesctl with backup & rollback."""
        target = str(profile or "").strip().lower()
        if target not in POWER_PROFILES:
            raise PolicyError(f"Desteklenmeyen güç profili: '{profile}'. Geçerli değerler: power-saver, balanced, performance.")
        if not Path("/usr/bin/powerprofilesctl").is_file():
            return {"ok": False, "verified": False, "error": "Sistemde `powerprofilesctl` bulunamadı."}

        before = self.inspect_state(kind="power")
        prev = str(before.get("active_profile") or "")
        if prev == target:
            return {
                "ok": True,
                "verified": True,
                "changed": False,
                "previous_profile": prev,
                "active_profile": target,
                "summary": f"Güç profili zaten '{target}' olarak ayarlı; değişiklik gerekmedi.",
            }

        op_id = f"pwr-{uuid.uuid4().hex[:10]}"
        bdir = self._user_backup_dir() / op_id
        bdir.mkdir(parents=True, exist_ok=True, mode=0o700)
        manifest = {
            "op_id": op_id,
            "op": "power_profile",
            "previous_profile": prev,
            "new_profile": target,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        (bdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        proc = self._runner(["/usr/bin/powerprofilesctl", "set", target], capture_output=True, text=True, timeout=8, check=False)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip()[:240]
            return {"ok": False, "verified": False, "error": f"Güç profili değiştirilemedi: {err or 'bilinmeyen hata'}"}

        after = self.inspect_state(kind="power")
        observed = str(after.get("active_profile") or "")
        verified = observed == target
        result = {
            "ok": verified,
            "verified": verified,
            "changed": True,
            "op_id": op_id,
            "previous_profile": prev,
            "active_profile": observed,
            "rollback_available": bool(prev),
            "summary": (
                f"Güç profili '{prev or 'bilinmiyor'}' → '{observed}' olarak değiştirildi ve doğrulandı "
                f"(işlem kimliği: {op_id}; geri almak için `admin.rollback` kullanılabilir)."
            ),
        }
        self._record_audit({
            "op_id": op_id,
            "op": "power_profile",
            "target": f"{prev} -> {observed}",
            "scope": "user",
            "ok": verified,
            "verified": verified,
            "rollback_available": bool(prev),
        })
        return result

    # ---- 3. Systemd Service Management ----

    def manage_service(
        self,
        unit: str,
        action: str,
        *,
        scope: str = "system",
        preview_only: bool = False,
    ) -> dict[str, Any]:
        """Inspect, preview, and apply systemd service actions with live pre-check, backup, verification, and rollback."""
        u = validate_unit_name(unit)
        act = validate_service_action(action)
        sc = str(scope or "system").strip().lower()
        if sc not in ("system", "user"):
            raise PolicyError("Servis kapsamı 'system' veya 'user' olmalıdır.")
        crit = is_critical_unit(u)

        live = self.inspect_state(kind="service", target=u, scope=sc)
        props = live.get("properties") or {}
        cur_active = props.get("ActiveState", "")
        cur_enabled = props.get("UnitFileState", "")

        # Idempotent live-state check: avoid pointless mutations when already in desired state
        already_ok = (
            (act == "start" and cur_active == "active")
            or (act == "stop" and cur_active in ("inactive", "dead"))
            or (act == "enable" and cur_enabled == "enabled")
            or (act == "disable" and cur_enabled in ("disabled", "masked", "static"))
        )
        if already_ok:
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "changed": False,
                "unit": u,
                "scope": sc,
                "action": act,
                "active_state": cur_active,
                "enabled_state": cur_enabled,
                "summary": f"{u} ({sc}) zaten istenen durumda (aktif={cur_active}, başlangıç={cur_enabled}); değişiklik yapılmadı.",
            }

        op_id = f"svc-{uuid.uuid4().hex[:10]}"
        plan = {
            "op": "manage_service",
            "op_id": op_id,
            "mode": "Root",
            "unit": u,
            "action": act,
            "scope": sc,
        }
        if preview_only:
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "preview": True,
                "op_id": op_id,
                "unit": u,
                "scope": sc,
                "action": act,
                "critical": crit,
                "current_active": cur_active,
                "current_enabled": cur_enabled,
                "summary": (
                    f"Servis değişiklik önizlemesi: {u} ({sc}) → {act} "
                    f"(mevcut: aktif={cur_active or '?'}, başlangıç={cur_enabled or '?'})"
                    + (" · R3 KRİTİK BİRİM" if crit else "")
                ),
            }

        if sc == "user":
            res = apply_admin_operation(plan, root_prefix=self._root_prefix, runner=self._runner, backup_base=self._user_backup_dir())
        else:
            res = self._invoke_privileged(plan)

        self._record_audit({
            "op_id": op_id,
            "op": "manage_service",
            "target": f"{sc}:{u}:{act}",
            "scope": sc,
            "critical": crit,
            "ok": bool(res.get("ok")),
            "verified": bool(res.get("verified")),
            "rollback_available": bool(res.get("rollback_available")),
        })
        if res.get("ok"):
            res["summary"] = (
                f"Servis işlemi tamamlandı ve doğrulandı: {u} ({sc}) → {act} "
                f"(aktif: {res.get('pre_active', '?')} → {res.get('post_active', '?')}, "
                f"işlem kimliği: {op_id})."
            )
        else:
            res.setdefault("summary", str(res.get("error") or "Servis işlemi tamamlanamadı."))
        return res

    # ---- 4. Drop-In Configuration Editing ----

    def apply_dropin(
        self,
        kind: str,
        name: str,
        content: str,
        *,
        unit: str = "",
        reload: bool = True,
        preview_only: bool = False,
    ) -> dict[str, Any]:
        """Preview diff, validate syntax, back up, apply, verify, and audit a managed `90-yaver-*` drop-in."""
        canonical_path, norm_kind = validate_dropin_target(kind, name, unit=unit)
        validated_content = validate_dropin_content(norm_kind, content)
        base = self._root_prefix or Path("/")
        target = (base / canonical_path.lstrip("/")) if self._root_prefix else Path(canonical_path)
        old_text = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
        diff_text = make_unified_diff(old_text, validated_content, canonical_path)

        if old_text == validated_content:
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "changed": False,
                "path": canonical_path,
                "summary": f"{canonical_path} zaten aynı içeriğe sahip; değişiklik yapılmadı.",
            }

        op_id = f"cfg-{uuid.uuid4().hex[:10]}"
        plan = {
            "op": "apply_dropin",
            "op_id": op_id,
            "mode": "Root",
            "kind": norm_kind,
            "name": name,
            "unit": unit,
            "content": validated_content,
            "reload": bool(reload),
        }
        if preview_only:
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "preview": True,
                "op_id": op_id,
                "kind": norm_kind,
                "path": canonical_path,
                "diff": diff_text,
                "summary": f"Drop-in yapılandırma önizlemesi ({canonical_path}):\n```diff\n{diff_text}\n```",
            }

        res = self._invoke_privileged(plan)
        res["diff"] = diff_text
        self._record_audit({
            "op_id": op_id,
            "op": "apply_dropin",
            "target": canonical_path,
            "kind": norm_kind,
            "scope": "system",
            "ok": bool(res.get("ok")),
            "verified": bool(res.get("verified")),
            "rollback_available": bool(res.get("rollback_available")),
        })
        if res.get("ok"):
            res["summary"] = (
                f"Drop-in yapılandırma uygulandı ve doğrulandı: `{canonical_path}` "
                f"({res.get('verify_note', 'doğrulandı')}"
                + (f", {res['reload_note']}" if res.get("reload_note") else "")
                + f" · işlem kimliği: {op_id}; geri alma hazır)."
            )
        else:
            res.setdefault("summary", str(res.get("error") or "Drop-in yapılandırma uygulanamadı."))
        return res

    # ---- 5. Runtime Parameters (`sysctl`) ----

    def set_sysctl(
        self,
        key: str,
        value: str,
        *,
        persist_slug: str = "",
        preview_only: bool = False,
    ) -> dict[str, Any]:
        """Inspect live sysctl, preview, apply via controlled helper, verify, and record rollback."""
        k = validate_sysctl_key(key)
        v = validate_sysctl_value(value)
        live = self.inspect_state(kind="sysctl", target=k)
        if not live.get("exists"):
            return {"ok": False, "verified": True, "executed": False, "error": f"Çekirdek parametresi sistemde bulunamadı: {k}"}
        cur = str(live.get("value") or "")
        if cur == v and not persist_slug:
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "changed": False,
                "key": k,
                "value": cur,
                "summary": f"`{k}` zaten `{cur}` değerinde; değişiklik gerekmedi.",
            }
        op_id = f"sys-{uuid.uuid4().hex[:10]}"
        plan = {
            "op": "set_sysctl",
            "op_id": op_id,
            "mode": "Root",
            "key": k,
            "value": v,
            "persist_slug": str(persist_slug or "").strip(),
        }
        if preview_only:
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "preview": True,
                "op_id": op_id,
                "key": k,
                "current_value": cur,
                "target_value": v,
                "persist_slug": plan["persist_slug"],
                "summary": f"sysctl önizlemesi: `{k}`: `{cur}` → `{v}`" + (f" (kalıcı drop-in: 90-yaver-{plan['persist_slug']}.conf)" if plan["persist_slug"] else " (yalnız çalışma zamanı)"),
            }

        res = self._invoke_privileged(plan)
        self._record_audit({
            "op_id": op_id,
            "op": "set_sysctl",
            "target": f"{k}={v}",
            "scope": "system",
            "ok": bool(res.get("ok")),
            "verified": bool(res.get("verified")),
            "rollback_available": bool(res.get("rollback_available")),
        })
        if res.get("ok"):
            res["summary"] = (
                f"Çalışma zamanı parametresi uygulandı ve doğrulandı: `{k}` (`{res.get('old_value')}` → `{res.get('observed_value')}`, "
                f"işlem kimliği: {op_id})."
            )
        else:
            res.setdefault("summary", str(res.get("error") or "sysctl uygulanamadı."))
        return res

    # ---- 6. Narrow Permissions / Ownership ----

    def set_permissions(
        self,
        path: str,
        *,
        mode_octal: str = "",
        owner: str = "",
        group: str = "",
        preview_only: bool = False,
    ) -> dict[str, Any]:
        """Validate narrow path permissions, capture pre-stat backup, apply safely, verify, and record rollback."""
        spec = validate_permission_target(path, mode_octal=mode_octal, owner=owner, group=group)
        base = self._root_prefix or Path("/")
        target = (base / spec["path"].lstrip("/")) if self._root_prefix else Path(spec["path"])
        if not target.exists():
            return {"ok": False, "verified": True, "executed": False, "error": f"Hedef yol bulunamadı: {spec['path']}"}
        st = target.lstat()
        cur_mode = f"{stat.S_IMODE(st.st_mode):04o}"
        op_id = f"prm-{uuid.uuid4().hex[:10]}"
        plan = {
            "op": "set_permissions",
            "op_id": op_id,
            "mode": "Root",
            "path": spec["path"],
            "mode_octal": spec["mode_octal"],
            "owner": spec["owner"],
            "group": spec["group"],
        }
        if preview_only:
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "preview": True,
                "op_id": op_id,
                "path": spec["path"],
                "current_mode": cur_mode,
                "target_mode": spec["mode_octal"] or cur_mode,
                "owner": spec["owner"],
                "group": spec["group"],
                "summary": f"İzin değişikliği önizlemesi: `{spec['path']}` ({cur_mode} → {spec['mode_octal'] or cur_mode})",
            }

        # User-owned path with chmod-only (no chown to another user) runs safely without Polkit
        home_str = str(Path.home().resolve())
        is_user_owned = (st.st_uid == os.getuid() and not spec["owner"] and not spec["group"] and spec["path"].startswith(home_str + "/"))
        if is_user_owned:
            res = apply_admin_operation(plan, root_prefix=self._root_prefix, runner=self._runner, backup_base=self._user_backup_dir())
        else:
            res = self._invoke_privileged(plan)

        self._record_audit({
            "op_id": op_id,
            "op": "set_permissions",
            "target": spec["path"],
            "scope": "user" if is_user_owned else "system",
            "ok": bool(res.get("ok")),
            "verified": bool(res.get("verified")),
            "rollback_available": bool(res.get("rollback_available")),
        })
        if res.get("ok"):
            res["summary"] = (
                f"İzin değişikliği uygulandı ve doğrulandı: `{spec['path']}` "
                f"({res.get('old_mode')} → {res.get('new_mode')}, işlem kimliği: {op_id})."
            )
        else:
            res.setdefault("summary", str(res.get("error") or "İzin değişikliği uygulanamadı."))
        return res

    # ---- 7. One-Step Verified Rollback ----

    def inspect_rollback_target(self, op_id: str) -> dict[str, Any]:
        """Classify the risk & scope of a rollback target without mutating anything.

        Low-risk reversible user-scope operations (such as `power_profile`) return
        `low_risk_reversible=True` so the shared authorization policy does not require
        a redundant Yaver confirmation card in Root mode. Privileged or unknown
        operations ALWAYS fail closed (`low_risk_reversible=False`, `privileged=True`).
        """
        target_op = str(op_id or "").strip()
        if not target_op or not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", target_op):
            return {
                "found": False,
                "op": "",
                "scope": "system",
                "privileged": True,
                "low_risk_reversible": False,
                "risk": RiskLevel.MEDIUM,
            }
        local_manifest = self._user_backup_dir() / target_op / "manifest.json"
        if local_manifest.is_file() and not local_manifest.is_symlink():
            try:
                manifest = json.loads(local_manifest.read_text(encoding="utf-8"))
                op_name = str(manifest.get("op") or "").strip()
                if op_name == "power_profile" and str(manifest.get("previous_profile") or "") in POWER_PROFILES:
                    return {
                        "found": True,
                        "op": "power_profile",
                        "target": "power_profile",
                        "scope": "user",
                        "privileged": False,
                        "reversible": True,
                        "critical": False,
                        "low_risk_reversible": True,
                        "risk": RiskLevel.LOW,
                    }
            except (OSError, ValueError):
                pass
        # Also inspect recorded reversible privileged operations from audit log (read-only).
        audit_path = self._audit_log_path()
        if audit_path.is_file() and not audit_path.is_symlink():
            try:
                for ln in reversed(audit_path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]):
                    if not ln.strip():
                        continue
                    try:
                        rec = json.loads(ln)
                    except ValueError:
                        continue
                    if isinstance(rec, dict) and str(rec.get("op_id") or "") == target_op:
                        op_name = str(rec.get("op") or "").strip()
                        tgt = str(rec.get("target") or "").strip()
                        reversible = bool(rec.get("rollback_available", False)) and op_name in (
                            "manage_service", "apply_dropin", "set_sysctl", "power_profile",
                        )
                        if "critical" in rec:
                            crit = bool(rec.get("critical"))
                        else:
                            crit = False
                            if op_name in ("manage_service", "apply_dropin"):
                                unit_candidate = tgt.split(":")[1] if tgt.count(":") >= 2 else Path(tgt).parent.name.removesuffix(".d")
                                try:
                                    crit = bool(is_critical_unit(unit_candidate))
                                except AdminError:
                                    crit = True
                        return {
                            "found": True,
                            "op": op_name,
                            "target": tgt,
                            "scope": str(rec.get("scope") or "system"),
                            "privileged": True,
                            "reversible": reversible,
                            "critical": crit,
                            "low_risk_reversible": False,
                            "risk": RiskLevel.HIGH if crit else RiskLevel.MEDIUM,
                        }
            except OSError:
                pass
        return {
            "found": False,
            "op": "",
            "target": "",
            "scope": "system",
            "privileged": True,
            "reversible": False,
            "critical": False,
            "low_risk_reversible": False,
            "risk": RiskLevel.MEDIUM,
        }

    def rollback(self, op_id: str) -> dict[str, Any]:
        """Roll back a previously audited administration operation and verify restored state."""
        target_op = str(op_id or "").strip()
        if not target_op:
            raise PolicyError("Geri alınacak işlem kimliği (op_id) belirtilmelidir.")
        local_manifest = self._user_backup_dir() / target_op / "manifest.json"
        rb_id = f"rb-{uuid.uuid4().hex[:10]}"

        if local_manifest.is_file():
            manifest = json.loads(local_manifest.read_text(encoding="utf-8"))
            if manifest.get("op") == "power_profile":
                prev = str(manifest.get("previous_profile") or "")
                if prev not in POWER_PROFILES:
                    return {"ok": False, "verified": False, "error": "Önceki güç profili kaydedilmemiş."}
                proc = self._runner(["/usr/bin/powerprofilesctl", "set", prev], capture_output=True, text=True, timeout=8, check=False)
                after = self.inspect_state(kind="power")
                ok = proc.returncode == 0 and after.get("active_profile") == prev
                res = {
                    "ok": ok,
                    "verified": ok,
                    "op_id": rb_id,
                    "rolled_back_op_id": target_op,
                    "orig_op": "power_profile",
                    "restored_profile": after.get("active_profile", ""),
                    "summary": (
                        f"Güç profili geri alındı ve doğrulandı: '{after.get('active_profile', '')}' (geri alınan işlem: {target_op})."
                        if ok else "Güç profili geri alınamadı."
                    ),
                }
                self._record_audit({"op_id": rb_id, "op": "rollback", "target": target_op, "scope": "user", "ok": ok, "verified": ok, "rollback_available": False})
                return res

            plan = {"op": "rollback", "op_id": rb_id, "mode": "Root", "target_op_id": target_op}
            res = apply_admin_operation(plan, root_prefix=self._root_prefix, runner=self._runner, backup_base=self._user_backup_dir())
        else:
            plan = {"op": "rollback", "op_id": rb_id, "mode": "Root", "target_op_id": target_op}
            res = self._invoke_privileged(plan)

        self._record_audit({
            "op_id": rb_id,
            "op": "rollback",
            "target": target_op,
            "scope": "user" if local_manifest.is_file() else "system",
            "ok": bool(res.get("ok")),
            "verified": bool(res.get("verified")),
            "rollback_available": False,
        })
        if res.get("ok"):
            res.setdefault("summary", f"`{target_op}` işlemi başarıyla geri alındı ve doğrulandı.")
        else:
            res.setdefault("summary", str(res.get("error") or "Geri alma işlemi tamamlanamadı."))
        return res

    # ---- 8. Safe Pacman Cache Cleanup (native paccache via Polkit) ----

    def clean_pacman_cache(self, keep_versions: int = 2) -> dict[str, Any]:
        """Clean `/var/cache/pacman/pkg` via native `paccache -r -k N` under Polkit."""
        if isinstance(keep_versions, bool) or not isinstance(keep_versions, int) or not (1 <= keep_versions <= 10):
            raise PolicyError("Sürüm koruma sayısı (keep_versions) 1 ile 10 arasında tam sayı olmalıdır.")
        op_id = f"pc-{uuid.uuid4().hex[:10]}"
        plan = {
            "op": "clean_pacman_cache",
            "op_id": op_id,
            "mode": "Root",
            "keep_versions": keep_versions,
        }
        res = self._invoke_privileged(plan)
        self._record_audit({
            "op_id": op_id,
            "op": "clean_pacman_cache",
            "target": f"keep={keep_versions}",
            "scope": "system",
            "ok": bool(res.get("ok")),
            "verified": bool(res.get("verified")),
            "rollback_available": False,
        })
        return res

    # ---- Capability Registration ----

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        specs = [
            CapabilitySpec(
                name="admin.inspect_state",
                title_tr="Sistem yönetimi canlı durumunu salt okunur denetle",
                description_tr="Değişiklik önermeden önce güç profili, systemd servis durumu, sysctl çalışma zamanı değeri, dosya izinleri veya Yaver drop-in yapılandırmalarını salt okunur denetler.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string", "enum": ["summary", "power", "service", "sysctl", "permissions"]},
                        "target": {"type": "string", "maxLength": 240},
                        "scope": {"type": "string", "enum": ["system", "user"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_state(
                    kind=str(p.get("kind", "summary")),
                    target=str(p.get("target", "")),
                    scope=str(p.get("scope", "system")),
                ),
                source="admin",
            ),
            CapabilitySpec(
                name="admin.list_operations",
                title_tr="Sistem yönetimi denetim ve geri alma kayıtlarını listele",
                description_tr="Son yapılan sistem yönetimi işlemlerini, doğrulama durumlarını ve geri alma (rollback) işlem kimliklerini listeler.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.list_operations(limit=int(p.get("limit", 20))),
                source="admin",
            ),
            CapabilitySpec(
                name="admin.power_profile",
                title_tr="Güç profilini değiştir (yedekli ve geri alınabilir)",
                description_tr="Root modunda `powerprofilesctl` üzerinden güç profilini (power-saver, balanced, performance) değiştirir, önceki profili yedekler, yeni durumu doğrular ve geri alma kimliği üretir.",
                category="system",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["profile"],
                    "properties": {"profile": {"type": "string", "enum": ["power-saver", "balanced", "performance"]}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.set_power_profile(str(p["profile"])),
                source="admin",
            ),
            CapabilitySpec(
                name="admin.manage_service",
                title_tr="Systemd servisini yönet (önizleme, yedek, doğrulama)",
                description_tr="Systemd kullanıcı veya sistem servisleri için canlı ön-denetim yapar; Root modunda onay ve sistem servislerinde Polkit sınırıyla start/stop/restart/reload/enable/disable uygular ve geri alma kaydı tutar.",
                category="system",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["unit", "action"],
                    "properties": {
                        "unit": {"type": "string", "minLength": 3, "maxLength": 128},
                        "action": {"type": "string", "enum": ["start", "stop", "restart", "reload", "enable", "disable"]},
                        "scope": {"type": "string", "enum": ["system", "user"]},
                        "preview_only": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.manage_service(
                    str(p["unit"]),
                    str(p["action"]),
                    scope=str(p.get("scope", "system")),
                    preview_only=bool(p.get("preview_only", False)),
                ),
                source="admin",
            ),
            CapabilitySpec(
                name="admin.apply_dropin",
                title_tr="Güvenli drop-in yapılandırma uygula (90-yaver-*)",
                description_tr="Ana sistem dosyalarını ezmeden yalnızca /etc/sysctl.d/90-yaver-*.conf, /etc/udev/rules.d/90-yaver-*.rules, /etc/systemd/system/<unit>.d/90-jarvis*.conf veya /etc/modprobe.d/90-yaver-*.conf altında diff önizlemeli, yedekli, sözdizimi doğrulamalı ve geri alınabilir değişiklik uygular.",
                category="system",
                risk=RiskLevel.CRITICAL,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["kind", "name", "content"],
                    "properties": {
                        "kind": {"type": "string", "enum": ["sysctl", "udev", "systemd", "modprobe"]},
                        "name": {"type": "string", "minLength": 1, "maxLength": 64},
                        "unit": {"type": "string", "maxLength": 128},
                        "content": {"type": "string", "minLength": 1, "maxLength": 32768},
                        "reload": {"type": "boolean"},
                        "preview_only": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.apply_dropin(
                    str(p["kind"]),
                    str(p["name"]),
                    str(p["content"]),
                    unit=str(p.get("unit", "")),
                    reload=bool(p.get("reload", True)),
                    preview_only=bool(p.get("preview_only", False)),
                ),
                source="admin",
            ),
            CapabilitySpec(
                name="admin.set_sysctl",
                title_tr="Çalışma zamanı çekirdek parametresini (sysctl) ayarla",
                description_tr="İzinli sysctl parametresinin canlı değerini kontrol eder, Root + Polkit onayıyla uygular, isteğe bağlı kalıcı drop-in yazar, yeni değeri doğrular ve geri alma kaydı oluşturur.",
                category="system",
                risk=RiskLevel.CRITICAL,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["key", "value"],
                    "properties": {
                        "key": {"type": "string", "minLength": 3, "maxLength": 120},
                        "value": {"type": "string", "minLength": 1, "maxLength": 160},
                        "persist_slug": {"type": "string", "maxLength": 48},
                        "preview_only": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.set_sysctl(
                    str(p["key"]),
                    str(p["value"]),
                    persist_slug=str(p.get("persist_slug", "")),
                    preview_only=bool(p.get("preview_only", False)),
                ),
                source="admin",
            ),
            CapabilitySpec(
                name="admin.set_permissions",
                title_tr="Dar kapsamlı dosya/dizin izni veya sahipliği düzenle",
                description_tr="Kritik sistem yollarını ve SUID/SGID bitlerini sert engelleyerek izinli yollarda yedekli, doğrulanmış ve geri alınabilir chmod/chown uygular.",
                category="system",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string", "minLength": 2, "maxLength": 512},
                        "mode_octal": {"type": "string", "maxLength": 8},
                        "owner": {"type": "string", "maxLength": 32},
                        "group": {"type": "string", "maxLength": 32},
                        "preview_only": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.set_permissions(
                    str(p["path"]),
                    mode_octal=str(p.get("mode_octal", "")),
                    owner=str(p.get("owner", "")),
                    group=str(p.get("group", "")),
                    preview_only=bool(p.get("preview_only", False)),
                ),
                source="admin",
            ),
            CapabilitySpec(
                name="admin.rollback",
                title_tr="Sistem yönetimi değişikliğini geri al",
                description_tr="Daha önce kaydedilmiş bir yönetim işlemini (`op_id`) yedek manifesti ve SHA-256 doğrulamasıyla tek adımda geri alır ve sonucu doğrular.",
                category="system",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["op_id"],
                    "properties": {"op_id": {"type": "string", "minLength": 6, "maxLength": 64}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.rollback(str(p["op_id"])),
                source="admin",
            ),
        ]
        for spec in specs:
            registry.register(spec, replace=True)
