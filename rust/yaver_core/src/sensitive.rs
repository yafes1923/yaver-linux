//! Fast single-pass secret candidate pre-scanner + native PII masking (IBAN, TR phone, TCKN, Luhn).
//!
//! Bitmask returned by `fast_candidate_mask`:
//! - bit 0 (1):  PEM private key (`PRIVATE KEY`)
//! - bit 1 (2):  URL with credentials (`://` + `@`)
//! - bit 2 (4):  Known token/key prefix (`sk-`, `ghp_`, `AKIA`, `AIza`, `eyJ`, `ya29.`, etc.)
//! - bit 3 (8):  Bearer / Cookie / Labeled secret / ENV secret / .netrc / first-person / OTP
//! - bit 4 (16): Candidate payment card (13..19 digits with Luhn checksum)
//! - bit 5 (32): Candidate personal ID (IBAN, TR phone, or TCKN)

pub const BIT_PEM: u32 = 1 << 0;
pub const BIT_URL_LOGIN: u32 = 1 << 1;
pub const BIT_TOKEN: u32 = 1 << 2;
pub const BIT_STRUCTURED_SECRET: u32 = 1 << 3;
pub const BIT_CARD: u32 = 1 << 4;
pub const BIT_PERSONAL: u32 = 1 << 5;

/// Luhn check with >2 unique digits (matches Python `sensitive_text._luhn`).
pub fn luhn_valid_card(digits: &str) -> bool {
    let bytes = digits.as_bytes();
    if !(13..=19).contains(&bytes.len()) {
        return false;
    }
    if !matches!(bytes[0], b'3' | b'4' | b'5' | b'6') {
        return false;
    }
    let mut total: u32 = 0;
    let mut seen_mask: u16 = 0;
    for (i, &b) in bytes.iter().rev().enumerate() {
        if !b.is_ascii_digit() {
            return false;
        }
        let d = (b - b'0') as u32;
        seen_mask |= 1u16 << d;
        let mut n = d * (1 + (i as u32 & 1));
        if n > 9 {
            n -= 9;
        }
        total += n;
    }
    total.is_multiple_of(10) && seen_mask.count_ones() > 2
}

/// Turkish T.C. Kimlik Numarası validation (11 digits, non-zero first digit, two checksums).
pub fn tckn_valid(d: &str) -> bool {
    let b = d.as_bytes();
    if b.len() != 11 || b[0] == b'0' || !b.iter().all(|c| c.is_ascii_digit()) {
        return false;
    }
    let n = |i: usize| (b[i] - b'0') as i32;
    let odd_sum = n(0) + n(2) + n(4) + n(6) + n(8);
    let even_sum = n(1) + n(3) + n(5) + n(7);
    let c10 = (odd_sum * 7 - even_sum).rem_euclid(10);
    if c10 != n(9) {
        return false;
    }
    let sum10: i32 = (0..10).map(n).sum();
    (sum10 % 10) == n(10)
}

#[inline]
fn contains_ascii_ci(hay: &[u8], needle: &[u8]) -> bool {
    if needle.is_empty() || hay.len() < needle.len() {
        return false;
    }
    hay.windows(needle.len())
        .any(|w| w.eq_ignore_ascii_case(needle))
}

#[inline]
fn contains_bytes(hay: &[u8], needle: &[u8]) -> bool {
    if needle.is_empty() || hay.len() < needle.len() {
        return false;
    }
    hay.windows(needle.len()).any(|w| w == needle)
}

#[inline]
fn fold_turkish_ascii_lower(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            'I' | 'İ' | 'ı' => out.push('i'),
            'ç' | 'Ç' => out.push('c'),
            'ğ' | 'Ğ' => out.push('g'),
            'ö' | 'Ö' => out.push('o'),
            'ş' | 'Ş' => out.push('s'),
            'ü' | 'Ü' => out.push('u'),
            '\u{0307}' => {}
            c if c.is_ascii() => out.push(c.to_ascii_lowercase()),
            c => {
                for lc in c.to_lowercase() {
                    out.push(lc);
                }
            }
        }
    }
    out
}

#[inline]
fn is_ascii_ws(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\n' | b'\r' | 0x0b | 0x0c)
}

#[inline]
fn contains_ws_word_ci(hay: &[u8], word: &[u8], allow_colon_after: bool) -> bool {
    if word.is_empty() || hay.len() < word.len() + 1 {
        return false;
    }
    for i in 1..=hay.len().saturating_sub(word.len()) {
        if is_ascii_ws(hay[i - 1]) && hay[i..i + word.len()].eq_ignore_ascii_case(word) {
            let end = i + word.len();
            if end == hay.len() || is_ascii_ws(hay[end]) || (allow_colon_after && hay[end] == b':') {
                return true;
            }
        }
    }
    false
}

#[inline]
fn contains_bearer_ws_ci(hay: &[u8]) -> bool {
    let needle = b"bearer";
    if hay.len() < needle.len() + 1 {
        return false;
    }
    for i in 0..hay.len() - needle.len() {
        if hay[i..i + needle.len()].eq_ignore_ascii_case(needle) && is_ascii_ws(hay[i + needle.len()]) {
            return true;
        }
    }
    false
}

/// Fast single-pass candidate detector: if bit == 0, Python skips the corresponding regexes entirely.
pub fn fast_candidate_mask(text: &str) -> u32 {
    if text.is_empty() {
        return 0;
    }
    let b = text.as_bytes();
    let mut mask: u32 = 0;

    // 1. PEM
    if contains_bytes(b, b"PRIVATE KEY") {
        mask |= BIT_PEM;
    }

    // 2. URL login (`://` and `@`)
    if contains_bytes(b, b"://") && b.contains(&b'@') {
        mask |= BIT_URL_LOGIN;
    }

    // 3. Token prefixes
    const TOKEN_MARKERS: &[&[u8]] = &[
        b"sk-", b"rk-", b"pk-", b"nvapi-", b"gsk_", b"hf_", b"glpat-",
        b"ghp_", b"gho_", b"ghu_", b"ghs_", b"ghr_", b"github_pat_",
        b"AKIA", b"ASIA", b"AIza", b"xox", b"sk_live_", b"sk_test_",
        b"rk_live_", b"rk_test_", b"pk_live_", b"pk_test_", b"whsec_",
        b"npm_", b"dop_v1_", b"shpat_", b"shpss_", b"shpca_", b"shppa_",
        b"pypi-", b"SG.", b"AGE-SECRET-KEY-1", b":AA", b"ya29.", b"eyJ",
    ];
    for m in TOKEN_MARKERS {
        if contains_bytes(b, m) {
            mask |= BIT_TOKEN;
            break;
        }
    }

    // 4. Structured secrets (bearer, cookie, labeled, env, netrc, first-person, OTP)
    // Only fold UTF-8 Turkish when non-ASCII bytes are present (keeps pure-ASCII ultra fast).
    let folded_owned;
    let fb: &[u8] = if text.is_ascii() {
        b
    } else {
        folded_owned = fold_turkish_ascii_lower(text);
        folded_owned.as_bytes()
    };
    let has_sep = fb.contains(&b'=')
        || fb.contains(&b':')
        || contains_ws_word_ci(fb, b"su", true)
        || contains_ws_word_ci(fb, b"sudur", true);

    const STRUCT_MARKERS_CI: &[&[u8]] = &[
        b"bearer", b"cookie", b"parola", b"sifre",
        b"password", b"passwd", b"passphrase", b"pwd", b"cvv", b"cvc",
        b"api", b"gizli", b"token", b"belirtec", b"secret", b"private",
        b"session", b"machine", b"login", b"otp", b"kod", b"verification",
        b"anahtar", b"dogrulama", b"onay", b"guvenlik", b"giris", b"sms", b"kullanimlik",
    ];
    if has_sep {
        for m in STRUCT_MARKERS_CI {
            if contains_ascii_ci(fb, m) {
                mask |= BIT_STRUCTURED_SECRET;
                break;
            }
        }
        if (mask & BIT_STRUCTURED_SECRET) == 0 && b.contains(&b'=') {
            const ENV_MARKERS: &[&[u8]] = &[b"_PASS", b"_TOKEN=", b"_SECRET=", b"_KEY="];
            for m in ENV_MARKERS {
                if contains_bytes(b, m) {
                    mask |= BIT_STRUCTURED_SECRET;
                    break;
                }
            }
        }
    } else {
        if contains_bearer_ws_ci(fb) {
            mask |= BIT_STRUCTURED_SECRET;
        } else {
            const NO_SEP_MARKERS: &[&[u8]] = &[
                b"parolam", b"sifrem", b"login", b"machine",
                b"otp", b"kod", b"sifre", b"verification",
            ];
            for m in NO_SEP_MARKERS {
                if contains_ascii_ci(fb, m) {
                    mask |= BIT_STRUCTURED_SECRET;
                    break;
                }
            }
        }
    }

    // 5. Card / Personal digit scan (single linear scan over bytes)
    let mut digit_run: usize = 0;
    let mut sep_digit_run: usize = 0;
    for &ch in b {
        if ch.is_ascii_digit() {
            digit_run += 1;
            sep_digit_run += 1;
            if digit_run >= 10 {
                mask |= BIT_PERSONAL;
            }
            if sep_digit_run >= 13 {
                mask |= BIT_CARD;
            }
        } else if ch == b' ' || ch == b'-' || ch == b'(' || ch == b')' || ch == b'+' {
            digit_run = 0;
            if sep_digit_run >= 10 {
                mask |= BIT_PERSONAL;
            }
        } else {
            digit_run = 0;
            sep_digit_run = 0;
        }
    }
    if (mask & BIT_PERSONAL) == 0 && contains_ascii_ci(b, b"tr") && b.iter().filter(|c| c.is_ascii_digit()).count() >= 20 {
        mask |= BIT_PERSONAL;
    }

    mask
}

#[inline]
fn is_py_word_char(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

#[inline]
fn is_word_before(text: &str, idx: usize) -> bool {
    match text[..idx].chars().next_back() {
        Some(c) => is_py_word_char(c),
        None => false,
    }
}

#[inline]
fn is_word_after(text: &str, end: usize) -> bool {
    match text[end..].chars().next() {
        Some(c) => is_py_word_char(c),
        None => false,
    }
}

#[inline]
fn is_word_or_sep_before(text: &str, idx: usize) -> bool {
    match text[..idx].chars().next_back() {
        Some(c) => is_py_word_char(c) || matches!(c, '.' | ',' | '-'),
        None => false,
    }
}

#[inline]
fn is_word_after_num(text: &str, end: usize) -> bool {
    let mut it = text[end..].chars();
    let Some(next) = it.next() else {
        return false;
    };
    if is_py_word_char(next) || next == '-' {
        return true;
    }
    if (next == '.' || next == ',')
        && let Some(after) = it.next()
        && after.is_ascii_digit()
    {
        return true;
    }
    false
}

/// Native Rust replacement for `sensitive_text.mask_personal()` (IBAN, TR phone, TCKN).
pub fn mask_personal(text: &str) -> String {
    if text.is_empty() {
        return String::new();
    }
    let mut s = mask_iban(text);
    s = mask_tr_phone(&s);
    mask_tckn(&s)
}

fn mask_iban(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if i + 26 <= b.len()
            && text.is_char_boundary(i)
            && (b[i] == b'T' || b[i] == b't')
            && (b[i + 1] == b'R' || b[i + 1] == b'r')
            && !is_word_before(text, i)
            && b[i + 2].is_ascii_digit()
            && b[i + 3].is_ascii_digit()
        {
            // Expect 5 groups of [optional space + 4 digits], then [optional space + 2 digits]
            let mut pos = i + 4;
            let mut ok = true;
            for _ in 0..5 {
                if pos < b.len() && b[pos] == b' ' {
                    pos += 1;
                }
                if pos + 4 <= b.len() && b[pos..pos + 4].iter().all(|c| c.is_ascii_digit()) {
                    pos += 4;
                } else {
                    ok = false;
                    break;
                }
            }
            if ok {
                if pos < b.len() && b[pos] == b' ' {
                    pos += 1;
                }
                if pos + 2 <= b.len()
                    && b[pos].is_ascii_digit()
                    && b[pos + 1].is_ascii_digit()
                    && !is_word_after(text, pos + 2)
                {
                    out.push_str("[IBAN gizlendi]");
                    i = pos + 2;
                    continue;
                }
            }
        }
        let ch = text[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

fn mask_tr_phone(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        let mut matched_end: Option<usize> = None;
        if text.is_char_boundary(i) && !is_word_or_sep_before(text, i) {
            let mut pos = i;
            let prefix_ok = if pos + 3 <= b.len() && &b[pos..pos + 3] == b"+90" {
                pos += 3;
                if pos < b.len() && (b[pos] == b' ' || b[pos] == b'-') {
                    pos += 1;
                }
                true
            } else if b[pos] == b'0' {
                pos += 1;
                true
            } else {
                false
            };
            if prefix_ok {
                if pos < b.len() && b[pos] == b'(' {
                    pos += 1;
                }
                if pos + 3 <= b.len() && b[pos] == b'5' && b[pos + 1].is_ascii_digit() && b[pos + 2].is_ascii_digit() {
                    pos += 3;
                    if pos < b.len() && b[pos] == b')' {
                        pos += 1;
                    }
                    if pos < b.len() && (b[pos] == b' ' || b[pos] == b'-') {
                        pos += 1;
                    }
                    if pos + 3 <= b.len() && b[pos..pos + 3].iter().all(|c| c.is_ascii_digit()) {
                        pos += 3;
                        if pos < b.len() && (b[pos] == b' ' || b[pos] == b'-') {
                            pos += 1;
                        }
                        if pos + 2 <= b.len() && b[pos..pos + 2].iter().all(|c| c.is_ascii_digit()) {
                            pos += 2;
                            if pos < b.len() && (b[pos] == b' ' || b[pos] == b'-') {
                                pos += 1;
                            }
                            if pos + 2 <= b.len()
                                && b[pos..pos + 2].iter().all(|c| c.is_ascii_digit())
                                && !is_word_after_num(text, pos + 2)
                            {
                                matched_end = Some(pos + 2);
                            }
                        }
                    }
                }
            }
        }
        if let Some(end) = matched_end {
            out.push_str("[telefon gizlendi]");
            i = end;
        } else {
            let ch = text[i..].chars().next().unwrap();
            out.push(ch);
            i += ch.len_utf8();
        }
    }
    out
}

fn mask_tckn(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if i + 11 <= b.len()
            && text.is_char_boundary(i)
            && (b'1'..=b'9').contains(&b[i])
            && !is_word_or_sep_before(text, i)
            && b[i..i + 11].iter().all(|c| c.is_ascii_digit())
            && !is_word_after_num(text, i + 11)
        {
            if let Ok(slice_str) = std::str::from_utf8(&b[i..i + 11])
                && tckn_valid(slice_str)
            {
                out.push_str("[kimlik no gizlendi]");
                i += 11;
                continue;
            }
        }
        let ch = text[i..].chars().next().unwrap();
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_tckn_and_iban() {
        assert!(tckn_valid("10000000146"));
        assert!(!tckn_valid("10000000147"));
        assert_eq!(
            mask_personal("IBAN TR33 0006 1005 1978 6457 8413 26 tel 0532 123 45 67 tc 10000000146"),
            "IBAN [IBAN gizlendi] tel [telefon gizlendi] tc [kimlik no gizlendi]"
        );
    }

    #[test]
    fn test_fast_mask_ordinary() {
        assert_eq!(fast_candidate_mask("Merhaba Yaver, bugun hava nasil?"), 0);
        assert_ne!(fast_candidate_mask("sk-proj-1234567890abcdef123456") & BIT_TOKEN, 0);
        assert_ne!(fast_candidate_mask("Bearer\tabcdefghijkl1234") & BIT_STRUCTURED_SECRET, 0);
        assert_ne!(fast_candidate_mask("parola\nşu 12345") & BIT_STRUCTURED_SECRET, 0);
    }
}
