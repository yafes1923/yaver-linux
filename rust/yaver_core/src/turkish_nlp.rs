//! Words and light stems of Turkish text, the same as `tokenize_turkish` in `learning/turkish_nlp.py`.
//! Both tables are copies of the Python ones; `tests/test_rust_core_jan02b.py` fails when they differ.

use std::collections::HashSet;

/// In order: the first one that fits is cut.
const SUFFIXES: &[&str] = &[
    "larindan", "lerinden", "larinda", "lerinde", "larimiz", "lerimiz", "lariniz", "leriniz",
    "larina", "lerine", "larini", "lerini", "makla", "mekle", "maktan", "mekten",
    "madan", "meden", "dikca", "dikce", "tikca", "tikce", "dugu", "tugu",
    "umdeki", "imdeki", "indeki", "undaki", "sindan", "sinden", "sinda", "sinde",
    "sini", "sunu", "daki", "deki", "taki", "teki", "yarak", "yerek",
    "miyor", "muyor", "iyor", "uyor", "yor", "lara", "lere", "lari",
    "leri", "lar", "ler", "ndan", "nden", "dan", "den", "tan",
    "ten", "nda", "nde", "da", "de", "ta", "te", "nin",
    "nun", "ini", "unu", "in", "un", "sin", "sun", "mis",
    "mus", "dik", "duk", "tik", "tuk", "lik", "luk", "ci",
    "cu", "li", "lu", "siz", "suz", "mak", "mek", "yup",
    "yip", "ma", "me", "yi", "yu", "ya", "ye", "im",
    "um", "iz", "uz", "si", "su", "ni", "nu",
];

const STOPWORDS: &[&str] = &[
    "al", "ama", "ancak", "and", "bak", "bana", "beni", "benim",
    "bir", "biz", "bize", "bu", "cok", "da", "daha", "de",
    "et", "fakat", "for", "from", "gel", "gibi", "git", "gor",
    "hepsi", "her", "icin", "ile", "into", "kadar", "mi", "mu",
    "nasil", "ne", "neden", "o", "ol", "olan", "olarak", "once",
    "over", "sen", "senin", "sonra", "sor", "su", "that", "the",
    "this", "tum", "uzere", "var", "ve", "ver", "veya", "with",
    "yap", "yok",
];

fn normalize(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        let plain = match c {
            'a'..='z' | '0'..='9' | '_' | '.' | '-' | '/' | ':' => c,
            'A'..='Z' => c.to_ascii_lowercase(),
            'İ' | 'ı' => 'i',
            'Ş' | 'ş' => 's',
            'Ğ' | 'ğ' => 'g',
            'Ü' | 'ü' => 'u',
            'Ö' | 'ö' => 'o',
            'Ç' | 'ç' => 'c',
            '\u{212A}' => 'k', // the Kelvin sign: the only other letter with an ASCII lower case
            _ => ' ',
        };
        if plain != ' ' || !(out.is_empty() || out.ends_with(' ')) {
            out.push(plain);
        }
    }
    out.truncate(out.trim_end_matches(' ').len());
    out
}

/// Stem of an already normalized word.
fn light_stem(token: &str) -> String {
    if token.len() <= 3 {
        return token.to_owned();
    }
    let mut cur = token;
    for _ in 0..2 {
        match SUFFIXES.iter().find_map(|s| cur.strip_suffix(s).filter(|rest| rest.len() >= 3)) {
            Some(rest) => cur = rest,
            None => break,
        }
    }
    match cur.strip_suffix('g') {
        Some(rest) if cur.len() >= 5 => format!("{rest}k"),
        _ => cur.to_owned(),
    }
}

/// Distinct words and their stems in order of appearance, separated by spaces.
pub fn tokens(text: &str) -> String {
    let folded = normalize(text);
    let mut done: HashSet<&str> = HashSet::new();
    let mut seen: HashSet<String> = HashSet::new();
    let mut out = String::with_capacity(folded.len() * 2);
    for word in folded.split(|c: char| !c.is_ascii_alphanumeric()) {
        if word.len() < 2 || STOPWORDS.contains(&word) || !done.insert(word) {
            continue;
        }
        for cand in [word.to_owned(), light_stem(word)] {
            if cand.len() >= 2 && !seen.contains(&cand) {
                if !out.is_empty() {
                    out.push(' ');
                }
                out.push_str(&cand);
                seen.insert(cand);
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_fold_stem_and_tokens() {
        assert_eq!(normalize("  IŞIK,  İstanbul\u{a0}ÇAĞ!é "), "isik istanbul cag");
        assert_eq!(light_stem("dosyalarindan"), "dos");
        assert_eq!(tokens("ve dosyaları dosyaları a"), "dosyalari dos");
        assert_eq!(tokens(""), "");
    }
}
