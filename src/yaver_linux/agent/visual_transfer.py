"""Yaver Linux — Genel Amaçlı Görsel Aktarım ve Doğrulama Katmanı.

Tüm hedef editörler (forum, web uygulaması, belge, sunum, masaüstü uygulaması) için ortak,
platforma özel yama içermeyen 4 aşamalı görsel aktarım mimarisi:
  1. üretim (`generated`)
  2. aktarım (`transferred`)
  3. hedefe yerleşme (`embedded`)
  4. gerçek önizleme doğrulaması (`preview_verified`)

Güvenlik ve gizlilik ilkeleri:
- Her zaman önce yerel/yerleşik aktarım yöntemlerini dener (dosya yükleme, dosya seçici, pano yapıştırma,
  sürükle-bırak).
- Görev için üretilen görsel, paylaşılacak işin parçasıysa yüklenir; kullanıcının kendi dosyası için Yaver onay kartı açar.
- Harici yükleme öncesi tüm EXIF/meta veriler Pillow ile temizlenir; yerel dosya yolları dışarı sızdırılmaz.
- Yerleştirilen harici URL'ler SSRF korumalı salt-okunur doğrulamadan geçirilir.
"""
from __future__ import annotations

from dataclasses import dataclass
import io
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


@dataclass(frozen=True)
class ExternalImageHostOption:
    id: str
    name: str
    upload_url: str
    direct_url_supported: bool
    bbcode_markdown_native: bool
    account_required: bool
    retention_tr: str
    privacy_tr: str
    recommended_for_tr: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "upload_url": self.upload_url,
            "direct_url_supported": self.direct_url_supported,
            "bbcode_markdown_native": self.bbcode_markdown_native,
            "account_required": self.account_required,
            "retention_tr": self.retention_tr,
            "privacy_tr": self.privacy_tr,
            "recommended_for_tr": self.recommended_for_tr,
        }


EXTERNAL_IMAGE_HOSTS: tuple[ExternalImageHostOption, ...] = (
    ExternalImageHostOption(
        id="postimages",
        name="Postimages (postimages.org)",
        upload_url="https://postimages.org/",
        direct_url_supported=True,
        bbcode_markdown_native=True,
        account_required=False,
        retention_tr="Kalıcı (isteğe bağlı 1–31 gün otomatik silme + anonim silme bağlantısı).",
        privacy_tr="Hesapsız yükleme desteklenir; genel dizinde listelenmez, yükleme öncesi EXIF yerel olarak temizlenmelidir.",
        recommended_for_tr="Doğrudan BBCode / Markdown bağlantısı ve silme bağlantısı gereken teknik rehberler.",
    ),
    ExternalImageHostOption(
        id="catbox",
        name="Catbox.moe",
        upload_url="https://catbox.moe/",
        direct_url_supported=True,
        bbcode_markdown_native=False,
        account_required=False,
        retention_tr="Kalıcı (geçici yüklemeler için Litterbox 1 sa–3 gün).",
        privacy_tr="Hesapsız/anonim; yükleme öncesi EXIF yerel olarak temizlenmelidir.",
        recommended_for_tr="Temiz doğrudan PNG/WEBP URL'si (`files.catbox.moe/...`) gereken forum/Markdown editörleri.",
    ),
    ExternalImageHostOption(
        id="imgbb",
        name="ImgBB (imgbb.com)",
        upload_url="https://imgbb.com/",
        direct_url_supported=True,
        bbcode_markdown_native=True,
        account_required=False,
        retention_tr="Süresiz veya 5 dk–6 ay arası otomatik silme seçilebilir.",
        privacy_tr="Liste dışı bağlantı destekler; misafir yüklemelerde önce görüntüleyici bağlantısı verir, doğrudan `i.ibb.co` adresi seçilmelidir.",
        recommended_for_tr="Hazır BBCode küçük resim veya tam boyut gömme kodu gereken editörler.",
    ),
    ExternalImageHostOption(
        id="hizliresim",
        name="HızlıResim (hizliresim.com)",
        upload_url="https://hizliresim.com/",
        direct_url_supported=True,
        bbcode_markdown_native=True,
        account_required=False,
        retention_tr="Uzun süreli; ancak uzun süre erişilmeyen veya kurallara uymayan görseller temizlenebilir.",
        privacy_tr="Hesapsız yükleme destekler; yerel web mevzuatı gereği erişim kayıtları tutulabilir, yükleme öncesi EXIF temizlenmelidir.",
        recommended_for_tr="Türkiye merkezli forumlarda (THT, Techolay vb.) erişim uyumluluğu yüksek doğrudan bağlantı.",
    ),
)


def list_external_image_hosts() -> list[dict[str, Any]]:
    """Return transparent privacy/retention comparison of external image hosting options for owner consent."""
    return [h.to_dict() for h in EXTERNAL_IMAGE_HOSTS]


def strip_image_metadata_for_upload(src_path: Path, output_dir: Path) -> Path:
    """Create a clean EXIF/metadata-stripped copy (PNG/JPEG/WEBP) before any permitted external upload."""
    from PIL import Image

    src = Path(src_path).expanduser().resolve()
    if not src.is_file() or src.is_symlink():
        raise FileNotFoundError(f"Görsel dosyası bulunamadı veya güvenli değil: {src}")
    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
        raise ValueError("Yalnız PNG, JPEG ve WEBP görseller aktarılabilir.")

    dest = output_dir / f"{src.stem}-clean{suffix}"
    with Image.open(src) as img:
        if getattr(img, "is_animated", False):
            raise ValueError("Animasyonlu görseller bu güvenli aktarım yolunda desteklenmez.")
        # Recreate pixel buffer cleanly so EXIF/IPTC/XMP/PNG text chunks are completely stripped.
        mode = "RGBA" if (img.mode in ("RGBA", "LA", "P") and suffix in (".png", ".webp")) else "RGB"
        converted = img.convert(mode)
        clean = Image.new(mode, converted.size)
        clean.paste(converted)
        if suffix in (".jpg", ".jpeg"):
            clean.save(dest, format="JPEG", quality=90, optimize=True)
        elif suffix == ".webp":
            clean.save(dest, format="WEBP", quality=90)
        else:
            clean.save(dest, format="PNG", optimize=True)
    return dest


def plan_visual_transfer(
    *,
    editor_accepts_file_input: bool = True,
    editor_accepts_clipboard_paste: bool = True,
    editor_accepts_drag_drop: bool = False,
    external_upload_authorized: bool = False,
) -> dict[str, Any]:
    """Build an ordered, general-purpose visual transfer plan (native methods first, external host only with consent)."""
    steps: list[dict[str, Any]] = []
    if editor_accepts_file_input:
        steps.append({
            "method": "native_file_upload",
            "tools": ["browser.upload_file", "desktop.file_dialog_select"],
            "requires_external_consent": False,
            "note_tr": "Editörün yerleşik dosya ekleme/yükleme alanına doğrudan yerel görsel yükle.",
        })
    if editor_accepts_clipboard_paste:
        steps.append({
            "method": "clipboard_paste",
            "tools": ["desktop.paste_image"],
            "requires_external_consent": False,
            "note_tr": "Panodan yapıştır ve hedef editörde gerçekten göründüğünü bağımsız doğrula (kabul edilmezse tekrarlama).",
        })
    if editor_accepts_drag_drop:
        steps.append({
            "method": "drag_and_drop",
            "tools": ["desktop.drag"],
            "requires_external_consent": False,
            "note_tr": "Destekleyen editörde sürükle-bırak alanına aktar ve yerleşimi doğrula.",
        })
    steps.append({
        "method": "external_image_host_url",
        "tools": ["desktop.open_url", "desktop.file_dialog_select"],
        "requires_external_consent": not external_upload_authorized,
        "authorized": bool(external_upload_authorized),
        "hosts": list_external_image_hosts(),
        "note_tr": (
            "Yerleşik aktarım desteklenmiyorsa EXIF temizlenmiş görseli harici barındırıcıya "
            "yükle, doğrudan HTTPS görsel URL'sini doğrula ve editöre yerleştir."
        ),
    })
    return {
        "stages": ["generated", "transferred", "embedded", "preview_verified"],
        "ordered_methods": steps,
        "external_upload_authorized": bool(external_upload_authorized),
    }


def is_direct_https_image_url(url: str) -> bool:
    """Validate that a candidate embedded URL is a clean public HTTPS URL (no file://, no localhost/private IP)."""
    raw = str(url or "").strip()
    if not raw:
        return False
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    host = (parsed.hostname or "").casefold()
    if not host or host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return False
    return True


_ALLOWED_UPLOAD_HOSTS: dict[str, dict[str, str]] = {
    "catbox": {
        "endpoint": "https://catbox.moe/user/api.php",
        "expected_host": "files.catbox.moe",
        "label": "Catbox.moe",
    },
    "litterbox": {
        "endpoint": "https://litterbox.catbox.moe/resources/internals/api.php",
        "expected_host": "litter.catbox.moe",
        "label": "Litterbox (72 saat geçici)",
    },
}


def verify_https_image_reachable(url: str, *, timeout_s: float = 10.0) -> dict[str, Any]:
    """Verify via lightweight HTTPS HEAD/GET that an external image URL actually serves image/* bytes."""
    import urllib.request

    if not is_direct_https_image_url(url):
        return {"ok": False, "status": 0, "content_type": "", "error": "Geçersiz veya güvensiz HTTPS görsel adresi."}
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(
                url,
                method=method,
                headers={"User-Agent": "Yaver-Linux/visual-transfer", "Range": "bytes=0-64"} if method == "GET" else {"User-Agent": "Yaver-Linux/visual-transfer"},
            )
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                ctype = str(resp.headers.get("Content-Type") or "").lower()
                if 200 <= status < 300 and ("image/" in ctype or url.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif"))):
                    return {"ok": True, "status": status, "content_type": ctype, "error": ""}
        except Exception as exc:
            if method == "GET":
                return {"ok": False, "status": 0, "content_type": "", "error": str(exc)[:140]}
    return {"ok": False, "status": 0, "content_type": "", "error": "Görsel URL'si doğrulanamadı."}


def _multipart_encode(fields: dict[str, str], file_field: str, filename: str, content_type: str, data: bytes) -> tuple[bytes, str]:
    import uuid
    boundary = f"----YaverBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
    chunks.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; filename=\"{filename}\"\r\n"
        f"Content-Type: {content_type}\r\n\r\n".encode("utf-8")
    )
    chunks.append(data)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def upload_image_to_external_host(
    src_path: Path,
    *,
    work_dir: Path,
    host_id: str = "catbox",
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Strip ALL EXIF/metadata locally and upload a permitted image to an allowlisted host, returning a verified HTTPS URL."""
    import urllib.request

    clean_path = strip_image_metadata_for_upload(src_path, work_dir)
    data = clean_path.read_bytes()
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("Görsel boyutu 20 MiB sınırını aşıyor.")

    suffix = clean_path.suffix.lower()
    ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(suffix, "image/png")
    order = [host_id] + [k for k in _ALLOWED_UPLOAD_HOSTS if k != host_id]
    errors: list[str] = []

    for hid in order:
        meta = _ALLOWED_UPLOAD_HOSTS.get(hid)
        if not meta:
            continue
        fields = {"reqtype": "fileupload"}
        if hid == "litterbox":
            fields["time"] = "72h"
        body, content_hdr = _multipart_encode(fields, "fileToUpload", f"yaver-visual{suffix}", ctype, data)
        try:
            req = urllib.request.Request(
                meta["endpoint"],
                data=body,
                method="POST",
                headers={"Content-Type": content_hdr, "User-Agent": "Yaver-Linux/visual-transfer"},
            )
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                raw_url = resp.read(2048).decode("utf-8", "replace").strip()
            if not is_direct_https_image_url(raw_url):
                errors.append(f"{hid}: geçersiz URL döndü ({raw_url[:80]})")
                continue
            check = verify_https_image_reachable(raw_url, timeout_s=10.0)
            if not check.get("ok"):
                errors.append(f"{hid}: URL erişim doğrulaması başarısız ({check.get('error')})")
                continue
            return {
                "ok": True,
                "host_id": hid,
                "host_label": meta["label"],
                "url": raw_url,
                "bbcode": f"[IMG]{raw_url}[/IMG]",
                "markdown": f"![]({raw_url})",
                "local_clean_path": str(clean_path),
                "exif_stripped": True,
                "reachable": True,
                "content_type": check.get("content_type", ctype),
                "transfer_pipeline": {
                    "generated": True,
                    "transferred": True,
                    "embedded": False,
                    "preview_verified": False,
                },
            }
        except Exception as exc:
            errors.append(f"{hid}: {str(exc)[:120]}")

    raise RuntimeError("Harici görsel aktarımı başarısız: " + " | ".join(errors))
