//! Turkish-aware string folding and Optimal String Alignment (Damerau-Levenshtein).

use serde_json::json;

#[inline]
pub fn max_edit_distance(len: usize) -> usize {
    if len <= 3 {
        0
    } else if len <= 7 {
        1
    } else {
        2
    }
}

/// Optimal String Alignment (Damerau-Levenshtein) distance with optional early-exit limit.
pub fn damerau_levenshtein(a: &str, b: &str, limit: Option<usize>) -> usize {
    if a == b {
        return 0;
    }
    let ac: Vec<char> = a.chars().collect();
    let bc: Vec<char> = b.chars().collect();
    let la = ac.len();
    let lb = bc.len();
    if la == 0 {
        return lb;
    }
    if lb == 0 {
        return la;
    }
    if let Some(lim) = limit
        && la.abs_diff(lb) > lim
    {
        return lim + 1;
    }

    let mut prev2 = vec![0usize; lb + 1];
    let mut prev1: Vec<usize> = (0..=lb).collect();
    let mut cur = vec![0usize; lb + 1];

    for i in 1..=la {
        cur[0] = i;
        let ca = ac[i - 1];
        let mut row_min = i;
        for j in 1..=lb {
            let cb = bc[j - 1];
            let cost = usize::from(ca != cb);
            let mut val = (prev1[j] + 1)
                .min(cur[j - 1] + 1)
                .min(prev1[j - 1] + cost);
            if i > 1 && j > 1 && ca == bc[j - 2] && ac[i - 2] == cb {
                let trans = prev2[j - 2] + 1;
                if trans < val {
                    val = trans;
                }
            }
            cur[j] = val;
            if val < row_min {
                row_min = val;
            }
        }
        if let Some(lim) = limit
            && row_min > lim
        {
            return lim + 1;
        }
        std::mem::swap(&mut prev2, &mut prev1);
        std::mem::swap(&mut prev1, &mut cur);
    }
    prev1[lb]
}

#[inline]
fn is_punct_sep(c: char) -> bool {
    matches!(
        c,
        ',' | '.' | ';' | ':' | '!' | '?' | '"' | '“' | '”' | '`' | '(' | ')' | '[' | ']' | '{' | '}'
    )
}

/// Fold Turkish letters and collapse punctuation/whitespace (parity with Python `fold_tr` for BMP/Turkish).
pub fn fold_tr(input: &str) -> String {
    let mut buf = String::with_capacity(input.len());
    let mut prev_space = true;
    for ch in input.chars() {
        let mapped = match ch {
            'I' | 'İ' | 'ı' => 'i',
            'ç' | 'Ç' => 'c',
            'ğ' | 'Ğ' => 'g',
            'ö' | 'Ö' => 'o',
            'ş' | 'Ş' => 's',
            'ü' | 'Ü' => 'u',
            'ß' => {
                buf.push_str("ss");
                prev_space = false;
                continue;
            }
            '’' => '\'',
            '\u{0307}' => continue, // combining dot above (from İ decomposition)
            c if is_punct_sep(c) || c.is_whitespace() => ' ',
            c => {
                for lc in c.to_lowercase() {
                    let lc2 = match lc {
                        'ı' => 'i',
                        '\u{0307}' => continue,
                        other => other,
                    };
                    if lc2.is_whitespace() || is_punct_sep(lc2) {
                        if !prev_space {
                            buf.push(' ');
                            prev_space = true;
                        }
                    } else {
                        buf.push(lc2);
                        prev_space = false;
                    }
                }
                continue;
            }
        };
        if mapped == ' ' {
            if !prev_space {
                buf.push(' ');
                prev_space = true;
            }
        } else {
            buf.push(mapped);
            prev_space = false;
        }
    }
    if buf.ends_with(' ') {
        buf.pop();
    }
    buf
}

fn compact(s: &str) -> String {
    s.chars()
        .filter(|&c| c != ' ' && c != '-' && c != '_')
        .collect()
}

pub fn effective_distance_json(q_json: &str, a_json: &str) -> String {
    let q_list: Vec<String> = serde_json::from_str(q_json).unwrap_or_default();
    let a_list: Vec<String> = serde_json::from_str(a_json).unwrap_or_default();

    let mut best_dist: usize = 999;
    let mut best_len: usize = 0;

    let a_compacts: Vec<String> = a_list.iter().map(|s| compact(s)).collect();
    for q in &q_list {
        let q_c = compact(q);
        if q_c.is_empty() {
            continue;
        }
        let q_len = q_c.chars().count();
        for (a, a_c) in a_list.iter().zip(a_compacts.iter()) {
            if a_c.is_empty() {
                continue;
            }
            let a_len = a_c.chars().count();
            if q == a || &q_c == a_c {
                return json!([0, -(a_len as i64), 0]).to_string();
            }
            let eff_len = q_len.min(a_len);
            let budget = max_edit_distance(eff_len);
            if budget == 0 {
                continue;
            }
            let d = damerau_levenshtein(q, a, Some(budget));
            let dc = if q != &q_c || a != a_c {
                damerau_levenshtein(&q_c, a_c, Some(budget))
            } else {
                d
            };
            let best_pair = d.min(dc);
            if best_pair <= budget
                && (best_pair < best_dist || (best_pair == best_dist && eff_len > best_len))
            {
                best_dist = best_pair;
                best_len = eff_len;
            }
        }
    }
    json!([best_dist, -(best_len as i64), 1]).to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_dl_transposition() {
        assert_eq!(damerau_levenshtein("firefox", "fierfox", Some(2)), 1);
        assert_eq!(damerau_levenshtein("kate", "kaet", Some(1)), 1);
        assert_eq!(damerau_levenshtein("abc", "xyz", Some(1)), 2);
    }

    #[test]
    fn test_fold_tr() {
        assert_eq!(fold_tr("İSTANBUL ÇAĞRI ÖĞÜT ŞİFRE"), "istanbul cagri ogut sifre");
        assert_eq!(fold_tr("  Kate, (Metin)  "), "kate metin");
    }
}
