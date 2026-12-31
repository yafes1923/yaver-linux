//! Yaver Kontrol çekirdeği. Python tarafıyla satır satır JSON: {"no":1,"is":"durum"} -> {"no":1,"tamam":…,"ms":…} ya da {"no":1,"hata":"…"}
//! Basış burada son kez denetlenir: izin verilen ad, tür ve pencere o anda ekrandakiyle aynı değilse basılmaz.
use serde_json::{Value, json};
use std::io::{BufRead, Write};
use std::time::Instant;
use yk::{agac, dbus::Yolcu, ekran, giris::Giris, kwin::Pencereler};

struct Cekirdek {
    o: Yolcu,
    p: Pencereler,
    a: agac::Agac,
    g: Option<Giris>,
    son_basis: Option<u32>,
}

fn b64(v: &[u8]) -> String {
    const T: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut s = String::with_capacity(v.len().div_ceil(3) * 4);
    for c in v.chunks(3) {
        let n = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        (0..4).for_each(|i| s.push(if i <= c.len() { T[(n >> (18 - 6 * i) & 63) as usize] as char } else { '=' }));
    }
    s
}

impl Cekirdek {
    fn ac() -> Result<Self, String> {
        let (y, al) = std::sync::mpsc::channel();
        let o = Yolcu::oturum(Some(y))?;
        Ok(Cekirdek { a: agac::Agac::yeni(&o)?, p: Pencereler::baslat(o.clone(), al)?, g: None, o, son_basis: None })
    }
    fn giris(&mut self) -> Result<&mut Giris, String> {
        if self.g.is_none() {
            self.g = Some(Giris::bagla()?);
        }
        let duzen = self.o.sor(yk::dbus::soru("org.kde.keyboard", "/Layouts", "org.kde.KeyboardLayouts", "getLayout", vec![]), 300).ok().and_then(|r| Some(r.first()?.sayi() as u32)).unwrap_or(0);
        let g = self.g.as_mut().unwrap();
        g.duzen_sec(duzen)?;
        Ok(g)
    }
    /// Klavye ve fare yalnız izin verilen pencere öndeyken.
    /// Tuştan hemen önce: klavye odağı, kararın verildiği ögede mi.
    fn odakta(&self, q: &Value) -> Result<(), String> {
        let Some(l) = q["odakta"].as_array() else { return Ok(()) };
        let y = |i: usize| l.get(i).and_then(|x| x.as_str()).unwrap_or("");
        match self.a.tek(y(0), y(1)) {
            Some(d) if d.durum & (1 << 12) != 0 => Ok(()),
            _ => Err("değişti: klavye odağı başka bir ögeye geçti, tuşa basılmadı".into()),
        }
    }
    fn onde(&self, q: &Value) -> Result<(), String> {
        // KWin yeniden başladıysa pencere bilgimiz eskidir: çekirdek kapanır, Python yenisini açar
        if self.p.kwin_degisti() {
            self.p.kapat();
            std::process::exit(3);
        }
        let ist = q["pencere"].as_str().unwrap_or("");
        // ekran kilitliyken tuşlar kilit ekranının parola kutusuna gider: yanıt alınamazsa da dokunulmaz
        let ks = "org.freedesktop.ScreenSaver";
        match self.o.sor(yk::dbus::soru(ks, "/org/freedesktop/ScreenSaver", ks, "GetActive", vec![]), 800) {
            Ok(r) if r.first().is_some_and(|x| x.sayi() == 0) => {}
            Ok(_) => return Err("ekran kilitli".into()),
            Err(e) => return Err(format!("ekran kilidi sorulamadı: {e}")),
        }
        if ist.is_empty() || self.p.on() != ist { Err("değişti: öndeki pencere izin verilen pencere değil".into()) } else { Ok(()) }
    }
    /// Ögenin ortası, pencerenin ŞU ANKİ yerinden. Üstünde başka bir pencere varsa basılmaz.
    /// `kok`: ağacın bildirdiği kök boyu; KWin'in istemci ya da tampon alanından hangisine uyuyorsa ona göre. İkisine de uymuyorsa (ölçek) fareyle basılmaz.
    fn nokta(&self, q: &Value, ait: &str, k: [i32; 4]) -> Result<(f64, f64), String> {
        let d = self.p.durum();
        let l = d["liste"].as_array().ok_or("pencere listesi yok")?;
        let i = l.iter().position(|p| p["id"] == ait).ok_or("değişti: ögenin penceresi kapandı")?;
        let f = |p: &Value, a: &str| p[a].as_f64().unwrap_or(0.0);
        let kok = |a: usize| q["kok"][a].as_f64().unwrap_or(-9.0);
        let uyar = |e: &str, b: &str| (f(&l[i], e) - kok(0)).abs() <= 2.0 && (f(&l[i], b) - kok(1)).abs() <= 2.0;
        let (sx, sy) = if uyar("en", "boy") { ("x", "y") } else if uyar("ten", "tboy") { ("tx", "ty") } else { return Err("pencerenin ölçeği ağaçla uyuşmuyor, fareyle basılmadı".into()) };
        let (x, y) = (f(&l[i], sx) + k[0] as f64 + k[2] as f64 / 2.0, f(&l[i], sy) + k[1] as f64 + k[3] as f64 / 2.0);
        // Yukarıda duran her pencere, panel ve menü örter. `liste`: ögenin içinde durduğu açılır listenin penceresi (Qt satırları ana pencerenin ağacında gösterir); o zaman nokta gerçekten o listenin üstünde olmalı
        let icinde = |p: &Value| x >= f(p, "x") && x < f(p, "x") + f(p, "en") && y >= f(p, "y") && y < f(p, "y") + f(p, "boy");
        if let Some(b) = q["liste"].as_str()
            && !l[i + 1..].iter().any(|p| p["id"] == b && p["acilan"] == true && p["pid"] == l[i]["pid"] && icinde(p))
        {
            return Err("değişti: satır açık listenin içinde değil".into());
        }
        let ustte = |p: &Value| p["id"] != q["liste"] && p["burada"] != false && p["kucuk"] != true && icinde(p);
        match l[i + 1..].iter().find(|p| ustte(p)) {
            Some(p) => Err(format!("ögenin üstünde başka bir pencere var: {}", p["sinif"].as_str().unwrap_or("?"))),
            None => Ok((x, y)),
        }
    }
    /// Gerçekte ekranda duran öge hâlâ izin verilen öge mi
    fn ayni(&self, q: &Value) -> Result<agac::Dugum, String> {
        let y = |a: &str| q[a].as_str().unwrap_or("").to_string();
        let d = self.a.tek(&y("b"), &y("p")).ok_or("değişti: öge artık yok")?;
        if d.ad != y("ad") || Some(d.rol as u64) != q["rol"].as_u64() {
            return Err(format!("değişti: öge artık {:?}", d.ad));
        }
        if d.durum & agac::durum::ETKIN == 0 {
            return Err("öge kullanılamıyor (soluk)".into());
        }
        if let Some(k) = q["kutu"].as_array()
            && k.iter().zip(d.kutu).any(|(a, b)| a.as_i64() != Some(b as i64))
        {
            return Err("ögenin yeri değişti".into());
        }
        Ok(d)
    }
    fn yap(&mut self, q: &Value) -> Result<Value, String> {
        let y = |a: &str| q[a].as_str().unwrap_or("");
        let f = |a: &str| q[a].as_f64().unwrap_or(0.0);
        let ms = |v: u64| q["ms"].as_u64().unwrap_or(v);
        Ok(match y("is") {
            "surum" => json!(env!("CARGO_PKG_VERSION")),
            "durum" => self.p.durum(),
            "bekle" => self.p.bekle(q["surum"].as_u64().unwrap_or(0), ms(1000)).1,
            "one_al" => json!(self.p.one_al(y("id"), ms(1500))),
            "oku" => {
                let (l, tam) = self.a.oku(q["pid"].as_u64().unwrap_or(0) as u32, q["menu"] == true, ms(2500));
                json!({"l": agac::json_yap(&l), "tam": tam})
            }
            "metin" => json!(self.a.metin(y("b"), y("p"))),
            "deger" => json!(self.a.deger(y("b"), y("p"))),
            "tek" => json!(self.a.tek(y("b"), y("p")).map(|d| agac::json_yap(&[d]))),
            "bas" => {
                self.onde(q)?;
                self.ayni(q)?;
                json!(self.a.eylem(y("b"), y("p"))?)
            }
            "odakla" => {
                self.onde(q)?;
                self.ayni(q)?;
                json!(self.a.odakla(y("b"), y("p")))
            }
            "tikla" => {
                self.onde(q)?;
                let d = self.ayni(q)?;
                let (x, yy) = self.nokta(q, y("ait"), d.kutu)?;
                let kez = q["kez"].as_u64().unwrap_or(1).min(2) as u32;
                if kez == 0 {
                    // imleç zaten oradaysa program kıpırtı görmez ve üstündeki ögeyi bildirmez
                    self.giris()?.fare(x + (d.kutu[2] as f64 / 4.0).min(6.0), yy, "", 0)?;
                    std::thread::sleep(std::time::Duration::from_millis(30));
                }
                match self.giris()?.fare_say(x, yy, y("dugme"), kez) {
                    Ok(giden) => {
                        self.son_basis = Some(giden);
                        json!(true)
                    }
                    Err((giden, e)) => {
                        self.son_basis = Some(giden);
                        if giden > 0 {
                            return Err(format!("yarım: {giden} basış gitti ({e})"));
                        }
                        return Err(e);
                    }
                }
            }
            "teker" => {
                self.onde(q)?;
                let d = self.p.durum();
                let l = d["liste"].as_array().ok_or("pencere listesi yok")?;
                let n = |p: &Value, a: &str| p[a].as_f64().unwrap_or(0.0);
                let i = l.iter().position(|p| p["id"] == q["pencere"]).ok_or("değişti: pencere kapandı")?;
                if let Some(p) = l[i + 1..].iter().find(|p| p["burada"] != false && p["kucuk"] != true && f("x") >= n(p, "x") && f("x") < n(p, "x") + n(p, "en") && f("y") >= n(p, "y") && f("y") < n(p, "y") + n(p, "boy")) {
                    return Err(format!("kaydırılacak yerin üstünde başka bir pencere var: {}", p["sinif"].as_str().unwrap_or("?")));
                }
                self.giris()?.teker(f("x"), f("y"), f("dy"))?;
                json!(true)
            }
            "yaz" => {
                self.onde(q)?;
                let harf: Vec<char> = y("metin").chars().collect();
                let metin: String = harf.iter().collect();
                if let Some(c) = self.giris()?.yazilamaz(&metin) {
                    return Err(format!("klavye düzeninde yok: {c:?}"));
                }
                // web'de aradaki satır sonları Shift+Enter; en sondaki gerçek Enter'dır
                let govde = harf.iter().rposition(|&c| c != '\n').map_or(0, |i| i + 1);
                let parcalar = harf[..govde].chunks(if q["ayri"] == true { 8 } else { 24 }).map(|p| (p, q["yumusak"] == true)).chain(harf[govde..].chunks(1).map(|p| (p, false)));
                let mut yazilan = 0;
                for (p, yumusak) in parcalar {
                    if yazilan > 0 {
                        self.onde(q).map_err(|e| yarida(yazilan, e))?;
                    }
                    let m: String = p.iter().collect();
                    if m == "\n" && !yumusak {
                        self.odakta(q).map_err(|e| yarida(yazilan, e))?;
                    }
                    self.giris().and_then(|g| if q["ayri"] == true { g.yaz_ayri(&m, yumusak) } else { g.yaz(&m, yumusak) }).map_err(|e| yarida(yazilan, e))?;
                    yazilan += p.len();
                }
                json!(true)
            }
            "tus" => {
                self.onde(q)?;
                self.odakta(q)?;
                let l: Vec<String> = q["tus"].as_array().into_iter().flatten().filter_map(|t| t.as_str().map(str::to_string)).collect();
                self.giris()?.kisayol(&l)?;
                json!(true)
            }
            "resim" => {
                let (j, e, b, o) = ekran::cek(&self.o, y("id"), 1366, q["kirp"].as_array().map(|k| k.iter().map(|x| x.as_u64().unwrap_or(0) as usize).collect()))?;
                json!({"jpeg": b64(&j), "en": e, "boy": b, "oran": o})
            }
            x => return Err(format!("bilinmeyen iş: {x}")),
        })
    }
}

/// Harflerin bir bölümü gittiyse iletide söylenir: model "hiçbir şey yazılmadı" sanıp baştan yazmasın. "öndeki pencere" sözü işi kendiliğinden yineletir, çıkarılır.
fn yarida(yazilan: usize, e: String) -> String {
    if yazilan == 0 { e } else { format!("yazı yarıda kaldı ({yazilan} harf yazıldı): {}", e.replace("öndeki pencere", "pencere")) }
}
/// Bağlantı hatası, "yarım" ya da "yarıda kaldı" iletisinin içinde de tanınır.
fn hat_bozuk(e: &str) -> bool {
    ["Wayland", "KWin yanıt"].iter().any(|h| e.starts_with(h) || e.contains(&format!("({h}")) || e.contains(&format!("yazıldı): {h}")))
}

fn main() {
    // çekirdek Muhafız'ın çocuğudur: o ölürse (öldürülse de) çekirdek o anda ölür, yarım yazı sürmez
    unsafe {
        let ata = libc::getppid();
        libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL);
        if libc::getppid() != ata {
            return;
        }
    }
    let mut cik = std::io::stdout().lock();
    let (mut c, mut acilis) = (None, String::new());
    for l in std::io::stdin().lock().lines().map_while(Result::ok) {
        let q: Value = serde_json::from_str(&l).unwrap_or(Value::Null);
        let t = Instant::now();
        if c.is_none() && q["is"] == "ac" {
            match Cekirdek::ac() {
                Ok(x) => c = Some(x),
                Err(e) => acilis = e,
            }
        }
        let mut basis = None;
        let r = match (&mut c, q["is"].as_str()) {
            (_, Some("surum")) => Ok(json!(env!("CARGO_PKG_VERSION"))),
            (Some(_), Some("ac")) => Ok(json!(true)),
            (None, _) => Err(if acilis.is_empty() { "önce ac".into() } else { acilis.clone() }),
            (Some(c), _) => {
                c.son_basis = None;
                let r = c.yap(&q);
                basis = c.son_basis;
                if r.as_ref().is_err_and(|e| hat_bozuk(e)) {
                    c.g = None; // bozuk bağlantı tutulmaz
                }
                r
            }
        };
        let ms = t.elapsed().as_micros() as f64 / 1000.0;
        let mut y = match r {
            Ok(t) => json!({"no": q["no"], "tamam": t, "ms": ms}),
            Err(h) => json!({"no": q["no"], "hata": h, "ms": ms}),
        };
        if let Some(n) = basis {
            y["basis"] = json!(n);
        }
        if writeln!(cik, "{y}").and_then(|_| cik.flush()).is_err() {
            break;
        }
    }
    if let Some(c) = c {
        c.p.kapat();
    }
}

#[cfg(test)]
mod sinama {
    use super::{hat_bozuk, yarida};
    #[test]
    fn yarida_kalan_yazi_bildirilir_ve_yinelenmez() {
        assert_eq!(yarida(0, "değişti: öndeki pencere x".into()), "değişti: öndeki pencere x");
        let e = yarida(25, "değişti: öndeki pencere izin verilen pencere değil".into());
        assert!(e.starts_with("yazı yarıda kaldı (25 harf yazıldı): değişti") && !e.contains("öndeki pencere"));
    }
    #[test]
    fn kopan_hat_sarilmis_iletide_de_taninir() {
        assert!(hat_bozuk("Wayland koptu") && hat_bozuk("KWin yanıt vermedi") && hat_bozuk("yarım: 1 basış gitti (Wayland koptu)"));
        assert!(hat_bozuk(&yarida(24, "Wayland koptu".into())) && hat_bozuk(&yarida(24, "KWin yanıt vermedi".into())));
        assert!(!hat_bozuk(&yarida(24, "değişti: klavye odağı".into())) && !hat_bozuk("öge artık \"Wayland\""));
    }
}
