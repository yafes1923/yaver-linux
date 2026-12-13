"""Pinned Runtime Manager, SHA-256 Checksum Verification, and Protocol Schema Contract Gate.

Architectural & Safety Rules:
- NEVER modifies, replaces, or downgrades the owner's global CLI installations (e.g. ~/.local/bin/codex, ~/.local/bin/agy).
- Verifies binary identity (regular ELF file, non-symlink or resolved target, non-world-writable, SHA-256 digest).
- Verifies generated Codex JSON protocol schema contracts before authorizing runtime upgrades.
- Maintains a controlled upgrade/rollback manifest inside Yaver's own runtime state directory.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import time
from typing import Any

from .sandbox import VALIDATED_VERSIONS, find_binary, find_code_mode_host

_SEMVER_RE = re.compile(r"^([0-9]+)\.([0-9]+)\.([0-9]+)(?:[-+][A-Za-z0-9.-]+)?$")

MIN_CODEX_VERSION = (0, 166, 0)
MAX_TESTED_CODEX_MAJOR = 0

REQUIRED_CLIENT_METHODS = frozenset({
    "thread/start",
    "turn/start",
    "turn/interrupt",
    "thread/compact/start",
    "config/read",
    "mcpServerStatus/list",
})

REQUIRED_SERVER_REQUESTS = frozenset({
    "item/tool/call",
    "item/commandExecution/requestApproval",
    "item/fileChange/requestApproval",
})


@dataclass(frozen=True)
class BinaryAuditRecord:
    name: str
    path: str
    exists: bool
    is_elf: bool
    world_writable: bool
    sha256: str
    size_bytes: int
    version: str = ""
    compatible: bool = False
    note: str = ""


@dataclass(frozen=True)
class SchemaContractReport:
    ok: bool
    schema_dir: str
    checked_files: int
    missing_client_methods: tuple[str, ...] = ()
    missing_server_requests: tuple[str, ...] = ()
    supports_thread_config_override: bool = False
    supports_web_search_disabled: bool = False
    supports_web_search_live: bool = False
    supports_dynamic_tools: bool = False
    errors: tuple[str, ...] = ()


@dataclass
class ManagedRuntimeEntry:
    name: str
    version: str
    binary_path: str
    sha256: str
    companion_sha256: str = ""
    verified_at: str = ""
    previous_version: str = ""
    previous_sha256: str = ""


def parse_semver(version: str) -> tuple[int, int, int] | None:
    clean = str(version or "").strip()
    if clean.startswith("codex-cli "):
        clean = clean.removeprefix("codex-cli ").strip()
    m = _SEMVER_RE.fullmatch(clean)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def check_codex_version_compatibility(version: str) -> tuple[bool, str]:
    """Check whether an installed Codex CLI version satisfies Yaver's compatibility contract."""
    parsed = parse_semver(version)
    if parsed is None:
        return False, f"Codex sürüm biçimi geçersiz: '{version}'"
    clean = f"{parsed[0]}.{parsed[1]}.{parsed[2]}"
    if parsed < MIN_CODEX_VERSION:
        return False, f"Codex {clean} desteklenen alt sınırın ({'.'.join(map(str, MIN_CODEX_VERSION))}) altında."
    if parsed[0] > MAX_TESTED_CODEX_MAJOR:
        return False, f"Codex {clean} yeni ana sürüm; şema sözleşmesi yeniden doğrulanmadan açılmaz."
    if clean in VALIDATED_VERSIONS:
        return True, f"Codex {clean} doğrulanmış sürümler listesinde."
    return True, f"Codex {clean} uyumlu aralıkta (canlı initialize + şema doğrulaması önerilir)."


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(131072), b""):
            h.update(chunk)
    return h.hexdigest()


def audit_binary(
    name: str,
    path: Path | None,
    *,
    expected_sha256: str = "",
    version: str = "",
    require_elf: bool = True,
) -> BinaryAuditRecord:
    """Read-only integrity and checksum audit of a runtime binary."""
    if path is None:
        return BinaryAuditRecord(name=name, path="", exists=False, is_elf=False, world_writable=False, sha256="", size_bytes=0, version=version, compatible=False, note="İkili bulunamadı.")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        return BinaryAuditRecord(name=name, path=str(path), exists=False, is_elf=False, world_writable=False, sha256="", size_bytes=0, version=version, compatible=False, note=str(exc))
    if not resolved.is_file():
        return BinaryAuditRecord(name=name, path=str(resolved), exists=False, is_elf=False, world_writable=False, sha256="", size_bytes=0, version=version, compatible=False, note="Hedef normal dosya değil.")
    st = resolved.stat()
    world_writable = bool(st.st_mode & stat.S_IWOTH)
    try:
        with resolved.open("rb") as fp:
            is_elf = fp.read(4) == b"\x7fELF"
        digest = compute_file_sha256(resolved)
    except OSError as exc:
        return BinaryAuditRecord(name=name, path=str(resolved), exists=True, is_elf=False, world_writable=world_writable, sha256="", size_bytes=st.st_size, version=version, compatible=False, note=str(exc))

    notes: list[str] = []
    ok = True
    if world_writable:
        ok = False
        notes.append("Dosya herkes tarafından yazılabilir (güvensiz).")
    if require_elf and not is_elf:
        ok = False
        notes.append("Bağımsız Linux ELF ikilisi değil.")
    if expected_sha256 and digest != expected_sha256.lower():
        ok = False
        notes.append(f"SHA-256 uyuşmazlığı: beklenen {expected_sha256[:12]}…, gerçek {digest[:12]}…")
    if name == "codex" and version:
        v_ok, v_note = check_codex_version_compatibility(version)
        if not v_ok:
            ok = False
        notes.append(v_note)
    return BinaryAuditRecord(
        name=name,
        path=str(resolved),
        exists=True,
        is_elf=is_elf,
        world_writable=world_writable,
        sha256=digest,
        size_bytes=st.st_size,
        version=version,
        compatible=ok,
        note=" ".join(notes) or "Doğrulandı.",
    )


def verify_codex_schema_contract(schema_dir: Path, *, exp_schema_dir: Path | None = None) -> SchemaContractReport:
    """Verify generated Codex app-server JSON schemas against Yaver's security & runtime contract."""
    base = Path(schema_dir)
    exp_base = Path(exp_schema_dir) if exp_schema_dir is not None else base
    errors: list[str] = []
    checked = 0

    def _load(root: Path, rel: str) -> dict[str, Any] | None:
        nonlocal checked
        p = root / rel
        if not p.is_file():
            errors.append(f"Eksik şema dosyası: {rel}")
            return None
        try:
            checked += 1
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Bozuk şema dosyası ({rel}): {exc}")
            return None

    client_req = _load(base, "ClientRequest.json")
    server_req = _load(base, "ServerRequest.json")
    thread_start = _load(base, "v2/ThreadStartParams.json")
    cfg_read = _load(base, "v2/ConfigReadResponse.json")
    exp_thread_start = _load(exp_base, "v2/ThreadStartParams.json") if exp_base != base else thread_start

    client_methods: set[str] = set()
    if isinstance(client_req, dict):
        for variant in client_req.get("oneOf", []):
            vals = variant.get("properties", {}).get("method", {}).get("enum", [])
            client_methods.update(v for v in vals if isinstance(v, str))
    missing_client = tuple(sorted(REQUIRED_CLIENT_METHODS - client_methods))

    server_methods: set[str] = set()
    if isinstance(server_req, dict):
        for variant in server_req.get("oneOf", []):
            vals = variant.get("properties", {}).get("method", {}).get("enum", [])
            server_methods.update(v for v in vals if isinstance(v, str))
    missing_server = tuple(sorted(REQUIRED_SERVER_REQUESTS - server_methods))

    supports_thread_cfg = bool(
        isinstance(thread_start, dict) and "config" in (thread_start.get("properties") or {})
    )
    supports_dyn = bool(
        isinstance(exp_thread_start, dict) and "dynamicTools" in (exp_thread_start.get("properties") or {})
    )

    ws_enum: set[str] = set()
    if isinstance(cfg_read, dict):
        ws_def = (cfg_read.get("definitions") or {}).get("WebSearchMode") or {}
        if isinstance(ws_def, dict):
            ws_enum.update(v for v in ws_def.get("enum", []) if isinstance(v, str))
    supports_ws_disabled = "disabled" in ws_enum
    supports_ws_live = "live" in ws_enum

    if missing_client:
        errors.append(f"Eksik istemci yöntemleri: {', '.join(missing_client)}")
    if missing_server:
        errors.append(f"Eksik sunucu istek tanımları: {', '.join(missing_server)}")
    if not supports_thread_cfg:
        errors.append("ThreadStartParams.config alanı yok; iş parçacığı düzeyinde web_search kapatılamaz.")
    if not supports_ws_disabled:
        errors.append("WebSearchMode.disabled şemada bulunamadı.")

    return SchemaContractReport(
        ok=(len(errors) == 0),
        schema_dir=str(base),
        checked_files=checked,
        missing_client_methods=missing_client,
        missing_server_requests=missing_server,
        supports_thread_config_override=supports_thread_cfg,
        supports_web_search_disabled=supports_ws_disabled,
        supports_web_search_live=supports_ws_live,
        supports_dynamic_tools=supports_dyn,
        errors=tuple(errors),
    )


class PinnedRuntimeManager:
    """Controlled runtime checksum tracker and upgrade/rollback manifest (non-destructive).

    Tracks pinned binary checksums in Yaver's own state directory without ever modifying
    or downgrading the user's global CLI installations.
    """

    def __init__(self, manifest_path: Path) -> None:
        self.manifest_path = Path(manifest_path)

    def load(self) -> dict[str, ManagedRuntimeEntry]:
        if not self.manifest_path.is_file():
            return {}
        try:
            raw = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        out: dict[str, ManagedRuntimeEntry] = {}
        for k, v in (raw.get("runtimes") or {}).items():
            if isinstance(v, dict):
                out[str(k)] = ManagedRuntimeEntry(
                    name=str(v.get("name") or k),
                    version=str(v.get("version") or ""),
                    binary_path=str(v.get("binary_path") or ""),
                    sha256=str(v.get("sha256") or ""),
                    companion_sha256=str(v.get("companion_sha256") or ""),
                    verified_at=str(v.get("verified_at") or ""),
                    previous_version=str(v.get("previous_version") or ""),
                    previous_sha256=str(v.get("previous_sha256") or ""),
                )
        return out

    def save(self, entries: dict[str, ManagedRuntimeEntry]) -> None:
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = {
            "schema_version": 1,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "runtimes": {k: asdict(v) for k, v in sorted(entries.items())},
        }
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.manifest_path)

    def record_verified_runtime(
        self,
        name: str,
        binary_path: Path,
        *,
        version: str,
        companion_path: Path | None = None,
        expected_sha256: str = "",
    ) -> tuple[bool, ManagedRuntimeEntry | None, str]:
        audit = audit_binary(name, binary_path, expected_sha256=expected_sha256, version=version, require_elf=(name == "codex"))
        if not audit.compatible:
            return False, None, audit.note
        comp_sha = ""
        if companion_path is not None:
            ca = audit_binary(f"{name}-companion", companion_path, require_elf=True)
            if not ca.compatible:
                return False, None, f"Yardımcı ikili doğrulanamadı: {ca.note}"
            comp_sha = ca.sha256
        entries = self.load()
        prev = entries.get(name)
        entry = ManagedRuntimeEntry(
            name=name,
            version=version,
            binary_path=audit.path,
            sha256=audit.sha256,
            companion_sha256=comp_sha,
            verified_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            previous_version=prev.version if prev and prev.sha256 != audit.sha256 else (prev.previous_version if prev else ""),
            previous_sha256=prev.sha256 if prev and prev.sha256 != audit.sha256 else (prev.previous_sha256 if prev else ""),
        )
        entries[name] = entry
        self.save(entries)
        return True, entry, "Çalışma zamanı sağlama toplamı doğrulandı ve kaydedildi."

    def verify_pinned(self, name: str) -> tuple[bool, str]:
        entries = self.load()
        entry = entries.get(name)
        if entry is None:
            return False, f"'{name}' için sabitlenmiş kayıt bulunamadı."
        audit = audit_binary(
            name,
            Path(entry.binary_path),
            expected_sha256=entry.sha256,
            version=entry.version,
            require_elf=(name == "codex"),
        )
        return audit.compatible, audit.note

    def inspect_host_runtimes(self) -> dict[str, dict[str, Any]]:
        """Read-only audit of currently installed host runtimes (Codex, code-mode-host, agy)."""
        out: dict[str, dict[str, Any]] = {}
        try:
            codex_bin = find_binary()
            out["codex"] = asdict(audit_binary("codex", codex_bin, require_elf=True))
            cmh = find_code_mode_host(codex_bin)
            out["codex_code_mode_host"] = asdict(audit_binary("codex-code-mode-host", cmh, require_elf=True))
        except RuntimeError as exc:
            out["codex"] = {"name": "codex", "exists": False, "compatible": False, "note": str(exc)}
        agy_cmd = shutil.which("agy")
        out["agy"] = asdict(audit_binary("agy", Path(agy_cmd) if agy_cmd else None, require_elf=False))
        return out
