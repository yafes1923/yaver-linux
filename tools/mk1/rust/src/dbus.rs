//! Küçük D-Bus istemcisi. `cok` onlarca soruyu tek yazışta yollar, yanıtları birlikte toplar: ekran okumanın hızı buradan gelir.
use std::collections::HashMap;
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
use std::os::linux::net::SocketAddrExt;
use std::os::unix::net::{SocketAddr, UnixStream};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::{Arc, Condvar, Mutex, mpsc};
use std::time::{Duration, Instant};

#[derive(Clone, Debug, PartialEq)]
pub enum Deger {
    Bayt(u8),
    Dogru(bool),
    I16(i16),
    U16(u16),
    I32(i32),
    U32(u32),
    I64(i64),
    U64(u64),
    F64(f64),
    Yazi(String),
    Yol(String),
    Imza(String),
    Fd(u32),
    /// eleman imzası, elemanlar
    Dizi(String, Vec<Deger>),
    Baytlar(Vec<u8>),
    Yapi(Vec<Deger>),
    /// anahtar imzası, değer imzası, çiftler
    Sozluk(String, String, Vec<(Deger, Deger)>),
    Kutu(Box<Deger>),
}
use Deger::*;

pub fn s(x: &str) -> Deger {
    Yazi(x.into())
}

impl Deger {
    pub fn imza(&self) -> String {
        match self {
            Bayt(_) => "y".into(),
            Dogru(_) => "b".into(),
            I16(_) => "n".into(),
            U16(_) => "q".into(),
            I32(_) => "i".into(),
            U32(_) => "u".into(),
            I64(_) => "x".into(),
            U64(_) => "t".into(),
            F64(_) => "d".into(),
            Yazi(_) => "s".into(),
            Yol(_) => "o".into(),
            Imza(_) => "g".into(),
            Fd(_) => "h".into(),
            Dizi(i, _) => format!("a{i}"),
            Baytlar(_) => "ay".into(),
            Yapi(v) => format!("({})", v.iter().map(Deger::imza).collect::<String>()),
            Sozluk(a, b, _) => format!("a{{{a}{b}}}"),
            Kutu(_) => "v".into(),
        }
    }
    pub fn yazi(&self) -> &str {
        match self {
            Yazi(x) | Yol(x) | Imza(x) => x,
            Kutu(k) => k.yazi(),
            _ => "",
        }
    }
    pub fn kesir(&self) -> Option<f64> {
        match self {
            F64(x) => Some(*x),
            Kutu(k) => k.kesir(),
            _ => None,
        }
    }
    pub fn sayi(&self) -> i64 {
        match self {
            Bayt(x) => *x as i64,
            Dogru(x) => *x as i64,
            I16(x) => *x as i64,
            U16(x) => *x as i64,
            I32(x) => *x as i64,
            U32(x) | Fd(x) => *x as i64,
            I64(x) => *x,
            U64(x) => *x as i64,
            F64(x) => *x as i64,
            Kutu(k) => k.sayi(),
            _ => 0,
        }
    }
    pub fn liste(&self) -> &[Deger] {
        match self {
            Dizi(_, v) | Yapi(v) => v,
            Kutu(k) => k.liste(),
            _ => &[],
        }
    }
    pub fn al(&self, ad: &str) -> Option<&Deger> {
        match self {
            Sozluk(_, _, v) => v.iter().find(|(k, _)| k.yazi() == ad).map(|(_, d)| d),
            Kutu(k) => k.al(ad),
            _ => None,
        }
    }
}

fn boy(k: u8) -> usize {
    match k {
        b'n' | b'q' => 2,
        b'b' | b'i' | b'u' | b's' | b'o' | b'a' | b'h' => 4,
        b'x' | b't' | b'd' | b'(' | b'{' => 8,
        _ => 1,
    }
}

fn hizala(b: &mut Vec<u8>, n: usize) {
    b.resize(b.len().next_multiple_of(n), 0);
}

pub fn yaz(b: &mut Vec<u8>, d: &Deger) {
    let u32le = |b: &mut Vec<u8>, x: u32| {
        hizala(b, 4);
        b.extend(x.to_le_bytes());
    };
    match d {
        Bayt(x) => b.push(*x),
        Dogru(x) => u32le(b, *x as u32),
        I16(x) => { hizala(b, 2); b.extend(x.to_le_bytes()) }
        U16(x) => { hizala(b, 2); b.extend(x.to_le_bytes()) }
        I32(x) => u32le(b, *x as u32),
        U32(x) | Fd(x) => u32le(b, *x),
        I64(x) => { hizala(b, 8); b.extend(x.to_le_bytes()) }
        U64(x) => { hizala(b, 8); b.extend(x.to_le_bytes()) }
        F64(x) => { hizala(b, 8); b.extend(x.to_le_bytes()) }
        Yazi(x) | Yol(x) => {
            u32le(b, x.len() as u32);
            b.extend(x.as_bytes());
            b.push(0);
        }
        Imza(x) => {
            b.push(x.len() as u8);
            b.extend(x.as_bytes());
            b.push(0);
        }
        Baytlar(v) => {
            u32le(b, v.len() as u32);
            b.extend(v);
        }
        Dizi(i, v) => {
            u32le(b, 0);
            let yer = b.len() - 4;
            hizala(b, boy(i.as_bytes()[0]));
            let bas = b.len();
            v.iter().for_each(|x| yaz(b, x));
            let n = (b.len() - bas) as u32;
            b[yer..yer + 4].copy_from_slice(&n.to_le_bytes());
        }
        Sozluk(_, _, v) => {
            u32le(b, 0);
            let yer = b.len() - 4;
            hizala(b, 8);
            let bas = b.len();
            for (k, x) in v {
                hizala(b, 8);
                yaz(b, k);
                yaz(b, x);
            }
            let n = (b.len() - bas) as u32;
            b[yer..yer + 4].copy_from_slice(&n.to_le_bytes());
        }
        Yapi(v) => {
            hizala(b, 8);
            v.iter().for_each(|x| yaz(b, x));
        }
        Kutu(k) => {
            yaz(b, &Imza(k.imza()));
            yaz(b, k);
        }
    }
}

/// İmzanın ilk tam türünün uzunluğu: "a(so)u" -> 5
fn tur_boyu(i: &[u8]) -> Option<usize> {
    let mut j = 0;
    while *i.get(j)? == b'a' {
        j += 1;
    }
    if matches!(i[j], b'(' | b'{') {
        let mut d = 0i32;
        loop {
            match *i.get(j)? {
                b'(' | b'{' => d += 1,
                b')' | b'}' => d -= 1,
                _ => {}
            }
            if d == 0 {
                break;
            }
            j += 1;
        }
    }
    Some(j + 1)
}

/// Karşı taraftan gelen veri: her uzunluk denetlenir, bozuk ileti `None` olur, program düşmez.
pub struct Okur<'a> {
    b: &'a [u8],
    i: usize,
    derin: u8,
}
impl<'a> Okur<'a> {
    pub fn yeni(b: &'a [u8], i: usize) -> Self {
        Okur { b, i, derin: 0 }
    }
    fn al(&mut self, n: usize) -> Option<&'a [u8]> {
        let r = self.b.get(self.i..self.i.checked_add(n)?)?;
        self.i += n;
        Some(r)
    }
    fn hiza(&mut self, n: usize) {
        self.i = self.i.next_multiple_of(n);
    }
    fn u32(&mut self) -> Option<u32> {
        self.hiza(4);
        Some(u32::from_le_bytes(self.al(4)?.try_into().ok()?))
    }
    fn u64(&mut self) -> Option<u64> {
        self.hiza(8);
        Some(u64::from_le_bytes(self.al(8)?.try_into().ok()?))
    }
    fn metin(&mut self, n: usize) -> Option<String> {
        let r = String::from_utf8_lossy(self.al(n)?).into_owned();
        self.al(1)?;
        Some(r)
    }
    pub fn oku(&mut self, imza: &[u8]) -> Option<Deger> {
        if self.derin > 32 {
            return None;
        }
        Some(match *imza.first()? {
            b'y' => Bayt(self.al(1)?[0]),
            b'b' => Dogru(self.u32()? != 0),
            b'n' => { self.hiza(2); I16(i16::from_le_bytes(self.al(2)?.try_into().ok()?)) }
            b'q' => { self.hiza(2); U16(u16::from_le_bytes(self.al(2)?.try_into().ok()?)) }
            b'i' => I32(self.u32()? as i32),
            b'u' => U32(self.u32()?),
            b'h' => Fd(self.u32()?),
            b'x' => I64(self.u64()? as i64),
            b't' => U64(self.u64()?),
            b'd' => F64(f64::from_bits(self.u64()?)),
            b's' => { let n = self.u32()? as usize; Yazi(self.metin(n)?) }
            b'o' => { let n = self.u32()? as usize; Yol(self.metin(n)?) }
            b'g' => { let n = self.al(1)?[0] as usize; Imza(self.metin(n)?) }
            b'v' => {
                let n = self.al(1)?[0] as usize;
                let i = self.metin(n)?;
                if tur_boyu(i.as_bytes())? != i.len() {
                    return None;
                }
                self.derin += 1;
                let d = self.oku(i.as_bytes())?;
                self.derin -= 1;
                Kutu(Box::new(d))
            }
            b'a' => {
                let ic = &imza[1..];
                let n = self.u32()? as usize;
                self.hiza(boy(*ic.first()?));
                let son = self.i.checked_add(n)?;
                if son > self.b.len() {
                    return None;
                }
                if ic == b"y" {
                    return Some(Baytlar(self.al(n)?.to_vec()));
                }
                self.derin += 1;
                let d = if ic[0] == b'{' {
                    if ic.len() < 4 {
                        return None;
                    }
                    let (k, g) = (&ic[1..2], &ic[2..ic.len() - 1]);
                    let mut v = vec![];
                    while self.i < son {
                        self.hiza(8);
                        v.push((self.oku(k)?, self.oku(g)?));
                    }
                    Sozluk(String::from_utf8_lossy(k).into(), String::from_utf8_lossy(g).into(), v)
                } else {
                    let mut v = vec![];
                    while self.i < son {
                        v.push(self.oku(ic)?);
                    }
                    Dizi(String::from_utf8_lossy(ic).into(), v)
                };
                self.derin -= 1;
                d
            }
            b'(' => {
                if imza.len() < 3 {
                    return None; // boş yapı: sonsuz döngüye girmesin
                }
                self.hiza(8);
                self.derin += 1;
                let v = self.hepsi(&imza[1..imza.len() - 1])?;
                self.derin -= 1;
                Yapi(v)
            }
            _ => return None,
        })
    }
    pub fn hepsi(&mut self, mut imza: &[u8]) -> Option<Vec<Deger>> {
        let mut v = vec![];
        while !imza.is_empty() {
            let n = tur_boyu(imza)?;
            v.push(self.oku(&imza[..n])?);
            imza = &imza[n..];
        }
        Some(v)
    }
}

#[derive(Debug, Default)]
pub struct Ileti {
    pub tur: u8,
    pub no: u32,
    pub yanit_no: u32,
    pub yol: String,
    pub arayuz: String,
    pub uye: String,
    pub hata: String,
    pub gonderen: String,
    pub govde: Vec<Deger>,
    pub fd: Vec<OwnedFd>,
}

fn coz(b: &[u8]) -> Option<(Ileti, usize)> {
    let mut m = Ileti { tur: b[1], no: u32::from_le_bytes(b[8..12].try_into().ok()?), ..Default::default() };
    let mut o = Okur::yeni(b, 12);
    let (mut imza, mut fd) = (String::new(), 0);
    for a in o.oku(b"a(yv)")?.liste() {
        let [k, d] = a.liste() else { return None };
        let y = d.yazi().to_string();
        match k.sayi() {
            1 => m.yol = y,
            2 => m.arayuz = y,
            3 => m.uye = y,
            4 => m.hata = y,
            5 => m.yanit_no = d.sayi() as u32,
            7 => m.gonderen = y,
            8 => imza = y,
            9 => fd = d.sayi() as usize,
            _ => {}
        }
    }
    o.hiza(8);
    m.govde = o.hepsi(imza.as_bytes())?;
    Some((m, fd))
}

pub struct Soru<'a> {
    pub ad: &'a str,
    pub yol: &'a str,
    pub arayuz: &'a str,
    pub uye: &'a str,
    pub govde: Vec<Deger>,
}
pub fn soru<'a>(ad: &'a str, yol: &'a str, arayuz: &'a str, uye: &'a str, govde: Vec<Deger>) -> Soru<'a> {
    Soru { ad, yol, arayuz, uye, govde }
}

type Kutucuk = Arc<(Mutex<(usize, Vec<Option<Ileti>>)>, Condvar)>;
#[derive(Default)]
struct Bekleyen {
    harita: Mutex<HashMap<u32, (Kutucuk, usize)>>,
    koptu: AtomicBool,
}

/// Bir D-Bus bağlantısı; iplikler arasında paylaşılır.
#[derive(Clone)]
pub struct Yolcu {
    yazar: Arc<Mutex<UnixStream>>,
    no: Arc<AtomicU32>,
    bek: Arc<Bekleyen>,
    pub ad: String,
}

fn ileti(no: u32, tur: u8, bayrak: u8, alan: Vec<(u8, Deger)>, govde: &[Deger]) -> Vec<u8> {
    let mut g = vec![];
    govde.iter().for_each(|d| yaz(&mut g, d));
    let mut alan: Vec<Deger> = alan.into_iter().map(|(k, d)| Yapi(vec![Bayt(k), Kutu(Box::new(d))])).collect();
    if !govde.is_empty() {
        alan.push(Yapi(vec![Bayt(8), Kutu(Box::new(Imza(govde.iter().map(Deger::imza).collect())))]));
    }
    let mut b = vec![b'l', tur, bayrak, 1];
    b.extend((g.len() as u32).to_le_bytes());
    b.extend(no.to_le_bytes());
    yaz(&mut b, &Dizi("(yv)".into(), alan));
    hizala(&mut b, 8);
    b.extend(g);
    b
}

/// Dosya tanıtıcılarıyla birlikte yollar.
pub fn fdli_yolla(s: &UnixStream, b: &[u8], fd: &[RawFd]) -> io::Result<usize> {
    let mut ek = [0u64; 16];
    let mut iov = libc::iovec { iov_base: b.as_ptr() as *mut _, iov_len: b.len() };
    let mut m: libc::msghdr = unsafe { std::mem::zeroed() };
    m.msg_iov = &mut iov;
    m.msg_iovlen = 1;
    if !fd.is_empty() {
        let n = std::mem::size_of_val(fd) as u32;
        // SAFETY: `ek` 128 bayt, en çok 8 tanıtıcı yazılır
        unsafe {
            assert!(fd.len() <= 8);
            m.msg_control = ek.as_mut_ptr().cast();
            m.msg_controllen = libc::CMSG_SPACE(n) as usize;
            let c = libc::CMSG_FIRSTHDR(&m);
            (*c).cmsg_level = libc::SOL_SOCKET;
            (*c).cmsg_type = libc::SCM_RIGHTS;
            (*c).cmsg_len = libc::CMSG_LEN(n) as usize;
            std::ptr::copy_nonoverlapping(fd.as_ptr(), libc::CMSG_DATA(c).cast(), fd.len());
        }
    }
    let r = unsafe { libc::sendmsg(s.as_raw_fd(), &m, libc::MSG_NOSIGNAL) };
    if r < 0 { Err(io::Error::last_os_error()) } else { Ok(r as usize) }
}

/// Okur; gelen tanıtıcıları `fdler`e ekler. 0: karşı taraf kapattı.
pub fn fdli_al(s: &UnixStream, b: &mut [u8], fdler: &mut Vec<OwnedFd>) -> io::Result<usize> {
    let mut ek = [0u64; 32];
    let mut iov = libc::iovec { iov_base: b.as_mut_ptr().cast(), iov_len: b.len() };
    let mut m: libc::msghdr = unsafe { std::mem::zeroed() };
    m.msg_iov = &mut iov;
    m.msg_iovlen = 1;
    m.msg_control = ek.as_mut_ptr().cast();
    m.msg_controllen = 256;
    let n = unsafe { libc::recvmsg(s.as_raw_fd(), &mut m, libc::MSG_CMSG_CLOEXEC) };
    if n < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: başlıklar çekirdeğin yazdığı ek veriden gelir
    unsafe {
        let mut c = libc::CMSG_FIRSTHDR(&m);
        while !c.is_null() {
            if (*c).cmsg_level == libc::SOL_SOCKET && (*c).cmsg_type == libc::SCM_RIGHTS {
                let adet = ((*c).cmsg_len - libc::CMSG_LEN(0) as usize) / 4;
                for i in 0..adet {
                    fdler.push(OwnedFd::from_raw_fd(libc::CMSG_DATA(c).cast::<RawFd>().add(i).read_unaligned()));
                }
            }
            c = libc::CMSG_NXTHDR(&m, c);
        }
    }
    Ok(n as usize)
}

fn baglan(adres: &str) -> io::Result<UnixStream> {
    let mut son = io::Error::other("D-Bus adresi yok");
    for a in adres.split(';') {
        let Some(g) = a.strip_prefix("unix:") else { continue };
        let al = |ad: &str| g.split(',').find_map(|x| x.strip_prefix(ad)?.strip_prefix('=')).map(str::to_string);
        let r = match (al("path"), al("abstract")) {
            (Some(p), _) => UnixStream::connect(p),
            (_, Some(p)) => SocketAddr::from_abstract_name(p).and_then(|a| UnixStream::connect_addr(&a)),
            _ => continue,
        };
        match r {
            Ok(mut s) => {
                s.set_read_timeout(Some(Duration::from_secs(3)))?;
                let kim: String = unsafe { libc::getuid() }.to_string().bytes().map(|b| format!("{b:02x}")).collect();
                s.write_all(format!("\0AUTH EXTERNAL {kim}\r\nNEGOTIATE_UNIX_FD\r\nBEGIN\r\n").as_bytes())?;
                let (mut al, mut b) = (vec![], [0u8; 1]);
                while al.iter().filter(|&&x| x == b'\n').count() < 2 {
                    s.read_exact(&mut b)?;
                    al.push(b[0]);
                }
                if !al.starts_with(b"OK") {
                    return Err(io::Error::other("D-Bus kimliği kabul etmedi"));
                }
                s.set_read_timeout(None)?;
                return Ok(s);
            }
            Err(e) => son = e,
        }
    }
    Err(son)
}

impl Yolcu {
    /// `gelen`: sinyaller ve bize yöneltilen çağrılar buraya düşer.
    pub fn bagla(adres: &str, gelen: Option<mpsc::Sender<Ileti>>) -> Result<Yolcu, String> {
        let s = baglan(adres).map_err(|e| format!("D-Bus: {e}"))?;
        let bek = Arc::new(Bekleyen::default());
        let (o, b) = (s.try_clone().map_err(|e| e.to_string())?, bek.clone());
        std::thread::Builder::new().name("dbus".into()).stack_size(256 << 10).spawn(move || dinle(o, b, gelen)).map_err(|e| e.to_string())?;
        let mut y = Yolcu { yazar: Arc::new(Mutex::new(s)), no: Arc::new(AtomicU32::new(1)), bek, ad: String::new() };
        y.ad = y.sor(soru("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "Hello", vec![]), 3000)?.first().map(|d| d.yazi().to_string()).unwrap_or_default();
        Ok(y)
    }
    pub fn oturum(gelen: Option<mpsc::Sender<Ileti>>) -> Result<Yolcu, String> {
        let a = std::env::var("DBUS_SESSION_BUS_ADDRESS").unwrap_or_else(|_| format!("unix:path=/run/user/{}/bus", unsafe { libc::getuid() }));
        Yolcu::bagla(&a, gelen)
    }
    fn yolla(&self, sorular: &[Soru], fd: &[RawFd], ms: u64) -> Vec<Option<Ileti>> {
        let n = sorular.len();
        let kutu: Kutucuk = Arc::new((Mutex::new((n, (0..n).map(|_| None).collect())), Condvar::new()));
        let (mut ham, mut nolar) = (Vec::with_capacity(n * 160), Vec::with_capacity(n));
        {
            let mut h = self.bek.harita.lock().unwrap();
            for (i, q) in sorular.iter().enumerate() {
                let no = self.no.fetch_add(1, Ordering::Relaxed).max(1);
                let mut alan = vec![(1, Yol(q.yol.into())), (2, s(q.arayuz)), (3, s(q.uye)), (6, s(q.ad))];
                if !fd.is_empty() {
                    alan.push((9, U32(fd.len() as u32)));
                }
                ham.extend(ileti(no, 1, 0, alan, &q.govde));
                h.insert(no, (kutu.clone(), i));
                nolar.push(no);
            }
        }
        let gitti = {
            let mut y = self.yazar.lock().unwrap();
            let ilk = if fd.is_empty() { Ok(0) } else { fdli_yolla(&y, &ham, fd) };
            ilk.and_then(|k| y.write_all(&ham[k..])).is_ok()
        };
        let son = Instant::now() + Duration::from_millis(if gitti { ms } else { 0 });
        let mut k = kutu.0.lock().unwrap();
        while k.0 > 0 && !self.bek.koptu.load(Ordering::Acquire) {
            let kalan = son.saturating_duration_since(Instant::now());
            if kalan.is_zero() {
                break;
            }
            k = kutu.1.wait_timeout(k, kalan.min(Duration::from_millis(250))).unwrap().0;
        }
        let r = std::mem::take(&mut k.1);
        let eksik = k.0 > 0;
        drop(k);
        if eksik {
            let mut h = self.bek.harita.lock().unwrap();
            nolar.iter().for_each(|n| { h.remove(n); });
        }
        r
    }
    /// Hepsi birden; yanıtsız ya da hatalı olanın yeri None.
    pub fn cok(&self, sorular: &[Soru], ms: u64) -> Vec<Option<Vec<Deger>>> {
        if sorular.is_empty() {
            return vec![];
        }
        self.yolla(sorular, &[], ms).into_iter().map(|m| m.filter(|m| m.tur == 2).map(|m| m.govde)).collect()
    }
    pub fn sor_fd(&self, q: Soru, fd: &[RawFd], ms: u64) -> Result<Vec<Deger>, String> {
        let uye = q.uye.to_string();
        match self.yolla(&[q], fd, ms).pop().flatten() {
            None => Err(format!("{uye}: {ms} ms içinde yanıt yok")),
            Some(m) if m.tur == 2 => Ok(m.govde),
            Some(m) => Err(format!("{uye}: {} {}", m.hata, m.govde.first().map(|d| d.yazi()).unwrap_or(""))),
        }
    }
    pub fn sor(&self, q: Soru, ms: u64) -> Result<Vec<Deger>, String> {
        self.sor_fd(q, &[], ms)
    }
    pub fn yanitla(&self, m: &Ileti, govde: &[Deger]) {
        let b = ileti(self.no.fetch_add(1, Ordering::Relaxed).max(1), 2, 1, vec![(5, U32(m.no)), (6, s(&m.gonderen))], govde);
        let _ = self.yazar.lock().unwrap().write_all(&b);
    }
    pub fn koptu(&self) -> bool {
        self.bek.koptu.load(Ordering::Acquire)
    }
}

const EN_BUYUK: usize = 64 << 20;

fn dinle(s: UnixStream, bek: Arc<Bekleyen>, gelen: Option<mpsc::Sender<Ileti>>) {
    let (mut t, mut oku, mut fdler) = (Vec::<u8>::new(), vec![0u8; 1 << 16], vec![]);
    'dis: while let Ok(n) = fdli_al(&s, &mut oku, &mut fdler) {
        if n == 0 {
            break;
        }
        t.extend(&oku[..n]);
        let mut yer = 0;
        while t.len() - yer >= 16 {
            let u = |i: usize| u32::from_le_bytes(t[yer + i..yer + i + 4].try_into().unwrap()) as usize;
            let bas = (16 + u(12)).next_multiple_of(8);
            let boy = bas + u(4);
            if t[yer] != b'l' || boy > EN_BUYUK {
                break 'dis; // yalnız küçük uçlu ileti beklenir
            }
            if t.len() - yer < boy {
                break;
            }
            if let Some((mut m, fd)) = coz(&t[yer..yer + boy]) {
                m.fd = fdler.drain(..fd.min(fdler.len())).collect();
                if m.tur == 2 || m.tur == 3 {
                    if let Some((k, i)) = bek.harita.lock().unwrap().remove(&m.yanit_no) {
                        let mut g = k.0.lock().unwrap();
                        if let Some(y) = g.1.get_mut(i) {
                            *y = Some(m);
                            g.0 -= 1;
                            if g.0 == 0 {
                                k.1.notify_all();
                            }
                        }
                    }
                } else if let Some(g) = &gelen {
                    let _ = g.send(m);
                }
            }
            yer += boy;
        }
        t.drain(..yer);
        if t.capacity() > 1 << 20 && t.len() < 1 << 16 {
            t.shrink_to(1 << 16);
        }
    }
    bek.koptu.store(true, Ordering::Release);
}

#[cfg(test)]
mod testler {
    use super::*;

    #[test]
    fn gidis_donus() {
        let v = vec![
            s("ğüş€"), Dogru(true), I16(-2), Bayt(7), U16(3), I32(-4), U32(5), I64(-6), U64(7), F64(0.5), Yol("/a".into()), Imza("a(so)".into()), Baytlar(vec![0, 1]),
            Dizi("(so)".into(), vec![Yapi(vec![s("a"), Yol("/b".into())]), Yapi(vec![s(""), Yol("/".into())])]), Dizi("ai".into(), vec![Dizi("i".into(), vec![I32(1)]), Dizi("i".into(), vec![])]),
            Sozluk("s".into(), "v".into(), vec![(s("k"), Kutu(Box::new(Dizi("s".into(), vec![s("x")])))), (s("l"), Kutu(Box::new(Yapi(vec![I32(1), I32(2)]))))]),
        ];
        let imza: String = v.iter().map(Deger::imza).collect();
        for kayma in 0..8 {
            let mut b = vec![0; kayma];
            v.iter().for_each(|d| yaz(&mut b, d));
            let mut o = Okur::yeni(&b, kayma);
            assert_eq!(o.hepsi(imza.as_bytes()).unwrap(), v);
            assert_eq!(o.i, b.len());
        }
    }

    #[test]
    fn bozuk_veri_dusurmez() {
        let mut b = vec![];
        yaz(&mut b, &Sozluk("s".into(), "v".into(), vec![(s("anahtar"), Kutu(Box::new(Dizi("s".into(), vec![s("x"), s("yy")]))))]));
        for i in 0..b.len() {
            for x in [0u8, 1, 0x7f, 0xff] {
                let mut c = b.clone();
                c[i] = x;
                let _ = Okur::yeni(&c, 0).oku(b"a{sv}");
                let _ = Okur::yeni(&c[..i], 0).oku(b"a{sv}");
            }
        }
        for i in ["", "a", "(", "((", "a{", "z", "a{s", "a()", "a{}", "()", "a{s}", "aa()"] {
            let _ = Okur::yeni(&b, 0).hepsi(i.as_bytes());
        }
        let ic = "v\0".repeat(200).into_bytes();
        let ic: Vec<u8> = ic.chunks(2).flat_map(|c| [1, c[0], 0]).collect();
        assert!(Okur::yeni(&ic, 0).oku(b"v").is_none());
    }
}
