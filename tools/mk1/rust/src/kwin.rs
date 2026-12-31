//! Pencere kanalı: KWin'e bir kez yüklenen küçük betik her değişikliği bize iter; sormadan biliriz.
use crate::dbus::{Deger, Ileti, Yolcu, s, soru};
use serde_json::{Value, json};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex, mpsc};
use std::time::{Duration, Instant};

const KWIN: &str = "org.kde.KWin";
// KWin betik numarasını yüklü betik sayısından verir: aradan biri kaldırılmışsa yeni betik yaşayan başka birininkini
// alır ve run() ona gider. Yanıtsız kopya yerinde bırakılır, sonraki kopya bir sonraki numarayı alır.
const DENEME: usize = 6;
const DENEME_MS: u64 = 700;
#[derive(Default)]
struct Ic {
    durum: Value,
    surum: u64,
    emir: Vec<String>,
    bekleyen: Option<Ileti>,
    canli: String,       // yanıt veren betiğimizin adı
    yuklu: Vec<String>,  // bu sürecin KWin'e yüklediği betikler
}
#[derive(Clone)]
pub struct Pencereler {
    ic: Arc<(Mutex<Ic>, Condvar)>,
    yol: Yolcu,
    kwin: String,
}

const ON_AD: &str = "yaver-kontrol";

fn klasor() -> std::io::Result<PathBuf> {
    let d = PathBuf::from(std::env::var("XDG_RUNTIME_DIR").map_err(std::io::Error::other)?).join(ON_AD);
    let _ = std::fs::DirBuilder::new().mode(0o700).create(&d);
    Ok(d)
}

fn yaz_betik(d: &Path, ad: &str, metin: &str) -> std::io::Result<PathBuf> {
    let p = d.join(format!("{ad}.js"));
    let _ = std::fs::remove_file(&p);
    std::io::Write::write_all(&mut std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&p)?, metin.as_bytes())?;
    Ok(p)
}

impl Pencereler {
    pub fn baslat(yol: Yolcu, gelen: mpsc::Receiver<Ileti>) -> Result<Self, String> {
        let kwin = yol.sor(soru("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetNameOwner", vec![s(KWIN)]), 2000)?[0].yazi().to_string();
        let p = Pencereler { ic: Arc::default(), yol: yol.clone(), kwin: kwin.clone() };
        let d = klasor().map_err(|e| format!("betik: {e}"))?;
        p.yetimleri_kaldir(&d);
        let q = p.clone();
        std::thread::Builder::new().name("pencere".into()).stack_size(256 << 10).spawn(move || q.dinle(gelen, &kwin)).map_err(|e| e.to_string())?;
        for no in 0..DENEME {
            let ad = format!("{ON_AD}-{}-{no}", std::process::id()); // süreç ve deneme başına ayrı: başkasınınkine dokunulmaz
            if let Err(e) = p.yukle(&d, &ad) {
                p.kapat();
                return Err(e);
            }
            if p.bekle(0, DENEME_MS).0 > 0 {
                let canli = p.ic.0.lock().unwrap().canli.clone();
                p.kaldir(|a| a != canli);
                return Ok(p);
            }
        }
        p.kapat();
        Err("KWin pencere listesini vermedi".into())
    }
    fn yukle(&self, d: &Path, ad: &str) -> Result<(), String> {
        let metin = include_str!("pencere.js").replace("@AD@", &self.yol.ad).replace("@KIM@", ad);
        let betik = yaz_betik(d, ad, &metin).map_err(|e| format!("betik: {e}"))?;
        (|| {
            let no = self.yol.sor(soru(KWIN, "/Scripting", "org.kde.kwin.Scripting", "loadScript", vec![s(&betik.to_string_lossy()), s(ad)]), 3000)?.first().map_or(-1, |x| x.sayi() as i64 as i32);
            if no < 0 {
                return Err("KWin betiği yüklemedi".to_string());
            }
            self.ic.0.lock().unwrap().yuklu.push(ad.to_string());
            let _ = std::fs::write(d.join(ad), ""); // süreç ölürse sonraki çekirdek bu adı kaldırır
            self.yol.sor(soru(KWIN, &format!("/Scripting/Script{no}"), "org.kde.kwin.Script", "run", vec![]), 3000).map(|_| ())
        })()
    }
    fn kaldir(&self, hangisi: impl Fn(&str) -> bool) {
        let adlar: Vec<String> = {
            let mut i = self.ic.0.lock().unwrap();
            let (gider, kalir) = std::mem::take(&mut i.yuklu).into_iter().partition(|a| hangisi(a));
            i.yuklu = kalir;
            gider
        };
        for ad in adlar {
            self.betik_kaldir(&ad);
        }
    }
    fn betik_kaldir(&self, ad: &str) {
        let _ = self.yol.sor(soru(KWIN, "/Scripting", "org.kde.kwin.Scripting", "unloadScript", vec![s(ad)]), 1000);
        if let Ok(d) = klasor() {
            let _ = std::fs::remove_file(d.join(ad));
            let _ = std::fs::remove_file(d.join(format!("{ad}.js")));
        }
    }
    /// Ölmüş çekirdeklerin betikleri; yaşayan süreçlerinkine dokunulmaz.
    fn yetimleri_kaldir(&self, d: &Path) {
        self.betik_kaldir(ON_AD); // eski sürümlerin sabit adlı betiği
        for f in std::fs::read_dir(d).into_iter().flatten().flatten() {
            let ad = f.file_name().to_string_lossy().trim_end_matches(".js").to_string();
            let pid = ad.strip_prefix(ON_AD).and_then(|k| k.split('-').nth(1)).and_then(|k| k.parse::<u32>().ok());
            if pid.is_some_and(|p| !Path::new(&format!("/proc/{p}")).exists()) {
                self.betik_kaldir(&ad);
            }
        }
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
                        if let Ok(mut v) = serde_json::from_str::<Value>(m.govde.first().map(|d| d.yazi()).unwrap_or("")) {
                            if let Some(Value::String(kim)) = v.as_object_mut().and_then(|o| o.remove("kim")) {
                                ic.canli = kim;
                            }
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
        self.kaldir(|_| true);
    }
}
