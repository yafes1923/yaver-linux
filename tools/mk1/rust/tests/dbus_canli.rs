//! D-Bus arka plan süreciyle gerçek konuşma ve libdbus geliştirme paketinin bağlanabildiğinin denetimi.
use std::ffi::{CStr, c_char, c_int};
use yk::dbus::{Yolcu, s, soru};

#[link(name = "dbus-1")]
unsafe extern "C" {
    fn dbus_get_version(a: *mut c_int, b: *mut c_int, c: *mut c_int);
    fn dbus_get_local_machine_id() -> *mut c_char;
    fn dbus_free(p: *mut c_char);
}

#[test]
fn libdbus_baglanir() {
    let (mut a, mut b, mut c) = (0, 0, 0);
    unsafe { dbus_get_version(&mut a, &mut b, &mut c) };
    assert_eq!((a, b), (1, 16), "1.{b}.{c}");
    let k = unsafe { dbus_get_local_machine_id() };
    assert_eq!(unsafe { CStr::from_ptr(k) }.to_bytes().len(), 32);
    unsafe { dbus_free(k) };
}

#[test]
fn toplu_soru() {
    let y = Yolcu::oturum(None).unwrap();
    assert!(y.ad.starts_with(':'));
    let d = "org.freedesktop.DBus";
    let mut q: Vec<_> = (0..200).map(|_| soru(d, "/org/freedesktop/DBus", d, "NameHasOwner", vec![s(d)])).collect();
    q.push(soru(d, "/org/freedesktop/DBus", d, "YokBoyle", vec![]));
    let r = y.cok(&q, 2000);
    assert!(r[..200].iter().all(|x| x.as_ref().is_some_and(|x| x[0].sayi() == 1)) && r[200].is_none());
    assert!(y.sor(soru(d, "/org/freedesktop/DBus", d, "YokBoyle", vec![]), 2000).unwrap_err().contains("UnknownMethod"));
}
