"""Çalıştırılacak Rust ikilisinin yeri: önce pakette hazır gelen (yalnız bu kaynaktan derlendiyse), yoksa yerelde derlenen. Ortam değişkeniyle değiştirilemez."""
import hashlib, os, platform
from pathlib import Path
M = Path(__file__).resolve().parents[1]


def ozet():
    """`agent/desktop_engine.py` içindeki rust_source_digest ile aynı olmalı (test_mk1_packaged_binary_dec30 karşılaştırır)."""
    r = M / "rust"; h = hashlib.sha256()
    d = [p for p in (r / "Cargo.toml", r / "Cargo.lock", r / "build.rs") if p.is_file()] + [p for p in (r / "src").rglob("*") if p.is_file()]
    for p in sorted(d, key=lambda p: p.relative_to(r).as_posix()): h.update(p.relative_to(r).as_posix().encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def yol(ad):
    k = M / "ikili" / platform.machine()
    try:
        if all(os.access(k / x, os.X_OK) for x in ("yk-cekirdek", "yk-onay")) and (k / "KAYNAK").read_text().strip() == ozet(): return k / ad
    except (OSError, ValueError): pass
    return M / "rust/target/release" / ad
