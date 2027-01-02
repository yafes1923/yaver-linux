"""Yaver Linux — Sürüm imza doğrulaması ve güncelleme sunucusundan bağımsız güven kökü.

Güvenlik ilkeleri:
- Özel imza anahtarları (private key) ASLA bu depoya veya uygulama paketine eklenmez.
- Açık anahtar(lar) (`TRUSTED_RELEASE_PUBLIC_KEYS`) uygulamanın kendi kaynak koduna gömülüdür;
  güncelleme sunucusundan (GitHub Releases veya ağ üzerinden) alınmaz.
- Ed25519 imzalama ve doğrulama sistemin resmî `/usr/bin/openssl` ikilisiyle (`pkeyutl -rawin`)
  yürütülür; ek üçüncü taraf kripto bağımlılığı gerektirmez.
- Zorunlu (`mandatory`) güncelleme bayrağı YALNIZCA bu güven köküyle doğrulanmış imzalı
  manifesto için geçerlidir.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any, Mapping


# Güncelleme sunucusundan tamamen bağımsız güven kökü (yalnızca açık anahtarlar — PEM).
# Geliştirici ilk resmî kararlı sürümü (`v1.0.0`) yayınlamadan önce kendi yerel makinesinde
# `tools/prepare_release.py --generate-keypair` ile ürettiği açık anahtarı buraya ekler;
# özel anahtar asla depoya eklenmez.
TRUSTED_RELEASE_PUBLIC_KEYS: dict[str, str] = {
    "yaver-release-2026-primary": (
        "-----BEGIN PUBLIC KEY-----\n"
        "MCowBQYDK2VwAyEAAA3ca0EwxVG+45a5nSZuaV0tWfKbvBeAs1j5Tj8ZKjc=\n"
        "-----END PUBLIC KEY-----\n"
    ),
}


def find_openssl() -> str:
    """Sistemin resmî OpenSSL ikilisini döndürür."""
    path = shutil.which("openssl") or "/usr/bin/openssl"
    if not Path(path).is_file():
        raise RuntimeError("Sistem OpenSSL ikilisi (/usr/bin/openssl) bulunamadı.")
    return path


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str, *, chunk_size: int = 262_144) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def canonical_manifest_bytes(manifest: Mapping[str, Any]) -> bytes:
    """İmza doğrulaması için belirlenimci (kanonik) UTF-8 JSON bayt dizisi üretir."""
    return json.dumps(
        manifest,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def generate_ed25519_keypair(
    private_key_path: Path | str,
    public_key_path: Path | str,
    *,
    repo_root: Path | None = None,
) -> tuple[Path, Path]:
    """Yeni Ed25519 sürüm imza anahtar çifti üretir.

    Güvenlik sınırı: Özel anahtarın Git deposunun içine yazılmasını kesinlikle reddeder.
    """
    priv = Path(private_key_path).expanduser().resolve()
    pub = Path(public_key_path).expanduser().resolve()
    if repo_root is not None:
        rr = Path(repo_root).expanduser().resolve()
        try:
            priv.relative_to(rr)
            raise ValueError(
                "Güvenlik kuralı: Özel imza anahtarı proje/Git deposu içine oluşturulamaz! "
                "Depo dışı güvenli bir dizin seçin (ör. ~/.config/yaver-release-keys/)."
            )
        except ValueError as exc:
            if "Güvenlik kuralı" in str(exc):
                raise

    priv.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    pub.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    openssl = find_openssl()

    r1 = subprocess.run(
        [openssl, "genpkey", "-algorithm", "ED25519", "-out", str(priv)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if r1.returncode != 0 or not priv.is_file():
        raise RuntimeError(f"Ed25519 özel anahtarı üretilemedi: {r1.stderr.strip()}")
    os.chmod(priv, 0o600)

    r2 = subprocess.run(
        [openssl, "pkey", "-in", str(priv), "-pubout", "-out", str(pub)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if r2.returncode != 0 or not pub.is_file():
        raise RuntimeError(f"Ed25519 açık anahtarı çıkarılamadı: {r2.stderr.strip()}")
    os.chmod(pub, 0o644)
    return priv, pub


def sign_ed25519_bytes(payload: bytes, private_key_path: Path | str) -> bytes:
    """Verilen bayt dizisini Ed25519 özel anahtarıyla imzalar (64 bayt ham imza)."""
    priv = Path(private_key_path).expanduser().resolve()
    if not priv.is_file():
        raise FileNotFoundError(f"Özel imza anahtarı bulunamadı: {priv}")
    openssl = find_openssl()
    with tempfile.TemporaryDirectory(prefix="yaver-sign-") as td:
        os.chmod(td, 0o700)
        td_p = Path(td)
        msg_p = td_p / "payload.bin"
        sig_p = td_p / "payload.sig"
        msg_p.write_bytes(payload)
        res = subprocess.run(
            [
                openssl, "pkeyutl", "-sign",
                "-inkey", str(priv),
                "-rawin",
                "-in", str(msg_p),
                "-out", str(sig_p),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode != 0 or not sig_p.is_file():
            raise RuntimeError(f"Ed25519 imzalama başarısız: {res.stderr.strip()}")
        sig = sig_p.read_bytes()
        if len(sig) != 64:
            raise RuntimeError("Ed25519 imza uzunluğu geçersiz (64 bayt bekleniyor).")
        return sig


def decode_signature_blob(raw_sig: bytes | str) -> bytes:
    """Ham 64 bayt imzayı veya Base64 kodlu imza metnini çözümler."""
    if isinstance(raw_sig, bytes):
        if len(raw_sig) == 64:
            return raw_sig
        text = raw_sig.decode("ascii", errors="strict").strip()
    else:
        text = str(raw_sig or "").strip()
    if not text:
        raise ValueError("İmza verisi boş.")
    decoded = base64.b64decode(text, validate=True)
    if len(decoded) != 64:
        raise ValueError("Geçersiz Ed25519 imza boyutu.")
    return decoded


def verify_ed25519_signature(
    payload: bytes,
    signature: bytes | str,
    public_key_pem: str,
) -> bool:
    """Verilen bayt dizisinin Ed25519 imzasını açık anahtar PEM'i ile fail-closed doğrular."""
    pem = str(public_key_pem or "").strip()
    if not pem.startswith("-----BEGIN PUBLIC KEY-----") or "-----END PUBLIC KEY-----" not in pem:
        return False
    try:
        sig_bytes = decode_signature_blob(signature)
    except Exception:
        return False
    try:
        openssl = find_openssl()
    except RuntimeError:
        return False

    with tempfile.TemporaryDirectory(prefix="yaver-verify-") as td:
        os.chmod(td, 0o700)
        td_p = Path(td)
        pub_p = td_p / "pub.pem"
        msg_p = td_p / "payload.bin"
        sig_p = td_p / "payload.sig"
        pub_p.write_text(pem + "\n", encoding="utf-8")
        msg_p.write_bytes(payload)
        sig_p.write_bytes(sig_bytes)
        res = subprocess.run(
            [
                openssl, "pkeyutl", "-verify",
                "-pubin",
                "-inkey", str(pub_p),
                "-rawin",
                "-in", str(msg_p),
                "-sigfile", str(sig_p),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return res.returncode == 0


def verify_manifest_signature(
    manifest_bytes: bytes,
    signature_blob: bytes | str,
    *,
    key_id: str = "",
    trusted_keys: Mapping[str, str] | None = None,
) -> tuple[bool, str]:
    """İmzalı sürüm manifestosunu güncelleme sunucusundan bağımsız güven köküyle doğrular.

    Hem ham dosya baytlarını hem de kanonik JSON baytlarını kontrol ederek biçimlendirme
    kaynaklı kırılganlığı önlerken kriptografik bütünlüğü katı biçimde korur.
    """
    keys = dict(TRUSTED_RELEASE_PUBLIC_KEYS if trusted_keys is None else trusted_keys)
    active_keys = {k: v for k, v in keys.items() if str(v or "").strip()}
    if not active_keys:
        return False, "Yerel güven kökünde etkin Ed25519 açık anahtarı tanımlı değil."
    if key_id:
        pem = active_keys.get(key_id, "")
        if not pem:
            return False, f"İmza anahtar kimliği güven kökünde tanınmıyor ({key_id})."
        candidates = [(key_id, pem)]
    else:
        candidates = list(active_keys.items())

    try:
        parsed = json.loads(manifest_bytes.decode("utf-8"))
        if not isinstance(parsed, dict):
            return False, "Sürüm manifestosu geçerli bir JSON nesnesi değil."
        canon = canonical_manifest_bytes(parsed)
    except Exception:
        return False, "Sürüm manifestosu çözümlenemedi."

    try:
        find_openssl()
    except RuntimeError:  # refused all the same, but nothing is wrong with the signature
        return False, "İmza denetlenemedi: bu bilgisayarda openssl kurulu değil. Kurduktan sonra yeniden deneyin."

    for cid, pem in candidates:
        if verify_ed25519_signature(canon, signature_blob, pem) or verify_ed25519_signature(
            manifest_bytes, signature_blob, pem
        ):
            return True, cid
    return False, "Sürüm manifestosunun Ed25519 imzası doğrulanamadı (bozuk veya yetkisiz imza)."
