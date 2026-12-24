"""What the owner's own words forbid on the system: services, power, packages, kernel settings, permissions, the desktop.

An explicit ban is final. No card is offered for it and no other route (a batch, an automation, a plan, a button, a terminal)
may do the same thing; only a new sentence of the owner that asks for that very thing lifts it. When the same sentence both
asks and forbids, or nobody can tell what "dokunma" was about, the owner is asked. The model's words never count here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import re
from typing import Any, Iterable

HARD, ASK, FREE = "hard", "ask", ""

_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def fold(text: Any) -> str:
    """Lower case without Turkish marks: "DEĞİŞTİRME", "değiştirme" and "degistirme" are one word."""
    s = str(text or "").replace("İ", "i").replace("I", "i").replace("’", "'").lower().replace("i\u0307", "i")
    return re.sub(r"\bsistem\s+dosya\w*", "sistem", s.translate(_FOLD))  # system files are the system, not the owner's documents


def _as_written(message: str, quote: str) -> str:
    """The same words with the owner's own letters: "Hiçbir servise dokunma", not "hicbir servise dokunma"."""
    letters = "".join(fold(c)[:1] or " " for c in message)
    at = letters.find(quote)
    return message[at:at + len(quote)] if at >= 0 else quote


# ---- What a call does -------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Call:
    domain: str
    kind: str = "any"  # on | off | restart | install | remove | update | any
    targets: tuple[str, ...] = ()
    sure: bool = True  # False: it may well be this change; against a ban the owner is asked then, instead of a refusal


_SERVICE_KIND = {"start": "on", "enable": "on", "stop": "off", "disable": "off", "restart": "restart", "reload": "restart"}
_PACKAGE_KIND = {
    "packages.prepare_install": "install", "packages.install_user_release": "install", "packages.build_user_release_from_source": "install",
    "packages.run_user_release": "any", "packages.prepare_uninstall": "remove", "packages.remove_user_release": "remove",
    "packages.execute_cleanup": "remove", "packages.prepare_app_update": "update", "packages.prepare_system_update": "update",
    "packages.update_user_release": "update", "packages.repair_user_release_launcher": "any",
}
_NO_TARGET = frozenset("service timer socket target system user daemon manager local org kde www com desktop net session settings".split())
_SYSTEM_COMMAND_RE = re.compile(
    r"\b(?:(?P<service>systemctl|service|loginctl|rc-service)|(?P<power>powerprofilesctl|cpupower|tuned-adm|x86_energy_perf_policy|ryzenadj|tlp)|"
    r"(?P<packages>pacman|pamac|yay|paru|apt|apt-get|dnf|zypper|flatpak|snap|dpkg|rpm|makepkg|(?:pip3?|pipx|npm|cargo|gem)\s+(?:-\S+\s+)*(?:install|uninstall|i|update|remove)\b)|"
    r"(?P<kernel>sysctl|modprobe|insmod|rmmod|udevadm|mkinitcpio|grub-mkconfig|update-grub|(?:tee|>)\s*(?:-a\s+)?/(?:proc/)?sys/)|"
    r"(?P<rights>chmod|chown|chattr|setfacl|usermod)|"
    r"(?P<desktop>kwriteconfig\d?|plasma-apply-\w+|lookandfeeltool|gsettings\s+(?:set|reset)|dconf\s+(?:write|reset|load))|"
    r"(?P<bus>busctl|dbus-send|gdbus|qdbus\d?)|(?P<stops>p?kill|killall))(?![\w-])")
# The same programs only telling something: "systemctl status bluetooth" is what the owner may have asked for.
_ONLY_TELLS_RE = re.compile(
    r"systemctl(?:\s+--?\S+)*\s+(?:status|show|cat|list-\S+|is-\S+)\b|loginctl(?:\s+(?:list-\S+|show-\S+|\S*status))?\s*(?:$|[\n;|&])|"
    r"powerprofilesctl(?:\s+(?:get|list))?\s*(?:$|[\n;|&])|cpupower\s+\S*info\b|(?:pacman|yay|paru)\s+-(?:q\w*|s[si]+)\b|"
    r"flatpak\s+(?:list|info|search|remotes)\b|(?:apt|dnf|zypper|pamac|snap)\s+(?:list|search|info|show)\b|sysctl\s+(?:-a|-n\s+\S+|[\w.]+)\s*(?:$|[\n;|&])|"
    r"udevadm\s+(?:info|monitor)\b|(?:busctl|qdbus\d?)(?:\s+--?\S+)*\s+(?:list|tree|introspect|status|get-property)\b")
_LINE_HEAD_RE = re.compile(r"(?:^|\n|&&|;)\s*(?:\$\s*)?(?:(?:sudo|run0|pkexec|doas)\s+(?:-\S+\s+)*)?$")
_RUNNER_RE = re.compile(r"krunner")
_TERMINAL_RE = re.compile(r"konsole|yakuake|kitty|alacritty|\bfoot\b|wezterm|ghostty|terminal|kgx|xterm|tilix|ucbirim")
_UNIT_FILE_RE = re.compile(r"/systemd/|\.(?:service|timer|socket|mount)$")
# Buttons that say what they do but not to what: "Yükle" in a store, "Performans" in the battery panel.
_INSTALLS_RE = re.compile(r"(?:simdi\s+|hemen\s+|yine\s+de\s+)?(?:(?P<install>kur|yukle|indir\s+ve\s+kur|install|get)|(?P<remove>kaldir|uninstall|remove)|"
                          r"(?P<update>(?:tumunu\s+|hepsini\s+)?guncelle|(?:update|upgrade)(?:\s+all)?))(?:\s+now)?")
_POWER_LABEL_RE = re.compile(r"(?:high\s+|yuksek\s+)?performan(?:ce|s)|(?:power|battery)\s+sav\w+|balanced|dengeli|(?:guc\s+)?tasarruf\w*")
_STORE_RE = re.compile(r"discover|pamac|octopi|bauh|synaptic|software|yazilim|muon|apper")
_PANEL_RE = re.compile(r"plasmashell|plasma|systemsettings|powerdevil|tuned|corectrl")
# Settings kept in a file: writing it is the same change as pressing the button.
_SETTINGS_FILES = (
    ("power", True, re.compile(r"powerdevil|power-?profiles|/tlp|/tuned")),
    ("desktop", True, re.compile(r"/\.config/(?:kwin\w*|kdeglobals|plasma[\w.-]*|kglobalshortcutsrc|kcminputrc|kscreen\w*|ksplashrc|gtk-\d[^/]*/)|"
                                 r"/\.local/share/(?:plasma|kwin|color-schemes|aurorae|icons|wallpapers)/")),
    ("service", False, re.compile(r"/autostart/")),
    ("system", False, re.compile(r"/environment\.d/|/\.(?:bashrc|bash_profile|profile|zshrc|zprofile|xprofile|pam_environment)$|/config\.fish$")),
)
_PATH_KEYS = ("path", "destination", "destination_dir", "output_path", "save_path", "source", "source_path", "archive_path", "paths", "sources")
_UNDOES = {"svc": ("service",), "cfg": ("service", "kernel"), "sys": ("kernel",), "prm": ("rights",), "pwr": ("power",)}
_PREVIEWS = frozenset({"admin.manage_service", "admin.apply_dropin", "admin.set_sysctl", "admin.set_permissions", "packages.update_user_release",
                       "packages.prepare_system_update", "packages.prepare_install"})
_BUTTON_RE = re.compile(r"\b(?:uygula|kaydet|apply|save)\b")
_DELETES_RE = re.compile(r"\b(?:sil|kaldir|temizle|bosalt|delete|remove|erase|empty|uninstall)\b")
_PRESSES = frozenset({"desktop.click", "desktop.perform_action", "desktop.press_key", "browser.click_element", "desktop.drag", "desktop.set_value"})


# What people call a unit.
_SPOKEN = {"pipewire": ("ses",), "wireplumber": ("ses",), "pulseaudio": ("ses",), "networkmanager": ("ag", "internet", "wifi"), "sshd": ("ssh", "uzak"),
           "cups": ("yazici",), "firewalld": ("duvari",), "ufw": ("duvari",), "nftables": ("duvari",), "timesyncd": ("saat",), "snapper": ("anlik", "snapshot")}


def _names(*values: Any) -> tuple[str, ...]:
    out: list[str] = []
    for value in values:
        for word in re.split(r"[^a-z0-9]+", fold(value)):
            if len(word) >= 3 and word not in _NO_TARGET and word not in out:
                out += (word, *_SPOKEN.get(word, ()))
    return tuple(out)


def _label_kind(words: str) -> str:
    found = next((_STEMS[k] for m in _WANT_RE.finditer(words) if (k := re.sub(r"\s+", " ", m["stem"])) in _STEMS), "")
    return found or next((kind for verb, kind in _ENGLISH_KIND.items() if re.search(rf"\b{verb}", words)), "any")


def _typed(text: str, app: str) -> list[Call]:
    """The changes a written command makes. The model names the window, so a command counts in any program: where it is no terminal
    it may be a note as well, and the owner decides."""
    runs = not app or bool(_TERMINAL_RE.search(app) or _RUNNER_RE.search(app))
    out: list[Call] = []
    for m in _SYSTEM_COMMAND_RE.finditer(text):
        if _ONLY_TELLS_RE.match(text, m.start()) or not runs and not _LINE_HEAD_RE.search(text[:m.start()]):
            continue
        rest = re.split(r"[\n;|&]", text[m.end():])[0][:120]
        targets, kind = _names(rest), next((k for verb, k in _SERVICE_KIND.items() if re.search(rf"\b{verb}\b", rest)), "any")
        if m.lastgroup == "bus":
            domain = "service" if "systemd1" in rest else "power" if re.search(r"power", rest) else "system"
            out.append(Call(domain, "any", targets, runs and domain != "system"))
        elif m.lastgroup == "stops":
            out += [Call("app", "off", targets, runs), Call("service", "off", targets, False)]
        else:
            out.append(Call(m.lastgroup or "system", kind if m.lastgroup == "service" else "any", targets, runs))
    return out


def _settings_files(p: dict[str, Any]) -> list[Call]:
    paths = [str(v) for key in _PATH_KEYS for v in (p[key] if isinstance(p.get(key), (list, tuple)) else [p.get(key)]) if v]
    out = [Call("service", targets=_names(path.rsplit("/", 1)[-1])) for path in paths if _UNIT_FILE_RE.search(fold(path))]
    return out + [Call(domain, "any", _names(path.rsplit("/", 1)[-1]), sure) for path in paths for domain, sure, rule in _SETTINGS_FILES if rule.search(fold(path))]


def calls_of(capability: str, params: dict[str, Any] | None, seen: dict[str, Any] | None = None, *, depth: int = 0) -> list[Call]:
    """The system changes in one tool call; [] for a call that makes none (a preview, a file, a plain click)."""
    from ..safety_constitution import equivalent_desktop_action

    raw = params if isinstance(params, dict) else {}
    cap, p = equivalent_desktop_action(str(capability or ""), raw)
    if cap in _PREVIEWS and (raw.get("preview_only") is True or raw.get("check_only") is True):
        return []
    if cap in ("admin.manage_service", "system.service_lifecycle"):
        return [Call("service", _SERVICE_KIND.get(str(p.get("action") or "").lower(), "any"), _names(p.get("unit")))]
    if cap == "admin.power_profile":
        return [Call("power")]
    if cap == "admin.set_sysctl":
        return [Call("kernel", targets=_names(p.get("key")))]
    if cap == "admin.set_permissions":
        return [Call("rights", targets=_names(str(p.get("path") or "").rsplit("/", 1)[-1]))]
    if cap == "admin.apply_dropin":
        return [Call("service" if str(p.get("kind") or "") == "systemd" else "kernel", targets=_names(p.get("unit"), p.get("name")))]
    if cap == "admin.rollback":
        undone = _UNDOES.get(str(p.get("op_id") or "").split("-")[0], ("service", "kernel", "rights", "power"))
        return [Call(domain) for domain in undone]
    if cap in _PACKAGE_KIND:
        return [Call("packages", _PACKAGE_KIND[cap], _names(p.get("package"), str(p.get("repo") or "").rsplit("/", 1)[-1]))]
    if cap.startswith("kde."):
        kind = "install" if "install" in cap else "remove" if cap.split(".")[1].startswith(("remove", "unpin")) else "any"
        return [Call("desktop", kind, _names(p.get("plugin_id"), p.get("app_name"), p.get("effect_name")))]
    if cap == "guardian.configure":
        return [Call("guardian")]
    if cap == "yaver.update_setting":
        return [Call("yaver", targets=_names(p.get("setting")))]
    if cap in ("desktop.close_app", "desktop.restart_app", "desktop.close_opened_windows"):
        return [Call("app", "restart" if "restart" in cap else "off", _names(p.get("app")))]
    if cap == "desktop.launch_app":
        return [Call("app", "on", _names(p.get("app")))]
    if cap in ("automation.create_task", "desktop.run_batch") and depth < 3:
        out = [Call("automation", "any", _names(p.get("title")))] if cap == "automation.create_task" else []
        for step in p.get("steps") if isinstance(p.get("steps"), list) else ():
            if isinstance(step, dict):
                args = next((step[k] for k in ("params", "arguments", "args") if isinstance(step.get(k), dict)), step)
                name = str(step.get("capability") or step.get("action") or step.get("type") or "")
                out += calls_of(name if "." in name else f"desktop.{name}", args, depth=depth + 1)
        return out
    if cap == "desktop.quick_task":
        words = {"click": ("desktop.click", {"target_text": p.get("name")}), "type_in_new": ("desktop.type_text", {"text": p.get("text"), "app_id": p.get("app")})}
        return calls_of(*words[p["kind"]], depth=depth + 1) if p.get("kind") in words and depth < 3 else []
    if cap == "automation.control_task":
        return [Call("automation", "remove" if fold(p.get("action")) in ("delete", "cancel") else "any")]
    if cap.startswith(("files.", "archive.", "web.download")):
        return _settings_files(p)
    if cap.startswith("mcp."):
        return [Call("system", "any", _names(cap), False)]  # a server the owner added; only it knows what its tools change
    if cap in ("desktop.type_text", "desktop.set_value"):
        return _typed(fold(p.get("text") or p.get("value")), fold(" ".join(str(x) for x in (p.get("app_id"), (seen or {}).get("app_id")) if x)))
    if cap in _PRESSES:
        labels = [v for v in (p.get("target_text"), p.get("name"), p.get("purpose"), p.get("label"), (seen or {}).get("label"),
                              (seen or {}).get("named"), (seen or {}).get("button")) if isinstance(v, str)]
        words, app = fold(" ".join(labels)), fold(p.get("app_id") or p.get("app"))
        out = [Call(d, _label_kind(words), _names(words)) for d, r in _DOMAINS.items() if d not in ("automation", "app") and r.search(words)]
        for label in dict.fromkeys(re.sub(r"[^\w\s]|_", " ", fold(v)).strip() for v in labels):
            if m := _INSTALLS_RE.fullmatch(label):
                out.append(Call("packages", m.lastgroup or "any", (), bool(_STORE_RE.search(app))))
            elif _POWER_LABEL_RE.fullmatch(label) and not any(c.domain == "power" for c in out):
                out.append(Call("power", "any", (), bool(_PANEL_RE.search(app))))
        if _DELETES_RE.search(words):
            out.append(Call("content", "remove", _names(words)))
        elif not out and _BUTTON_RE.search(words):
            out.append(Call("button", "any", _names(p.get("app_id"))))
        return out
    return []


SYSTEM = frozenset({"service", "power", "packages", "kernel", "rights", "system"})


# ---- What the owner said ---------------------------------------------------------------------------------------------
_DOMAINS = {
    "service": re.compile(r"\b(?P<one>servis|hizmet|daemon|service|zamanlayici|birim)(?P<many>ler|s\b)?\w*|\bsystemd\w*"),
    "power": re.compile(r"\b(?:guc|enerji|pil|power)\s*-?(?:profil|mod|ayar|plan|tasarruf|yonet|profile|mode|saver)\w*|\bperformans\w*|"
                        r"\b(?:dengeli|tasarruf)\s+(?:mod|profil)\w*"),
    "packages": re.compile(r"\b(?P<one>paket|program|uygulama|yazilim|package|app|software)(?P<many>lar|ler|s\b)?\w*|\bguncelleme\w*|\bsurum\w*"),
    "kernel": re.compile(r"\b(?:cekirdek|kernel|sysctl|swappiness|udev|modul)\w*"),
    "rights": re.compile(r"\b(?:dosya\s+)?(?:izinler|izni|yetkiler|sahiplig|sahiplik|permission)\w*|\bchmod\b"),
    "desktop": re.compile(r"\b(?:masaustu|tema|panel|widget|bilesen|gorunum|duvar\s+kagi[td]|efekt|animasyon|simge\s+tema)\w*"),
    "app": re.compile(r"\b(?P<one>uygulama|program|pencere|app)(?P<many>lar|ler|s\b)?\w*"),
    "guardian": re.compile(r"\bmuhafiz\w*|\bguvenlik\s+(?:ayar|denetim)\w*"),
    "yaver": re.compile(r"\byaver\w*(?:'\w+)?\s+ayar\w*"),
    "automation": re.compile(r"\b(?P<one>gorev|hatirlatici|otomasyon)(?P<many>ler|lar)?\w*"),
}
_FILL = re.compile(
    r"^(?:hicbir\w*|hic|bir|bu|su|o|mevcut|gercek|canli|asla|sakin|lutfen|simdilik|simdi|henuz|benim|yeni|kendi|kendin|daha|bundan|sonra|artik|"
    r"ama|fakat|ancak|ve|ile|veya|ya|da|de|once|kesinlikle|bile|tek|butun|tum|tumune|hepsi\w*|uzerinde\w*|ustunde\w*|icinde\w*|calisan|"
    r"yalniz\w*|sadece|any|anything|the|my|all|please|on|in|to|at|or|and|sistemde\w*|sistemimde|orada|burada)$")
_GENERAL = re.compile(
    r"^(?:sey\w*|bisey\w*|birsey\w*|ayar\w*|sistem\w*|bilgisayar\w*|degisiklik\w*|islem\w*|yer\w*|laptop\w*|makine\w*|pc\w*|kurulum\w*|"
    r"yapilandirma\w*|system|settings?|computer|machine|anything|nothing|changes?|configuration)$")
_OTHERS = re.compile(r"^(?:baska\w*|diger\w*|oteki\w*|kalan\w*|geri|gerisi\w*|else|other|others|rest)$")
_PRONOUN = re.compile(r"^(?:ona|onu|onlara|onlari|buna|bunu|bunlara|bunlari|suna|sunu|onlar|it|them|that|this|those)$")

# stem -> what it does; `loose` stems are nouns as often as orders ("güncelleme"), so they need an object.
_STEMS: dict[str, str] = {
    "yeniden baslat": "restart", "yeniden baslatil": "restart", "tekrar baslat": "restart", "resetle": "restart",
    "devre disi birak": "off", "devreden cikar": "off", "etkisizlestir": "off", "pasiflestir": "off", "devreye al": "on", "etkinlestir": "on",
    "aktiflestir": "on", "baslatil": "on", "baslat": "on", "basla": "on", "calistir": "on", "calistiril": "on", "calis": "on", "acil": "on", "ac": "on",
    "durdurul": "off", "durdur": "off", "dur": "off", "kapatil": "off", "kapat": "off", "kapa": "off", "kes": "off", "kesil": "off", "kapan": "off", "sonlandir": "off", "oldur": "off",
    "kurul": "install", "kur": "install", "yuklen": "install", "yukle": "install", "indir": "install",
    "kaldiril": "remove", "kaldir": "remove", "silin": "remove", "sil": "remove", "temizle": "remove",
    "guncellen": "update", "guncelle": "update", "yukselt": "update", "yukseltil": "update",
    "dokunul": "any", "dokun": "any", "elle": "any", "karis": "any", "kurcala": "any", "elles": "any", "boz": "any", "mudahale et": "any", "degistiril": "any", "degistir": "any", "degis": "any",
    "uygulan": "any", "uygula": "any", "yapil": "any", "yap": "any", "ayarlan": "any", "ayarla": "any", "duzenle": "any", "gecir": "any", "gec": "any",
    "paylasil": "share", "paylas": "share", "gonderil": "share", "gonder": "share", "yayinla": "share",
    "alin": "any", "al": "any", "cevir": "any", "getir": "any", "dusur": "any", "ekle": "any", "olustur": "any", "oyna": "any", "mudahale ed": "any",
}
_HELPS = ("duzelt", "coz", "hazirla", "optimize et", "iyilestir", "hizlandir", "onar", "tamamla", "hallet", "halled", "toparla", "yapilandir", "arttir", "artir",
          "azalt", "koru", "kisitla", "engelle", "sinirla", "yenile", "duzene sok", "tasi", "geri al", "olsun", "olmali", "istiyorum", "lazim")
_LOOKS = ("bak", "goster", "soyle", "anlat", "incele", "oku", "listele", "kontrol et", "denetle", "oner", "acikla", "ozetle", "arastir", "karsilastir", "yaz",
          "bul", "olc", "ver", "raporla", "tespit et", "planla")
_LOOSE = frozenset({"guncelle", "yukle", "ac", "calis", "ayarla", "duzenle", "temizle", "al", "gec", "yukselt", "indir", "ekle", "olustur", "cevir",
                    "basla", "dur", "uygula", "getir", "kur", "oyna"})
_ENDING_OPPOSITE = {"basla": "off", "calis": "off", "acil": "off", "kapan": "on", "dur": "on"}  # "açılışta başlamasın" asks for a change


def _alt(words: Iterable[str]) -> str:
    return "|".join(w.replace(" ", r"\s+") for w in sorted(words, key=len, reverse=True))


_NOUN_HEAD = (r"(?:islem|dugme|tus|buton|yontem|secene|kilavuz|komut|ayar|sure|nasil|icin|gerek|sonra|var\b|yok\b|hata|sorun|adim|plan\w*\s+(?:var|ne)|istek|istegi|talep|"
              r"emri|konusu|hakkinda|ozellig|ozellik|ekran|sirasinda|gunlug|gecmis|bildirim|zamani|sikligi|ne\b|neden|kac|bitti|basari|lazim|geldi|cikti|nedir|"
              r"mi\b|mu\b|hizi|tarihi|notlari|yap(?!m)|kontrolu|merkezi|araci|sayfasi|penceresi)")
_BAN_RE = re.compile(
    rf"\b(?P<stem>{_alt(_STEMS)})(?P<neg>m[ae])(?P<end>yin(?:iz)?|sin(?:lar|ler)?|d[ae]n|mali\w*|meli\w*|yalim|yelim|yacaks\w*|yeceks\w*|)\b"
    rf"(?!\s+{_NOUN_HEAD})")
# Only the forms that ask for something: "durdur", "durdurur musun", "durdurmanı istiyorum"; never "durumunu", "ayarlarım", "açılışta".
_ASKING = (r"(?:|y?[iu]n(?:iz)?|s[ae]n(?:a|e|iz)?|s[iu]n(?:lar|ler)?|[iuae]?r\s*m[iu]\w*|y?[ae]bil\w*|y?[iu]p|y?[iu]ver\w*|y?[ae]l[iu]m|y?[ae]y[iu]m|"
           r"m[ae](?:k|n[iu]z?[iu]?|s[iu]n?[iu]?|y[iu])\s+(?:ist(?!em)\w*|lazim\w*|gerek(?!m)\w*|rica\w*)|m[ae]l[iu]\w*)\b")
_WANT_RE = re.compile(rf"\b(?P<stem>{_alt((*_STEMS, *_HELPS))}){_ASKING}")
_LOOK_RE = re.compile(rf"\b(?:{_alt(_LOOKS)}|kontrol\s+ed){_ASKING}")
_REFUSES_RE = re.compile(r"(?P<what>\w+(?:m[ae]s[iu]n[iu]|m[ae]n[iu]|m[ae]k)|degisiklik)\s+(?:kesinlikle\s+)?(?:istemiyorum|istemem|yasak|olmasin|yok)\b|"
                         r"(?P<what2>\w+m[ae]\w*(?:e|a))\s+izin\s+(?:vermiyorum|yok)\b")
_KEEP_RE = re.compile(r"\b(?:oldugu\s+gibi|aynen|ayni|(?P<on>acik)|(?P<off>kapali)|boyle|oyle|rahat)\s+(?:kalsin|birak\w*|kalmali|dursun|kalacak|tut)\b|\bdursun\b")
_ENGLISH_KEEP_RE = re.compile(r"\bleave\s+(?P<what>[^.,;:!?\n]*?)\s+(?:alone|as\s+(?:it|they)\b|untouched)|\bhands\s+off\s+(?P<what2>[^.,;:!?\n]*)|"
                              r"\bkeep\s+(?P<what3>[^.,;:!?\n]*?)\s+(?:as\s+(?:it|they)\b|unchanged)")
# Something is forbidden or limited here, even when nobody can tell what: enough to ask, not enough to refuse.
_LIMITS_RE = re.compile(r"\b\w{2,}m[ae](?:yin(?:iz)?|yiniz)?\s*(?:[.,;!]|$|\b(?:ve|ama|fakat|yalniz\w*|sadece|lutfen)\b)|\b\w{2,}m[ae](?:d[ae]n|s[iu]n)\b|\bistemiyorum\b|\byasak\b|"
                        r"\b(?:kalsin|dursun|sakin|asla)\b|\b(?:do\s+not|don'?t|never|without|leave|hands\s+off)\b")
# Limits that plainly speak of the owner's own content, sound or windows say nothing about services, power or packages.
_ELSEWHERE_RE = re.compile(r"\b(?:dosya|klasor|belge|notlar|resim|resm|foto|muzik|sarki|video|mesaj|mail|e-?posta|konu|taslak|ses[iu]?\b|sesimi\b|parlaklik|duvar\s+kagi[td]|pencere|sekme|"
                           r"metin|metn|yazi|rapor)\w*(?:\s+(?:\w+(?<!servis)){1,2})?\s+\w+m[ae](?:yin(?:iz)?|d[ae]n|s[iu]n)?\b")
_ENGLISH_BAN_RE = re.compile(
    r"\b(?:do\s+not|don'?t|never|without|must\s+not)\s+(?P<verb>touch|chang|modify|alter|stop|start|restart|disabl|enabl|install|remov|uninstall|updat|upgrad|"
    r"apply|switch|kill|edit|delet)\w*\s*(?P<what>[^.,;:!?\n]*)|\b(?P<none>no\s+changes?)\b")
_ENGLISH_WANT_RE = re.compile(
    r"(?<!not )(?<!n't )(?<!never )\b(?P<verb>chang|stop|start|restart|disabl|enabl|install|remov|uninstall|updat|upgrad|switch|set|turn|fix|kill|make|optimi)\w*\s+(?P<what>[^.,;:!?\n]*)")
_ENGLISH_KIND = {"stop": "off", "disabl": "off", "kill": "off", "start": "on", "enabl": "on", "restart": "restart", "install": "install", "remov": "remove",
                 "uninstall": "remove", "delet": "remove", "updat": "update", "upgrad": "update"}
_ASK_FIRST_RE = re.compile(
    r"\b(?:sormadan|onaysiz|izinsiz|habersiz|haber\s+vermeden|(?:onay|izin|izn)\w*\s+(?:almadan|olmadan)|ben\s+\w+meden|without\s+(?:asking|my))\b")
_FOREVER_RE = re.compile(r"\b(?:asla|hicbir\s+zaman|bundan\s+(?:sonra|boyle)|bir\s+daha|her\s+zaman|never|ever\s+again|from\s+now\s+on)\b")
# "devam et" goes on with the task as it was given, ban included; only "uygula" and the like may mean the forbidden part.
_GO_RE = re.compile(r"^\s*(?:(?:tamam|evet|olur|peki|hadi|yes|ok|okay)[\s,.]*)?(?:(?:simdi|artik)\s+)?(?:bunu\s+|onu\s+|plani\s+)?"
                    r"(?:uygula|yap|yapabilirsin|uygulayabilirsin|do\s+it|go\s+ahead)\s*[.!]*\s*$")
_QUESTION_RE = re.compile(r"\?|\b(?:ne|nedir|neler|hangi|hangisi|kac|nasil|neden|niye|mi|mu|what|which|why|how)\b")
_OBJECT_RE = re.compile(r"(?:[iuea]|leri|lari)$")


@dataclass(frozen=True)
class _Said:
    ban: bool
    kind: str
    words: tuple[str, ...]
    text: str
    ask_first: bool = False
    quote: str = ""


def _doing(stem: str, words: tuple[str, ...]) -> str:
    if words and words[-1].startswith("guncelleme") and stem in ("yukle", "kur", "indir", "yap", "al"):
        return "update"
    return _STEMS.get(stem, "any")


def _span_of(sentence: str, start: int, end: int) -> str:
    """The object of a verb: its own part of the sentence, with the parts of a list before it ("servislere, pakete ve …")."""
    parts = re.split(r",|\b(?:ama|fakat|ancak|lakin|but)\b", sentence[start:end])
    out = parts[-1]
    for part in reversed(parts[:-1]):
        words = part.split()
        if out.split() and not (words and _OBJECT_RE.search(words[-1]) and any(r.search(part) for r in _DOMAINS.values())):
            break
        out = part + " " + out
        if not out.split():
            continue
    return out


def _read(message: str) -> tuple[list[_Said], bool, bool]:
    """(what is asked and forbidden, whether anything is to be done at all, whether something is only to be looked at)"""
    text = re.sub(r"(?<=\w)\.(?=\w)", "·", fold(message))  # "bluetooth.service" is one word
    said: list[_Said] = []
    does = looks = False
    for sentence in re.split(r"(?<=[.!?;\n])", text):
        ask_first = bool(_ASK_FIRST_RE.search(sentence))
        looks |= bool(_QUESTION_RE.search(sentence))
        events: list[tuple[int, int, str, re.Match[str]]] = []
        for tag, pattern in (("ban", _BAN_RE), ("want", _WANT_RE), ("look", _LOOK_RE), ("refuse", _REFUSES_RE), ("keep", _KEEP_RE)):
            for m in pattern.finditer(sentence):
                events.append((m.start(), m.end(), tag, m))
        events.sort(key=lambda e: (e[0], {"refuse": 0, "keep": 0, "ban": 1, "want": 2, "look": 3}[e[2]], -e[1]))
        cut = 0
        for start, end, tag, m in events:
            if start < cut:
                continue
            span = _span_of(sentence, cut, start)
            words = tuple(span.replace("'", " ").replace("·", " ").split())
            if tag == "want" and m["stem"] == "ayarla" and re.match(r"\s+(?:oyna|ugras)", sentence[end:]):
                continue  # "hiçbir ayarla oynama": with a setting, not "set it"
            if tag == "keep":
                said.append(_Said(True, "off" if m["on"] else "on" if m["off"] else "any", words, span, ask_first, (span + sentence[start:end]).strip()))
                cut = end
                continue
            if tag == "ban":
                stem = re.sub(r"\s+", " ", m["stem"])
                last = next((w for w in reversed(words)), "")
                urged = bool(re.search(r"\b(?:sakin|asla|lutfen|henuz|hic\w*|kesinlikle)\b", span))
                closed = re.match(r"\s*(?:[.,;!]|$)", sentence[end:]) and any(d.search(last) for d in _DOMAINS.values())
                if stem in _LOOSE and not m["end"] and not urged and not closed and not _OBJECT_RE.search(last):
                    cut = end
                    continue  # "son güncelleme", "yükleme" as a noun
                said.append(_Said(True, _doing(stem, words), words, span, ask_first, (span + sentence[start:end]).strip()))
                if m["end"].startswith("sin") and stem in _ENDING_OPPOSITE:
                    said.append(_Said(False, _ENDING_OPPOSITE[stem], words, span))
                    does = True
            elif tag == "refuse":
                span = sentence[cut:end]
                said.append(_Said(True, "any", tuple(w for w in span.split() if not re.search(r"m[ae](?:s[iu]n|n|k)|istem|yasak|izin|vermiyorum|olmasin|yok", w)
                                                     ) or ("degisiklik",), span, ask_first, span.strip()))
            elif tag == "want":
                stem = re.sub(r"\s+", " ", m["stem"])
                noted = bool(words and re.match(r"(?:plan|rapor|liste|ozet|taslak|rehber|aciklama|not|tablo|dosya)", words[-1]) and stem in ("olustur", "hazirla", "yap", "ekle", "cevir"))
                if noted:
                    looks = True
                else:
                    said.append(_Said(False, _doing(stem, words), words, span))
                    does = True
            else:
                looks = True
            cut = end
        for m in _ENGLISH_BAN_RE.finditer(sentence):
            what = (m["what"] or "") if not m["none"] else "changes"
            if all(_PRONOUN.match(w) or _FILL.match(w) and not _GENERAL.match(w) for w in what.split()):
                what = sentence[:m.start()]  # "check the power profile without changing it"
            said.append(_Said(True, _ENGLISH_KIND.get(m["verb"] or "", "any"), tuple(what.replace("·", " ").split()), what, ask_first, m.group(0).strip()))
        for m in _ENGLISH_KEEP_RE.finditer(sentence):
            what = m["what"] or m["what2"] or m["what3"] or ""
            said.append(_Said(True, "any", tuple(what.replace("·", " ").split()), what, ask_first, m.group(0).strip()))
        for m in _ENGLISH_WANT_RE.finditer(_ENGLISH_BAN_RE.sub(" ", sentence)):
            said.append(_Said(False, _ENGLISH_KIND.get(m["verb"], "any"), tuple(m["what"].replace("·", " ").split()), m["what"]))
            does = True
    return said, does, looks


def _meets(said: str, done: str, *, named: bool) -> bool:
    if said == "share":
        return False
    if said == "any" or said == done or done == "restart" and said in ("on", "off") or said == "restart" and done == "off":
        return True
    return named and done == "any"


def _about(s: _Said, call: Call, earlier: list[_Said]) -> str:
    """How this sentence part speaks of the call: "name", "domain", "one" (another single thing of that kind), "all", "others", "that", ""."""
    words = [w for w in s.words if w]
    if any((w.startswith(t) if len(t) > 3 else w == t or w.startswith(t + "in") or w.startswith(t + "i")) or len(w) >= 5 and t.startswith(w) for t in call.targets for w in words):
        return "name"
    rest = [w for w in words if not _FILL.match(w) or _GENERAL.match(w)]
    others = any(_OTHERS.match(w) for w in rest)
    if call.domain == "content":
        return "" if s.kind != "remove" else "domain" if not s.ban else "others" if others else "all"
    pattern = _DOMAINS.get(call.domain)
    if pattern is not None and (m := pattern.search(s.text)):
        if others:
            return "others"
        many = "many" not in pattern.groupindex or bool(m["many"]) or "hic" in s.text or "tum" in s.text or "butun" in s.text
        strange = [w for w in rest if not pattern.search(w) and not _GENERAL.match(w)]
        return "domain" if many or not strange else "one"
    if rest and all(_GENERAL.match(w) or _OTHERS.match(w) for w in rest) and any(_GENERAL.match(w) for w in rest) or (
            words and not rest and any(w.startswith("hic") or w.startswith("sistemde") for w in words)):
        return "others" if others else "all"
    if not rest or all(_PRONOUN.match(w) for w in rest):
        if not s.ban and s.kind == "any":
            earlier = [e for e in earlier if not e.ban]  # "paket kurmadan çöz": the thing to solve is not the package
        found = next((a for e in reversed(earlier) if e.words and (a := _about(e, call, [])) not in ("", "that")), "that")
        return "all" if found == "that" and s.ban and s.kind != "any" and not words and not any(e.words for e in earlier) else found
    return ""


def _judge(message: str, call: Call) -> tuple[str, str]:
    """(HARD | ASK | "want" | "go" | FREE, the words that forbid it)"""
    said, _does, _looks = _read(message)
    # Text before a bare "dokunma" that has no verb of its own still tells what it is about: "Güç profilim ne? Değiştirme."
    context: list[_Said] = []
    head = re.split(r"(?<=[.!?;\n])", fold(message))
    if len(head) > 1:
        context = [_Said(False, "any", tuple(h.replace("'", " ").split()), h) for h in head[:-1]]
    bans, wants, near = [], [], False
    for i, s in enumerate(said):
        about = _about(s, call, context + said[:i])
        if not about:
            continue
        if s.ban:
            if call.domain == "app" and s.kind == "any" and (about != "name" and (call.kind == "on" or about != "domain")):
                continue  # "hiçbir şeyi değiştirme, ayarları aç ve göster": looking needs a window
            if _meets(s.kind, call.kind, named=about in ("name", "domain", "one")):
                bans.append((s, about))
        elif about == "one":
            near = True
        elif about in ("name", "domain") and (s.kind == "any" or call.kind == "any" or s.kind == call.kind or {s.kind, call.kind} <= {"on", "restart"}):
            wants.append((s, about))
    if not bans:
        if wants:
            return "want", ""
        if near:
            return "near", ""  # "ses servisini yeniden başlat" after a ban: which unit that is only the owner can tell
        return ("go", "") if _GO_RE.match(fold(message)) and message.strip() else (FREE, "")
    quote = _as_written(message, bans[0][0].quote[:90].replace("·", "."))
    if any(s.ask_first for s, _ in bans) or all(about in ("that", "one") for _, about in bans):
        return (FREE, "") if wants and all(about == "one" for _, about in bans) else (ASK, quote)
    if all(about == "others" for _, about in bans):
        return (FREE, "") if wants else (HARD, quote)
    if wants:
        exact = any(a == "name" and s.kind == call.kind != "any" for s, a in wants) and all(s.kind != "any" for s, _ in bans)
        return (FREE, "") if exact else (ASK, quote)
    return HARD, quote


def _asked(message: str, call: Call) -> bool:
    """The same message forbids something else and asks for this very thing."""
    said, _does, _looks = _read(message)
    return any(not s.ban and _about(s, call, [e for e in said[:i] if not e.ban]) in ("name", "domain") for i, s in enumerate(said))


def verdict(call: Call, now: list[str], older: list[str] = ()) -> tuple[str, str]:
    """`now`: the messages of this task, oldest first; `older`: what was said earlier in the same conversation."""
    state, quote = FREE, ""
    for group, messages in (("older", older), ("now", now)):
        for message in messages:
            found, words = _judge(message, call)
            if found == HARD:
                state, quote = (ASK if group == "older" and not _FOREVER_RE.search(fold(message)) else HARD), words
            elif found == ASK:
                state, quote = ASK, words
            elif found == "want":
                state, quote = FREE, ""
            elif found in ("go", "near") and state == HARD:
                state = ASK
    return state, quote


def only_looks(messages: list[str]) -> bool:
    """The whole task only asks to be told or shown something: nothing on the system changes for that."""
    read = [_read(m) for m in messages if str(m or "").strip()]
    return bool(read) and any(looks for _s, _d, looks in read) and not any(does for _s, does, _l in read)


def holds_ban(message: str) -> bool:
    return any(s.ban for s in _read(message)[0])


def same_change(one: Call, other: Call) -> bool:
    """Another tool for the same thing: "admin.manage_service sshd stop" and "system.service_lifecycle sshd stop"."""
    return one.domain == other.domain and (one.kind == other.kind or "any" in (one.kind, other.kind)) and (
        one.targets == other.targets or bool(set(one.targets) & set(other.targets)))


def _digest(capability: str, params: dict[str, Any] | None) -> str:
    return hashlib.sha256(json.dumps([capability, params or {}], sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


class Memory:
    """The owner's sentences and refused cards of each conversation. Only what the owner wrote or pressed gets in here.

    ``store`` keeps them over a restart: load(cid) -> text or "", save(cid, text). Of a refused call only what it changes is kept."""

    MAX_CHATS, MAX_SAID, MAX_KEPT = 64, 40, 600

    def __init__(self, store: Any = None) -> None:
        self._chats: dict[str, dict[str, Any]] = {}
        self._store = store

    def __contains__(self, cid: str) -> bool:
        return cid in self._chats or self._load(cid) is not None

    def _load(self, cid: str) -> dict[str, Any] | None:
        """What an earlier run of Yaver kept of this chat, taken into memory."""
        try:
            kept = json.loads(self._store.load_words(cid) or "null") if self._store is not None and cid else None
            if not isinstance(kept, dict):
                return None
            chat = {"older": [str(m) for m in kept["older"]], "now": [str(m) for m in kept["now"]],
                    "refused": [{**r, "calls": [Call(**{**c, "targets": tuple(c["targets"])}) for c in r["calls"]]} for r in kept["refused"]]}
        except Exception:
            return None  # an unreadable note; the task's own text on disk is still heard
        self._keep(cid, chat)
        return chat

    def _save(self, cid: str) -> None:
        if self._store is None:
            return
        chat = self._chats[cid]

        def short(message: str) -> str:
            return message if len(message) <= self.MAX_KEPT or holds_ban(message) else message[:self.MAX_KEPT]
        self._store.save_words(cid, json.dumps({
            "older": chat["older"], "now": [short(m) for m in chat["now"]],
            "refused": [{**r, "calls": [asdict(c) for c in r["calls"]]} for r in chat["refused"]]}, ensure_ascii=False))

    def _keep(self, cid: str, chat: dict[str, Any]) -> None:
        self._chats[cid] = chat
        while len(self._chats) > self.MAX_CHATS:
            del self._chats[next(iter(self._chats))]

    def _chat(self, cid: str) -> dict[str, Any]:
        chat = self._chats.pop(cid, None) or self._load(cid) or {"older": [], "now": [], "refused": []}
        self._chats.pop(cid, None)
        self._keep(cid, chat)
        return chat

    def hear(self, cid: str, message: str, *, same_task: bool = True) -> None:
        text = str(message or "").strip()
        if not cid or not text:
            return
        chat = self._chat(cid)
        if not same_task:
            chat["older"] = [m for m in (*chat["older"], *chat["now"]) if holds_ban(m)][-self.MAX_SAID:]
            chat["now"] = []
        if not chat["now"] or chat["now"][-1] != text:
            chat["now"].append(text)
            if len(chat["now"]) > self.MAX_SAID:  # a ban never falls out of a long task before ordinary words do
                drop = next((i for i, m in enumerate(chat["now"][:-1]) if not holds_ban(m)), 0)
                del chat["now"][drop]
        for refused in chat["refused"]:
            refused["fresh"] = False  # the owner spoke again: it may be asked again, still not done silently
        self._save(cid)

    def refuse(self, cid: str, capability: str, params: dict[str, Any]) -> None:
        if cid:
            chat = self._chat(cid)
            chat["refused"] = [*chat["refused"][-19:], {"same": _digest(capability, params), "calls": calls_of(capability, params), "fresh": True}]
            self._save(cid)

    def forget(self, cid: str = "") -> None:
        """Out of memory only; the engine takes a deleted chat off the disk."""
        self._chats.pop(cid, None) if cid else self._chats.clear()

    def bans(self, cid: str) -> list[str]:
        return [m for m in (self._chats.get(cid) or self._load(cid) or {}).get("now", ()) if holds_ban(m)]

    def judge(self, cid: str, capability: str, params: dict[str, Any], *, instruction: str = "", kept: str = "", mark: str = "\n",
              seen: dict[str, Any] | None = None, calls: list[Call] | None = None) -> tuple[str, str]:
        """(HARD | ASK | FREE, reason for the owner). ``kept`` is the task text on disk, used when this process has not heard the task."""
        chat = self._chats.get(cid) or self._load(cid) or {}
        now = list(chat.get("now", ()))
        own = tuple(now)  # what follows may hold the model's question the owner said yes to: it can open a card, never lift a ban
        if not now:
            now = [part for part in str(kept or "").split(mark) if part.strip()]
        if instruction.strip() and not any(part in now for part in (instruction.strip(), *instruction.split(mark))):
            now += [part for part in instruction.split(mark) if part.strip()]
        calls = calls_of(capability, params, seen) if calls is None else calls
        worst, why = FREE, ""
        for refused in chat.get("refused", ()):
            again = refused["same"] == _digest(capability, params) or any(same_change(a, b) for a in refused["calls"] for b in calls)
            if not again or not refused["fresh"] and any(_judge(m, c)[0] == "want" for m in (own or now)[-1:] for c in calls):
                continue
            if refused["fresh"]:
                return HARD, "Bu işlemi az önce reddettin; başka bir yoldan da yapılmaz. İstersen yeni bir mesajla söyle."
            worst, why = ASK, "Bu işlemi daha önce reddetmiştin; yeniden yapılması için onayın gerekiyor."
        for call in calls:
            state, quote = verdict(call, now, chat.get("older", ()))
            if state != HARD and own and len(own) < len(now) and (before := verdict(call, list(own), chat.get("older", ())))[0] == HARD:
                state, quote = ASK, before[1]
            if state == HARD and not call.sure:
                state = ASK
            if state == HARD:
                return HARD, f"Bunu yapmamamı söyledin (“{quote}”); işlem yapılmadı ve onay istenmeyecek. İstersen yeni bir mesajla açıkça söyle."
            if state == ASK:
                worst, why = ASK, f"“{quote}” demiştin; bu işlem onunla çelişebilir. Onayın gerekiyor."
        if not worst:
            for call in (c for c in calls if c.domain in SYSTEM):
                if call.sure and only_looks(now):  # no words at all (a scheduled step) is no ban
                    return ASK, "Bunu yapmamı istemedin; sistemde değişiklik yapacağı için onayın gerekiyor."
                # A ban nobody could place never passes silently: only what was asked for in plain words does.
                if any(_LIMITS_RE.search(_ELSEWHERE_RE.sub(" ", fold(m))) for m in now) and not any(_judge(m, call)[0] == "want" or _asked(m, call) for m in now):
                    return ASK, "Bu görevde bir şeyi yapmamamı da söyledin; bu değişikliğin ona girip girmediğini sen bilirsin. Onayın gerekiyor."
        return worst, why
