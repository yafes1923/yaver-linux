//! Yalnız yalıtılmış sınama oturumu için: verilen noktaya bir kez tıklar (kullanıcının yerine geçen robot). Ürüne girmez.
fn main() {
    let a: Vec<f64> = std::env::args().skip(1).filter_map(|x| x.parse().ok()).collect();
    let mut g = yk::giris::Giris::bagla().unwrap();
    g.fare(a[0], a[1], "", a.get(2).map_or(1, |&k| k as u32)).unwrap();
}
