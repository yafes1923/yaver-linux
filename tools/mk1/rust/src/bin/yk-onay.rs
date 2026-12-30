//! Tek soru, tek yanıt, sonra kapanır. Soru stdin'den bir satır JSON; yanıt stdout'a. Yalnız Muhafız açar.
use std::io::BufRead;
fn main() {
    unsafe {
        let ata = libc::getppid();
        libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL);
        libc::prctl(libc::PR_SET_DUMPABLE, 0); // aynı kullanıcının başka programı belleğine bağlanamasın
        if libc::getppid() != ata {
            return;
        }
    }
    let mut l = String::new();
    if std::io::stdin().lock().read_line(&mut l).is_err() || !l.ends_with('\n') {
        return;
    }
    let l = l.trim_end_matches('\n');
    let (y, n) = match yk::onay::sor(l) {
        Ok((y, n)) => (y, n.to_string()),
        Err(e) => (false, format!("hata: {e}")),
    };
    if !y {
        let q: serde_json::Value = serde_json::from_str(l).unwrap_or_default();
        println!("{}", serde_json::json!({"yanit": false, "neden": n, "no": q["no"], "ozet": yk::onay::ozet(l.as_bytes())}));
    }
}
