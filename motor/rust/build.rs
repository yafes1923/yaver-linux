use std::process::Command;
fn main() {
    // libdbus yalnız tests/dbus_canli.rs içindir; çekirdek ona bağlanmaz
    if let Ok(c) = Command::new("pkg-config").args(["--libs-only-L", "dbus-1"]).output() {
        for l in String::from_utf8_lossy(&c.stdout).split_whitespace().filter_map(|x| x.strip_prefix("-L")) {
            println!("cargo:rustc-link-search=native={l}");
        }
    }
    println!("cargo:rerun-if-changed=build.rs");
}
