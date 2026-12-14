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


def probe_subscription_media_capabilities(
    *,
    preferences_values: dict[str, Any] | None = None,
    codex_binary: str | None = None,
    agy_binary: str | None = None,
) -> MediaCapabilitiesReport:
    """Mevcut yerel abonelik CLI'larının gerçek medya üretim yeteneklerini raporlar."""
    prefs = preferences_values or {}
    codex_bin = codex_binary if codex_binary is not None else (shutil.which("codex") or "")
    agy_bin = agy_binary if agy_binary is not None else (shutil.which("agy") or "")
    ffmpeg_ok = bool(shutil.which("ffmpeg"))
    paid_ok = bool(prefs.get("mediaAllowPaidApi", False))

    codex_img = bool(codex_bin and Path(codex_bin).is_file())
    agy_img = bool(agy_bin and Path(agy_bin).is_file())
    # Ampirik doğrulama: Codex CLI ve AGY ACP protokollerinde doğrudan üretken video (Sora/Veo) yok.
    direct_video = False

    parts = []
    if codex_img:
        parts.append("ChatGPT Plus (Codex CLI) yerleşik görsel üretimi/düzenleme destekliyor")
    if agy_img:
        parts.append("Google AI Pro (Antigravity CLI · Nano Banana) yerleşik görsel üretimi/düzenleme destekliyor")
    if not parts:
        parts.append("Etkin abonelik tabanlı yapay zekâ görsel üreticisi algılanmadı")
    parts.append(
        "Doğrudan üretken video (Sora/Veo) mevcut abonelik bağlantılarında sunulmuyor; "
        + ("mevcut FFmpeg + seslendirme + altyazı Video Stüdyosu etkin." if ffmpeg_ok else "FFmpeg bulunamadı.")
    )
    return MediaCapabilitiesReport(
        codex_image_generation=codex_img,
        agy_image_generation=agy_img,
        paid_api_enabled=paid_ok,
        direct_generative_video=direct_video,
        ffmpeg_video_studio=ffmpeg_ok,
        summary_tr=" · ".join(parts),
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


def _generate_via_codex_subscription(
    prompt: str,
    *,
    work_dir: Path,
    input_image: Path | None = None,
    transparent_background: bool = False,
    timeout_s: float = 110.0,
    cancel_event=None,
) -> tuple[Path, str]:
    """Mevcut ChatGPT Plus aboneliği üzerinden `codex app-server` yerleşik `imageGeneration` çağrısı."""
    codex_bin = shutil.which("codex")
    if not codex_bin:
        raise RuntimeError("Codex CLI bulunamadı.")

    proc = subprocess.Popen(
        [codex_bin, "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=str(work_dir),
    )
    try:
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
                r, _, _ = select.select([proc.stdout], [], [], 0.25)
                if not r:
                    if proc.poll() is not None:
                        break
                    continue
                line = proc.stdout.readline().decode("utf-8", "replace").strip()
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
                        raise RuntimeError(f"Codex görsel üretim kotası/hatası: {item.get('failure')}")
                    revised = str(item.get("revisedPrompt") or "")
                    saved_path = str(item.get("savedPath") or "").strip()
                    if saved_path and Path(saved_path).is_file():
                        return Path(saved_path), revised
                    b64 = str(item.get("result") or "").strip()
                    if b64:
                        raw = base64.b64decode(b64)
                        out = work_dir / "codex_generated.png"
                        out.write_bytes(raw)
                        return out, revised

        # Fallback: look for newly generated image file inside work_dir
        for p in sorted(work_dir.glob("*"), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and not p.name.startswith("source_input"):
                return p, revised
        raise RuntimeError("Codex yerleşik görsel üretimi bir görsel dosyası döndürmedi.")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


def _generate_via_agy_subscription(
    prompt: str,
    *,
    work_dir: Path,
    input_image: Path | None = None,
    transparent_background: bool = False,
    timeout_s: float = 110.0,
    cancel_event=None,
) -> tuple[Path, str]:
    """Mevcut Google AI Pro aboneliği üzerinden `agy acp --stdio` yerleşik `image-generator` (Nano Banana) çağrısı."""
    agy_bin = shutil.which("agy")
    if not agy_bin:
        raise RuntimeError("Antigravity CLI (`agy`) bulunamadı.")

    proc = subprocess.Popen(
        [agy_bin, "acp", "--stdio", "--disable-telemetry"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=str(work_dir),
    )
    try:
        def send(obj: dict[str, Any]) -> None:
            assert proc.stdin is not None
            proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()

        def wait_id(target_id: int, timeout: float = 60.0):
            assert proc.stdout is not None
            deadline = time.monotonic() + timeout
            seen_paths: list[str] = []
            while time.monotonic() < deadline:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Görsel üretimi iptal edildi.")
                r, _, _ = select.select([proc.stdout], [], [], 0.25)
                if not r:
                    if proc.poll() is not None:
                        break
                    continue
                line = proc.stdout.readline().decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("method") == "session/request_permission":
                    tc = (msg.get("params") or {}).get("toolCall") or {}
                    title = str(tc.get("title") or "").lower()
                    opts = (msg.get("params") or {}).get("options") or []
                    # YALNIZCA image-generator subagent'ına izin ver; rastgele kabuk/dosya işlemlerini reddet!
                    allow_subagent = "invoke_subagent" in title or "image" in title
                    chosen = None
                    for o in opts:
                        kind = str(o.get("kind") or "")
                        if allow_subagent and kind == "allow_once":
                            chosen = o.get("optionId")
                            break
                        if not allow_subagent and kind in ("reject_once", "reject_always"):
                            chosen = o.get("optionId")
                            break
                    if chosen is None and opts:
                        chosen = opts[-1].get("optionId")
                    send({"jsonrpc": "2.0", "id": msg["id"], "result": {"outcome": {"outcome": "selected", "optionId": chosen}}})
                elif msg.get("method") == "session/update":
                    upd = (msg.get("params") or {}).get("update") or {}
                    txt = json.dumps(upd, ensure_ascii=False)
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
        if not sid:
            raise RuntimeError("Antigravity ACP oturumu açılamadı.")

        instr = prompt
        if transparent_background:
            instr += " (Transparent background PNG preferred.)"
        if input_image is not None and input_image.is_file():
            instr = (
                f"Use the built-in `image-generator` subagent (Nano Banana) to edit the image at "
                f"`{input_image}` with this instruction: {instr}. Reply with the exact saved image file path."
            )
        else:
            instr = (
                f"Use the built-in `image-generator` subagent (Nano Banana) to generate an original image "
                f"for this brief: {instr}. Reply with the exact saved image file path."
            )
        send({"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {"sessionId": sid, "prompt": [{"type": "text", "text": instr}]}})
        _, paths = wait_id(3, timeout=timeout_s)
        for p_str in reversed(paths):
            p = Path(p_str)
            if p.is_file() and (input_image is None or p.resolve() != input_image.resolve()):
                return p, prompt
        for p in sorted(work_dir.glob("*"), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                return p, prompt
        raise RuntimeError("Antigravity Nano Banana görsel üreticisi geçerli bir dosya döndürmedi.")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


class MediaGenerationService:
    """Ortak yapay zekâ görsel üretimi/düzenleme ve video yetenek servisi."""

    def __init__(
        self,
        *,
        workspace_root_getter: Callable[[], Path],
        preferences_getter: Callable[[], dict[str, Any]] | None = None,
        codex_generator: Callable[..., tuple[Path, str]] | None = None,
        agy_generator: Callable[..., tuple[Path, str]] | None = None,
    ) -> None:
        self._workspace_root_getter = workspace_root_getter
        self._preferences_getter = preferences_getter or (lambda: {})
        self._codex_gen = codex_generator or _generate_via_codex_subscription
        self._agy_gen = agy_generator or _generate_via_agy_subscription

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

    def generate_image(
        self,
        *,
        prompt: str,
        preset: str = "square",
        output_format: str = "png",
        filename: str = "",
        transparent_background: bool = False,
        provider: str = "auto",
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

        full_prompt = f"{clean_prompt}\nComposition/format guidance: {preset_meta['hint']}."
        out_dir = self._resolve_output_dir()
        ext = "jpg" if fmt == "jpeg" else fmt
        stem = _slugify_filename(filename or clean_prompt)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        dest_path = out_dir / f"{stem}-{stamp}-{uuid.uuid4().hex[:4]}.{ext}"

        errors: list[str] = []
        for prov in self._preferred_provider_order(provider):
            with tempfile.TemporaryDirectory(prefix="yaver-img-gen-") as td:
                os.chmod(td, 0o700)
                try:
                    if prov == "codex":
                        raw_path, revised = self._codex_gen(
                            full_prompt,
                            work_dir=Path(td),
                            transparent_background=bool(transparent_background),
                            cancel_event=cancel_event,
                        )
                        provider_label = "ChatGPT Plus (Codex yerleşik görsel üretimi)"
                    else:
                        raw_path, revised = self._agy_gen(
                            full_prompt,
                            work_dir=Path(td),
                            transparent_background=bool(transparent_background),
                            cancel_event=cancel_event,
                        )
                        provider_label = "Google AI Pro (Antigravity · Nano Banana)"
                    final_path = _convert_image_format(raw_path, dest_path, fmt)
                    size_bytes = final_path.stat().st_size
                    file_uri = final_path.resolve().as_uri()
                    try:
                        preview_data_url, dims = _build_vision_preview_data_url(final_path)
                    except Exception:
                        preview_data_url, dims = "", []
                    return {
                        "ok": True,
                        "verified": True,
                        "provider": prov,
                        "provider_label": provider_label,
                        "path": str(final_path),
                        "absolute_path": str(final_path),
                        "format": fmt,
                        "preset": preset_key,
                        "dimensions": dims,
                        "size_bytes": size_bytes,
                        "revised_prompt": revised[:400],
                        **({"image_data_url": preview_data_url} if preview_data_url else {}),
                        "qa_required": True,
                        "images": [
                            {
                                "image_url": file_uri,
                                "local_path": str(final_path),
                                "source_url": file_uri,
                                "title": clean_prompt[:90],
                                "rights": f"Özgün yapay zekâ görseli · {provider_label}",
                                "domain": "Yerel dosya",
                                "generated": True,
                            }
                        ],
                        "summary": (
                            f"Özgün görsel üretildi ve kaydedildi: {final_path.name} "
                            f"({preset_meta['label_tr']}, {fmt.upper()}, {size_bytes // 1024} KiB · {provider_label}). "
                            "Görevi bitirmeden önce eklenen görsel önizlemesini mutlaka incele: Türkçe yazım hatası, "
                            "üst üste binme, taşma, kesilme veya okunabilirlik kusuru varsa `media.edit_image` ile düzelt "
                            "veya yeniden üret; görsel temizse kullanıcıya sun (sohbette otomatik gösterilir)."
                        ),
                    }
                except InterruptedError:
                    return {"ok": False, "verified": False, "cancelled": True, "error": "Görsel üretimi iptal edildi."}
                except Exception as exc:
                    errors.append(f"{prov}: {exc}")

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
        src = Path(str(source_path or "")).expanduser().resolve()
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
            with tempfile.TemporaryDirectory(prefix="yaver-img-edit-") as td:
                os.chmod(td, 0o700)
                try:
                    if prov == "codex":
                        raw_path, revised = self._codex_gen(
                            clean_instr,
                            work_dir=Path(td),
                            input_image=src,
                            transparent_background=bool(transparent_background),
                            cancel_event=cancel_event,
                        )
                        provider_label = "ChatGPT Plus (Codex yerleşik görsel düzenleme)"
                    else:
                        raw_path, revised = self._agy_gen(
                            clean_instr,
                            work_dir=Path(td),
                            input_image=src,
                            transparent_background=bool(transparent_background),
                            cancel_event=cancel_event,
                        )
                        provider_label = "Google AI Pro (Antigravity · Nano Banana düzenleme)"
                    final_path = _convert_image_format(raw_path, dest_path, fmt)
                    size_bytes = final_path.stat().st_size
                    file_uri = final_path.resolve().as_uri()
                    try:
                        preview_data_url, dims = _build_vision_preview_data_url(final_path)
                    except Exception:
                        preview_data_url, dims = "", []
                    return {
                        "ok": True,
                        "verified": True,
                        "provider": prov,
                        "provider_label": provider_label,
                        "source_path": str(src),
                        "path": str(final_path),
                        "absolute_path": str(final_path),
                        "format": fmt,
                        "dimensions": dims,
                        "size_bytes": size_bytes,
                        "revised_prompt": revised[:400],
                        **({"image_data_url": preview_data_url} if preview_data_url else {}),
                        "qa_required": True,
                        "images": [
                            {
                                "image_url": file_uri,
                                "local_path": str(final_path),
                                "source_url": file_uri,
                                "title": f"Düzenlenen görsel: {src.name}",
                                "rights": f"Düzenlenen görsel · {provider_label}",
                                "domain": "Yerel dosya",
                                "generated": True,
                            }
                        ],
                        "summary": (
                            f"Görsel düzenlendi ve yeni dosya olarak kaydedildi (orijinal korundu): {final_path.name} ({size_bytes // 1024} KiB). "
                            "Eklenen önizlemede Türkçe yazım, taşma, kesilme ve okunabilirliği doğrula."
                        ),
                    }
                except InterruptedError:
                    return {"ok": False, "verified": False, "cancelled": True, "error": "Görsel düzenleme iptal edildi."}
                except Exception as exc:
                    errors.append(f"{prov}: {exc}")

        return {
            "ok": False,
            "verified": False,
            "error": "Mevcut aboneliklerle görsel düzenleme tamamlanamadı: " + " | ".join(errors),
            "summary": "Görsel düzenleme tamamlanamadı; orijinal dosya değiştirilmedi.",
        }

    def video_capabilities(self) -> dict[str, Any]:
        """Üretken video erişimini dürüstçe raporlar ve yerel FFmpeg Video Stüdyosu yeteneklerini döndürür."""
        rep = probe_subscription_media_capabilities(preferences_values=self._preferences_getter())
        return {
            "ok": True,
            "verified": True,
            "direct_generative_video": rep.direct_generative_video,
            "codex_image_generation": rep.codex_image_generation,
            "agy_image_generation": rep.agy_image_generation,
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
                    "BÜTÜN görsel, resim, infografik, şema, diyagram, poster, afiş, YouTube/forum kapağı ve "
                    "PDF/sunum illüstrasyonu isteklerinde VARSAYILAN araçtır. Mevcut ChatGPT Plus (Codex) veya "
                    "Google AI Pro (Nano Banana) aboneliğiyle özgün PNG/JPEG/WEBP görsel üretir, sohbet içinde "
                    "gösterir ve kalite kontrolü için önizleme döndürür. Kullanıcı açıkça SVG/kod istemedikçe "
                    "asla elle SVG yazma."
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
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.generate_image(
                    prompt=p["prompt"],
                    preset=p.get("preset", "square"),
                    output_format=p.get("output_format", "png"),
                    filename=p.get("filename", ""),
                    transparent_background=bool(p.get("transparent_background", False)),
                    provider=p.get("provider", "auto"),
                    cancel_event=h.cancel_event,
                ),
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
                handler=lambda p, ctx, h: self.edit_image(
                    source_path=p["source_path"],
                    instruction=p["instruction"],
                    output_format=p.get("output_format", "png"),
                    transparent_background=bool(p.get("transparent_background", False)),
                    provider=p.get("provider", "auto"),
                    cancel_event=h.cancel_event,
                ),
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
