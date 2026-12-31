//! Ekran okuma: programın erişilebilirlik ağacı, katman katman ve toplu sorularla. Piksel ve OCR yok.
use crate::dbus::{Deger, Soru, Yolcu, s, soru};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::time::Instant;

const E: &str = "org.a11y.atspi.Accessible";
const P: &str = "org.freedesktop.DBus.Properties";
const METIN: &str = "org.a11y.atspi.Text";
const KOK: &str = "/org/a11y/atspi/accessible/root";
const EN_COK: usize = 1400;

#[derive(Clone, Debug)]
pub struct Dugum {
    pub b: String,
    pub p: String,
    pub rol: u32,
    pub durum: u64,
    pub ad: String,
    pub kutu: [i32; 4],
    pub ust: usize,
    pub derin: u16,
    pub metin: Option<String>,
    pub ipucu: String,
    pub web: bool,
}
pub mod durum {
    pub const ACIK: u64 = 1 << 10; // expanded
    pub const ISARETLI: u64 = 1 << 4;
    pub const YAZILIR: u64 = 1 << 7;
    pub const ETKIN: u64 = 1 << 8;
    pub const ODAKTA: u64 = 1 << 12;
    pub const SECILI: u64 = 1 << 23;
    pub const GORUNUR: u64 = 1 << 25;
    pub const VAR: u64 = 1 << 30; // gizli değil, ama kaydırma dışında olabilir
    pub const ACILIR: u64 = 1 << 42; // basınca menü ya da liste açar
}
pub const PAROLA: u32 = 40;
const ETIKET: u32 = 29;

pub struct Agac {
    pub y: Yolcu,
    pidler: HashMap<String, u32>,
}

/// Qt 6.8, içinde bağlantı olan yazıya çocuk sorulunca çöküyor (childCount -> getLinks). Ad düz yazıya çevrilmiş olabilir, yani
/// bağlantı adda görünmeyebilir: yerel programlarda etiket, başlık ve düz yazının içine hiç girilmez. Web'de bağlantılar bu ögelerin
/// içindedir; orada yalnız adında bağlantı işareti olan atlanır.
fn dokunma(rol: u32, ad: &str, web: bool) -> bool {
    (!web && matches!(rol, 29 | 83 | 116)) || (matches!(rol, 29 | 83 | 88 | 116) && ad.contains("<a "))
}
fn gorunur(d: &Dugum) -> bool {
    d.durum & durum::GORUNUR != 0 || (d.web && d.durum & durum::VAR != 0)
}
/// İçine girmeye değmeyen yapraklar
fn yaprak(rol: u32) -> bool {
    matches!(rol, 27 | 40 | 48 | 50 | 43 | 7 | 44)
}

impl Agac {
    pub fn yeni(oturum: &Yolcu) -> Result<Self, String> {
        let _ = oturum.sor(soru("org.a11y.Bus", "/org/a11y/bus", P, "Set", vec![s("org.a11y.Status"), s("IsEnabled"), Deger::Kutu(Box::new(Deger::Dogru(true)))]), 1500);
        let a = oturum.sor(soru("org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", vec![]), 5000)?;
        Ok(Agac { y: Yolcu::bagla(a.first().map(|x| x.yazi()).unwrap_or(""), None)?, pidler: HashMap::new() })
    }
    /// pid -> programın ağaçtaki adı
    pub fn program(&mut self, pid: u32) -> Vec<String> {
        let l: Vec<String> = self.y.cok(&[soru("org.a11y.atspi.Registry", KOK, E, "GetChildren", vec![])], 1500).pop().flatten().and_then(|v| Some(v.first()?.liste().iter().filter_map(|c| Some(c.liste().first()?.yazi().to_string())).collect())).unwrap_or_default();
        let yeni: Vec<String> = l.iter().filter(|b| !self.pidler.contains_key(*b)).cloned().collect();
        let r = self.y.cok(&yeni.iter().map(|b| soru("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetConnectionUnixProcessID", vec![s(b)])).collect::<Vec<_>>(), 1000);
        for (b, c) in yeni.into_iter().zip(r) {
            if let Some(c) = c {
                self.pidler.insert(b, c.first().map_or(0, |x| x.sayi()) as u32);
            }
        }
        l.into_iter().filter(|b| self.pidler.get(b) == Some(&pid)).collect()
    }
    /// Yanıtsız kalan öge None verir: çocuksuz sayılmaz, ağaç eksik okunmuş demektir.
    fn cocuk(&self, d: &[(&str, &str)], ms: u64) -> Vec<Option<Vec<(String, String)>>> {
        let q: Vec<Soru> = d.iter().map(|(b, p)| soru(b, p, E, "GetChildren", vec![])).collect();
        self.y.cok(&q, ms).into_iter().map(|c| c.and_then(|c| Some(c.first()?.liste().iter().filter_map(|x| Some((x.liste().first()?.yazi().into(), x.liste().get(1)?.yazi().into()))).filter(|(_, p): &(String, String)| !p.ends_with("/null")).collect() /* boş çocuk öge değildir */))).collect()
    }
    fn bilgi(&self, d: &[(String, String)], ust: &[usize], derin: u16, ms: u64) -> Vec<Option<Dugum>> {
        let mut q = Vec::with_capacity(d.len() * 4);
        for (b, p) in d {
            q.push(soru(b, p, E, "GetRole", vec![]));
            q.push(soru(b, p, E, "GetState", vec![]));
            q.push(soru(b, p, P, "Get", vec![s(E), s("Name")]));
            q.push(soru(b, p, "org.a11y.atspi.Component", "GetExtents", vec![Deger::U32(1)]));
        }
        let r = self.y.cok(&q, ms);
        d.iter().zip(r.chunks(4)).zip(ust).map(|(((b, p), r), &ust)| {
            let al = |i: usize| r[i].as_ref().and_then(|v| v.first());
            let st = al(1)?.liste();
            let k = al(3).map(|k| k.liste().iter().map(|x| x.sayi() as i32).collect::<Vec<_>>()).unwrap_or_default();
            Some(Dugum { b: b.clone(), p: p.clone(), rol: al(0)?.sayi() as u32, durum: st.first()?.sayi() as u64 | (st.get(1).map_or(0, |x| x.sayi()) as u64) << 32, ad: al(2).map(|x| x.yazi().trim().to_string()).unwrap_or_default(), kutu: k.try_into().unwrap_or([0; 4]), ust, derin, metin: None, ipucu: String::new(), web: false })
        }).collect()
    }
    /// Programın görünen pencerelerini okur. `menu`: kapalı menülerin içi de (basılacak öge adıyla aranırken).
    pub fn oku(&mut self, pid: u32, menu: bool, ms: u64) -> (Vec<Dugum>, bool) {
        let bas = Instant::now();
        let kalan = || ms.saturating_sub(bas.elapsed().as_millis() as u64);
        let iz = std::env::var_os("YK_IZ").is_some();
        let (mut l, mut tam) = (Vec::<Dugum>::new(), true);
        let kokler: Vec<(String, String)> = self.program(pid).into_iter().map(|b| (b, KOK.to_string())).collect();
        let mut kat: Vec<((String, String), usize)> = self.cocuk(&kokler.iter().map(|(b, p)| (b.as_str(), p.as_str())).collect::<Vec<_>>(), kalan()).into_iter().flat_map(|c| { tam &= c.is_some(); c.unwrap_or_default() }).map(|c| (c, usize::MAX)).collect();
        let mut derin = 0;
        while !kat.is_empty() {
            if l.len() + kat.len() > EN_COK || kalan() == 0 || derin > 48 {
                tam = false;
                if iz {
                    eprintln!("sınır: {} öge, {} sırada, kalan {} ms, derinlik {derin}", l.len(), kat.len(), kalan());
                }
                kat.truncate(EN_COK.saturating_sub(l.len()));
                if kat.is_empty() || kalan() == 0 {
                    break;
                }
            }
            let ust: Vec<usize> = kat.iter().map(|x| x.1).collect();
            let ad: Vec<(String, String)> = kat.into_iter().map(|x| x.0).collect();
            let ilk = l.len();
            for d in self.bilgi(&ad, &ust, derin, kalan()) {
                match d {
                    Some(mut d) => {
                        let u = l.get(d.ust);
                        d.web = u.is_some_and(|u| u.web || (matches!(u.rol, 82 | 95) && u.durum & durum::GORUNUR != 0));
                        l.push(d)
                    }
                    None => {
                        if iz && derin > 0 {
                            eprintln!("okunamayan düğüm, derinlik {derin}");
                        }
                        tam &= derin == 0
                    }
                }
            }
            let gir: Vec<usize> = (ilk..l.len()).filter(|&i| {
                let d = &l[i];
                // görünen web belgesinin içinde ekranın altında kalanlar da okunur; arkadaki sekmenin belgesi görünür değildir, içine girilmez
                let gor = d.durum & durum::GORUNUR != 0 || (d.web && d.rol != 82 && d.rol != 95 && d.durum & durum::VAR != 0) || (menu && matches!(d.rol, 33 | 34 | 35 | 41));
                gor && (!yaprak(d.rol) || (d.durum & durum::ACILIR != 0 && d.rol == 43)) && !dokunma(d.rol, &d.ad, d.web) && (d.rol != ETIKET || d.derin < 1)
            }).collect();
            let c = self.cocuk(&gir.iter().map(|&i| (l[i].b.as_str(), l[i].p.as_str())).collect::<Vec<_>>(), kalan());
            if iz {
                gir.iter().zip(&c).filter(|(_, c)| c.is_none()).for_each(|(&i, _)| eprintln!("çocukları okunamadı: {} {:?}", l[i].rol, l[i].ad));
            }
            tam &= c.iter().all(|c| c.is_some());
            let c: Vec<Vec<(String, String)>> = c.into_iter().map(|c| c.unwrap_or_default()).collect();
            tam &= !gir.iter().zip(&c).any(|(&i, c)| c.len() > 400 && !matches!(l[i].rol, 31 | 55 | 65 | 66 | 98 | 121)); // uzun liste ve tabloda ilk 400 yeter; başka yerde kesilen bölüm bildirilir
            kat = gir.iter().zip(c).flat_map(|(&i, c)| c.into_iter().take(400).map(move |x| (x, i))).collect();
            derin += 1;
        }
        tam &= self.ekle(&mut l, kalan().max(200));
        (l, tam)
    }
    /// Yazı alanlarının içi ve adsız düğmelerin ipucu. Parola alanı hiç sorulmaz.
    /// Bir yazı alanının içi okunamadıysa false.
    fn ekle(&self, l: &mut [Dugum], ms: u64) -> bool {
        let mut tam = true;
        let yazi: Vec<usize> = (0..l.len()).filter(|&i| gorunur(&l[i]) && l[i].rol != PAROLA && (l[i].durum & durum::YAZILIR != 0 || matches!(l[i].rol, 61 | 60 | 79) || (l[i].web && l[i].ad.is_empty() && matches!(l[i].rol, 73 | 85 | 29 | 116 | 32 | 56 | 97 | 105 | 109 | 20 | 39 | 81 | 90)))).collect();
        let adsiz: Vec<usize> = (0..l.len()).filter(|&i| l[i].ad.is_empty() && gorunur(&l[i]) && matches!(l[i].rol, 7 | 43 | 44 | 62 | 8 | 11 | 129)).collect();
        // Firefox, metnin sonunu aşan aralığa boş yanıt verir: önce uzunluk
        let boylar: Vec<Option<i32>> = self.y.cok(&yazi.iter().map(|&i| soru(&l[i].b, &l[i].p, P, "Get", vec![s(METIN), s("CharacterCount")])).collect::<Vec<_>>(), ms).into_iter().map(|r| r.and_then(|v| Some(v.first()?.sayi() as i32))).collect();
        tam &= yazi.iter().zip(&boylar).all(|(&i, n)| n.is_some() || !matches!(l[i].rol, 61 | 79));
        let mut q: Vec<Soru> = yazi.iter().zip(&boylar).map(|(&i, n)| (i, n.unwrap_or(0))).map(|(i, n)| soru(&l[i].b, &l[i].p, METIN, "GetText", if l[i].rol == 60 { vec![Deger::I32((n - 4000).max(0)), Deger::I32(n)] } else { vec![Deger::I32(0), Deger::I32(n.min(4000))] })).collect(); // uçbirimde son satırlar gerekir
        q.extend(adsiz.iter().map(|&i| soru(&l[i].b, &l[i].p, P, "Get", vec![s(E), s("Description")])));
        let mut r = self.y.cok(&q, ms).into_iter();
        for (i, n) in yazi.into_iter().zip(boylar) {
            // uzunluk alınamadıysa boş yanıt "alan boş" demek değildir
            l[i].metin = r.next().flatten().and_then(|v| Some(v.first()?.yazi().to_string())).filter(|_| n.is_some());
            tam &= l[i].metin.is_some() || !matches!(l[i].rol, 61 | 79);
        }
        for i in adsiz {
            l[i].ipucu = r.next().flatten().and_then(|v| Some(v.first()?.yazi().trim().to_string())).unwrap_or_default();
        }
        tam
    }
    pub fn tek(&self, b: &str, p: &str) -> Option<Dugum> {
        self.bilgi(&[(b.into(), p.into())], &[usize::MAX], 0, 1200).pop().flatten()
    }
    /// Erişilebilirlik eylemi. Yanıtsız kalan soru "basıldı" sayılmaz: Err("belirsiz").
    pub fn eylem(&self, b: &str, p: &str) -> Result<bool, String> {
        let a = "org.a11y.atspi.Action";
        let l = self.y.cok(&[soru(b, p, a, "GetActions", vec![])], 1000).pop().flatten().and_then(|v| Some(v.first()?.liste().iter().map(|x| x.liste().first().map(|a| a.yazi().to_lowercase()).unwrap_or_default()).collect::<Vec<_>>())).unwrap_or_default();
        // tarayıcı eylem adını çevirir ("Atla", "Tıkla"); bilinen ad yoksa odak dışındaki ilk eylem
        let Some(i) = ["press", "click", "toggle", "jump", "activate", "showmenu", "open"].iter().find_map(|x| l.iter().position(|y| y == x)).or(l.iter().position(|y| y != "setfocus")) else { return Ok(false) };
        if std::env::var_os("YK_IZ").is_some() {
            eprintln!("eylem {l:?} -> {i}");
        }
        match self.y.sor(soru(b, p, a, "DoAction", vec![Deger::I32(i as i32)]), 1500) {
            Ok(r) => Ok(r.first().is_some_and(|x| x.sayi() == 1)),
            Err(e) if e.contains("yanıt yok") => Err("belirsiz: program basışa yanıt vermedi".into()),
            Err(_) => Ok(false),
        }
    }
    /// Sürgü ve sayı alanının değeri
    pub fn deger(&self, b: &str, p: &str) -> Option<f64> {
        self.y.sor(soru(b, p, P, "Get", vec![s("org.a11y.atspi.Value"), s("CurrentValue")]), 800).ok()?.first()?.kesir()
    }
    pub fn odakla(&self, b: &str, p: &str) -> bool {
        self.y.sor(soru(b, p, "org.a11y.atspi.Component", "GrabFocus", vec![]), 1000).is_ok_and(|r| r.first().is_some_and(|x| x.sayi() == 1))
    }
    pub fn metin(&self, b: &str, p: &str) -> Option<String> {
        let n = self.y.sor(soru(b, p, P, "Get", vec![s(METIN), s("CharacterCount")]), 1000).ok()?.first()?.sayi() as i32;
        self.y.sor(soru(b, p, METIN, "GetText", vec![Deger::I32(0), Deger::I32(n.min(20000))]), 1000).ok()?.first().map(|x| x.yazi().into())
    }
}

pub fn json_yap(l: &[Dugum]) -> Value {
    l.iter().map(|d| json!([d.b, d.p, d.rol, d.durum, d.ad, d.kutu, if d.ust == usize::MAX { -1 } else { d.ust as i64 }, d.derin, d.metin, d.ipucu, d.web])).collect()
}

#[cfg(test)]
mod sinama {
    use super::dokunma;
    #[test]
    fn yerel_yazinin_icine_girilmez() {
        for rol in [29, 83, 116] {
            assert!(dokunma(rol, "Bağlantısı adında görünmeyen başlık", false));
        }
        assert!(dokunma(88, "<a href=x>y</a>", false));
        for rol in [88, 43, 32, 23, 61, 39] {
            assert!(!dokunma(rol, "Belgeler", false));
        }
    }
    #[test]
    fn web_davranisi_degismez() {
        for rol in [29, 83, 88, 116] {
            assert!(!dokunma(rol, "Başlık", true));
            assert!(!dokunma(rol, "href= özniteliği nedir", true));
            assert!(dokunma(rol, "<a href=x>y</a>", true));
        }
    }
}
