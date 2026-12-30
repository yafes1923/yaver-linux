//! Fare ve klavye: KWin'in sahte giriş protokolü (org_kde_kwin_fake_input), Wayland diliyle doğrudan.
use crate::dbus::fdli_al;
use std::collections::HashMap;
use std::ffi::{CString, c_char, c_int, c_void};
use std::io::{self, Write};
use std::os::fd::{AsRawFd, OwnedFd};
use std::os::unix::net::UnixStream;
use std::time::{Duration, Instant};

#[link(name = "libxkbcommon.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn xkb_context_new(f: c_int) -> *mut c_void;
    fn xkb_context_unref(c: *mut c_void);
    fn xkb_keymap_new_from_string(c: *mut c_void, s: *const c_char, bicim: c_int, f: c_int) -> *mut c_void;
    fn xkb_keymap_unref(k: *mut c_void);
    fn xkb_keymap_min_keycode(k: *mut c_void) -> u32;
    fn xkb_keymap_max_keycode(k: *mut c_void) -> u32;
    fn xkb_keymap_num_levels_for_key(k: *mut c_void, t: u32, d: u32) -> u32;
    fn xkb_keymap_key_get_syms_by_level(k: *mut c_void, t: u32, d: u32, s: u32, c: *mut *const u32) -> c_int;
    fn xkb_keymap_key_get_mods_for_level(k: *mut c_void, t: u32, d: u32, s: u32, m: *mut u32, n: usize) -> usize;
    fn xkb_keymap_mod_get_index(k: *mut c_void, ad: *const c_char) -> u32;
    fn xkb_keysym_to_utf32(s: u32) -> u32;
    fn xkb_keysym_from_name(ad: *const c_char, f: c_int) -> u32;
}

const SHIFT: u32 = 42;
const ALTGR: u32 = 100;
pub struct Giris {
    s: UnixStream,
    no: u32,
    sahte: u32,
    harf: HashMap<char, (u32, u8)>,
    simge: HashMap<u32, u32>,
    metin: CString,
    duzen: u32,
}

pub(crate) fn emir(b: &mut Vec<u8>, nesne: u32, is: u16, a: &[u32]) {
    b.extend(nesne.to_le_bytes());
    b.extend((((8 + a.len() * 4) as u32) << 16 | is as u32).to_le_bytes());
    a.iter().for_each(|x| b.extend(x.to_le_bytes()));
}
pub(crate) fn sabit(x: f64) -> u32 {
    (x * 256.0) as i32 as u32
}
pub(crate) struct Okunan {
    pub t: Vec<u8>,
    pub fd: Vec<OwnedFd>,
}
impl Okunan {
    /// Bir sonraki olay: nesne, iş, gövde
    pub fn al(&mut self, s: &UnixStream) -> io::Result<(u32, u16, Vec<u8>)> {
        loop {
            if self.t.len() >= 8 {
                let u = |i: usize| u32::from_le_bytes(self.t[i..i + 4].try_into().unwrap());
                let n = (u(4) >> 16) as usize;
                if n < 8 {
                    return Err(io::Error::other("bozuk Wayland iletisi"));
                }
                if self.t.len() >= n {
                    let r = (u(0), u(4) as u16, self.t[8..n].to_vec());
                    self.t.drain(..n);
                    return Ok(r);
                }
            }
            let mut b = [0u8; 16384];
            let n = fdli_al(s, &mut b, &mut self.fd)?;
            if n == 0 {
                return Err(io::Error::other("Wayland kapandı"));
            }
            self.t.extend(&b[..n]);
        }
    }
}

impl Giris {
    pub fn bagla() -> Result<Self, String> {
        let h = |e: io::Error| format!("Wayland: {e}");
        let ad = std::env::var("WAYLAND_DISPLAY").unwrap_or("wayland-0".into());
        let yer = if ad.starts_with('/') { ad } else { format!("{}/{ad}", std::env::var("XDG_RUNTIME_DIR").unwrap_or_default()) };
        let mut s = UnixStream::connect(yer).map_err(h)?;
        s.set_read_timeout(Some(Duration::from_secs(3))).map_err(h)?;
        let (mut b, mut o, mut dunya) = (vec![], Okunan { t: vec![], fd: vec![] }, HashMap::new());
        emir(&mut b, 1, 1, &[2]);
        emir(&mut b, 1, 0, &[3]);
        s.write_all(&b).map_err(h)?;
        loop {
            let (n, is, g) = o.al(&s).map_err(h)?;
            let u = |i: usize| g.get(i..i + 4).map_or(0, |x| u32::from_le_bytes(x.try_into().unwrap()));
            if n == 2 && is == 0 {
                let l = u(4) as usize;
                let ad = String::from_utf8_lossy(g.get(8..7 + l).unwrap_or(&[])).to_string();
                dunya.insert(ad, (u(0), u(g.len() - 4)));
            } else if n == 3 {
                break;
            }
        }
        let sec = |b: &mut Vec<u8>, ad: &str, en: u32, no: u32| -> Result<(), String> {
            let &(kim, su) = dunya.get(ad).ok_or(format!("KWin {ad} vermiyor (izin gerekiyor)"))?;
            let mut a = vec![kim, ad.len() as u32 + 1];
            let mut y = ad.as_bytes().to_vec();
            y.resize((y.len() + 1).next_multiple_of(4), 0);
            a.extend(y.chunks(4).map(|c| u32::from_le_bytes(c.try_into().unwrap())));
            a.extend([su.min(en), no]);
            emir(b, 2, 0, &a);
            Ok(())
        };
        b.clear();
        sec(&mut b, "org_kde_kwin_fake_input", 4, 4)?;
        sec(&mut b, "wl_seat", 5, 5)?;
        emir(&mut b, 4, 0, &[6, u32::from_le_bytes(*b"Yaver"[..4].as_array().unwrap()), u32::from_le_bytes([b'r', 0, 0, 0]), 9, u32::from_le_bytes(*b"masa"), u32::from_le_bytes([0xc3, 0xbc, b's', b't']), 0]);
        emir(&mut b, 5, 1, &[6]);
        emir(&mut b, 1, 0, &[7]);
        s.write_all(&b).map_err(h)?;
        let mut harita = None;
        loop {
            let (n, is, g) = o.al(&s).map_err(h)?;
            if n == 1 && is == 0 {
                return Err(format!("Wayland hatası: {}", String::from_utf8_lossy(&g[12.min(g.len())..])));
            }
            if n == 6 && is == 0 && !o.fd.is_empty() {
                let f = std::fs::File::from(o.fd.remove(0));
                let boy = u32::from_le_bytes(g[4..8].try_into().unwrap()) as usize;
                harita = haritayi_oku(&f, boy);
            }
            if n == 7 {
                break;
            }
        }
        let metin: CString = harita.ok_or("klavye düzeni alınamadı")?;
        let (harf, simge) = haritayi_coz(&metin, 0).ok_or("klavye düzeni çözülemedi")?;
        s.set_nonblocking(false).map_err(h)?;
        Ok(Giris { s, no: 7, sahte: 4, harf, simge, metin, duzen: 0 })
    }
    /// KDE'de o an seçili klavye düzeni (0: ilki)
    pub fn duzen_sec(&mut self, d: u32) -> Result<(), String> {
        if d != self.duzen {
            (self.harf, self.simge) = haritayi_coz(&self.metin, d).ok_or("klavye düzeni çözülemedi")?;
            self.duzen = d;
        }
        Ok(())
    }
    /// Yollar ve KWin'in işlediğini görene dek bekler.
    fn bitir(&mut self, mut b: Vec<u8>) -> Result<(), String> {
        let h = |e: io::Error| format!("Wayland: {e}");
        self.no += 1;
        let no = self.no;
        emir(&mut b, 1, 0, &[no]);
        self.s.write_all(&b).map_err(h)?;
        let (mut o, son) = (Okunan { t: vec![], fd: vec![] }, Instant::now() + Duration::from_secs(3));
        while Instant::now() < son {
            let (n, is, g) = o.al(&self.s).map_err(h)?;
            if n == 1 && is == 0 {
                return Err(format!("Wayland hatası: {}", String::from_utf8_lossy(&g[12.min(g.len())..])));
            }
            if n == no {
                return Ok(());
            }
        }
        Err("KWin yanıt vermedi".into())
    }
    fn tus(&self, b: &mut Vec<u8>, t: u32, bas: bool) {
        emir(b, self.sahte, 10, &[t, bas as u32]);
    }
    pub fn fare_say(&mut self, x: f64, y: f64, dugme: &str, kez: u32) -> Result<u32, (u32, String)> {
        let mut b = vec![];
        emir(&mut b, self.sahte, 9, &[sabit(x), sabit(y)]);
        self.bitir(b).map_err(|e| (0, e))?;
        let d = match dugme { "sag" => 0x111, "orta" => 0x112, _ => 0x110 };
        let mut giden = 0u32;
        for _ in 0..kez {
            let mut b = vec![];
            emir(&mut b, self.sahte, 2, &[d, 1]);
            emir(&mut b, self.sahte, 2, &[d, 0]);
            self.bitir(b).map_err(|e| (giden, e))?;
            giden += 1;
        }
        Ok(giden)
    }
    pub fn fare(&mut self, x: f64, y: f64, dugme: &str, kez: u32) -> Result<(), String> {
        self.fare_say(x, y, dugme, kez).map(|_| ()).map_err(|(_, e)| e)
    }
    pub fn teker(&mut self, x: f64, y: f64, dy: f64) -> Result<(), String> {
        let mut b = vec![];
        emir(&mut b, self.sahte, 9, &[sabit(x), sabit(y)]);
        for _ in 0..(dy.abs().ceil() as u32).min(30) {
            emir(&mut b, self.sahte, 3, &[0, sabit(15.0 * dy.signum())]);
        }
        self.bitir(b)
    }
    /// Klavye düzeninde bulunmayan ilk harf
    pub fn yazilamaz(&self, metin: &str) -> Option<char> {
        metin.chars().find(|c| !matches!(c, '\n' | '\t') && !self.harf.contains_key(c))
    }
    /// `yumusak`: satır sonu Shift+Enter olur (web'de gönderme sayılmaz)
    pub fn yaz(&mut self, metin: &str, yumusak: bool) -> Result<(), String> {
        if let Some(c) = self.yazilamaz(metin) {
            return Err(format!("klavye düzeninde yok: {c:?}"));
        }
        let harfler: Vec<char> = metin.chars().collect();
        for parca in harfler.chunks(24) {
            let (mut b, mut tutulan) = (vec![], 0u8);
            for c in parca {
                let (t, d) = match c { '\n' => (28, yumusak as u8), '\t' => (15, 0), c => self.harf[c] };
                for (bit, k) in [(1, SHIFT), (2, ALTGR)] {
                    if (tutulan ^ d) & bit != 0 {
                        self.tus(&mut b, k, d & bit != 0);
                    }
                }
                tutulan = d;
                self.tus(&mut b, t, true);
                self.tus(&mut b, t, false);
            }
            for (bit, k) in [(1, SHIFT), (2, ALTGR)] {
                if tutulan & bit != 0 {
                    self.tus(&mut b, k, false);
                }
            }
            self.bitir(b)?;
        }
        Ok(())
    }
    /// Odak yazı alanında değilken harfler düğme kısayolu olabilir; Qt aynı düğmenin 100 ms içindeki ikinci basışını yutar (KCalc: "1212" → "12").
    /// Yalnız yinelenen harfin önünde beklenir.
    pub fn yaz_ayri(&mut self, metin: &str, yumusak: bool) -> Result<(), String> {
        let mut son: HashMap<char, std::time::Instant> = HashMap::new();
        let ara = std::time::Duration::from_millis(130);
        for c in metin.chars() {
            if let Some(g) = son.get(&c).map(|t| t.elapsed()).filter(|g| *g < ara) {
                std::thread::sleep(ara - g);
            }
            self.yaz(&c.to_string(), yumusak)?;
            son.insert(c, std::time::Instant::now());
        }
        Ok(())
    }
    /// ["ctrl", "s"]
    pub fn kisayol(&mut self, l: &[String]) -> Result<(), String> {
        let mut k = vec![];
        for (i, t) in l.iter().enumerate() {
            let ad = t.to_lowercase();
            // değiştiriciler ve en sonda tek asıl tuş: "tab+enter" iki ayrı basış olurdu, ikincisini kimse denetlememiş olurdu
            if i + 1 < l.len() && !matches!(ad.as_str(), "ctrl" | "shift" | "alt" | "altgr" | "meta") {
                return Err(format!("tuş dizisi gönderilmez: {}", l.join("+")));
            }
            k.push(match ad.as_str() {
                "ctrl" | "control" => 29, "shift" => SHIFT, "alt" => 56, "altgr" => ALTGR, "meta" | "super" | "win" => 125,
                "enter" | "return" => 28, "esc" | "escape" => 1, "tab" => 15, "space" | "boşluk" => 57, "backspace" => 14, "delete" | "del" => 111, "insert" => 110,
                "home" => 102, "end" => 107, "pageup" | "pgup" => 104, "pagedown" | "pgdn" => 109, "up" => 103, "down" => 108, "left" => 105, "right" => 106, "menu" => 127,
                x if x.chars().count() == 1 => self.harf.get(&x.chars().next().unwrap()).filter(|h| h.1 == 0).map(|h| h.0).ok_or(format!("tuş yok: {t}"))?,
                _ => {
                    // yalnız F1–F24; başka tuş adı kabul edilmez (Python tarafı da aynı listeyi kullanır)
                    let f = ad.strip_prefix('f').and_then(|n| n.parse::<u32>().ok()).filter(|n| (1..=24).contains(n)).ok_or(format!("tuş yok: {t}"))?;
                    let c = CString::new(format!("F{f}")).map_err(|e| e.to_string())?;
                    let sim = unsafe { xkb_keysym_from_name(c.as_ptr(), 0) };
                    *self.simge.get(&sim).ok_or(format!("tuş yok: {t}"))?
                }
            });
        }
        let mut b = vec![];
        k.iter().for_each(|&t| self.tus(&mut b, t, true));
        k.iter().rev().for_each(|&t| self.tus(&mut b, t, false));
        self.bitir(b)
    }
}

type Harita = (HashMap<char, (u32, u8)>, HashMap<u32, u32>);
fn haritayi_oku(f: &std::fs::File, boy: usize) -> Option<CString> {
    let p = unsafe { libc::mmap(std::ptr::null_mut(), boy, libc::PROT_READ, libc::MAP_PRIVATE, f.as_raw_fd(), 0) };
    if p == libc::MAP_FAILED || boy == 0 {
        return None;
    }
    let ham = unsafe { std::slice::from_raw_parts(p.cast::<u8>(), boy) };
    let metin = CString::new(ham.split(|&b| b == 0).next()?).ok();
    unsafe { libc::munmap(p, boy) };
    metin
}
fn haritayi_coz(metin: &CString, duzen: u32) -> Option<Harita> {
    let (mut harf, mut simge) = (HashMap::<char, (u32, u8)>::new(), HashMap::new());
    // SAFETY: libxkbcommon işaretçileri bu işlevde açılıp kapanır
    unsafe {
        let c = xkb_context_new(1);
        let k = xkb_keymap_new_from_string(c, metin.as_ptr(), 1, 0);
        if k.is_null() {
            xkb_context_unref(c);
            return None;
        }
        let bit = |ad: &str| { let a = CString::new(ad).unwrap(); let i = xkb_keymap_mod_get_index(k, a.as_ptr()); if i < 32 { 1u32 << i } else { 0 } };
        let (sh, ag) = (bit("Shift"), bit("Mod5"));
        for t in xkb_keymap_min_keycode(k).max(9)..=xkb_keymap_max_keycode(k).min(255) {
            for d in 0..xkb_keymap_num_levels_for_key(k, t, duzen).min(8) {
                let (mut l, mut m) = (std::ptr::null(), [0u32; 16]);
                if xkb_keymap_key_get_syms_by_level(k, t, duzen, d, &mut l) != 1 {
                    continue;
                }
                let sim = *l;
                if d == 0 {
                    simge.entry(sim).or_insert(t - 8);
                }
                let n = xkb_keymap_key_get_mods_for_level(k, t, duzen, d, m.as_mut_ptr(), 16);
                let Some(tut) = m[..n].iter().find_map(|&x| match x { 0 => Some(0u8), x if x == sh => Some(1), x if x == ag => Some(2), x if x == sh | ag => Some(3), _ => None }) else { continue };
                if let Some(h) = char::from_u32(xkb_keysym_to_utf32(sim)).filter(|h| !h.is_control()) {
                    let e = harf.entry(h).or_insert((t - 8, tut));
                    if e.1.count_ones() > tut.count_ones() {
                        *e = (t - 8, tut);
                    }
                }
            }
        }
        xkb_keymap_unref(k);
        xkb_context_unref(c);
    }
    Some((harf, simge))
}
