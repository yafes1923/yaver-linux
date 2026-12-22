"""Yaver Linux — Ortak Üretken Medya (Resim ve Video) Yetenek Katmanı.

Doğrulanmış sağlayıcı araştırması (14 Aralık 2026 — canlı ampirik doğrulama):
- ChatGPT Plus (`codex app-server`): `modelProvider/capabilities/read` -> `imageGeneration: true`.
  Yerleşik `imageGeneration` (`ImageGenerationThreadItem`) aracı ile Türkçe istemden özgün görsel
  üretimi, mevcut görseli düzenleme ve şeffaf arka plan desteklenir (ek ücretli API gerektirmez).
- Google AI Pro (`agy acp --stdio`): Yerleşik `image-generator` (Nano Banana) alt ajanı ile özgün
  görsel üretimi ve düzenleme desteklenir (ek ücretli API gerektirmez).
- Üretken Video (Sora / Veo): Mevcut ChatGPT Plus Codex CLI ve Google AI Pro Antigravity ACP
  oturumlarında doğrudan üretken video aracı bulunmamaktadır; dürüstçe raporlanır ve mevcut
  FFmpeg + TTS + Playwright tabanlı `VideoStudio` (`video.*`) altyapısı korunur.
- Ücretli API (OpenAI Images API vb.) yalnız açık kullanıcı onayı (`mediaAllowPaidApi=True`) ve
  bütçe sınırı (`mediaMonthlyBudgetUsd`) içinde etkinleşir; varsayılan olarak KAPALIDIR.
- Görsel arama (`web.search_images`) veya programatik çizim asla yapay zekâ görsel üretimi olarak sunulmaz.
- Ağır yerel difüzyon/video modelleri kurulmaz.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import tempfile
import time
from typing import Any, Callable
import uuid

from .contracts import CapabilitySpec, RiskLevel
from ..security import PolicyError

IMAGE_PRESETS: dict[str, dict[str, Any]] = {
    "square": {"label_tr": "Kare (1024×1024)", "aspect": "1:1", "hint": "square 1:1 composition"},
    "infographic": {
        "label_tr": "İnfografik / Şema (16:9)",
        "aspect": "16:9",
        "hint": (
            "clean 16:9 editorial technical infographic with generous spacing, sharp legible typography, "
            "no overlapping or clipped labels, balanced visual hierarchy"
        ),
    },
    "youtube_thumbnail": {
        "label_tr": "YouTube Kapak Görseli (16:9)",
        "aspect": "16:9",
        "hint": "widescreen 16:9 YouTube thumbnail layout with strong focal subject and high contrast",
    },
    "forum_banner": {
        "label_tr": "Forum Başlık / Kapak Görseli (16:9)",
        "aspect": "16:9",
        "hint": "clean 16:9 technical forum header banner, sharp readable layout",
    },
    "presentation_illustration": {
        "label_tr": "PDF / Sunum İllüstrasyonu (16:9)",
        "aspect": "16:9",
        "hint": "clean modern editorial illustration suitable for PDF report or presentation slide",
    },
    "portrait": {"label_tr": "Dikey (3:4)", "aspect": "3:4", "hint": "vertical 3:4 portrait composition"},
}

# Optional visual style suggestions (NOT mandatory or cyclic templates — Yaver is free to design
# original layouts tailored to the topic, audience, and message of each visual).
VISUAL_STYLE_PALETTES: dict[str, str] = {
    "editorial_light": (
        "bright warm-white editorial magazine layout with charcoal typography, crisp thin rules, "
        "subtle sage/amber accents (NO dark navy background, NO glowing cyan icons)"
    ),
    "technical_blueprint": (
        "clean light-slate technical engineering diagram on off-white grid paper with cobalt/terracotta "
        "callouts and numbered step arrows"
    ),
    "warm_illustration": (
        "modern flat-vector editorial illustration with warm sand, olive, burnt-orange and deep-plum "
        "tones, storytelling scene instead of repetitive icon boxes"
    ),
    "comparison_matrix": (
        "structured side-by-side comparison card on soft neutral ivory background with distinct left/right "
        "color-coded columns and scannable Turkish badges"
    ),
    "workflow_timeline": (
        "horizontal step-by-step diagnostic pipeline on crisp light-gray canvas with bold numbered nodes, "
        "real command-output callouts and clear visual flow"
    ),
    "dark_studio": (
        "high-contrast charcoal-graphite studio visual with warm gold and crisp white typography"
    ),
}


def compute_image_similarity(path_a: Path, path_b: Path) -> dict[str, Any]:
    """Fast Pillow perceptual dHash + RGB color-histogram similarity check (zero external ML deps)."""
    import math
    from PIL import Image

    def _dhash(img: Image.Image) -> int:
        g = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        px = list(g.get_flattened_data() if hasattr(g, "get_flattened_data") else g.getdata())
        bits = 0
        for row in range(8):
            off = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if px[off + col] > px[off + col + 1] else 0)
        return bits

    def _rgb_hist(img: Image.Image) -> list[float]:
        small = img.convert("RGB").resize((64, 64), Image.Resampling.LANCZOS)
        hist = small.histogram()
        # 3 channels * 256 bins -> downsample to 3 * 16 bins for palette comparison
        binned = [float(sum(hist[i : i + 16])) for i in range(0, 768, 16)]
        norm = math.sqrt(sum(v * v for v in binned)) or 1.0
        return [v / norm for v in binned]

    with Image.open(path_a) as ia, Image.open(path_b) as ib:
        ha, hb = _dhash(ia), _dhash(ib)
        hamming = bin(ha ^ hb).count("1")
        dhash_sim = round(1.0 - (hamming / 64.0), 3)
        ca, cb = _rgb_hist(ia), _rgb_hist(ib)
        color_sim = round(sum(x * y for x, y in zip(ca, cb)), 3)

    too_similar = bool(dhash_sim >= 0.84 or (dhash_sim >= 0.72 and color_sim >= 0.90))
    warning_tr = ""
    if too_similar:
        warning_tr = (
            f"Üretilen görsel önceki görselle aşırı benzer ({path_b.name}: yapı={dhash_sim:.2f}, renk={color_sim:.2f}). "
            "Farklı kompozisyon, renk paleti veya görsel türüyle yeniden üret."
        )
    return {
        "compared_with": path_b.name,
        "dhash_similarity": dhash_sim,
        "color_similarity": color_sim,
        "too_similar": too_similar,
        "warning_tr": warning_tr,
    }


_RAPIDOCR_ENGINE = None


def evaluate_generated_image_qa(
    image_path: Path,
    *,
    prompt: str = "",
    section_title: str = "",
    run_ocr: bool = True,
) -> dict[str, Any]:
    """Run real pixel + optional RapidOCR automated quality evaluation on a generated image."""
    import math
    from PIL import Image, ImageStat

    warnings_tr: list[str] = []
    with Image.open(image_path) as img:
        w, h = img.size
        gray = img.convert("L")
        stat = ImageStat.Stat(gray)
        contrast_std = round(float(stat.stddev[0]) if stat.stddev else 0.0, 2)
        if contrast_std < 18.0:
            warnings_tr.append(f"Görsel kontrastı çok düşük ({contrast_std}); boş veya okunaksız olabilir.")
        if w < 400 or h < 240:
            warnings_tr.append(f"Görsel çözünürlüğü düşük ({w}×{h}); metin okunabilirliği zayıf olabilir.")

    ocr_executed = False
    ocr_lines: list[str] = []
    clipped_text_count = 0
    if run_ocr:
        global _RAPIDOCR_ENGINE
        try:
            if _RAPIDOCR_ENGINE is None:
                from rapidocr import RapidOCR
                _RAPIDOCR_ENGINE = RapidOCR()
            res = _RAPIDOCR_ENGINE(str(image_path))
            txts = getattr(res, "txts", None)
            boxes = getattr(res, "boxes", None)
            if txts:
                ocr_lines = [str(t).strip() for t in txts if str(t).strip()]
            if boxes is not None:
                margin = 3.0
                for box in boxes:
                    try:
                        xs = [float(pt[0]) for pt in box]
                        ys = [float(pt[1]) for pt in box]
                        if min(xs) < margin or min(ys) < margin or max(xs) > (w - margin) or max(ys) > (h - margin):
                            clipped_text_count += 1
                    except Exception:
                        continue
            ocr_executed = True
        except Exception:
            ocr_executed = False

    if clipped_text_count > 0:
        warnings_tr.append(
            f"Görsel kenarlarında taşan/kesilen metin algılandı ({clipped_text_count} bölge); daha geniş kenar boşluğuyla yeniden üret."
        )

    joined_ocr = " ".join(ocr_lines).strip()
    ref_tokens = {
        tok for tok in re.findall(r"[a-zA-ZçğıöşüÇĞİÖŞÜ0-9]{4,}", f"{prompt} {section_title}".casefold())
    }
    ocr_tokens = {
        tok for tok in re.findall(r"[a-zA-ZçğıöşüÇĞİÖŞÜ0-9]{4,}", joined_ocr.casefold())
    }
    relevance_hits = len(ref_tokens & ocr_tokens) if (ref_tokens and ocr_tokens) else 0
    if ocr_executed and ref_tokens and len(ocr_tokens) >= 2 and relevance_hits == 0:
        warnings_tr.append("Görseldeki OCR metni istenen konu/bölüm anahtar sözcükleriyle eşleşmedi; bölüm ilişkisini denetle.")

    return {
        "passed": len(warnings_tr) == 0,
        "dimensions": [int(w), int(h)],
        "contrast_std": contrast_std,
        "ocr_executed": ocr_executed,
        "detected_text_count": len(ocr_lines),
        "clipped_text_count": clipped_text_count,
        "detected_text_sample": joined_ocr[:180],
        "section_relevance_hits": relevance_hits,
        "warnings_tr": warnings_tr,
    }

SUPPORTED_IMAGE_FORMATS = ("png", "jpeg", "webp")

_VISUAL_REQUEST_RE = re.compile(
    r"(?i)\b(?:g[öo]rsel\w*|resim\w*|infografik\w*|[sş]ema\w*|diyagram\w*|poster\w*|afi[sş]\w*|"
    r"kapak\w*|ill[üu]strasyon\w*|kart\s+g[öo]rsel\w*|grafik\w*|thumbnail|banner|diagram|infographic)\b"
)
_EXPLICIT_SVG_OR_CODE_RE = re.compile(
    r"(?i)\b(?:svg|vekt[öo]r\w*|vector|html\s+dosya\w*|mermaid|graphviz|dot\s+kod\w*|kaynak\s+kod\w*)\b"
)


def should_block_silent_svg_fallback(capability: str, params: dict[str, Any] | None, user_query: str) -> str:
    """Block silent hand-coded `.svg` fallback via `files.write_text` when the user asked for a visual
    (image, infographic, diagram, poster, cover, illustration) without explicitly requesting SVG/code."""
    if capability != "files.write_text" or not isinstance(params, dict):
        return ""
    raw_path = str(params.get("path") or "").strip().casefold()
    raw_content = str(params.get("content") or "").lstrip()[:160].casefold()
    is_svg = raw_path.endswith(".svg") or raw_content.startswith("<svg")
    if not is_svg:
        return ""
    q = str(user_query or "").strip()
    if not q or _EXPLICIT_SVG_OR_CODE_RE.search(q):
        return ""
    if _VISUAL_REQUEST_RE.search(q):
        return (
            "Kullanıcı SVG veya vektör kod istemedi; görsel, infografik, şema, poster veya kapak üretimi için "
            "`files.write_text` ile elle SVG yazma — varsayılan olarak gerçek yapay zekâ görsel üretim aracı "
            "`media.generate_image` (ve gerekirse `media.edit_image`) kullan."
        )
    return ""


def _build_vision_preview_data_url(image_path: Path, *, max_side: int = 1280) -> tuple[str, list[int]]:
    """Validate saved image with Pillow and return a compact JPEG data URL for mandatory visual QA."""
    import io
    from PIL import Image

    with Image.open(image_path) as img:
        w, h = img.size
        if w < 128 or h < 128:
            raise RuntimeError(f"Üretilen görsel boyutu çok küçük ({w}×{h}).")
        rgb = img.convert("RGB")
        if max(w, h) > max_side:
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=82, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}", [int(w), int(h)]


@dataclass
class MediaCapabilitiesReport:
    codex_image_generation: bool
    agy_image_generation: bool
    paid_api_enabled: bool
    direct_generative_video: bool
    ffmpeg_video_studio: bool
    summary_tr: str
    gif_generation: bool = False
    codex_verified: bool = False
    agy_verified: bool = False
    probe_source: str = "protocol_discovery"


def _sha256_file(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def probe_subscription_media_capabilities(
    *,
    preferences_values: dict[str, Any] | None = None,
    codex_binary: str | None = None,
    agy_binary: str | None = None,
    discovery_service=None,
    probe_live: bool = False,
) -> MediaCapabilitiesReport:
    """Mevcut abonelik sağlayıcılarının GERÇEK protokol tabanlı medya üretim yeteneklerini raporlar.

    CLI dosyasının varlığı gerçek yetenek kanıtı sayılmaz; yalnızca doğrulanmış protokol keşfi
    (önbellekli veya canlı `model_discovery`) yetenekleri True olarak bildirir.
    """
    from ..providers.model_discovery import probe_codex_protocol, probe_agy_protocol

    prefs = preferences_values or {}
    codex_bin = codex_binary if codex_binary is not None else (shutil.which("codex") or "")
    agy_bin = agy_binary if agy_binary is not None else (shutil.which("agy") or "")
    ffmpeg_ok = bool(shutil.which("ffmpeg"))
    paid_ok = bool(prefs.get("mediaAllowPaidApi", False))

    codex_state = None
    agy_state = None
    if discovery_service is not None:
        codex_state = discovery_service.get_state("codex")
        agy_state = discovery_service.get_state("antigravity_acp")
        if probe_live:
            if codex_state is None or not discovery_service.is_fresh("codex"):
                codex_state = discovery_service.refresh_provider("codex", force=True)
            if agy_state is None or not discovery_service.is_fresh("antigravity_acp"):
                agy_state = discovery_service.refresh_provider("antigravity_acp", force=True)
    elif probe_live:
        if codex_bin and Path(codex_bin).is_file():
            codex_state = probe_codex_protocol(codex_bin=codex_bin)
        if agy_bin and Path(agy_bin).is_file():
            agy_state = probe_agy_protocol(agy_bin=agy_bin)

    codex_verified = bool(codex_state and codex_state.verified)
    agy_verified = bool(agy_state and agy_state.verified)
    codex_img = bool(codex_verified and codex_state.image_generation)
    agy_img = bool(agy_verified and agy_state.image_generation)
    direct_video = bool(
        (codex_verified and codex_state.video_generation)
        or (agy_verified and agy_state.video_generation)
    )
    gif_gen = bool(
        (codex_verified and codex_state.gif_generation)
        or (agy_verified and agy_state.gif_generation)
    )

    parts: list[str] = []
    if codex_img:
        parts.append("ChatGPT Plus (Codex protokolü doğrulandı) yerleşik görsel üretimi/düzenleme destekliyor")
    elif codex_bin and Path(codex_bin).is_file():
        parts.append("Codex CLI kurulu ancak protokol üzerinden görsel üretim yeteneği henüz doğrulanmadı")
    if agy_img:
        parts.append("Google AI Pro (Antigravity ACP doğrulandı · Nano Banana) yerleşik görsel üretimi/düzenleme destekliyor")
    elif agy_bin and Path(agy_bin).is_file():
        parts.append("Antigravity CLI kurulu ancak ACP oturumu/görsel yeteneği henüz doğrulanmadı")
    if not parts:
        parts.append("Doğrulanmış abonelik tabanlı yapay zekâ görsel üreticisi algılanmadı")
    if direct_video:
        parts.append("Sağlayıcı protokolü doğrudan üretken video desteğini bildiriyor")
    else:
        parts.append(
            "Doğrudan üretken video (Sora/Veo) mevcut doğrulanmış abonelik protokollerinde sunulmuyor; "
            + ("mevcut FFmpeg + seslendirme + altyazı Video Stüdyosu etkin." if ffmpeg_ok else "FFmpeg bulunamadı.")
        )
    if gif_gen:
        parts.append("Doğrudan üretken GIF desteği protokolde doğrulandı.")
    return MediaCapabilitiesReport(
        codex_image_generation=codex_img,
        agy_image_generation=agy_img,
        paid_api_enabled=paid_ok,
        direct_generative_video=direct_video,
        ffmpeg_video_studio=ffmpeg_ok,
        summary_tr=" · ".join(parts),
        gif_generation=gif_gen,
        codex_verified=codex_verified,
        agy_verified=agy_verified,
        probe_source="live_protocol" if probe_live else ("cached_protocol" if (codex_state or agy_state) else "unverified"),
    )


def _slugify_filename(prompt: str, default: str = "yaver-gorsel") -> str:
    raw = str(prompt or "").strip().casefold()
    tr_map = str.maketrans("çğıöşü", "cgiosu")
    raw = raw.translate(tr_map)
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")[:42]
    return slug or default


def _convert_image_format(src_path: Path, dst_path: Path, fmt: str) -> Path:
    fmt_clean = fmt.lower().strip()
    if fmt_clean == "jpg":
        fmt_clean = "jpeg"
    if fmt_clean not in SUPPORTED_IMAGE_FORMATS:
        fmt_clean = "png"
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image
        with Image.open(src_path) as img:
            if fmt_clean == "jpeg" and img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGB")
            img.save(dst_path, format=fmt_clean.upper(), quality=92 if fmt_clean in ("jpeg", "webp") else None)
        return dst_path
    except Exception:
        shutil.copy2(src_path, dst_path)
        return dst_path


_MODEL_KEYS = ("model", "modelId", "model_id", "modelName", "model_name", "modelSlug", "model_slug", "imageModel",
               "image_model")
_VERSION_KEYS = ("modelVersion", "model_version", "version")
_IMAGE_MODEL_RE = re.compile(r"image|imagen|banana|dall", re.I)


def _first_text(data: Any, keys: tuple[str, ...]) -> str:
    if isinstance(data, dict):
        for k in keys:
            v = data.get(k)
            if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip():
                return " ".join(str(v).split())[:80]
    return ""


def _embedded_generator(path: Path) -> str:
    """Generator named by the image's own C2PA record ("ChatGPT gpt-image"), '' when the file carries none.

    Only this structured field counts; the pixels and free text are never used to guess a model.
    """
    try:
        data = path.read_bytes() if path.stat().st_size <= 64 * 1024 * 1024 else b""
    except OSError:
        return ""
    at = data.find(b"\x6dsoftwareAgent")  # CBOR text key, 13 bytes
    if at < 0:
        return ""
    pos = at + 14

    def short_text(i: int) -> tuple[str, int] | None:
        if i >= len(data):
            return None
        head = data[i]
        if 0x60 <= head <= 0x77:
            size, i = head - 0x60, i + 1
        elif head == 0x78 and i + 1 < len(data):
            size, i = data[i + 1], i + 2
        else:
            return None
        raw = data[i:i + size]
        try:
            return (raw.decode("utf-8"), i + size) if len(raw) == size else None
        except UnicodeDecodeError:
            return None

    fields: dict[str, str] = {}
    if pos < len(data) and 0xA0 <= data[pos] <= 0xB7:
        count, pos = data[pos] - 0xA0, pos + 1
        for _ in range(count):
            key = short_text(pos)
            value = short_text(key[1]) if key else None
            if value is None:
                break
            fields[key[0]], pos = value
    else:
        single = short_text(pos)
        fields["name"] = single[0] if single else ""
    text = " ".join(x for x in (fields.get("name"), fields.get("version")) if x)
    return text[:80] if text.isprintable() else ""


def _card_title(text: str, limit: int = 600) -> str:
    """Whole description for the card; a very long one ends at a word, never inside it."""
    clean = " ".join(str(text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[:limit].rsplit(" ", 1)[0].rstrip(",;:.") + "…"


def _agy_image_model(update: dict[str, Any]) -> str:
    """Araç sonucunun yapısal alanındaki görsel modeli. Sohbet modeli ve serbest metin kanıt sayılmaz."""
    stack: list[Any] = [update]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            found = _first_text(cur, _MODEL_KEYS)
            if found and _IMAGE_MODEL_RE.search(found):
                return found
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return ""


class _LineReader:
    """Alt sürecin satırlarını kendi tamponuyla okur. `select` + `readline` birlikte kullanılınca Python tamponunda
    kalan satır görülmez; biten bir tur zaman aşımına kadar beklenirdi."""

    def __init__(self, stream: Any) -> None:
        self._fd = stream.fileno()
        self._buf = bytearray()
        self._scanned = 0
        self.eof = False

    def readline(self, timeout: float) -> bytes | None:
        while True:
            end = self._buf.find(b"\n", self._scanned)
            if end >= 0:
                line = bytes(self._buf[:end])
                del self._buf[:end + 1]
                self._scanned = 0
                return line
            self._scanned = len(self._buf)
            if self.eof or not select.select([self._fd], [], [], timeout)[0]:
                return None
            chunk = os.read(self._fd, 1 << 16)
            self.eof = not chunk
            self._buf += chunk


def _codex_image_failure(failure: Any) -> Exception:
    """`imageGeneration` hatası; kota sınırıysa görsel kapsamlı kota hatası (sohbet kotasından ayrı)."""
    if isinstance(failure, dict) and failure.get("type") == "usageLimitExceeded":
        from ..providers.quota_state import ProviderQuotaError
        return ProviderQuotaError("codex", "image model quota exceeded", reset_ts=float(failure.get("resetsAt") or 0))
    return RuntimeError(f"Codex görsel üretim hatası: {failure}")


def _unpack_generated(out: tuple) -> tuple[Path, str, dict[str, Any]]:
    return out[0], out[1], dict(out[2]) if len(out) > 2 and isinstance(out[2], dict) else {}


def _generation_record(prov: str, meta: dict[str, Any], duration_ms: float, attempts: int = 1) -> dict[str, Any]:
    """Görselin gerçek üretim bilgisi. Yalnız sağlayıcının bildirdiği değerler; bildirilmeyen alan boş kalır."""
    plan = str(meta.get("plan") or "").strip()
    subscription = prov == "antigravity_acp" or meta.get("auth") == "chatgpt"
    if plan:
        usage = f"Abonelik kotası ({plan})"
    elif subscription:
        usage = "Hesap oturumu kotası (plan doğrulanamadı)"
    else:
        usage = "doğrulanamadı"
    return {
        "provider": prov,
        "provider_label": "Google · Antigravity" if prov == "antigravity_acp" else "OpenAI · Codex",
        "model": str(meta.get("model") or ""),
        "model_version": str(meta.get("model_version") or ""),
        "embedded_generator": str(meta.get("embedded") or ""),
        "duration_ms": int(round(duration_ms)),
        "attempts": int(attempts),
        "usage_type": usage,
    }


def _generation_lines(g: dict[str, Any]) -> list[str]:
    if g["model"]:
        model = f"Model: {g['model']} · Sürüm: {g['model_version'] or 'sağlayıcı ayrıca bildirmedi'}"
    elif g["model_version"]:
        model = f"Model: sağlayıcı bildirmedi · Sürüm: {g['model_version']}"
    elif g.get("embedded_generator"):
        model = f"Model: {g['embedded_generator']} (görselin kendi üretim kaydı)"
    else:
        model = "Model ve sürüm: sağlayıcı bildirmedi"
    secs = f"{g['duration_ms'] / 1000:.1f}".replace(".", ",")
    extra = f" ({g['attempts']} deneme)" if g["attempts"] > 1 else ""
    return [f"Sağlayıcı: {g['provider_label']}", model, f"Üretim süresi: {secs} sn{extra}",
            f"Kullanım türü: {g['usage_type']}"]


def _generation_note(g: dict[str, Any]) -> str:
    return (f"Üretim bilgisi (görsel kartında gösteriliyor): {'; '.join(_generation_lines(g))}. "
            "Bildirilmeyen model veya sürümü tahmin etme.")


def _generate_via_codex_subscription(
    prompt: str,
    *,
    work_dir: Path,
    input_image: Path | None = None,
    transparent_background: bool = False,
    timeout_s: float = 110.0,
    cancel_event=None,
) -> tuple[Path, str, dict[str, Any]]:
    """Mevcut ChatGPT Plus aboneliği üzerinden `codex app-server` yerleşik `imageGeneration` çağrısı."""
    codex_bin = shutil.which("codex")
    if not codex_bin:
        raise RuntimeError("Codex CLI bulunamadı.")

    proc = subprocess.Popen(
        # notify=[]: the owner's own Codex notify script must not announce Yaver's internal image step as a task.
        [codex_bin, "-c", "notify=[]", "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=str(work_dir),
    )
    try:
        assert proc.stdout is not None
        reader = _LineReader(proc.stdout)

        def send(obj: dict[str, Any]) -> None:
            assert proc.stdin is not None
            proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()

        def drain(*, target_id: int | None = None, until_method: str | None = None, timeout: float = 60.0):
            assert proc.stdout is not None
            deadline = time.monotonic() + timeout
            events: list[dict[str, Any]] = []
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Görsel üretimi iptal edildi.")
                raw = reader.readline(0.25)
                if raw is None:
                    if reader.eof or proc.poll() is not None:
                        break
                    continue
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                events.append(msg)
                if target_id is not None and msg.get("id") == target_id:
                    return msg, events
                if until_method and msg.get("method") == until_method:
                    return msg, events
            return None, events

        send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"clientInfo": {"name": "yaver-media", "version": "0.1"}, "capabilities": {"experimentalApi": True}},
        })
        r1, _ = drain(target_id=1, timeout=12.0)
        if not r1 or "result" not in r1:
            raise RuntimeError("Codex app-server başlatılamadı.")
        send({"jsonrpc": "2.0", "method": "initialized"})

        send({"jsonrpc": "2.0", "id": 2, "method": "modelProvider/capabilities/read", "params": {}})
        r2, _ = drain(target_id=2, timeout=10.0)
        caps = (r2 or {}).get("result") or {}
        if not caps.get("imageGeneration"):
            raise RuntimeError("Mevcut Codex oturumu yerleşik imageGeneration yeteneğini bildirmiyor.")

        # Usage type comes from the signed-in account itself, never from an assumption (no model call).
        send({"jsonrpc": "2.0", "id": 5, "method": "account/read", "params": {"refreshToken": False}})
        r5, _ = drain(target_id=5, timeout=10.0)
        account = ((r5 or {}).get("result") or {}).get("account") or {}
        meta: dict[str, Any] = {"auth": str(account.get("type") or "")}
        if meta["auth"].casefold() == "apikey":
            raise RuntimeError("Codex ücretli API anahtarıyla oturum açmış; izinsiz ücretli görsel üretimi yapılmadı.")
        if account.get("planType"):
            from ..providers.codex import CodexProvider
            meta["plan"] = CodexProvider._format_plan_type(str(account["planType"]))

        send({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "thread/start",
            "params": {"cwd": str(work_dir), "approvalPolicy": "never", "sandbox": "workspace-write"},
        })
        r3, _ = drain(target_id=3, timeout=15.0)
        tid = (((r3 or {}).get("result") or {}).get("thread") or {}).get("id")
        if not tid:
            raise RuntimeError("Codex görsel üretim oturumu açılamadı.")

        full_prompt = prompt
        if transparent_background:
            full_prompt += " Use a transparent background (alpha PNG)."
        turn_input: list[dict[str, Any]] = []
        if input_image is not None and input_image.is_file():
            staged_in = work_dir / f"source_input{input_image.suffix or '.png'}"
            shutil.copy2(input_image, staged_in)
            turn_input.append({"type": "localImage", "path": str(staged_in)})
            full_prompt = (
                f"Edit the attached image ({staged_in.name}) using your built-in image generation tool "
                f"according to this request and save the result in the working directory: {full_prompt}"
            )
        else:
            full_prompt = (
                f"Generate an original high-quality image using your built-in image generation tool "
                f"and save it in the working directory: {full_prompt}"
            )
        turn_input.append({"type": "text", "text": full_prompt})

        send({"jsonrpc": "2.0", "id": 4, "method": "turn/start", "params": {"threadId": tid, "input": turn_input}})
        _, evs = drain(until_method="turn/completed", timeout=timeout_s)

        revised = ""
        for ev in evs:
            if ev.get("method") == "item/completed":
                item = (ev.get("params") or {}).get("item") or {}
                if item.get("type") == "imageGeneration":
                    if item.get("failure"):
                        raise _codex_image_failure(item["failure"])
                    meta["model"] = _first_text(item.get("imageMetadata"), _MODEL_KEYS)
                    meta["model_version"] = _first_text(item.get("imageMetadata"), _VERSION_KEYS)
                    revised = str(item.get("revisedPrompt") or "")
                    saved_path = str(item.get("savedPath") or "").strip()
                    if saved_path and Path(saved_path).is_file():
                        return Path(saved_path), revised, meta
                    b64 = str(item.get("result") or "").strip()
                    if b64:
                        raw = base64.b64decode(b64)
                        out = work_dir / "codex_generated.png"
                        out.write_bytes(raw)
                        return out, revised, meta

        # Strict provenance: ONLY accept verified output from a real `imageGeneration` protocol item.
        # Never guess from arbitrary files in work_dir without a completed imageGeneration item.
        raise RuntimeError(
            "Codex yerleşik `imageGeneration` protokol öğesi geçerli bir görsel çıktısı döndürmedi."
        )
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


def _is_strict_agy_image_generator_call(tool_call: dict[str, Any]) -> bool:
    """Strictly verify that an AGY ACP permission request is specifically invoking the `image-generator` subagent.
    Never rely on broad title substring matching like `'image' in title`."""
    if not isinstance(tool_call, dict):
        return False
    # Check structured tool name / kind / rawInput fields
    name = str(tool_call.get("name") or tool_call.get("toolName") or "").strip().casefold()
    raw_in = tool_call.get("rawInput") or tool_call.get("arguments") or tool_call.get("input") or {}
    if isinstance(raw_in, str):
        try:
            raw_in = json.loads(raw_in)
        except ValueError:
            raw_in = {}
    if not isinstance(raw_in, dict):
        raw_in = {}
    sub_type = str(
        raw_in.get("TypeName") or raw_in.get("typeName") or raw_in.get("type_name") or raw_in.get("subagent") or ""
    ).strip().casefold()
    if name == "invoke_subagent" and sub_type == "image-generator":
        return True
    # Some ACP versions expose toolCallId/title with exact structured subagent name
    title = str(tool_call.get("title") or "").strip().casefold()
    if title.startswith("invoke_subagent") and "image-generator" in title:
        return True
    return False


def _select_agy_permission_option(options: list[dict[str, Any]], *, allow: bool) -> str | None:
    """Choose an explicit allow_once or reject option; NEVER fall back to an arbitrary last option."""
    if not isinstance(options, list):
        return None
    if allow:
        for o in options:
            if str(o.get("kind") or "") == "allow_once":
                return str(o.get("optionId") or "") or None
        return None
    for preferred_kind in ("reject_once", "reject_always", "deny", "cancel"):
        for o in options:
            if str(o.get("kind") or "") == preferred_kind:
                return str(o.get("optionId") or "") or None
    return None


def _agy_quota_text(update: dict[str, Any]) -> str:
    """agy akışındaki kesin kota uyarısı metni (yoksa boş)."""
    from ..providers.quota_state import classify_quota_text
    content = (update or {}).get("content") if isinstance(update, dict) else None
    text = str(content.get("text") or "") if isinstance(content, dict) else ""
    return text if text and classify_quota_text(text).kind == "quota" else ""


def _generate_via_agy_subscription(
    prompt: str,
    *,
    work_dir: Path,
    input_image: Path | None = None,
    transparent_background: bool = False,
    timeout_s: float = 110.0,
    cancel_event=None,
) -> tuple[Path, str, dict[str, Any]]:
    """Mevcut Google AI Pro aboneliği üzerinden `agy acp --stdio` yerleşik `image-generator` (Nano Banana) çağrısı."""
    agy_bin = shutil.which("agy")
    if not agy_bin:
        raise RuntimeError("Antigravity CLI (`agy`) bulunamadı.")
    started_at = time.time()
    input_hash = _sha256_file(input_image) if (input_image is not None and input_image.is_file()) else ""
    image_subagent_invoked = False
    quota_texts: list[str] = []
    meta: dict[str, Any] = {}

    from ..providers.antigravity_acp import AntigravityAcpProvider
    # The image subagent is one of the CLI's own customizations, so those stay on here.
    command, env = AntigravityAcpProvider.sandboxed(Path(agy_bin), str(work_dir), customizations=True)
    shown: Path | None = None
    if input_image is not None and input_image.is_file():
        shown = input_image
        if not input_image.resolve().is_relative_to(Path(work_dir).resolve()):
            fd, name = tempfile.mkstemp(prefix=".yaver-girdi-", suffix=input_image.suffix, dir=work_dir)
            os.close(fd)
            shown = Path(shutil.copyfile(input_image, name))  # the sandbox sees only the working folder
    proc = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=str(work_dir),
        env=env,
    )
    try:
        assert proc.stdout is not None
        reader = _LineReader(proc.stdout)

        def send(obj: dict[str, Any]) -> None:
            assert proc.stdin is not None
            proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()

        def wait_id(target_id: int, timeout: float = 60.0):
            nonlocal image_subagent_invoked
            assert proc.stdout is not None
            deadline = time.monotonic() + timeout
            seen_paths: list[str] = []
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Görsel üretimi iptal edildi.")
                raw = reader.readline(0.25)
                if raw is None:
                    if reader.eof or proc.poll() is not None:
                        break
                    continue
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("method") == "session/request_permission":
                    tc = (msg.get("params") or {}).get("toolCall") or {}
                    opts = (msg.get("params") or {}).get("options") or []
                    # Strict verification: ONLY allow `invoke_subagent` specifically targeting `image-generator`!
                    allow_subagent = _is_strict_agy_image_generator_call(tc)
                    if allow_subagent:
                        image_subagent_invoked = True
                    chosen = _select_agy_permission_option(opts, allow=allow_subagent)
                    if chosen is not None:
                        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": {"outcome": "selected", "optionId": chosen}}})
                    else:
                        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": {"outcome": "cancelled"}}})
                elif msg.get("method") == "session/update":
                    upd = (msg.get("params") or {}).get("update") or {}
                    quota_hit = _agy_quota_text(upd)
                    if quota_hit:
                        quota_texts.append(quota_hit)
                    txt = json.dumps(upd, ensure_ascii=False)
                    if "image-generator" in txt.casefold():
                        image_subagent_invoked = True
                        meta["model"] = _agy_image_model(upd) or meta.get("model", "")
                    for m in re.finditer(r"(/[^\s\"'<>]+?\.(?:png|jpe?g|webp))", txt, re.I):
                        cand = m.group(1)
                        if Path(cand).is_file() and cand not in seen_paths:
                            seen_paths.append(cand)
                if msg.get("id") == target_id:
                    return msg, seen_paths
            return None, seen_paths

        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}})
        wait_id(1, timeout=12.0)
        send({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": str(work_dir), "mcpServers": []}})
        r2, _ = wait_id(2, timeout=18.0)
        sid = ((r2 or {}).get("result") or {}).get("sessionId")
        tier = (((((r2 or {}).get("result") or {}).get("_meta") or {}).get("antigravity") or {}).get("tier") or {})
        meta["plan"] = _first_text(tier, ("name",))
        if not sid:
            raise RuntimeError("Antigravity ACP oturumu açılamadı.")

        instr = prompt
        if transparent_background:
            instr += " (Transparent background PNG preferred.)"
        if shown is not None:
            instr = (
                f"Use the built-in `image-generator` subagent (Nano Banana) to edit the image at "
                f"`{shown}` with this instruction: {instr}. Reply with the exact saved image file path."
            )
        else:
            instr = (
                f"Use the built-in `image-generator` subagent (Nano Banana) to generate an original image "
                f"for this brief: {instr}. Reply with the exact saved image file path."
            )
        send({"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": instr}]}})
        resp3, paths = wait_id(3, timeout=timeout_s)
        err_txt = str(((resp3 or {}).get("error") or {}).get("message") or "")
        from ..providers.quota_state import ProviderQuotaError, classify_quota_text
        if err_txt and classify_quota_text(err_txt).kind == "quota":
            quota_texts.append(err_txt)
        if quota_texts:
            # Google AI Pro quota wall: report it as such so the shared ledger stops further agy launches.
            raise ProviderQuotaError("antigravity_acp", quota_texts[-1])
        if not image_subagent_invoked:
            raise RuntimeError("Antigravity `image-generator` alt ajanı çağrılmadı; doğrulanmamış dosya kabul edilmedi.")
        for p_str in reversed(paths):
            p = Path(p_str)
            if not p.is_file() or p.is_symlink():
                continue
            if input_image is not None and p.resolve() == input_image.resolve():
                continue
            if p.stat().st_mtime + 2.0 < started_at:
                continue
            if input_hash and _sha256_file(p) == input_hash:
                continue
            return p, prompt, meta
        raise RuntimeError("Antigravity Nano Banana görsel üreticisi geçerli ve yeni bir görsel dosyası döndürmedi.")
    finally:
        if shown is not None and shown != input_image:
            shown.unlink(missing_ok=True)
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


# Image models have their own quota wall ("exhausted your capacity on this model"): it stops images, not chat.
_IMAGE_QUOTA_MODEL = "image-generator"


def _quota_blocked_reason(prov: str) -> str:
    """Kotası kayıtlı olarak dolu sağlayıcıyı hiç başlatma (yeni süreç, istek ve bekleme yok)."""
    from ..providers.quota_state import default_ledger
    led = default_ledger()
    if led is None:
        return ""
    hit, info = led.is_exhausted(prov, model=_IMAGE_QUOTA_MODEL)
    if not hit:
        return ""
    from datetime import datetime as _dt
    when = _dt.fromtimestamp(float(info.get("reset_ts") or 0)).strftime("%d.%m %H:%M")
    return f"kota dolu, {when} sonrasına kadar denenmeyecek"


def _record_media_quota(prov: str, exc: BaseException) -> str:
    from ..providers.quota_state import ProviderQuotaError, classify_quota_text, default_ledger
    raw = exc.raw if isinstance(exc, ProviderQuotaError) else str(exc)
    if classify_quota_text(raw).kind != "quota":
        return ""
    led = default_ledger()
    label = "Google AI Pro (Antigravity)" if prov == "antigravity_acp" else "Codex"
    if led is not None:
        try:
            led.mark_from_text(prov, raw, model=_IMAGE_QUOTA_MODEL, reset_ts=getattr(exc, "reset_ts", 0.0),
                               message_tr=f"{label} kota sınırında; görsel üretimi bekletiliyor.",
                               source="media")
        except Exception:
            pass
    return f"{label} kota sınırında"


class MediaGenerationService:
    """Ortak yapay zekâ görsel üretimi/düzenleme ve video yetenek servisi."""

    def __init__(
        self,
        *,
        workspace_root_getter: Callable[[], Path],
        preferences_getter: Callable[[], dict[str, Any]] | None = None,
        codex_generator: Callable[..., tuple[Path, str]] | None = None,
        agy_generator: Callable[..., tuple[Path, str]] | None = None,
        discovery_service=None,
        file_service=None,
    ) -> None:
        self._workspace_root_getter = workspace_root_getter
        self._preferences_getter = preferences_getter or (lambda: {})
        self._codex_gen = codex_generator or _generate_via_codex_subscription
        self._agy_gen = agy_generator or _generate_via_agy_subscription
        self._discovery_service = discovery_service
        self._file_service = file_service
        self._recent_generated: list[dict[str, Any]] = []

    def _resolve_optional_style(self, requested_style: str = "") -> tuple[str, str]:
        """Resolve an optional style palette ONLY if requested; never force a cyclic template."""
        req = str(requested_style or "").strip().lower()
        if req in VISUAL_STYLE_PALETTES:
            return req, VISUAL_STYLE_PALETTES[req]
        return "custom_original", ""

    def _resolve_output_dir(self) -> Path:
        root = Path(self._workspace_root_getter()).expanduser().resolve()
        out_dir = root / "uretilen-gorseller"
        out_dir.mkdir(parents=True, exist_ok=True)
        return out_dir

    def _preferred_provider_order(self, requested: str = "auto") -> list[str]:
        req = str(requested or "auto").strip().lower()
        if req in ("codex", "chatgpt"):
            return ["codex", "antigravity_acp"]
        if req in ("antigravity_acp", "gemini", "agy", "nano_banana"):
            return ["antigravity_acp", "codex"]
        prefs = self._preferences_getter() or {}
        active = str(prefs.get("chatProvider") or "codex").strip().lower()
        if active == "antigravity_acp":
            return ["antigravity_acp", "codex"]
        return ["codex", "antigravity_acp"]

    def _remember(self, result: dict[str, Any], ctx: Any, *, text: str, source: str = "") -> dict[str, Any]:
        """Note where each picture came from: made from the request alone, or derived from a file of the owner's."""
        from ..safety_constitution import is_actual_secret_payload

        fs, cid = self._file_service, str((ctx or {}).get("conversation_id") or "")
        if fs is None or not isinstance(result, dict):
            return result
        pure = not is_actual_secret_payload(text) and (not source or fs.is_generated_for_task(source, cid))
        for made in {result.get("path"), result.get("local_clean_path"), *(result.get("paths") or [])}:
            if made:
                fs.record_jarvis_artifact(made, capability="media.generate_image" if pure else "media.edit_image", conversation_id=cid)
        return result

    def generate_image(
        self,
        *,
        prompt: str,
        preset: str = "square",
        output_format: str = "png",
        filename: str = "",
        transparent_background: bool = False,
        provider: str = "auto",
        role: str = "",
        visual_type: str = "",
        style_palette: str = "",
        section_title: str = "",
        previous_image_paths: list[str] | None = None,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Türkçe metinden mevcut abonelikler (Codex / Antigravity Nano Banana) üzerinden özgün görsel üretir."""
        clean_prompt = str(prompt or "").strip()
        if len(clean_prompt) < 3:
            raise PolicyError("Görsel üretimi için en az 3 karakterlik bir açıklama girilmelidir.")
        preset_key = preset if preset in IMAGE_PRESETS else "square"
        preset_meta = IMAGE_PRESETS[preset_key]
        fmt = output_format.lower().strip()
        if fmt == "jpg":
            fmt = "jpeg"
        if fmt not in SUPPORTED_IMAGE_FORMATS:
            fmt = "png"

        role_clean = str(role or "").strip().lower()
        vtype_clean = str(visual_type or "").strip().lower()
        chosen_style_key, chosen_style_hint = self._resolve_optional_style(style_palette)

        diversity_bits = [f"Composition/format guidance: {preset_meta['hint']}."]
        if chosen_style_hint:
            diversity_bits.append(f"Optional visual style direction: {chosen_style_hint}.")
        else:
            diversity_bits.append(
                "Visual direction: Choose an original color palette, layout, and visual metaphor tailored "
                "specifically to this topic, target audience, and message (avoid generic dark-navy + turquoise icon clichés)."
            )
        if role_clean == "cover":
            diversity_bits.append(
                "Role: Comprehensive cover visual that introduces the whole topic with concise, scannable Turkish key highlights."
            )
        elif role_clean in ("section", "sub_visual", "explainer") or section_title:
            sec_note = f" for section '{section_title.strip()[:80]}'" if section_title else ""
            diversity_bits.append(
                f"Role: Focused explanatory sub-visual{sec_note} illustrating concrete details with a distinct composition, NOT a cover repeat."
            )
        if vtype_clean:
            diversity_bits.append(f"Visual type: {vtype_clean}.")
        if self._recent_generated:
            prev_briefs = "; ".join(
                f"{x.get('role','general')}:{x.get('section_title') or x.get('visual_type') or x.get('style_palette','')}"
                for x in self._recent_generated[-4:]
            )
            diversity_bits.append(
                f"Anti-repetition requirement: Make visual metaphor, composition, color palette, and structure clearly distinct from earlier visuals in this task ({prev_briefs})."
            )
        full_prompt = clean_prompt + "\n" + " ".join(diversity_bits)
        out_dir = self._resolve_output_dir()
        ext = "jpg" if fmt == "jpeg" else fmt
        stem = _slugify_filename(filename or clean_prompt)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dest_path = out_dir / f"{stem}-{stamp}-{uuid.uuid4().hex[:4]}.{ext}"

        errors: list[str] = []
        max_qa_retries = 1
        for prov in self._preferred_provider_order(provider):
            gen_ms = 0.0
            blocked = _quota_blocked_reason(prov)
            if blocked:
                errors.append(f"{prov}: {blocked}")
                continue
            attempt_prompt = full_prompt
            for attempt_idx in range(max_qa_retries + 1):
                with tempfile.TemporaryDirectory(prefix="yaver-img-gen-") as td:
                    os.chmod(td, 0o700)
                    try:
                        gen_t0 = time.monotonic()
                        if prov == "codex":
                            generated = self._codex_gen(
                                attempt_prompt,
                                work_dir=Path(td),
                                transparent_background=bool(transparent_background),
                                cancel_event=cancel_event,
                            )
                        else:
                            generated = self._agy_gen(
                                attempt_prompt,
                                work_dir=Path(td),
                                transparent_background=bool(transparent_background),
                                cancel_event=cancel_event,
                            )
                        gen_ms += (time.monotonic() - gen_t0) * 1000.0
                        raw_path, revised, meta = _unpack_generated(generated)
                        meta = {**meta, "embedded": _embedded_generator(raw_path)}
                        generation = _generation_record(prov, meta, gen_ms, attempt_idx + 1)
                        provider_label = generation["provider_label"]
                        attempt_dest = (
                            dest_path if attempt_idx == 0
                            else dest_path.with_name(f"{dest_path.stem}-r{attempt_idx}{dest_path.suffix}")
                        )
                        final_path = _convert_image_format(raw_path, attempt_dest, fmt)
                        size_bytes = final_path.stat().st_size
                        file_uri = final_path.resolve().as_uri()
                        # Mandatory image integrity & preview verification: NEVER return verified=True if preview fails!
                        preview_data_url, dims = _build_vision_preview_data_url(final_path)
                        if not preview_data_url or not dims:
                            raise RuntimeError("Üretilen görsel önizleme doğrulamasından geçemedi.")
                        out_sha = _sha256_file(final_path)
                        compare_paths: list[Path] = []
                        for prev in (previous_image_paths or []):
                            pp = Path(str(prev)).expanduser()
                            if pp.is_file() and pp.resolve() != final_path.resolve():
                                compare_paths.append(pp)
                        for rec in self._recent_generated[-4:]:
                            pp = Path(str(rec.get("path") or ""))
                            if pp.is_file() and pp.resolve() != final_path.resolve() and pp not in compare_paths:
                                compare_paths.append(pp)
                        sim_results: list[dict[str, Any]] = []
                        for pp in compare_paths[:4]:
                            try:
                                sim_results.append(compute_image_similarity(final_path, pp))
                            except Exception:
                                pass
                        worst_sim = max(sim_results, key=lambda x: (x.get("too_similar", False), x.get("dhash_similarity", 0.0)), default=None)
                        diversity_warning = str((worst_sim or {}).get("warning_tr") or "")
                        automated_qa = evaluate_generated_image_qa(
                            final_path,
                            prompt=clean_prompt,
                            section_title=section_title,
                            run_ocr=bool(dims and max(dims) >= 512),
                        )
                        qa_warnings = list(automated_qa.get("warnings_tr") or [])
                        if diversity_warning:
                            qa_warnings.insert(0, diversity_warning)
                        too_sim = bool((worst_sim or {}).get("too_similar", False))
                        qa_passed = bool(automated_qa.get("passed", True)) and not too_sim
                        if not qa_passed and attempt_idx < max_qa_retries:
                            # Automatically regenerate once with explicit corrective visual guidance
                            correction = "; ".join(qa_warnings[:3])
                            attempt_prompt = (
                                full_prompt
                                + f"\nMandatory QA retry correction: Previous draft had issues ({correction}). "
                                "Create a clearly distinct composition, different color palette, generous >=10% outer margins, "
                                "crisp legible Turkish text with zero edge clipping or overlap."
                            )
                            continue
                        self._recent_generated.append({
                            "path": str(final_path),
                            "style_palette": chosen_style_key,
                            "role": role_clean or "general",
                            "visual_type": vtype_clean or preset_key,
                            "section_title": str(section_title or "")[:80],
                        })
                        if len(self._recent_generated) > 12:
                            self._recent_generated = self._recent_generated[-12:]
                        return {
                            "ok": True,
                            "verified": qa_passed,
                            "qa_passed": qa_passed,
                            "retried": attempt_idx > 0,
                            "attempts": attempt_idx + 1,
                            "provider": prov,
                            "provider_label": provider_label,
                            "generation": generation,
                            "path": str(final_path),
                            "absolute_path": str(final_path),
                            "format": fmt,
                            "preset": preset_key,
                            "dimensions": dims,
                            "size_bytes": size_bytes,
                            "visual_qa": {
                                "role": role_clean or "general",
                                "visual_type": vtype_clean or preset_key,
                                "style_palette": chosen_style_key,
                                "section_title": str(section_title or "")[:80],
                                "similarity_checked": bool(sim_results),
                                "too_similar": too_sim,
                                "max_dhash_similarity": float((worst_sim or {}).get("dhash_similarity", 0.0)),
                                "max_color_similarity": float((worst_sim or {}).get("color_similarity", 0.0)),
                                "diversity_warning_tr": diversity_warning,
                                "automated_qa": automated_qa,
                                "qa_passed": qa_passed,
                                "retried": attempt_idx > 0,
                                "warnings_tr": qa_warnings,
                                "semantic_qa_checklist_tr": [
                                    "Anlamsal benzerlik: Önceki görsellerle aynı fikir/kompozisyonu tekrarlıyor mu?",
                                    "Bilgi değeri: İlgili bölümün somut bilgisini net biçimde açıklıyor mu?",
                                    "Kompozisyon ve okunabilirlik: Taşma, kesilme, üst üste binme veya küçük okunaksız yazı var mı?",
                                    "Türkçe yazım: Tüm başlık ve etiketlerde Türkçe karakterler ve imla doğru mu?",
                                    "Bölümle ilişki: Yerleştirileceği bölümle doğrudan bağlantılı mı?",
                                ],
                            },
                            "transfer_pipeline": {
                                "generated": True,
                                "transferred": False,
                                "embedded": False,
                                "preview_verified": False,
                                "recommended_methods": [
                                    "browser.upload_file",
                                    "desktop.file_dialog_select",
                                    "desktop.paste_image",
                                    "media.transfer_image",
                                ],
                            },
                            "provenance": {
                                "tool_id": "codex.imageGeneration" if prov == "codex" else "agy.image-generator",
                                "provider": prov,
                                "sha256": out_sha,
                                "verified_ai_output": True,
                            },
                            "revised_prompt": revised[:400],
                            "image_data_url": preview_data_url,
                            "qa_required": True,
                            "images": [
                                {
                                    "image_url": file_uri,
                                    "local_path": str(final_path),
                                    "source_url": file_uri,
                                    "title": _card_title(clean_prompt),
                                    "rights": f"Özgün yapay zekâ görseli",
                                    "generation_info": _generation_lines(generation),
                                    "domain": "Yerel dosya",
                                    "generated": True,
                                }
                            ],
                            "summary": (
                                f"Özgün görsel üretildi ve kaydedildi: {final_path.name} "
                                f"({preset_meta['label_tr']}, stil={chosen_style_key}, {fmt.upper()}, {size_bytes // 1024} KiB"
                                + (f", QA denemesi={attempt_idx + 1}" if attempt_idx > 0 else "")
                                + "). "
                                + (f"UYARI: {'; '.join(qa_warnings[:2])} Gerekirse `media.edit_image` ile düzelt. " if qa_warnings else "Otomatik kalite ve benzerlik denetiminden geçti. ")
                                + "Görsel sohbette kart olarak gösteriliyor; istenen yalnız görselse iş tamam. Bir belgeye veya editöre konacaksa "
                                "aktar (`desktop.file_dialog_select` / `desktop.paste_image` / `media.transfer_image`) ve önizlemede doğrula. "
                                + _generation_note(generation)
                            ),
                        }
                    except InterruptedError:
                        return {"ok": False, "verified": False, "cancelled": True, "error": "Görsel üretimi iptal edildi."}
                    except Exception as exc:
                        quota_note = _record_media_quota(prov, exc)
                        errors.append(f"{prov}: {quota_note or exc}")
                        break

        return {
            "ok": False,
            "verified": False,
            "error": "Mevcut aboneliklerle görsel üretimi tamamlanamadı: " + " | ".join(errors),
            "summary": (
                "Görsel üretimi tamamlanamadı (ücretli ek API izinsiz açılmadı; görsel arama veya çizim "
                "sahte yapay zekâ üretimi olarak sunulmadı)."
            ),
        }

    def edit_image(
        self,
        *,
        source_path: str,
        instruction: str,
        output_format: str = "png",
        transparent_background: bool = False,
        provider: str = "auto",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Mevcut görseli düzenler veya arka planını değiştirir (orijinal dosyayı korur)."""
        src = Path(str(source_path or "")).expanduser()
        if not src.is_absolute():  # "uretilen-gorseller/a.png" or just "a.png", as earlier answers name it
            out = self._resolve_output_dir()
            src = next((p for p in (out.parent / src, out / src.name) if p.is_file()), src)
        src = src.resolve()
        if not src.is_file():
            raise PolicyError(f"Düzenlenecek kaynak görsel bulunamadı: {source_path}")
        if src.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            raise PolicyError("Yalnızca PNG, JPEG veya WEBP görseller düzenlenebilir.")
        clean_instr = str(instruction or "").strip()
        if len(clean_instr) < 3:
            raise PolicyError("Görsel düzenleme talimatı boş olamaz.")

        fmt = output_format.lower().strip()
        if fmt == "jpg":
            fmt = "jpeg"
        if fmt not in SUPPORTED_IMAGE_FORMATS:
            fmt = "png"
        ext = "jpg" if fmt == "jpeg" else fmt
        out_dir = self._resolve_output_dir()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dest_path = out_dir / f"{_slugify_filename(src.stem)}-duzenli-{stamp}.{ext}"

        errors: list[str] = []
        for prov in self._preferred_provider_order(provider):
            blocked = _quota_blocked_reason(prov)
            if blocked:
                errors.append(f"{prov}: {blocked}")
                continue
            with tempfile.TemporaryDirectory(prefix="yaver-img-edit-") as td:
                os.chmod(td, 0o700)
                try:
                    gen_t0 = time.monotonic()
                    if prov == "codex":
                        generated = self._codex_gen(
                            clean_instr,
                            work_dir=Path(td),
                            input_image=src,
                            transparent_background=bool(transparent_background),
                            cancel_event=cancel_event,
                        )
                    else:
                        generated = self._agy_gen(
                            clean_instr,
                            work_dir=Path(td),
                            input_image=src,
                            transparent_background=bool(transparent_background),
                            cancel_event=cancel_event,
                        )
                    gen_ms = (time.monotonic() - gen_t0) * 1000.0
                    raw_path, revised, meta = _unpack_generated(generated)
                    meta = {**meta, "embedded": _embedded_generator(raw_path)}
                    generation = _generation_record(prov, meta, gen_ms)
                    provider_label = generation["provider_label"]
                    final_path = _convert_image_format(raw_path, dest_path, fmt)
                    size_bytes = final_path.stat().st_size
                    file_uri = final_path.resolve().as_uri()
                    # Mandatory image integrity & preview verification: NEVER return verified=True if preview fails!
                    preview_data_url, dims = _build_vision_preview_data_url(final_path)
                    if not preview_data_url or not dims:
                        raise RuntimeError("Düzenlenen görsel önizleme doğrulamasından geçemedi.")
                    out_sha = _sha256_file(final_path)
                    return {
                        "ok": True,
                        "verified": True,
                        "provider": prov,
                        "provider_label": provider_label,
                        "generation": generation,
                        "source_path": str(src),
                        "path": str(final_path),
                        "absolute_path": str(final_path),
                        "format": fmt,
                        "dimensions": dims,
                        "size_bytes": size_bytes,
                        "provenance": {
                            "tool_id": "codex.imageGeneration" if prov == "codex" else "agy.image-generator",
                            "provider": prov,
                            "sha256": out_sha,
                            "verified_ai_output": True,
                        },
                        "revised_prompt": revised[:400],
                        "image_data_url": preview_data_url,
                        "qa_required": True,
                        "images": [
                            {
                                "image_url": file_uri,
                                "local_path": str(final_path),
                                "source_url": file_uri,
                                "title": f"Düzenlenen görsel: {src.name}",
                                "rights": f"Düzenlenen görsel",
                                "generation_info": _generation_lines(generation),
                                "domain": "Yerel dosya",
                                "generated": True,
                            }
                        ],
                        "summary": (
                            f"Görsel düzenlendi ve yeni dosya olarak kaydedildi (orijinal korundu): {final_path.name} ({size_bytes // 1024} KiB). "
                            "Görsel sohbette kart olarak gösteriliyor. Ekteki önizlemede isteğin karşılandığına bak. "
                            + _generation_note(generation)
                        ),
                    }
                except InterruptedError:
                    return {"ok": False, "verified": False, "cancelled": True, "error": "Görsel düzenleme iptal edildi."}
                except Exception as exc:
                    quota_note = _record_media_quota(prov, exc)
                    errors.append(f"{prov}: {quota_note or exc}")

        return {
            "ok": False,
            "verified": False,
            "error": "Mevcut aboneliklerle görsel düzenleme tamamlanamadı: " + " | ".join(errors),
            "summary": "Görsel düzenleme tamamlanamadı; orijinal dosya değiştirilmedi.",
        }

    def transfer_image(
        self,
        *,
        path: str = "",
        url: str = "",
        mode: str = "external_host",
        host_id: str = "catbox",
    ) -> dict[str, Any]:
        """Prepare a local generated image (EXIF-stripped) or transfer to an allowlisted external host / verify HTTPS URL."""
        from .visual_transfer import (
            strip_image_metadata_for_upload,
            upload_image_to_external_host,
            verify_https_image_reachable,
        )

        m = str(mode or "external_host").strip().lower()
        if m == "verify_url":
            check = verify_https_image_reachable(url)
            if not check.get("ok"):
                return {
                    "ok": False,
                    "verified": False,
                    "url": url,
                    "error": check.get("error") or "Görsel URL'si doğrulanamadı.",
                    "summary": f"Görsel URL'si doğrulanamadı: {check.get('error')}",
                }
            return {
                "ok": True,
                "verified": True,
                "url": url,
                "bbcode": f"[IMG]{url}[/IMG]",
                "markdown": f"![]({url})",
                "content_type": check.get("content_type", ""),
                "transfer_pipeline": {
                    "generated": True,
                    "transferred": True,
                    "embedded": False,
                    "preview_verified": False,
                },
                "summary": f"HTTPS görsel adresi doğrulandı ({check.get('content_type') or 'image'}): {url}",
            }

        src = Path(str(path or "").strip()).expanduser().resolve()
        if not src.is_file() or src.is_symlink():
            return {"ok": False, "verified": False, "error": f"Görsel dosyası bulunamadı: {src}"}

        out_dir = self._resolve_output_dir() / "transfer-clean"
        if m == "prepare_local":
            clean_path = strip_image_metadata_for_upload(src, out_dir)
            return {
                "ok": True,
                "verified": True,
                "local_clean_path": str(clean_path),
                "exif_stripped": True,
                "transfer_pipeline": {
                    "generated": True,
                    "transferred": False,
                    "embedded": False,
                    "preview_verified": False,
                },
                "summary": f"EXIF temizlenmiş yerel görsel aktarıma hazır: {clean_path.name}",
            }

        res = upload_image_to_external_host(src, work_dir=out_dir, host_id=str(host_id or "catbox"))
        res["verified"] = True
        res["summary"] = (
            f"EXIF temizlenmiş görsel {res['host_label']} üzerine aktarıldı ve erişimi doğrulandı: {res['url']} "
            f"(BBCode: {res['bbcode']}). Şimdi ilgili bölüm arasına yerleştir ve gerçek önizlemede göründüğünü doğrula."
        )
        return res

    def generate_images_batch(
        self,
        *,
        items: list[dict[str, Any]],
        provider: str = "auto",
        auto_transfer_host: str = "",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Generate 1..4 distinct original visuals IN PARALLEL using existing subscriptions,
        running full QA/anti-repetition checks and optional EXIF-stripped external transfer."""
        from concurrent.futures import ThreadPoolExecutor, as_completed

        if not isinstance(items, list) or not 1 <= len(items) <= 4:
            raise PolicyError("Toplu görsel üretimi 1 ile 4 arasında öğe kabul eder.")

        t0 = time.monotonic()
        # Pre-compute sibling diversity notes so parallel workers never produce duplicate styles
        sibling_tags = [
            f"{str(it.get('role') or 'visual').strip()}:{str(it.get('section_title') or it.get('visual_type') or it.get('filename') or f'img{i+1}')[:48]}"
            for i, it in enumerate(items)
            if isinstance(it, dict)
        ]

        def _run_one(idx: int, spec: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            if cancel_event is not None and cancel_event.is_set():
                return idx, {"ok": False, "verified": False, "cancelled": True, "error": "Görsel üretimi iptal edildi."}
            budget = getattr(self, "resource_budget", None)
            from contextlib import nullcontext
            slot_cm = budget.acquire("image", cancel_event=cancel_event) if budget is not None else nullcontext()
            with slot_cm:
                base_prompt = str(spec.get("prompt") or "").strip()
                other_tags = [t for j, t in enumerate(sibling_tags) if j != idx]
                if other_tags:
                    base_prompt = (
                        f"{base_prompt}\n[Paralel çeşitlilik kuralı: Bu görsel {idx+1}/{len(items)} numaralıdır; "
                        f"diğer görsellerden ({'; '.join(other_tags)}) tamamen farklı renk paleti, düzen ve görsel metafor kullan.]"
                    )
                try:
                    res = self.generate_image(
                        prompt=base_prompt,
                        preset=str(spec.get("preset") or "infographic"),
                        output_format=str(spec.get("output_format") or "png"),
                        filename=str(spec.get("filename") or ""),
                        transparent_background=bool(spec.get("transparent_background", False)),
                        provider=str(spec.get("provider") or provider or "auto"),
                        role=str(spec.get("role") or ""),
                        visual_type=str(spec.get("visual_type") or ""),
                        style_palette=str(spec.get("style_palette") or ""),
                        section_title=str(spec.get("section_title") or ""),
                        cancel_event=cancel_event,
                    )
                    if auto_transfer_host and res.get("ok") and res.get("absolute_path"):
                        try:
                            tr = self.transfer_image(
                                path=str(res["absolute_path"]),
                                mode="external_host",
                                host_id=str(auto_transfer_host),
                            )
                            if tr.get("ok") and tr.get("url"):
                                res["transfer"] = {
                                    "ok": True,
                                    "url": tr["url"],
                                    "bbcode": tr.get("bbcode", f"[IMG]{tr['url']}[/IMG]"),
                                    "markdown": tr.get("markdown", f"![]({tr['url']})"),
                                    "host_label": tr.get("host_label", auto_transfer_host),
                                }
                        except Exception as tr_exc:
                            res["transfer"] = {"ok": False, "error": str(tr_exc)[:180]}
                    return idx, res
                except Exception as exc:
                    return idx, {"ok": False, "verified": False, "error": str(exc)[:240]}

        ordered: list[dict[str, Any] | None] = [None] * len(items)
        budget = getattr(self, "resource_budget", None)
        workers = budget.recommended_image_workers(len(items)) if budget is not None else min(3, len(items))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="yaver-img-batch") as pool:
            futs = [pool.submit(_run_one, i, it) for i, it in enumerate(items)]
            for fut in as_completed(futs):
                idx, r = fut.result()
                ordered[idx] = r

        results = [r if isinstance(r, dict) else {"ok": False, "error": "Bilinmeyen sonuç."} for r in ordered]
        ok_count = sum(1 for r in results if r.get("ok"))
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))

        # Keep response compact (strip base64 previews from batch list; keep paths, QA, URLs, and 1st preview)
        compact_items: list[dict[str, Any]] = []
        first_preview = ""
        for i, r in enumerate(results):
            if not first_preview and r.get("image_data_url"):
                first_preview = str(r["image_data_url"])
            item_clean = {k: v for k, v in r.items() if k not in ("image_data_url", "images")}
            item_clean["index"] = i
            compact_items.append(item_clean)

        out: dict[str, Any] = {
            "ok": ok_count == len(items),
            "verified": ok_count == len(items) and all(r.get("verified") for r in results),
            "parallel_workers": workers,
            "generated_count": ok_count,
            "requested_count": len(items),
            "elapsed_ms": elapsed_ms,
            "items": compact_items,
            "paths": [str(r.get("absolute_path") or "") for r in results if r.get("ok") and r.get("absolute_path")],
            "summary": (
                f"Paralel görsel üretimi tamamlandı ({ok_count}/{len(items)} özgün görsel, {elapsed_ms} ms, {workers} paralel işçi)."
            ),
        }
        cards = [im for r in results for im in (r.get("images") or [])]
        if cards:
            out["images"] = cards
        if first_preview:
            out["image_data_url"] = first_preview
        return out

    def video_capabilities(self, *, probe_live: bool = False) -> dict[str, Any]:
        """Üretken medya/video erişimini gerçek protokol keşfiyle dürüstçe raporlar ve FFmpeg Video Stüdyosu durumunu döndürür."""
        rep = probe_subscription_media_capabilities(
            preferences_values=self._preferences_getter(),
            discovery_service=self._discovery_service,
            probe_live=probe_live,
        )
        return {
            "ok": True,
            "verified": True,
            "direct_generative_video": rep.direct_generative_video,
            "gif_generation": rep.gif_generation,
            "codex_image_generation": rep.codex_image_generation,
            "agy_image_generation": rep.agy_image_generation,
            "codex_verified": rep.codex_verified,
            "agy_verified": rep.agy_verified,
            "probe_source": rep.probe_source,
            "ffmpeg_video_studio": rep.ffmpeg_video_studio,
            "paid_api_enabled": rep.paid_api_enabled,
            "summary": rep.summary_tr,
        }

    def register_capabilities(self, registry) -> None:
        specs = [
            CapabilitySpec(
                name="media.generate_image",
                title_tr="Yapay zekâ ile özgün görsel üret",
                description_tr=(
                    "Görsel, infografik, şema, poster, kapak ve illüstrasyon üretiminde varsayılan araç. "
                    "Mevcut abonelikle (Codex/Nano Banana) özgün PNG/JPEG/WEBP üretir, kalite önizlemesi döndürür. "
                    "Açıkça SVG istenmedikçe elle SVG yazma."
                ),
                category="media",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                input_schema={
                    "type": "object",
                    "required": ["prompt"],
                    "properties": {
                        "prompt": {"type": "string", "minLength": 3, "maxLength": 2000},
                        "preset": {"type": "string", "enum": list(IMAGE_PRESETS.keys())},
                        "output_format": {"type": "string", "enum": ["png", "jpeg", "jpg", "webp"]},
                        "filename": {"type": "string", "maxLength": 80},
                        "transparent_background": {"type": "boolean"},
                        "provider": {"type": "string", "enum": ["auto", "codex", "antigravity_acp"]},
                        "role": {"type": "string", "maxLength": 48},
                        "visual_type": {"type": "string", "maxLength": 96},
                        "style_palette": {"type": "string", "maxLength": 160},
                        "section_title": {"type": "string", "maxLength": 120},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._remember(self.generate_image(
                    prompt=p["prompt"],
                    preset=p.get("preset", "square"),
                    output_format=p.get("output_format", "png"),
                    filename=p.get("filename", ""),
                    transparent_background=bool(p.get("transparent_background", False)),
                    provider=p.get("provider", "auto"),
                    role=p.get("role", ""),
                    visual_type=p.get("visual_type", ""),
                    style_palette=p.get("style_palette", ""),
                    section_title=p.get("section_title", ""),
                    cancel_event=h.cancel_event,
                ), ctx, text=str(p)),
                source="media_generation",
            ),
            CapabilitySpec(
                name="media.generate_images_batch",
                title_tr="Birden fazla özgün görseli paralel olarak tek seferde üret",
                description_tr=(
                    "2–4 adet farklı özgün görseli (ör. kapak + bölüm şemaları) mevcut abonelikle paralel olarak tek çağrıda "
                    "üretir ve her birinde RapidOCR + kenar taşması kalite denetimi yapar; isteğe bağlı olarak EXIF temizleyip "
                    "doğrulanmış HTTPS URL (`auto_transfer_host='catbox'`) de döndürür. Çok görselli rehberlerde seri üretim yerine bunu kullan."
                ),
                category="media",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                input_schema={
                    "type": "object",
                    "required": ["items"],
                    "properties": {
                        "items": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 4,
                            "items": {
                                "type": "object",
                                "x_model": {"type": "object", "required": ["prompt"],
                                            "description": "media_generate_image alanları"},
                                "required": ["prompt"],
                                "properties": {
                                    "prompt": {"type": "string", "minLength": 3, "maxLength": 2000},
                                    "preset": {"type": "string", "enum": list(IMAGE_PRESETS.keys())},
                                    "output_format": {"type": "string", "enum": ["png", "jpeg", "jpg", "webp"]},
                                    "filename": {"type": "string", "maxLength": 80},
                                    "transparent_background": {"type": "boolean"},
                                    "provider": {"type": "string", "enum": ["auto", "codex", "antigravity_acp"]},
                                    "role": {"type": "string", "maxLength": 48},
                                    "visual_type": {"type": "string", "maxLength": 96},
                                    "style_palette": {"type": "string", "maxLength": 160},
                                    "section_title": {"type": "string", "maxLength": 120},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "provider": {"type": "string", "enum": ["auto", "codex", "antigravity_acp"]},
                        "auto_transfer_host": {"type": "string", "enum": ["", "catbox", "litterbox"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._remember(self.generate_images_batch(
                    items=list(p.get("items") or []),
                    provider=str(p.get("provider", "auto") or "auto"),
                    auto_transfer_host=str(p.get("auto_transfer_host", "") or ""),
                    cancel_event=h.cancel_event,
                ), ctx, text=str(p)),
                source="media_generation",
            ),
            CapabilitySpec(
                name="media.edit_image",
                title_tr="Mevcut görseli yapay zekâ ile düzenle / arka plan değiştir",
                description_tr=(
                    "Mevcut bir PNG/JPEG/WEBP görseli düzenler veya arka planını değiştirir; orijinal dosyayı "
                    "bozmadan yeni dosya olarak kaydeder."
                ),
                category="media",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                input_schema={
                    "type": "object",
                    "required": ["source_path", "instruction"],
                    "properties": {
                        "source_path": {"type": "string", "minLength": 1, "maxLength": 500},
                        "instruction": {"type": "string", "minLength": 3, "maxLength": 2000},
                        "output_format": {"type": "string", "enum": ["png", "jpeg", "jpg", "webp"]},
                        "transparent_background": {"type": "boolean"},
                        "provider": {"type": "string", "enum": ["auto", "codex", "antigravity_acp"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._remember(self.edit_image(
                    source_path=p["source_path"],
                    instruction=p["instruction"],
                    output_format=p.get("output_format", "png"),
                    transparent_background=bool(p.get("transparent_background", False)),
                    provider=p.get("provider", "auto"),
                    cancel_event=h.cancel_event,
                ), ctx, text=str(p), source=str(p.get("source_path") or "")),
                source="media_generation",
            ),
            CapabilitySpec(
                name="media.transfer_image",
                title_tr="Görseli hedef editöre aktarmaya hazırla veya doğrulanmış URL üret",
                description_tr=(
                    "Üretilen yerel görselin EXIF/meta verisini temizleyip hedef editöre aktarılabilir hâle getirir. "
                    "`mode='prepare_local'` yerel yükleme/pano için temiz kopya verir; `mode='external_host'` "
                    "yerleşik yükleme/yapıştırma desteklemeyen editörler için harici servise yükleyip "
                    "doğrulanmış HTTPS URL ve BBCode (`[IMG]...[/IMG]`) döndürür; `mode='verify_url'` güvenilir "
                    "kaynak görsel/GIF URL'sini doğrular."
                ),
                category="media",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "maxLength": 500},
                        "url": {"type": "string", "maxLength": 1000},
                        "mode": {"type": "string", "enum": ["prepare_local", "external_host", "verify_url"]},
                        "host_id": {"type": "string", "enum": ["catbox", "litterbox"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._remember(self.transfer_image(
                    path=str(p.get("path") or ""),
                    url=str(p.get("url") or ""),
                    mode=str(p.get("mode") or "external_host"),
                    host_id=str(p.get("host_id") or "catbox"),
                ), ctx, text="", source=str(p.get("path") or "")),
                source="media_generation",
            ),
            CapabilitySpec(
                name="media.video_capabilities",
                title_tr="Üretken medya ve video yeteneklerini doğrula",
                description_tr="Mevcut aboneliklerde görsel/video üretim erişimini ve FFmpeg Video Stüdyosu durumunu dürüstçe raporlar.",
                category="media",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.video_capabilities(),
                source="media_generation",
            ),
        ]
        for sp in specs:
            registry.register(sp)
