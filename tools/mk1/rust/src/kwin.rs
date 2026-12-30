//! Pencere kanalı: KWin'e bir kez yüklenen küçük betik her değişikliği bize iter; sormadan biliriz.
use crate::dbus::{Deger, Ileti, Yolcu, s, soru};
use serde_json::{Value, json};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::sync::{Arc, Condvar, Mutex, mpsc};
use std::time::{Duration, Instant};

const KWIN: &str = "org.kde.KWin";
#[derive(Default)]
struct Ic {
    durum: Value,
    surum: u64,
    emir: Vec<String>,
    bekleyen: Option<Ileti>,
}
#[derive(Clone)]
pub struct Pencereler {
    ic: Arc<(Mutex<Ic>, Condvar)>,
    yol: Yolcu,
    ad: String,
    kwin: String,
}

fn yaz_betik(ad: &str, metin: &str) -> std::io::Result<std::path::PathBuf> {
    let d = std::path::PathBuf::from(std::env::var("XDG_RUNTIME_DIR").map_err(std::io::Error::other)?).join(ad);
    let _ = std::fs::DirBuilder::new().mode(0o700).create(&d);
    let p = d.join("pencere.js");
    let _ = std::fs::remove_file(&p);
    std::io::Write::write_all(&mut std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&p)?, metin.as_bytes())?;
    Ok(p)
}

impl Pencereler {
    pub fn baslat(yol: Yolcu, gelen: mpsc::Receiver<Ileti>) -> Result<Self, String> {
        let kwin = yol.sor(soru("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetNameOwner", vec![s(KWIN)]), 2000)?[0].yazi().to_string();
        let ad = "yaver-kontrol".to_string(); // sabit ad: çöken önceki çekirdeğin betiği kalmaz
        let p = Pencereler { ic: Arc::default(), yol: yol.clone(), ad: ad.clone(), kwin: kwin.clone() };
        p.kapat();
        let q = p.clone();
        std::thread::Builder::new().name("pencere".into()).stack_size(256 << 10).spawn(move || q.dinle(gelen, &kwin)).map_err(|e| e.to_string())?;
        let betik = yaz_betik(&ad, &include_str!("pencere.js").replace("@AD@", &yol.ad)).map_err(|e| format!("betik: {e}"))?;
        let r = (|| {
            let no = yol.sor(soru(KWIN, "/Scripting", "org.kde.kwin.Scripting", "loadScript", vec![s(&betik.to_string_lossy()), s(&ad)]), 3000)?[0].sayi();
            yol.sor(soru(KWIN, &format!("/Scripting/Script{no}"), "org.kde.kwin.Script", "run", vec![]), 3000)
        })();
        if let Err(e) = r {
            p.kapat();
            return Err(e);
        }
        let var = p.bekle(0, 3000).0 > 0;
        let _ = std::fs::remove_dir_all(betik.parent().unwrap());
        if var { Ok(p) } else { p.kapat(); Err("KWin pencere listesini vermedi".into()) }
    }
    fn dinle(&self, gelen: mpsc::Receiver<Ileti>, kwin: &str) {
        let mut son = Instant::now();
        loop {
            let m = gelen.recv_timeout(Duration::from_secs(1));
            let mut ic = self.ic.0.lock().unwrap();
            match m {
                // yalnız KWin'in kendisinden gelen kabul edilir
                Ok(m) if m.tur == 1 && m.gonderen == kwin && m.arayuz == "yk.Pencere" => match m.uye.as_str() {
                    "Durum" => {
                        if let Ok(v) = serde_json::from_str(m.govde.first().map(|d| d.yazi()).unwrap_or("")) {
                            if ic.durum != v {
                                ic.durum = v;
                                ic.surum += 1;
                            }
                            self.ic.1.notify_all();
                        }
                        self.yol.yanitla(&m, &[]);
                    }
                    "Emir" => {
                        ic.bekleyen = Some(m);
                        son = Instant::now();
                    }
                    _ => {}
                },
                Err(mpsc::RecvTimeoutError::Disconnected) => return,
                _ => {}
            }
            // KWin 25 sn yanıt almazsa vazgeçer: 15 sn'de bir boş yanıt
            if ic.bekleyen.is_some() && (!ic.emir.is_empty() || son.elapsed() > Duration::from_secs(15)) {
                let e = if ic.emir.is_empty() { String::new() } else { ic.emir.remove(0) };
                self.yol.yanitla(&ic.bekleyen.take().unwrap(), &[Deger::Yazi(e)]);
            }
        }
    }
    pub fn durum(&self) -> Value {
        let i = self.ic.0.lock().unwrap();
        let mut d = i.durum.clone();
        d["surum"] = json!(i.surum);
        d
    }
    /// Sürüm `surum`dan büyük olana dek bekler.
    pub fn bekle(&self, surum: u64, ms: u64) -> (u64, Value) {
        let son = Instant::now() + Duration::from_millis(ms);
        let mut i = self.ic.0.lock().unwrap();
        while i.surum <= surum {
            let k = son.saturating_duration_since(Instant::now());
            if k.is_zero() {
                break;
            }
            i = self.ic.1.wait_timeout(i, k).unwrap().0;
        }
        let u = i.surum;
        drop(i);
        (u, self.durum())
    }
    pub fn on(&self) -> String {
        self.ic.0.lock().unwrap().durum["on"].as_str().unwrap_or("").into()
    }
    /// Öne alır ve gerçekten öne geldiğini görene dek bekler.
    pub fn one_al(&self, id: &str, ms: u64) -> bool {
        let son = Instant::now() + Duration::from_millis(ms);
        let mut i = self.ic.0.lock().unwrap();
        if i.durum["on"] == id {
            return true;
        }
        if let Some(m) = i.bekleyen.take() {
            self.yol.yanitla(&m, &[s(id)]);
        } else {
            i.emir.push(id.into());
        }
        while i.durum["on"] != id {
            let k = son.saturating_duration_since(Instant::now());
            if k.is_zero() {
                return false;
            }
            i = self.ic.1.wait_timeout(i, k).unwrap().0;
        }
        true
    }
    pub fn kwin_degisti(&self) -> bool {
        self.yol.sor(soru("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetNameOwner", vec![s(KWIN)]), 800).map(|r| r.first().is_none_or(|x| x.yazi() != self.kwin)).unwrap_or(true)
    }
    pub fn kapat(&self) {
        let _ = self.yol.sor(soru(KWIN, "/Scripting", "org.kde.kwin.Scripting", "unloadScript", vec![s(&self.ad)]), 1000);
    }
}
