"""Zero-LLM Deterministic Local Fast Paths for High-Speed Computer Use.

Handles strictly unambiguous, single-intent desktop inspection and safe local
controls directly through Yaver's verified KWin/AT-SPI/KDE D-Bus/Portal
adapters in <150 ms with ZERO model calls and ZERO vision token overhead.

Safety & Scope Invariants:
- Read-only queries (`list_windows`, `focused_window`, `kde_inspect`) work in
  both Advice and Root modes without touching any system setting.
- Mutating local desktop actions (`app_launch`, `app_focus`, `app_close`,
  `portal_scroll`) run ONLY in Root mode (Tam Yetki) and preserve every
  existing Yaver guard (installed desktop entry trust, unsaved-work guard,
  multi-window ambiguity guard, sensitive-window guard, single input lease).
- Compound, ambiguous, research, or multi-step requests ALWAYS return None
  so the active AI provider handles them with full reasoning.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
import time
from typing import Any

from ..memory_store import fold


@dataclass(frozen=True)
class DesktopFastPathRoute:
    kind: str  # "list_windows" | "focused_window" | "kde_inspect" | "app_launch" | "app_focus" | "app_close" | "portal_scroll"
    target: str = ""
    params: dict[str, Any] | None = None
    include_windows: bool = False


_COMPOUND_RE = re.compile(
    r"\b(?:sonra|ardindan|sonrasinda|ardinca|sirayla|tek tek|adim adim|"
    r"yaz\b|yazar misin|yazsana|ara\b|arastir\w*|indir\w*|kur\b|kaldir\b|sil\b|"
    r"degistir\w*|ayarla\w*|duzenle\w*|yayinla\w*|paylas\w*|gonder\w*|tikla\w*|kaydet\w*)\b"
)

_NO_CHANGE_RE = re.compile(
    r"\b(?:degistirmeden|dokunmadan|salt\s+okunur|sadece\s+(?:incele|bak|goster|listele|ozetle))\b"
)

_WINDOWS_LIST_RE = re.compile(
    r"^(?:yaver\s+)?(?:su\s+an\s+|suanda\s+|mevcut\s+|bilgisayarda\s+)?"
    r"(?:acik\s+(?:olan\s+)?(?:pencereler\w*|uygulamalar\w*)|hangi\s+pencere\w*\s+acik|pencere\s+listesi\w*)"
    r"(?:\s+(?:neler\w*|hangileri|listele\w*|goster\w*|soyle\w*))?$"
)

_FOCUSED_WINDOW_RE = re.compile(
    r"^(?:yaver\s+)?(?:su\s+an\s+|suanda\s+)?(?:aktif|odaktaki|ondeki|on\s+plandaki)\s+pencere\w*"
    r"(?:\s+(?:ne\w*|hangisi|goster\w*|soyle\w*|kim))?$"
)

_KDE_INSPECT_HINT_RE = re.compile(r"\bkde\b|\bplasma\b")
_KDE_READ_CUE_RE = re.compile(
    r"\b(?:tema\w*|panel\w*|yapilandirma\w*|duzen\w*|masaustu\w*|durum\w*|ayar\w*)\b"
)
_KDE_INSPECT_VERB_RE = re.compile(
    r"\b(?:incele\w*|goster\w*|ozet\w*|listele\w*|kontrol\s+et|bak\b|nedir|neler)\b"
)
_KDE_MUTATION_RE = re.compile(
    r"\b(?:degistir\b|uygula\b|ekle\b|kaldir\b|sil\b|kur\b|yap\b|eski\s+haline|geri\s+al|widget\s+kur)\b"
)

_SCROLL_RE = re.compile(
    r"^(?:yaver\s+)?(?:sayfayi\s+|ekrani\s+)?(?:biraz\s+|hizli\s+|daha\s+)?(asagi|yukari|sola|saga)\s+kaydir\w*$"
)

# Simple single-app imperative: "<app> aç" / "<app>'ı kapat" / "<app> öne getir"
_SIMPLE_APP_ACTION_RE = re.compile(
    r"^(?:yaver\s+)?(?P<target>[a-z0-9][a-z0-9\s._\-+']{1,36}?)\s+"
    r"(?P<verb>ac|acar\s+misin|acsana|baslat|calistir|kapat|kapatsana|kapatir\s+misin|one\s+getir|odakla)$"
)

_TURKISH_ACCUSATIVE_SUFFIX_RE = re.compile(
    r"(?:'(?:yi|yı|yu|yü|i|ı|u|ü|ni|nı|nu|nü)|(?<=[^aeiou])(?:yi|yı|yu|yü))$"
)

_NON_APP_TARGETS = frozenset({
    "ekran", "ekrani", "ekran paylasimi", "ekran paylasimini", "mikrofon", "mikrofonu",
    "ses", "sesi", "sesli", "konu", "konuyu", "dosya", "dosyayi", "klasor", "klasoru",
    "sekme", "sekmeyi", "pencere", "pencereyi", "tarayici", "site", "sayfa", "sayfayi",
    "link", "linki", "baglanti", "baglantiyi", "gorev", "gorevi", "islem", "islemi",
    "bilgisayar", "bilgisayari", "sistem", "sistemi", "ayar", "ayarlari", "menu", "menuyu",
    "hafiza", "hafizayi", "tam yetki", "tam yetkiyi", "oneri", "oneri modunu",
})


def _clean_app_target(raw_target: str) -> str:
    t = raw_target.strip().strip("'\"`")
    t = re.sub(r"\s+(?:uygulamasini|uygulamasi|programini|programi|penceresini|penceresi)$", "", t).strip()
    t = _TURKISH_ACCUSATIVE_SUFFIX_RE.sub("", t).strip()
    if "'" in t:
        t = t.split("'", 1)[0].strip()
    return t


def classify_desktop_fast_path(
    text: str,
    *,
    mode_is_root: bool = False,
    desktop_control_active: bool = False,
) -> DesktopFastPathRoute | None:
    """Return a deterministic zero-LLM route if strictly unambiguous and safe, else None."""
    if not text or not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or len(raw) > 260 or raw.startswith("/"):
        return None
    if "http://" in raw or "https://" in raw:
        return None

    q = fold(raw).replace("’", "'").strip(" ?!.,;")
    if not q:
        return None

    # 1. Read-only open window list (Advice & Root, 0-LLM)
    if _WINDOWS_LIST_RE.match(q):
        return DesktopFastPathRoute(kind="list_windows")

    # 2. Read-only focused window query (Advice & Root, 0-LLM)
    if _FOCUSED_WINDOW_RE.match(q):
        return DesktopFastPathRoute(kind="focused_window")

    # 3. Read-only KDE desktop inspection (Advice & Root, 0-LLM)
    if (
        _KDE_INSPECT_HINT_RE.search(q)
        and _KDE_READ_CUE_RE.search(q)
        and _KDE_INSPECT_VERB_RE.search(q)
        and (not _KDE_MUTATION_RE.search(q) or _NO_CHANGE_RE.search(q))
        and not re.search(r"\b(?:magaza|store|indir|kurulum|nasil\s+yapilir|karsilastir|haber|arastir)\b", q)
    ):
        inc_win = bool(re.search(r"\bpencere\w*\b", q))
        return DesktopFastPathRoute(kind="kde_inspect", include_windows=inc_win)

    # 4. Active portal quick scroll (Root + active desktop control only)
    if mode_is_root and desktop_control_active:
        ms = _SCROLL_RE.match(q)
        if ms:
            dir_map = {"asagi": "down", "yukari": "up", "sola": "left", "saga": "right"}
            intensity = "small" if "biraz" in q else ("fast" if "hizli" in q else "normal")
            return DesktopFastPathRoute(
                kind="portal_scroll",
                params={"direction": dir_map[ms.group(1)], "intensity": intensity},
            )

    # 5. Deterministic single-app open / focus / close (Root only, <= 6 words, no compound clause)
    if mode_is_root and len(q.split()) <= 6 and "," not in raw and ";" not in raw and not _COMPOUND_RE.search(q):
        m = _SIMPLE_APP_ACTION_RE.match(q)
        if m:
            target = _clean_app_target(m.group("target"))
            verb = m.group("verb")
            if target and target not in _NON_APP_TARGETS and len(target) >= 2:
                if verb.startswith(("ac", "baslat", "calistir")):
                    return DesktopFastPathRoute(kind="app_launch", target=target)
                if verb.startswith("kapat"):
                    return DesktopFastPathRoute(kind="app_close", target=target)
                if verb in ("one getir", "odakla"):
                    return DesktopFastPathRoute(kind="app_focus", target=target)

    return None


def execute_desktop_fast_path(
    route: DesktopFastPathRoute,
    agent_service: Any,
) -> tuple[str, str, dict[str, Any]] | None:
    """Execute a classified desktop fast path with zero LLM calls.

    Returns (full_markdown_tr, concise_spoken_tr, meta) or None to fall back to AI provider.
    """
    t0 = time.monotonic()
    desktop = getattr(agent_service, "desktop", None)
    backend = getattr(desktop, "desktop_backend", None) if desktop is not None else None
    kde = getattr(agent_service, "kde_personalize", None)

    if route.kind == "list_windows" and backend is not None:
        res = backend.list_windows()
        if not isinstance(res, dict) or not res.get("ok"):
            return None
        wins = [w for w in (res.get("windows") or []) if isinstance(w, dict) and not w.get("hidden")]
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
        if not wins:
            msg = "Şu anda görünür açık pencere bulunmuyor."
            return msg, msg, {"capability": "desktop.list_windows", "elapsed_ms": elapsed_ms, "fast_path": True}
        lines = [f"Şu anda **{len(wins)} açık pencere** bulunuyor:"]
        spoken_names: list[str] = []
        for w in wins[:15]:
            title = str(w.get("title") or "").strip()
            app_id = str(w.get("app_id") or w.get("wm_class") or "").strip()
            tag = " *(odakta)*" if w.get("focused") else ""
            label = f"{title} (`{app_id}`)" if title and app_id and title.casefold() != app_id.casefold() else (title or app_id or "Pencere")
            lines.append(f"- {label}{tag}")
            spoken_names.append((title or app_id or "pencere")[:40])
        spoken = f"Şu anda {len(wins)} pencere açık: " + ", ".join(spoken_names[:4]) + ("." if len(wins) <= 4 else " ve diğerleri.")
        return "\n".join(lines), spoken, {"capability": "desktop.list_windows", "elapsed_ms": elapsed_ms, "fast_path": True}

    if route.kind == "focused_window" and backend is not None:
        res = backend.focused_window(fresh=True)
        if not isinstance(res, dict) or not res.get("ok"):
            return None
        w = res.get("window") or {}
        title = str(w.get("title") or "").strip()
        app_id = str(w.get("app_id") or w.get("wm_class") or "").strip()
        pid = w.get("pid")
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
        full = f"Odaktaki aktif pencere: **{title or app_id}** (`{app_id}`, PID {pid})."
        spoken = f"Şu anda {title or app_id} penceresi odakta."
        return full, spoken, {"capability": "desktop.focused_window", "elapsed_ms": elapsed_ms, "fast_path": True}

    if route.kind == "kde_inspect" and kde is not None:
        insp = kde.inspect_desktop()
        if not isinstance(insp, dict) or not insp.get("ok"):
            return None
        wins_data = None
        if route.include_windows and backend is not None:
            lw = backend.list_windows()
            if isinstance(lw, dict) and lw.get("ok"):
                wins_data = [w for w in (lw.get("windows") or []) if isinstance(w, dict) and not w.get("hidden")]
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
        parts: list[str] = ["KDE Plasma masaüstü durumu salt okunur olarak incelendi (hiçbir ayar değiştirilmedi):"]
        summary_line = str(insp.get("summary") or "").strip()
        theme = insp.get("theme") if isinstance(insp.get("theme"), dict) else {}
        look = insp.get("look_and_feel") or theme.get("look_and_feel") or insp.get("lookAndFeel") or ""
        color = insp.get("color_scheme") or theme.get("color_scheme") or ""
        icons = insp.get("icon_theme") or theme.get("icon_theme") or ""
        cursor = insp.get("cursor_theme") or theme.get("cursor_theme") or ""
        plasma_style = insp.get("plasma_style") or theme.get("plasma_style") or ""
        anim = insp.get("animation_duration_factor")
        panels = insp.get("panels") if isinstance(insp.get("panels"), list) else []
        if any((look, color, icons, cursor, plasma_style)):
            parts.append("\n**Görünüm ve Tema**")
            if look:
                parts.append(f"- Genel tema: {look}")
            if color:
                parts.append(f"- Renk düzeni: {color}")
            if icons:
                parts.append(f"- Simge teması: {icons}")
            if cursor:
                parts.append(f"- İmleç teması: {cursor}")
            if plasma_style:
                parts.append(f"- Plasma stili: {plasma_style}")
            if anim is not None:
                parts.append(f"- Animasyon hız çarpanı: {anim}")
        elif summary_line:
            parts.append(f"\n{summary_line}")
        if panels:
            parts.append(f"\n**Panel Düzeni ({len(panels)} panel)**")
            for idx, p in enumerate(panels[:6], 1):
                if isinstance(p, dict):
                    loc = p.get("location") or p.get("edge") or "bilinmiyor"
                    h = p.get("height") or p.get("thickness") or ""
                    w_cnt = len(p.get("widgets") or []) if isinstance(p.get("widgets"), list) else p.get("widget_count", "")
                    parts.append(f"- Panel {idx}: konum={loc}" + (f", yükseklik={h}px" if h else "") + (f", {w_cnt} araç takımı" if w_cnt != "" else ""))
        if wins_data is not None:
            parts.append(f"\n**Açık Pencereler ({len(wins_data)})**")
            for w in wins_data[:12]:
                t = str(w.get("title") or w.get("app_id") or "Pencere")
                tag = " *(odakta)*" if w.get("focused") else ""
                parts.append(f"- {t}{tag}")
        full = "\n".join(parts)
        spoken = f"KDE Plasma masaüstü özeti hazır; {len(panels)} panel" + (f" ve {len(wins_data)} açık pencere" if wins_data is not None else "") + " doğrulandı."
        return full, spoken, {
            "capability": "kde.inspect_desktop",
            "capabilities": ["kde.inspect_desktop"] + (["desktop.list_windows"] if wins_data is not None else []),
            "elapsed_ms": elapsed_ms,
            "fast_path": True,
        }

    if route.kind == "portal_scroll" and backend is not None and route.params:
        res = backend.portal_scroll(
            direction=str(route.params.get("direction") or "down"),
            intensity=str(route.params.get("intensity") or "normal"),
        )
        if not isinstance(res, dict) or not res.get("ok"):
            return None
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
        summary = str(res.get("summary") or "Kaydırma tamamlandı.")
        spoken = "Aşağı kaydırıldı." if route.params.get("direction") == "down" else "Yukarı kaydırıldı."
        return summary, spoken, {"capability": "desktop.scroll", "elapsed_ms": elapsed_ms, "fast_path": True}

    if route.kind in ("app_launch", "app_focus", "app_close") and desktop is not None:
        # Resolve target against installed desktop entries first; if unknown/ambiguous, fall back to AI!
        try:
            target_info = desktop.resolve_app(route.target) if hasattr(desktop, "resolve_app") else None
        except Exception:
            target_info = None
        if not target_info:
            return None
        if route.kind == "app_launch":
            res = desktop.launch_app(route.target)
            cap = "desktop.launch_app"
        elif route.kind == "app_focus":
            res = desktop.focus_app(route.target)
            cap = "desktop.focus_app"
        else:
            res = desktop.close_app(route.target)
            cap = "desktop.close_app"
        if not isinstance(res, dict):
            return None
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
        summary = str(res.get("summary") or res.get("error") or "")
        if not summary:
            return None
        spoken = summary.split(".", 1)[0].strip() + "."
        return summary, spoken, {"capability": cap, "elapsed_ms": elapsed_ms, "fast_path": True, "ok": bool(res.get("ok"))}

    return None
