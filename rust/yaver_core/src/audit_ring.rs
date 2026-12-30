//! Bounded JSONL ring-buffer audit logger with SHA-256 hash chaining + ALPM log parser.

use crate::file_scan::sha256_bytes;
use serde_json::{Map, Value, json};
use std::ffi::CString;
use std::fs;
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};

const GENESIS_HASH: &str = "0000000000000000000000000000000000000000000000000000000000000000";
static TMP_SEQ: AtomicU64 = AtomicU64::new(0);

fn canonical_payload_for_hash(obj: &Map<String, Value>) -> String {
    let mut keys: Vec<&String> = obj
        .keys()
        .filter(|k| k.as_str() != "_prev_hash" && k.as_str() != "_chain_hash")
        .collect();
    keys.sort();
    let mut clean = Map::new();
    for k in keys {
        clean.insert(k.clone(), obj[k].clone());
    }
    Value::Object(clean).to_string()
}

/// Append a JSON object entry into a bounded ring-buffer JSONL file atomically (`0o600`, `O_NOFOLLOW`),
/// optionally maintaining a SHA-256 integrity chain across entries.
pub fn append_jsonl_ring_json(
    path: &str,
    entry_json: &str,
    max_entries: usize,
    with_chain: bool,
) -> String {
    let cap = max_entries.max(1);
    let Ok(mut entry_obj) = serde_json::from_str::<Map<String, Value>>(entry_json) else {
        return json!({"ok": false, "error": "invalid_entry_json"}).to_string();
    };

    let target = Path::new(path);
    if let Some(parent) = target.parent()
        && let Err(_) = fs::create_dir_all(parent)
    {
        return json!({"ok": false, "error": "mkdir_failed"}).to_string();
    }

    let mut lines: Vec<String> = match fs::symlink_metadata(target) {
        Ok(meta) => {
            if meta.file_type().is_symlink() {
                return json!({"ok": false, "error": "symlink_target"}).to_string();
            }
            if !meta.file_type().is_file() {
                return json!({"ok": false, "error": "not_regular_file"}).to_string();
            }
            fs::read_to_string(target)
                .map(|raw| raw.lines().filter(|l| !l.trim().is_empty()).map(str::to_string).collect())
                .unwrap_or_default()
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Vec::new(),
        Err(_) => return json!({"ok": false, "error": "stat_failed"}).to_string(),
    };

    if with_chain {
        let prev_hash = lines
            .last()
            .and_then(|ln| serde_json::from_str::<Map<String, Value>>(ln).ok())
            .and_then(|m| m.get("_chain_hash").and_then(|v| v.as_str()).map(str::to_string))
            .unwrap_or_else(|| GENESIS_HASH.to_string());
        let canonical = canonical_payload_for_hash(&entry_obj);
        let chain_input = format!("{prev_hash}|{canonical}");
        let chain_hash = sha256_bytes(chain_input.as_bytes());
        entry_obj.insert("_prev_hash".to_string(), Value::String(prev_hash));
        entry_obj.insert("_chain_hash".to_string(), Value::String(chain_hash));
    }

    let new_line = Value::Object(entry_obj).to_string();
    lines.push(new_line);
    if lines.len() > cap {
        let drop_n = lines.len() - cap;
        lines.drain(0..drop_n);
    }

    let seq = TMP_SEQ.fetch_add(1, Ordering::Relaxed);
    let fname = target.file_name().and_then(|n| n.to_str()).unwrap_or("audit");
    let tmp_path = target.with_file_name(format!(".{fname}.{}.{seq}.tmp", std::process::id()));
    let mut file = match fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC)
        .open(&tmp_path)
    {
        Ok(f) => f,
        Err(_) => return json!({"ok": false, "error": "open_tmp_failed"}).to_string(),
    };
    let mut payload = lines.join("\n");
    payload.push('\n');
    if file.write_all(payload.as_bytes()).is_err() {
        let _ = fs::remove_file(&tmp_path);
        return json!({"ok": false, "error": "write_failed"}).to_string();
    }
    drop(file);

    if fs::rename(&tmp_path, target).is_err() {
        let _ = fs::remove_file(&tmp_path);
        return json!({"ok": false, "error": "rename_failed"}).to_string();
    }
    if let Ok(c_target) = CString::new(path) {
        unsafe { libc::chmod(c_target.as_ptr(), 0o600) };
    }

    json!({"ok": true, "count": lines.len()}).to_string()
}

/// Verify SHA-256 hash chain across JSONL lines (accepts either a JSON array of strings or raw JSONL text).
pub fn verify_chain_json(input: &str) -> String {
    let lines: Vec<String> = if let Ok(arr) = serde_json::from_str::<Vec<String>>(input) {
        arr
    } else {
        input
            .lines()
            .filter(|l| !l.trim().is_empty())
            .map(str::to_string)
            .collect()
    };

    let mut expected_prev: Option<String> = None;
    for (idx, line) in lines.iter().enumerate() {
        let Ok(obj) = serde_json::from_str::<Map<String, Value>>(line) else {
            return json!({"ok": false, "count": lines.len(), "broken_index": idx, "error": "invalid_json"}).to_string();
        };
        let Some(prev) = obj.get("_prev_hash").and_then(|v| v.as_str()) else {
            return json!({"ok": false, "count": lines.len(), "broken_index": idx, "error": "missing_prev_hash"}).to_string();
        };
        let Some(chain) = obj.get("_chain_hash").and_then(|v| v.as_str()) else {
            return json!({"ok": false, "count": lines.len(), "broken_index": idx, "error": "missing_chain_hash"}).to_string();
        };
        if let Some(ref exp) = expected_prev
            && prev != exp
        {
            return json!({"ok": false, "count": lines.len(), "broken_index": idx, "error": "prev_hash_mismatch"}).to_string();
        }
        let canonical = canonical_payload_for_hash(&obj);
        let recomputed = sha256_bytes(format!("{prev}|{canonical}").as_bytes());
        if recomputed != chain {
            return json!({"ok": false, "count": lines.len(), "broken_index": idx, "error": "chain_hash_mismatch"}).to_string();
        }
        expected_prev = Some(chain.to_string());
    }

    json!({"ok": true, "count": lines.len(), "broken_index": -1}).to_string()
}

fn contains_word_ci(hay: &str, word: &str) -> bool {
    let hb = hay.as_bytes();
    let wb = word.as_bytes();
    if wb.is_empty() || hb.len() < wb.len() {
        return false;
    }
    for i in 0..=hb.len() - wb.len() {
        if hb[i..i + wb.len()].eq_ignore_ascii_case(wb) {
            let before_ok = i == 0 || !(hb[i - 1].is_ascii_alphanumeric() || hb[i - 1] == b'_');
            let after_idx = i + wb.len();
            let after_ok = after_idx == hb.len() || !(hb[after_idx].is_ascii_alphanumeric() || hb[after_idx] == b'_');
            if before_ok && after_ok {
                return true;
            }
        }
    }
    false
}

fn has_reboot_notice(note: &str) -> bool {
    let lower = note.to_ascii_lowercase();
    let mut pos = 0;
    while let Some(rel) = lower[pos..].find("reboot") {
        let idx = pos + rel;
        let before_ok = idx == 0 || !(lower.as_bytes()[idx - 1].is_ascii_alphanumeric() || lower.as_bytes()[idx - 1] == b'_');
        let after = &lower[idx + 6..];
        if before_ok
            && (after.starts_with(" recommended")
                || after.starts_with(" required")
                || after.starts_with(" is recommended")
                || after.starts_with(" is required"))
        {
            let rest_len = if after.starts_with(" is ") {
                if after.starts_with(" is recommended") { 15 } else { 12 }
            } else if after.starts_with(" recommended") {
                12
            } else {
                9
            };
            let tail = &after[rest_len..];
            if tail.is_empty() || !(tail.as_bytes()[0].is_ascii_alphanumeric() || tail.as_bytes()[0] == b'_') {
                return true;
            }
        }
        pos = idx + 6;
    }
    false
}

fn starts_with_prefix_ci(s: &str, prefixes: &[&str]) -> bool {
    let trimmed = s.trim_start();
    let after_arrow = if let Some(rest) = trimmed.strip_prefix("==>") {
        rest.trim_start()
    } else {
        trimmed
    };
    let lower = after_arrow.to_lowercase();
    prefixes.iter().any(|p| lower.starts_with(p))
}

fn clip_chars(s: &str, max_chars: usize) -> String {
    s.chars().take(max_chars).collect()
}

/// Parse `/var/log/pacman.log` delta lines matching `actions.transaction_log.TransactionLog.read`.
pub fn parse_alpm_log_json(data: &str) -> String {
    let mut completed = false;
    let mut hook_failed = false;
    let mut reboot = false;
    let mut warnings: Vec<String> = Vec::new();

    for row in data.lines() {
        let line = match row.split_once("] ") {
            Some((_, rest)) => rest,
            None => "",
        };
        if line == "[ALPM] transaction completed" {
            completed = true;
        }
        if let Some(rest) = line.strip_prefix("[ALPM-SCRIPTLET] ") {
            let note = rest.trim();
            if has_reboot_notice(note) {
                reboot = true;
            }
            if starts_with_prefix_ci(note, &["warning:", "uyarı:"]) && warnings.len() < 12 {
                warnings.push(clip_chars(note, 400));
            }
            if starts_with_prefix_ci(note, &["error:", "hata:"]) {
                hook_failed = true;
                if warnings.len() < 12 {
                    warnings.push(clip_chars(note, 400));
                }
            }
        } else if line.contains("[ALPM]")
            && (contains_word_ci(line, "failed") || contains_word_ci(line, "returned non-zero"))
        {
            hook_failed = true;
            if warnings.len() < 12 {
                warnings.push(clip_chars(line, 400));
            }
        }
    }

    json!({
        "completed": completed,
        "hook_failed": hook_failed,
        "reboot": reboot,
        "warnings": warnings,
    })
    .to_string()
}

#[inline]
fn is_hex(b: u8) -> bool {
    b.is_ascii_hexdigit()
}

#[inline]
fn is_mac_char(b: u8) -> bool {
    is_hex(b) || b == b':' || b == b'-'
}

/// Mask 6-octet MAC addresses and UFW `MAC=` 6..14-octet headers (exact parity with `diagnostics.mask_mac_addresses`).
pub fn mask_mac_addresses(text: &str) -> String {
    if text.is_empty() {
        return String::new();
    }
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;

    // Pass 1: UFW MAC=
    while i < b.len() {
        if i + 21 <= b.len()
            && (i == 0 || !(b[i - 1].is_ascii_alphanumeric() || b[i - 1] == b'_'))
            && b[i..i + 4].eq_ignore_ascii_case(b"MAC=")
            && is_hex(b[i + 4])
            && is_hex(b[i + 5])
        {
            let mut pos = i + 6;
            let mut pairs = 0usize;
            while pairs < 13 && pos + 3 <= b.len() && b[pos] == b':' && is_hex(b[pos + 1]) && is_hex(b[pos + 2]) {
                pos += 3;
                pairs += 1;
            }
            if pairs >= 5 && (pos == b.len() || !(b[pos].is_ascii_alphanumeric() || b[pos] == b'_')) {
                out.push_str(&text[i..i + 4]);
                out.push_str("[MAC gizlendi]");
                i = pos;
                continue;
            }
        }
        let ch = text[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }

    // Pass 2: Standard 6-octet MAC addresses
    let b2 = out.as_bytes();
    let mut out2 = String::with_capacity(out.len());
    i = 0;
    while i < b2.len() {
        if i + 17 <= b2.len()
            && out.is_char_boundary(i)
            && (i == 0 || !is_mac_char(b2[i - 1]))
            && is_hex(b2[i])
            && is_hex(b2[i + 1])
            && (b2[i + 2] == b':' || b2[i + 2] == b'-')
        {
            let mut pos = i + 2;
            let mut ok = true;
            for _ in 0..5 {
                if pos + 3 <= b2.len()
                    && (b2[pos] == b':' || b2[pos] == b'-')
                    && is_hex(b2[pos + 1])
                    && is_hex(b2[pos + 2])
                {
                    pos += 3;
                } else {
                    ok = false;
                    break;
                }
            }
            if ok && (pos == b2.len() || !is_mac_char(b2[pos])) {
                out2.push_str("[MAC gizlendi]");
                i = pos;
                continue;
            }
        }
        let ch = out[i..].chars().next().unwrap();
        out2.push(ch);
        i += ch.len_utf8();
    }

    out2
}

/// Strip ANSI OSC/CSI sequences and non-printable control characters (preserving `\n` and `\t`).
pub fn strip_ansi_and_ctrl(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == 0x1b && i + 1 < b.len() {
            if b[i + 1] == b']' {
                // OSC: \x1b] ... (\x07 | \x1b\\)
                let mut j = i + 2;
                while j < b.len() {
                    if b[j] == 0x07 {
                        j += 1;
                        break;
                    }
                    if b[j] == 0x1b && j + 1 < b.len() && b[j + 1] == b'\\' {
                        j += 2;
                        break;
                    }
                    j += 1;
                }
                i = j;
                continue;
            } else if b[i + 1] == b'[' {
                // CSI: \x1b[ [0-?]* [ -/]* [@-~]
                let mut j = i + 2;
                while j < b.len() && (0x30..=0x3f).contains(&b[j]) {
                    j += 1;
                }
                while j < b.len() && (0x20..=0x2f).contains(&b[j]) {
                    j += 1;
                }
                if j < b.len() && (0x40..=0x7e).contains(&b[j]) {
                    i = j + 1;
                    continue;
                }
            }
        }
        let ch = text[i..].chars().next().unwrap();
        if ch == '\n' || ch == '\t' || (ch as u32) >= 32 {
            out.push(ch);
        }
        i += ch.len_utf8();
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_ring_and_chain_verification() {
        let p = std::env::temp_dir().join(format!("yaver_audit_ring_{}.jsonl", std::process::id()));
        let _ = fs::remove_file(&p);

        for i in 0..5 {
            let res: Value = serde_json::from_str(&append_jsonl_ring_json(
                p.to_str().unwrap(),
                &json!({"seq": i, "workload": "idle"}).to_string(),
                3,
                true,
            ))
            .unwrap();
            assert_eq!(res["ok"], true);
        }

        let content = fs::read_to_string(&p).unwrap();
        let lines: Vec<&str> = content.lines().collect();
        assert_eq!(lines.len(), 3);

        let verify: Value = serde_json::from_str(&verify_chain_json(&content)).unwrap();
        assert_eq!(verify["ok"], true);
        assert_eq!(verify["count"], 3);

        // Tamper one field and confirm chain fails
        let tampered = content.replacen("\"seq\":3", "\"seq\":99", 1);
        let bad: Value = serde_json::from_str(&verify_chain_json(&tampered)).unwrap();
        assert_eq!(bad["ok"], false);
        assert_eq!(bad["broken_index"], 1);

        let _ = fs::remove_file(&p);
    }

    #[test]
    fn test_dangling_symlink_rejected() {
        let base = std::env::temp_dir();
        let link = base.join(format!("yaver_dangling_audit_{}.jsonl", std::process::id()));
        let missing = base.join(format!("yaver_nonexistent_target_{}.jsonl", std::process::id()));
        let _ = fs::remove_file(&link);
        let _ = fs::remove_file(&missing);
        std::os::unix::fs::symlink(&missing, &link).unwrap();

        let res: Value = serde_json::from_str(&append_jsonl_ring_json(
            link.to_str().unwrap(),
            &json!({"seq": 1}).to_string(),
            5,
            false,
        ))
        .unwrap();
        assert_eq!(res["ok"], false);
        assert_eq!(res["error"], "symlink_target");
        assert!(!missing.exists());

        let _ = fs::remove_file(&link);
    }

    #[test]
    fn test_alpm_and_mac_mask() {
        let log = "[2026] [ALPM] transaction completed\n[2026] [ALPM-SCRIPTLET] warning: reboot recommended\n";
        let res: Value = serde_json::from_str(&parse_alpm_log_json(log)).unwrap();
        assert_eq!(res["completed"], true);
        assert_eq!(res["reboot"], true);
        assert_eq!(res["warnings"][0], "warning: reboot recommended");

        assert_eq!(
            mask_mac_addresses("aa:bb:cc:dd:ee:ff MAC=01:02:03:04:05:06:07:08"),
            "[MAC gizlendi] MAC=[MAC gizlendi]"
        );
    }
}
