"""A minimal filesystem for the official, statically linked Codex executable.

No host home, project, system bus, shells, Python or persisted credentials are
mounted. Network is shared for the official OAuth loopback callback and HTTPS.
This is filesystem/process isolation, not a network firewall.
"""

from hashlib import sha256
import os
from pathlib import Path
import shutil


# The CLI version is diagnostic metadata, not a compatibility gate. Compatibility
# is established by launching the isolated app-server with the exact security
# overrides and validating its initialize response. Keep the historical names
# for callers that display diagnostics, but never use them to authorize a peer.
TESTED_VERSION = "0.166.0"
VALIDATED_VERSIONS = (TESTED_VERSION, "0.167.0", "0.169.0", "0.172.0")
DISABLED_FEATURES = (
    "shell_tool", "shell_snapshot", "view_image", "apps", "plugins", "remote_plugin",
    "plugin_discovery_prefetch", "plugin_sharing", "tool_suggest", "skill_search",
    "skill_mcp_dependency_install", "multi_agent", "multi_agent_v2", "goals",
    "memories", "hooks", "browser_use", "browser_use_external", "computer_use",
    "image_generation", "in_app_browser", "in_app_local_automation",
    "in_app_voice", "in_app_dictation", "in_app_updates", "daemon_auto_start",
    "workspace_dependencies", "sleep_tool", "auth_elicitation", "unbounded_connection_retries",
)


def find_code_mode_host(binary: Path) -> Path | None:
    """Locate the sibling static ELF `codex-code-mode-host` shipped with official Codex standalone builds."""
    try:
        candidate = binary.resolve().parent / "codex-code-mode-host"
        if candidate.is_symlink() or not candidate.is_file():
            return None
        with candidate.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                return None
        return candidate
    except OSError:
        return None


def config_overrides(
    credential_store: str = "ephemeral",
    *,
    enable_dynamic_tools: bool = True,
    web_search: str = "disabled",
) -> list[str]:
    if credential_store not in {"ephemeral", "keyring"}:
        raise ValueError("Güvenli olmayan kimlik deposu reddedildi.")
    # Fail-closed default: provider-hosted web_search is disabled at process level;
    # non-sensitive public turns explicitly opt in per-thread via thread/start config.
    ws_mode = web_search if web_search in {"live", "cached", "disabled"} else "disabled"
    settings = [f"features.{name}=false" for name in DISABLED_FEATURES]
    # Native dynamicTools on code_mode_only models (e.g. gpt-6.2-sol) requires
    # the sibling static ELF codex-code-mode-host inside the same Bubblewrap jail.
    # All host actions still traverse JSON-RPC `item/tool/call` and Yaver's PermissionGate.
    settings += [
        f"features.code_mode_host={'true' if enable_dynamic_tools else 'false'}",
        'agents.enabled=false',
        # CLI overrides apply only to Yaver's isolated app-server.
        f'web_search="{ws_mode}"',
        f'cli_auth_credentials_store="{credential_store}"',
        'history.persistence="none"',
        'analytics.enabled=false',
        'feedback.enabled=false',
        'project_doc_max_bytes=0',
        'approval_policy="on-request"',
        'sandbox_mode="read-only"',
        'check_for_update_on_startup=false',
        'notify=[]',
    ]
    return [part for setting in settings for part in ("-c", setting)]


def find_binary() -> Path:
    wrapper = False
    for command in (shutil.which("codex"), Path.home() / ".local" / "bin" / "codex"):  # npm's wrapper may stand before the real one
        if not command or not (binary := Path(command).resolve()).is_file():
            continue
        # Dynamic/node wrappers require a different reviewed mount profile.
        with binary.open("rb") as stream:
            if stream.read(4) == b"\x7fELF":
                return binary
        wrapper = True
    if wrapper:
        raise RuntimeError("Kurulu Codex bir npm sarmalayıcısı; resmî bağımsız program gerekiyor. Ayarlar → Hesaplar ve Abonelikler'den kurabilirsin.")
    raise RuntimeError("Resmî Codex CLI bulunamadı. Ayarlar → Hesaplar ve Abonelikler'den kurabilirsin.")


def codex_state_home() -> str:
    """CODEX_HOME inside the jail. Codex names its keyring entry after this path.

    The owner's profile keeps the historical `/state` (its stored login must keep working). A separate
    `--profile` gets its own sub-path, so its keyring entry can neither read, refresh nor delete the
    owner's session, while its own login survives restarts instead of being thrown away each launch.
    """
    profile = os.environ.get("YAVER_ISOLATED_PROFILE")
    if not profile:
        return "/state"
    digest = sha256(os.fsencode(str(Path(profile).resolve()))).hexdigest()[:16]
    return f"/state/profile-{digest}"


def sandbox_command(binary: Path, arguments: list[str], secret_socket: Path | None = None) -> list[str]:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise RuntimeError("Bubblewrap yok; güvenli Codex bağlantısı açılmadı.")
    code_mode_host = find_code_mode_host(binary) if ("app-server" in arguments) else None
    state_home = codex_state_home()
    command = [bwrap, "--unshare-all", "--share-net", "--die-with-parent", "--new-session",
               "--cap-drop", "ALL", "--clearenv", "--hostname", "jarvis",
               "--setenv", "HOME", "/home/jarvis", "--setenv", "CODEX_HOME", state_home,
               "--setenv", "PATH", "/nonexistent", "--setenv", "LANG", "C.UTF-8",
               "--tmpfs", "/home", "--dir", "/home/jarvis", "--tmpfs", "/state",
               "--tmpfs", "/tmp", "--dir", "/workspace", "--proc", "/proc", "--dev", "/dev"]
    if state_home != "/state":
        command += ["--dir", state_home]
    if code_mode_host is not None:
        command += [
            "--dir", "/codex-bin",
            "--ro-bind", str(binary), "/codex-bin/codex",
            "--ro-bind", str(code_mode_host), "/codex-bin/codex-code-mode-host",
        ]
        exec_target = "/codex-bin/codex"
    else:
        command += ["--ro-bind", str(binary), "/codex"]
        exec_target = "/codex"
    # Public TLS/DNS files only; no /etc tree, machine-id, passwd or user config.
    for source, destination in (("/etc/ssl/certs/ca-certificates.crt", "/etc/ssl/certs/ca-certificates.crt"),
                                ("/etc/resolv.conf", "/etc/resolv.conf"), ("/etc/hosts", "/etc/hosts")):
        if Path(source).is_file():
            command += ["--ro-bind", str(Path(source).resolve()), destination]
    if secret_socket is not None:
        if secret_socket.is_symlink() or not secret_socket.is_socket():
            raise RuntimeError("Güvenli anahtarlık soketi bulunamadı.")
        command += ["--ro-bind", str(secret_socket), "/run/jarvis-secret-bus",
                    "--setenv", "DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/jarvis-secret-bus"]
    return command + ["--chdir", "/workspace", exec_target] + arguments
