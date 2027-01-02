//! File search for `FileOperationService`. `find_files`: names, level by level, links and dot names left out.
//! `search_text`: whether a file that Python has checked and read can hold the words at all.

use serde_json::Value;
use std::collections::VecDeque;
use std::ffi::OsString;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::path::PathBuf;
use std::time::{Duration, Instant};

/// Python side of the search: a name asks for its rank (-1 none, 0 exact, 1 loose), a null pointer asks "cancelled?".
pub type AskPython = extern "C" fn(*const u8, usize) -> i32;

const POLL: Duration = Duration::from_millis(20);

struct Wanted {
    needle: String,
    words: Vec<String>,
}

/// `(name.casefold(), _find_key(name))`, or None for a letter whose folding is left to Python's Unicode tables.
fn fold_name(name: &str) -> Option<(String, String)> {
    let mut exact = String::with_capacity(name.len() + 2);
    let mut key = String::with_capacity(name.len());
    for c in name.chars() {
        let (low, plain) = match c {
            ' ' | '\t'..='\r' | '\x1c'..='\x1f' | '_' | '-' | '.' => (c, Some(' ')),
            '\0'..='\x7f' => (c.to_ascii_lowercase(), Some(c.to_ascii_lowercase())),
            'ç' | 'Ç' => ('ç', Some('c')),
            'ğ' | 'Ğ' => ('ğ', Some('g')),
            'ö' | 'Ö' => ('ö', Some('o')),
            'ş' | 'Ş' => ('ş', Some('s')),
            'ü' | 'Ü' => ('ü', Some('u')),
            'ı' => ('ı', Some('i')),
            'İ' => {
                exact.push('i');
                key.push('i');
                ('\u{307}', None)
            }
            '\u{306}' | '\u{307}' | '\u{308}' | '\u{327}' => (c, None), // ğ, i, ö/ü and ç/ş written in two parts
            _ => return None,
        };
        exact.push(low);
        key.extend(plain);
    }
    Some((exact, key))
}

impl Wanted {
    fn rank(&self, name: &[u8], ask: AskPython) -> i32 {
        let Some((exact, key)) = std::str::from_utf8(name).ok().and_then(fold_name) else {
            return ask(name.as_ptr(), name.len());
        };
        if exact.contains(&self.needle) {
            0
        } else if !self.words.is_empty() && self.words.iter().all(|w| key.contains(w.as_str())) {
            1
        } else {
            -1
        }
    }
}

/// Python sorts by code point, where an undecodable byte is U+DC80..U+DCFF.
fn code_points(name: &[u8]) -> Vec<u32> {
    let mut out = Vec::with_capacity(name.len());
    for part in name.utf8_chunks() {
        out.extend(part.valid().chars().map(u32::from));
        out.extend(part.invalid().iter().map(|&b| 0xDC00 + u32::from(b)));
    }
    out
}

/// A JSON string that Python's `json.loads` turns into the same `str` as `os.fsdecode`.
fn push_json_path(out: &mut String, path: &[u8]) {
    out.push('"');
    for part in path.utf8_chunks() {
        for c in part.valid().chars() {
            match c {
                '"' | '\\' => out.extend(['\\', c]),
                c if c < ' ' => out.push_str(&format!("\\u{:04x}", c as u32)),
                c => out.push(c),
            }
        }
        for b in part.invalid() {
            out.push_str(&format!("\\udc{b:02x}"));
        }
    }
    out.push('"');
}

/// Visible entries in Python's order; the type is None where it could not be read.
fn visible_entries(dir: &PathBuf) -> std::io::Result<Vec<(OsString, Option<std::fs::FileType>)>> {
    let mut entries = Vec::new();
    for entry in std::fs::read_dir(dir)? {
        let entry = entry?;
        let name = entry.file_name();
        if !name.as_bytes().starts_with(b".") {
            entries.push((name, entry.file_type().ok()));
        }
    }
    if entries.iter().all(|(name, _)| name.to_str().is_some()) {
        entries.sort_unstable_by(|a, b| a.0.cmp(&b.0));
    } else {
        entries.sort_by_cached_key(|(name, _)| code_points(name.as_bytes()));
    }
    Ok(entries)
}

pub fn find_names_json(request: &str, ask: AskPython) -> Option<String> {
    let started = Instant::now();
    let request: Value = serde_json::from_str(request).ok()?;
    let strings = |key: &str| -> Option<Vec<String>> {
        request.get(key)?.as_array()?.iter().map(|v| v.as_str().map(str::to_owned)).collect()
    };
    let wanted = Wanted { needle: request.get("needle")?.as_str()?.to_owned(), words: strings("words")? };
    let bulky_names = strings("bulky")?;
    let limit = request.get("limit")?.as_u64()? as usize;
    let max_entries = request.get("max_entries")?.as_u64()?;
    let seconds = Duration::try_from_secs_f64(request.get("seconds")?.as_f64()?).ok()?;

    let mut near = VecDeque::from([PathBuf::from(request.get("base")?.as_str()?)]);
    let mut bulky: VecDeque<PathBuf> = VecDeque::new();
    let mut found: [Vec<(PathBuf, bool)>; 2] = Default::default(); // by rank; more than `limit` of one is never shown
    let (mut scanned, mut complete, mut cancelled) = (0u64, true, false);
    let mut next_poll = started;
    while !near.is_empty() || !bulky.is_empty() {
        let now = Instant::now();
        if now >= next_poll {
            if ask(std::ptr::null(), 0) == 1 {
                cancelled = true;
                break;
            }
            next_poll = now + POLL;
        }
        if scanned > max_entries || now - started > seconds {
            complete = false;
            break;
        }
        if found[0].len() >= limit {
            break;
        }
        let Some(dir) = near.pop_front().or_else(|| bulky.pop_front()) else { break };
        let Ok(entries) = visible_entries(&dir) else { continue };
        for (name, kind) in entries {
            scanned += 1;
            let Some(kind) = kind.filter(|k| !k.is_symlink()) else { continue };
            let rank = wanted.rank(name.as_bytes(), ask);
            if kind.is_dir() {
                let is_bulky = bulky_names.iter().any(|b| b.as_bytes() == name.as_bytes());
                (if is_bulky { &mut bulky } else { &mut near }).push_back(dir.join(&name));
            }
            if let Some(hits) = usize::try_from(rank).ok().and_then(|r| found.get_mut(r))
                && hits.len() < limit
            {
                hits.push((dir.join(&name), kind.is_dir()));
            }
        }
    }

    let mut out = format!("{{\"scanned\":{scanned},\"complete\":{complete},\"cancelled\":{cancelled},\"found\":[");
    for (i, (path, is_dir)) in found.into_iter().flatten().take(limit).enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push('[');
        push_json_path(&mut out, &path.into_os_string().into_vec());
        out.push_str(if is_dir { ",true]" } else { ",false]" });
    }
    out.push_str("]}");
    Some(out)
}

/// `search_text`'s comparison form of one letter; None where only Python's Unicode tables know it.
fn fold_letter(c: char) -> Option<char> {
    Some(match c {
        '\0'..='\x7f' => c.to_ascii_lowercase(),
        'İ' | 'ı' => 'i',
        'Ğ' => 'ğ',
        'Ş' => 'ş',
        'À'..='Ö' | 'Ø'..='Þ' => char::from_u32(c as u32 + 32)?,
        'µ' | 'ß' => return None,
        '\u{80}'..='ÿ' | 'ğ' | 'ş' => c,
        // Accents, punctuation, arrows, mathematics, boxes and pictures have no case.
        '\u{300}'..='\u{344}' | '\u{2000}'..='\u{20cf}' | '\u{2190}'..='\u{24b5}' | '\u{2500}'..='\u{2bff}' => c,
        '\u{fe0f}' | '\u{feff}' | '\u{fffd}' | '\u{1f300}'..='\u{1faff}' => c,
        _ => return None,
    })
}

/// Bit i: the folded text holds `words[i]`, which is folded already. -1: Python has to look itself.
pub fn words_in_text(text: &[u8], words_json: &str) -> i32 {
    let (Ok(text), Ok(words)) = (std::str::from_utf8(text), serde_json::from_str::<Vec<String>>(words_json)) else {
        return -1;
    };
    if words.len() > 30 {
        return -1;
    }
    let mut folded = String::with_capacity(text.len());
    for c in text.chars() {
        match fold_letter(c) {
            Some(c) => folded.push(c),
            None => return -1,
        }
    }
    words.iter().enumerate().filter(|(_, w)| folded.contains(w.as_str())).map(|(i, _)| 1 << i).sum()
}

#[cfg(test)]
mod tests {
    use super::*;

    extern "C" fn nothing(_: *const u8, _: usize) -> i32 {
        -1
    }

    #[test]
    fn test_turkish_names_and_unknown_letters() {
        assert_eq!(fold_name("GÜNEŞ_Rozeti.SVG"), Some(("güneş_rozeti.svg".into(), "gunes rozeti svg".into())));
        assert_eq!(fold_name("İIı"), Some(("i\u{307}iı".into(), "iii".into())));
        assert_eq!(fold_name("Straße"), None);
        let wanted = Wanted { needle: "güneş rozeti".into(), words: vec!["gunes".into(), "rozeti".into()] };
        assert_eq!(wanted.rank("Güneş Rozeti.svg".as_bytes(), nothing), 0);
        assert_eq!(wanted.rank(b"rozeti-gunes", nothing), 1);
        assert_eq!(wanted.rank(b"gunes", nothing), -1);
    }

    #[test]
    fn test_words_in_text() {
        assert_eq!(words_in_text("IŞIK İstanbul — ÖĞÜT".as_bytes(), r#"["işik","istanbul","yok","öğüt"]"#), 0b1011);
        assert_eq!(words_in_text("Straße".as_bytes(), r#"["a"]"#), -1);
        assert_eq!(words_in_text(b"a\xff", r#"["a"]"#), -1);
        assert_eq!(words_in_text(b"", r#"["a"]"#), 0);
    }

    #[test]
    fn test_undecodable_names_and_bad_requests() {
        let mut out = String::new();
        push_json_path(&mut out, b"a\"\xff\n");
        assert_eq!(out, "\"a\\\"\\udcff\\u000a\"");
        assert_eq!(code_points(b"a\xff"), vec![0x61, 0xDCFF]);
        assert!(find_names_json("{}", nothing).is_none());
        assert!(find_names_json(r#"{"base":"/\udcff"}"#, nothing).is_none());
    }
}
