"""Adaptive High-Detail Visual Perception, Regional Inspection, and Multi-Source Verification.

Architectural Principles:
- Reuses Yaver's authorized KDE Wayland ScreenCast / PipeWire capture pipeline and isolated
  RapidOCR / Tesseract subprocesses (0 MiB permanent main-process native model heap).
- Adaptive quality instead of blind payload bloat:
  1. Overview frames preserve crisp layout at up to 1920px (lossless PNG when compact <= 900 KB,
     otherwise high-quality 4:4:4 JPEG so complex backgrounds never trigger destructive 960x540
     or 720x405 downscaling).
  2. Regional inspection (`inspect_region_from_frame`) ALWAYS crops from the ORIGINAL FULL-RES
     frame before any resizing, optionally magnifies locally (Lanczos 1.0x-4.0x) and applies
     bounded local contrast/sharpness enhancement for small digits, badges, and low-contrast UI,
     encoding the compact crop as lossless PNG.
  3. Exact, reversible coordinate transforms map any point in an overview image or magnified crop
     back to physical Wayland logical screen coordinates.
  4. Multi-source verification combines native vision, isolated RapidOCR (with confidence scores
     and logical bounding boxes), and complementary Tesseract cross-checking when ambiguous,
     never inventing unreadable values.
"""
from __future__ import annotations

import base64
import io
import re
import time
from typing import Any

from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps

from ..security import PolicyError
from .contracts import TrustBoundary, UntrustedContent

MAX_ORIGINAL_DIM = 8192
MAX_ORIGINAL_PIXELS = 16_777_216

_NAMED_PRESETS = frozenset({
    "window",
    "top_left",
    "top_right",
    "bottom_left",
    "bottom_right",
    "center",
    "header",
    "top_half",
    "bottom_half",
    "left_half",
    "right_half",
})


def _open_sanitized_rgb(raw_bytes: bytes) -> Image.Image:
    """Decode validated PNG/JPEG bytes onto a fresh metadata-free RGB PIL Image."""
    raw = bytes(raw_bytes) if isinstance(raw_bytes, (bytes, bytearray)) else b""
    is_png = raw.startswith(b"\x89PNG\r\n\x1a\n") and raw.endswith(b"IEND\xaeB`\x82")
    is_jpg = raw.startswith(b"\xff\xd8") and raw.endswith(b"\xff\xd9")
    if not (is_png or is_jpg) or len(raw) > 12_000_000:
        raise PolicyError("Ekran karesi geçersiz veya boyut sınırı aşıldı.")
    try:
        with Image.open(io.BytesIO(raw)) as src:
            w, h = src.size
            if not (0 < w <= MAX_ORIGINAL_DIM and 0 < h <= MAX_ORIGINAL_DIM and w * h <= MAX_ORIGINAL_PIXELS):
                raise PolicyError("Ekran karesinin piksel sınırı aşıldı.")
            rgb = src.convert("RGB")
            # Copy pixel data to a clean RGB image so EXIF/ICC/text chunks never leave the boundary.
            clean = Image.new("RGB", (w, h))
            clean.paste(rgb)
            return clean
    except PolicyError:
        raise
    except Exception:
        raise PolicyError("Ekran görüntüsü bellekte çözümlenemedi.") from None


def _encode_png(img: Image.Image, *, compress_level: int = 4) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=compress_level)
    return buf.getvalue()


def _encode_jpeg(img: Image.Image, *, quality: int = 92, subsampling: int = 0) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=int(quality), subsampling=int(subsampling), optimize=True)
    return buf.getvalue()


def prepare_overview_image(
    frame: bytes,
    *,
    detail: str = "balanced",
    max_side: int | None = None,
    max_png_bytes: int = 900_000,
    max_bytes: int = 1_350_000,
    allow_jpeg: bool = True,
) -> dict[str, Any]:
    """Prepare a high-clarity overview frame for multimodal vision without destructive shrinking.

    - Preserves native 1080p (up to 1920px in balanced/high mode) so UI text stays legible.
    - Uses lossless PNG whenever the encoded PNG fits within `max_png_bytes`.
    - When complex/photographic backgrounds bloat PNG past `max_png_bytes`, switches to
      high-quality 4:4:4 JPEG (`quality=92`, `subsampling=0`) at FULL target resolution instead
      of collapsing resolution to 960x540 or 720x405.
    """
    t0 = time.monotonic()
    img = _open_sanitized_rgb(frame)
    orig_w, orig_h = img.size

    det = str(detail or "balanced").strip().lower()
    if max_side is not None:
        target_side = max(320, min(2560, int(max_side)))
    elif det == "high":
        target_side = 1920
    elif det == "compact":
        target_side = 1280
    else:
        target_side = 1920

    cur = img
    if orig_w > target_side or orig_h > target_side:
        scale = min(target_side / float(orig_w), target_side / float(orig_h))
        nw = max(1, int(round(orig_w * scale)))
        nh = max(1, int(round(orig_h * scale)))
        cur = img.resize((nw, nh), Image.Resampling.LANCZOS)

    out_w, out_h = cur.size
    png_bytes = _encode_png(cur, compress_level=4)

    chosen_bytes = png_bytes
    chosen_mime = "image/png"
    chosen_fmt = "png"

    if len(png_bytes) > max_png_bytes:
        if allow_jpeg:
            # Prefer full-resolution 4:4:4 JPEG over crushing pixel dimensions!
            for q, sub in ((92, 0), (86, 0), (84, 2)):
                cand = _encode_jpeg(cur, quality=q, subsampling=sub)
                if len(cand) <= max_bytes:
                    chosen_bytes = cand
                    chosen_mime = "image/jpeg"
                    chosen_fmt = f"jpeg_q{q}_{'444' if sub == 0 else '420'}"
                    break
            else:
                # Only downscale gently if even compressed JPEG exceeded max_bytes
                scaled = cur
                while min(scaled.size) > 480:
                    sw = max(480, int(round(scaled.size[0] * 0.8)))
                    sh = max(270, int(round(scaled.size[1] * 0.8)))
                    scaled = scaled.resize((sw, sh), Image.Resampling.LANCZOS)
                    cand = _encode_jpeg(scaled, quality=84, subsampling=2)
                    if len(cand) <= max_bytes:
                        out_w, out_h = scaled.size
                        chosen_bytes = cand
                        chosen_mime = "image/jpeg"
                        chosen_fmt = "jpeg_q84_420_scaled"
                        break
        else:
            scaled = cur
            while len(chosen_bytes) > max_png_bytes and min(scaled.size) > 320:
                sw = max(320, int(round(scaled.size[0] * 0.75)))
                sh = max(180, int(round(scaled.size[1] * 0.75)))
                scaled = scaled.resize((sw, sh), Image.Resampling.LANCZOS)
                chosen_bytes = _encode_png(scaled, compress_level=6)
                out_w, out_h = scaled.size

    if len(chosen_bytes) > max_bytes:
        raise PolicyError("Ekran görüntüsü güvenli bellek sınırını aşıyor; modele gönderilmedi.")

    prep_ms = round((time.monotonic() - t0) * 1000.0, 1)
    return {
        "data_url": f"data:{chosen_mime};base64," + base64.b64encode(chosen_bytes).decode("ascii"),
        "mime": chosen_mime,
        "format": chosen_fmt,
        "width": out_w,
        "height": out_h,
        "original_width": orig_w,
        "original_height": orig_h,
        "bytes": len(chosen_bytes),
        "prep_ms": prep_ms,
        "downsampled_ratio": round((out_w * out_h) / float(max(1, orig_w * orig_h)), 3),
    }


def _resolve_crop_box_original_px(
    orig_size: tuple[int, int],
    *,
    region: dict[str, Any] | None = None,
    coordinate_space: str = "logical",
    logical_size: tuple[int, int] | None = None,
    overview_size: tuple[int, int] | None = None,
    monitor_position: tuple[int, int] = (0, 0),
    window_bounds: dict[str, Any] | None = None,
    preset: str = "",
    padding_px: int = 8,
) -> tuple[int, int, int, int]:
    """Convert any supported region specification into clamped (x0, y0, x1, y1) original frame pixels."""
    orig_w, orig_h = orig_size
    log_w, log_h = logical_size if (logical_size and logical_size[0] > 0 and logical_size[1] > 0) else (orig_w, orig_h)
    mon_x, mon_y = int(monitor_position[0]), int(monitor_position[1])
    sx_log_to_orig = orig_w / float(log_w)
    sy_log_to_orig = orig_h / float(log_h)

    if isinstance(region, dict) and all(k in region and region[k] is not None for k in ("x", "y", "width", "height")):
        rx = float(region["x"])
        ry = float(region["y"])
        rw = float(region["width"])
        rh = float(region["height"])
        space = str(coordinate_space or "logical").strip().lower()
        if space == "normalized":
            x0 = int(round(rx * orig_w))
            y0 = int(round(ry * orig_h))
            x1 = int(round((rx + rw) * orig_w))
            y1 = int(round((ry + rh) * orig_h))
        elif space == "original_px":
            x0, y0 = int(round(rx)), int(round(ry))
            x1, y1 = int(round(rx + rw)), int(round(ry + rh))
        elif space == "image" and overview_size and overview_size[0] > 0 and overview_size[1] > 0:
            sx = orig_w / float(overview_size[0])
            sy = orig_h / float(overview_size[1])
            x0, y0 = int(round(rx * sx)), int(round(ry * sy))
            x1, y1 = int(round((rx + rw) * sx)), int(round((ry + rh) * sy))
        else:
            lx = rx - mon_x if space == "global" else rx
            ly = ry - mon_y if space == "global" else ry
            x0 = int(round(lx * sx_log_to_orig))
            y0 = int(round(ly * sy_log_to_orig))
            x1 = int(round((lx + rw) * sx_log_to_orig))
            y1 = int(round((ly + rh) * sy_log_to_orig))
    else:
        # Compute base container (active window bounds if available and valid, else full screen)
        bx0, by0, bx1, by1 = 0, 0, orig_w, orig_h
        if isinstance(window_bounds, dict) and all(isinstance(window_bounds.get(k), (int, float)) for k in ("x", "y", "width", "height")):
            wx = float(window_bounds["x"]) - mon_x
            wy = float(window_bounds["y"]) - mon_y
            ww = float(window_bounds["width"])
            wh = float(window_bounds["height"])
            cx0 = max(0, int(round(wx * sx_log_to_orig)))
            cy0 = max(0, int(round(wy * sy_log_to_orig)))
            cx1 = min(orig_w, int(round((wx + ww) * sx_log_to_orig)))
            cy1 = min(orig_h, int(round((wy + wh) * sy_log_to_orig)))
            if (cx1 - cx0) >= 80 and (cy1 - cy0) >= 80:
                bx0, by0, bx1, by1 = cx0, cy0, cx1, cy1

        bw, bh = bx1 - bx0, by1 - by0
        pname = str(preset or "center").strip().lower()
        if pname == "window":
            x0, y0, x1, y1 = bx0, by0, bx1, by1
        elif pname == "top_left":
            x0, y0, x1, y1 = bx0, by0, bx0 + int(bw * 0.55), by0 + int(bh * 0.52)
        elif pname == "top_right":
            x0, y0, x1, y1 = bx0 + int(bw * 0.45), by0, bx1, by0 + int(bh * 0.52)
        elif pname == "bottom_left":
            x0, y0, x1, y1 = bx0, by0 + int(bh * 0.48), bx0 + int(bw * 0.55), by1
        elif pname == "bottom_right":
            x0, y0, x1, y1 = bx0 + int(bw * 0.45), by0 + int(bh * 0.48), bx1, by1
        elif pname == "header":
            x0, y0, x1, y1 = bx0, by0, bx1, by0 + int(bh * 0.36)
        elif pname == "top_half":
            x0, y0, x1, y1 = bx0, by0, bx1, by0 + int(bh * 0.55)
        elif pname == "bottom_half":
            x0, y0, x1, y1 = bx0, by0 + int(bh * 0.45), bx1, by1
        elif pname == "left_half":
            x0, y0, x1, y1 = bx0, by0, bx0 + int(bw * 0.55), by1
        elif pname == "right_half":
            x0, y0, x1, y1 = bx0 + int(bw * 0.45), by0, bx1, by1
        else:
            # center
            x0, y0 = bx0 + int(bw * 0.20), by0 + int(bh * 0.18)
            x1, y1 = bx0 + int(bw * 0.80), by0 + int(bh * 0.82)

    pad = max(0, min(48, int(padding_px)))
    x0 = max(0, min(orig_w - 16, x0 - pad))
    y0 = max(0, min(orig_h - 16, y0 - pad))
    x1 = max(x0 + 16, min(orig_w, x1 + pad))
    y1 = max(y0 + 16, min(orig_h, y1 + pad))
    return x0, y0, x1, y1


def _enhance_crop_image(crop: Image.Image, mode: str = "auto") -> tuple[Image.Image, str]:
    """Apply bounded, artifact-free local contrast and edge clarity enhancement for small UI text."""
    clean_mode = str(mode or "auto").strip().lower()
    if clean_mode == "none":
        return crop, "none"

    gray = crop.convert("L")
    hist = gray.histogram()
    total = sum(hist) or 1
    mean_luma = sum(i * c for i, c in enumerate(hist)) / float(total)
    var_luma = sum(((i - mean_luma) ** 2) * c for i, c in enumerate(hist)) / float(total)
    std_luma = var_luma ** 0.5

    applied: list[str] = []
    out = crop

    need_contrast = (
        clean_mode in ("contrast", "dark_ui")
        or (clean_mode == "auto" and (mean_luma < 92.0 or std_luma < 44.0))
    )
    if need_contrast:
        try:
            import cv2
            import numpy as np
            arr = np.array(out)
            lab = cv2.cvtColor(arr, cv2.COLOR_RGB2LAB)
            l_ch, a_ch, b_ch = cv2.split(lab)
            clip = 2.4 if (clean_mode == "dark_ui" or mean_luma < 75.0) else 1.8
            clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(6, 6))
            l_enh = clahe.apply(l_ch)
            merged = cv2.merge((l_enh, a_ch, b_ch))
            out = Image.fromarray(cv2.cvtColor(merged, cv2.COLOR_LAB2RGB), "RGB")
            applied.append("clahe_lab")
        except Exception:
            out = ImageOps.autocontrast(out, cutoff=1)
            out = ImageEnhance.Contrast(out).enhance(1.22)
            applied.append("autocontrast")

    if clean_mode in ("auto", "contrast", "dark_ui", "sharpen"):
        out = out.filter(ImageFilter.UnsharpMask(radius=1.0, percent=125, threshold=2))
        applied.append("unsharp")

    return out, "+".join(applied) if applied else "none"


def _prepare_ocr_variant(crop: Image.Image) -> bytes:
    """Create a high-contrast light-background upscaled PNG optimized for OCR on small dark-UI badges."""
    gray = crop.convert("L")
    hist = gray.histogram()
    total = sum(hist) or 1
    mean_luma = sum(i * c for i, c in enumerate(hist)) / float(total)

    work = gray
    if mean_luma < 110.0:
        # Dark UI (e.g., Steam, Obsidian, terminal): invert to dark text on light background!
        work = ImageOps.invert(work)
    work = ImageOps.autocontrast(work, cutoff=1)
    # Ensure minimum legible height for tiny badges/numbers
    w, h = work.size
    scale = 1.0
    if min(w, h) < 120:
        scale = min(3.5, 180.0 / float(max(1, min(w, h))))
    elif max(w, h) < 600:
        scale = 2.0
    if scale > 1.05:
        work = work.resize((int(round(w * scale)), int(round(h * scale))), Image.Resampling.LANCZOS)
    work = work.filter(ImageFilter.UnsharpMask(radius=1.0, percent=140, threshold=2))
    return _encode_png(work.convert("RGB"), compress_level=3)


def inspect_region_from_frame(
    frame: bytes,
    *,
    region: dict[str, Any] | None = None,
    coordinate_space: str = "logical",
    logical_size: tuple[int, int] | None = None,
    overview_size: tuple[int, int] | None = None,
    monitor_position: tuple[int, int] = (0, 0),
    window_bounds: dict[str, Any] | None = None,
    preset: str = "",
    zoom: float = 2.5,
    enhance: str = "auto",
    padding_px: int = 8,
    max_output_side: int = 1400,
    max_bytes: int = 900_000,
) -> dict[str, Any]:
    """Crop from the ORIGINAL FULL-RES frame, magnify & enhance locally, and preserve exact coordinate mapping."""
    t0 = time.monotonic()
    img = _open_sanitized_rgb(frame)
    orig_w, orig_h = img.size
    log_w, log_h = logical_size if (logical_size and logical_size[0] > 0 and logical_size[1] > 0) else (orig_w, orig_h)
    mon_x, mon_y = int(monitor_position[0]), int(monitor_position[1])

    x0, y0, x1, y1 = _resolve_crop_box_original_px(
        (orig_w, orig_h),
        region=region,
        coordinate_space=coordinate_space,
        logical_size=(log_w, log_h),
        overview_size=overview_size,
        monitor_position=(mon_x, mon_y),
        window_bounds=window_bounds,
        preset=preset,
        padding_px=padding_px,
    )
    cw, ch = x1 - x0, y1 - y0
    raw_crop = img.crop((x0, y0, x1, y1))

    req_zoom = max(1.0, min(4.0, float(zoom if zoom is not None else 2.5)))
    # Bound output dimensions so magnification never produces an oversized payload
    max_allowed_zoom = min(max_output_side / float(max(1, cw)), max_output_side / float(max(1, ch)))
    eff_zoom = max(1.0, min(req_zoom, max_allowed_zoom)) if max_allowed_zoom >= 1.0 else max_allowed_zoom

    if abs(eff_zoom - 1.0) > 0.03:
        out_w = max(16, int(round(cw * eff_zoom)))
        out_h = max(16, int(round(ch * eff_zoom)))
        mag_crop = raw_crop.resize((out_w, out_h), Image.Resampling.LANCZOS)
    else:
        mag_crop = raw_crop
        out_w, out_h = cw, ch

    enh_crop, enhance_applied = _enhance_crop_image(mag_crop, mode=enhance)

    # Encode compact magnified crop as lossless PNG; fall back to high-quality JPEG only if PNG > max_bytes
    crop_png = _encode_png(enh_crop, compress_level=4)
    chosen_bytes = crop_png
    chosen_mime = "image/png"
    chosen_fmt = "png"
    if len(crop_png) > max_bytes:
        cand = _encode_jpeg(enh_crop, quality=94, subsampling=0)
        if len(cand) <= max_bytes:
            chosen_bytes = cand
            chosen_mime = "image/jpeg"
            chosen_fmt = "jpeg_q94_444"
        else:
            scaled = enh_crop.resize(
                (max(320, int(out_w * 0.75)), max(180, int(out_h * 0.75))),
                Image.Resampling.LANCZOS,
            )
            out_w, out_h = scaled.size
            chosen_bytes = _encode_jpeg(scaled, quality=90, subsampling=0)
            chosen_mime = "image/jpeg"
            chosen_fmt = "jpeg_q90_444_scaled"

    if len(chosen_bytes) > max_bytes:
        raise PolicyError("Yakınlaştırılan bölge görüntüsü güvenli bellek sınırını aşıyor.")

    # Exact reversible mapping from crop pixels -> logical Wayland screen coordinates
    sx_orig_to_log = log_w / float(orig_w)
    sy_orig_to_log = log_h / float(orig_h)
    lx0 = int(round(mon_x + x0 * sx_orig_to_log))
    ly0 = int(round(mon_y + y0 * sy_orig_to_log))
    lw = max(1, int(round(cw * sx_orig_to_log)))
    lh = max(1, int(round(ch * sy_orig_to_log)))

    transform = {
        "offset_x": lx0,
        "offset_y": ly0,
        "scale_x": round(lw / float(max(1, out_w)), 5),
        "scale_y": round(lh / float(max(1, out_h)), 5),
    }

    prep_ms = round((time.monotonic() - t0) * 1000.0, 1)
    return {
        "data_url": f"data:{chosen_mime};base64," + base64.b64encode(chosen_bytes).decode("ascii"),
        "mime": chosen_mime,
        "format": chosen_fmt,
        "bytes": len(chosen_bytes),
        "width": out_w,
        "height": out_h,
        "original_frame_size": [orig_w, orig_h],
        "crop_region_original_px": {"x": x0, "y": y0, "width": cw, "height": ch},
        "crop_region_logical": {"x": lx0, "y": ly0, "width": lw, "height": lh},
        "magnification": round(out_w / float(max(1, cw)), 2),
        "enhancement_applied": enhance_applied,
        "crop_to_logical_transform": transform,
        "prep_ms": prep_ms,
        # Internal-only PNG bytes for local OCR (never serialized to model)
        "_ocr_png": crop_png if len(crop_png) <= 4_000_000 else _encode_png(raw_crop, compress_level=3),
        "_ocr_alt_png": _prepare_ocr_variant(raw_crop),
    }


def _normalize_ocr_tokens(text: str) -> set[str]:
    return {t.casefold() for t in re.findall(r"[A-Za-z0-9ÇĞİÖŞÜçğıöşü]+", str(text or "")) if t}


def verify_crop_with_ocr(
    crop_png: bytes,
    *,
    alt_png: bytes | None = None,
    transform: dict[str, Any] | None = None,
    cross_check: bool = False,
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    """Run isolated RapidOCR + optional contrast/Tesseract cross-check on a magnified crop."""
    from .ocr import extract_text_from_png, run_tesseract_ocr

    t0 = time.monotonic()
    primary = extract_text_from_png(crop_png, timeout_s=timeout_s, return_details=True)
    backends_used: list[str] = []
    if primary.get("backend") and primary["backend"] != "none":
        backends_used.append(str(primary["backend"]))

    raw_items = list(primary.get("items") or [])
    primary_raw_text = str(primary.get("raw_text") or "").strip()
    scores = [float(it["score"]) for it in raw_items if isinstance(it, dict) and isinstance(it.get("score"), (int, float))]
    avg_conf = round(sum(scores) / len(scores), 3) if scores else (0.0 if not primary_raw_text else 0.75)

    # Map detected OCR bounding boxes to exact logical screen centers
    mapped_items: list[dict[str, Any]] = []
    tf = transform if isinstance(transform, dict) else {}
    ox = float(tf.get("offset_x", 0.0))
    oy = float(tf.get("offset_y", 0.0))
    sx = float(tf.get("scale_x", 1.0))
    sy = float(tf.get("scale_y", 1.0))
    for it in raw_items[:40]:
        if not isinstance(it, dict):
            continue
        entry: dict[str, Any] = {
            "text": str(it.get("text") or "")[:160],
            "confidence": round(float(it.get("score") or 0.0), 3),
        }
        box = it.get("box")
        if isinstance(box, list) and len(box) == 4 and all(isinstance(pt, (list, tuple)) and len(pt) >= 2 for pt in box):
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            lx = int(round(ox + ((min(xs) + max(xs)) * 0.5) * sx))
            ly = int(round(oy + ((min(ys) + max(ys)) * 0.5) * sy))
            entry["logical_center"] = {"x": lx, "y": ly}
        if entry["text"]:
            mapped_items.append(entry)

    # Complementary cross-check when requested OR when primary OCR is empty/low-confidence
    secondary_text = ""
    secondary_backend = ""
    need_secondary = bool(cross_check or (not primary_raw_text) or (avg_conf < 0.82))
    if need_secondary:
        probe_bytes = alt_png or crop_png
        # First try inverted/high-contrast variant via RapidOCR if primary was empty/low-conf
        if alt_png and (not primary_raw_text or avg_conf < 0.82):
            alt_res = extract_text_from_png(alt_png, timeout_s=min(6.0, timeout_s), return_details=True)
            alt_txt = str(alt_res.get("raw_text") or "").strip()
            if alt_txt:
                secondary_text = alt_txt
                secondary_backend = f"{alt_res.get('backend', 'ocr')}:contrast_variant"
                backends_used.append(secondary_backend)
        # Also run complementary independent Tesseract engine when explicitly cross-checking or still empty
        if cross_check or (not primary_raw_text and not secondary_text):
            tess_res = run_tesseract_ocr(probe_bytes, psm=6, timeout_s=min(5.0, timeout_s))
            t_txt = str(tess_res.get("raw_text") or "").strip()
            if not t_txt:
                tess_res7 = run_tesseract_ocr(probe_bytes, psm=7, timeout_s=min(4.0, timeout_s))
                t_txt = str(tess_res7.get("raw_text") or "").strip()
            if t_txt:
                if not secondary_text:
                    secondary_text = t_txt
                    secondary_backend = str(tess_res.get("backend") or "tesseract")
                else:
                    secondary_text = f"{secondary_text}\n[tesseract]: {t_txt}"
                backends_used.append(str(tess_res.get("backend") or "tesseract"))

    tok_a = _normalize_ocr_tokens(primary_raw_text)
    tok_b = _normalize_ocr_tokens(secondary_text)
    if tok_a and tok_b:
        overlap = len(tok_a & tok_b) / float(max(1, min(len(tok_a), len(tok_b))))
        agreement = "agreed" if overlap >= 0.7 else ("partial" if overlap >= 0.25 else "divergent")
    elif tok_a or tok_b:
        agreement = "single_source"
    else:
        agreement = "empty"

    combined_raw = primary_raw_text or secondary_text
    if primary_raw_text and secondary_text and secondary_text != primary_raw_text:
        combined_raw = f"{primary_raw_text}\n--- ek doğrulama ({secondary_backend}) ---\n{secondary_text}"

    wrapped = UntrustedContent.wrap(
        TrustBoundary.SCREEN_CONTENT,
        combined_raw,
        origin_label="ocr:region_inspection",
        max_chars=3000,
    )
    elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
    return {
        "ok": bool(combined_raw),
        "backend": backends_used[0] if backends_used else "none",
        "backends_used": list(dict.fromkeys(backends_used)),
        "agreement": agreement,
        "average_confidence": avg_conf,
        "items": mapped_items,
        "text": wrapped.text if combined_raw else "",
        "raw_preview": combined_raw[:600],
        "duration_ms": elapsed_ms,
    }


def _visual_sample(raw: bytes, region=None, logical_size=None):
    with Image.open(io.BytesIO(raw)) as frame:
        if region is not None:
            x, y, w, h = region
            width, height = logical_size
            sx, sy = frame.width / width, frame.height / height
            box = (round(x*sx), round(y*sy), round((x+w)*sx), round((y+h)*sy))
            return frame.crop(box).convert("L").resize((128, 72), Image.Resampling.BILINEAR)
        return frame.convert("L").resize((128, 72), Image.Resampling.BILINEAR)


def visual_comparator(raw_a: bytes, *, region=None, logical_size=None):
    """Decode the authorized reference only once for this wait. No global frame cache."""
    try:
        reference = _visual_sample(raw_a, region, logical_size)
    except Exception:
        return lambda _: -1.0

    def compare(raw_b: bytes) -> float:
        try:
            diff = ImageChops.difference(reference, _visual_sample(raw_b, region, logical_size)).tobytes()
            return round(sum(diff) / float(max(1, len(diff))), 2)
        except Exception:
            return -1.0

    return compare


def frames_visual_diff(raw_a: bytes, raw_b: bytes) -> float:
    """Mean absolute pixel delta [0..255] between two raw frames."""
    return visual_comparator(raw_a)(raw_b)


def detect_changed_bbox(
    raw_a: bytes,
    raw_b: bytes,
    *,
    threshold: int = 18,
    pad_px: int = 24,
    anchor_xy: tuple[int, int] | None = None,
    logical_size: tuple[int, int] | None = None,
    max_radius_px: int = 560,
    min_changed_px: int = 40,
) -> dict[str, Any]:
    """Detect the full-resolution bounding box of visual changes (e.g. hover tooltips/popovers).

    Optionally constrains search to a generous neighborhood around `anchor_xy` so unrelated
    background animations or taskbar clocks on the far side of the screen do not bloat the crop.
    """
    try:
        with Image.open(io.BytesIO(raw_a)) as img_a, Image.open(io.BytesIO(raw_b)) as img_b:
            orig_w, orig_h = img_b.size
            if img_a.size != (orig_w, orig_h) or orig_w < 32 or orig_h < 32:
                return {"changed": False}
            dw, dh = min(480, orig_w), min(270, orig_h)
            la = img_a.convert("L").resize((dw, dh), Image.Resampling.BILINEAR)
            lb = img_b.convert("L").resize((dw, dh), Image.Resampling.BILINEAR)
        diff = ImageChops.difference(la, lb)
        mask = diff.point(lambda p: 255 if p >= threshold else 0)

        sx = orig_w / float(dw)
        sy = orig_h / float(dh)
        search_box = (0, 0, dw, dh)
        if anchor_xy is not None:
            ax, ay = anchor_xy
            if logical_size and min(logical_size) > 0:
                ax *= orig_w / logical_size[0]
                ay *= orig_h / logical_size[1]
            rx = max(60, int(round(max_radius_px / sx)))
            ry = max(60, int(round(max_radius_px / sy)))
            cx = int(round(ax / sx))
            cy = int(round(ay / sy))
            search_box = (
                max(0, cx - rx),
                max(0, cy - ry),
                min(dw, cx + rx),
                min(dh, cy + ry),
            )
            sub = mask.crop(search_box)
            bb = sub.getbbox()
            if bb is None:
                return {"changed": False}
            # Count changed pixels inside the neighborhood
            changed_small = sum(1 for v in sub.tobytes() if v)
            est_full_changed = int(round(changed_small * sx * sy))
            if est_full_changed < min_changed_px:
                return {"changed": False}
            bx0 = bb[0] + search_box[0]
            by0 = bb[1] + search_box[1]
            bx1 = bb[2] + search_box[0]
            by1 = bb[3] + search_box[1]
        else:
            bb = mask.getbbox()
            if bb is None:
                return {"changed": False}
            changed_small = sum(1 for v in mask.tobytes() if v)
            est_full_changed = int(round(changed_small * sx * sy))
            if est_full_changed < min_changed_px:
                return {"changed": False}
            bx0, by0, bx1, by1 = bb

        x0 = max(0, int(round(bx0 * sx)) - pad_px)
        y0 = max(0, int(round(by0 * sy)) - pad_px)
        x1 = min(orig_w, int(round(bx1 * sx)) + pad_px)
        y1 = min(orig_h, int(round(by1 * sy)) + pad_px)
        w = max(1, x1 - x0)
        h = max(1, y1 - y0)
        return {
            "changed": True,
            "x": x0,
            "y": y0,
            "width": w,
            "height": h,
            "changed_pixels_est": est_full_changed,
            "original_size": [orig_w, orig_h],
        }
    except Exception:
        return {"changed": False}


def analyze_frame_health(
    raw_bytes: bytes,
    *,
    window_bounds: dict[str, Any] | None = None,
    logical_size: tuple[int, int] | list[int] | None = None,
    monitor_pos: tuple[int, int] | list[int] = (0, 0),
) -> dict[str, Any]:
    """Inspect a captured frame (or focused window crop) to detect black/blank/unrendered surfaces."""
    try:
        img = _open_sanitized_rgb(raw_bytes)
        orig_w, orig_h = img.size
        crop = img
        region = "full_screen"
        if isinstance(window_bounds, dict):
            bw = int(window_bounds.get("width") or window_bounds.get("w") or 0)
            bh = int(window_bounds.get("height") or window_bounds.get("h") or 0)
            bx = int(window_bounds.get("x") or 0)
            by = int(window_bounds.get("y") or 0)
            if bw >= 80 and bh >= 80:
                mx, my = int(monitor_pos[0]), int(monitor_pos[1])
                lw = int(logical_size[0]) if (logical_size and len(logical_size) == 2 and logical_size[0] > 0) else orig_w
                lh = int(logical_size[1]) if (logical_size and len(logical_size) == 2 and logical_size[1] > 0) else orig_h
                sx = orig_w / max(1, lw)
                sy = orig_h / max(1, lh)
                # Trim 10% border to ignore window titlebars/borders when detecting a black inner viewport
                inset_x = min(36, max(6, int(bw * 0.08)))
                inset_y = min(48, max(28, int(bh * 0.10)))
                x0 = max(0, min(orig_w - 1, int(round((bx - mx + inset_x) * sx))))
                y0 = max(0, min(orig_h - 1, int(round((by - my + inset_y) * sy))))
                x1 = max(x0 + 1, min(orig_w, int(round((bx - mx + bw - inset_x) * sx))))
                y1 = max(y0 + 1, min(orig_h, int(round((by - my + bh - inset_y) * sy))))
                if (x1 - x0) >= 48 and (y1 - y0) >= 48:
                    crop = img.crop((x0, y0, x1, y1))
                    region = "focused_window"
        small = crop.convert("L").resize((96, 60), Image.Resampling.BILINEAR)
        px = list(small.tobytes())
        n = max(1, len(px))
        mean_luma = sum(px) / n
        var = sum((v - mean_luma) ** 2 for v in px) / n
        std_luma = var ** 0.5
        dark_ratio = sum(1 for v in px if v <= 16) / n
        issue = ""
        if dark_ratio >= 0.94 and std_luma < 3.5:
            issue = "all_black_view"
        elif std_luma < 2.2:
            issue = "blank_uniform_view"
        return {
            "healthy": not bool(issue),
            "issue": issue,
            "region": region,
            "mean_luma": round(mean_luma, 1),
            "luma_std": round(std_luma, 2),
            "dark_ratio": round(dark_ratio, 3),
            "crop_size": [crop.width, crop.height],
        }
    except Exception:
        return {"healthy": True, "issue": "", "region": "unknown"}
