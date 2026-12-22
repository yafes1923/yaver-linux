"""The only place that decides whether the owner must confirm an action in Root mode.

The owner's instruction authorises every safe, reversible action. A card is justified only at a real boundary:
publishing, irreversible loss, data leaving this computer, weaker protection, code from an unnamed source, or something
the owner's own words rule out. Existing files are always backed up before they change, so editing one is no boundary.
Hard prohibitions (payments, credential stores, destructive commands) are refused earlier by the safety constitution.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import re
import unicodedata
from typing import Any

from .contracts import RiskLevel


@dataclass(frozen=True)
class Boundary:
    kind: str
    reason_tr: str


FOLLOW_UP_MARK = "\n[Takip]: "

_DELETE_INTENT_RE = re.compile(
    r"(?i)\b(?:sil(?:in|iniz|er|ip|sene|elim|eyim|ersin|ebilir\w*|erek|me[nk]\w*|mesini|mey[ei]|iver\w*|dir\w*)?|"
    r"kald[ıi]r\w*|temizle\w*|ay[ıi]kla\w*|kurtul\w*|bo[sş]alt\w*|yok\s+et\w*|[cç][oö]pe|[cç][oö]p\s+kutusuna|"
    r"delete|remove|trash|clean\s*up|uninstall)\b")
_DELETE_FORBIDDEN_RE = re.compile(
    r"(?i)\b(?:sil|kald[ıi]r|temizle)m[ae](?:(?:d[ae]n|s[ıi]n|y[ıi]n(?:[ıi]z)?)\b|(?=\s*(?:$|[.,;:!?)]|(?:ve|ama|fakat|sadece|yaln[ıi]z\w*)\b)))|"
    r"\b(?:do\s+not|don'?t|never|without)\s+(?:delet|remov)\w*")
_EDIT_FORBIDDEN_RE = re.compile(
    r"(?i)\b(?:d[üu]zenle|g[üu]ncelle|de[gğ]i[şs]tir|yaz|ekle|dokun|boz|elle|ta[şs][ıi])m[ae]"
    r"(?:(?:d[ae]n|s[ıi]n)\b|(?:y[ıi]n(?:[ıi]z)?)?(?=\s*(?:$|[.,;:!?)]|(?:ve|ama|fakat|sadece|yaln[ıi]z\w*)\b)))|"
    r"\b(?:do\s+not|don'?t)\s+(?:edit|change|modify|touch|overwrite)")
_EDIT_INTENT_RE = re.compile(
    r"(?i)\b(?:d[üu]zenle|g[üu]ncelle|de[gğ]i[şs]tir|yaz|ekle|d[üu]zelt|[çc]evir|ta[şs][ıi]|adland[ıi]r|yap|[çc][ıi]kar|koy|ayarla|"
    r"edit|change|update|fix|move|rename)(?!m[ae])\w*")
# "diğer dosyalara dokunma" forbids the others, not the file that was asked for.
_OTHERS_RE = re.compile(
    r"(?i)\b(?:ba[şs]ka|di[gğ]er\w*|[öo]teki\w*|geri\s*kalan\w*|gerisin\w*|kalan\w*)\b[^.;!?\n]{0,60}?"
    r"\b(?:sil|kald[ıi]r|temizle|d[üu]zenle|g[üu]ncelle|de[gğ]i[şs]tir|yaz|ekle|dokun|boz|elle|ta[şs][ıi])m[ae]\w*")

_SHARE_FORBIDDEN_RE = re.compile(
    r"(?i)(?<!konuyu )\b(?:y[üu]kle|payla[şs]|g[öo]nder|aktar|yaz|ekle)m[ae]"
    r"(?:(?:d[ae]n|s[ıi]n)\b|(?:y[ıi]n(?:[ıi]z)?)?(?=\s*(?:$|[.,;:!?)]|(?:ve|ama|fakat|sadece|yaln[ıi]z\w*)\b)))|"
    r"\b(?:do\s+not|don'?t)\s+(?:upload|share|send)")
_SHARE_INTENT_RE = re.compile(
    r"(?i)\b(?:y[üu]kle|payla[şs]|g[öo]nder|aktar|yaz|ekle|haz[ıi]rla|yerle[şs]tir|koy|upload|share|send)(?!m[ae])\w*")
# The result is meant for a place other people read, so its own pictures have to travel there.
_SHARED_WORK_RE = re.compile(
    r"(?i)\b(?:forum\w*|blog\w*|web\w*|internet\w*|site(?:ye|si\w*|de|nin|m\w*)?|wiki\w*|sosyal\s+medya\w*|payla[şs]\w*|"
    r"yay[ıi][nm]la\w*|y[üu]kle\w*|upload\w*|e-?posta\w*)\b")
# Wider words for the same idea. They only explain why a picture may travel; whether a file leaves is told by the app it goes to.
_POSTING_RE = re.compile(
    _SHARED_WORK_RE.pattern + r"|\b(?:g[öo]nderi(?:si|yi|ye)?|(?:konu|ba[şs]l[ıi]k)(?:su|yu)?\s+(?:a[çc]|olu[şs]tur|haz[ıi]rla|tasla[ğgk])\w*|tweet\w*|"
    r"reddit\w*|discord\w*|mastodon\w*|github\w*|gitlab\w*)\b", re.I)
_UPLOAD_REQUEST_RE = re.compile(r"(?i)\b(?:y[üu]kle|payla[şs]|g[öo]nder|aktar|upload|share|send)(?!m[ae])\w*")

_EDITS = frozenset({
    "files.write_text", "files.patch_text", "files.copy", "files.move", "files.rename", "files.organize", "archive.create",
    "office.create_document", "office.export_pdf", "office.create_spreadsheet", "office.create_presentation",
    "convert.files", "documents.combine_pdf", "video.tts_export", "video.render_motion_graphic", "video.render_timeline",
})
_TRASH = frozenset({"files.trash", "files.trash_batch"})
_LAUNCHER_SUFFIXES = frozenset({".desktop", ".service", ".timer", ".socket"})

_BROWSER_AUTH_RE = re.compile(
    r"(?i)(?:password|parola|[sş]ifre|passphrase|\botp\b|\b2fa\b|\blog[-_ ]?in\b|\bsign[-_ ]?(?:in|up)\b|"
    r"giri[sş]\s+yap|oturum\s+a[çc]|kay[ıi]t\s+ol|[üu]ye\s+ol|\bregister\b|credit\s*card|kredi\s+kart[ıi]|\bcvv\b|\biban\b)")
_BROWSER_SEND_RE = re.compile(
    r"(?i)(?:publish|yay[ıi][nm]la|g[öo]nder|payla[sş]|yorum\s+(?:yap|ekle|yaz)|yan[ıi]tla\b|cevapla\b|cevap\s+yaz|"
    r"\breply\b|add\s+comment|post[-_ ]?(?:thread|comment|reply)|konu\s*(?:a[çc]|olu[sş]tur)|\bsend\b)")
_BROWSER_BUY_RE = re.compile(
    r"(?i)(?:checkout|\bpayment\b|[öo]deme|sat[ıi]n\s*al|\bbuy\b|place[-_ ]?order|sipari[sş]|sepete\s*ekle|add[-_ ]?to[-_ ]?cart)")
_BROWSER_DELETE_RE = re.compile(r"(?i)\b(?:delete|destroy|sil)\b")
_BROWSER_SUBMIT_RE = re.compile(r"(?i)\bsubmit\b")
_LOOKUP_RE = re.compile(
    r"(?i)(?:search|filter|filtre|query|\[?name=['\"]?q\b|\bara\b|\baray\w*|\barat\w*|\bbul\w*|s[ıi]rala\w*|listele\w*|"
    r"hesapla\w*|[çc]evir\w*|kar[şs][ıi]la[şs]t[ıi]r\w*)")
_FOREIGN_TOOL_RE = re.compile(
    r"(?i)(?:^|[._-])(?:send|post|publish|share|invite|delete|remove|destroy|drop|purge|pay|buy|purchase|order|transfer|upload)(?:$|[._-])")


def visible_text(value: Any) -> str:
    """A control's text as a person reads it. Invisible characters inside a label ("Ya\u200byınla") and look-alike
    width forms must not hide it from the rules below. Idea from Freefall (MIT), elements.py."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf" and not "\ufe00" <= ch <= "\ufe0f")
    return re.sub(r"[^\W_]+", _latin, text) if not text.isascii() or _DIGIT_INSIDE_RE.search(text) else text


# Letters of other alphabets that look like Latin ones, and digits set between letters ("Рublish", "Pay1aş").
_LOOK_ALIKE = str.maketrans("АВЕЅІЈКМНОРСТУХԚԜаеѕіјорсухԁһԛԝΑΒΕΖΗΙΚΜΝΟΡΤΥΧοαν", "ABESIJKMHOPCTYXQWaesijopcyxdhqwABEZHIKMNOPTYXoav")
_DIGIT_INSIDE_RE = re.compile(r"(?<=[^\W\d_])[01](?=[^\W\d_])")


def _latin(m: re.Match[str]) -> str:
    """One word with its look-alikes read as Latin; a word really written in another alphabet stays."""
    word = m.group(0)
    folded = _DIGIT_INSIDE_RE.sub(lambda d: "l" if d.group(0) == "1" else "o", word.translate(_LOOK_ALIKE))
    return folded if all(ord(ch) < 0x250 for ch in folded) else word


def _words(text: str) -> str:
    """The sentence without its file names: "sil.txt dosyasını incele" does not ask for a deletion."""
    from .authorization import _FILE_TOKEN_RE

    return _FILE_TOKEN_RE.sub(" ", text)


def _forbidden(instruction: str, forbid: re.Pattern[str], intent: re.Pattern[str]) -> bool:
    """A prohibition holds for the follow-ups too, until the owner asks for that very thing."""
    held = False
    for part in instruction.split(FOLLOW_UP_MARK):
        part = _OTHERS_RE.sub(" ", _words(part))
        if forbid.search(part):
            held = True
        elif intent.search(part):
            held = False
    return held


# "test dosyasını değiştirme" / "liste.csv'yi değiştirme": a ban on one thing, not on the work asked for beside it.
_ONE_THING_RE = re.compile(
    r"(?i)(?P<name>[\w.\-]+)(?:['’]\w+)?\s+(?P<noun>(?:dosya|klas[öo]r|betik|belge)\w*\s+)?(?:sak[ıi]n\s+|asla\s+|hi[çc]\s+)?"
    r"(?:d[üu]zenle|g[üu]ncelle|de[gğ]i[şs]tir|dokun|boz|elle)m[ae](?:y[ıi]n(?:[ıi]z)?)?(?=\s*(?:$|[.,;:!?)]))")
_ANY_THING_RE = re.compile(
    r"(?i)^(?:hi[çc]\w*|bir|bu|[şs]u|o|mevcut|var|olan|eski|as[ıi]l|orijinal|[öo]zg[üu]n|kaynak|t[üu]m|b[üu]t[üu]n|her|kendi|"
    r"di[gğ]er\w*|ba[şs]ka|[öo]teki|ayn[ıi]|the|any)$")


def _one_protected_thing(m: re.Match[str], touched: list[Path]) -> str:
    """The name this ban is limited to, or "" when it cannot be told apart from what the call touches.

    A name counts only if a file beside the touched one really carries it: "ayar dosyasını değiştirme" says nothing
    about config.yaml by name, so that ban stays a general one and the owner is asked. So does a ban on several things
    ("a.txt ve b.txt dosyalarını") and any call that works on a whole folder."""
    from .authorization import _FILE_TOKEN_RE

    name = m.group("name").casefold().strip(".-_")
    before = re.split(r"[.;:!?](?=\s)|\n", m.string[:m.start()])[-1]
    verbs = list(_EDIT_INTENT_RE.finditer(_FILE_TOKEN_RE.sub(lambda t: "x" * len(t.group(0)), before)))
    before = before[verbs[-1].end():] if verbs else before
    if re.search(r"(?i)\b(?:ve|ile|veya|ya\s+da|hem|ne)\b|\w['’]?\w*\s*,", before) or _FILE_TOKEN_RE.search(before):
        return ""
    if any(t.is_dir() for t in touched):
        return ""
    exact = bool(re.search(r"\w\.\w{1,8}$", name))
    if not exact and (not m.group("noun") or len(name) < 3 or _ANY_THING_RE.match(name)):
        return ""
    for t in touched:
        try:
            near = [n.name for n, _ in zip(t.parent.iterdir(), range(500))]
        except OSError:
            return ""
        if not any(n.casefold() == name if exact else any(w.startswith(name) for w in re.split(r"[\W_]+", n.casefold()))
                   for n in near):
            return ""
    return name


def _edit_forbidden(instruction: str, touched: list[Path]) -> bool:
    """Whether the owner's own words forbid changing one of these files."""
    held, protected = False, set()
    for part in instruction.split(FOLLOW_UP_MARK):
        named, rest = set(), _OTHERS_RE.sub(" ", part)
        for m in list(_ONE_THING_RE.finditer(rest)):
            if thing := _one_protected_thing(m, touched):
                named.add(thing)
                rest = rest[:m.start()] + " " * len(m.group(0)) + rest[m.end():]
        rest = _words(rest)
        asked = bool(_EDIT_INTENT_RE.search(rest))
        if _EDIT_FORBIDDEN_RE.search(rest) or (named and not asked):
            held = True
        elif asked:
            held = False
            protected = {t for t in protected if t not in part.casefold()}
        protected |= named
    return held or any(thing in str(Path(*t.parts[-3:])).casefold() for thing in protected for t in touched)


def _outside_named_targets(instruction: str, paths: list[Path]) -> bool:
    """The owner said to leave the other files alone and named the ones that count; this call touches another one."""
    from .authorization import _extract_file_target_hints

    parts = instruction.split(FOLLOW_UP_MARK)
    limits = [i for i, part in enumerate(parts) if _OTHERS_RE.search(part)]
    # A later sentence about something else keeps the limit; a file it names is one that counts too.
    hints = [h for part in parts[limits[-1]:] for h in _extract_file_target_hints(part)] if limits else []
    return bool(hints) and any(not any(h in p.name.casefold() for h in hints) for p in paths)


def _paths(params: dict[str, Any], keys: tuple[str, ...], root: Path) -> list[Path]:
    out: list[Path] = []
    for key in keys:
        value = params.get(key)
        for raw in value if isinstance(value, (list, tuple)) else (value,):
            if isinstance(raw, str) and raw.strip():
                p = Path(raw.strip()).expanduser()
                out.append(p if p.is_absolute() else root / p)
    return out


def _file_boundary(cap: str, p: dict[str, Any], now: str, whole: str, files: Any, root: str) -> Boundary | None:
    from ..safety_constitution import resolve_write_targets
    from .policy import are_all_trash_targets_jarvis_owned

    base = Path(root).expanduser() if root else Path.home()
    if cap in _TRASH:
        if are_all_trash_targets_jarvis_owned(cap, p, file_service=files, workspace_root=root):
            return None
        targets = []
        for t in _paths(p, ("path", "paths"), Path()):
            try:
                targets.append(files.resolve_safe_path(str(t), root_override=base.resolve()))
            except Exception:
                targets.append(t if t.is_absolute() else base / t)  # the tool itself refuses an unsafe path
        if _forbidden(whole, _DELETE_FORBIDDEN_RE, _DELETE_INTENT_RE) or _outside_named_targets(whole, targets):
            return Boundary("user_prohibited", "Bu görevde silme istemediğini söylemiştin; yine de çöpe taşınsın mı?")
        from .xdg_paths import resolve_xdg_dir

        standard = {resolve_xdg_dir(k, base_root=base.resolve()) for k in ("DESKTOP", "DOCUMENTS", "DOWNLOAD", "PICTURES", "MUSIC", "VIDEOS")}
        if any(t in standard for t in targets):
            return Boundary("broad_delete", "Bütün bir kullanıcı klasörü çöpe taşınacak; kapsam geniş olduğu için onayın gerekiyor.")
        if not _DELETE_INTENT_RE.search(_words(now.split(FOLLOW_UP_MARK)[-1])):  # an earlier request does not license later deletions
            return Boundary("unrequested_delete", "Bu dosyaları silmeni istediğine dair bir talimat yok; çöpe taşımak için onayın gerekiyor.")
        return None

    if cap not in _EDITS:
        return None
    if cap == "files.rename":
        old, new = str(p.get("source") or ""), str(p.get("new_name") or "")
    else:
        old, new = str(p.get("source") or ""), str(p.get("destination") or p.get("path") or "")
    if Path(new).suffix.lower() in _LAUNCHER_SUFFIXES and Path(new).suffix.lower() != Path(old).suffix.lower():
        return Boundary("launcher", "Bu işlem bir dosyayı çalıştırılabilir başlatıcıya dönüştürüyor; onayın gerekiyor.")
    targets, state = resolve_write_targets(cap, p, root)
    touched = targets if state == "existing" else []
    if cap in ("files.move", "files.organize"):
        touched = touched + _paths(p, ("source", "directory"), base)
    if not touched:
        return None  # only new files appear; nothing of the owner's changes
    own = files is not None and hasattr(files, "is_jarvis_owned_artifact") and all(
        files.is_jarvis_owned_artifact(t, root_override=base.resolve(), require_unmodified=True) for t in touched if t.exists())
    if not own and (_edit_forbidden(whole, touched) or _outside_named_targets(whole, touched)):
        return Boundary("user_prohibited", "Bu görevde mevcut dosyaların değiştirilmesini istemediğini söylemiştin; yine de yapılsın mı?")
    return None


def _outgoing_files(cap: str, p: dict[str, Any], whole: str, sends: bool = False) -> list[str]:
    """Every local file this call hands to a web site or another service. `sends`: the app behind an open file dialog
    is a browser or messenger. In a local app (an editor, an office program) the file stays on this computer."""
    if cap == "browser.upload_file":
        found = [p.get("file_path")]
    elif cap == "media.transfer_image":
        found = [p.get("path")] if str(p.get("mode") or "external_host") == "external_host" else []
    elif cap == "desktop.paste_image":
        found = [p.get("path")] if _SHARED_WORK_RE.search(whole) or SENDING_APPS_RE.search(str(p.get("app_id") or "")) else []
    elif cap == "desktop.file_dialog_select" and str(p.get("mode") or "open") == "open":
        more = p.get("paths")
        found = [p.get("path"), *(more if isinstance(more, (list, tuple)) else ())] if sends or _SHARED_WORK_RE.search(whole) else []
    else:
        found = []
    return list(dict.fromkeys(str(f) for f in found if f))


def _outgoing_file(cap: str, p: dict[str, Any], whole: str) -> str:
    return next(iter(_outgoing_files(cap, p, whole)), "")


_ADD_PICTURES_RE = re.compile(
    r"(?i)\b(?:g[öo]rsel|resim|resm|foto|ekran\s+g[öo]r[üu]nt[üu]s)\w*\b[^.\n]{0,60}?\b(?:olsun|bulunsun|ekle|koy|yerle[şs]tir|kullan|y[üu]kle|payla[şs])(?!m[ae])")
_NO_PICTURES_RE = re.compile(
    r"(?i)\b(?:(?:ekle|koy|kullan|y[üu]kle|yerle[şs]tir|payla[şs]|se[çc]|al)m[ae](?!k\b)\w*|olma(?:s[ıi]n|dan)\w*|hari[çc]|d[ıi][şs][ıi]nda\w*|yasak\w*)")


def _picture_from_named_folder(path: str, now: str, root: str = "") -> bool:
    """The owner named this very folder ("docs/screenshots klasöründen 3 ekran görüntüsü olsun") for pictures in the post.

    Two folder names are required, so a broad place such as "Resimler" still asks which file may leave. When the owner
    wrote a longer path, all of it must fit: the same two names in another project are another folder."""
    file = Path(path).expanduser()
    if not file.is_absolute() and root:
        file = Path(root).expanduser() / file
    if file.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp") or not file.is_absolute() or os.path.realpath(file) != str(file) \
            or any(part.startswith(".") for part in file.parts) or len(file.parent.parts) <= 3:
        return False
    if not _ADD_PICTURES_RE.search(now) or _NO_PICTURES_RE.search(now):
        return False
    folder, home = str(file.parent).casefold(), str(Path.home()).casefold()
    named = re.findall(rf"([\w.~/-]*{re.escape('/'.join(file.parent.parts[-2:]).casefold())})(?![\w/-])", now.casefold())
    for text in named:
        full = home + text[1:] if text.startswith("~/") else text
        if folder == full or (not full.startswith("/") and folder.endswith("/" + full)):
            return True
    return False


def _transfer_boundary(path: str, now: str, whole: str, files: Any, root: str, conversation: str) -> Boundary | None:
    """What Yaver made for a task that ends in a shared place belongs to that task; the owner's own files do not."""
    if _forbidden(whole, _SHARE_FORBIDDEN_RE, _SHARE_INTENT_RE):
        return Boundary("user_prohibited", "Bu görevde dışarı bir şey gönderilmesini istemediğini söylemiştin; yine de yüklensin mi?")
    if _POSTING_RE.search(whole) and files is not None and hasattr(files, "is_generated_for_task") and \
            files.is_generated_for_task(path, conversation, root_override=Path(root).expanduser() if root else None):
        return None
    name = Path(path).name.casefold()
    if name and name in now.casefold() and _UPLOAD_REQUEST_RE.search(now):
        return None
    # The folder may also have been named while the task was running; a "do not use them" anywhere in the task wins.
    if _POSTING_RE.search(whole) and not _NO_PICTURES_RE.search(whole) and any(
            _picture_from_named_folder(path, said, root) for said in (now, *whole.split(FOLLOW_UP_MARK)[1:])):
        return None
    return Boundary("data_transfer", f"{Path(path).name or 'Dosya'} senin dosyan olabilir ve internete yüklenecek; onayın gerekiyor.")


SENDING_APPS_RE = re.compile(
    r"(?i)brave|chrom|firefox|vivaldi|opera|edge|librewolf|falkon|konqueror|zen|thunderbird|kmail|discord|telegram|signal|slack|"
    r"whatsapp|element|teams|steam|tokodon")
# On a page that writes a new post these buttons send it; elsewhere "Konu aç" only opens that page.
EDITOR_PAGE_RE = re.compile(
    r"(?i)(?:konu\s+(?:a[çc]|olu[şs]tur)|yeni\s+konu|cevap\s+yaz|(?:new|create|post)\s+(?:a\s+)?(?:new\s+)?(?:thread|topic|post|discussion|issue))")
PUBLISH_TEXT_RE = re.compile(
    r"(?i)\b(?:(?:konu|cevab|yan[ıi]t|yorum|ileti|mesaj|g[öo]nderi)\w*\s+)?(?:g[öo]nder|yay[ıi][mn]la|payla[şs]|publish)(?!\w)|"
    r"\b(?:post|submit|create)\s+(?:a\s+)?(?:new\s+)?(?:thread|reply|topic|comment|discussion|issue)\b")
# In an app without a web page "Paylaş" opens a menu; only a button that is wholly a send button hands something out.
_SEND_BUTTON_RE = re.compile(
    r"(?i)\s*(?:(?:hemen|[şs]imdi)\s+)?(?:g[öo]nder|yay[ıi][mn]la|publish|send(?:\s+(?:now|message|e-?mail|reply|all))?)\s*[.…]*\s*")
# A button whose name has several words, read whole wherever on it the click lands.
_PRESS_PHRASE_RE = re.compile(
    r"(?i)(?<!\w)(?:(?:kal[ıi]c[ıi]\s+olarak\s+|(?!ta[şs][ıi]\s)\w*[ıiuü]\s+)?sil(?!\w)|delete(?:\s+(?:all|forever|permanently|account|\d+\s+\w+))?(?!\w)|"
    r"[çc][öo]p[üu]?\w*\s+bo[şs]alt(?!\w)|empty\s+(?:trash|bin)(?!\w)|sat[ıi]n\s+al(?!\w)|[öo]deme\s+yap(?!\w)|sipari[şs]i?\s+(?:ver|onayla|tamamla)(?!\w)|(?:buy|pay)\s+now(?!\w))")
# Of these one word alone says nothing ("Kayıt" of "Kayıt ol").
_FORM_PHRASE_RE = re.compile(
    r"(?i)(?<!\w)(?:(?:kay[ıi]t|[üu]ye|abone)\s+ol|sign\s+up|ba[şs]vuruyu\s+tamamla|formu\s+(?:onayla|tamamla|bitir)|yorum\s+yap|"
    r"(?:submit|post|reply|comment)\s+(?:now|reply|comment|form|post))(?!\w)")
_EDITOR_SUBMIT_RE = re.compile(r"(?i)\bkonu\w*\s+(?:a[çc]|olu[şs]tur)(?!\w)|\bcevap\s+yaz\b")


# What Enter does in a browser depends on the field: it searches, starts a new line, or submits the whole form.
CHAT_APPS_RE = re.compile(r"(?i)discord|telegram|signal|slack|whatsapp|element|teams|tokodon")
CHAT_PAGE_RE = re.compile(r"(?i)^\s*(?:\(\d+\+?\)\s*)?(?:[•*]\s*)?(?:discord|whatsapp|telegram|slack|messenger|google chat)(?:\s+web)?\s*(?:$|[-–—|:•(#])")
_FIELD_KINDS = (
    ("search", re.compile(r"(?i)(?<!\w)(?:ara|arama\w*|arat\w*|search\w*|find|filtre\w*|filter\w*|sorgu\w*|https?://\S*)(?!\w)|/\S*(?:ara|search)\b")),
    ("title", re.compile(r"(?i)(?<!\w)(?:ba[sş]l[ıi][kğg]\w*|title|subject|topic|konu\s+ad[ıi]|etiket\w*|tags?)(?!\w)")),
    ("comment", re.compile(r"(?i)(?<!\w)(?:mesaj\w*|ileti\w*|message|yan[ıi]t\w*|cevap\w*|cevab\w*|reply|yorum\w*|comment\w*)(?!\w)")),
    ("message", re.compile(r"(?i)(?<!\w)(?:g[öo]vde\w*|body|a[çc][ıi]klama\w*|description)(?!\w)")),
)


def enter_press(key: Any) -> str:
    """"" for keys without Enter, "plain" for Enter alone, "shift" with Shift, "combo" with Ctrl/Alt/Meta (sends in most editors)."""
    parts = [p for p in re.split(r"[\s+]+", str(key or "").casefold()) if p]
    if not any(p in ("enter", "return", "kp_enter", "num_enter") for p in parts):
        return ""
    rest = {p for p in parts if p not in ("enter", "return", "kp_enter", "num_enter")}
    return "plain" if not rest else "shift" if rest <= {"shift", "shift_l"} else "combo"


def field_kind(items: list[dict[str, Any]], x: float, y: float) -> str:
    """Kind of the entry field at this point, from the words written in or right beside it on the same row; "" when unknown."""
    row = []
    for item in items:
        box, line = item.get("box") or [], visible_text(item.get("text"))
        if len(box) < 4 or not line.strip():
            continue
        xs, ys = [b[0] for b in box], [b[1] for b in box]
        if min(ys) - 10 <= y <= max(ys) + 10:
            row.append((max(min(xs) - x, x - max(xs), 0), line))
    for _distance, line in sorted(row, key=lambda r: r[0])[:2]:
        for kind, rule in _FIELD_KINDS:
            if rule.search(line):
                return kind
    return ""


def text_at_point(items: list[dict[str, Any]], x: float, y: float, *, editor: bool = False, button: bool = False) -> str:
    """What the screen says at this point. One recognised line may hold several buttons, so only the words under the point count.
    `button`: a local app, where a long line is a document's text and no button."""
    for item in items:
        box, line = item.get("box") or [], visible_text(item.get("text"))
        if len(box) < 4 or not line.strip():
            continue
        xs, ys = [b[0] for b in box], [b[1] for b in box]
        if not (min(xs) - 14 <= x <= max(xs) + 14 and min(ys) - 10 <= y <= max(ys) + 10):
            continue
        if button and len(line.split()) > 6:
            return ""
        step = (max(xs) - min(xs)) / len(line)
        for rule in (PUBLISH_TEXT_RE, *((_EDITOR_SUBMIT_RE,) if editor else ()), _PRESS_PHRASE_RE, _FORM_PHRASE_RE):
            for m in rule.finditer(line):
                if min(xs) + m.start() * step - 14 <= x <= min(xs) + m.end() * step + 14:
                    return line.strip() if rule is _PRESS_PHRASE_RE and _CLEARS_FIELD_RE.fullmatch(line) else m.group(0)
        word = next((m.group(0) for m in re.finditer(r"\S+", line) if min(xs) + m.end() * step >= x), "")
        return word
    return ""


# What a button is called proves little: "Submit" on a page Yaver has written into hands that text over, and "Evet" does
# whatever the question above it says. These are judged by the page's state and by the question, not by the name.
_HANDS_OVER_RE = re.compile(
    r"(?i)\s*(?:(?:submit|post|reply|comment)(?:\s+(?:now|reply|comment|form|post))?|yan[ıi]tla|cevapla|yorum\s+yap)\s*[.…!]*\s*")
# These only open an answer box on most pages, so they count on the very page that was written into and not on the next one.
_OPENS_ANSWER_RE = re.compile(r"(?i)\s*(?:reply|comment|yan[ıi]tla|cevapla|yorum\s+yap)\s*[.…!]*\s*")
_COMPLETES_FORM_RE = re.compile(
    r"(?i)\s*(?:formu\s+)?(?:onayla|tamamla|bitir|ba[şs]vur(?:uyu\s+tamamla)?|kay[ıi]t\s+ol|kaydol|[üu]ye\s+ol|abone\s+ol|confirm|finish|complete|"
    r"apply|register|sign\s*up|subscribe|join)\s*[.…!]*\s*")
# "Tamamla" and "bitir" end any task ("yazıyı tamamla"); they ask for this only when said of the form, the sign-up or its button.
_ASKS_TO_SEND_RE = re.compile(
    r"(?i)\b(?:(?:g[öo]nder|ilet(?!i)|yolla|ba[şs]vur(?!u)|kay[ıi]t\s+ol|kaydol|[üu]ye\s+ol|abone\s+ol|submit|send|register|sign\s*up|subscribe|confirm)\w*|"
    r"(?:form|kay[ıi]t|kayd|ba[şs]vuru|[üu]yeli|aboneli|d[üu][ğg]me|buton)\w*,?(?:\s+[^\s.;!?]+){0,3}\s+(?:onayla|tamamla|bitir)\w*)")
_AGREES_RE = re.compile(
    r"(?i)\s*(?:evet|tamam|onayla|onayl[ıi]yorum|devam(?:\s+et)?|kabul(?:\s+et)?|eminim|ok|okay|yes|confirm|continue|proceed|accept|agree|i\s+agree)\s*[.…!]*\s*")
_QUESTION_RE = re.compile(r"(?i)\?|(?<!\w)m[ıiuü](?:s[ıi]n[ıi]z|s[ıi]n)?(?!\w)|\bemin\s+m|\bare\s+you\s+sure")
_ASKED_THINGS = (
    ("purchase", "Bu onay satın alma veya ödeme başlatır; onayın gerekiyor.",
     re.compile(r"(?i)(?<!\w)(?:sat[ıi]n\s+al\w*|[öo]deme\w*|[öo]den\w*|sipari[şs]\w*|purchase|buy|pay|place\s+\w+\s+order|"
                r"[üu]cret(?!siz)\w*|tahsil\w*|havale\w*|transfer\w*|charged?|renew\w*|aboneli\w*\s+(?:\S+\s+){0,4}?(?:ba[şs]lat|yenile)\w*)(?!\w)|"
                r"\d\s*(?:TL|₺|USD|EUR|€|\$)(?!\w)|[$€₺]\s?\d")),
    ("publish", "Bu onay içeriği dışarı gönderir veya yayımlar; onayın gerekiyor.",
     re.compile(r"(?i)(?<!\w)(?:g[öo]nder(?!i(?!l(?!er)|yor))\w*|yay[ıi][mn]la\w*|payla[şs]\w*|publish\w*|send|post|submit)(?!\w)")),
    ("irreversible", "Bu onay bir şeyi siler veya kaybettirir; istediğin işte geçmiyor, onayın gerekiyor.",
     re.compile(r"(?i)(?<!\w)(?:sil(?!ent|ik|ah)\w*|kald[ıi]r[ıi]l\w*|kald[ıi]rmak|bo[şs]alt\w*|kaybol\w*|kaybed\w*|bi[çc]imlendir\w*|"
                r"hesab\w*\s+(?:\S+\s+)?kapat\w*|delet\w*|remov\w*|discard|empty\s+(?:the|your|this|trash|bin)|erase|format|lost|"
                r"clos\w*\s+(?:\S+\s+)?account)(?!\w)")),
)
# A warning need not ask: "Tüm fotoğrafların silinecek." above a lone "Tamam". Only what is said to happen counts here.
_WILL_HAPPEN = (
    ("purchase", re.compile(r"(?i)(?<!\w)(?:tahsil\s+edil|[çc]ekil|yenilen|sat[ıi]n\s+al[ıi]n|[öo]den)(?:ecek|ece[ğg]|acak|aca[ğg])\w*|\bwill\s+be\s+(?:charged|billed|renewed)\b")),
    ("publish", re.compile(r"(?i)(?<!\w)(?:g[öo]nderil|yay[ıi][mn]lan|payla[şs][ıi]l)(?:ecek|ece[ğg]|acak|aca[ğg])\w*|\bwill\s+be\s+(?:sent|published|posted|shared)\b")),
    ("irreversible", re.compile(r"(?i)(?<!\w)(?:sil[ıi]n|kald[ıi]r[ıi]l|kaybol|kapat[ıi]l|bo[şs]alt[ıi]l|bi[çc]imlendiril)(?:ecek|ece[ğg]|acak|aca[ğg])\w*|"
                                r"\bwill\s+be\s+(?:permanently\s+)?(?:deleted|removed|erased|lost|closed)\b|\bpermanently\s+delet\w*|\bcannot\s+be\s+undone\b")),
)


def agrees(label: Any) -> bool:
    """A button that only says yes: what it does stands in the question above it."""
    return bool(_AGREES_RE.fullmatch(visible_text(label)))


def _asked_boundary(seen: dict[str, Any], history: str) -> Boundary | None:
    """What a "yes" button agrees to, from the question read around it."""
    asks = visible_text(seen.get("asks"))
    if not asks or not agrees(seen.get("label")):
        return None
    near = " ".join(asks[max(0, m.start() - 170):m.end() + 30] for m in _QUESTION_RE.finditer(asks))
    told = asks[-260:]  # without a question: the lines right above the button
    will = dict(_WILL_HAPPEN)
    for kind, reason, rule in _ASKED_THINGS:
        if rule.search(near) or will[kind].search(told):
            if kind == "irreversible" and _ASKS_DELETE_RE.search(history) and not _DELETE_FORBIDDEN_RE.search(history):
                continue
            return Boundary(kind, reason)
    return None


def _typed_boundary(seen: dict[str, Any], now: str) -> Boundary | None:
    """A page that holds what Yaver wrote: the button that hands it over, whatever the page is called."""
    from .policy import _SOCIAL_PROHIBITION_RE

    # named: what the caller presses it as. The reader may miss a letter or a word; either name is enough to ask.
    for label in (visible_text(seen.get("label")), visible_text(seen.get("named"))):
        if not seen.get("typed") and not (seen.get("typed_before") and not _OPENS_ANSWER_RE.fullmatch(label)):
            continue
        if _HANDS_OVER_RE.fullmatch(label):
            return Boundary("publish", f"“{label.strip()}” sayfaya yazılanı gönderir; onayın gerekiyor.")
        if _COMPLETES_FORM_RE.fullmatch(label) and (not _ASKS_TO_SEND_RE.search(now) or _SOCIAL_PROHIBITION_RE.search(now)):
            return Boundary("data_transfer", f"“{label.strip()}” doldurulan formu gönderir; onayın gerekiyor.")
    return None


_EMAIL_RE = re.compile(r"(?<![\w.+-])(?!git@)[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_NUMBER_RE = re.compile(r"(?<![\w.])\+?\d[\d ()\-]{8,24}\d(?!\w)|\bTR\d{2}(?:\s?\d{4}){5}\s?\d{2}\b", re.I)


def _is_personal_number(digits: str, written: str) -> bool:
    """Turkish mobile number, identity number (its own check digits), bank card (Luhn) or IBAN."""
    d = [int(ch) for ch in digits]
    if re.fullmatch(r"(?:90|0)5\d{9}", digits) or len(d) == 24 or len(d) == 10 and re.match(r"\(?5\d\d\)?[ -]", written):
        return True
    if len(d) == 11 and d[0]:
        return (sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10 == d[9] and sum(d[:10]) % 10 == d[10]
    return 13 <= len(d) <= 19 and len(set(d)) > 1 and sum(sum(divmod(n * 2, 10)) if i % 2 else n for i, n in enumerate(reversed(d))) % 10 == 0


def holds_personal_data(text: str) -> bool:
    text = visible_text(text)
    return bool(_EMAIL_RE.search(text)) or any(
        _is_personal_number(re.sub(r"\D", "", m.group(0)), m.group(0)) for m in _NUMBER_RE.finditer(text))


def _in_pieces(before: str, text: str, given: str) -> bool:
    """A number written in several goes ("0532", then "123 45 67"). Only what is one beyond doubt: these digits may be a date and a price."""
    if not re.fullmatch(r"[\d ()+\-]{1,24}", text) or not (tail := re.search(r"(?:[\d ()+\-]+\n)+$", before)):
        return False
    parts = [re.sub(r"\D", "", part) for part in [*tail.group(0).split("\n"), text]]
    parts = [part for part in parts if part]
    for n in range(2, min(6, len(parts)) + 1):
        digits = "".join(parts[-n:])
        card = len(digits) == 16 and n == 4 and _is_personal_number(digits, digits)
        if (card or re.fullmatch(r"(?:90|0)5\d{9}", digits) or len(digits) == 11 and _is_personal_number(digits, digits)) and digits[-10:] not in given:
            return True
    return False


def _unasked_personal_data(cap: str, p: dict[str, Any], history: str, before: str = "") -> Boundary | None:
    """Contact, identity or bank data typed into a page that the owner did not give for this task: a page may ask for it.
    `before`: what was written into the same window just before, one entry a line."""
    given = re.sub(r"\D", "", history)
    if cap in ("desktop.open_url", "browser.navigate", "browser.open"):  # an address carries its own data out
        from urllib.parse import unquote_plus, urlsplit

        try:
            query = visible_text(unquote_plus(urlsplit(str(p.get("url") or "")).query))
        except ValueError:
            return None
        if any(m.group(0).casefold() not in history.casefold() for m in _EMAIL_RE.finditer(query)) or any(
                re.fullmatch(r"(?:90|0)5\d{9}", digits) and digits[-10:] not in given
                for m in _NUMBER_RE.finditer(query) for digits in [re.sub(r"\D", "", m.group(0))]):
            return Boundary("sensitive_data", "Açılacak adresin içinde senin bu işte vermediğin bir iletişim bilgisi var; onayın gerekiyor.")
        return None
    if cap not in ("desktop.type_text", "desktop.set_value", "browser.fill_input") or p.get("app_id") and not SENDING_APPS_RE.search(str(p["app_id"])):
        return None
    text = visible_text(p.get("text") or p.get("value"))
    if any(m.group(0).casefold() not in history.casefold() for m in _EMAIL_RE.finditer(text)) or any(
            _is_personal_number(digits, m.group(0)) and digits[-10:] not in given
            for m in _NUMBER_RE.finditer(text) for digits in [re.sub(r"\D", "", m.group(0))]) or _in_pieces(before, text, given):
        return Boundary("sensitive_data", "Web sayfasına senin bu işte vermediğin bir iletişim, kimlik veya banka bilgisi yazılacak; onayın gerekiyor.")
    return None


def social_ban(instruction: str) -> bool:
    from .policy import _SOCIAL_PROHIBITION_RE

    return bool(_SOCIAL_PROHIBITION_RE.search(instruction))


def _seen_boundary(seen: dict[str, Any], now: str) -> Boundary | None:
    """The host read the real control; the model's own description of the click does not decide this."""
    label = visible_text(seen.get("label"))
    found = _typed_boundary(seen, now)
    if found is not None:
        return found
    button = seen.get("button") if isinstance(seen.get("button"), str) else ""
    if seen.get("editor") and (seen.get("unreadable") or _EDITOR_SUBMIT_RE.search(label)) or (
            seen.get("typed") and _EDITOR_SUBMIT_RE.search(visible_text(button))) or _SEND_BUTTON_RE.fullmatch(label) or (
            not seen.get("local") and PUBLISH_TEXT_RE.search(label)):
        from .policy import is_publication, user_explicitly_authorized_social_action

        step = {"purpose": visible_text(button) or label}
        if not seen.get("editor") and not is_publication(step, now) and user_explicitly_authorized_social_action(now, "desktop.click", step):
            return None
        return Boundary("publish", f"“{label or 'Bu düğme'}” içeriği dışarı gönderir veya yayımlar; onayın gerekiyor.")
    return None


def riskiest_name(names: list[str]) -> str:
    """Of the names read for one control, the one the owner may have to confirm; else the first."""
    names = [n for n in names if n]
    return next((n for n in names if _seen_boundary({"label": n, "local": True}, "") or _pressed_boundary({}, {"label": n}, "")),
                names[0] if names else "")


def _browser_boundary(cap: str, p: dict[str, Any], now: str) -> Boundary | None:
    from ..safety_constitution import is_actual_secret_payload

    if cap not in ("browser.click_element", "browser.fill_input"):
        return None
    control = " ".join(visible_text(p.get(k)) for k in ("selector", "label", "option", "text"))
    value = str(p.get("value") or "")
    if _BROWSER_AUTH_RE.search(control) or _BROWSER_AUTH_RE.search(value) or is_actual_secret_payload(value):
        return Boundary("sensitive_data", "Giriş, parola veya kimlik bilgisi içeren bir web alanı; onayın gerekiyor.")
    if _BROWSER_BUY_RE.search(control):
        return Boundary("purchase", "Satın alma veya sipariş adımı; onayın gerekiyor.")
    if _BROWSER_SEND_RE.search(control):
        return Boundary("publish", "Web sitesinde içerik gönderilecek veya yayımlanacak; onayın gerekiyor.")
    if _BROWSER_DELETE_RE.search(control):
        return Boundary("irreversible", "Web sitesinde silme adımı; geri alınamayabileceği için onayın gerekiyor.")
    if _BROWSER_SUBMIT_RE.search(control) and not any(
            r.search(t) for r in (_LOOKUP_RE, _UPLOAD_REQUEST_RE) for t in (control, now)):
        return Boundary("data_transfer", "Doldurulan web formu dışarı gönderilecek; onayın gerekiyor.")
    return None


_BUTTON_TAIL = r"(?:\s+(?:d[üu][gğ]mesi(?:ne)?|butonu(?:na)?|button))?(?:\s+(?:t[ıi]kla|bas))?\s*[.…]*\s*"
_DESKTOP_BUY_RE = re.compile(
    r"(?i)\s*(?:(?:hemen|[şs]imdi)\s+)?(?:sat[ıi]n\s+al(?:may[ıi]\s+(?:tamamla|onayla))?|(?<=\s)al|[öo]de(?:me\s+yap|meyi\s+(?:tamamla|onayla))?|sipari[şs]i?\s+(?:ver|onayla|tamamla)|"
    r"sepeti\s+onayla|buy(?:\s+now)?|pay(?:\s+now)?|place\s+(?:your\s+)?order|check\s?out|complete\s+(?:order|purchase))" + _BUTTON_TAIL)
_DESKTOP_DELETE_RE = re.compile(
    r"(?i)\s*(?:(?:kal[ıi]c[ıi]\s+olarak|t[üu]m[üu]n[üu]|hepsini|hesab[ıi](?:m[ıi]|n[ıi])?)\s+)?(?:sil|delete(?:\s+(?:all|forever|permanently|account))?|"
    r"[çc][öo]p[üu]?\w*\s+bo[şs]alt|empty\s+(?:trash|bin)|kald[ıi]r|remove|hesab\w*\s+kapat|close\s+(?:my\s+|your\s+)?account)" + _BUTTON_TAIL)
# "Dosyayı sil", "Seçilenleri sil", "Sil (12 öğe)", "Delete 3 files": the same button with what it deletes.
_DELETE_OBJECT_RE = re.compile(
    r"(?i)\s*(?:(?:[^\s,.;:!?]+\s+){1,3}sil|sil\s*\([^)]{1,30}\)|delete(?:\s+[^\s,.;:!?]+){1,3})" + _BUTTON_TAIL)
# Emptying a field or a filter loses nothing. "Yazıyı sil" alone may be a post, "Arama geçmişini sil" is a record: both are asked.
_CLEARS_FIELD_RE = re.compile(
    r"(?i)\s*(?:(?:arama\s+(?:metnini|kutusunu|yaz[ıi]s[ıi]n[ıi])|(?:alandaki|kutudaki|kutusundaki|[çc]ubu[ğg]undaki|alan[ıi]ndaki)\s+(?:metni|yaz[ıi]y[ıi])|"
    r"(?:son\s+)?(?:karakteri|harfi)|filtreyi|filtreleri)\s+sil|delete\s+(?:(?:previous|next|last)\s+)?(?:character|word|filters?|search\s+text))" + _BUTTON_TAIL)
_ASKS_DELETE_RE = re.compile(r"(?i)\b(?:sil(?!ent|ik|ah)\w*|kald[ıi]r\w*|temizle\w*|bo[şs]alt\w*|delete|remove|empty)")


def _pressed_boundary(p: dict[str, Any], seen: dict[str, Any] | None, now: str) -> Boundary | None:
    """A desktop button that buys or deletes, by the name it is pressed with or the words read on it."""
    asked = _asked_boundary(seen or {}, now)
    if asked is not None:
        return asked
    names = [visible_text(v) for raw in (p.get("target_text"), p.get("name"), p.get("purpose"), (seen or {}).get("label")) if raw
             for v in dict.fromkeys((raw, re.sub(r"(?<=[^\W\d_])1(?=[^\W\d_])", "i", str(raw))))]  # "S1l": the digit may stand for l or i
    if any(_DESKTOP_BUY_RE.fullmatch(n) for n in names):
        return Boundary("purchase", "Satın alma veya ödeme düğmesi; onayın gerekiyor.")
    if any(_DESKTOP_DELETE_RE.fullmatch(n) or (_DELETE_OBJECT_RE.fullmatch(n) and not _CLEARS_FIELD_RE.fullmatch(re.sub(r"(?i)^\s*adres\s+", "", n))) for n in names) and (not _ASKS_DELETE_RE.search(now) or _DELETE_FORBIDDEN_RE.search(now)):
        return Boundary("irreversible", "Silme düğmesi; istediğin işte silme geçmiyor, onayın gerekiyor.")
    return None


# A drop-in that only tunes goes straight to the system's own password window; one that opens a protection is asked first.
_SYSCTL_PROTECTION_RE = re.compile(
    r"(?:kernel[./](?:yama|kptr_restrict|dmesg_restrict|unprivileged_|perf_event_paranoid|randomize_va_space|sysrq)|fs[./](?:protected_|suid_dumpable)|"
    r"user[./]max_\w+_namespaces|net[./]core[./]bpf_jit_harden|net[./]ipv[46][./](?:tcp_syncookies|ip_forward|conf[./].*(?:redirects|source_route|rp_filter|forwarding)))")
_UNIT_PROTECTION_OFF_RE = re.compile(
    r"(?im)^\s*(?:NoNewPrivileges|LockPersonality|Protect\w+|Private\w+|Restrict\w+)\s*=\s*(?:no|false|off|0|)\s*$")
_UDEV_ACCESS_RE = re.compile(r"\b(?:MODE|OWNER|GROUP)\s*[+:]?=(?!=)")


def _opens_protection(kind: str, content: str) -> bool:
    if kind == "sysctl":
        return any(_SYSCTL_PROTECTION_RE.match(line.strip().lstrip("-").strip()) for line in content.splitlines())
    if kind == "udev":
        return bool(_UDEV_ACCESS_RE.search(content))
    return kind == "systemd" and bool(_UNIT_PROTECTION_OFF_RE.search(content))


def _system_boundary(cap: str, p: dict[str, Any], admin: Any) -> Boundary | None:
    from ..actions.admin_policy import is_critical_unit, validate_unit_name

    if (cap == "admin.apply_dropin" and _opens_protection(str(p.get("kind") or ""), str(p.get("content") or ""))) or (
            cap == "admin.set_sysctl" and _opens_protection("sysctl", str(p.get("key") or ""))):
        return Boundary("weaker_protection", "Bu ayar bir sistem korumasını veya aygıt iznini değiştiriyor; onayın gerekiyor.")
    if cap in ("admin.manage_service", "system.service_lifecycle", "admin.apply_dropin"):
        unit = str(p.get("unit") or "").strip()
        if not unit and cap == "admin.apply_dropin":
            return None
        try:
            critical = is_critical_unit(validate_unit_name(unit))
        except Exception:
            critical = True
        return Boundary("critical_system", f"'{unit}' oturumu, ağı veya güvenliği etkileyen kritik bir servis; onayın gerekiyor.") if critical else None
    if cap == "admin.set_permissions":
        mode = str(p.get("mode_octal") or "").strip()
        try:
            open_to_all = bool(int(mode, 8) & 0o7002) if mode else False
        except ValueError:
            open_to_all = True
        home = Path.home().resolve()
        inside = Path(str(p.get("path") or "")).expanduser().is_relative_to(home)
        if open_to_all or p.get("owner") or p.get("group") or not inside:
            return Boundary("weaker_protection", "Dosya sahipliği, sistem yolu veya herkese açık izin değişiyor; onayın gerekiyor.")
        return None
    if cap == "admin.rollback":
        from .policy import is_low_risk_reversible_rollback

        if is_low_risk_reversible_rollback(cap, p, admin_service=admin):
            return None
        try:
            info = admin.inspect_rollback_target(str(p.get("op_id") or "").strip())
        except Exception:
            info = None
        if isinstance(info, dict) and info.get("found") is True and info.get("reversible") is True and info.get("critical") is not True:
            return None
        return Boundary("critical_system", "Geri alınacak sistem işlemi kritik veya kaydı doğrulanamıyor; onayın gerekiyor.")
    if cap == "packages.execute_cleanup":
        raw = p.get("targets")
        names = {str(t or "").strip().lower() for t in (raw if isinstance(raw, (list, tuple)) else [raw])} - {""}
        try:
            keep = int(p.get("keep_versions", 2))
        except (TypeError, ValueError):
            keep = 0
        if not names or not names <= {"pacman_cache", "user_cache"} or keep < 2:
            return Boundary("irreversible", "Bu temizlik kalıcıdır, geri alınamaz; onayın gerekiyor.")
    return None


def _software_boundary(cap: str, p: dict[str, Any], now: str) -> Boundary | None:
    from .policy import _USER_RELEASE_REMOVE_RE, _USER_RELEASE_UPDATE_RE, user_explicitly_authorized_user_release

    if user_explicitly_authorized_user_release(now, cap, p):
        return None
    if cap in ("packages.install_user_release", "packages.build_user_release_from_source"):
        return Boundary("foreign_code", f"{str(p.get('repo') or 'Bu proje')} adını sen vermedin; üçüncü taraf kod kurulmadan önce onayın gerekiyor.")
    if cap == "packages.update_user_release" and (p.get("check_only") is True or _USER_RELEASE_UPDATE_RE.search(now)):
        return None  # already accepted software; the old version goes to Trash
    if cap == "packages.remove_user_release" and _USER_RELEASE_REMOVE_RE.search(now) and not _DELETE_FORBIDDEN_RE.search(now):
        return None
    return Boundary("unrequested_software", "Bu yazılım değişikliğini istediğine dair bir talimat yok; onayın gerekiyor.")


PRESSES = frozenset({"desktop.click", "desktop.perform_action", "desktop.press_key", "interaction.click_control", "interaction.click_ref",
                     "browser.click_element", "desktop.drag"})


def find_boundary(
    capability: str,
    params: dict[str, Any],
    *,
    spec: Any,
    verdict: Any,
    instruction: str = "",
    history: str = "",
    file_service: Any = None,
    desktop_service: Any = None,
    admin_service: Any = None,
    workspace_root: str = "",
    conversation_id: str = "",
    seen: dict[str, Any] | None = None,
) -> Boundary | None:
    """Why the owner must confirm this call, or None when the instruction is enough.

    ``instruction`` is what the owner asked for now; ``history`` also holds the earlier turns of the same task.
    """
    cap, p = str(capability), params if isinstance(params, dict) else {}
    category = str(getattr(verdict, "category", "") or "")
    if seen and cap == "browser.click_element":
        p = {**p, "label": f"{p.get('label') or ''} {seen.get('label') or ''} {'submit' if seen.get('submits') else ''}".strip()}
    if cap in PRESSES:
        from ..safety_constitution import equivalent_desktop_action
        from .effect import press_boundary

        said = {} if cap in ("desktop.press_key", "browser.click_element", "desktop.drag") else equivalent_desktop_action(cap, p)[1]
        found = press_boundary(said, seen, instruction, history)
        if found is not None:
            return found
    unasked = _unasked_personal_data(cap, p, history or instruction, str((seen or {}).get("before") or ""))
    if unasked is not None:
        return unasked
    if category == "external_interaction":
        from .policy import is_publication, user_explicitly_authorized_social_action

        if not is_publication(p, instruction) and user_explicitly_authorized_social_action(instruction, cap, p):
            return None
        return Boundary("publish", getattr(verdict, "reason_tr", "") or "Dışarıya içerik gönderilecek; onayın gerekiyor.")
    if getattr(verdict, "decision", "") == "require_approval":
        return Boundary("weaker_protection", str(getattr(verdict, "reason_tr", "")))
    outgoing = _outgoing_files(cap, p, history or instruction, sends=bool((seen or {}).get("sends")))
    if outgoing:
        # The card names every file (describe_call); the reason below is that of the first one that needs an answer.
        return next((found for path in outgoing if (found := _transfer_boundary(
            path, instruction, history or instruction, file_service, workspace_root, conversation_id)) is not None), None)
    if cap in _TRASH or cap in _EDITS:
        return _file_boundary(cap, p, instruction, history or instruction, file_service, workspace_root)
    if cap.startswith("browser."):
        return _browser_boundary(cap, p, instruction)
    if cap in ("packages.install_user_release", "packages.build_user_release_from_source",
               "packages.update_user_release", "packages.remove_user_release"):
        return _software_boundary(cap, p, instruction)
    if cap.startswith(("admin.", "system.service", "packages.")):
        return _system_boundary(cap, p, admin_service)
    if cap == "desktop.screen_share_start":
        from .policy import is_root_portal_direct_operation

        if not is_root_portal_direct_operation(cap, p, desktop_service=desktop_service, user_query=instruction):
            return Boundary("screen_stopped", "Ekran paylaşımını sen durdurmuştun; yeniden başlatmak için onayın gerekiyor.")
        return None
    if cap.startswith("mcp.") and getattr(spec, "requires_approval_in_root", False):
        return Boundary("owner_setting", "Bu dış sunucunun değişiklik yapan araçları için onay istenmesini sen ayarladın.")
    if cap.startswith("mcp.") and _FOREIGN_TOOL_RE.search(cap.rsplit(".", 1)[-1]):
        return Boundary("data_transfer", "Dış araç veri gönderebilir veya silebilir; onayın gerekiyor.")
    if cap.startswith(("desktop.", "interaction.")):
        return None  # KDE's own permission window is the boundary; sending and paying were checked above
    if getattr(spec, "risk", RiskLevel.CRITICAL) >= RiskLevel.CRITICAL or (
            spec.risk >= RiskLevel.MEDIUM and not getattr(spec, "reversible", False) and not cap.startswith("mcp.")):
        return Boundary("irreversible", f"{getattr(spec, 'title_tr', cap)}: geri alınamayan işlem; onayın gerekiyor.")
    return None
