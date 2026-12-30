//! Native symlink-safe path guard, credential path detector, and ownership/permission verifier.

use serde_json::json;
use std::ffi::CString;
use std::fs;
use std::path::{Component, Path, PathBuf};

#[inline]
fn contains_ascii_ci(hay: &[u8], needle: &[u8]) -> bool {
    if needle.is_empty() || hay.len() < needle.len() {
        return false;
    }
    hay.windows(needle.len())
        .any(|w| w.eq_ignore_ascii_case(needle))
}

#[inline]
fn has_segment_ci(path: &str, seg: &str) -> bool {
    path.split(['/', '\\'])
        .any(|part| part.eq_ignore_ascii_case(seg))
}

/// Fast zero-regex detector for sensitive credential/key/browser-secret paths.
pub fn is_credential_path(path: &str) -> bool {
    let clean = path.trim();
    if clean.is_empty() {
        return false;
    }
    let low = clean.to_ascii_lowercase();
    let lb = low.as_bytes();

    // Direct segment matches
    for seg in &[
        ".ssh",
        ".gnupg",
        ".codex",
        ".gemini",
        ".password-store",
        ".pki",
        ".netrc",
        ".git-credentials",
        ".pgpass",
        ".npmrc",
        ".pypirc",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "logins.json",
        "key4.db",
        "cert9.db",
        "signons.sqlite",
        "cookies.sqlite",
        "cookies.sqlite-wal",
        "login data",
        "login data-journal",
        "login data for account",
        "web data",
        "cookies",
        "cookies-journal",
    ] {
        if has_segment_ci(&low, seg) {
            return true;
        }
    }

    // `.env` or `.env.*` (excluding `.env.example` / `.env.sample`)
    for part in low.split(['/', '\\']) {
        if part == ".env"
            || (part.starts_with(".env.") && part != ".env.example" && part != ".env.sample")
        {
            return true;
        }
        if part.ends_with(".hmac_key") {
            return true;
        }
        if part == "kwallet" || part == "kwalletd" || part == "keyring" || part == "keyrings" {
            return true;
        }
    }

    // System credential files & nested config stores
    for needle in &[
        "/etc/shadow",
        "/etc/gshadow",
        "/etc/sudoers",
        ".aws/credentials",
        ".docker/config.json",
        ".kube/config",
        "kwallet",
        "keyring",
    ] {
        if contains_ascii_ci(lb, needle.as_bytes()) {
            return true;
        }
    }

    // Browser Local State inside known browser profile dirs
    if has_segment_ci(&low, "local state")
        && (low.contains("bravesoftware")
            || low.contains("google-chrome")
            || low.contains("chromium")
            || low.contains("vivaldi")
            || low.contains("microsoft-edge"))
    {
        return true;
    }

    false
}

fn c_stat(path: &Path, follow_symlinks: bool) -> Option<libc::stat> {
    let s = path.to_str()?;
    let c_path = CString::new(s).ok()?;
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    let rc = unsafe {
        if follow_symlinks {
            libc::stat(c_path.as_ptr(), &mut st)
        } else {
            libc::lstat(c_path.as_ptr(), &mut st)
        }
    };
    if rc == 0 { Some(st) } else { None }
}

/// Verify ownership, file type, non-group/world-writable bits (0o022), and parent directory trust.
pub fn check_trusted_path_json(
    path: &str,
    allowed_uids_json: &str,
    owner_is_zero: bool,
    is_dir: bool,
    follow_symlinks: bool,
) -> String {
    let allowed: Vec<u32> = serde_json::from_str(allowed_uids_json).unwrap_or_else(|_| vec![0]);
    let owners = if allowed.is_empty() { vec![0] } else { allowed };
    let p = Path::new(path);

    let Some(st) = c_stat(p, follow_symlinks) else {
        return json!({"ok": false, "reason": "stat_failed"}).to_string();
    };
    let fmt = st.st_mode & libc::S_IFMT;
    if !follow_symlinks && fmt == libc::S_IFLNK {
        return json!({"ok": false, "reason": "symlink"}).to_string();
    }
    if is_dir && fmt != libc::S_IFDIR {
        return json!({"ok": false, "reason": "not_dir"}).to_string();
    }
    if !is_dir && fmt != libc::S_IFREG {
        return json!({"ok": false, "reason": "not_reg"}).to_string();
    }
    if !owners.contains(&st.st_uid) || (st.st_mode & 0o022) != 0 {
        return json!({
            "ok": false,
            "reason": "untrusted_target",
            "uid": st.st_uid,
            "mode": st.st_mode & 0o7777,
        })
        .to_string();
    }

    let resolved = match fs::canonicalize(p) {
        Ok(r) => r,
        Err(_) => return json!({"ok": false, "reason": "resolve_failed"}).to_string(),
    };
    let mut cur = resolved.parent();
    while let Some(parent) = cur {
        let Some(pst) = c_stat(parent, true) else {
            return json!({"ok": false, "reason": "parent_stat_failed"}).to_string();
        };
        if owner_is_zero && !owners.contains(&pst.st_uid) {
            return json!({
                "ok": false,
                "reason": "parent_owner",
                "path": parent.to_string_lossy(),
            })
            .to_string();
        }
        if (pst.st_mode & 0o022) != 0 && parent != Path::new("/tmp") {
            return json!({
                "ok": false,
                "reason": "parent_writable",
                "path": parent.to_string_lossy(),
            })
            .to_string();
        }
        cur = parent.parent();
    }

    json!({
        "ok": true,
        "uid": st.st_uid,
        "mode": st.st_mode & 0o7777,
    })
    .to_string()
}

/// Check that `candidate` stays inside `boundary`, has no `..` or hidden `.` segment,
/// and has NO symlink at any intermediate component or target (`lstat`).
pub fn check_boundary_json(candidate: &str, boundary: &str) -> String {
    let cand = Path::new(candidate);
    let bound = Path::new(boundary);

    for comp in cand.components() {
        if matches!(comp, Component::ParentDir) {
            return json!({"ok": false, "reason": "traversal"}).to_string();
        }
    }

    let Ok(rel) = cand.strip_prefix(bound) else {
        return json!({"ok": false, "reason": "outside_boundary"}).to_string();
    };

    for comp in rel.components() {
        let s = comp.as_os_str().to_string_lossy();
        if s.starts_with('.') {
            return json!({"ok": false, "reason": "hidden_segment"}).to_string();
        }
    }

    let mut walk = PathBuf::from(bound);
    for comp in rel.components() {
        walk.push(comp);
        if let Some(st) = c_stat(&walk, false) {
            if (st.st_mode & libc::S_IFMT) == libc::S_IFLNK {
                return json!({
                    "ok": false,
                    "reason": "symlink_escape",
                    "path": walk.to_string_lossy(),
                })
                .to_string();
            }
        }
    }

    json!({
        "ok": true,
        "relative": rel.to_string_lossy(),
    })
    .to_string()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{PermissionsExt, symlink};

    #[test]
    fn test_credential_paths() {
        assert!(is_credential_path("/home/alice/.ssh/id_rsa"));
        assert!(is_credential_path("~/.gnupg/private-keys-v1.d/x"));
        assert!(is_credential_path("/home/alice/.codex/auth.json"));
        assert!(is_credential_path("/home/alice/.local/share/kwalletd/kdewallet.kwl"));
        assert!(is_credential_path("/etc/shadow"));
        assert!(is_credential_path("/tmp/proj/.env"));
        assert!(!is_credential_path("/tmp/proj/.env.example"));
        assert!(!is_credential_path("/home/alice/Belgeler/rapor.txt"));
    }

    #[test]
    fn test_boundary_and_symlink_rejection() {
        let base = std::env::temp_dir().join(format!("yaver_path_guard_{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(&base).unwrap();
        fs::set_permissions(&base, fs::Permissions::from_mode(0o700)).unwrap();
        let ws = base.join("ws");
        fs::create_dir_all(&ws).unwrap();
        fs::set_permissions(&ws, fs::Permissions::from_mode(0o700)).unwrap();
        let ok_file = ws.join("belge.txt");
        fs::write(&ok_file, "merhaba").unwrap();
        let outside = base.join("outside.txt");
        fs::write(&outside, "secret").unwrap();
        let link = ws.join("kacis");
        symlink(&outside, &link).unwrap();

        let ok_res: serde_json::Value =
            serde_json::from_str(&check_boundary_json(ok_file.to_str().unwrap(), ws.to_str().unwrap())).unwrap();
        assert_eq!(ok_res["ok"], true);

        let sym_res: serde_json::Value =
            serde_json::from_str(&check_boundary_json(link.to_str().unwrap(), ws.to_str().unwrap())).unwrap();
        assert_eq!(sym_res["ok"], false);
        assert_eq!(sym_res["reason"], "symlink_escape");

        let hid_res: serde_json::Value =
            serde_json::from_str(&check_boundary_json(ws.join(".env").to_str().unwrap(), ws.to_str().unwrap())).unwrap();
        assert_eq!(hid_res["ok"], false);
        assert_eq!(hid_res["reason"], "hidden_segment");

        let _ = fs::remove_dir_all(&base);
    }
}
