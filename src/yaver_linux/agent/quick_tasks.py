"""Short desktop requests that need no model: click a named control, open an app and calculate or type, window state, media.

A request is taken only when the whole sentence has one meaning. Everything else returns None and goes to the model, and a
quick task that cannot confirm its target stops before acting, so the model can take over. Work runs in the agent's worker
thread under the normal policy gate; a click that would publish, buy, delete or sign in is never done here.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import time
from typing import Any

from ..security import PolicyError
from .contracts import CapabilitySpec, RiskLevel

_FOLD = str.maketrans("ıİğĞüÜşŞöÖçÇâÂîÎûÛ’‘", "iigguussooccaaiiuu''")


def _flat(text: str) -> str:
    """Lower-case ASCII form with every character at its old index, so a match can be cut out of the real text."""
    return "".join(c.lower() if len(c.lower()) == 1 else c for c in text.translate(_FOLD))


_HEAD = r"^(?:yaver[, ]+)?(?:lutfen\s+)?(?:(?:hadi|simdi)\s+)?"
_TAIL = r"(?:\s+lutfen)?[ .!]*$"
_OPEN = r"(?:ac(?:ip|ar\s+misin)?|baslat(?:ip)?|calistir(?:ip)?)"
_JOIN = r"(?:\s*,\s*|\s+)(?:ve\s+|sonra\s+|ardindan\s+)?"

_CLICK_RE = re.compile(
    _HEAD + r"(?:(?:ekrandaki|sayfadaki|acik\s+sayfadaki|su|o|oradaki)\s+)?[\"“']?(?P<name>[^\"”“]{2,48}?)[\"”']?\s+"
    r"(?P<kind>sekme|dugme|buton|baglanti|link|menu|secenek)(?:s?[iu]n[ea]|y?[ea]|y?[iu]|s?[iu]n[iu])\s+"
    r"(?:tikla(?:r\s+misin|sana)?|bas(?:ar\s+misin|sana)?|gec(?:er\s+misin|sene)?|sec(?:er\s+misin|sene)?)" + _TAIL)

_NUMBER = r"\d+(?:[.,]\d+)?"
_OPERATORS = (
    ("*", r"carpi|kere|[x×*]"), ("/", r"bolu|[÷/]"), ("+", r"arti|[+]"), ("-", r"eksi|[-−]"),
)
_OPERATOR = "|".join(rx for _s, rx in _OPERATORS)
_CALC = rf"(?P<calc>{_NUMBER}(?:\s*(?:{_OPERATOR})\s*{_NUMBER}){{1,6}})"
_CALC_WRAP = (r"(?:\s*(?:isle(?:mi|min)(?:ni|i|in)?|isleminin\s+sonucunu|sonucunu|toplamini|carpimini))?"
              r"(?:\s*(?:yap|hesapla|bul|coz|soyle|goster|kac(?:\s+eder|\s+yapar)?|ne\s+eder)(?:ar\s+misin|r\s+misin|sana)?)?[?]?")
_OPEN_CALC_RE = re.compile(_HEAD + rf"(?P<app>hesap\s+makine\w*|kcalc\w*(?:'\w+)?)\s+{_OPEN}{_JOIN}{_CALC}{_CALC_WRAP}" + _TAIL)
_IN_CALC_RE = re.compile(_HEAD + rf"(?P<app>hesap\s+makinesi|kcalc)(?:nde|n?'?de|'da)\s+{_CALC}{_CALC_WRAP}" + _TAIL)

_OPEN_TYPE_RE = re.compile(
    _HEAD + rf"(?P<app>[a-z0-9][a-z0-9 ._+\-]{{1,30}}?)(?:'?y?[iu]|'n[iu])?\s+{_OPEN}{_JOIN}(?:(?:icine|oraya|ona|bos\s+belgeye)\s+)?"
    r"[\"“'](?P<text>.{1,400}?)[\"”'](?:\s+(?:metnini|yazisini|diye|cumlesini))?\s+yaz(?:ar\s+misin|sana)?" + _TAIL, re.S)

_WINDOW_RE = re.compile(
    _HEAD + r"(?:(?:bu|su|ondeki|aktif|acik\s+olan)\s+)?pencereyi\s+"
    r"(?P<verb>kucult|simge\s+durumuna\s+(?:kucult|getir)|(?:ekrani\s+kaplayacak\s+(?:sekilde\s+)?)?buyut|ekrani\s+kapla|"
    r"tam\s+ekran\s+yap|(?:eski|onceki)\s+(?:haline|boyutuna)\s+(?:getir|dondur))" + _TAIL)

_MEDIA = r"(?:video(?:yu|da|nu|sunu)?|muzi(?:gi|k)|sarki(?:yi)?|parca(?:yi)?|medya(?:yi)?|filmi?|youtube\s+videosunu)"
_SPAN = r"(?P<n>\d{1,4})\s*(?P<unit>saniye|sn|dakika|dk)\s+"
_MEDIA_RULES = (
    ("pause", re.compile(_HEAD + rf"(?:su\s+|bu\s+)?{_MEDIA}\s+(?:durdur|duraklat|beklet)" + _TAIL)),
    ("play", re.compile(_HEAD + rf"(?:su\s+|bu\s+)?{_MEDIA}(?:ya|ye|na|a|e)?\s+(?:devam\s+ettir|devam\s+et|oynat|surdur|baslat|yeniden\s+baslat)" + _TAIL)),
    ("play", re.compile(_HEAD + r"video(?:ya|suna)\s+devam(?:\s+et)?" + _TAIL)),
    ("next", re.compile(_HEAD + r"(?:sonraki|siradaki)\s+(?:video|sarki|parca)(?:ya|yi)?(?:\s+(?:gec|ac|cal))?" + _TAIL)),
    ("previous", re.compile(_HEAD + r"(?:onceki)\s+(?:video|sarki|parca)(?:ya|yi)?(?:\s+(?:gec|don|ac|cal))?" + _TAIL)),
    ("seek+", re.compile(_HEAD + rf"(?:{_MEDIA}\s+)?(?:{_SPAN})?(?:biraz\s+)?ileri\s+(?:sar|al|atla)" + _TAIL)),
    ("seek-", re.compile(_HEAD + rf"(?:{_MEDIA}\s+)?(?:{_SPAN})?(?:biraz\s+)?geri\s+(?:sar|atla)" + _TAIL)),
)

# "rapor.pdf dosyasını bul ve klasörünü aç": the name carries its extension, so nothing has to be guessed.
_FIND_RE = re.compile(
    _HEAD + r"(?:(?:bilgisayar(?:im)?da(?:ki)?|bende(?:ki)?)\s+)?[\"“']?(?P<name>[^\"”“'/,:;*?<>|]{1,80}?\.[a-z0-9]{1,5})[\"”']?"
    r"(?:\s+(?:adli|isimli))?(?:\s+(?:dosya|belge|resim|gorsel|video)(?:si|yi|sini|ini|i|u|yu)?(?:n[iu])?|'?[yn]?[iu])?\s+"
    r"(?:bul(?:up|ur\s+musun)?|nerede(?:\s+bul)?|ara)"
    r"(?:" + _JOIN + r"(?P<then>(?:bulundugu\s+|oldugu\s+)?klasor(?:u|unu)\s+(?:ac|goster)|konumunu\s+(?:ac|goster)|ac|goster)(?:ar\s+misin|sana)?)?[?]?" + _TAIL)
# Opened without the model only when opening shows content; scripts, launchers, archives and packages are left to the model.
_SHOWN_FILES = {".pdf", ".txt", ".md", ".odt", ".ods", ".odp", ".docx", ".xlsx", ".pptx", ".csv", ".png", ".jpg", ".jpeg", ".webp",
                ".gif", ".mp4", ".mkv", ".webm", ".mp3", ".ogg", ".flac", ".wav"}

# Words in a control's name that mean something leaves this computer, money moves, an account opens or data goes away.
_CAREFUL_RE = re.compile(
    r"\b(?:post|tweet|submit|share|send|reply|comment|yorum\w*|cevapla\w*|yanitla\w*|pay|buy|order|checkout|ode\w*|satin\w*|siparis\w*|"
    r"create|olustur\w*|confirm|onay|evet|yes|ok|okay|tamam|devam|continue|"
    r"sil\w*|kaldir\w*|bosalt\w*|sifirla\w*|delete|remove|discard|reset|merge|close\s+issue|kapat\w*|cikis\w*|log\s*out|sign\s*out|fork|star|"
    r"izin\s+ver|kabul\s+et\w*|onayla\w*|approve|accept|allow|abone\w*|subscribe|takip\s+et|follow|kaydol\w*|indir\w*|download|kur|yukle|install|upload)\b")

# A button does something, a tab or a link shows something. Without the model only buttons known to be harmless are pressed.
_HARMLESS_BUTTON_RE = re.compile(
    r"(?:on\s*izle\w*|preview|ara|search|yenile|refresh|reload|geri|back|ileri|forward|menu\w*|ayarlar|settings|ana\s+sayfa|home|"
    r"goster|show|gizle|hide|daha\s+fazla(?:\s+goster)?|show\s+more|more|kopyala|copy|yakinlastir|uzaklastir|zoom\s+(?:in|out))")


def _calc(raw: str) -> tuple[str, str]:
    """The key sequence for a calculator and the expected result, or two empty strings."""
    tokens = re.findall(rf"{_NUMBER}|{_OPERATOR}", _flat(raw))
    keys, terms = "", []
    for token in tokens:
        if token[0].isdigit():
            if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", token):
                return "", ""  # 1.250: a thousand or a decimal? the model can ask
            terms.append(Decimal(token.replace(",", ".")))
            keys += token.replace(".", ",")
        else:
            op = next(s for s, rx in _OPERATORS if re.fullmatch(rx, token))
            terms.append(op)
            keys += op
    try:
        for ops in ("*/", "+-"):
            i = 1
            while i < len(terms) - 1:
                if terms[i] in ops:
                    a, op, b = terms[i - 1:i + 2]
                    terms[i - 1:i + 2] = [a * b if op == "*" else a / b if op == "/" else a + b if op == "+" else a - b]
                else:
                    i += 2
        value = terms[0].quantize(Decimal("1e-8")).normalize()  # too many digits for this also raises
    except (InvalidOperation, ZeroDivisionError):
        return "", ""
    return keys, format(value, "f").replace(".", ",")


def parse_quick_task(text: str) -> dict[str, Any] | None:
    """Parameters for `desktop.quick_task` when the whole request is one short, unambiguous desktop action."""
    from .boundaries import _BROWSER_AUTH_RE, _BROWSER_BUY_RE, _BROWSER_SEND_RE, _EDITOR_SUBMIT_RE, PUBLISH_TEXT_RE

    raw = str(text or "").strip()
    if not raw or len(raw) > 460 or "\n" in raw or "://" in raw:
        return None
    q = _flat(raw)
    for action, rule in _MEDIA_RULES:
        if m := rule.match(q):
            if not action.startswith("seek"):
                return {"kind": "media", "action": action}
            seconds = int(m["n"]) * (60 if m["unit"].startswith("d") else 1) if m["n"] else 10
            return {"kind": "media", "action": "seek", "seconds": seconds if action == "seek+" else -seconds}
    if m := _WINDOW_RE.match(q):
        verb = m["verb"]
        action = ("minimize" if "kucult" in verb or "simge" in verb else "fullscreen" if "tam" in verb
                  else "restore" if "hal" in verb or "boyut" in verb else "maximize")
        return {"kind": "window", "action": action}
    for rule in (_OPEN_CALC_RE, _IN_CALC_RE):
        if m := rule.match(q):
            keys, result = _calc(raw[m.start("calc"):m.end("calc")])
            return {"kind": "calculate", "keys": keys, "result": result} if keys else None
    if m := _OPEN_TYPE_RE.match(q):
        return {"kind": "type_in_new", "app": raw[m.start("app"):m.end("app")].strip(), "text": raw[m.start("text"):m.end("text")]}
    if m := _FIND_RE.match(q):
        name, then = raw[m.start("name"):m.end("name")].strip(), m["then"] or ""
        if len(name.split()) > 6 or re.search(r"\b(?:ve|veya|ile|hangi|tum|butun|her|icinde|klasorunde\w*|\w+(?:daki|deki|taki|teki))\b", _flat(name)):
            return None
        action = "location" if "klasor" in then or "konum" in then else "open" if then else "find"
        if action == "open" and "." + name.rsplit(".", 1)[-1].lower() not in _SHOWN_FILES:
            return None
        return {"kind": "find_file", "name": name, "action": action}
    if m := _CLICK_RE.match(q):
        name, flat = raw[m.start("name"):m.end("name")].strip(" '\"“”"), m["name"]
        if (len(name.split()) > 5 or re.search(r"\b(?:ve|veya|sonra|ilk|son|ikinci|ucuncu|ustteki|alttaki|soldaki|sagdaki|sonraki|onceki|yeni|diger|ilgili|uygun|hangi|her)\b", flat)
                or _CAREFUL_RE.search(flat) or (re.match(r"(?:dugme|buton)", m["kind"]) and not _HARMLESS_BUTTON_RE.fullmatch(flat.strip(" '\"“”")))
                or any(r.search(name) or r.search(flat) for r in (
                    _BROWSER_AUTH_RE, _BROWSER_BUY_RE, _BROWSER_SEND_RE, _EDITOR_SUBMIT_RE, PUBLISH_TEXT_RE))):
            return None
        return {"kind": "click", "name": name, "control": m["kind"]}
    return None


def needs_input_control(task: dict[str, Any]) -> bool:
    return task["kind"] in ("click", "calculate", "type_in_new")


class QuickTasks:
    """Runs a parsed quick task with the services the model's own tools use."""

    def __init__(self, desktop, media) -> None:
        self.desktop, self.media = desktop, media

    @property
    def backend(self):
        return self.desktop.desktop_backend

    def run(self, task: dict[str, Any], *, instruction: str = "", cancel_event=None, root=None) -> dict[str, Any]:
        started = time.monotonic()
        if task["kind"] == "find_file":
            task = {**task, "root": root}
        result = getattr(self, "_" + task["kind"])(task, instruction, cancel_event)
        result["elapsed_ms"] = round((time.monotonic() - started) * 1000)
        return result

    # ---- media and windows
    def _media(self, task, _instruction, _cancel):
        done = self.media.control(task["action"], seconds=float(task.get("seconds") or 0))
        if not done.get("ok"):
            raise PolicyError(str(done.get("summary") or "Medya komutu uygulanamadı."))
        track = f" ({done['title']})" if done.get("title") else ""
        said = {"pause": "Duraklattım", "play": "Oynatıyorum", "next": "Sonrakine geçtim", "previous": "Öncekine döndüm",
                "seek": f"{abs(int(task.get('seconds') or 0))} saniye {'ileri' if (task.get('seconds') or 0) > 0 else 'geri'} sardım"}
        return {"ok": True, "verified": True, "summary": f"{said[task['action']]}{track}."}

    def _window(self, task, _instruction, cancel):
        from .local_fast_path import app_in_front

        window = app_in_front(self.backend)
        if not window.get("window_id"):
            raise PolicyError("Öndeki pencere belirlenemedi.")
        done = self.backend.set_window_state(action=task["action"], window_id=window["window_id"], cancel_event=cancel)
        if not done.get("verified"):
            raise PolicyError(str(done.get("summary") or "Pencere durumu doğrulanamadı."))
        said = {"minimize": "küçülttüm", "maximize": "büyüttüm", "fullscreen": "tam ekran yaptım", "restore": "eski boyutuna getirdim"}
        return {"ok": True, "verified": True, "summary": f"{window.get('title') or 'Pencereyi'} penceresini {said[task['action']]}."}

    # ---- files
    def _find_file(self, task, _instruction, cancel):
        files, name = self.desktop.file_service, task["name"]
        found = files.find_files(name, root_override=task.get("root"), cancel_event=cancel)
        if not found.get("ok"):
            raise PolicyError(str(found.get("error") or "Dosya aranamadı."))
        wanted = _flat(name)
        same = [m for m in found.get("matches") or [] if m["kind"] == "dosya" and _flat(m["name"]) == wanted]
        # A near name or an unfinished search needs a decision, so the model takes over. Copies of one name do not:
        # showing a file changes nothing, and the answer names the others.
        if not 1 <= len(same) <= 4 or not found.get("complete"):
            raise PolicyError(f"“{name}” için kesin bir eşleşme bulunamadı.")

        def changed_at(match):
            try:
                return Path(match["path"]).stat().st_mtime
            except OSError:
                return 0.0

        same.sort(key=changed_at, reverse=True)
        hit = same[0]
        others = "" if len(same) == 1 else (
            "\n\nAynı adda başka dosya da var; en son değişeni seçtim. Ötekiler: " + ", ".join(f"`{m['display']}`" for m in same[1:]))
        if task["action"] == "find":
            return {"ok": True, "verified": True, "target_path": hit["path"], "summary": f"**{hit['name']}** burada: `{hit['display']}`{others}"}
        where = task["action"] == "location"
        opened = self.desktop.open_path(hit["path"], root_override=task.get("root"), purpose="location" if where else "", cancel_event=cancel)
        if not opened.get("ok"):
            raise PolicyError(str(opened.get("summary") or "Açılamadı."))
        self.desktop.keep_opened_windows("desktop.open_path")
        seen = bool(opened.get("window_verified") or opened.get("opened_window"))
        said = "bulunduğu klasörü açtım" if where else "dosyayı açtım"
        return {"ok": True, "verified": seen, "target_path": hit["path"], "summary": f"**{hit['name']}** burada: `{hit['display']}`; " + (
            f"{said}." if seen else "açma isteğini gönderdim ama penceresini göremedim.") + others}

    # ---- applications
    def _open(self, app: str, cancel) -> dict[str, Any]:
        opened = self.desktop.launch_app(app, cancel_event=cancel)
        if not (opened.get("ok") and opened.get("window_id")):
            raise PolicyError(str(opened.get("summary") or "Uygulama açılamadı."))
        self.desktop.keep_opened_windows("desktop.launch_app")
        until = time.monotonic() + 1.5
        while not self.backend.focused_target(opened["app_id"], fresh=True, window_id=opened["window_id"]):
            if time.monotonic() > until or (cancel and cancel.is_set()):
                raise PolicyError("Açılan pencere öne gelmedi.")
            self.backend.activate_window(window_id=int(opened["window_id"]), cancel_event=cancel)
            time.sleep(0.08)
        return opened

    def _window_shows(self, opened: dict[str, Any], wanted: str, seconds: float, cancel) -> bool:
        """Is this text on the window? Read from its accessibility tree, then from the shared screen."""
        def plain(value: Any) -> str:
            return re.sub(r"[\s\u200b\u202f\u00a0]", "", str(value or "")).replace(",", ".")

        until, need = time.monotonic() + seconds, plain(wanted)
        while time.monotonic() < until and not (cancel and cancel.is_set()):
            try:
                app = self.backend.atspi_bridge.find_application(str(opened["app_id"]), cancel_event=cancel)
                found = self.backend.atspi_bridge.discover_for_app(app, max_nodes=300, use_cache=False, cancel_event=cancel) if app else []
            except Exception:
                found = []
            if any(plain(v) == need for e in found for v in (e.text, e.name)):
                return True
            time.sleep(0.1)
        window = self.backend.focused_target(opened["app_id"], fresh=True, window_id=opened["window_id"]) or {}
        return len(wanted) > 1 and bool(self.backend._find_text_rects(window, wanted, cancel))

    def _calculate(self, task, _instruction, cancel):
        opened = self._open("hesap makinesi", cancel)
        typed = {"app_id": opened["app_id"], "cancel_event": cancel}
        if opened.get("warm"):
            self.backend.portal_press_key(key="escape", window_id=opened["window_id"], **typed)
        done = self.backend.portal_type_text(text=task["keys"] + "=", **typed)
        if not done.get("ok"):
            raise PolicyError(str(done.get("summary") or done.get("error") or "Hesap makinesine yazılamadı."))
        shown = re.sub(r"\*", " × ", re.sub(r"/", " ÷ ", re.sub(r"([+\-])", r" \1 ", task["keys"])))
        seen = self._window_shows(opened, task["result"], 1.2, cancel)
        return {"ok": True, "verified": seen, "summary": f"{shown} = **{task['result']}**" + (
            "" if seen else ". Hesap makinesine yazdım ama ekrandaki sonucu okuyamadım.")}

    def _type_in_new(self, task, _instruction, cancel):
        app = self.desktop.resolve_app(task["app"])
        if not app or app.get("ok") is False:
            raise PolicyError("Uygulama bulunamadı.")
        if (self.desktop.is_running(task["app"]) or {}).get("running"):
            raise PolicyError("Uygulama zaten açık; içindeki belgeye yazılmaması için hızlı yol kullanılmadı.")
        opened = self._open(task["app"], cancel)
        done = self.backend.portal_type_text(text=task["text"], app_id=opened["app_id"], cancel_event=cancel)
        if not done.get("ok"):
            raise PolicyError(str(done.get("summary") or done.get("error") or "Metin yazılamadı."))
        if not self._window_shows(opened, task["text"], 1.0, cancel):
            raise PolicyError("Metnin yazıldığı pencerede görülemedi.")
        return {"ok": True, "verified": True, "summary": f"{opened.get('app_name') or task['app']} açtım ve metni yazdım."}

    # ---- named controls
    def _click(self, task, instruction, cancel):
        from .boundaries import _seen_boundary
        from .desktop_backend import _DeadlineEvent
        from .local_fast_path import _changed, _screen, app_in_front

        backend, name = self.backend, task["name"]
        window = app_in_front(backend)
        if not window.get("window_id"):
            raise PolicyError("Öndeki pencere belirlenemedi.")
        wid, app = window["window_id"], str(window.get("app_id") or window.get("wm_class") or "")
        if not window.get("focused"):
            backend.activate_window(window_id=int(wid), cancel_event=cancel)
        places = backend._find_text_rects(window, name, cancel)
        if len(places) != 1:
            one = backend._find_control_rect(window, name, _DeadlineEvent(0.8, cancel))
            places = [one] if one else places
        if len(places) != 1:
            raise PolicyError(f"“{name}” ekranda {'görünmüyor' if not places else str(len(places)) + ' yerde var'}.")
        x, y, w, h = places[0]
        left, top = getattr(backend.portal_input, "_stream_position", None) or (0, 0)
        point = {"x": int(x + w / 2 - left), "y": int(y + h / 2 - top), "app_id": app, "window_id": wid}
        if _seen_boundary(backend.read_click_target("desktop.click", point), instruction) is not None:
            raise PolicyError("Bu düğme dışarı içerik gönderebilir; onay kartı gerekiyor.")
        before = _screen(backend, 0.6)
        done = backend.portal_click(**point, cancel_event=cancel)
        if not done.get("ok"):
            raise PolicyError(str(done.get("summary") or "Tıklanamadı."))
        changed = bool(done.get("state_changed") or done.get("window_closed")) or _changed(backend, before, 1.5)
        return {"ok": True, "verified": bool(changed), "summary": f"“{name}” öğesine tıkladım." if changed else
                f"“{name}” öğesine tıkladım ama ekranda bir değişiklik görmedim."}

    def register_capabilities(self, registry) -> None:
        registry.register(CapabilitySpec(
            name="desktop.quick_task", title_tr="Hızlı masaüstü işlemi",
            description_tr="Tek anlamlı kısa masaüstü isteğini modele sormadan yapar.",
            category="desktop", risk=RiskLevel.LOW, read_only=False, reversible=True, idempotent=False,
            requires_approval_in_root=False, source="desktop", timeout_s=20.0, internal=True,
            input_schema={"type": "object", "required": ["kind"], "properties": {
                "kind": {"type": "string", "enum": ["media", "window", "calculate", "type_in_new", "click", "find_file"]},
                "action": {"type": "string", "maxLength": 20}, "seconds": {"type": "integer"},
                "keys": {"type": "string", "maxLength": 120}, "result": {"type": "string", "maxLength": 60},
                "app": {"type": "string", "maxLength": 60}, "text": {"type": "string", "maxLength": 400},
                "name": {"type": "string", "maxLength": 90}, "control": {"type": "string", "maxLength": 20},
                "instruction": {"type": "string", "maxLength": 460}}, "additionalProperties": False},
            handler=lambda p, ctx, h: self.run(p, instruction=str(p.get("instruction") or ""),
                                              root=self.desktop.file_service._effective_root(ctx), cancel_event=getattr(h, "cancel_event", None)),
        ), replace=True)
