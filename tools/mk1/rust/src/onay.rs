//! Onay penceresi: soruyu gösterir, yalnız kullanıcının fare tıklamasını yanıt sayar. Araç takımı yok: dışarıdan eklenti, tema ya da erişilebilirlik eylemi yüklenemez.
//! KDE'nin en üst katmanında durur (sıradan pencere örtemez) ve klavye odağı almaz (o sırada basılan Enter "evet" olmaz, onaylanacak programın odağı bozulmaz).
use crate::giris::{Okunan, emir};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::ffi::{CString, c_char, c_double, c_int, c_void};
use std::io::{Read, Write};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::os::unix::net::UnixStream;

#[link(name = "libcairo.so.2", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn cairo_image_surface_create_for_data(d: *mut u8, bicim: c_int, en: c_int, boy: c_int, satir: c_int) -> *mut c_void;
    fn cairo_surface_flush(s: *mut c_void);
    fn cairo_surface_destroy(s: *mut c_void);
    fn cairo_create(s: *mut c_void) -> *mut c_void;
    fn cairo_destroy(c: *mut c_void);
    fn cairo_scale(c: *mut c_void, x: c_double, y: c_double);
    fn cairo_set_source_rgb(c: *mut c_void, r: c_double, g: c_double, b: c_double);
    fn cairo_rectangle(c: *mut c_void, x: c_double, y: c_double, en: c_double, boy: c_double);
    fn cairo_fill(c: *mut c_void);
    fn cairo_save(c: *mut c_void);
    fn cairo_restore(c: *mut c_void);
    fn cairo_clip(c: *mut c_void);
    fn cairo_move_to(c: *mut c_void, x: c_double, y: c_double);
}
#[link(name = "libpango-1.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn pango_layout_set_text(l: *mut c_void, t: *const c_char, n: c_int);
    fn pango_layout_set_width(l: *mut c_void, en: c_int);
    fn pango_layout_set_wrap(l: *mut c_void, w: c_int);
    fn pango_layout_set_auto_dir(l: *mut c_void, e: c_int);
    fn pango_layout_get_pixel_size(l: *mut c_void, en: *mut c_int, boy: *mut c_int);
    fn pango_layout_set_font_description(l: *mut c_void, f: *const c_void);
    fn pango_font_description_from_string(s: *const c_char) -> *mut c_void;
    fn pango_font_description_free(f: *mut c_void);
}
#[link(name = "libpangocairo-1.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn pango_cairo_create_layout(c: *mut c_void) -> *mut c_void;
    fn pango_cairo_show_layout(c: *mut c_void, l: *mut c_void);
}
#[link(name = "libgobject-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_object_unref(o: *mut c_void);
}

const EN: i32 = 700;
const KENAR: i32 = 22;
const ETIKET: i32 = 118;
const DUGME: (i32, i32) = (150, 40);
/// Görünür olduktan sonra "Evet" bu kadar süre kapalıdır: pencere tam tıklarken açıldıysa o tık yanıt olmaz.
const HAZIR_MS: u64 = 1000;

pub fn simdi() -> u64 {
    let mut t = libc::timespec { tv_sec: 0, tv_nsec: 0 };
    unsafe { libc::clock_gettime(libc::CLOCK_BOOTTIME, &mut t) }; // uykuda geçen süre de sayılır
    t.tv_sec as u64 * 1000 + t.tv_nsec as u64 / 1_000_000
}

/// Yazı yönünü değiştiren, görünmeyen ve denetim harfleri gösterilmez; satır sonu görünür işaret olur.
pub fn temiz(s: &str) -> String {
    s.chars().filter_map(|c| match c {
        '\n' => Some('⏎'),
        c if c.is_control() || matches!(c as u32, 0xAD | 0x34F | 0x61C | 0x115F | 0x1160 | 0x180E | 0x200B..=0x200F | 0x2028..=0x202E | 0x2060..=0x206F | 0x3164 | 0xFE00..=0xFE0F | 0xFEFF | 0xFFA0 | 0xFFF9..=0xFFFB | 0xE000..=0xF8FF | 0xE0000..=0x10FFFF) => None,
        c => Some(c),
    }).collect()
}

/// FNV-1a: Muhafız, yanıtın kendi yolladığı metne verildiğini bununla eşleştirir (gizlilik için değil, karışıklığa karşı).
pub fn ozet(b: &[u8]) -> String {
    format!("{:016x}", b.iter().fold(0xcbf29ce484222325u64, |h, &x| (h ^ x as u64).wrapping_mul(0x100000001b3)))
}

struct Parca {
    metin: String,
    x: i32,
    y: i32,
    en: i32,
    font: &'static str,
    renk: (f64, f64, f64),
    boy: i32,
}
struct Resim {
    fd: OwnedFd,
    ptr: *mut u8,
    boyut: usize,
}
impl Drop for Resim {
    fn drop(&mut self) {
        unsafe { libc::munmap(self.ptr.cast(), self.boyut) };
    }
}

unsafe fn duzen(c: *mut c_void, metin: &str, en: i32, font: &str) -> (*mut c_void, i32, i32) {
    unsafe {
        let l = pango_cairo_create_layout(c);
        let f = CString::new(font).unwrap();
        let fd = pango_font_description_from_string(f.as_ptr());
        pango_layout_set_font_description(l, fd);
        pango_font_description_free(fd);
        pango_layout_set_auto_dir(l, 0);
        pango_layout_set_width(l, en * 1024);
        pango_layout_set_wrap(l, 2);
        pango_layout_set_text(l, metin.as_ptr().cast(), metin.len() as c_int);
        let (mut a, mut b) = (0, 0);
        pango_layout_get_pixel_size(l, &mut a, &mut b);
        (l, a, b)
    }
}
fn boy_olc(c: *mut c_void, metin: &str, en: i32, font: &str) -> i32 {
    unsafe {
        let (l, _, b) = duzen(c, metin, en, font);
        g_object_unref(l);
        b
    }
}

pub struct Pencere {
    parca: Vec<Parca>,
    pub boy: i32,
    pub evet: [i32; 4],
    pub hayir: [i32; 4],
    pub kapat: [i32; 4],
    /// Yapılacak iş, hedef ve gerekçe bütünüyle sığdı mı; sığmadıysa "Evet" verilemez.
    pub tam: bool,
}

const F_BASLIK: &str = "Noto Sans, Sans Bold 13px";
const F_IS: &str = "Noto Sans, Sans Bold 17px";
const F_ETIKET: &str = "Noto Sans, Sans Bold 13px";
const F_METIN: &str = "Noto Sans, Sans 14px";
const F_EK: &str = "Noto Sans, Sans 12px";
const KOYU: (f64, f64, f64) = (0.10, 0.12, 0.14);
const SOLUK: (f64, f64, f64) = (0.36, 0.39, 0.42);

/// Sorudan yerleşim. `en_boy`: ekranda ayrılabilecek en büyük yükseklik.
pub fn yerlesim(q: &Value, en_boy: i32) -> Pencere {
    let mut bos = [0u8; 4];
    let (s, c) = unsafe {
        let s = cairo_image_surface_create_for_data(bos.as_mut_ptr(), 0, 1, 1, 4);
        (s, cairo_create(s))
    };
    let y = |a: &str| temiz(q[a].as_str().unwrap_or("")).trim().to_string();
    let mut p = vec![Parca { metin: "Yaver Kontrol izninizi istiyor".into(), x: KENAR, y: 13, en: EN - 2 * KENAR - 40, font: F_BASLIK, renk: (1.0, 1.0, 1.0), boy: 24 }];
    let mut yer = 46 + 16;
    let genis = EN - 2 * KENAR;
    let is_ = y("is");
    let b = boy_olc(c, &is_, genis, F_IS);
    p.push(Parca { metin: is_.clone(), x: KENAR, y: yer, en: genis, font: F_IS, renk: KOYU, boy: b });
    yer += b + 14;
    for (ad, a) in [("Risk", "risk"), ("Uygulama", "uygulama"), ("Pencere", "pencere"), ("Dosya", "dosya"), ("Neden soruldu", "neden")] {
        let m = y(a);
        if m.is_empty() {
            continue;
        }
        let b = boy_olc(c, &m, genis - ETIKET, if a == "risk" { F_ETIKET } else { F_METIN }).max(18);
        p.push(Parca { metin: ad.into(), x: KENAR, y: yer, en: ETIKET, font: F_ETIKET, renk: SOLUK, boy: 20 });
        p.push(Parca { metin: m.clone(), x: KENAR + ETIKET, y: yer - 1, en: genis - ETIKET, font: if a == "risk" { F_ETIKET } else { F_METIN }, renk: if a == "risk" { (0.68, 0.10, 0.08) } else { KOYU }, boy: b });
        yer += b + 7;
    }
    let l = |a: &str| q[a].as_array().into_iter().flatten().filter_map(|x| x.as_str()).map(temiz).filter(|x| !x.trim().is_empty()).collect::<Vec<_>>();
    let onemli = l("onemli");
    let font = if onemli.iter().map(|m| m.chars().count()).sum::<usize>() > 700 { F_EK } else { F_METIN };
    for m in onemli {
        let b = boy_olc(c, &m, genis, font);
        p.push(Parca { metin: m, x: KENAR, y: yer, en: genis, font, renk: KOYU, boy: b });
        yer += b + 6;
    }
    let son = en_boy - DUGME.1 - 2 * 18 - 20;
    let tam = yer <= son && !is_.is_empty() && q["eksik"] != true;
    if !tam {
        p.truncate(2);
        p[1].metin = is_.chars().take(300).collect();
        yer = 46 + 16 + boy_olc(c, &p[1].metin, genis, F_IS) + 14;
        let m = "Bu isteğin tamamı ekrana sığmıyor ya da eksik. Göremediğiniz bir işe izin veremezsiniz; yalnız Hayır seçilebilir.".to_string();
        let b = boy_olc(c, &m, genis, F_METIN);
        p[1].boy = yer - 62 - 14;
        p.push(Parca { metin: m, x: KENAR, y: yer, en: genis, font: F_METIN, renk: (0.75, 0.10, 0.10), boy: b });
        yer += b + 8;
    } else {
        let mut kalan = 0usize;
        for m in l("ek") {
            let b = boy_olc(c, &m, genis, F_EK) + 4;
            if kalan > 0 || yer + b > son - 18 {
                kalan += m.chars().count();
                continue;
            }
            p.push(Parca { metin: m, x: KENAR, y: yer, en: genis, font: F_EK, renk: SOLUK, boy: b });
            yer += b;
        }
        if kalan > 0 {
            p.push(Parca { metin: format!("… ayrıntıların {kalan} harfi sığmadı"), x: KENAR, y: yer, en: genis, font: F_EK, renk: (0.75, 0.10, 0.10), boy: 18 });
            yer += 18;
        }
    }
    unsafe {
        cairo_destroy(c);
        cairo_surface_destroy(s);
    }
    yer += 18;
    let hayir = [EN - KENAR - DUGME.0, yer, DUGME.0, DUGME.1];
    Pencere { parca: p, boy: yer + DUGME.1 + 18, evet: [hayir[0] - 14 - DUGME.0, yer, DUGME.0, DUGME.1], hayir, kapat: [EN - 42, 4, 38, 38], tam }
}

impl Pencere {
    fn ciz(&self, olcek: f64, durum: &Durum) -> Result<(Resim, i32, i32), String> {
        let (en, boy) = ((EN as f64 * olcek).round() as i32, (self.boy as f64 * olcek).round() as i32);
        let boyut = (en * 4 * boy) as usize;
        let ad = c"yaver-onay";
        let r = unsafe {
            let f = libc::memfd_create(ad.as_ptr(), libc::MFD_CLOEXEC);
            if f < 0 {
                return Err("bellek açılamadı".into());
            }
            let fd = OwnedFd::from_raw_fd(f);
            if libc::ftruncate(f, boyut as i64) != 0 {
                return Err("bellek ayrılamadı".into());
            }
            let ptr = libc::mmap(std::ptr::null_mut(), boyut, libc::PROT_READ | libc::PROT_WRITE, libc::MAP_SHARED, f, 0);
            if ptr == libc::MAP_FAILED {
                return Err("bellek eşlenemedi".into());
            }
            Resim { fd, ptr: ptr.cast(), boyut }
        };
        unsafe {
            let s = cairo_image_surface_create_for_data(r.ptr, 0, en, boy, en * 4);
            let c = cairo_create(s);
            cairo_scale(c, en as f64 / EN as f64, boy as f64 / self.boy as f64);
            let kutu = |k: [i32; 4], (a, b, d): (f64, f64, f64)| {
                cairo_set_source_rgb(c, a, b, d);
                cairo_rectangle(c, k[0] as f64, k[1] as f64, k[2] as f64, k[3] as f64);
                cairo_fill(c);
            };
            let yaz = |m: &str, x: i32, y: i32, w: i32, f: &str, (a, b, d): (f64, f64, f64), orta: Option<i32>| {
                let (l, g, h) = duzen(c, m, w, f);
                cairo_set_source_rgb(c, a, b, d);
                let (x, y) = orta.map_or((x, y), |boy| (x + (w - g) / 2, y + (boy - h) / 2));
                cairo_move_to(c, x as f64, y as f64);
                pango_cairo_show_layout(c, l);
                g_object_unref(l);
            };
            let vurgu = (0.72, 0.33, 0.02);
            kutu([0, 0, EN, self.boy], vurgu);
            kutu([3, 46, EN - 6, self.boy - 49], (0.985, 0.985, 0.985));
            for p in &self.parca {
                cairo_save(c); // üst üste binen harf işaretleri komşu satırı boyayamasın
                cairo_rectangle(c, p.x as f64, p.y as f64, p.en as f64, p.boy as f64);
                cairo_clip(c);
                yaz(&p.metin, p.x, p.y, p.en, p.font, p.renk, None);
                cairo_restore(c);
            }
            yaz("✕", self.kapat[0], self.kapat[1], self.kapat[2], F_IS, (1.0, 1.0, 1.0), Some(self.kapat[3]));
            let ust = |k: [i32; 4]| durum.ust == k;
            let acik = durum.evet_acik && self.tam;
            kutu(self.hayir, if ust(self.hayir) { (0.16, 0.22, 0.29) } else { (0.22, 0.29, 0.37) });
            yaz("Hayır", self.hayir[0], self.hayir[1], self.hayir[2], F_IS, (1.0, 1.0, 1.0), Some(self.hayir[3]));
            let e = self.evet;
            kutu(e, if acik { vurgu } else { (0.80, 0.80, 0.80) });
            kutu([e[0] + 2, e[1] + 2, e[2] - 4, e[3] - 4], if acik && ust(e) { (1.0, 0.92, 0.84) } else { (0.985, 0.985, 0.985) });
            yaz("Evet", e[0], e[1], e[2], F_IS, if acik { vurgu } else { (0.62, 0.62, 0.62) }, Some(e[3]));
            yaz(&format!("{} sn içinde yanıt gelmezse Hayır sayılır.", durum.kalan), KENAR, e[1] + 11, e[0] - KENAR - 10, F_EK, SOLUK, None);
            cairo_surface_flush(s);
            cairo_destroy(c);
            cairo_surface_destroy(s);
        }
        Ok((r, en, boy))
    }
}

fn icinde(k: [i32; 4], f: Option<(f64, f64)>) -> bool {
    f.is_some_and(|(x, y)| x >= k[0] as f64 && x < (k[0] + k[2]) as f64 && y >= k[1] as f64 && y < (k[1] + k[3]) as f64)
}

#[derive(Clone, PartialEq, Default)]
struct Durum {
    /// farenin üstünde durduğu düğme; fare her kıpırdadığında değil, bu değişince çizilir
    ust: [i32; 4],
    evet_acik: bool,
    kalan: u64,
}

struct Yol {
    s: UnixStream,
    o: Okunan,
    b: Vec<u8>,
    no: u32,
}
impl Yol {
    fn yeni(&mut self) -> u32 {
        self.no += 1;
        self.no
    }
    fn yolla(&mut self, fd: Option<i32>) -> Result<(), String> {
        let b = std::mem::take(&mut self.b);
        let mut i = 0;
        let fdl: Vec<i32> = fd.into_iter().collect();
        while i < b.len() {
            i += crate::dbus::fdli_yolla(&self.s, &b[i..], if i == 0 { &fdl } else { &[] }).map_err(|e| format!("Wayland: {e}"))?;
        }
        Ok(())
    }
    fn olay(&mut self) -> Result<(u32, u16, Vec<u8>), String> {
        let (n, is, g) = self.o.al(&self.s).map_err(|e| format!("Wayland: {e}"))?;
        if n == 1 && is == 0 {
            return Err(format!("Wayland hatası: {}", String::from_utf8_lossy(&g[12.min(g.len())..])));
        }
        Ok((n, is, g))
    }
    /// Tamponda bütün bir olay var mı (varsa beklemeden okunur)
    fn dolu(&self) -> bool {
        self.o.t.len() >= 8 && self.o.t.len() >= u16::from_le_bytes([self.o.t[6], self.o.t[7]]) as usize
    }
}
fn yazi(a: &mut Vec<u32>, m: &str) {
    a.push(m.len() as u32 + 1);
    let mut y = m.as_bytes().to_vec();
    y.resize((y.len() + 1).next_multiple_of(4), 0);
    a.extend(y.chunks(4).map(|c| u32::from_le_bytes(c.try_into().unwrap())));
}
fn u(g: &[u8], i: usize) -> u32 {
    g.get(i..i + 4).map_or(0, |x| u32::from_le_bytes(x.try_into().unwrap()))
}
fn bildir(d: Value) {
    let mut c = std::io::stdout().lock();
    let _ = writeln!(c, "{d}").and_then(|_| c.flush());
}

/// Soruyu gösterir ve yanıtı yazar. Hata, kapanma, süre: hepsi "hayır".
pub fn sor(satir: &str) -> Result<(bool, &'static str), String> {
    let q: Value = serde_json::from_str(satir).map_err(|_| "soru okunamadı")?;
    let (bas, sure) = (simdi(), q["sure"].as_f64().filter(|s| *s > 0.0 && *s <= 600.0).ok_or("süre yok")?);
    let son = bas + (sure * 1000.0) as u64;
    let ad = std::env::var("WAYLAND_DISPLAY").unwrap_or("wayland-0".into());
    let yer = if ad.starts_with('/') { ad } else { format!("{}/{ad}", std::env::var("XDG_RUNTIME_DIR").unwrap_or_default()) };
    let s = UnixStream::connect(yer).map_err(|e| format!("Wayland: {e}"))?;
    s.set_read_timeout(Some(std::time::Duration::from_secs(3))).map_err(|e| e.to_string())?;
    let mut w = Yol { s, o: Okunan { t: vec![], fd: vec![] }, b: vec![], no: 3 };
    emir(&mut w.b, 1, 1, &[2]);
    emir(&mut w.b, 1, 0, &[3]);
    w.yolla(None)?;
    let mut ekranlar: Vec<u32> = vec![];
    let mut dunya: HashMap<String, (u32, u32)> = HashMap::new();
    loop {
        let (n, is, g) = w.olay()?;
        if n == 2 && is == 0 {
            let l = u(&g, 4) as usize;
            let ad = String::from_utf8_lossy(g.get(8..7 + l).unwrap_or(&[])).to_string();
            if ad == "wl_output" {
                ekranlar.push(u(&g, 0));
            }
            dunya.entry(ad).or_insert((u(&g, 0), u(&g, g.len().saturating_sub(4))));
        } else if n == 3 {
            break;
        }
    }
    let bagla = |w: &mut Yol, ad: &str, en: u32| -> Option<u32> {
        let &(kim, su) = dunya.get(ad)?;
        let no = w.yeni();
        let mut a = vec![kim];
        yazi(&mut a, ad);
        a.extend([su.min(en), no]);
        emir(&mut w.b, 2, 0, &a);
        Some(no)
    };
    let yok = |ad: &str| format!("masaüstü {ad} vermiyor");
    let birlestir = bagla(&mut w, "wl_compositor", 4).ok_or(yok("wl_compositor"))?;
    let shm = bagla(&mut w, "wl_shm", 1).ok_or(yok("wl_shm"))?;
    let katman = bagla(&mut w, "zwlr_layer_shell_v1", 3).ok_or(yok("en üst katmanı"))?;
    let koltuk = bagla(&mut w, "wl_seat", 5).ok_or(yok("wl_seat"))?;
    let xdg = bagla(&mut w, "zxdg_output_manager_v1", 2);
    let (bakis, kesir, imlec) = (bagla(&mut w, "wp_viewporter", 1), bagla(&mut w, "wp_fractional_scale_manager_v1", 1), bagla(&mut w, "wp_cursor_shape_manager_v1", 1));
    let (yuzey, fare) = (w.yeni(), w.yeni());
    emir(&mut w.b, birlestir, 0, &[yuzey]);
    emir(&mut w.b, koltuk, 0, &[fare]);
    let (mut bakis_no, mut kesir_no, mut imlec_no, mut katman_no) = (0, 0, 0, 0);
    if let (Some(b), Some(k)) = (bakis, kesir) {
        (bakis_no, kesir_no) = (w.yeni(), w.yeni());
        emir(&mut w.b, b, 1, &[bakis_no, yuzey]);
        emir(&mut w.b, k, 1, &[kesir_no, yuzey]);
    }
    if let Some(i) = imlec {
        imlec_no = w.yeni();
        emir(&mut w.b, i, 1, &[imlec_no, fare]);
    }
    // pencerenin hangi ekrana geleceği önceden bilinmez: en alçak ekrana sığacak boy seçilir
    let mut xdg_no: Vec<u32> = vec![];
    for kim in ekranlar.iter().take(8) {
        let c = w.yeni();
        let mut a = vec![*kim];
        yazi(&mut a, "wl_output");
        a.extend([2, c]);
        emir(&mut w.b, 2, 0, &a);
        if let Some(x) = xdg {
            let n = w.yeni();
            emir(&mut w.b, x, 1, &[n, c]);
            xdg_no.push(n);
        }
    }
    let esit = w.yeni();
    emir(&mut w.b, 1, 0, &[esit]);
    w.yolla(None)?;
    let (mut mantik_boy, mut olcek) = (0i32, 1.0f64);
    let mut p: Option<Pencere> = None;
    let mut fare_yeri = None::<(f64, f64)>;
    // "Evet" ancak açık görünen karesi ekrana geldikten sonra gelen basışla verilir. Sıra önemlidir, saat değil: süreç takılıp geç işlese de önceki tık önce okunur
    let (mut evet_kare, mut evet_gorundu) = (0u32, false);
    let (mut hazir, mut ilk_kare, mut kare, mut basili, mut cizilen, mut d) = (false, 0u32, None::<u64>, 0u8, None::<(Durum, f64)>, Durum::default());
    let mut eski: Vec<(u32, Resim)> = vec![];
    let mut acilis_kapali = 0u64;
    loop {
        // her olaydan sonra: süre ve çizim
        let t = simdi();
        if t >= son {
            return Ok((false, "süre"));
        }
        d.kalan = (son - t).div_ceil(1000);
        d.evet_acik = kare.is_some_and(|k| t >= k + HAZIR_MS && t >= acilis_kapali);
        d.ust = p.as_ref().and_then(|p| [p.evet, p.hayir, p.kapat].into_iter().find(|k| icinde(*k, fare_yeri))).unwrap_or_default();
        if !d.evet_acik {
            (evet_kare, evet_gorundu) = (0, false);
        }
        if let Some(p) = p.as_ref().filter(|_| hazir)
            && cizilen.as_ref().is_none_or(|c| *c != (d.clone(), olcek))
        {
            let (r, en, boy) = p.ciz(olcek, &d)?;
            let (havuz, tampon) = (w.yeni(), w.yeni());
            emir(&mut w.b, shm, 0, &[havuz, r.boyut as u32]);
            emir(&mut w.b, havuz, 0, &[tampon, 0, en as u32, boy as u32, en as u32 * 4, 0]);
            emir(&mut w.b, havuz, 1, &[]);
            if bakis_no != 0 {
                emir(&mut w.b, bakis_no, 2, &[EN as u32, p.boy as u32]);
            }
            emir(&mut w.b, yuzey, 1, &[tampon, 0, 0]);
            emir(&mut w.b, yuzey, 9, &[0, 0, en as u32, boy as u32]);
            if ilk_kare == 0 {
                ilk_kare = w.yeni();
                emir(&mut w.b, yuzey, 3, &[ilk_kare]);
            }
            if d.evet_acik && evet_kare == 0 {
                evet_kare = w.yeni();
                emir(&mut w.b, yuzey, 3, &[evet_kare]);
            }
            emir(&mut w.b, yuzey, 6, &[]);
            w.yolla(Some(r.fd.as_raw_fd()))?;
            eski.push((tampon, r));
            cizilen = Some((d.clone(), olcek));
        }
        if !w.dolu() {
            let mut l = [libc::pollfd { fd: w.s.as_raw_fd(), events: libc::POLLIN, revents: 0 }, libc::pollfd { fd: 0, events: libc::POLLIN, revents: 0 }];
            let bekle = if kare.is_some() && !d.evet_acik { 60 } else { ((son - t - 1) % 1000 + 1) as i32 };
            unsafe { libc::poll(l.as_mut_ptr(), 2, bekle) };
            if l[1].revents != 0 {
                let mut x = [0u8; 1];
                // Muhafız başka bir şey yollamaz: gelen her bayt ya da kapanan hat soruyu bitirir
                let _ = std::io::stdin().read(&mut x);
                return Ok((false, "geri çekildi"));
            }
            if l[0].revents == 0 {
                continue;
            }
        }
        let (n, is, g) = w.olay()?;
        let yeri = |i: usize| (u(&g, i) as i32 as f64 / 256.0, u(&g, i + 4) as i32 as f64 / 256.0);
        if xdg_no.contains(&n) {
            if is == 1 {
                let b = u(&g, 4) as i32; // kesirli ölçekte tek doğru boy budur
                mantik_boy = if mantik_boy > 0 { mantik_boy.min(b) } else { b };
            }
        } else if n == esit {
            let y = yerlesim(&q, if mantik_boy > 0 { mantik_boy } else { 600 }.clamp(400, 1000) * 88 / 100);
            katman_no = w.yeni();
            let mut a = vec![katman_no, yuzey, 0, 3];
            yazi(&mut a, "yaver-onay");
            emir(&mut w.b, katman, 0, &a);
            emir(&mut w.b, katman_no, 0, &[EN as u32, y.boy as u32]);
            emir(&mut w.b, katman_no, 2, &[u32::MAX]); // panellerin yerini de kullanır
            emir(&mut w.b, katman_no, 4, &[0]); // klavye odağı alınmaz
            emir(&mut w.b, yuzey, 6, &[]);
            w.yolla(None)?;
            p = Some(y);
        } else if n == katman_no && katman_no != 0 {
            if is == 1 {
                return Ok((false, "kapatıldı"));
            }
            let (en, boy) = (u(&g, 4), u(&g, 8));
            if (en != 0 && (en as i32) < EN) || (boy != 0 && p.as_ref().is_some_and(|p| (boy as i32) < p.boy)) {
                return Err("masaüstü pencereye yeterli yer vermedi".into());
            }
            emir(&mut w.b, katman_no, 6, &[u(&g, 0)]);
            hazir = true;
            cizilen = None;
        } else if n == kesir_no && kesir_no != 0 {
            olcek = (u(&g, 0) as f64 / 120.0).clamp(1.0, 4.0);
        } else if n == ilk_kare && ilk_kare != 0 {
            kare = Some(simdi());
            let p = p.as_ref().ok_or("yerleşim yok")?;
            bildir(json!({"gorundu": true, "no": q["no"], "ozet": ozet(satir.as_bytes()), "tam": p.tam, "en": EN, "boy": p.boy, "evet": p.evet, "hayir": p.hayir, "kapat": p.kapat}));
        } else if n == evet_kare && evet_kare != 0 {
            evet_gorundu = true;
        } else if let Some(i) = eski.iter().position(|(t, _)| *t == n) {
            emir(&mut w.b, n, 0, &[]);
            eski.remove(i);
        } else if n == fare {
            match is {
                0 => {
                    fare_yeri = Some(yeri(8));
                    if imlec_no != 0 {
                        emir(&mut w.b, imlec_no, 1, &[u(&g, 0), 1]);
                        w.yolla(None)?;
                    }
                }
                1 => (fare_yeri, basili) = (None, 0),
                2 => fare_yeri = Some(yeri(4)),
                3 if u(&g, 8) == 0x110 => {
                    let Some(p) = p.as_ref().filter(|_| kare.is_some()) else { continue };
                    let hangi = if icinde(p.hayir, fare_yeri) { 1 } else if icinde(p.kapat, fare_yeri) { 2 } else if icinde(p.evet, fare_yeri) { 3 } else { 0 };
                    if u(&g, 12) == 1 {
                        basili = hangi;
                        if hangi == 3 && !(d.evet_acik && evet_gorundu && p.tam) {
                            basili = 0;
                            acilis_kapali = simdi() + HAZIR_MS;
                            (evet_kare, evet_gorundu) = (0, false); // art arda tıklayan biri daha okumadı
                        }
                    } else {
                        let b = std::mem::take(&mut basili);
                        match (b == hangi, b) {
                            (true, 1) => return Ok((false, "hayır")),
                            (true, 2) => return Ok((false, "kapatıldı")),
                            (true, 3) if p.tam && simdi() < son => {
                                // Muhafız pencerenin o anda ekranda ve üstünün açık olduğuna bakar, sonra hattı kapatır; pencere o zamana dek durur
                                bildir(json!({"yanit": true, "neden": "evet", "no": q["no"], "ozet": ozet(satir.as_bytes())}));
                                let mut l = libc::pollfd { fd: 0, events: libc::POLLIN, revents: 0 };
                                unsafe { libc::poll(&mut l, 1, 2000) };
                                return Ok((true, "evet"));
                            }
                            _ => {}
                        }
                    }
                }
                _ => {}
            }
        }
    }
}

#[cfg(test)]
mod test {
    use super::*;
    #[test]
    fn yon_ve_gorunmez_harfler_atilir() {
        assert_eq!(temiz("a\u{202E}b\u{200B}c\nd\u{7}"), "abc⏎d");
    }
    #[test]
    fn sigmayan_soruya_evet_yok() {
        let q = |n: usize| json!({"is": "Komut çalıştırılacak", "uygulama": "Konsole", "neden": "x", "onemli": ["rm ".repeat(n)], "ek": ["ayrıntı ".repeat(400)]});
        let a = yerlesim(&q(5), 660);
        assert!(a.tam && a.boy <= 660, "{}", a.boy);
        let b = yerlesim(&q(4000), 660);
        assert!(!b.tam && b.boy <= 660, "{}", b.boy);
        assert!(!yerlesim(&json!({"is": ""}), 660).tam);
        assert!(!yerlesim(&json!({"is": "x", "eksik": true}), 660).tam);
    }
}
