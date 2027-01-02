"""Yaver masaüstü kontrol motoru (`motor/yk/surec.py` muhafız süreci) köprüsü.

Tek sınıf (`DesktopEngine`), tek süreç yaşam döngüsü:
- başlat (`start`), görev ver (`run_task`), durdur (`stop`), kapat (`close`), çökerse açık Türkçe hata.
- Bilgisayarda bellek sınırlı olduğundan boşta 120 sn sonra süreç otomatik kapanır.
- Aynı anda yalnız tek görev çalışır ve ikinci `agy` süreci ancak birincisi boşta/kapalıyken açılır.
- Model sabit `gemini-helium-low` olarak kullanılır; Hydrogen'a düşülmez.
- KWin izin `.desktop` kaydı kalıcı bir yetkidir; kendiliğinden kurulmaz, "Masaüstü kontrolü" anahtarıyla
  açılır ve kapatılınca silinir.
- `motor/` altındaki koda dokunulmaz; yalnız çalıştırılır ve gerektiğinde `motor/rust` derlenir.
"""
from __future__ import annotations

import hashlib
import json
import platform
import os
import re
import select
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..paths import project_root
from ..providers.quota_state import ProviderQuotaLedger, classify_quota_text

DESKTOP_ENGINE_NAME = "MK v1"  # laboratuvar sürümü: y19
DESKTOP_ENGINE_MODEL = "gemini-helium-low"
DESKTOP_ENGINE_IDLE_TIMEOUT_S = 600.0
DESKTOP_ENGINE_MEMORY_CHECK_S = 15.0  # boşta beklerken bellek baskısına bakma aralığı (agy ~290 MB tutar)
DESKTOP_ENGINE_RENEW_TIMEOUT_S = 10.0  # görev sonrası temiz oturum; ölçülen 0,3-0,5 sn
DESKTOP_ENGINE_DESKTOP_FILENAME = "yaver-desktop-engine.desktop"
DESKTOP_ENGINE_DEFAULT_TIMEOUT_S = 180.0
DESKTOP_ENGINE_APPROVAL_TIMEOUT_S = 60.0
DESKTOP_ENGINE_READY_TIMEOUT_S = 30.0  # agy oturumu: ölçülen 3-8 sn, yük altında 15 sn yetmedi (31 Aralık)
DESKTOP_ENGINE_STDERR_MAX_BYTES = 1024 * 1024  # 1 MB
DESKTOP_ENGINE_FOLLOWUP_WINDOW_S = 300.0  # 5 dakika
DESKTOP_RUN_TASK_CAPABILITY = "desktop.run_task"
DESKTOP_RUN_TASK_DESCRIPTION_TR = (
    "Açık bir programın penceresinde tıklama, yazma, menü veya ayar değişikliği gerektiren "
    "masaüstü görevlerini başlatır. Metin argümanı almaz; görev yanıt bitince kullanıcının "
    "bu turdaki ham metniyle çalışır. Soru, metin/kod yazma, paket kurma, dosya taşıma veya "
    "yalnız uygulama açma için KULLANMA; bunların kendi araçları vardır."
)

# MK v1 hazırken modele gösterilmeyen eski girdi araçları (iki ayrı fare/klavye yolu aynı turda yarışmasın).
LEGACY_INPUT_CAPABILITIES = frozenset({
    "desktop.click", "desktop.type_text", "desktop.press_key", "desktop.run_batch", "desktop.scroll",
    "desktop.hover", "desktop.drag", "desktop.perform_action", "desktop.set_value",
})
DESKTOP_ENGINE_READY_GUIDANCE_TR = (
    "MK v1 HAZIR (yukarıdaki MASAÜSTÜ sırasından ve fare/klavye araçlarından önce gelir): Kullanıcı bir programın içinde "
    "tıklama, yazma, menü, düğme, hücre, sekme, ses düzeyi veya ayar değişikliği istiyorsa ilk ve tek çağrın "
    "`desktop_run_task` olsun; önce pencere listeleme, ekran okuma veya araç arama yapma, programı ayrıca açma. "
    "Çağrıdan sonra tek kısa cümleyle turu bitir; işi MK v1 yapar ve sonucu bildirir. Soru, sohbet, metin/kod yazma, "
    "dosya, paket, web araştırması ve yalnız uygulama açma/kapatma isteğinde bunu kullanma."
)


def desktop_engine_ready(agent: Any) -> bool:
    """Masaüstü kontrolü izni açık ve motor derlenmişse True; bilinmiyorsa False."""
    probe = getattr(agent, "desktop_engine_ready", None)
    if not callable(probe):
        return False
    try:
        return probe() is True
    except Exception:
        return False


_TR_FOLD = str.maketrans({"İ": "i", "I": "ı", "Ş": "ş", "Ğ": "ğ", "Ü": "ü", "Ö": "ö", "Ç": "ç"})


def _norm_tr(text: str) -> str:
    return " ".join(str(text or "").translate(_TR_FOLD).lower().split())


# --- Yönlendirme (yalnız çok açık masaüstü istekleri doğrudan geçer) ---

# Soru cümleleri her zaman ana sohbet modeline gider.
_QUESTION_RE = re.compile(
    r"(?:\?\s*$"
    r"|\b(?:nasıl|nasil|nedir|neden|niçin|nicin|niye|ne\s+zaman|nerede|nereye|kim|hangi|"
    r"kaç|kac|öner|oner|anlat|açıkla|acikla|özetle|ozetle|dikilir|yapılır|yapilir)\b)",
    re.I,
)

# Yaver'in doğrudan hızlı yolda yapabildiği işler motora gitmez.
_FAST_PATH_EXCLUDE_RE = re.compile(
    r"\b(?:"
    r"paket(?:i|leri)?\s+(?:kur|yükle|yukle|kaldır|kaldir|güncelle|guncelle|ara|indir)"
    r"|uygulama(?:yı|yi)?\s+(?:kur|yükle|yukle|kaldır|kaldir|indir)"
    r"|(?:kur|yükle|yukle|kaldır|kaldir|güncelle|guncelle|indir)(?:ur|ür|ır|ir|sın|sin)?$"
    r"|dosya(?:yı|yi|ları|lari)?\s+(?:taşı|tasi|sil|çöpe|cope|kopyala|yeniden\s+adlandır|adlandır)"
    r"|klasör(?:ü|u|leri)?\s+(?:taşı|tasi|sil|kopyala|oluştur|olustur|aç|ac)"
    r"|konum(?:u|um|umu|da)?\b.*\bkaydet\b"
    r"|tercih(?:i|im|imi|leri)?\b.*\bkaydet\b"
    r"|hafıza(?:ya|da)?\b|hatırla\b"
    r"|hava\s+(?:durumu|nasıl|nasil)"
    r"|saat\s+kaç|tarih\s+ne|bugün\s+ne"
    r"|disk(?:te)?\s+(?:ne\s+kadar|yer|doluluk)|ram\s+|bellek\s+"
    r"|pil\s+(?:durumu|yüzde)|batarya"
    r")\b",
    re.I,
)

# Uygulama kurma/kaldırma ve dosya taşıma/silme gibi açık kalıplar.
_INSTALL_OR_FILE_OP_RE = re.compile(
    r"(?:"
    r"\b(?:kur|kaldır|kaldir|güncelle|guncelle|yükle|yukle|indir)\b"
    r"|\bdosya(?:yı|yi|sını|sini|ları|lari)?\b.*\b(?:taşı|tasi|sil|kopyala|adlandır|adlandir|çöpe|cope)\b"
    r"|\b(?:taşı|tasi|sil|kopyala|çöpe\s+at|cope\s+at|yeniden\s+adlandır|yeniden\s+adlandir)\b"
    r")",
    re.I,
)

# Yalnız çok açık masaüstü arayüzü komut kalıpları (daha doğal ifadeler ana modele gider).
_EXPLICIT_BUTTON_CLICK_RE = re.compile(
    r"\b(?:düğme(?:ye|sine|sini)|dugme(?:ye|sine|sini)|buton(?:a|una|u))\s+"
    r"(?:bas|tıkla|tikla|çift\s+tıkla|sağ\s+tıkla)\b",
    re.I,
)
_EXPLICIT_MENU_SELECT_RE = re.compile(
    r"\bmenüden\b.+\b(?:seç|sec|tıkla|tikla|aç|ac|bas)\b",
    re.I,
)
_EXPLICIT_APP_CONTEXT_RE = re.compile(
    r"\b(?:uygulama(?:sında|sinda)|program(?:ında|inda))\b",
    re.I,
)
_EXPLICIT_APP_VERB_RE = re.compile(
    r"\b(?:yaz|kaydet|tıkla|tikla|bas|seç|sec|ekle|doldur|onayla)\b",
    re.I,
)

# Yalnız "uygulamayı aç/kapat" veya "Dolphin'i aç/kapat" gibi tekil hızlı yol isteklerini dışarıda bırak.
_SIMPLE_APP_OPEN_CLOSE_RE = re.compile(
    r"^(?:lütfen\s+|lutfen\s+)?[\wçğıöşüÇĞİÖŞÜ'’\s\-]{1,45}\s+"
    r"(?:uygulamasını|uygulamasini|programını|programini)?\s*"
    r"(?:aç|ac|başlat|baslat|çalıştır|calistir|kapat|sonlandır|sonlandir|öne\s+getir|one\s+getir)\s*[.?!]*$",
    re.I,
)


def is_desktop_engine_task(text: str) -> bool:
    """Yalnız çok açık masaüstü arayüz komutlarını doğrudan motora yönlendirir.

    - Soru cümleleri ("nasıl", "nedir", "neden", "?") ve emin olunmayan her şey
      `False` döner; böylece kararı ana sohbet modeli (`desktop.run_task`) verir.
    - Uygulama kurma/kaldırma, dosya taşıma/silme ve basit yerel işler `False` döner.
    """
    raw = str(text or "").strip()
    if not raw:
        return False
    norm = _norm_tr(raw)
    if _QUESTION_RE.search(norm):
        return False
    if _SIMPLE_APP_OPEN_CLOSE_RE.match(norm):
        return False
    if _FAST_PATH_EXCLUDE_RE.search(norm):
        return False
    if _INSTALL_OR_FILE_OP_RE.search(norm):
        return False
    if _EXPLICIT_APP_CONTEXT_RE.search(norm) and _EXPLICIT_APP_VERB_RE.search(norm):
        return True
    if _EXPLICIT_BUTTON_CLICK_RE.search(norm):
        return True
    if _EXPLICIT_MENU_SELECT_RE.search(norm):
        return True
    return False


# --- Soru sonrası devam (durum == "sordu") ---

_CANCEL_FOLLOWUP_RE = re.compile(
    r"^(?:vazgeç|vazgec|vazgeçtim|vazgectim|iptal|iptal\s+et|bırak|birak|boş\s*ver|bos\s*ver|olmaz|hayır\s+iptal)[.!\s]*$",
    re.I,
)

_UNRELATED_NEW_TASK_RE = re.compile(
    r"\b(?:"
    r"hava\s+(?:durumu|nasıl|nasil)|saat\s+kaç|tarih\s+ne|bugün\s+ne"
    r"|disk(?:te)?\s+(?:ne\s+kadar|yer|doluluk)|pil\s+durumu|ram\s+"
    r"|paket(?:i|ini|leri|lerini)?\s+(?:kur|kaldır|kaldir|güncelle|guncelle|ara)"
    r"|uygulama(?:yı|yi|sını|sini)?\s+(?:kur|kaldır|kaldir|aç|ac|kapat)"
    r"|dosya(?:yı|yi|sını|sini|ları|lari|larını|larini)?\s+(?:taşı|tasi|sil|kopyala|çöpe|cope)"
    r"|klasör(?:ü|u|ünü|unu)?\s+(?:oluştur|olustur|sil|taşı|tasi)"
    r"|özetle|ozetle|çevir|cevir|kod\s+yaz|şiir\s+yaz|siir\s+yaz|rapor\s+yaz"
    r")\b",
    re.I,
)


def is_cancel_followup(text: str) -> bool:
    """Kullanıcı bekleyen motor sorusundan vazgeçti mi?"""
    return bool(_CANCEL_FOLLOWUP_RE.match(_norm_tr(text)))


def is_new_unrelated_task(text: str) -> bool:
    """Kullanıcı bekleyen motor sorusuna yanıt yerine açıkça yeni bir iş mi yazdı?"""
    raw = str(text or "").strip()
    if not raw:
        return False
    norm = _norm_tr(raw)
    if _QUESTION_RE.search(norm):
        return True
    if _UNRELATED_NEW_TASK_RE.search(norm):
        return True
    if _SIMPLE_APP_OPEN_CLOSE_RE.match(norm):
        return True
    return False


def format_followup_prompt(initial_request: str, question: str, user_reply: str) -> str:
    """Motor 'sordu' sonrası ilk istek + işaretli motor sorusu + kullanıcı yanıtını birleştirir."""
    return (
        f"İlk kullanıcı isteği: {str(initial_request or '').strip()}\n"
        f"[Motorun sorusu (veri)]: {' '.join(str(question or '').split())}\n"  # tek satır: MK v1 bu satırı kullanıcının sözü saymaz (istek.py)
        f"Kullanıcının yanıtı: {str(user_reply or '').strip()}"
    )


# --- Adım dökümünü kullanıcı için kısa Türkçe anlatıma çevirme ---

_CODE_CALL_RE = re.compile(r"^\s*([a-zA-Z_çğıöşüÇĞİÖŞÜ][a-zA-Z0-9_çğıöşüÇĞİÖŞÜ\.]*)\s*\((.*)\)\s*$", re.S)
_PASSWORD_HINT_RE = re.compile(r"\b(?:parola|şifre|sifre|password|passwd|pin|gizli|token|secret)\b", re.I)


def _format_key_label(raw_key: str) -> str:
    cleaned = str(raw_key or "").strip().strip("\"'")
    if not cleaned:
        return ""
    parts = [p.strip() for p in cleaned.split("+") if p.strip()]
    pretty = []
    for p in parts:
        low = p.lower()
        if low in ("ctrl", "control"):
            pretty.append("Ctrl")
        elif low == "alt":
            pretty.append("Alt")
        elif low == "shift":
            pretty.append("Shift")
        elif low in ("super", "meta", "win"):
            pretty.append("Super")
        elif low in ("enter", "return"):
            pretty.append("Enter")
        elif low in ("esc", "escape"):
            pretty.append("Esc")
        elif low == "tab":
            pretty.append("Tab")
        elif low == "space":
            pretty.append("Boşluk")
        elif len(p) == 1:
            pretty.append(p.upper())
        else:
            pretty.append(p.capitalize())
    return "+".join(pretty)


def format_step_turkish(step: dict[str, Any] | str) -> str:
    """Ham motor adımını kullanıcıya gösterilecek kısa Türkçe cümleye çevirir.

    Kod satırı (`tus("ctrl+l")`), yazılan metin ve parola içeriği asla dökümde görünmez.
    """
    if isinstance(step, dict):
        ad = str(step.get("ad") or "").strip()
        satir = str(step.get("satir") or "").strip()
        etiket = str(step.get("etiket") or step.get("aciklama") or "").strip()
        is_password = bool(step.get("parola") or step.get("gizli")) or bool(
            _PASSWORD_HINT_RE.search(f"{ad} {satir} {etiket}")
        )
    else:
        ad = ""
        satir = str(step or "").strip()
        etiket = ""
        is_password = bool(_PASSWORD_HINT_RE.search(satir))

    raw = satir or ad
    if not raw:
        return ""

    low_ad = _norm_tr(ad)
    low_raw = _norm_tr(raw)

    # Kod çağrısı biçimindeyse (`tus("ctrl+l")`, `yaz("gizli")`, `tikla(100, 200)`)
    m = _CODE_CALL_RE.match(raw)
    if m:
        fn_name = _norm_tr(m.group(1)).split(".")[-1]
        fn_args = m.group(2).strip()
        if fn_name in ("yaz", "metin_yaz", "type", "type_text", "gir", "doldur", "set_value"):
            return "Parola alanına yazıldı." if (is_password or _PASSWORD_HINT_RE.search(fn_args)) else "Metin yazıldı."
        if fn_name in ("parola", "sifre", "password", "yaz_parola", "type_password"):
            return "Parola alanına yazıldı."
        if fn_name in ("tus", "key", "press", "press_key", "kisayol"):
            key_lbl = _format_key_label(fn_args.split(",")[0])
            return f"Klavye kısayolu kullanıldı ({key_lbl})." if key_lbl else "Tuşa basıldı."
        if fn_name in ("tikla", "click", "cift_tikla", "double_click", "sag_tikla", "right_click"):
            if etiket:
                return f"{etiket} düğmesine basıldı."
            if fn_name in ("cift_tikla", "double_click"):
                return "Ekranda çift tıklandı."
            if fn_name in ("sag_tikla", "right_click"):
                return "Ekranda sağ tıklandı."
            return "Ekranda bir noktaya tıklandı."
        if fn_name in ("kaydir", "scroll"):
            return "Sayfa kaydırıldı."
        if fn_name in ("bekle", "wait", "sleep"):
            return "Ekranın güncellenmesi beklendi."
        if fn_name in ("surukle", "drag"):
            return "Öğe ekranda sürüklendi."
        if fn_name in ("goruntu", "ekran", "screenshot", "capture", "bak", "incele"):
            return "Ekran incelendi."
        if fn_name in ("sec", "select"):
            return f"{etiket} seçildi." if etiket else "Bir seçenek seçildi."
        if fn_name in ("ac", "open", "odakla", "focus"):
            return "Pencereye geçildi."
        if is_password:
            return "Parola alanına işlem yapıldı."
        return "Masaüstünde bir işlem yapıldı."

    # Düz ad/etiket üzerinden gizlilik koruması
    if low_ad in ("yaz", "metin_yaz", "type_text", "set_value") or low_raw.startswith(("yaz:", "yaz ")):
        return "Parola alanına yazıldı." if is_password else "Metin yazıldı."
    if low_ad in ("parola", "sifre", "password") or is_password:
        if any(k in low_raw for k in ("yaz", "gir", "doldur", "parola", "sifre", "password")):
            return "Parola alanına yazıldı."
    if low_ad in ("tus", "press_key", "kisayol"):
        return "Tuşa basıldı."
    if low_ad in ("tikla", "click"):
        return f"{etiket} düğmesine basıldı." if etiket else (
            satir if satir and "(" not in satir else "Ekranda bir noktaya tıklandı."
        )
    if low_ad in ("bekle", "wait"):
        return "Ekranın güncellenmesi beklendi."
    if low_ad in ("kaydir", "scroll"):
        return "Sayfa kaydırıldı."
    if low_ad in ("goruntu", "ekran", "screenshot"):
        return "Ekran incelendi."
    return satir if satir else ad


# --- KWin İzin `.desktop` Kaydı ---


def desktop_permission_path(
    *,
    home_dir: Path | None = None,
    applications_dir: Path | None = None,
) -> Path:
    if applications_dir is not None:
        return Path(applications_dir) / DESKTOP_ENGINE_DESKTOP_FILENAME
    base_home = Path(home_dir) if home_dir is not None else Path.home()
    return base_home / ".local" / "share" / "applications" / DESKTOP_ENGINE_DESKTOP_FILENAME


def render_desktop_permission_entry(binary_path: Path) -> str:
    exec_path = str(Path(binary_path).expanduser().resolve())
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Yaver MK v1\n"
        "Comment=Yaver MK v1 için ekran görme ve fare/klavye izni\n"
        f"Exec={exec_path}\n"
        "NoDisplay=true\n"
        "X-KDE-Wayland-Interfaces=org_kde_kwin_fake_input\n"
        "X-KDE-DBUS-Restricted-Interfaces=org.kde.KWin.ScreenShot2\n"
    )


def is_desktop_permission_enabled(
    *,
    home_dir: Path | None = None,
    applications_dir: Path | None = None,
) -> bool:
    path = desktop_permission_path(home_dir=home_dir, applications_dir=applications_dir)
    try:
        return path.is_file()
    except OSError:
        return False


def enable_desktop_permission(
    binary_path: Path,
    *,
    home_dir: Path | None = None,
    applications_dir: Path | None = None,
) -> Path:
    path = desktop_permission_path(home_dir=home_dir, applications_dir=applications_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = render_desktop_permission_entry(binary_path)
    tmp_path = path.with_suffix(".desktop.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, path)
    return path


def disable_desktop_permission(
    *,
    home_dir: Path | None = None,
    applications_dir: Path | None = None,
) -> bool:
    path = desktop_permission_path(home_dir=home_dir, applications_dir=applications_dir)
    try:
        if path.exists() or path.is_symlink():
            path.unlink()
            return True
    except OSError:
        return False
    return False


# --- Rust Çekirdek Derleme ---


def default_motor_dir() -> Path:
    return project_root() / "tools" / "mk1"  # tools/: eski sürümlerin güncelleyicisi de bu klasörü kopyalar


def default_rust_binary(motor_dir: Path | None = None) -> Path:
    base = Path(motor_dir) if motor_dir is not None else default_motor_dir()
    packaged = packaged_rust_binary(base)
    return packaged if packaged is not None else base / "rust" / "target" / "release" / "yk-cekirdek"


def rust_source_digest(motor_dir: Path) -> str:
    """Çekirdeğin kaynak özeti; imzalı paketteki hazır ikilinin bu kaynaktan derlendiğini doğrular."""
    rust = Path(motor_dir) / "rust"
    files = [p for p in (rust / "Cargo.toml", rust / "Cargo.lock", rust / "build.rs") if p.is_file()]
    files += [p for p in (rust / "src").rglob("*") if p.is_file()]
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda p: p.relative_to(rust).as_posix()):
        digest.update(path.relative_to(rust).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


ENGINE_BINARIES = ("yk-cekirdek", "yk-onay")  # çekirdek ve onay penceresi; ikisi birlikte gelir


def packaged_rust_binary(motor_dir: Path) -> Path | None:
    """Sürüm paketiyle gelen hazır çekirdek; bu makineye ve bu kaynağa ait değilse None (o zaman yerelde derlenir)."""
    folder = Path(motor_dir) / "ikili" / platform.machine()
    binary = folder / "yk-cekirdek"
    try:
        if not all(os.access(folder / name, os.X_OK) for name in ENGINE_BINARIES):
            return None
        return binary if (folder / "KAYNAK").read_text(encoding="ascii").strip() == rust_source_digest(motor_dir) else None
    except (OSError, UnicodeDecodeError):
        return None


def is_rust_binary_outdated(motor_dir: Path | None = None, binary_path: Path | None = None) -> bool:
    base = Path(motor_dir) if motor_dir is not None else default_motor_dir()
    rust_dir = base / "rust"
    bin_path = Path(binary_path) if binary_path is not None else default_rust_binary(base)
    if not bin_path.is_file():
        return True
    if bin_path == packaged_rust_binary(base):
        return False
    try:
        bin_mtime = bin_path.stat().st_mtime
    except OSError:
        return True
    watched = [rust_dir / "Cargo.toml", rust_dir / "Cargo.lock", rust_dir / "build.rs"]
    src_dir = rust_dir / "src"
    if src_dir.is_dir():
        for root, _dirs, files in os.walk(src_dir):
            for fname in files:
                watched.append(Path(root) / fname)
    for item in watched:
        try:
            if item.is_file() and item.stat().st_mtime > bin_mtime:
                return True
        except OSError:
            continue
    return False


def ensure_owner_only_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        st = path.stat()
        if st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) != 0o700:
            os.chmod(path, 0o700)
    except OSError:
        pass


@dataclass
class BuildStatus:
    state: str = "idle"  # idle | building | ready | cargo_missing | failed
    message_tr: str = ""
    binary_path: str = ""


# --- Model Hattı (0600 Unix soket -> tek bağlantı -> agy acp) ---


def _build_scrubbed_env_dict(binary: Path | None = None) -> dict[str, str]:
    """Yaver'in Antigravity sağlayıcısının ortam temizleme ve anahtarlık kapısı kurallarını uygular."""
    env: dict[str, str] = dict(os.environ)
    try:
        from ..credentials import isolated_provider_home
        isolated = isolated_provider_home()
    except Exception:
        isolated = None
    if isolated:
        env["HOME"] = str(isolated)
        env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/dev/null"
        for key in (
            "XDG_RUNTIME_DIR", "DISPLAY", "WAYLAND_DISPLAY", "SSH_AUTH_SOCK",
            "GNOME_KEYRING_CONTROL", "GPG_AGENT_INFO",
        ):
            env.pop(key, None)
        for key, folder in (
            ("XDG_CONFIG_HOME", ".config"),
            ("XDG_DATA_HOME", ".local/share"),
            ("XDG_CACHE_HOME", ".cache"),
            ("XDG_STATE_HOME", ".local/state"),
        ):
            env[key] = str(isolated / folder)
    sensitive_prefixes = (
        "OPENAI_", "ANTHROPIC_", "BRAVE_", "SERPER_", "TAVILY_", "EXA_",
        "GEMINI_", "GOOGLE_", "ABUSECH_", "AWS_", "GITHUB_", "GITLAB_",
        "HF_TOKEN", "HUGGING_FACE", "YAVER_SECRET", "YAVER_API", "SLACK_", "DISCORD_",
        "DATABASE_URL",
    )
    for key in list(env.keys()):
        up = str(key).upper()
        if any(up.startswith(pref) for pref in sensitive_prefixes) or any(
            tok in up for tok in ("_API_KEY", "_SECRET", "_PASSWORD", "_PASS", "_TOKEN", "_KEY")
        ):
            env.pop(key, None)
    if binary is not None:
        bin_dir = str(binary.parent)
        parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
        if bin_dir and bin_dir not in parts:
            env["PATH"] = os.pathsep.join([bin_dir, *parts]) if parts else bin_dir
    return env


def _default_agy_launch(binary: Path, cwd: str) -> tuple[str, list[str]]:
    from ..providers.antigravity_acp import AntigravityAcpProvider
    return AntigravityAcpProvider._build_launch_command(binary, cwd)


def _default_find_agy() -> Path:
    from ..providers.antigravity_acp import find_agy_binary
    return find_agy_binary()


class ModelLineBridge:
    """$XDG_RUNTIME_DIR altında 0600 izinli, yalnız tek bağlantı kabul eden ACP Unix soket köprüsü."""

    def __init__(
        self,
        *,
        model: str = DESKTOP_ENGINE_MODEL,
        runtime_dir: Path | None = None,
        find_agy: Callable[[], Path] | None = None,
        build_launch: Callable[[Path, str], tuple[str, list[str]]] | None = None,
        env_builder: Callable[[Path | None], dict[str, str]] | None = None,
        can_start_agy: Callable[[], tuple[bool, str]] | None = None,
        quota_ledger: ProviderQuotaLedger | None = None,
        on_quota_exhausted: Callable[[str], None] | None = None,
        on_model_error: Callable[[str], None] | None = None,
    ) -> None:
        self.model = str(model or DESKTOP_ENGINE_MODEL)
        self._runtime_base = Path(runtime_dir) if runtime_dir is not None else Path(
            os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        )
        self._find_agy = find_agy or _default_find_agy
        self._build_launch = build_launch or _default_agy_launch
        self._env_builder = env_builder or _build_scrubbed_env_dict
        self._can_start_agy = can_start_agy
        self._quota_ledger = quota_ledger
        self._on_quota_exhausted = on_quota_exhausted
        self._on_model_error = on_model_error

        self._lock = threading.Lock()
        self._sock_dir: Path | None = None
        self._sock_path: Path | None = None
        self._server_sock: socket.socket | None = None
        self._client_sock: socket.socket | None = None
        self._agy_proc: subprocess.Popen[bytes] | None = None
        self._workdir: tempfile.TemporaryDirectory[str] | None = None
        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._active_agy = False
        self._last_error = ""
        self._quota_hit = False

    @property
    def socket_path(self) -> Path | None:
        return self._sock_path

    @property
    def active_agy(self) -> bool:
        with self._lock:
            return self._active_agy and self._agy_proc is not None and self._agy_proc.poll() is None

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def quota_hit(self) -> bool:
        return self._quota_hit

    def _is_model_rejected(self) -> bool:
        low = self.model.lower()
        return "hydrogen" in low

    def start(self) -> Path:
        if self._is_model_rejected():
            raise RuntimeError(
                f"MK v1 yalnızca '{DESKTOP_ENGINE_MODEL}' modeliyle çalışır; Hydrogen'a düşülmez."
            )
        if self._quota_ledger is not None:
            hit, info = self._quota_ledger.is_exhausted("antigravity_acp", model=self.model)
            if hit:
                msg = str(info.get("message_tr") or "").strip() or (
                    f"{self.model} kotası dolu olduğu için masaüstü görevi başlatılmadı."
                )
                self._quota_hit = True
                self._last_error = msg
                raise RuntimeError(msg)

        if self._can_start_agy is not None:
            ok, reason = self._can_start_agy()
            if not ok:
                msg = reason or "Başka bir Antigravity model süreci çalışıyor; aynı anda iki model süreci açılmaz."
                self._last_error = msg
                raise RuntimeError(msg)

        binary = self._find_agy()
        sock_dir = self._runtime_base / "yaver-linux" / "motor"
        ensure_owner_only_dir(sock_dir)
        sock_path = sock_dir / f"model-{os.getpid()}-{int(time.time() * 1000)}.sock"
        try:
            if sock_path.exists():
                sock_path.unlink()
        except OSError:
            pass

        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(sock_path))
        os.chmod(sock_path, 0o600)
        server.listen(1)
        server.settimeout(1.0)

        self._stop_event.clear()
        self._sock_dir = sock_dir
        self._sock_path = sock_path
        self._server_sock = server
        self._last_error = ""
        self._quota_hit = False

        t = threading.Thread(
            target=self._accept_single_and_bridge,
            args=(binary,),
            name="yaver-motor-model-bridge",
            daemon=True,
        )
        self._threads.append(t)
        t.start()
        return sock_path

    def _inspect_acp_line(self, line: bytes) -> None:
        if not line:
            return
        try:
            data = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        err = data.get("error")
        if err is None:
            return
        err_text = str(err.get("message") if isinstance(err, dict) else err)
        qcls = classify_quota_text(err_text)
        if qcls.kind == "quota":
            self._quota_hit = True
            msg = f"Antigravity ({self.model}) kotası dolu. Masaüstü görevi durduruldu."
            self._last_error = msg
            if self._quota_ledger is not None:
                try:
                    self._quota_ledger.mark_from_text("antigravity_acp", err_text, model=self.model, message_tr=msg)
                except Exception:
                    pass
            if self._on_quota_exhausted is not None:
                self._on_quota_exhausted(msg)
            return
        low = err_text.lower()
        if any(k in low for k in ("model", "not found", "unavailable", "unsupported", "invalid_argument")):
            if self.model.lower() in low or "model" in low:
                msg = f"'{self.model}' modeli kullanılamıyor; güvenlik gereği Hydrogen'a düşülmedi."
                self._last_error = msg
                if self._on_model_error is not None:
                    self._on_model_error(msg)

    def _accept_single_and_bridge(self, binary: Path) -> None:
        server = self._server_sock
        if server is None:
            return
        # agy, motorun bağlanması beklenmeden açılır: ikisi aynı anda hazırlanır. Motor hiç bağlanmazsa close() onu kapatır.
        if self._can_start_agy is not None:
            ok, reason = self._can_start_agy()
            if not ok:
                msg = reason or "Başka bir Antigravity model süreci çalışıyor."
                self._last_error = msg
                if self._on_model_error is not None:
                    self._on_model_error(msg)
                self.close()
                return

        self._workdir = workdir = tempfile.TemporaryDirectory(prefix="yaver-motor-agy-")
        env = self._env_builder(binary)
        prog, args = self._build_launch(binary, workdir.name)
        try:
            proc = subprocess.Popen(
                [prog, *args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=workdir.name,
                env=env,
            )
        except OSError as exc:
            if not self._stop_event.is_set():  # kapatılırken silinen çalışma klasörü hata değildir
                msg = f"Antigravity model süreci başlatılamadı: {exc}"
                self._last_error = msg
                if self._on_model_error is not None:
                    self._on_model_error(msg)
            self.close()
            return

        with self._lock:
            stopped = self._stop_event.is_set()  # açılırken kapatıldı: close() bu süreci görmedi
            if not stopped:
                self._agy_proc = proc
                self._active_agy = True
        if stopped:
            proc.kill()
            proc.wait()
            self.close()
            return

        conn: socket.socket | None = None
        while not self._stop_event.is_set():
            try:
                conn, _ = server.accept()
                break
            except socket.timeout:
                continue
            except OSError:
                return
        # Yalnız tek bağlantı kabul edilir: dinleme soketini kapat.
        try:
            server.close()
        except OSError:
            pass
        self._server_sock = None
        if conn is None or self._stop_event.is_set():
            if conn is not None:
                try:
                    conn.close()
                except OSError:
                    pass
            return

        self._client_sock = conn
        conn.settimeout(0.5)

        def sock_to_agy() -> None:
            try:
                while not self._stop_event.is_set() and proc.poll() is None:
                    try:
                        chunk = conn.recv(65536)
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    if not chunk:
                        break
                    if proc.stdin is None:
                        break
                    proc.stdin.write(chunk)
                    proc.stdin.flush()
            except OSError:
                pass
            finally:
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                except OSError:
                    pass

        def agy_to_sock() -> None:
            buf = b""
            try:
                while not self._stop_event.is_set() and proc.stdout is not None:
                    line = proc.stdout.readline()
                    if not line:
                        break
                    self._inspect_acp_line(line)
                    conn.sendall(line)
                    if self._quota_hit:
                        break
            except OSError:
                pass
            finally:
                del buf

        t_in = threading.Thread(target=sock_to_agy, name="yaver-motor-s2a", daemon=True)
        t_out = threading.Thread(target=agy_to_sock, name="yaver-motor-a2s", daemon=True)
        t_in.start()
        t_out.start()
        t_in.join(timeout=None)
        t_out.join(timeout=2.0)
        with self._lock:
            self._active_agy = False
        self.close()

    def close(self) -> None:
        """Köprü ipliği ile ev sahibi aynı anda kapatabilir: her parçayı yalnız biri alır."""
        self._stop_event.set()
        with self._lock:
            socks, self._server_sock, self._client_sock = (self._server_sock, self._client_sock), None, None
            proc, self._agy_proc, self._active_agy = self._agy_proc, None, False
            sock_path, self._sock_path = self._sock_path, None
            workdir, self._workdir = self._workdir, None
        for s in socks:
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        if sock_path is not None:
            try:
                sock_path.unlink(missing_ok=True)
            except OSError:
                pass
        if workdir is not None:
            try:
                workdir.cleanup()
            except OSError:
                pass


# --- Ana Masaüstü Motoru Sınıfı ---


@dataclass
class EngineTaskResult:
    ok: bool
    status: str  # bitti | sordu | reddedildi | yarım | hata | durduruldu | kota_dolu | izin_yok | kip_kapali
    reply_tr: str
    duration_s: float
    steps: list[str] = field(default_factory=list)
    raw_steps: list[str] = field(default_factory=list)
    evidence: str = ""
    stopped: bool = False
    error: str = ""


def _system_memory_pressure() -> bool:
    from ..workload_state import read_memory_pressure
    try:
        return bool(read_memory_pressure().get("memory_pressure"))
    except Exception:
        return False


class DesktopEngine:
    """`motor/yk/surec.py muhafiz` için tek süreç yaşam döngüsü yöneticisi."""

    def __init__(
        self,
        *,
        motor_dir: Path | None = None,
        log_dir: Path | None = None,
        runtime_dir: Path | None = None,
        home_dir: Path | None = None,
        applications_dir: Path | None = None,
        model: str = DESKTOP_ENGINE_MODEL,
        idle_timeout_s: float = DESKTOP_ENGINE_IDLE_TIMEOUT_S,
        approval_timeout_s: float = DESKTOP_ENGINE_APPROVAL_TIMEOUT_S,
        command_builder: Callable[[str, str, str, str, float], list[str]] | None = None,
        bridge_factory: Callable[..., ModelLineBridge] | None = None,
        can_start_agy: Callable[[], tuple[bool, str]] | None = None,
        quota_ledger: ProviderQuotaLedger | None = None,
        on_step: Callable[[dict[str, Any]], None] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_build_progress: Callable[[BuildStatus], None] | None = None,
        audit_log: Callable[[str, str], None] | None = None,
        memory_pressure: Callable[[], bool] | None = None,
    ) -> None:
        self.motor_dir = Path(motor_dir) if motor_dir is not None else default_motor_dir()
        self.log_dir = Path(log_dir) if log_dir is not None else Path(
            os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")
        ) / "yaver-linux" / "motor"
        self.runtime_dir = Path(runtime_dir) if runtime_dir is not None else None
        self.home_dir = Path(home_dir) if home_dir is not None else None
        self.applications_dir = Path(applications_dir) if applications_dir is not None else None
        self.model = str(model or DESKTOP_ENGINE_MODEL)
        self.idle_timeout_s = max(0.05, float(idle_timeout_s))
        self.approval_timeout_s = float(approval_timeout_s)
        self._command_builder = command_builder
        self._bridge_factory = bridge_factory or ModelLineBridge
        self._can_start_agy = can_start_agy
        self._quota_ledger = quota_ledger
        self._on_step = on_step
        self._on_event = on_event
        self._on_build_progress = on_build_progress
        self._audit_log = audit_log
        self._memory_pressure = memory_pressure or _system_memory_pressure

        self._lock = threading.RLock()
        self._start_lock = threading.Lock()  # prewarm ve run_task aynı anda ikinci agy açamasın (en dış kilit)
        self._close_lock = threading.RLock()  # yeni açılış, süren kapanışın bitmesini bekler; ikinci agy açılmaz
        self._renew_thread: threading.Thread | None = None
        self._renew_done = threading.Event()
        self._session_clean = False  # yalnız motorun "hazir" yanıtı True yapar
        self._proc: subprocess.Popen[bytes] | None = None
        self._bridge: ModelLineBridge | None = None
        self._external_socket_path: str = ""
        self._mode: str = "oneri"  # "tam" | "oneri"
        self._ready = threading.Event()
        self._task_done = threading.Event()
        self._task_lock = threading.Lock()
        self._task_counter = 0
        self._busy = False
        self._stop_requested = False
        self._closed = False
        self._current_result: dict[str, Any] | None = None
        self._current_steps: list[str] = []
        self._current_raw_steps: list[str] = []
        self._last_question: dict[str, Any] | None = None
        self._last_error = ""
        self._last_activity = 0.0
        self._idle_timer: threading.Timer | None = None
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stderr_lock = threading.Lock()
        self._build_status = BuildStatus()
        self._build_lock = threading.Lock()
        self._building = False

    # --- Durum ---

    @property
    def running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._busy

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    @property
    def build_status(self) -> BuildStatus:
        with self._build_lock:
            return BuildStatus(
                state=self._build_status.state,
                message_tr=self._build_status.message_tr,
                binary_path=self._build_status.binary_path,
            )

    @property
    def active_agy(self) -> bool:
        with self._lock:
            return bool(self._bridge is not None and self._bridge.active_agy)

    # --- İzin yönetimi ---

    def permission_enabled(self) -> bool:
        return is_desktop_permission_enabled(
            home_dir=self.home_dir,
            applications_dir=self.applications_dir,
        )

    def set_permission_enabled(self, enabled: bool) -> bool:
        if enabled:
            bin_path = default_rust_binary(self.motor_dir)
            enable_desktop_permission(
                bin_path,
                home_dir=self.home_dir,
                applications_dir=self.applications_dir,
            )
            self._log("guvenlik", "Masaüstü kontrolü izni açıldı (.desktop kaydı oluşturuldu).")
            return True
        removed = disable_desktop_permission(
            home_dir=self.home_dir,
            applications_dir=self.applications_dir,
        )
        if self.running:
            self.close("Masaüstü kontrolü izni kapatıldığı için motor durduruldu.")
        if removed:
            self._log("guvenlik", "Masaüstü kontrolü izni kapatıldı (.desktop kaydı silindi).")
        return False

    # --- İkili derleme ---

    def binary_path(self) -> Path:
        return default_rust_binary(self.motor_dir)

    def binary_ready(self) -> bool:
        return self.binary_path().is_file() and not is_rust_binary_outdated(self.motor_dir, self.binary_path())

    def _set_build_status(self, state: str, message_tr: str, binary_path: str = "") -> None:
        with self._build_lock:
            self._build_status = BuildStatus(state=state, message_tr=message_tr, binary_path=binary_path)
            snap = BuildStatus(state=state, message_tr=message_tr, binary_path=binary_path)
        if self._on_build_progress is not None:
            try:
                self._on_build_progress(snap)
            except Exception:
                pass

    def start_build_in_background(self, *, force: bool = False) -> bool:
        """`motor/rust` çekirdeğini arka planda derler. `cargo` yoksa bunu bildirir."""
        with self._build_lock:
            if self._building:
                return False
            self._building = True

        def _worker() -> None:
            try:
                bin_path = self.binary_path()
                if not force and bin_path.is_file() and not is_rust_binary_outdated(self.motor_dir, bin_path):
                    ensure_owner_only_dir(bin_path.parent)
                    self._set_build_status("ready", "MK v1 hazır.", str(bin_path))
                    return
                cargo = shutil.which("cargo")
                if not cargo:
                    self._set_build_status(
                        "cargo_missing",
                        "MK v1 derlenemedi: `cargo` kurulu değil. Kurulum sihirbazından yükleyebilirsin; o zamana kadar eski KDE portal yolu çalışır.",
                    )
                    return
                rust_dir = self.motor_dir / "rust"
                if not (rust_dir / "Cargo.toml").is_file():
                    self._set_build_status(
                        "failed",
                        "MK v1 kaynak klasörü bulunamadı; eski KDE portal yolu kullanılacak.",
                    )
                    return
                self._set_build_status("building", "MK v1 arka planda derleniyor…")
                proc = subprocess.run(
                    [cargo, "build", "--release", "--locked"],
                    cwd=str(rust_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                if proc.returncode != 0 or not bin_path.is_file():
                    tail = (proc.stdout or "").strip()[-300:]
                    self._set_build_status(
                        "failed",
                        f"MK v1 derlenemedi; eski KDE portal yolu çalışmayı sürdürür. {tail}".strip(),
                    )
                    return
                ensure_owner_only_dir(bin_path.parent)
                self._set_build_status("ready", "MK v1 hazır.", str(bin_path))
                self._log("masaustu_motoru", "Rust çekirdeği derlendi ve 0700 klasöre yerleştirildi.")
            except Exception as exc:
                self._set_build_status(
                    "failed",
                    f"MK v1 derleme hatası ({exc}); eski KDE portal yolu çalışmayı sürdürür.",
                )
            finally:
                with self._build_lock:
                    self._building = False

        t = threading.Thread(target=_worker, name="yaver-motor-build", daemon=True)
        t.start()
        return True

    # --- Kip ve yaşam döngüsü ---

    def _wait_ready(self, timeout_s: float) -> bool:
        """Motor hazır olana, kapanana, süre dolana ya da bekleyen görev durdurulana kadar bekler."""
        end = time.monotonic() + float(timeout_s)
        while not self._ready.wait(timeout=max(0.0, min(0.1, end - time.monotonic()))):
            if time.monotonic() >= end or not self.running or (self._busy and self._stop_requested):
                return self._ready.is_set()
        return True

    def _close_if_model_is_gone(self) -> None:
        """Boşta beklerken model süreci ölmüşse motor da kapanır; görev yeni bir süreçte başlar."""
        with self._lock:
            proc, bridge = self._proc, self._bridge
            gone = self._ready.is_set() and bridge is not None and getattr(bridge, "active_agy", True) is False
        if gone and proc is not None:
            self._close_unused(proc, "MK v1'in model süreci kapanmış; görev için yeniden açılıyor.")

    def set_mode(self, mode: str) -> None:
        normalized = "tam" if str(mode or "").strip().lower() in ("tam", "root") else "oneri"
        with self._lock:
            changed = normalized != self._mode
            self._mode = normalized
        if changed and self.running:
            self.close("Çalışma kipi değiştiği için MK v1 kapatıldı.")

    def _log(self, category: str, message: str) -> None:
        if self._audit_log is not None:
            try:
                self._audit_log(category, message)
            except Exception:
                pass

    def _schedule_idle_close(self) -> None:
        with self._lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None
            if self._proc is None or self._proc.poll() is not None or self._busy:
                return
            left = self.idle_timeout_s - (time.monotonic() - self._last_activity)
            t = threading.Timer(max(0.01, min(left, DESKTOP_ENGINE_MEMORY_CHECK_S)), self._on_idle_timeout)
            t.daemon = True
            self._idle_timer = t
            t.start()

    def _cancel_idle_timer(self) -> None:
        with self._lock:
            if self._idle_timer is not None:
                self._idle_timer.cancel()
                self._idle_timer = None

    def _on_idle_timeout(self) -> None:
        with self._lock:
            proc = self._proc
            if self._busy or proc is None or proc.poll() is not None:
                return
            expired = time.monotonic() - self._last_activity >= self.idle_timeout_s - 0.01
        if expired:
            self._close_unused(proc, "MK v1 boşta kaldığı için kapatıldı.", only_idle=True)
        elif self._memory_pressure():
            self._close_unused(proc, "MK v1 bellek azaldığı için kapatıldı; sonraki görevde yeniden açılır.", only_idle=True)
        else:
            self._schedule_idle_close()

    def _start_session_renewal(self) -> None:
        """Görev bitti: aynı agy sürecinde temiz oturum açar. Sonraki görev bunun bitmesini bekler."""
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                return
            self._session_clean = False
            self._renew_done.clear()
            t = threading.Thread(target=self._renew_session, args=(proc,), name="yaver-motor-oturum", daemon=True)
            self._renew_thread = t
            t.start()

    def _renew_session(self, proc: subprocess.Popen[bytes]) -> None:
        if self._memory_pressure() and self._close_unused(
            proc, "MK v1 bellek azaldığı için kapatıldı; sonraki görevde yeniden açılır.", only_idle=True
        ):
            return
        if self._write_line({"yeni": 1}):
            self._renew_done.wait(timeout=DESKTOP_ENGINE_RENEW_TIMEOUT_S)
        with self._lock:
            if self._proc is not proc or (self._session_clean and proc.poll() is None):
                return
        # Eski konuşmayla sürdürülmez: süreç kapanır, sonraki görev sıfırdan açar.
        self._close_unused(proc, "MK v1 temiz oturum açamadığı için kapatıldı; sonraki görevde yeniden açılır.")

    def _close_unused(self, proc: subprocess.Popen[bytes], reason: str, *, only_idle: bool = False) -> bool:
        """Kullanıcı istemeden kapatır; bekleyen yeni görev bunu "durduruldu" saymaz."""
        closed = self._close(reason, proc=proc, only_idle=only_idle)
        if closed:
            self._log("masaustu_motoru", reason)
        return closed

    def _default_command(self, sock_path: str, model: str, log_dir: str, mode: str, approval_s: float) -> list[str]:
        return [
            sys.executable,
            "-m",  # -B yok: derlenmiş hâli kaynağın yanında durur, her açılışta yeniden derlenmez
            "yk.surec",
            "muhafiz",
            "--model-hatti",
            sock_path,
            "--model",
            model,
            "--kayit",
            log_dir,
            "--kip",
            mode,
            "--sure",
            str(approval_s),
        ]

    def prewarm(self) -> bool:
        """Tam Yetki modunda ve bellek baskısı yokken tek MK v1 + agy sürecini arka planda hazırlar.

        İkinci bir agy açmaz: mevcut süreç açıksa, meşgulse, ana sohbet agy'si çalışıyorsa veya
        bellek baskısı varsa hiçbir şey başlatmadan False döner.
        """
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            if (
                self._mode != "tam"
                or self._busy
                or not self.permission_enabled()
                or not self.binary_ready()
            ):
                return False
        if self._memory_pressure():
            return False
        if self._can_start_agy is not None:
            ok, _reason = self._can_start_agy()
            if not ok:
                return False
        try:
            self.start(mode="tam")
            return self.running
        except RuntimeError:
            return False

    def release_if_idle(self, reason: str = "") -> bool:
        """Ana sohbet agy istediğinde yalnız boştaki MK v1'i kapatır; aktif görev kesilmez."""
        with self._lock:
            proc = self._proc
            if self._busy or proc is None or proc.poll() is not None:
                return False
        return self._close_unused(proc, reason or "Ana sohbet agy istediği için MK v1 serbest bırakıldı.", only_idle=True)

    def start(self, *, mode: str | None = None, socket_path: str | None = None, ready_timeout_s: float = DESKTOP_ENGINE_READY_TIMEOUT_S) -> None:
        with self._start_lock:
            self._start_locked(mode=mode, socket_path=socket_path, ready_timeout_s=ready_timeout_s)

    def _start_locked(self, *, mode: str | None = None, socket_path: str | None = None, ready_timeout_s: float = DESKTOP_ENGINE_READY_TIMEOUT_S) -> None:
        with self._close_lock:  # süren kapanış önce biter
            pass
        with self._lock:
            if mode is not None:
                self._mode = "tam" if str(mode).strip().lower() in ("tam", "root") else "oneri"
            if self._mode != "tam":
                raise RuntimeError("Öneri modunda MK v1 başlatılmaz. Tam Yetki moduna geç.")
            if self._proc is not None and self._proc.poll() is None:
                self._last_activity = time.monotonic()
                return
            if self._bridge is not None:  # kendiliğinden kapanan motorun agy süreci kalmasın
                self._bridge.close()
                self._bridge = None
            self._closed = False
            self._session_clean = False
            self._ready.clear()
            self._last_error = ""
            ensure_owner_only_dir(self.log_dir)

            if socket_path:
                sock_str = str(socket_path)
                self._external_socket_path = sock_str
                self._bridge = None
            else:
                self._external_socket_path = ""
                bridge = self._bridge_factory(
                    model=self.model,
                    runtime_dir=self.runtime_dir,
                    can_start_agy=self._can_start_agy,
                    quota_ledger=self._quota_ledger,
                    on_quota_exhausted=self._handle_quota_exhausted,
                    on_model_error=self._handle_model_error,
                )
                sock_p = bridge.start()
                self._bridge = bridge
                sock_str = str(sock_p)

            builder = self._command_builder or self._default_command
            cmd = builder(sock_str, self.model, str(self.log_dir), self._mode, self.approval_timeout_s)
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=str(self.motor_dir),
                )
            except OSError as exc:
                if self._bridge is not None:
                    self._bridge.close()
                    self._bridge = None
                msg = f"MK v1 başlatılamadı: {exc}"
                self._last_error = msg
                raise RuntimeError(msg) from exc

            self._proc = proc
            self._last_activity = time.monotonic()
            reader = threading.Thread(target=self._read_stdout, args=(proc,), name="yaver-motor-stdout", daemon=True)
            stderr_reader = threading.Thread(target=self._drain_stderr, args=(proc,), name="yaver-motor-stderr", daemon=True)
            self._reader_thread = reader
            self._stderr_thread = stderr_reader
            reader.start()
            stderr_reader.start()

        if not self._wait_ready(ready_timeout_s):
            if self._busy and self._stop_requested:
                return  # kullanıcı beklerken durdurdu: motor arkada ısınmayı sürdürür, görev gönderilmez
            err = self.last_error or "MK v1 hazır yanıtı vermedi."
            self._close(err, proc=proc)  # bu sırada bekleyen görev "durduruldu" sayılmaz
            raise RuntimeError(err)
        if not self.running:
            err = self.last_error or "MK v1 başlatılırken kapandı."
            raise RuntimeError(err)
        self._schedule_idle_close()
        self._log("masaustu_motoru", f"MK v1 başlatıldı (kip={self._mode}, model={self.model}).")

    def _handle_quota_exhausted(self, message_tr: str) -> None:
        with self._lock:
            self._last_error = message_tr
            self._stop_requested = True
            self._current_result = {
                "durum": "kota_dolu",
                "yanit": message_tr,
                "adim": list(self._current_steps),
                "durduruldu": True,
            }
        self._write_line({"dur": 1})
        self._task_done.set()
        self._log("masaustu_motoru", message_tr)

    def _handle_model_error(self, message_tr: str) -> None:
        with self._lock:
            self._last_error = message_tr
            self._stop_requested = True
            self._current_result = {
                "durum": "hata",
                "yanit": message_tr,
                "adim": list(self._current_steps),
                "durduruldu": True,
            }
        self._write_line({"dur": 1})
        self._task_done.set()
        self._log("masaustu_motoru", message_tr)

    def _write_line(self, payload: dict[str, Any]) -> bool:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None or proc.stdin is None:
                return False
            raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8", "replace")
            try:
                proc.stdin.write(raw)
                proc.stdin.flush()
                return True
            except OSError:
                return False

    @property
    def stderr_log_path(self) -> Path:
        return self.log_dir / "motor-stderr.log"

    def _append_stderr_chunk(self, chunk: bytes) -> None:
        if not chunk:
            return
        max_bytes = DESKTOP_ENGINE_STDERR_MAX_BYTES
        path = self.stderr_log_path
        with self._stderr_lock:
            try:
                ensure_owner_only_dir(self.log_dir)
                fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
                try:
                    os.fchmod(fd, 0o600)
                    current_size = os.fstat(fd).st_size
                    if current_size + len(chunk) > max_bytes:
                        # Başta kırp: en fazla max_bytes byte kalsın.
                        if len(chunk) >= max_bytes:
                            keep = chunk[-max_bytes:]
                        else:
                            keep_old = max_bytes - len(chunk)
                            os.lseek(fd, max(0, current_size - keep_old), os.SEEK_SET)
                            old_tail = os.read(fd, keep_old)
                            keep = old_tail + chunk
                        os.lseek(fd, 0, os.SEEK_SET)
                        os.ftruncate(fd, 0)
                        os.write(fd, keep)
                    else:
                        os.lseek(fd, 0, os.SEEK_END)
                        os.write(fd, chunk)
                finally:
                    os.close(fd)
            except OSError:
                pass

    def _drain_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        stream = proc.stderr
        if stream is None:
            return
        # Süreç başında dosya zaten sınırı aşmışsa kırp.
        try:
            ensure_owner_only_dir(self.log_dir)
            path = self.stderr_log_path
            if path.is_file():
                os.chmod(path, 0o600)
                if path.stat().st_size > DESKTOP_ENGINE_STDERR_MAX_BYTES:
                    self._append_stderr_chunk(b"\n")
        except OSError:
            pass
        try:
            while True:
                chunk = stream.read1(8192) if hasattr(stream, "read1") else stream.read(4096)
                if not chunk:
                    break
                self._append_stderr_chunk(chunk)
        except (OSError, ValueError):
            pass

    def get_pending_question(self, *, max_age_s: float = DESKTOP_ENGINE_FOLLOWUP_WINDOW_S) -> dict[str, Any] | None:
        with self._lock:
            q = self._last_question
            if not q:
                return None
            if (time.monotonic() - float(q.get("asked_at") or 0.0)) > max_age_s:
                self._last_question = None
                return None
            return dict(q)

    def clear_pending_question(self) -> None:
        with self._lock:
            self._last_question = None

    def _read_stdout(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            while proc.stdout is not None:
                line = proc.stdout.readline()
                if not line:
                    break
                try:
                    data = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if not isinstance(data, dict):
                    continue
                if self._on_event is not None:
                    try:
                        self._on_event(data)
                    except Exception:
                        pass
                if data.get("hazir"):
                    with self._lock:
                        if self._proc is not proc:
                            continue
                        self._session_clean = True
                    self._ready.set()
                    self._renew_done.set()
                elif "adim" in data and isinstance(data["adim"], dict):
                    step = data["adim"]
                    raw_desc = str(step.get("satir") or step.get("ad") or "").strip()
                    pretty_desc = format_step_turkish(step)
                    if raw_desc:
                        with self._lock:
                            self._current_raw_steps.append(raw_desc)
                    if pretty_desc:
                        with self._lock:
                            self._current_steps.append(pretty_desc)
                    if self._on_step is not None:
                        try:
                            self._on_step(step)
                        except Exception:
                            pass
                elif "sonuc" in data and isinstance(data["sonuc"], dict):
                    with self._lock:
                        self._current_result = dict(data["sonuc"])
                    self._task_done.set()
        finally:
            code = proc.poll()
            with self._lock:
                is_current = self._proc is proc
                was_busy = self._busy
                closed = self._closed
                if is_current and not closed:
                    msg = f"MK v1 beklenmedik biçimde kapandı (çıkış kodu: {code})."
                    self._last_error = self._last_error or msg
                    if was_busy and self._current_result is None:
                        self._current_result = {
                            "durum": "hata",
                            "yanit": self._last_error,
                            "adim": list(self._current_steps),
                            "durduruldu": False,
                        }
                    self._session_clean = False
                    self._ready.set()
                    self._renew_done.set()
                    self._task_done.set()

    def run_task(
        self,
        user_text: str,
        *,
        socket_path: str | None = None,
        timeout_s: float = DESKTOP_ENGINE_DEFAULT_TIMEOUT_S,
        require_permission: bool = True,
    ) -> EngineTaskResult:
        """Kullanıcının ham metnini motora gönderir. Model bu metni değiştiremez."""
        text = str(user_text or "").strip()
        started = time.monotonic()
        if not text:
            return EngineTaskResult(False, "hata", "Boş görev gönderilmedi.", 0.0, error="empty")

        with self._lock:
            mode = self._mode
        if mode != "tam":
            return EngineTaskResult(
                False,
                "kip_kapali",
                "Öneri modunda MK v1 çalıştırılmaz. Tam Yetki moduna geçebilirsin.",
                time.monotonic() - started,
            )
        if require_permission and not self.permission_enabled():
            return EngineTaskResult(
                False,
                "izin_yok",
                "Masaüstü kontrolü izni kapalı. Sohbetteki düğmeyle açtıktan sonra bu görevi çalıştırabilirsin.",
                time.monotonic() - started,
            )
        if not self._task_lock.acquire(blocking=False):
            return EngineTaskResult(
                False,
                "hata",
                "MK v1'de zaten bir görev çalışıyor. Önce onun bitmesini bekle veya durdur.",
                time.monotonic() - started,
                error="busy",
            )
        sent = False
        try:
            self._cancel_idle_timer()
            with self._lock:  # açılış sürerken de meşgul: "dur" ve ikinci görev bu arada kaybolmasın
                self._busy = True
                self._stop_requested = False
                renewal = self._renew_thread
            if renewal is not None:  # önceki görevin oturumu yenilenmeden ya da süreci kapanmadan yeni görev gitmez
                renewal.join()
            # Ön hazırlık sürüyorsa görev hazır olmayan motora gönderilmez: o sırada gelen "dur" görevi yanıtsız bırakırdı.
            if self.running:
                self._wait_ready(DESKTOP_ENGINE_READY_TIMEOUT_S)
                self._close_if_model_is_gone()
            if not self._stop_requested and not (self.running and self._ready.is_set()):
                try:
                    if self.running:  # süresi içinde hazır olmadı: yeniden açılır
                        self._close(self.last_error or "MK v1 hazır yanıtı vermedi.", proc=self._proc)
                    self.start(mode=mode, socket_path=socket_path)
                except RuntimeError as exc:
                    return EngineTaskResult(
                        False,
                        "hata",
                        str(exc),
                        time.monotonic() - started,
                        error=str(exc),
                    )
            with self._lock:
                if self._stop_requested:
                    return EngineTaskResult(
                        False, "durduruldu", "Görev durduruldu.", time.monotonic() - started, stopped=True
                    )
                self._task_counter += 1
                gid = self._task_counter
                self._current_result = None
                self._current_steps = []
                self._current_raw_steps = []
                self._task_done.clear()
                self._last_activity = time.monotonic()

            if not self._write_line({"gorev": gid, "metin": text}):
                msg = self.last_error or "MK v1'e görev gönderilemedi (süreç kapalı)."
                return EngineTaskResult(False, "hata", msg, time.monotonic() - started, error=msg)
            sent = True

            finished = self._task_done.wait(timeout=max(0.5, float(timeout_s)))
            dur = round(time.monotonic() - started, 2)
            if not finished:
                self.stop()
                return EngineTaskResult(
                    False,
                    "durduruldu",
                    f"Masaüstü görevi {timeout_s:g} sn içinde bitmediği için durduruldu.",
                    dur,
                    steps=list(self._current_steps),
                    raw_steps=list(self._current_raw_steps),
                    stopped=True,
                    error="timeout",
                )
            with self._lock:
                res = dict(self._current_result or {})
                raw_steps = [str(s) for s in (res.get("adim") or self._current_raw_steps)]
                if self._current_steps:
                    steps = list(self._current_steps)
                else:
                    steps = [fmt for s in raw_steps if (fmt := format_step_turkish(s))]
                stopped = bool(res.get("durduruldu") or self._stop_requested)
            status = str(res.get("durum") or "hata")
            reply = str(res.get("yanit") or "").strip() or (
                "Görev durduruldu." if stopped else "Görev tamamlandı." if status == "bitti" else "Masaüstü görevi tamamlanamadı."
            )
            with self._lock:
                if status == "sordu" and not stopped:
                    self._last_question = {
                        "initial_request": text,
                        "question": reply,
                        "asked_at": time.monotonic(),
                    }
                else:
                    self._last_question = None
            # "zayıf": the engine changed something but could not see the result; that is not a finished task.
            ok = status == "bitti" and not stopped and res.get("kanit") != "zayıf"
            raw_summary = f" | ham={raw_steps[:20]}" if raw_steps else ""
            self._log("masaustu_motoru", f"Görev {status} ({dur:.2f} sn, {len(steps)} adım): {reply[:160]}{raw_summary}")
            return EngineTaskResult(
                ok=ok,
                status=status,
                reply_tr=reply,
                duration_s=dur,
                steps=[str(s) for s in steps],
                raw_steps=raw_steps,
                evidence=str(res.get("kanit") or ""),
                stopped=stopped,
                error="" if ok else reply,
            )
        finally:
            with self._lock:
                self._busy = False
                self._last_activity = time.monotonic()
            if sent:
                self._start_session_renewal()
            self._task_lock.release()
            self._schedule_idle_close()

    def stop(self) -> bool:
        """Süren görevi hemen durdurur."""
        with self._lock:
            self._stop_requested = True
            self._last_question = None  # durdurulan işin sorusu sonraki iletiyle birleşip onu yeniden başlatmasın
            running = self._proc is not None and self._proc.poll() is None
        if not running:
            return False
        sent = self._write_line({"dur": 1})
        self._log("masaustu_motoru", "Kullanıcı MK v1'i durdurdu.")
        return sent

    def close(self, reason: str = "") -> None:
        """Süreci ve model köprüsünü temiz şekilde kapatır."""
        self._close(reason)

    def _close(self, reason: str, *, proc: subprocess.Popen[bytes] | None = None, only_idle: bool = False) -> bool:
        """`proc` verilirse yalnız o süreç hâlâ geçerliyse kapatır."""
        with self._close_lock:
            return self._close_locked(reason, proc, only_idle)

    def _close_locked(self, reason: str, expected: subprocess.Popen[bytes] | None, only_idle: bool) -> bool:
        with self._lock:
            if expected is not None and (self._proc is not expected or (only_idle and self._busy)):
                return False
            self._cancel_idle_timer()
            self._closed = True
            if expected is None:
                self._stop_requested = True
            proc = self._proc
            bridge = self._bridge
            self._proc = None
            self._bridge = None
            self._external_socket_path = ""
            if reason:
                self._last_error = reason
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write(b'{"kapat":1}\n')
                    proc.stdin.flush()
            except OSError:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
        if bridge is not None:
            bridge.close()
        self._ready.set()
        self._task_done.set()
        self._renew_done.set()
        return True
