//! Ekran resmi: yalnız ağaç yetmediğinde istenir. KWin'den ham piksel, JPEG olarak.
use crate::dbus::{Deger, Yolcu, s, soru};
use std::io::Read;
use std::os::fd::{AsRawFd, FromRawFd};

const PROFIL: &str = "org.kde.KWin.ScreenShot2";
/// `pencere`: KWin kimliği. En büyük kenar `en_cok`u aşarsa tam sayı oranla küçültülür. (jpeg, en, boy, oran)
pub fn cek(y: &Yolcu, pencere: &str, en_cok: usize, kirp: Option<Vec<usize>>) -> Result<(Vec<u8>, usize, usize, usize), String> {
    let mut fd = [0; 2];
    if unsafe { libc::pipe2(fd.as_mut_ptr(), libc::O_CLOEXEC) } != 0 {
        return Err("boru açılamadı".into());
    }
    let (mut oku, yaz) = unsafe { (std::fs::File::from_raw_fd(fd[0]), std::fs::File::from_raw_fd(fd[1])) };
    let ayar = Deger::Sozluk("s".into(), "v".into(), ["include-cursor", "include-decoration", "include-shadow"].iter().map(|a| (s(a), Deger::Kutu(Box::new(Deger::Dogru(false))))).collect());
    let r = y.sor_fd(soru(PROFIL, "/org/kde/KWin/ScreenShot2", PROFIL, "CaptureWindow", vec![s(pencere), ayar, Deger::Fd(0)]), &[yaz.as_raw_fd()], 3000)?;
    drop(yaz);
    let al = |ad: &str| r[0].al(ad).map(|x| x.sayi() as usize).ok_or(format!("resimde {ad} yok"));
    let (en, boy, adim, bicim) = (al("width")?, al("height")?, al("stride")?, al("format")?);
    if en == 0 || boy == 0 || adim < en * 4 || adim * boy > 256 << 20 {
        return Err("resim boyu geçersiz".into());
    }
    let mut ham = Vec::with_capacity(adim * boy);
    oku.by_ref().take((adim * boy) as u64).read_to_end(&mut ham).map_err(|e| e.to_string())?;
    if ham.len() < adim * boy {
        return Err("resim eksik geldi".into());
    }
    let (sol, ust, en, boy) = match kirp.as_deref() {
        Some(&[x, y, e, b]) if x < en && y < boy => (x, y, e.min(en - x), b.min(boy - y)),
        Some(_) => return Err("kırpma alanı pencerenin dışında".into()),
        None => (0, 0, en, boy),
    };
    if en == 0 || boy == 0 {
        return Err("kırpılan resim boş".into());
    }
    let oran = en.max(boy).div_ceil(en_cok).max(1);
    let (e, b) = (en / oran, boy / oran);
    let mut rgb = Vec::with_capacity(e * b * 3);
    let ters = matches!(bicim, 4..=6); // QImage RGB32/ARGB32: bellekte B G R A
    for j in 0..b {
        let s = &ham[(ust + j * oran) * adim + sol * 4..];
        for i in 0..e {
            let p = &s[i * oran * 4..i * oran * 4 + 3];
            if ters { rgb.extend([p[2], p[1], p[0]]) } else { rgb.extend(p) }
        }
    }
    let mut j = vec![];
    jpeg_encoder::Encoder::new(&mut j, 78).encode(&rgb, e as u16, b as u16, jpeg_encoder::ColorType::Rgb).map_err(|e| e.to_string())?;
    Ok((j, e, b, oran))
}
