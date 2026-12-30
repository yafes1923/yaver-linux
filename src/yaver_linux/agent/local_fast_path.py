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
import os
import re
import time
from pathlib import Path
from typing import Any

from ..memory_store import fold
from ..security import PolicyError


@dataclass(frozen=True)
class DesktopFastPathRoute:
    kind: str  # "list_windows" | "focused_window" | "kde_inspect" | "desktop_status" | "app_launch" | "app_focus" | "app_close" | "portal_scroll" | "scroll_again" | "browser_key" | "open_place"
    target: str = ""
    params: dict[str, Any] | None = None
    include_windows: bool = False


_COMPOUND_RE = re.compile(
    r"\b(?:ve|veya|hem|ama|fakat|ancak|icin|once|sonra|ardindan|sonrasinda|ardinca|sirayla|tek tek|adim adim|"
    r"acip|kapatip|baslatip|yaz\b|yazar misin|yazsana|ara\b|arastir\w*|indir\w*|kur\b|kaldir\b|sil\b|"
    r"degistir\w*|ayarla\w*|duzenle\w*|yayinla\w*|paylas\w*|gonder\w*|tikla\w*|kaydet\w*|oku\w*)\b"
)

_NO_CHANGE_RE = re.compile(
    r"\b(?:degistirmeden|dokunmadan|salt\s+okunur|sadece\s+(?:incele|bak|goster|listele|ozetle))\b"
)

_WINDOWS_LIST_RE = re.compile(
    r"^(?:yaver\s+)?(?:lutfen\s+)?(?:su\s+an\s+|suanda\s+|mevcut\s+|bilgisayarda\s+|masaustunde\s+)?"
    r"(?:(?:acik|calisan)\s+(?:olan\s+)?(?:pencereler\w*|uygulamalar\w*)|"
    r"hangi\s+(?:pencere\w*|uygulama\w*)\s+acik|"
    r"pencere(?:leri|ler)?\s+(?:listele\w*|goster\w*|soyle\w*|listesi\w*)|"
    r"pencere\s+listesi\w*)"
    r"(?:\s+(?:neler\w*|hangileri|listele\w*|goster\w*|soyle\w*|var(?:\s+mi)?))?$"
)

_FOCUSED_WINDOW_RE = re.compile(
    r"^(?:yaver\s+)?(?:lutfen\s+)?(?:su\s+an\s+|suanda\s+)?"
    r"(?:(?:aktif|odaktaki|ondeki|on\s+plandaki)\s+(?:pencere\w*|uygulama\w*)|"
    r"hangi\s+(?:pencere|uygulama)\s+(?:odakta|onde|aktif|on\s+planda))"
    r"(?:\s+(?:ne\w*|hangisi|goster\w*|soyle\w*|kim|var))?$"
)

_DESKTOP_STATUS_RE = re.compile(
    r"^(?:yaver\s+)?(?:"
    r"ekran\s+paylasim\w*\s+(?:acik\s+mi|durum\w*(?:\s+ne\w*)?|aktif\s+mi)|"
    r"ekran\s+paylasiliyor\s+mu|"
    r"(?:masaustu|fiziksel|portal)\s+kontrol\w*\s+(?:acik\s+mi|durum\w*(?:\s+ne\w*)?|aktif\s+mi)|"
    r"(?:yaver\s+)?(?:hangi\s+modda(?:yiz)?|aktif\s+mod\w*(?:\s+ne\w*)?|tam\s+yetki\s+acik\s+mi)"
    r")$"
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

# A question about Plasma itself (releases, news, reasons, advice) is not a question about this desktop's settings.
_KDE_NOT_LOCAL_RE = re.compile(
    r"\b(?:surum\w*|yenilik\w*|degisiklik\w*|degismis\w*|degisen\w*|degisti|guncelleme\w*|duyuru\w*|kaynak\w*|"
    r"internet\w*|gelmis|gelen\w*|gelecek\w*|cikan\w*|cikti|neden|niye|nasil|oner\w*|tavsiye\w*|en\s+iyi|populer\w*|"
    r"magaza|store|indir|kurulum|karsilastir|haber\w*|arastir)\b"
)

_SCROLL_RE = re.compile(
    r"^(?:yaver\s+)?(?:sayfayi\s+|ekrani\s+)?(?:biraz\s+|hizli\s+|daha\s+)?(asagi|yukari|sola|saga)\s+kaydir\w*$"
)

# One spoken command, one key (idea: Freefall, MIT, instant.py). Only whole phrases match, and only a browser in
# front of the user takes them: the same keys mean other things elsewhere. "geri al" is not here, it may mean Yaver's own work.
_KEY_COMMANDS = tuple((re.compile(rf"^(?:yaver\s+)?(?:{rx})$"), key, done) for rx, key, done in (
    (r"(?:bir\s+)?sonraki\s+sekme(?:ye)?(?:\s+(?:gec|git))?", "ctrl+tab", "Sonraki sekmeye geçtim."),
    (r"(?:bir\s+)?onceki\s+sekme(?:ye)?(?:\s+(?:gec|git|don))?", "ctrl+shift+tab", "Önceki sekmeye geçtim."),
    (r"yeni\s+(?:bir\s+)?sekme(?:\s+ac)?", "ctrl+t", "Yeni sekme açtım."),
    (r"(?:sayfayi\s+)?(?:biraz\s+)?yakinlastir", "ctrl+plus", "Sayfayı yakınlaştırdım."),
    (r"(?:sayfayi\s+)?(?:biraz\s+)?uzaklastir", "ctrl+minus", "Sayfayı uzaklaştırdım."),
    (r"(?:onceki\s+sayfaya\s+(?:git|don)|geri\s+git)", "alt+left", "Önceki sayfaya döndüm."),
    (r"(?:sonraki\s+sayfaya\s+(?:git|gec)|ileri\s+git)", "alt+right", "Sonraki sayfaya geçtim."),
    (r"(?:bu\s+)?sayfayi\s+(?:yenile|tazele)", "f5", "Sayfayı yeniledim."),
    (r"(?:bir\s+)?sayfa\s+asagi(?:\s+(?:in|git|kaydir))?", "page_down", "Bir sayfa aşağı indim."),
    (r"(?:bir\s+)?sayfa\s+yukari(?:\s+(?:cik|git|kaydir))?", "page_up", "Bir sayfa yukarı çıktım."),
))
_SCROLL_AGAIN_RE = re.compile(r"^(?:yaver\s+)?biraz\s+daha(?:\s+(?P<dir>asagi|yukari))?(?:\s+(?:kaydir|in|cik))?$")
SCROLL_AGAIN_S = 15.0
_BROWSER_RE = re.compile(r"brave|firefox|chrom|vivaldi|opera|edge|librewolf|waterfox|falkon|zen", re.I)


def _screen(backend: Any, wait_s: float = 0.0):
    until = time.monotonic() + wait_s
    while (seen := backend._quick_screen_sig()[0]) is None and time.monotonic() < until:
        time.sleep(0.05)  # the screen stream sleeps when nobody reads it; its first frame takes a moment
    return seen


def _changed(backend: Any, before, wait_s: float = 0.8) -> bool | None:
    """Did the screen react? None: it could not be seen."""
    from ..actions.screen_watch import different

    until = time.monotonic() + wait_s
    while before is not None:
        now = _screen(backend)
        if now is None:
            return None
        if different(before, now):
            return True
        if time.monotonic() >= until:
            return False
        time.sleep(0.05)
    return None


def app_in_front(backend: Any) -> dict[str, Any]:
    """The window the user is looking at. Yaver's own window is skipped: they may have typed there."""
    rows = backend.list_windows(limit=40, internal=True).get("windows") or []

    def name(w):
        return str(w.get("app_id") or w.get("wm_class") or "")

    seen = [w for w in rows if not w.get("minimized") and not w.get("hidden") and w.get("pid") != os.getpid()
            and not re.search(r"yaver|plasmashell", name(w), re.I)]
    return next((w for w in seen if w.get("focused")), None) or max(seen, key=lambda w: w.get("stacking", -1), default={})


def _browser_in_front(backend: Any) -> dict[str, Any]:
    front = app_in_front(backend)
    return front if front.get("window_id") and _BROWSER_RE.search(str(front.get("app_id") or front.get("wm_class") or "")) else {}


# Simple single-app imperative: "<app> aç" / "<app>'ı kapat" / "<app> öne getir"
_SIMPLE_APP_ACTION_RE = re.compile(
    r"^(?:yaver\s+)?(?:lutfen\s+)?(?P<target>[a-z0-9][a-z0-9\s._\-+']{1,36}?)\s+"
    r"(?P<verb>ac|acar\s+misin|acabilir\s+misin|acsana|baslat|baslatir\s+misin|baslatabilir\s+misin|"
    r"calistir|calistirir\s+misin|kapat|kapatsana|kapatir\s+misin|kapatabilir\s+misin|"
    r"one\s+getir|one\s+getirir\s+misin|one\s+getirebilir\s+misin|odakla|odaklar\s+misin)$"
)

_TURKISH_ACCUSATIVE_SUFFIX_RE = re.compile(
    r"(?:'(?:yi|yı|yu|yü|i|ı|u|ü|ni|nı|nu|nü)|(?<=[^aeiou])(?:yi|yı|yu|yü))$"
)

_NON_APP_TARGETS = frozenset({
    "ekran", "ekrani", "ekran paylasimi", "ekran paylasimini", "mikrofon", "mikrofonu",
    "ses", "sesi", "sesli", "konu", "konuyu", "dosya", "dosyayi", "dosyalar", "dosyalari",
    "klasor", "klasoru", "belge", "belgeyi", "resim", "resmi", "fotograf", "fotografi",
    "video", "videoyu", "muzik", "muzigi", "not", "notu", "notlari", "rapor", "raporu",
    "proje", "projeyi", "sekme", "sekmeyi", "pencere", "pencereyi", "tarayici", "tarayiciyi",
    "uygulama", "uygulamayi", "program", "programi", "site", "sayfa", "sayfayi",
    "link", "linki", "baglanti", "baglantiyi", "gorev", "gorevi", "islem", "islemi",
    "bilgisayar", "bilgisayari", "sistem", "sistemi", "ayar", "ayarlari", "menu", "menuyu",
    "yer", "yeri", "konum", "konumu",
    "simdi", "hemen", "artik", "tekrar", "yeniden", "onu", "bunu", "sunu", "onlari", "bunlari", "hepsini", "digerini",
    "hafiza", "hafizayi", "tam yetki", "tam yetkiyi", "oneri", "oneri modunu",
})


def _clean_app_target(raw_target: str) -> str:
    t = raw_target.strip().strip("'\"`")
    t = re.sub(r"\s+(?:uygulamasini|uygulamasi|programini|programi|penceresini|penceresi)$", "", t).strip()
    t = _TURKISH_ACCUSATIVE_SUFFIX_RE.sub("", t).strip()
    if "'" in t:
        # "gimp'in" is the app itself; "kate'te belgeyi" is work INSIDE the app and must not open or close the whole app.
        m = re.fullmatch(r"([^']+)'(?!(?:de|da|te|ta|den|dan|ten|tan)$)[a-z]{1,4}", t)
        t = m.group(1).strip() if m else ""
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

    # 2b. Read-only Yaver desktop/portal/mode status query (Advice & Root, 0-LLM)
    if _DESKTOP_STATUS_RE.match(q):
        return DesktopFastPathRoute(kind="desktop_status")

    # 3. Read-only KDE desktop inspection (Advice & Root, 0-LLM)
    if (
        _KDE_INSPECT_HINT_RE.search(q)
        and _KDE_READ_CUE_RE.search(q)
        and _KDE_INSPECT_VERB_RE.search(q)
        and (not _KDE_MUTATION_RE.search(q) or _NO_CHANGE_RE.search(q))
        and not _KDE_NOT_LOCAL_RE.search(q)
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
        again = _SCROLL_AGAIN_RE.match(q)
        if again:
            return DesktopFastPathRoute(kind="scroll_again", params={"direction": {"asagi": "down", "yukari": "up"}.get(again["dir"], "")})
        for rule, key, done in _KEY_COMMANDS:
            if rule.match(q):
                return DesktopFastPathRoute(kind="browser_key", params={"key": key, "done": done})

    # 5. A literal existing path or a standard user folder named by the owner (Root only): its folder, no model needed
    if mode_is_root:
        from ..actions.catalog import known_place
        place = known_place(raw)
        if place:
            return DesktopFastPathRoute(kind="open_place", target=place)

    # 6. Deterministic single-app open / focus / close (Root only, <= 7 words, no compound clause or multi-sentence)
    if (
        mode_is_root
        and len(q.split()) <= 7
        and "," not in raw
        and ";" not in raw
        and "." not in q
        and "?" not in q
        and "!" not in q
        and not _COMPOUND_RE.search(q)
    ):
        m = _SIMPLE_APP_ACTION_RE.match(q)
        if m:
            target = _clean_app_target(m.group("target"))
            verb = m.group("verb")
            if target and target not in _NON_APP_TARGETS and len(target) >= 2:
                if verb.startswith(("ac", "baslat", "calistir")):
                    return DesktopFastPathRoute(kind="app_launch", target=target)
                if verb.startswith("kapat"):
                    return DesktopFastPathRoute(kind="app_close", target=target)
                if verb.startswith(("one getir", "odakla")):
                    return DesktopFastPathRoute(kind="app_focus", target=target)

    return None


_APP_CAPABILITIES = {"app_launch": "desktop.launch_app", "app_focus": "desktop.focus_app", "app_close": "desktop.close_app"}


def route_call(route: DesktopFastPathRoute, agent_service: Any) -> tuple[str, dict[str, Any]] | None:
    """Rotanın merkezi yetki motoruna sorulacak karşılığı; durum değiştirmeyen rotada None."""
    params = route.params or {}
    if route.kind in _APP_CAPABILITIES:
        return _APP_CAPABILITIES[route.kind], {"app": str(route.target)}
    if route.kind == "open_place":
        return "desktop.open_path", {"path": str(route.target)}
    if route.kind in ("portal_scroll", "scroll_again"):
        backend = getattr(getattr(agent_service, "desktop", None), "desktop_backend", None)
        last = getattr(backend, "_fast_scroll", (0.0, ""))[1] if route.kind == "scroll_again" else ""
        return "desktop.scroll", {"direction": str(params.get("direction") or last or "down"),
                                  "intensity": str(params.get("intensity") or "normal")}
    if route.kind == "browser_key":
        return "desktop.press_key", {"key": str(params.get("key") or "")}
    return None


def approval_target(call: tuple[str, dict[str, Any]], agent_service: Any) -> tuple[str, dict[str, Any]] | None:
    """Onay kartına girecek kesin işlem; hedef uygulama ya da pencere yoksa None.

    Kart Yaver'i öne getirir: tuş ve kaydırma, şimdi önde olan pencereye bağlanır."""
    capability, params = call
    if capability in _APP_CAPABILITIES.values():
        # "Işığı kapat" gibi bilinen bir uygulamayı göstermeyen istek modele kalır, kart çıkmaz.
        try:
            found = agent_service.desktop.resolve_app(params["app"])
        except Exception:
            return None
        return call if isinstance(found, dict) and found.get("ok") is not False else None
    if capability not in ("desktop.press_key", "desktop.scroll"):
        return call
    backend = getattr(getattr(agent_service, "desktop", None), "desktop_backend", None)
    if backend is None:
        return None
    window = _browser_in_front(backend) if capability == "desktop.press_key" else app_in_front(backend)
    if not window.get("window_id"):
        return None
    return capability, {**params, "window_id": int(window["window_id"]),
                        "app_id": str(window.get("app_id") or window.get("wm_class") or "")}


def execute_desktop_fast_path(
    route: DesktopFastPathRoute,
    agent_service: Any,
    *,
    allowed_call: tuple[str, dict[str, Any]] | None = None,
) -> tuple[str, str, dict[str, Any]] | None:
    """Execute a classified desktop fast path with zero LLM calls.

    Returns (full_markdown_tr, concise_spoken_tr, meta) or None to fall back to AI provider.
    """
    from .authorization import AuthorizationEngine
    call = route_call(route, agent_service)
    if call is not None and call != allowed_call and isinstance(getattr(agent_service, "auth_engine", None), AuthorizationEngine):
        raise PolicyError("Bu işlem için merkezi yetki kararı alınmadı.")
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
            return msg, msg, {"capability": "desktop.list_windows", "elapsed_ms": elapsed_ms, "fast_path": True, "llm_calls": 0}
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
        return "\n".join(lines), spoken, {"capability": "desktop.list_windows", "elapsed_ms": elapsed_ms, "fast_path": True, "llm_calls": 0}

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
        return full, spoken, {"capability": "desktop.focused_window", "elapsed_ms": elapsed_ms, "fast_path": True, "llm_calls": 0}

    if route.kind == "desktop_status":
        portal = getattr(backend, "portal_session", None) if backend is not None else None
        mode = getattr(agent_service, "mode", None) or getattr(agent_service, "_mode", None)
        if portal is None and mode is None:
            return None
        mode_val = getattr(mode, "value", str(mode or "")).lower()
        mode_tr = "Tam Yetki" if mode_val == "root" else "Yalnız Öneri"
        sharing = bool(portal is not None and getattr(portal, "active", False) and not getattr(portal, "locked", False))
        ctrl = bool(sharing and getattr(portal, "control_active", False))
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
        share_tr = "açık" if sharing else "kapalı"
        ctrl_tr = "açık" if ctrl else ("kapalı (yalnız gözlem)" if sharing else "kapalı")
        full = (
            f"Yaver durumu: aktif mod **{mode_tr}**, ekran paylaşımı **{share_tr}**, "
            f"fiziksel masaüstü kontrolü **{ctrl_tr}**."
        )
        spoken = f"Aktif mod {mode_tr}; ekran paylaşımı {share_tr}, masaüstü kontrolü {'açık' if ctrl else 'kapalı'}."
        return full, spoken, {"capability": "desktop.screen_share_status", "elapsed_ms": elapsed_ms, "fast_path": True, "llm_calls": 0}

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
            "llm_calls": 0,
        }

    if route.kind == "browser_key" and backend is not None and route.params:
        window = _browser_in_front(backend)
        if not window:
            return None
        before = _screen(backend, 0.6)
        res = backend.portal_press_key(key=route.params["key"], app_id=str(window.get("app_id") or window.get("wm_class")),
                                       window_id=window["window_id"])
        if not isinstance(res, dict) or not (res.get("ok") or res.get("input_sent")):
            return None  # nothing was pressed: the model may try
        changed = _changed(backend, before) if res.get("ok") else None
        msg = (route.params["done"] if changed else "Ekranda bir değişiklik görmedim." if changed is False
               else "Tuşu gönderdim ama sonucunu doğrulayamadım.")
        if route.params["key"] == "f5" and res.get("ok"):
            msg = "Sayfayı yenileme komutunu gönderdim."  # a reloaded page may look exactly the same
        return msg, msg, {"capability": "desktop.press_key", "elapsed_ms": int(round((time.monotonic() - t0) * 1000.0)),
                          "fast_path": True, "ok": bool(res.get("ok"))}

    if route.kind == "scroll_again" and backend is not None and route.params:
        at, direction = getattr(backend, "_fast_scroll", (0.0, ""))
        if not direction or time.monotonic() - at > SCROLL_AGAIN_S:
            return None  # "biraz daha" may be about the conversation
        route = DesktopFastPathRoute(kind="portal_scroll", params={
            "direction": route.params.get("direction") or direction, "intensity": "normal"})

    if route.kind == "portal_scroll" and backend is not None and route.params:
        res = backend.portal_scroll(
            direction=str(route.params.get("direction") or "down"),
            intensity=str(route.params.get("intensity") or "normal"),
        )
        if not isinstance(res, dict) or not res.get("ok"):
            return None
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
        way = {"down": "Aşağı", "up": "Yukarı", "left": "Sola", "right": "Sağa"}.get(str(route.params.get("direction")), "Aşağı")
        summary = (f"{way} kaydırdım." if res.get("verified") else "Ekranda kayma görmedim; sayfanın sonuna gelmiş olabilirsin."
                   if res.get("screen_changed") is False else f"{way} kaydırma gönderdim ama sonucunu doğrulayamadım.")
        backend._fast_scroll = (time.monotonic(), str(route.params.get("direction") or "down"))
        return summary, summary, {"capability": "desktop.scroll", "elapsed_ms": elapsed_ms, "fast_path": True}

    if route.kind == "open_place" and desktop is not None:
        # The owner typed this place; known_place() already limited it to visible folders inside the home directory.
        res = desktop.open_path(route.target, root_override=Path.home())
        if not isinstance(res, dict) or not res.get("ok"):
            return None
        desktop.keep_opened_windows("desktop.open_path")
        name = Path(route.target).name
        msg = (f"**{name}** klasörü açıldı." if res.get("verified")
               else f"**{name}** klasörünü açma isteği gönderildi; penceresini doğrulayamadım.")
        return msg, msg.replace("*", ""), {
            "capability": "desktop.open_path", "elapsed_ms": int(round((time.monotonic() - t0) * 1000.0)),
            "fast_path": True, "ok": True,
        }

    if route.kind in ("app_launch", "app_focus", "app_close") and desktop is not None:
        # Resolve target against installed desktop entries first; if unknown/ambiguous, fall back to AI!
        try:
            target_info = desktop.resolve_app(route.target) if hasattr(desktop, "resolve_app") else None
        except Exception:
            target_info = None
        if not target_info or (isinstance(target_info, dict) and target_info.get("ok") is False):
            return None
        try:
            if route.kind == "app_launch":
                res = desktop.launch_app(route.target)
                cap = "desktop.launch_app"
                if hasattr(desktop, "keep_opened_windows"):
                    desktop.keep_opened_windows("desktop.launch_app")
            elif route.kind == "app_focus":
                res = desktop.focus_app(route.target)
                cap = "desktop.focus_app"
            else:
                res = desktop.close_app(route.target)
                cap = "desktop.close_app"
        except Exception:
            return None
        if not isinstance(res, dict):
            return None
        if res.get("ok") is False and not (res.get("protected") or res.get("unsaved") or res.get("requires_confirmation")):
            return None
        elapsed_ms = int(round((time.monotonic() - t0) * 1000.0))
        summary = str(res.get("summary") or res.get("error") or "")
        if not summary:
            return None
        spoken = summary.split(".", 1)[0].strip() + "."
        return summary, spoken, {"capability": cap, "elapsed_ms": elapsed_ms, "fast_path": True, "ok": bool(res.get("ok"))}

    return None
