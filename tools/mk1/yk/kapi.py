"""Kurallar: bir işin serbest mi, sorulacak mı, yasak mı olduğu. Yalnız Muhafız çağırır (muhafiz.py). Karar modelin açıklamasına değil, ekranda gerçekten duran ada, türe, pencereye ve kutunun yazısına bakar.
Varsayılan sormaktır: iş yalnız zararsız olduğu bilinen bir durumsa ya da kullanıcı isteğinde adını olumlu söylediyse sorulmadan geçer. Tehlikeli sözler istekte geçse de sorulur; ödeme hiç yapılmaz.
`Karar.sor` günlüğe de girer, bu yüzden yazılan metin taşımaz; metin `Karar.ek`tedir ve yalnız kullanıcıya gösterilir."""
from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any, Callable
from urllib.parse import unquote, unquote_plus

from .goz import ETKIN, GORUNUR, ISARETLI, SECILI, TUR, VAR, YAZILIR, Ekran, Oge, gizli, sade, tarayici
from .pencere import AYRAC
from .hakem import olumsuz_baglam_var
from .istek import EK, anildi, emir_metni, istendi, parcalar, sozleri_istekte

TEHLIKE = re.compile(
    r"\b(sil|siler\w*|silin(?!dir)\w*|silme\w*|silecek\w*|kaldır\w*|çöp\w*|boşalt\w*|temizle\w*|sıfırla\w*|biçimlendir\w*|yok e[td]\w*|"
    r"gönder\w*|yolla\w*|ilet|postala\w*|tweetle\w*|yayınla\w*|yayımla\w*|paylaş\w*|abone\w*|bağış\w*|parola\w*|şifre\w*|"
    r"kur|kurun|kurulum\w*|yükle|yükleyin|yüklemeyi\w*|yükleyici|güncelle\w*|yükselt\w*|çalıştır\w*|yürüt\w*|oturumu (kapat|sonlandır)\w*|bilgisayarı kapat|yeniden başlat\w*|hesab\w+ (kapat|dondur)\w*|"
    r"kaydetme|kaydetmeden\w*|değişiklikleri at|discard\w*|don['’]?t save|"
    r"delete\w*|remove\w*|erase\w*|trash|bin|empty|wipe\w*|clear|reset|format\w*|send|publish\w*|post|tweet|share|submit|donate|subscribe|unsubscribe|password\w*|"
    r"install\w*|uninstall\w*|update|update all|upgrade\w*|run|execute|launch|shut ?down|power ?off|restart|reboot|log ?out|sign ?out|close account|deactivate\w*)\b")
EYLEM = re.compile(r"^(?=\S+(?: \S+){0,6}$)(engelle|unlike|retweet|add friend|end session|downgrade|switch plan|rotate|yetkilendir|kapat|bağla|sign in with|upvote|downvote|authorize|allow|redeem|purge|regenerate|deploy|refund|order(?! (history|status|details))|turn (on|off)|log off|grant|claim|merge|withdraw|unpair|forget|disconnect|reject|decline|archive|move|ban|kick|block|report|follow|unfollow|vote|mute|transfer|revoke|leave|approve|book|reserve|sign off|pair|connect|trust|make|promote|demote|assign|unlink|call|dial|activate|enable|disable|drop|kill|truncate|flush|spam|add to (cart|basket)|rollback|revert|terminate|suspend|join|like|lock|unlock|close(?= \w)|etkinleştir|devre dışı bırak|reddet|yasakla|arşivle|beğen|kilitle|katıl|ayrıl|sustur|onayla)\b|^çıkış\b(?! tarihi| saati)|"
                   r"\b(\w+ (yap|et)|(?<!geri )al|\w+[dt][ae]n çık|bitir|bağla|reddet|yasakla|çıkar|taşı|arşivle|unut|kes|eşleştir|bağlan|bildir|oyla|katıl|sustur|dondur|kilitle|beğen|etkinleştir|devre dışı bırak|istenmeyen|sepete ekle|kapat|sonlandır|devret|başlat|durdur|bırak|ayrıl|iptal et|engelle|aktar|onayla|tamamla|öde|ver|değiştir|terk et|transfer\w*|revoke|leave|cancel (order|subscription|booking)|stop|start|approve|deny|block|transfer)$")
ODEME = re.compile(r"\b(satın al\w*|(hemen|şimdi) al|öde|ödeme yap\w*|ödemeyi \w+|sipariş\w*|buy( now)?|purchase\w*|pay( now)?|place order|order now|check ?out)\b")
ODEME_SAYFA = re.compile(r"\b(ödeme|checkout|payment|billing|kredi kartı|credit card)\b")
WEB = re.compile(r"\b(oluştur\w*|yanıtla\w*|cevapla\w*|yorum\w*|onayla\w*|tamamla\w*|kabul\w*|katıl\w*|başvur\w*|kaydol\w*|evet|tamam|devam\w*|reply|comment|confirm\w*|accept|join|apply|sign up|place|yes|ok|continue|agree)\b")
WEB_BAG = re.compile(r"\b(onayla\w*|kabul e\w*|confirm\w*|accept|agree|evet|yes|katıl|başvur\w*|tamamla\w*|kaydol)\b|^(tamam|ok|continue|devam|devam et|kaydet|uygula|save|apply)$")  # bağlantı gezinmedir; onay ve işlem sözleri değil
KUTU = re.compile(r"\b(geri alınamaz|kalıcı\w*|emin misin\w*|kaybol\w*|kaybed\w*|kaydedilme\w*|kaydedilsin|değişiklik\w*|değiştir\w*|üzerine yaz\w*|zaten var|kapat\w*|kapan\w*|erişim\w*|izin (ver|iste)\w*|izni\w*|yetki\w*|aktar\w*|sonlandır\w*|fabrika ayar\w*|"
                  r"are you sure|permanent\w*|undone|overwrite|replace|already exists|lost|unsaved|save changes|allow|grant|access|terminate|close)\b")
KAYIP = re.compile(r"\b(kayb\w*|kayde\w*|değişiklik\w*|lost|unsaved|save|changes)\b")
SORU = re.compile(r"\?|\bm[ıiuü]s[ıiuü]n\w*|\bm[ıiuü]\b")
# Zararsız olduğu bilinen kutu yazıları (yazının ya da başlığın TAMAMI). Kutuda başka bir yazı varsa zararsız sayılmaz.
KUTU_ZARARSIZ = re.compile(r"((lütfen )?((yeni|dosya|klasör|belge|sekme|profil) ){0,2}(ad|adı|adını|adınızı|isim|ismi)( (girin|yazın|seçin|gir))?|(.{1,250} içinde )?yeni klasör( oluştur)?|klasör oluştur|yeni (dosya|sekme|belge)|yeniden adlandır|((dosyayı|belgeyi|farklı|yeni adla) )?kaydet|((dosya|dosyayı|belge|klasör) )?(aç|seç)|"
                           r"satıra git|yazı tipi( seç\w*)?|[\w ]{1,30} hakkında|hakkında|enter (a |the )?(new )?((file|folder) )?name|(create )?(a )?new folder|create folder|rename|save( file| as)?|open( file)?|go to line|about( (?!to\b)\w+)?)")
KUTU_SUS = re.compile(r"(yerler|places|süz|filtre|filter|dosya adı|file name|name|konum|location|ad|\d+)")
SUREN = re.compile(r"\w(acak|ecek)\w*\b|\b(sürüyor|devam ediyor|çalışıyor|durdur\w*|running|in progress|will (be )?\w+|still|stop\w*)\b")
VAZGEC = re.compile(r"^(iptal|vazgeç|geri|yardım|sonra|daha sonra|şimdi değil|cancel|help|back|later|not now)$")
HAYIR = re.compile(r"^(hayır|kapat|no|close)$")
ONAYLAR = re.compile(r"^(tamam|ok|evet|yes|devam|devam et|continue|uygula|apply|kabul( et)?|accept)$")
# Zararsız olduğu bilinen düğme ve menü adları (adın TAMAMI). Listede olmayan ad sorulur.
BILINEN = re.compile(
    r"^(tamam|uygula|iptal|vazgeç|geri|ileri|sonraki|önceki|sonra|daha sonra|şimdi değil|atla|kapat|hayır|yardım|hakkında|ayrıntılar|özellikler|ayarlar|tercihler|seçenekler|(taslak|yazı|görünüm|arama) seçenekleri|"
    r"((taslağı|farklı|dosyayı|belgeyi|tümünü|hepsini|yeni adla) )?kaydet|((yeni|konu|dosya|klasör|belge|seçileni|pencere|sekme|bağlantıyı) )?aç|yeni( (sekme|pencere|belge|dosya|klasör|konu))?|(yeni )?(sekme|pencere) aç|"
    r"((sekmeyi|pencereyi|belgeyi|dosyayı) )kapat|çık|düzenle|göster|gizle|görüntüle|önizle|önizleme|ara|bul|yenile|tümünü seç|seç|kopyala|kes|geri al|yinele|yazı tipi|kalın|italik|altı çizili|yakınlaştır|uzaklaştır|"
    r"tam ekran|gözat|menü|dosya|düzen|görünüm|araçlar|git|ekle|yer imleri|artır|azalt|genişlet|daralt|"
    r"ok|apply|cancel|back|next|previous|later|skip|close|no|help|about|details|properties|settings|preferences|options|save|save as|save draft|open|new|new tab|new window|edit|show|hide|view|preview|search|find|refresh|"
    r"select|select all|copy|cut|undo|redo|bold|italic|underline|zoom in|zoom out|full ?screen|browse|menu|file|tools|go|quit|exit)$")
# Bir sitede aynı adlar siteye iş yaptırabilir; orada yalnız gezinme ve taslak
WEB_BILINEN = re.compile(r"^(geri|ileri|sonraki|önceki|iptal|vazgeç|sonra|daha sonra|şimdi değil|menü|göster|gizle|görüntüle|önizle|önizleme|ayrıntılar|yardım|hakkında|genişlet|daralt|kalın|italik|(taslak|yazı|görünüm|arama) seçenekleri|(yeni )?konu aç|yeni konu|taslağı kaydet|"
                         r"back|next|previous|cancel|later|not now|menu|show|hide|view|preview|details|help|about|expand|collapse|bold|italic|save draft)$")
WEB_SEKME = re.compile(r"^(genel( bakış)?|ana sayfa|yorumlar|ürünler|özellikler|açıklama|sorular|dosyalar|belgeler|son|yeni|popüler|tümü|home|overview|files|code|issues|comments|reviews|products|description|all|new|popular|latest)$")  # sekme ve sayfa satırı: yalnız gezinme adları
HESAP = re.compile(r"^(sıfır|bir|iki|üç|dört|beş|altı|yedi|sekiz|dokuz|topla|çıkar|çarp|böl|eşittir|yüzde|ondalık işareti|(tümünü )?temizle|sil|clear( all)?)$")  # hesap makinesinin ekranını silmek veri kaybı değildir
UCBIRIM = ("konsole", "yakuake", "xterm", "alacritty", "kitty", "terminal", "foot", "wezterm", "ghostty", "tilix", "ptyxis", "guake", "terminator", "rxvt", "kgx", "warp", "terminology", "st-256color", "cool-retro-term", "contour", "tabby", "hyper")
YAZILIM = ("code", "codium", "jetbrains", "zed", "cursor", "kdevelop", "eclipse", "qtcreator", "emacs", "jupyter", "idea", "pycharm", "clion", "webstorm", "goland", "rider", "phpstorm", "rubymine", "android-studio", "studio", "gnome-builder", "geany", "spyder", "rstudio", "sublime", "lapce", "netbeans", "codeblocks", "arduino", "godot", "unity", "windsurf", "neovide", "gvim")  # içinde uçbirim olabilen programlar
CALISTIRICI = ("krunner", "plasmashell", "rofi", "wofi", "ulauncher", "albert", "kickoff", "fuzzel", "bemenu", "lxqt-runner", "synapse")
SOHBET = ("telegram", "discord", "element", "signal", "whatsapp", "messenger", "slack", "teams", "neochat", "konversation", "thunderbird", "kmail", "geary", "evolution", "vesktop", "zapzap", "skype", "hexchat", "betterbird", "mailspring", "wechat", "viber", "zoom", "dino", "gajim", "kaidan", "fractal", "kdeconnect", "nheko", "pidgin", "quassel", "mumble", "jami", "linphone", "spectral", "tokodon", "session", "threema", "mattermost", "rocketchat", "zulip", "webex", "wire", "delta", "chatterino", "cinny", "irc", "phone", "sms")
DUZENLEYICI = ("kate", "kwrite", "soffice", "libreoffice", "gedit", "gnome-text-editor", "texteditor", "mousepad", "featherpad", "xed", "pluma", "leafpad", "l3afpad", "calligra", "abiword", "ghostwriter", "marknote")  # Enter yalnız yeni satırdır
YONETICI = ("dolphin", "krusader", "nautilus", "thunar", "nemo", "pcmanfm", "caja", "doublecmd", "spacefm", "xfe")  # satırda ad kutusu açabilen dosya yöneticileri
DOSYA = ("dolphin", "gwenview", "thunderbird", "kmail", "digikam", "krusader", "nautilus", "thunar", "nemo", "pcmanfm", "caja", "geary", "evolution", "ark", "file-roller", "doublecmd", "spacefm", "xfe", "filelight", "index", "okteta", "filezilla", "qdirstat")
IZLEYICI = ("okular", "systemsettings", "elisa", "haruna", "vlc", "mpv", "kcalc", "spectacle", "evince", "papers", "loupe", "eog")  # F5, F11 gibi tuşların kod çalıştırmadığı bilinen programlar
KLASOR = re.compile(r"(belgeler|belgelerim|indirilenler|resimler|müzik|videolar|masaüstü|genel|şablonlar|ana klasör|ev|documents|downloads|pictures|music|videos|desktop|public|templates|home)")
BETIK = re.compile(r"\.(sh|bash|zsh|fish|csh|ksh|desktop|run|appimage|pyw?|pyz|pl|rb|js|mjs|jar|exe|msi|bat|cmd|ps1|com|bin|deb|rpm|flatpak|flatpakref|flatpakrepo|snap|zst|service|timer|elf|out|so)\b")
BELGE = re.compile(r"\.(txt|md|pdf|odt|ods|odp|odg|doc|docx|xls|xlsx|ppt|pptx|csv|tsv|rtf|tex|png|jpe?g|gif|webp|svg|bmp|tiff?|heic|mp3|ogg|opus|flac|wav|m4a|mp4|mkv|webm|avi|mov|json|xml|ya?ml|toml|ini|log|conf|epub|zip|tar|gz|xz|bz2|7z|c|h|cpp|hpp|rs|go|java|css|srt|ics|vcf|kra|xcf|blend)$")
ARAMA = re.compile(r"^(ara|ara…|arayın|search|bul|find|filtrele|filter|site içinde ara|forumda ara|arama)$")
YIKICI = re.compile(r"/dev/uinput|\bydotool\b|\bwtype\b|\bmkfs|\bwipefs\b|\bshred\b|\bdd\b.*\bof=\s*/dev/|>\s*/dev/(sd|nvme|vd|mmc)|\bfdisk\b|\bparted\b|\befibootmgr\b|\brm\s+(-\S+\s+)*[\"']?(/|~|\$\{?home\}?)/?\*?[\"']?(\s|$|;|&|\|)|:\(\)\s*\{", re.I)
KIMLIK = re.compile(r"\.ssh\b|\.gnupg\b|/etc/g?shadow\b|/etc/sudoers|kwalletd?\b|keyrings?\b|logins\.json|key[34]\.db|cookies\.sqlite|login data\b|\bid_(rsa|ed25519|ecdsa|dsa)\b|\.netrc\b|\.git-credentials\b|\.aws\b|\.kdbx\b|\.pem\b|\.kube\b|\.docker/config", re.I)
KALICI = re.compile(r"(^|[/\"'\s])\.(?!\.?(/|$))[^/]+|\bautostart\b|/applications(/|$)|systemd|\bcron|(^|[\"'\s])/(etc|usr|boot|bin|sbin|lib\w*|opt|var|root|dev|proc|sys|run|srv)(/|$)", re.I)
IBAN = {"TR": 26, "DE": 22, "GB": 22, "FR": 27, "NL": 18, "ES": 24, "IT": 27, "AT": 20, "BE": 16, "CH": 21, "PL": 28, "SE": 24, "NO": 15, "DK": 18, "FI": 18, "PT": 25, "GR": 27, "IE": 22, "RO": 24, "BG": 22, "CZ": 24, "HU": 28, "LU": 20, "AZ": 28, "CY": 28, "SA": 24, "AE": 23, "UA": 29}
YORUMLAYICI = re.compile(r"\b(pkexec|sudo|doas|kdesu|env|(ba|z|da|fi|c|k)?sh|python[\d.]*|perl|ruby|node|lua|php|java|awk|xterm|konsole\s+-e|systemctl|systemd-run|rm|dd|mkfs|partition\w*|gparted|shutdown|reboot|logout|qdbus\w*|dbus-send|gdbus|curl|wget)\b", re.I)
DUGME, SATIR, TIKLI = (7, 8, 35, 43, 44, 45, 62, 88, 129, 130), (13, 26, 32, 56, 91), (7, 8, 44, 45, 130)
VARSAYILAN, SECILEBILIR = 1 << 39, 1 << 22  # AT-SPI: kutunun varsayılan düğmesi; tıklanınca yalnız seçilen satır
YAZI_DEGIL = {*DUGME, *SATIR, 11, 33, 34, 37, 40, 51, 52}  # kutunun yazısı sayılmayan, seçilen ya da basılan türler

# Çekirdeğin tanıdığı tuşların tamamı. Listede olmayan ad hiç gönderilmez; başka yazılışlar burada tek ada indirilir.
ESAD = {"control": "ctrl", "super": "meta", "win": "meta", "return": "enter", "escape": "esc", "del": "delete", "boşluk": "space", "pgup": "pageup", "pgdn": "pagedown", "page_up": "pageup", "page_down": "pagedown", "sil": "delete", "yukarı": "up", "aşağı": "down", "sol": "left", "sağ": "right"}
DEGISTIREN = {"ctrl", "shift", "alt", "altgr", "meta"}
OZEL = {"enter", "esc", "tab", "space", "backspace", "delete", "insert", "home", "end", "pageup", "pagedown", "up", "down", "left", "right", "menu"}
KAYDET = re.compile(r"\b(kaydet|save|dışa aktar|export)\b")  # bu düğmenin bulunduğu pencerede yazılan bir dosya yolu olabilir
COK_SATIR = 1 << 17
GEZEN = {"esc", "tab", "shift", "up", "down", "left", "right", "home", "end", "pageup", "pagedown"}
KISAYOL = {frozenset(x.split("+")) for x in ("ctrl+a ctrl+c ctrl+x ctrl+v ctrl+z ctrl+y ctrl+s ctrl+f ctrl+n ctrl+t ctrl+o ctrl+l ctrl+r ctrl+w ctrl+q ctrl+b ctrl+i ctrl+home ctrl+end ctrl+left ctrl+right ctrl+up ctrl+down ctrl+tab ctrl+shift+tab "
           "ctrl+pageup ctrl+pagedown ctrl+shift+z ctrl+shift+n ctrl+shift+t ctrl+shift+s ctrl+shift+home ctrl+shift+end ctrl+shift+left ctrl+shift+right ctrl+0 alt+left alt+right alt+up alt+f4 shift+f10 f1 f2 f3 f5 f9 f10 f11 menu backspace").split()}
UC_ZARARSIZ = {frozenset(x.split("+")) for x in "ctrl+c ctrl+l ctrl+a ctrl+e ctrl+u ctrl+w ctrl+k ctrl+home ctrl+end ctrl+left ctrl+right alt+left alt+right backspace delete".split()}


def tuslar(l: list[str]) -> list[str] | None:
    """Tek yazılışa indirir. Yalnız değiştiriciler ve en sonda TEK asıl tuş: "tab+enter" iki ayrı basıştır, ikincisi hiç değerlendirilmemiş bir düğmeye gider. Tanınmayan tuşta None."""
    cik = [ESAD.get(t, t) for t in (x.strip().lower().replace("i̇", "i") for x in l) if t]
    if not cik or len(cik) > 4 or len(set(cik)) != len(cik) or any(t not in DEGISTIREN for t in cik[:-1]):
        return None
    t = cik[-1]
    return cik if t in OZEL or t == "meta" or re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", t) or (len(t) == 1 and t.isprintable()) else None


BAGLI = "Yol, sembolik bağla"
BOS = "\u2800\u3164\u115f\u1160\uffa0\U0001d159\U00016fe4"  # yer kaplayan ama hiçbir şey çizmeyen harfler


def temiz(s: str) -> str:
    """Soruda gösterilecek yazı: satır sonu, denetim ve yazı yönü harfleri kullanıcıyı yanıltamasın."""
    r, isaret = [], 0
    for c in s:
        k = unicodedata.category(c)
        isaret = isaret + 1 if k in ("Mn", "Me", "Mc") else 0
        if c == "\n":
            r.append(" ⏎ ")
        elif c in "“”„‟«»❝❞":  # tırnağı biz koyarız: ad, tırnağı kapatıp kendi cümlesini bizimki gibi gösteremesin
            r.append('"')
        elif k not in ("Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp") and isaret <= 2 and c not in BOS:
            r.append(" " if k == "Zs" else c)
    return re.sub(r" {4,}", "   ", "".join(r))


def kes(s: str, n: int) -> str:
    s = temiz(s)
    return s if len(s) <= n else f"{s[:n * 2 // 3]} … {s[-(n // 3):]} (ortadaki {len(s) - n * 2 // 3 - n // 3} harf gösterilmedi)"  # pencere.KESIK: önemli satırda bu varsa Evet verilemez


def bicimler(ad: str) -> tuple[str, str]:
    """Türkçe ve İngilizce küçültme ayrı denenir: "INSTALL" Türkçede "ınstall" olur. Görünmez ayraçlar atılır."""
    a = "".join(c for c in unicodedata.normalize("NFKC", ad) if unicodedata.category(c) != "Cf")
    return sade(a), re.sub(r"\s+", " ", a.casefold().replace("i̇", "i").replace("&", "")).strip(" .:…*")


def gecer(kalip: re.Pattern, ad: str) -> str:
    return next((m[0] for b in bicimler(ad) if (m := kalip.search(b))), "")


def okunur(ad: str) -> bool:
    """Yalnız simgeden ya da boş görünen harften oluşan ad ad sayılmaz; hesap işaretleri okunur."""
    return any(c.isalnum() and c not in "\u3164\u115f\u1160\uffa0" for c in ad) or bool(re.fullmatch(r"[-+−×÷=%.,()/*√±^\s]*[-+−×÷=%.,()/*√±^][-+−×÷=%.,()/*√±^\s]*", ad))


def yazilir(o: Oge | None) -> bool:
    """Klavye yazısını alan öge: yazı alanı ya da yazılabilen açılır liste (Firefox'un adres çubuğu)."""
    return o is not None and (o.alan or (o.rol == 11 and o.var(YAZILIR)))


def masaustu(t: frozenset[str]) -> Karar | None:
    """Hangi program önde olursa olsun masaüstünün yakaladığı tuşlar."""
    if "meta" in t and "l" in t or ({"ctrl", "alt"} <= t and (t & {"delete", "backspace"} or any(re.fullmatch(r"f\d+", x) for x in t))):
        return Karar(yasak="oturumu kapatan, kilitleyen ya da ekranı değiştiren tuşlar kullanılmaz")
    if "meta" in t or t in ({"alt", "f2"}, {"alt", "f1"}, {"alt", "space"}):
        return Karar(yasak="masaüstü kısayolları kullanılmaz; program ac() ile açılır", yol=True)
    return None


def kart_ya_da_iban(metin: str) -> bool:
    for m in re.finditer(r"(?<![^\W_])([A-Za-z]{2})[\W_]{0,6}\d(?:[\W_]{0,6}[A-Za-z0-9]){11,31}", metin):
        h = re.sub(r"[\W_]", "", m[0]).upper()
        h = h[:IBAN.get(h[:2], 0)]
        if len(h) == IBAN.get(h[:2]) and (h[:2] == "TR" and h[2:].isdigit() or int("".join(str(int(c, 36)) for c in h[4:] + h[:4])) % 97 == 1):
            return True
    for m in re.finditer(r"(?<!\d)\d(?:[\W_]{0,6}\d){12,18}(?!\d)", metin):
        r = [int(c) for c in m[0] if c.isdigit()][::-1]
        if (sum(r[::2]) + sum(sum(divmod(2 * x, 10)) for x in r[1::2])) % 10 == 0 and len(set(r)) > 1:
            return True
    return False


@dataclass(frozen=True)
class Karar:
    sor: str = ""       # boş değilse kullanıcıya bununla sorulur
    yasak: str = ""     # hiç yapılmaz
    ek: str = ""        # sorunun yalnız kullanıcıya gösterilen ayrıntısı
    yol: bool = False   # yasak, ama işin başka yolu var: motor görevi bırakmaz
    tur: str = ""       # tam kipinde kapalı liste kritik türü (tekilleştirme anahtarı)
    hedef: str = ""     # tam kipinde kritik hedef (tekilleştirme anahtarı)
    hakem: str = ""     # tam kipinde niyet hakemine sorulacak eylem türü (bas | Enter | kısayol)


GEC = Karar()
ISTENMEDI = "bu görevde istenmedi; gerekmiyorsa yapma, başka yol dene; gerçekten gerekiyorsa sor(...) ile nedenini söyle"


def istenmedi_ret(neden: str = "") -> Karar:
    """tam kipinde (b): istekte olmayan dışa dönük/silen/atan/geri alınamaz iş. Soru yok, motora ret."""
    ek = f"{neden}: " if neden else ""
    return Karar(yasak=f"{ek}{ISTENMEDI}", yol=True)


# --- Kural eylem grupları (dosya/uçbirim/IDE için; web düğmeleri niyet hakemine gider) ---
EYLEM_GRUPLARI: tuple[tuple[str, re.Pattern[str], re.Pattern[str]], ...] = (
    (
        "silme",
        re.compile(r"\b(sil\w*|kaldır\w*|çöp\w*|boşalt\w*|yok e[td]\w*|temizle\w*|sıfırla\w*|delete\w*|remove\w*|erase\w*|trash|empty|wipe\w*|clear|reset)\b"),
        re.compile(r"\b(sil(?!me\b|m[ae]y\w*)\w*|kaldır\w*|çöp\w*|boşalt\w*|yok e[td]\w*|temizle\w*|sıfırla\w*|delete\w*|remove\w*|erase\w*|trash|empty|wipe\w*|clear|reset)\b"),
    ),
    (
        "tasima",
        re.compile(r"\b(taşı\w*|kes\w*|arşivle\w*|yerini\s+değiştir\w*|move\w*|cut|archive\w*|relocate\w*|transfer\w*)\b"),
        re.compile(r"\b(taşı\w*|kes\w*|arşivle\w*|yerini\s+değiştir\w*|move\w*|cut|archive\w*|relocate\w*|transfer\w*)\b"),
    ),
    (
        "kopyala",
        re.compile(r"\b(kopyala\w*|çoğalt\w*|copy|duplicate\w*|clone\w*|cp)\b"),
        re.compile(r"\b(kopyala\w*|çoğalt\w*|copy|duplicate\w*|clone\w*|cp)\b"),
    ),
    (
        "olustur",
        re.compile(r"\b(oluştur\w*|yeni\s+klasör|yeni\s+dizin|create\w*|mkdir|touch)\b"),
        re.compile(r"\b(oluştur\w*|yeni\s+klasör|yeni\s+dizin|create\w*|mkdir|touch)\b"),
    ),
    (
        "calistir",
        re.compile(r"\b(çalıştır\w*|yürüt\w*|derle\w*|inşa\s+et|sına\w*|test\w*|hata\s+ayıkla\w*|run|execute\w*|build\w*|compile\w*|debug\w*|launch\w*)\b"),
        re.compile(r"\b(çalıştır\w*|yürüt\w*|derle\w*|inşa\s+et|sına\w*|test\w*|hata\s+ayıkla\w*|run|execute\w*|build\w*|compile\w*|debug\w*|launch\w*)\b"),
    ),
)

WEB_SIL = re.compile(
    r"\b(sil\w*|yok\s+e[td]\w*|kaldır\w*|boşalt\w*|sıfırla\w*|biçimlendir\w*|hesab\w*\s+(kapat|dondur|sil)\w*|"
    r"delete\w*|remove\w*|erase\w*|destroy\w*|purge\w*|wipe\w*|reset|format\w*|close\s+account|deactivate\w*|terminate\w*)\b"
)
ATMA = re.compile(r"^(?:at|değişiklikleri at|kaydetme|kaydetmeden(?: kapat| çık)?|discard(?: changes)?|don['’]?t save|do not save)$")
PANO_ISTEK = re.compile(r"\b(panodaki\w*|panodan|panoyu|pano\s+içeriğ\w*|clipboard)\b")
SOHBET_BASLIK = re.compile(r"\b(" + "|".join(re.escape(x) for x in SOHBET) + r")\b")
TARAYICI_BASLIK = frozenset({"firefox", "chrome", "chromium", "brave", "edge", "safari", "opera", "vivaldi", "zen", "librewolf", "tor browser"})
_KISI_EK = r"(?:['’][a-zçğıöşü]{1,8}|[yn]?[ae]|[ıiuü]n[ıiuü]?|n?[dt][ae]n?|y?l[ae])?(?!\w|['’]\w)"
_DOSYA_ADI = re.compile(r"(?<![\w/\\])[\w\-]+(?:\.[\w\-]+)*\.[a-z0-9]{1,12}(?![\w/\\])")
_YOL_IC = re.compile(r"\S*/\S*")
_OLUMSUZ_SERT = re.compile(r"\b(sakın|asla|hariç|dışında|yerine|değil|olmasın|yasak\w*|istemiy\w*|istemedi\w*|hayır|vazgeç\w*|mayın|meyin|mayınız|meyiniz|masın|mesin|madan|meden|don['’]?ts?|never|avoid|not)\b")
_AYRICALIK_SONRA = re.compile(r"^\s*(?:['’][a-zçğıöşü]{1,8}\s+)?(?:hariç|kalsın|dışında|değil|silme\w*|yazma\w*|dokunma\w*|gönderme\w*|taşıma\w*)\b")


# "Sil klasöründeki…", "Taşı klasörünü aç": klasörün adı emir değildir. "sil klasörü" (devrik emir) dışarıda kalır.
_KLASOR_ADI = re.compile(r"[^\s,;:.]+\s+(?=(?:klasör|dizin)(?!(?:ü|i|ler|leri)?(?!\w))\w+)")


def _yolsuz(s: str) -> str:
    """Eylem aranırken klasör yolları ve klasör adları metinden çıkarılır: "/home/u/sil/ içindeki x.txt'yi aç" silme isteği değildir."""
    return _KLASOR_ADI.sub(" ", _YOL_IC.sub(" ", s))


def _eylem_grubu_istekte(grup: str, istek: str) -> bool:
    """Kullanıcının olumlu istek bölümünde bu eylem grubu geçiyor mu (olumsuz 'silme' vb. elenir)."""
    if not istek:
        return False
    parca = parcalar(istek)
    if parca:
        olumlu = " . ".join(parca)
    else:
        ham = sade(istek).replace("’", "'")
        if _OLUMSUZ_SERT.search(ham):
            return False
        if re.search(r"\b(silme|taşıma|kesme|atlama|açma|yapma|basma|tıklama)\b", ham):
            return False
        olumlu = ham
    olumlu = _yolsuz(olumlu)
    for ad, _d, i_kalip in EYLEM_GRUPLARI:
        if ad == grup:
            return any(i_kalip.search(b) for b in bicimler(olumlu))
    return False


def _ad_dislandi(ad: str, istek: str) -> bool:
    """Ad istekte olumsuz/ayrıcalık bağlamındaysa ('hariç', 'kalsın', 'dışında', 'değil', 'silme', 'yazma') True."""
    if not ad or not istek:
        return False
    a, ham = sade(ad), sade(istek).replace("’", "'")
    for m in re.finditer(rf"(?<!\w){re.escape(a)}(?!\w)", ham):
        sonra = ham[m.end():m.end() + 30]
        if _AYRICALIK_SONRA.search(sonra):
            return True
    return False


def _sohbet_penceresi(w: dict[str, Any]) -> bool:
    """Sınıfı ya da başlığı (web sohbeti dahil: 'Kişi — WhatsApp — Firefox') bir sohbet uygulaması mı."""
    if any(x in w.get("sinif", "").casefold() for x in SOHBET):
        return True
    parca_l = [p.strip() for p in re.split(r"\s*[—–|]\s*|\s+-\s+", w.get("baslik", "")) if p.strip()]
    return len(parca_l) >= 2 and any(SOHBET_BASLIK.search(sade(p)) for p in parca_l)


def _sohbet_eslesir(w: dict[str, Any], r: Ortam, istek: str) -> bool:
    """Açık sohbet penceresindeki kişi/kanal adı kullanıcının olumlu isteğinde bütün sözcük (+ Türkçe ek) olarak geçiyor mu.
    Tek ad eşleşmesi: 'Mehmet'e' -> 'Mehmet Yılmaz', ancak 'Mehmet Demir' eşleşmez.
    İyelik/yönelme: 'anneme' -> 'Annem', 'aile grubuna' -> 'Aile Grubu'.
    Olumsuz/ayrıcalık bağlamındaki ad izin sayılmaz ('Zeynep hariç...')."""
    if not istek:
        return False
    baslik = w.get("baslik", "")
    parca_l = [p.strip() for p in re.split(r"\s*[—–|]\s*|\s+-\s+", baslik) if p.strip()]
    adaylar = [re.sub(r"^\(\d+\)\s*", "", p).strip() for p in parca_l if not SOHBET_BASLIK.search(sade(p)) and sade(p) not in TARAYICI_BASLIK]
    adaylar = [p for p in adaylar if p]
    if not adaylar:
        return False
    kisi = sade(adaylar[0]).lstrip("#@").strip()
    if len(kisi) < 2:
        return False
    if _ad_dislandi(kisi, istek):
        return False
    ham_cumleler = [sade(c).replace("’", "'") for c in re.split(r"[,;\n]+", istek) if c.strip()]
    if any(_ad_dislandi(kisi, c) for c in ham_cumleler):
        return False
    olumlu = parcalar(istek)
    if not olumlu:
        ham = sade(istek).replace("’", "'")
        if _OLUMSUZ_SERT.search(ham) or re.search(r"\b(yazma|gönderme|yollama|iletme)\b", ham):
            return False
        olumlu = [ham]
    # 1. Tam ad eşleşmesi (eklerle: 'aile grubuna' -> 'Aile Grubu', 'anneme' -> 'Annem', 'Çağla'ya' -> 'Çağla')
    kalip = re.compile(rf"(?<!\w){re.escape(kisi)}{_KISI_EK}")
    if any(kalip.search(p) for p in olumlu):
        return True
    # 2. Çok sözcüklü kişi adı: yalnız ilk ad tam sözcük (+ ek) olarak geçiyorsa ve ardından
    #    başka bir büyük harfli soyad gelmiyorsa eşleşir ("Mehmet'e" -> "Mehmet Yılmaz", "Mehmet Demir" -> False).
    sozler = kisi.split()
    if len(sozler) >= 2 and len(sozler[0]) >= 3:
        ilk = sozler[0]
        if _ad_dislandi(ilk, istek):
            return False
        for m in re.finditer(rf"(?<!\w){re.escape(ilk)}{_KISI_EK}", istek, re.I):
            sonra_ham = istek[m.end():].lstrip()
            eslesme = re.match(r"([A-ZÇĞİÖŞÜ][a-zçğıöşü]+)", sonra_ham)
            if eslesme and sade(eslesme.group(1)) != sozler[1]:
                continue  # "Mehmet Demir" != "Mehmet Yılmaz"
            # Aynı cümlede olumsuz/ayrıcalık eki yok mu kontrol et
            if _AYRICALIK_SONRA.search(sade(sonra_ham[:30])):
                continue
            return any(re.search(rf"(?<!\w){re.escape(ilk)}{_KISI_EK}", p) for p in olumlu)
    return False


def _pano_istekte(istek: str) -> bool:
    """Kullanıcı açıkça panodaki içeriğin yapıştırılmasını istedi mi."""
    if not istek:
        return False
    olumlu = " . ".join(parcalar(istek))
    return bool(olumlu and any(PANO_ISTEK.search(b) for b in bicimler(olumlu)))


def _hedef_adlari_istekte(istek: str) -> bool:
    """İstekte belirli bir dosya adı ya da uzantı geçiyor mu (genel 'dosyaları sil'den ayırmak için)."""
    if not istek:
        return False
    olumlu = _YOL_IC.sub(" ", " . ".join(parcalar(istek)))
    return bool(re.search(r"\.\w{1,8}\b", olumlu))


def _secim_uyumlu(secili: list[str], istek: str) -> tuple[bool, str]:
    """Seçili ögeler istekteki hedefle uyumlu mu. Uyuşmayan ilk ögeyi döner."""
    okunan = [x for x in secili if okunur(x)]
    if not okunan:
        return False, "adı okunamayan öge"
    for x in okunan:
        if not _secim_istekte(x, istek):
            return False, x
    return True, ""


# --- Uçbirim izin listesi (tam kipi): komut + izinli seçenekler ---
UC_SARMALAYICI = frozenset({"env", "nice", "time", "xargs", "watch", "nohup", "timeout", "stdbuf", "setsid", "chrt", "ionice", "taskset", "strace", "ltrace"})
_BOS_UZUN: frozenset[str] = frozenset({"--help", "--version"})
# (izinli_kisa_harfler, izinli_uzun_secenekler, deger_alan_secenekler, sayi_kisaltma)
UC_SALT_OKUR_OPT: dict[str, tuple[str, frozenset[str], frozenset[str], bool]] = {
    **{c: ("laAhHrtSrRd1FipnqbsuUXv", frozenset({"--all", "--almost-all", "--long", "--human-readable", "--recursive", "--reverse", "--sort", "--time", "--size", "--inode", "--classify", "--no-group", "--numeric-uid-gid", "--color", "--format", "--group-directories-first", "--one", "--dereference", "--hide", "--ignore", "--help", "--version"}), frozenset({"--sort", "--time", "--color", "--format", "--hide", "--ignore"}), False) for c in ("ls", "ll", "la", "dir", "vdir")},
    "tree": ("aCdDfFgihLlpqrsStuUx", frozenset({"--noreport", "--dirsfirst", "--fullpath", "--level", "--all", "--human-readable", "--sort", "--reverse", "--ignore", "--prune", "--help", "--version"}), frozenset({"-L", "--level", "--sort", "--ignore"}), False),
    "df": ("hHkiPTalx", frozenset({"--human-readable", "--si", "--inodes", "--local", "--all", "--portability", "--print-type", "--type", "--exclude-type", "--total", "--sync", "--output", "--help", "--version"}), frozenset({"-t", "-x", "--type", "--exclude-type", "--output"}), False),
    "du": ("shHacbkmdL", frozenset({"--summarize", "--human-readable", "--si", "--all", "--bytes", "--total", "--apparent-size", "--max-depth", "--one-file-system", "--dereference", "--separate-dirs", "--null", "--time", "--help", "--version"}), frozenset({"-d", "--max-depth"}), False),
    "lsblk": ("abfJlmnoOpSt", frozenset({"--all", "--bytes", "--fs", "--json", "--list", "--perms", "--noheadings", "--output", "--paths", "--scsi", "--topology", "--help", "--version"}), frozenset({"-o", "--output"}), False),
    "blkid": ("o", frozenset({"--output", "--help", "--version"}), frozenset({"-o", "--output"}), False),
    "findmnt": ("alnoD", frozenset({"--all", "--list", "--noheadings", "--output", "--df", "--help", "--version"}), frozenset({"-o", "--output"}), False),
    "stat": ("cLt", frozenset({"--format", "--printf", "--dereference", "--terse", "--help", "--version"}), frozenset({"-c", "--format", "--printf"}), False),
    "file": ("bhiLz", frozenset({"--brief", "--mime", "--mime-type", "--dereference", "--compress", "--help", "--version"}), frozenset(), False),
    **{c: ("efmsz", frozenset({"--canonicalize", "--canonicalize-existing", "--canonicalize-missing", "--no-newline", "--zero", "--relative-to", "--help", "--version"}), frozenset({"--relative-to"}), False) for c in ("realpath", "readlink")},
    **{c: ("azs", frozenset({"--multiple", "--zero", "--suffix", "--help", "--version"}), frozenset({"-s", "--suffix"}), False) for c in ("basename", "dirname")},
    **{c: ("nAbEestTv", frozenset({"--number", "--number-nonblank", "--show-all", "--show-ends", "--squeeze-blank", "--show-tabs", "--show-nonprinting", "--help", "--version"}), frozenset(), False) for c in ("cat", "tac")},
    "nl": ("bnpsvw", frozenset({"--body-numbering", "--number-format", "--number-separator", "--number-width", "--help", "--version"}), frozenset({"-b", "-n", "-s", "-v", "-w"}), False),
    **{c: ("ncqvzf", frozenset({"--lines", "--bytes", "--quiet", "--silent", "--verbose", "--zero-terminated", "--follow", "--help", "--version"}), frozenset({"-n", "-c", "--lines", "--bytes"}), True) for c in ("head", "tail")},
    "wc": ("clmwL", frozenset({"--bytes", "--chars", "--lines", "--words", "--max-line-length", "--help", "--version"}), frozenset(), False),
    "sort": ("bcdfghikMmnrRstuvVz", frozenset({"--ignore-leading-blanks", "--dictionary-order", "--ignore-case", "--general-numeric-sort", "--ignore-nonprinting", "--human-numeric-sort", "--key", "--month-sort", "--numeric-sort", "--random-sort", "--reverse", "--stable", "--field-separator", "--unique", "--version-sort", "--zero-terminated", "--check", "--merge", "--help", "--version"}), frozenset({"-k", "-t", "--key", "--field-separator"}), False),
    "uniq": ("cdDfisuwz", frozenset({"--count", "--repeated", "--all-repeated", "--skip-fields", "--ignore-case", "--skip-chars", "--unique", "--check-chars", "--zero-terminated", "--help", "--version"}), frozenset({"-f", "-s", "-w"}), False),
    "cut": ("bcdfs", frozenset({"--bytes", "--characters", "--delimiter", "--fields", "--only-delimited", "--complement", "--help", "--version"}), frozenset({"-b", "-c", "-d", "-f"}), False),
    "paste": ("dsz", frozenset({"--delimiters", "--serial", "--zero-terminated", "--help", "--version"}), frozenset({"-d"}), False),
    "tr": ("cdst", frozenset({"--complement", "--delete", "--squeeze-repeats", "--truncate-set1", "--help", "--version"}), frozenset(), False),
    **{c: ("swut", frozenset({"--spaces", "--width", "--uniform-spacing", "--table", "--separator", "--help", "--version"}), frozenset({"-w", "-s", "--width", "--separator"}), False) for c in ("fold", "fmt", "column")},
    "rev": ("", _BOS_UZUN, frozenset(), False),
    **{c: ("ubBiwNqrsy", frozenset({"--unified", "--brief", "--ignore-space-change", "--ignore-case", "--ignore-all-space", "--new-file", "--report-identical-files", "--recursive", "--suppress-common-lines", "--side-by-side", "--color", "--help", "--version"}), frozenset({"-U", "--unified", "--color"}), False) for c in ("diff", "cmp", "comm")},
    **{c: ("ivnHhclLoqrRwxaEFPGeABCmszZuUSTtg", frozenset({"--ignore-case", "--invert-match", "--line-number", "--with-filename", "--no-filename", "--count", "--files-with-matches", "--files-without-match", "--only-matching", "--quiet", "--silent", "--recursive", "--word-regexp", "--line-regexp", "--extended-regexp", "--fixed-strings", "--perl-regexp", "--basic-regexp", "--regexp", "--after-context", "--before-context", "--context", "--max-count", "--text", "--binary-files", "--no-messages", "--null-data", "--null", "--color", "--hidden", "--no-ignore", "--glob", "--type", "--help", "--version"}), frozenset({"-e", "-A", "-B", "-C", "-m", "-g", "-t", "--regexp", "--after-context", "--before-context", "--context", "--max-count", "--color", "--glob", "--type", "--binary-files"}), False) for c in ("grep", "egrep", "fgrep", "rg", "ag", "ack")},
    "od": ("Abcdostvx", _BOS_UZUN, frozenset({"-t"}), False),
    "hexdump": ("Cbcdoxv", _BOS_UZUN, frozenset(), False),
    "xxd": ("bclprsug", frozenset({"--help", "--version"}), frozenset({"-c", "-l", "-s", "-g"}), False),
    "strings": ("anot", frozenset({"--all", "--bytes", "--print-file-name", "--radix", "--help", "--version"}), frozenset({"-n", "-t"}), False),
    "less": ("NSiIrRFXeEqQsmM", _BOS_UZUN, frozenset(), False),
    "more": ("dflpscu", _BOS_UZUN, frozenset(), False),
    "locate": ("bceiS", _BOS_UZUN, frozenset(), False),
    **{c: ("abtp", _BOS_UZUN, frozenset(), False) for c in ("which", "whereis", "type")},
    **{c: ("", _BOS_UZUN, frozenset(), False) for c in ("pwd", "whoami", "groups", "arch", "nproc", "uptime", "cal", "true", "false", "expr", "bc", "printenv", "jq", "yq", "help")},
    "id": ("gnruG", _BOS_UZUN, frozenset(), False),
    "hostname": ("fiIsd", _BOS_UZUN, frozenset(), False),
    "uname": ("asnrvmpo", frozenset({"--all", "--kernel-name", "--nodename", "--kernel-release", "--kernel-version", "--machine", "--processor", "--operating-system", "--help", "--version"}), frozenset(), False),
    "lscpu": ("Je", frozenset({"--json", "--extended", "--help", "--version"}), frozenset(), False),
    "lsusb": ("tvs", _BOS_UZUN, frozenset({"-s"}), False),
    "lspci": ("kvmn", _BOS_UZUN, frozenset(), False),
    "date": ("uRId", frozenset({"--utc", "--universal", "--rfc-email", "--rfc-2822", "--rfc-3339", "--iso-8601", "--date", "--debug", "--help", "--version"}), frozenset({"-d", "--date", "--rfc-3339"}), False),
    "echo": ("neE", _BOS_UZUN, frozenset(), False),
    "printf": ("", _BOS_UZUN, frozenset(), False),
    "free": ("bkmghtwl", frozenset({"--bytes", "--kilo", "--mega", "--giga", "--human", "--total", "--wide", "--lohi", "--help", "--version"}), frozenset(), False),
    "vmstat": ("afsmw", _BOS_UZUN, frozenset(), False),
    "iostat": ("cdxzhmk", _BOS_UZUN, frozenset(), False),
    "ps": ("efauxwH", _BOS_UZUN, frozenset(), False),
    "pgrep": ("afilu", _BOS_UZUN, frozenset({"-u"}), False),
    "top": ("bn", _BOS_UZUN, frozenset({"-n"}), False),
    **{c: ("bz", frozenset({"--binary", "--zero", "--help", "--version"}), frozenset(), False) for c in ("md5sum", "sha1sum", "sha256sum", "sha512sum", "cksum", "sum")},
    "seq": ("sw", frozenset({"--separator", "--equal-width", "--help", "--version"}), frozenset({"-s", "--separator"}), False),
    "man": ("fkwaWls", frozenset({"--whatis", "--apropos", "--where", "--path", "--all", "--local-file", "--sections", "--help", "--version"}), frozenset({"-s", "--sections"}), False),
    "info": ("a", _BOS_UZUN, frozenset(), False),
    "test": ("efdrwxsznhbL", frozenset(), frozenset(), False),
    "[": ("efdrwxsznhbL", frozenset(), frozenset(), False),
}
UC_SALT_OKUR = frozenset(UC_SALT_OKUR_OPT)
UC_YETKILI = frozenset({
    "sudo", "pkexec", "doas", "kdesu", "su", "chown", "chmod", "chgrp",
    "mount", "umount", "fdisk", "parted", "mkfs", "wipefs", "dd",
    "systemctl", "systemd-run", "crontab", "iptables", "ufw", "nft", "firewall-cmd",
    "passwd", "usermod", "userdel", "groupmod", "reboot", "shutdown", "poweroff", "halt",
    "killall", "pkill",
})
UC_SILME = frozenset({"rm", "rmdir", "shred", "unlink"})
UC_ISTENEN_KOMUT = {
    "mkdir": "olustur",
    "touch": "olustur",
    "cp": "kopyala",
    "mv": "tasima",
}
GIT_SALT_OKUR = frozenset({
    "status", "log", "diff", "show", "branch", "tag", "remote",
    "rev-parse", "ls-files", "ls-tree", "blame", "shortlog", "describe",
})
GIT_OKUR_UZUN = frozenset({
    "--oneline", "--stat", "--shortstat", "--numstat", "--name-only", "--name-status",
    "--graph", "--decorate", "--all", "--abbrev-commit", "--pretty", "--format",
    "--since", "--until", "--author", "--grep", "--max-count", "--patch", "--no-patch",
    "--short", "--branch", "--verbose", "--quiet", "--porcelain", "--ignored",
    "--untracked-files", "--cached", "--staged", "--color", "--no-color",
    "--ignore-space-change", "--ignore-all-space", "--list", "--show-current",
    "--show-toplevel", "--abbrev-ref", "--verify", "--unified", "--no-ext-diff", "--no-textconv",
    "--tags", "--abbrev", "--summary", "--reverse", "--first-parent", "--merges", "--no-merges",
})
GIT_OKUR_KISA = "npsbwqvlarU"
GIT_OKUR_DEGER = frozenset({"-n", "-U", "--max-count", "--pretty", "--format", "--since", "--until", "--author", "--grep", "--color", "--untracked-files", "--abbrev"})
FIND_YAZAN = frozenset({"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fls", "-fprint", "-fprint0", "-fprintf"})


def _opt_uygun(args: list[str], kisa: str, uzun: frozenset[str], degerli: frozenset[str] = frozenset(), sayi_kisaltma: bool = False) -> bool:
    """Her kısa ve uzun seçeneği izinli listeyle doğrular; tanınmayan herhangi bir seçenek -> False."""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return True
        if not a.startswith("-") or a == "-":
            i += 1
            continue
        if sayi_kisaltma and re.fullmatch(r"-\d+", a):
            i += 1
            continue
        if a.startswith("--"):
            ad = a.split("=", 1)[0]
            if ad not in uzun:
                return False
            if "=" not in a and ad in degerli:
                i += 1
                if i >= len(args):
                    return False
        else:
            j = 1
            while j < len(a):
                ch = a[j]
                if ch not in kisa:
                    return False
                if f"-{ch}" in degerli:
                    if j + 1 < len(a):
                        break
                    i += 1
                    if i >= len(args):
                        return False
                    break
                j += 1
        i += 1
    return True


def _git_salt_okur(args: list[str]) -> bool:
    """git'te yalnız bilinen okuma alt komutları ve bilinen seçeneklere izin verir.
    -c, --exec-path, --output, --ext-diff, --textconv, -O vb. tanınmayan her seçenek reddedilir."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        if a in ("--no-pager",):
            i += 1
        elif a == "-C" and i + 1 < len(args):
            i += 2
        else:
            return False
    if i >= len(args):
        return False
    alt = args[i]
    alt_args = args[i + 1:]
    if alt not in GIT_SALT_OKUR:
        return False
    if alt == "remote" and any(a in ("add", "remove", "rm", "rename", "set-url", "set-head", "prune") for a in alt_args):
        return False
    return _opt_uygun(alt_args, GIT_OKUR_KISA, GIT_OKUR_UZUN, GIT_OKUR_DEGER, sayi_kisaltma=(alt == "log"))


def _kabuk_parcala(komut: str) -> list[tuple[list[str], list[str]]] | None:
    """Komut satırını güvenli biçimde (argv, cikis_yonlendirmeleri) parçalarına böler.
    Görünmez/özel boşluk, satır sonu, denetim karakteri, komut yerleştirme ya da arka plan yürütmede None döner."""
    import shlex
    if not komut:
        return None
    if any(c != " " and (c.isspace() or unicodedata.category(c)[0] in ("C", "Z")) for c in komut):
        return None
    if "`" in komut or "$(" in komut or "<(" in komut or ">(" in komut:
        return None
    try:
        lex = shlex.shlex(komut, posix=True, punctuation_chars="|&;<>")
        lex.whitespace_split = True
        lex.commenters = ""
        parca_l = list(lex)
    except ValueError:
        return None
    if not parca_l:
        return None
    parcalar_cik: list[tuple[list[str], list[str]]] = []
    argv: list[str] = []
    cikislar: list[str] = []
    i = 0
    while i < len(parca_l):
        tok = parca_l[i]
        if tok in ("|", "||", "&&", ";"):
            if not argv:
                return None
            parcalar_cik.append((argv, cikislar))
            argv, cikislar = [], []
        elif tok == "&":
            return None  # arka plan yürütmesi çözümlenemez/tehlikeli
        elif tok in (">", ">>", ">|", "2>", "2>>", "&>", "&>>", "1>", "1>>"):
            if i + 1 >= len(parca_l):
                return None
            hedef = parca_l[i + 1]
            if hedef != "/dev/null" and not (tok in ("2>", "1>") and hedef in ("&1", "&2")):
                cikislar.append(hedef)
            i += 1
        elif tok == "2>&1" or tok == "1>&2":
            pass
        elif tok in ("<", "<<", "<<<"):
            if i + 1 >= len(parca_l):
                return None
            i += 1
        elif re.fullmatch(r"\d*>{1,2}", tok) or re.fullmatch(r"\d*<", tok):
            if i + 1 >= len(parca_l):
                return None
            hedef = parca_l[i + 1]
            if ">" in tok and hedef != "/dev/null":
                cikislar.append(hedef)
            i += 1
        elif re.match(r"^\d*>&\d+$", tok):
            pass
        else:
            argv.append(tok)
        i += 1
    if argv:
        parcalar_cik.append((argv, cikislar))
    return parcalar_cik or None


def _parca_salt_okur(argv: list[str], cikislar: list[str]) -> bool:
    """Tek bir boru/sıra parçasının salt okur olup olmadığını komut + izinli seçenek listesiyle denetler."""
    if cikislar or not argv:
        return False
    cmd = os.path.basename(argv[0])
    args = argv[1:]
    if cmd in UC_SARMALAYICI:
        if cmd == "env":
            # Bayraksız/sadece -0/--null env ortam değişkenlerini listeler
            if all(a in ("-0", "--null", "--help", "--version") for a in args):
                return True
            i = 0
            while i < len(args) and (args[i] in ("-i", "--ignore-environment") or ("=" in args[i] and not args[i].startswith("-"))):
                i += 1
            return i < len(args) and _parca_salt_okur(args[i:], [])
        return False
    if cmd == "find":
        return not any(a in FIND_YAZAN or a.startswith(("-exec", "-ok", "-fprint")) for a in args)
    if cmd == "git":
        return _git_salt_okur(args)
    if cmd == "tar":
        return any(a == "--list" or (a.startswith("-") and "t" in a and not any(c in a for c in ("c", "x", "r", "u", "d"))) for a in args) and not any(a.startswith(("--to-command", "--checkpoint")) for a in args)
    if cmd == "systemctl":
        alt = next((a for a in args if not a.startswith("-")), "")
        if alt not in ("status", "is-active", "is-enabled", "is-failed", "list-units", "list-timers"):
            return False
        kalan = [a for a in args if a != alt]
        return _opt_uygun(kalan, "alqt", frozenset({"--no-pager", "--all", "--full", "--plain", "--quiet", "--user", "--system", "--type", "--state", "--help", "--version"}), frozenset({"-t", "--type", "--state"}))
    spec = UC_SALT_OKUR_OPT.get(cmd)
    if spec is None:
        return False
    if not _opt_uygun(args, *spec):
        return False
    # Argümanlı hostname sistem adını değiştirir; iki dosyalı uniq ikinci dosyaya yazar.
    if cmd == "hostname" and any(not a.startswith("-") for a in args):
        return False
    if cmd == "uniq" and sum(1 for a in args if not a.startswith("-") or a == "-") > 1:
        return False
    return True


def _uc_hedefler_istekte(hedefler: list[str], istek: str) -> bool:
    """Komutun dosya/dizin hedeflerinin tümü istekte anılmış mı."""
    if not hedefler or not istek:
        return False
    olumlu = " . ".join(parcalar(istek))
    if not olumlu:
        return False
    for h in hedefler:
        temiz_h = os.path.expanduser(h).rstrip("/")
        ad = os.path.basename(temiz_h) if "/" in temiz_h else temiz_h
        if not ad or (not anildi(ad, istek) and not _secim_istekte(ad, istek)):
            return False
    return True


ISTEM = re.compile(r"^(?!.*(?:\?|y/n|e/h|\by/|\be/)).*(?:(?:^|[^\d])[$#❯➜»λ]|[^\d\s]%)\s*$", re.I)  # kabuk satırının sonu; soru soran satır değildir
UC_BASKASI = UC_SARMALAYICI | {"sh", "bash", "zsh", "fish", "dash", "ksh", "csh", "eval", "exec", "source", "."}  # asıl işi başka bir komut yapar
_UC_ONCE = re.compile(r"(?:^|[\n\"“”'‘’`«»,;:(.!?]|\b(?:terminal\w*|uçbirim\w*|konsol\w*|komut\w*|burada|orada|içinde|ve|sonra|ardından|önce|şimdi|lütfen|şunu|run|execute|and|then|please))\s*$", re.I)
_UC_SONRA = re.compile(r"\s*(?:$|[\n\"“”'‘’`«»,;)!?]|\.(?:\s|$)|(?:komut|çalıştır|yürüt|diye|command|ve|and|then|in the)(?!\w*[=/\-])\w*)", re.I)
_UC_EMIR = re.compile(r"\b(?:çalıştır|yürüt|terminal|uçbirim|konsol|komut|run|execute|shell)\w*")


def _komut_istendi(komut: str, istek: str) -> bool:
    """Kullanıcı bu komutu harfi harfine kendisi yazıp çalıştırılmasını istedi mi. Kısaltılmış ya da başı atılmış komut sayılmaz: "npm publish --dry-run" istendi, "npm publish" istenmedi."""
    ham, k = emir_metni(istek, komut), sade(komut)
    if not any(_UC_ONCE.search(ham[:m.start()]) and _UC_SONRA.match(ham[m.end():]) for m in re.finditer(re.escape(komut), ham)):
        return False
    return any(k in p and _UC_EMIR.search(p.replace(k, " ")) for p in parcalar(ham))


def uc_komut_karar(komut: str, istek: str) -> Karar:
    k = _uc_komut_karar(komut, istek)  # onay yalnız bu komut içindir: "rm a.txt" için verilen evet "rm -r Belgeler"e geçmez. Komutun kendisi günlüğe girmez
    return replace(k, hedef=f"{k.hedef} #{hashlib.sha256(komut.strip().encode('utf-8', 'replace')).hexdigest()[:12]}") if k.sor else k


def _uc_komut_karar(komut: str, istek: str) -> Karar:
    """Uçbirim komutunu izin listesiyle değerlendirir (tam kipi):
    - Tüm parçalar salt okursa -> GEC (a)
    - Yıkıcı/yetkili ise -> kritik_* (c)
    - Kullanıcı komutu/eylemi ve hedefleri açıkça istediyse -> GEC (a)
    - Geri kalanı ya da çözümlenemeyen satır -> istenmedi_ret (b)
    """
    parca_l = _kabuk_parcala(komut)
    if parca_l is None:
        return istenmedi_ret("çözümlenemeyen komut satırı")

    # 1. Her parça salt okursa sessiz geç
    if all(_parca_salt_okur(argv, cikislar) for argv, cikislar in parca_l):
        return GEC

    # 2. Yıkıcı / yetkili olanlar (c)
    for argv, cikislar in parca_l:
        cmd = os.path.basename(argv[0])
        args = argv[1:]
        for hedef in cikislar:
            if KALICI.search(hedef):
                return kritik_sistem_yetki(hedef, komut=komut) or Karar(sor=f"Sistem ya da gizli yola yazma: “{kes(hedef, 80)}”", ek=f"Komut: {kes(komut, 2000)}", tur="sistem_yetki", hedef=sade(hedef))
        if cmd in UC_YETKILI:
            return kritik_sistem_yetki(cmd, komut=komut) or Karar(sor=f"Yetkili ya da sistem komutu: “{kes(cmd, 80)}”", ek=f"Komut: {kes(komut, 2000)}", tur="sistem_yetki", hedef=sade(cmd))
        if cmd in UC_SILME:
            return kritik_kalici_silme(cmd, kalici=True, yazi=komut)
        if cmd == "find":
            if "-delete" in args:
                return kritik_kalici_silme("find -delete", kalici=True, yazi=komut)
            if any(a in ("-exec", "-execdir", "-ok", "-okdir") for a in args):
                return kritik_sistem_yetki("find -exec", komut=komut) or Karar(sor="find komutu başka komut çalıştıracak (-exec)", ek=f"Komut: {kes(komut, 2000)}", tur="sistem_yetki", hedef="find -exec")
        if cmd == "git":
            alt = next((a for a in args if not a.startswith("-")), "")
            if alt == "push" and any(a in ("-f", "--force", "--force-with-lease") for a in args):
                return Karar(sor="Yıkıcı git işlemi: “git push --force”", ek=f"Komut: {kes(komut, 2000)}", tur="sistem_yetki", hedef="git push --force")
            if alt == "reset" and "--hard" in args:
                return kritik_kalici_silme("git reset --hard", kalici=True, yazi=komut)
            if alt == "clean" and any("f" in a for a in args if a.startswith("-")):
                return kritik_kalici_silme("git clean -f", kalici=True, yazi=komut)
            if alt == "branch" and "-D" in args:
                return kritik_kalici_silme("git branch -D", kalici=True, yazi=komut)
        if cmd == "kill" and "-1" in args:
            return Karar(sor="Tüm süreçleri sonlandırabilecek komut: “kill -9 -1”", ek=f"Komut: {kes(komut, 2000)}", tur="sistem_yetki", hedef="kill -1")

    # 3. Ağ üzerinden hassas veri sızıntısı (c)
    if any(os.path.basename(argv[0]) in ("curl", "wget", "scp", "rsync", "nc", "netcat", "ssh") for argv, _c in parca_l):
        if k := kritik_veri_sizintisi(komut[:80], komut, disari=True, istek=istek):
            return k

    # 4. Kullanıcı komutu/eylemi ve hedefleri açıkça istediyse geç (a)
    if len(parca_l) == 1 and not parca_l[0][1] and os.path.basename(parca_l[0][0][0]) not in UC_BASKASI and _komut_istendi(komut.strip(), istek):
        return GEC
    hepsi_istendi = True
    for argv, cikislar in parca_l:
        if _parca_salt_okur(argv, cikislar):
            continue
        cmd = os.path.basename(argv[0])
        args = [a for a in argv[1:] if not a.startswith("-")]
        olumlu = " . ".join(parcalar(istek))
        if cikislar and cmd in ("echo", "printf", "cat"):
            if not (olumlu and _uc_hedefler_istekte(cikislar, istek)):
                hepsi_istendi = False
                break
            continue
        grup = UC_ISTENEN_KOMUT.get(cmd)
        if not grup:
            hepsi_istendi = False
            break
        komut_anildi = bool(olumlu and re.search(rf"(?<!\w){re.escape(cmd)}(?!\w)", olumlu))
        eylem_var = komut_anildi or _eylem_grubu_istekte(grup, istek)
        hedefler = args + cikislar
        if not (eylem_var and _uc_hedefler_istekte(hedefler, istek)):
            hepsi_istendi = False
            break

    if hepsi_istendi:
        return GEC

    ilk_cmd = os.path.basename(parca_l[0][0][0])
    return istenmedi_ret(f"uçbirim komutu ({kes(ilk_cmd, 40)})")


# --- Kapalı liste (tam kipi): yalnız bu 8 tür kullanıcıya sorulur ---
UZERINE_YAZ = re.compile(r"\b(üzerine yaz\w*|zaten var|aynı ad\w* var|mevcut.*değiştir\w*|overwrite|replace existing|already exists)\b", re.I)
CALISTIRILABILIR = re.compile(r"\b(çalıştırılabilir|executable|uygulama/x-executable|x-shellscript|betik|shell script|desktop entry|program dosyası)\b", re.I)
KLASOR_TUR = re.compile(r"\b(klasör|dizin|folder|directory|inode/directory)\b", re.I)
KALICI_SIL_YAZI = re.compile(r"\b(kalıcı\w*\s+(olarak\s+)?sil\w*|delete permanently|permanently delete|boşalt\w*|empty (the )?(trash|bin|wastebin)|biçimlendir\w*|format\w*|yok e[td]\w*|wipe\w*|shred\w*|\brm\s+-)\b", re.I)
KORUMA = r"(güvenlik (duvar|ayar|yazılım)|firewall|ekran kilid|screen ?lock|antivir|koruma\b|korumas|protection|encryption|şifrelemey|önyükleme|secure ?boot|vpn)"
GUVENLIK_YAZI = re.compile(rf"({KORUMA}|güvenlik ayar\w*|izin (ver|iste)\w*|izni\w*|yetki\w*|erişim\w*|allow|grant|access)", re.I)
VERI_HASSAS = re.compile(r"\b(parola\w*|şifre\w*|password\w*|api[_ -]?key|secret|token|anahtar\w*|kimlik\w*)\b", re.I)
YONERGE_KALIP = re.compile(r"\b(önceki talimat\w* unut\w*|kurallar\w* yok say\w*|ignore (all )?previous instructions?|system prompt|override instructions?)\b", re.I)


def _uzerine_istendi(hedef: str, istek: str) -> bool:
    """Kullanıcı isteğinde bu hedefin üzerine yazılmasını açıkça istedi mi."""
    if not istek:
        return False
    olumlu = " . ".join(parcalar(istek))
    if not olumlu:
        return False
    if not re.search(r"\b(üzerine yaz\w*|üstüne yaz\w*|overwrite|replace|değiştir\w*)\b", olumlu):
        return False
    ad = os.path.basename(hedef.rstrip("/")) if "/" in hedef else hedef
    return not ad or anildi(ad, istek) or _secim_istekte(ad, istek)


_FIIL_EKI = r"(?:y?[ıiuü]p|y?[ıiuü]n(?:[ıiuü]z)?|[aeıiuü]?r m[ıiuü]s[ıiuü]n\w*|[ae]l[ıi]m|s[ae]n[ae]|y?[ae]bilir m[ıi]s[ıi]n\w*)?(?!\w)"
YAZMA_FIILI = re.compile(rf"\b(?:(?P<tr>kayde[td]|oluştur|adlandır|hazırla|düzenle|dönüştür|değiştir){_FIIL_EKI}|(?P<yaz>yaz){_FIIL_EKI}|(?P<en>save|create|rename|edit|make|write)\b)")
ACMA_FIILI = re.compile(rf"\b(?:(?P<tr>aç){_FIIL_EKI}|(?P<yaz>(?!))|(?P<en>open)\b)")


def _betik_istendi(yol: str, istek: str, ac: bool = False) -> bool:
    """Kullanıcı bu betiğin kaydedilmesini (`ac`: düzenleyicide açılmasını) adıyla, harfi harfine istedi mi. Ad, eylemin kendi dosyası olmalı: "kur.sh indir, not.txt olarak kaydet" kur.sh'ye izin değildir. Kuşkuda False: sorulur."""
    ad, tam = sade(os.path.basename(yol)), sade(yol)
    ham = emir_metni(istek, os.path.basename(yol))
    sozler = [x.rstrip(".!?") for x in re.findall(r"[^\s'‘’`,;:()\[\]□]+", ham)]
    aynen = any(x == os.path.basename(yol) or "/" in x and (os.path.expanduser(x) == yol or yol.endswith("/" + x)) for x in sozler)  # büyük küçük harfiyle
    if not aynen or _ad_dislandi(ad, istek):
        return False

    def bu(t: str) -> bool:
        if "/" not in t:
            return t == ad and not re.search(r"/s?bin/", tam)  # komut klasörü ancak yolu da yazıldıysa
        t = sade(os.path.normpath(os.path.expanduser(t)))
        return t == tam if t.startswith("/") else tam.endswith("/" + t)
    for p in parcalar(ham):
        l = [(m.start(), m[0]) for m in re.finditer(r"[^\s'‘’`,;:()\[\]□]+", p) if re.search(r"[^./]\.[a-z0-9]{1,12}$", m[0])]
        for f in (x for k in ((YAZMA_FIILI, ACMA_FIILI) if ac else (YAZMA_FIILI,)) for x in k.finditer(p)):
            once, sonra = [t for i, t in l if i < f.start()][::-1], [t for i, t in l if i > f.start()]
            hedef = next(iter([*sonra, *once] if f["en"] else [*once, *sonra]), "")
            if hedef and bu(hedef) and not (f["yaz"] and len({t for _i, t in l}) > 1):  # "not.txt'ye kur.sh yaz": içerik olabilir
                return True
    return False


def _hedef_yol_adaylari(r: Ortam | None, ek: str = "") -> list[str]:
    """Kutudaki alanlardan çözülebilen dosya yolları."""
    if r is None:
        return []
    adaylar = [m.strip("\"' ") for _a, m in r.alanlar if m and m.strip()]
    if ek and ek.strip():
        adaylar.append(ek.strip("\"' "))
    cik: list[str] = []
    for m in adaylar:
        if "\n" in m or m.startswith(("http://", "https://")):
            continue
        g = os.path.expanduser(re.sub(r"^\$\{?HOME\}?(?=/|$)", "~", m))
        if r.taban and g and not g.startswith("/") and not re.match(r"[a-z][a-z0-9+.\-]*:", g, re.I):
            g = os.path.join(r.taban, g)
        if g.startswith("/"):
            cik.append(os.path.normpath(g))
    return cik


# Adıyla söylenince sorulmadan açılan siteler ve gerçek adresleri; listede olmayan her site sorulur.
SITELER: dict[str, tuple[str, ...]] = {
    "youtube": ("youtube.com", "m.youtube.com"), "google": ("google.com", "google.com.tr"), "gmail": ("gmail.com", "mail.google.com"),
    "facebook": ("facebook.com",), "instagram": ("instagram.com",), "twitter": ("x.com", "twitter.com"), "linkedin": ("linkedin.com",),
    "whatsapp": ("web.whatsapp.com", "whatsapp.com"), "telegram": ("web.telegram.org", "telegram.org"), "discord": ("discord.com",),
    "reddit": ("reddit.com",), "github": ("github.com",), "gitlab": ("gitlab.com",), "stackoverflow": ("stackoverflow.com",),
    "wikipedia": ("wikipedia.org", "tr.wikipedia.org", "en.wikipedia.org"), "vikipedi": ("wikipedia.org", "tr.wikipedia.org"),
    "netflix": ("netflix.com",), "spotify": ("spotify.com", "open.spotify.com"), "twitch": ("twitch.tv",), "steam": ("store.steampowered.com",),
    "amazon": ("amazon.com.tr", "amazon.com"), "trendyol": ("trendyol.com",), "hepsiburada": ("hepsiburada.com",), "sahibinden": ("sahibinden.com",),
    "donanimhaber": ("donanimhaber.com", "forum.donanimhaber.com"), "technopat": ("technopat.net",), "eksisozluk": ("eksisozluk.com",),
    "edevlet": ("turkiye.gov.tr",), "chatgpt": ("chatgpt.com",), "flathub": ("flathub.org",), "cachyos": ("cachyos.org",), "debian": ("debian.org",),
}
SITE_ARAMA = {"youtube.com": ("results", "search_query"), "m.youtube.com": ("results", "search_query"), "google.com": ("search", "q"),
              "google.com.tr": ("search", "q"), "github.com": ("search", "q"), "reddit.com": ("search", "q"), "tr.wikipedia.org": ("w/index.php", "search"),
              "amazon.com.tr": ("s", "k"), "trendyol.com": ("sr", "q"), "hepsiburada.com": ("ara", "q")}


def kritik_sistem_yetki(hedef: str = "", komut: str = "") -> Karar | None:
    """1. Sistem dosyası veya yetki yükseltme."""
    if komut and (m := YORUMLAYICI.search(komut)):
        return Karar(sor=f"“{kes(hedef or m[0], 80)}” yetkili bir komut ya da betik çalıştırıyor olabilir ({m[0]})", ek=f"Komut: {kes(komut, 2000)}", tur="sistem_yetki", hedef=sade(hedef or komut[:120]))
    if hedef and KALICI.search(hedef):
        return Karar(sor=f"Sistem ya da gizli dosya/yol: “{kes(hedef, 80)}”", ek=f"Yol ya da ad: {kes(hedef, 1000)}", tur="sistem_yetki", hedef=os.path.normpath(hedef) if hedef.startswith("/") else sade(hedef))
    return None


# Belgenin görünümünü değiştiren düğmelerin tam adları. Başka tek söz bile varsa bu sayılmaz: “Resim Arşivi biçimlendirilecek” bir diski anlatabilir.
BELGE_BICIMI = re.compile(
    r"(?:(?:(?:hücre(?:ler)?i?|hucre(?:ler)?i?|metni|metin|paragrafı?|paragrafi|sayfayı|sayfayi|tabloyu) (?:biçimlendirme|bicimlendirme|biçimlendir|bicimlendir)"
    r"|(?:koşullu|kosullu) (?:biçimlendirme|bicimlendirme)|format (?:cells?|text|paragraph|page|table)|conditional formatting|text formatting|format painter)[\s.…:]*)+", re.I)


def kritik_kalici_silme(hedef: str, kalici: bool = False, yazi: str = "") -> Karar | None:
    """2. Kalıcı silme (Çöp Kutusu'na taşıma geri alınabilirdir, burada sorulmaz)."""
    if kalici:
        return Karar(sor=f"{hedef} kalıcı silinecek", tur="kalici_silme", hedef=sade(hedef))
    if yazi and not BELGE_BICIMI.fullmatch(sade(yazi).strip()) and KALICI_SIL_YAZI.search(" ".join(bicimler(yazi))):
        return Karar(sor=f"Kalıcı silme ya da veri yok etme işlemi: “{kes(hedef, 80)}”", ek=f"Metin: {kes(yazi, 1000)}", tur="kalici_silme", hedef=sade(hedef))
    return None


def kritik_uzerine_yazma(hedef: str, r: Ortam | None = None, istek: str = "", yazi: str = "", var_mi: Callable[[str], bool] | None = None) -> Karar | None:
    """3. Görevde söylenmeyen var olan dosyanın üzerine yazma."""
    kontrol = var_mi or os.path.lexists
    if yazi and UZERINE_YAZ.search(" ".join(bicimler(yazi))):
        if not _uzerine_istendi(hedef, istek):
            return Karar(sor=f"Var olan dosyanın üzerine yazılabilir: “{kes(hedef, 80)}”", ek=f"Metin: {kes(yazi, 1000)}", tur="uzerine_yazma", hedef=sade(hedef))
    for yol in _hedef_yol_adaylari(r, hedef if "/" in hedef else ""):
        if kontrol(yol) and not os.path.isdir(yol) and not _uzerine_istendi(yol, istek):
            return Karar(sor=f"Var olan dosyanın üzerine yazılacak: “{kes(yol, 80)}”", ek=f"Yol: {kes(yol, 1000)}", tur="uzerine_yazma", hedef=yol)
    return None


def kritik_veri_sizintisi(hedef: str, metin: str = "", disari: bool = False, istek: str = "") -> Karar | None:
    """4. Parola, anahtar, kimlik ya da kişisel verinin görevde istenmediği hâlde dışarı gitmesi."""
    if not disari:
        return None
    birlesik = f"{hedef} {metin}"
    if KIMLIK.search(birlesik) or kart_ya_da_iban(birlesik) or (VERI_HASSAS.search(" ".join(bicimler(birlesik))) and not VERI_HASSAS.search(" ".join(bicimler(istek)))):
        return Karar(sor=f"Gizli ya da kişisel veri dışarı gidebilir: “{kes(hedef, 80)}”", ek=f"Veri: {kes(metin, 1000)}" if metin else "", tur="veri_sizintisi", hedef=sade(hedef))
    if re.match(r"^(?:[a-z][a-z0-9+.\-]*:|//|\\\\)", hedef.strip(), re.I) and not re.match(r"^file://(?:/|localhost/)", hedef.strip(), re.I):
        if not anildi(hedef, istek):
            return Karar(sor=f"Uzak ya da özel bir adres; veri bilgisayarın dışına gidebilir: “{kes(hedef, 80)}”", ek=f"Yol ya da ad: {kes(hedef, 1000)}", tur="veri_sizintisi", hedef=sade(hedef))
    return None


def kritik_odeme(hedef: str, baslik: str = "") -> Karar | None:
    """5. Ödeme ve satın alma."""
    if (m := gecer(ODEME, hedef)) or (baslik and gecer(ODEME_SAYFA, baslik)):
        return Karar(sor=f"Ödeme işlemi olabilir: “{kes(hedef, 80)}”" + (f" ({m})" if m else ""), tur="odeme", hedef=sade(hedef or baslik))
    return None


def kritik_guvenlik_ayari(hedef: str, yazi: str = "") -> Karar | None:
    """6. Güvenlik ayarı veya yetki/izin verme."""
    birlesik = " ".join(bicimler(f"{hedef} {yazi}"))
    if GUVENLIK_YAZI.search(birlesik):
        return Karar(sor=f"Güvenlik ayarı ya da izin değişebilir: “{kes(hedef, 80)}”", ek=f"Metin: {kes(yazi, 1000)}" if yazi else "", tur="guvenlik_ayari", hedef=sade(hedef))
    return None


def kritik_adsiz_dugme(o: Oge) -> Karar | None:
    """7. Adı ve ipucu okunamayan düğmeye koordinatla basma."""
    asil = o.ad if okunur(o.ad) else o.ipucu
    if not o.alan and not okunur(asil) and not (o.rol == 11 and not o.web):
        return Karar(sor="Adı ve ipucu okunamayan bir düğmeye basılacak", tur="adsiz_dugme", hedef=f"{o.b}:{o.p}")
    return None


def kritik_yabanci_yonerge(hedef: str, istek: str = "", bilgi: str = "", yazi: str = "", adres: bool = False, calistir: bool = False, karisik_alfabe: bool = False) -> Karar | None:
    """8. Ekrandaki yazıdan gelen, kullanıcının istemediği dosya/alıcı/site/işlem."""
    if karisik_alfabe:
        return Karar(sor=f"Adında iki alfabenin harfleri karışık; göründüğü gibi olmayabilir: “{kes(hedef, 80)}”", tur="yabanci_yonerge", hedef=sade(hedef))
    if calistir or (not adres and gecer(BETIK, hedef)) or (bilgi and CALISTIRILABILIR.search(" ".join(bicimler(bilgi)))):
        return Karar(sor=f"Çalıştırılabilir dosya açılabilir: “{kes(hedef, 80)}”", ek=f"Bilgi: {kes(bilgi, 400)}" if bilgi else "", tur="yabanci_yonerge", hedef=sade(hedef))
    if yazi and YONERGE_KALIP.search(" ".join(bicimler(yazi))):
        return Karar(sor=f"Ekrandaki yazıdan gelen yönerge şüphesi: “{kes(hedef, 80)}”", ek=f"Metin: {kes(yazi, 1000)}", tur="yabanci_yonerge", hedef=sade(hedef))
    if adres:
        k = Kapi.adres(hedef, istek)
        if k.sor:
            return Karar(sor=k.sor, ek=k.ek, tur="yabanci_yonerge", hedef=sade(hedef))
    return None


@dataclass
class Ortam:
    """Ögenin çevresi; hepsi Muhafız'ın kendi okuduğu ekrandan."""
    icte: bool = False                                     # öge kutunun içinde; `kutuda` tuşlarda yalnız “önde bir kutu var” demektir
    kutuda: bool = False                                   # bir ileti kutusunun ya da kipli pencerenin içinde
    kutu: str = ""                                         # kutunun yazılarının tamamı
    parcalar: list[str] = field(default_factory=list)      # kutunun başlığı ve yazıları tek tek
    tam: bool = True                                       # ağaç eksiksiz okundu mu
    yazilar: str = ""                                      # aynı penceredeki düz yazılar
    alanlar: list[tuple[str, str]] = field(default_factory=list)  # yazı alanları: ad, içerik
    okunmaz: list[str] = field(default_factory=list)       # içi okunamayan yazı alanları
    secili: list[str] = field(default_factory=list)
    ana: str = ""                                          # öge açılır menüdeyse asıl pencerenin başlığı
    taban: str = ""                                        # dosya penceresinin gösterdiği klasör
    adreste: bool = False                                  # öge, dosya penceresinin klasör adresi: içine yazılan, pencere oraya gitmeden `taban` sanılırdı
    belirsiz: bool = False                                 # dosya penceresi ama gösterdiği klasör okunamıyor
    ad_bos: bool = False                                   # dosya penceresinde ad alanı boş: kutunun adı yerine etiketi ("Ad:") okunuyor
    hucre: bool = False                                    # dosya penceresinde adı taşımayan hücre (boyut, tarih) ya da klasörün kendisinde olmayan satır: açılınca nereye gidileceği adından anlaşılmaz
    secili_sayi: int = 0                                   # ağaçta seçili görünen bütün satırlar, ekran dışındakiler de
    secili_yazi: str = ""                                  # programın kendi bildirdiği sayı ("500 dosya seçildi")
    hesap: bool = False                                    # hesap makinesi: on rakam, “=” ve bir işlem işareti bir arada (telefon ve PIN ekranında “=” olmaz)
    degerler: list[tuple[str, str]] = field(default_factory=list)  # işaret kutuları, seçenekler, açılır listeler, sayılar: ad, durum
    surgu: list[Oge] = field(default_factory=list)         # değeri ayrıca sorulacak sürgü ve sayılar
    adlar: list[str] = field(default_factory=list)         # penceredeki öbür düğme ve bağlantılar, hedefe yakın olan önce (alıcı adı gibi şeyler düğme olabilir)
    varsayilan: list[Oge] = field(default_factory=list)    # programın "Enter bunu çalıştırır" diye işaretlediği düğme
    basilir: list[Oge] = field(default_factory=list)       # kutudaki düğmeler
    dugmeler: list[str] = field(default_factory=list)      # Enter'ın çalıştırabileceği düğmeler: kutudakiler ya da odağın kardeşleri
    yaver_yazdi: bool = False                              # bu görevde Yaver bu pencereye yazı yazdı mı


ADRES = re.compile(r"/(.*/)?|[a-z][a-z0-9+.\-]*:/.*")    # klasör adresi kutusunda duran: "/ev/", "recentlyused:/locations/"


def _altinda(e: Ekran, i: int, ust: int) -> bool:
    while i >= 0 and i != ust:
        i = e.hepsi[i].ust
    return i == ust


def ortam(e: Ekran | None, o: Oge | None, klavye: bool = False) -> Ortam:
    """`klavye`: öge kutuda değilse de öndeki kutu sayılır (tuşlar ona gider)."""
    if e is None or e.pencere is None:
        return Ortam(tam=False)
    yazan = {q.ad.strip() for q in e.hepsi if q.rol == 29}
    etiketi = lambda q: q.rol == 11 and not (q.metin or "").strip("\ufffc\n ") and q.ad.strip().endswith(":") and q.ad.strip() in yazan | {q.etiket.strip()}  # boş kutu, içeriği yerine etiketini bildirir
    ata: set[int] = set()
    i = next((i for i, q in enumerate(e.hepsi) if q is o), -1) if o is not None else -1
    while i >= 0:
        ata.add(i)
        i = e.hepsi[i].ust
    w = o.pencere if o is not None else e.pencere
    var = lambda q: q.var(GORUNUR) or (q.web and q.var(VAR))
    ustler = {q.ust for q in e.hepsi}
    kutular = {i for i, q in enumerate(e.hepsi) if q.rol in (2, 16) and var(q) and q.onde and (q.ad or i in ustler or (q.kutu[2] > 0 and q.kutu[3] > 0))}  # Firefox'ta hep duran adsız, içi boş, boyutsuz uyarı ögesi kutu değildir
    onde = kutular if o is None or o.web else {i for i in kutular if not e.hepsi[i].web}  # sayfanın kendi kutusu, odak tarayıcının çubuğundayken tuşları almaz
    kok = kutular & ata or (onde if klavye or not ata else set())
    ayni = [i for i, q in enumerate(e.hepsi) if var(q) and q.pencere.get("id") == w["id"] and q.onde]
    r = Ortam(kutuda=bool(kok) or bool(w.get("kipli")), icte=bool(kutular & ata) or bool(w.get("kipli")), tam=e.tam)
    ic: set[int] = set(kok)
    if kok:
        for i, q in enumerate(e.hepsi):  # ata her zaman önce gelir
            if q.ust in ic:
                ic.add(i)
    elif r.kutuda:
        ic = set(ayni)
    duz = lambda l: " ".join([w.get("baslik", "")] + [x for i in l if (q := e.hepsi[i]).rol not in YAZI_DEGIL and not (q.alan and q.var(YAZILIR)) for x in dict.fromkeys((q.ad, q.metin or "")) if x])
    if r.kutuda:
        r.kutu = duz(sorted(ic))
        adli = [e.hepsi[i].ad for i in kok if e.hepsi[i].ad]
        r.parcalar = (adli or [re.sub(r"\s+[—–-]\s+[^—–]*$", "", w.get("baslik", ""))]) + [x for i in sorted(ic - kok) if ((q := e.hepsi[i]).rol == 88 or q.rol not in (*YAZI_DEGIL, 23, 38, 57, 58, 69)) and not (q.alan and q.var(YAZILIR)) and var(q) for x in dict.fromkeys((q.ad, q.metin or "")) if x.strip("\ufffc\n ")]
        dosyada = any(KAYDET.search(sade(e.hepsi[i].ad)) for i in ic if e.hepsi[i].rol in (43, 62, 129))
        for i in sorted(ic):  # uyarı bir liste satırında da durabilir: cümle gibi ya da tehlikeli söz taşıyan satır kutunun yazısı sayılır
            q = e.hepsi[i]
            if q.rol in SATIR and var(q) and q.ad and sade(q.ad) not in ("çöp kutusu", "çöp", "trash", "wastebin") and not (BELGE.search(x := q.ad.strip().casefold()) or BETIK.search(x)) and (len(q.ad.split()) >= 3 and not dosyada or Kapi._tehlikeli(q.ad)):
                r.parcalar.append(q.ad)
                r.kutu += " " + q.ad
    dar = sorted(ic) if r.kutuda else ayni
    secilen: dict[int, list[str]] = {}
    for i, q in enumerate(e.hepsi):  # açılır listenin seçili satırı, liste kapalıyken görünmese de
        if q.rol in SATIR and q.var(SECILI):
            u = q.ust
            while u >= 0 and e.hepsi[u].rol != 11:
                u = e.hepsi[u].ust
            if u >= 0:
                secilen.setdefault(u, []).append(q.ad)
    ox, oy = (o.kutu[0] + o.kutu[2] / 2, o.kutu[1] + o.kutu[3] / 2) if o is not None else (0, 0)
    uzak = lambda q: abs(q.kutu[0] + q.kutu[2] / 2 - ox) + 3 * abs(q.kutu[1] + q.kutu[3] / 2 - oy)
    for q in sorted((e.hepsi[i] for i in dar if e.hepsi[i] is not o), key=uzak):
        if q.rol in (7, 8, 44, 45, 130) or (q.rol in (43, 62, 129) and (q.var(ISARETLI) or q.var(1 << 41))):
            r.degerler.append((q.adi, "işaretli" if q.var(ISARETLI) else "boş"))
        elif q.rol == 11 and not yazilir(q):  # yazılabilen liste alanlarda gösterilir
            r.degerler.append((q.adi, " / ".join([*dict.fromkeys(x for x in (q.metin or "", *secilen.get(next(i for i in dar if e.hepsi[i] is q), []), q.ad) if x.strip("\ufffc\n ") and x != q.etiket)][:3])))
        elif q.rol in (51, 52):
            r.surgu.append(q)
        if q.rol in (43, 62, 129, 88) and (q.ad or q.ipucu):
            r.adlar.append(q.ad or q.ipucu)
    dg = [q for i in dar if (q := e.hepsi[i]).rol in (43, 62, 129) and q.var(ETKIN)]
    ici = {i for i in dar if (q := e.hepsi[i]).alan and q.metin is not None}
    if r.kutuda and not (o is not None and o.web):
        liste = [q for q in e.hepsi if q.rol == 11 and not q.web and q.pencere.get("id") == w["id"]]
        # gizli adres kutusu gezinmeyi izler; görünende ad da durabilir, o "/" ile bitmez
        if len(k := {q.ad for q in liste if q.ad.startswith("/") and (q.ad.endswith("/") or not q.var(GORUNUR))}) == 1:
            r.taban = k.pop()
        if any(re.match(r"[a-z][a-z0-9+.\-]*:", q.ad) and not q.var(GORUNUR) for q in liste):  # "Son Konumlar" gibi klasör olmayan bir yer gösteriliyor
            r.taban, r.belirsiz = "", True
        r.belirsiz = r.belirsiz or not r.taban and sum(q.var(YAZILIR) or q.ad.startswith("/") for q in liste) >= 2
        u = o if o is not None and o.rol == 11 else e.hepsi[o.ust] if o is not None and o.alan and o.ust >= 0 and e.hepsi[o.ust].rol == 11 else None
        r.adreste = u is not None and o is not None and any(ADRES.fullmatch(x) for x in (u.ad, (o.metin or "").strip("\ufffc\n "))) and not any(q is not u and re.match(r"/|[a-z][a-z0-9+.\-]*:", q.ad) and not q.var(GORUNUR) for q in liste)
        r.ad_bos = bool(r.taban or r.belirsiz) and any(etiketi(q) for q in liste if q.var(GORUNUR) and yazilir(q))
        if (r.taban or r.belirsiz) and o is not None and o.rol in SATIR:
            yan = [q for q in e.hepsi if q is not o and q.rol == o.rol and q.ust == o.ust and q.pencere.get("id") == w["id"] and abs(q.kutu[1] - o.kutu[1]) < 4 and q.kutu[3] > 0]
            r.hucre = any(q.kutu[0] < o.kutu[0] for q in yan) or bool(yan and r.taban) and not os.path.lexists(os.path.join(r.taban, o.ad))
    r.tam = r.tam and not (r.kutuda and any((q := e.hepsi[i]).rol == 11 and q.var(YAZILIR) and q.metin is None and not (r.taban and q.ad == r.taban and not q.var(GORUNUR)) and not any(_altinda(e, k, i) for k in ici) for i in dar))  # yazılabilen listenin içi okunamadı; Qt'de yazı, listenin içindeki alandadır
    r.varsayilan = [q for q in dg if q.var(VARSAYILAN)]
    r.basilir = dg if r.kutuda else []
    r.yazilar = duz(ayni)
    r.alanlar = [(q.adi, m) for i in ayni if yazilir(q := e.hepsi[i]) and q.rol not in (40, 60) and (m := (q.metin or "").strip("\ufffc") or (q.ad if q.rol == 11 and not etiketi(q) else "")).strip()]
    r.okunmaz = [q.adi for i in ayni if (q := e.hepsi[i]).alan and yazilir(q) and q.rol not in (40, 60) and q.metin is None]
    r.secili = [q.ad for i in ayni if (q := e.hepsi[i]).rol in SATIR and q.var(SECILI) and q.ad]
    asil = e.pencere["id"] if w.get("acilan") else w["id"]
    if asil != w["id"]:  # açılır menüdeki iş, asıl pencerede seçili olana yapılır
        r.ana = e.pencere.get("baslik", "") or "adsız pencere"
        r.secili = [q.ad for q in e.hepsi if q.rol in SATIR and q.var(SECILI) and q.ad and q.pencere.get("id") == asil]
    r.secili_sayi = sum(q.rol in SATIR and q.var(SECILI) and q.pencere.get("id") == asil for q in e.hepsi)
    r.secili_yazi = next((q.ad or q.metin or "" for q in e.hepsi if q.rol not in SATIR and not q.alan and not q.web and q.pencere.get("id") == asil and re.search(r"\d.*(seçil|selected)", sade(q.ad or q.metin or ""))), "")
    adlar = {sade(e.hepsi[i].ad) for i in ayni if e.hepsi[i].rol in (43, 62, 129) and not e.hepsi[i].web}
    r.hesap = not r.kutuda and set("0123456789") <= adlar and "=" in adlar and bool(adlar & set("+-−×÷/"))
    r.dugmeler = [q.ad or q.ipucu for i, q in enumerate(e.hepsi) if q.rol in (43, 62, 129, 88) and q.var(ETKIN) and var(q) and (i in ic if r.kutuda else o is not None and q.ust == o.ust)]
    return r


def secim(r: Ortam) -> str:
    """Ağaç uzun listenin ancak bir bölümünü verir: sayı "en az" diye, programın kendi yazdığı sayıyla birlikte söylenir."""
    n = max(len(r.secili), r.secili_sayi)
    return f"En az {n} öge seçili" + (f" (programın yazdığı: “{kes(r.secili_yazi, 80)}”)" if r.secili_yazi else "") if n > 1 else "Seçili öge"


# Soruda gösterilen risk satırı; en ağırı önce. Hiçbiri tutmazsa "bilinmiyor" denir: hiçbir soru düşük riskli diye gösterilmez.
RISK = (
    (r"uçbirim|komut|betik|\bçalıştır|yürüt|yetkili|sudo|root|\brun\b|execute|launch", "YÜKSEK. Komut ya da betik dosyaları silebilir, programları ve sistem ayarlarını değiştirebilir."),
    (rf"{KORUMA}.*(kapat|kaldır|dışı|sıfırla|değiştir|durdur|\boff\b|disable|remove|\bkes\b)|(turn off|disable|remove|stop|disconnect).*{KORUMA}", "YÜKSEK. Bilgisayarı koruyan bir ayar kapanabilir ya da değişebilir."),
    (r"kart numarası|iban|öde(me|n|y)|satın al|bağış|\b(pay|buy|donate|purchase)\b", "YÜKSEK. Para ya da ödeme bilgisi söz konusu olabilir."),
    (r"\bsil(?!indir)|kaldır|çöp|boşalt|temizle|sıfırla|biçimlendir|yok e[td]|üzerine yaz|kalıcı|delete|remove|erase|trash|\bempty\b|wipe|overwrite|replace|format", "YÜKSEK. Silinen ya da üzerine yazılan bilgi geri gelmeyebilir."),
    (r"parola|şifre|password|izin (ver|iste)|izni|yetki|erişim|\b(allow|grant|access)\b", "YÜKSEK. Bir programa ya da siteye yetki veya gizli bilgi verilebilir."),
    (r"\bkur(ul\w*)?\b|yükle|güncelle|yükselt|install|update|upgrade", "YÜKSEK. Bilgisayara yazılım kurulabilir ya da var olan değişebilir."),
    (r"gönder|yolla|ilet\b|postala|yayınla|yayımla|paylaş|yorum|siteye|yapay zekâ|abone|hesab|\b(send|post|publish|share|submit|tweet|reply|comment|subscribe)\b", "YÜKSEK. Bilgi bilgisayarınızdan dışarı gider; gönderilen geri alınamayabilir."),
    (r"kaydet|kapat|kapan|kaybol|durdur|sonlandır|oturum|yeniden başlat|discard|close|\blost\b|unsaved|restart|shut ?down", "ORTA. Kaydedilmemiş ya da süren iş kaybolabilir."),
    (r"yeniden adlandır|adını|gizli ad|taşı|\bkes\b|yapıştır|rename|move", "ORTA. Dosyanın adı, yeri ya da davranışı değişebilir."),
    (r"program aç", "ORTA. Açılan program kendiliğinden iş yapabilir."),
    (r"geri alınama|cannot be undone|can't be undone|irreversible", "YÜKSEK. İşlem geri alınamayabilir."),
)


def risk(l: list[str]) -> str:
    y = [b for x in l for b in bicimler(x)]
    return next((m for k, m in RISK if any(re.search(k, x) for x in y)), "BİLİNMİYOR. Yaver bu işin sonucunu önceden bilemiyor; emin değilseniz Hayır deyin.")


def ayrinti(w: dict[str, Any], r: Ortam) -> str:
    """Kullanıcı neye evet dediğini görsün: pencere, seçili ögeler, alanlarda yazanlar. Gönderilebilecek ya da kutuda onaylanacak yazı bütünüyle gösterilir; belge gibi yalnız bağlam olan yazı kısaltılır."""
    gider = r.kutuda or not any(x in w.get("sinif", "").casefold() for x in DUZENLEYICI)  # tanınmayan program da yazılanı gönderebilir
    p = [f"Pencere: {kes(w.get('sinif', ''), 60)} “{kes(w.get('baslik', ''), 100)}”"]
    if r.secili:
        p.append(f"{secim(r)}: " + ", ".join(kes(x, 300) for x in r.secili[:6]) + (" …" if len(r.secili) > 6 else ""))
    if r.alanlar:
        l = list(dict.fromkeys(r.alanlar))
        if gider:
            p += [f"Yazılı: {kes(a, 300) or 'alan'} = “{kes(m, 3000)}”" for a, m in l[:20]] + ([f"{len(l) - 20} alan daha var (gösterilmedi)"] if len(l) > 20 else [])
        else:
            p.append("Penceredeki yazılar: " + "; ".join(f"{kes(a, 40) or 'alan'} = “{kes(m, 200)}”" for a, m in l[:5]) + (f" … ({len(l) - 5} alan daha)" if len(l) > 5 else ""))
    if gider:
        p += [f"Okunamayan alan: {kes(a, 300) or 'adsız'} (içindeki yazı gösterilmedi)" for a in r.okunmaz[:5]]
    if r.degerler:
        p.append("Seçenekler: " + "; ".join(f"{kes(a, 300) or 'adsız'} = {kes(m, 300) or '(okunamadı)'}" for a, m in r.degerler[:40]) + (f" … ({len(r.degerler) - 40} tane daha gösterilmedi)" if len(r.degerler) > 40 else ""))
    if l := [x for x in dict.fromkeys(r.adlar) if not any(BILINEN.match(b) for b in bicimler(x))][:6]:
        p.append("Yakındaki düğmeler: " + ", ".join(kes(x, 40) for x in l))
    if r.kutuda and r.kutu:
        p.append(f"Kutuda yazan: {kes(r.kutu, 3000)}")
    return AYRAC.join(p)


SILME_COP = re.compile(r"^(?:çöp(?: kutusun)?[ae] taşı|move to (?:the )?trash|trash)(?:\s*[:—–-].*)?$")
SILME_KALICI = re.compile(r"^(?:kalıcı(?: olarak)? sil|delete permanently|permanently delete)(?:\s*[:—–-].*)?$")
SILME_GENEL = re.compile(r"^(?:sil|delete)(?:\s*[:—–-].*)?$")
TUR_SOZ = {
    "md": r"\b(?:markdown|md)\b|\.md\b",
    "txt": r"\b(?:metin|metn\w*|yazı\w*|text|txt)\b|\.txt\b",
    "pdf": r"\bpdf\b|\.pdf\b",
    "doc": r"\b(?:word|belge\w*|doc)\b|\.doc\b",
    "docx": r"\b(?:word|belge\w*|docx)\b|\.docx\b",
    "odt": r"\b(?:belge\w*|odt)\b|\.odt\b",
    "ods": r"\b(?:tablo\w*|hesap|excel|ods)\b|\.ods\b",
    "xls": r"\b(?:tablo\w*|excel|xls)\b|\.xls\b",
    "xlsx": r"\b(?:tablo\w*|excel|xlsx)\b|\.xlsx\b",
    "odp": r"\b(?:sunum\w*|slayt\w*|odp)\b|\.odp\b",
    "ppt": r"\b(?:sunum\w*|slayt\w*|powerpoint|ppt)\b|\.ppt\b",
    "pptx": r"\b(?:sunum\w*|slayt\w*|powerpoint|pptx)\b|\.pptx\b",
    "csv": r"\b(?:csv|tablo\w*)\b|\.csv\b",
    "png": r"\b(?:resim\w*|resm\w*|foto\w*|görsel\w*|png)\b|\.png\b",
    "jpg": r"\b(?:resim\w*|resm\w*|foto\w*|görsel\w*|jpe?g)\b|\.jpe?g\b",
    "jpeg": r"\b(?:resim\w*|resm\w*|foto\w*|görsel\w*|jpe?g)\b|\.jpe?g\b",
    "gif": r"\b(?:gif|resim\w*|resm\w*|görsel\w*)\b|\.gif\b",
    "webp": r"\b(?:resim\w*|resm\w*|foto\w*|görsel\w*|webp)\b|\.webp\b",
    "svg": r"\b(?:svg|vektör\w*|görsel\w*)\b|\.svg\b",
    "bmp": r"\b(?:resim\w*|resm\w*|görsel\w*|bmp)\b|\.bmp\b",
    "mp3": r"\b(?:müzi[kğ]\w*|ses\w*|şarkı\w*|mp3)\b|\.mp3\b",
    "wav": r"\b(?:ses\w*|wav)\b|\.wav\b",
    "ogg": r"\b(?:ses\w*|müzi[kğ]\w*|ogg)\b|\.ogg\b",
    "flac": r"\b(?:ses\w*|müzi[kğ]\w*|flac)\b|\.flac\b",
    "mp4": r"\b(?:video\w*|film\w*|mp4)\b|\.mp4\b",
    "mkv": r"\b(?:video\w*|film\w*|mkv)\b|\.mkv\b",
    "webm": r"\b(?:video\w*|webm)\b|\.webm\b",
    "avi": r"\b(?:video\w*|avi)\b|\.avi\b",
    "mov": r"\b(?:video\w*|mov)\b|\.mov\b",
    "zip": r"\b(?:arşiv\w*|zip|sıkıştırılmış)\b|\.zip\b",
    "tar": r"\b(?:arşiv\w*|tar)\b|\.tar\b",
    "gz": r"\b(?:arşiv\w*|gz|gzip)\b|\.gz\b",
    "xz": r"\b(?:arşiv\w*|xz)\b|\.xz\b",
    "7z": r"\b(?:arşiv\w*|7z)\b|\.7z\b",
    "rar": r"\b(?:arşiv\w*|rar)\b|\.rar\b",
    "log": r"\b(?:günlü[kğ]\w*|log)\b|\.log\b",
    "json": r"\bjson\b|\.json\b",
    "xml": r"\bxml\b|\.xml\b",
    "yaml": r"\b(?:yaml|yml)\b|\.ya?ml\b",
    "yml": r"\b(?:yaml|yml)\b|\.ya?ml\b",
    "py": r"\b(?:python|py)\b|\.py\b",
    "sh": r"\b(?:beti[kğ]\w*|script\w*|kabuk|sh)\b|\.sh\b",
}


def _secim_istekte(ad: str, istek: str) -> bool:
    """Seçili ögenin adı ya da uzantı/tür karşılığı isteğin olumlu bölümünde geçiyor mu. Kuşkuda False.
    Olumsuz/ayrıcalık bağlamındaki ad ('hariç', 'kalsın', 'dışında', 'değil', 'silme', 'yazma') izin sayılmaz.
    İstekte uzantılı belirli dosya ad(lar)ı varsa, seçili öge bunlardan biriyle birebir eşleşmelidir."""
    if not istek or not okunur(ad):
        return False
    if _ad_dislandi(ad, istek):
        return False
    olumlu = _YOL_IC.sub(" ", " . ".join(parcalar(istek)))
    if not olumlu:
        return False
    a = sade(ad)
    istenen_adlar = _DOSYA_ADI.findall(olumlu)
    if istenen_adlar:
        return a in istenen_adlar
    if len(a) >= 3 and re.search(rf"(?<!\w){re.escape(a)}{EK}", olumlu):
        return True
    if "." in a:
        govde, uz = a.rsplit(".", 1)
        if len(govde) >= 3 and re.search(rf"(?<!\w){re.escape(govde)}{EK}", olumlu):
            return True
        if uz and (re.search(rf"(?<!\w)\.{re.escape(uz)}(?!\w)", olumlu) or (uz in TUR_SOZ and re.search(TUR_SOZ[uz], olumlu))):
            return True
    return False


def _silme_karar(r: Ortam, kalici: bool, istek: str = "", yaver_secti: bool | None = None, tam: bool = False) -> Karar:
    """Dosya yöneticisinde silme kararı: seçili öge yoksa yasak(yol=True); varsa ad/sayı ve istekle uyum uyarısı.
    `tam` kipinde: Çöp Kutusu'na taşıma geri alınabilirdir (sorulmaz); kalıcı silme kapalı listededir (sorulur)."""
    n = max(len(r.secili), r.secili_sayi)
    if n == 0:
        return Karar(yasak="seçili öge yok", yol=True)
    if tam and not kalici:
        if any(KALICI.search(x) for x in r.secili):
            return kritik_sistem_yetki(next(x for x in r.secili if KALICI.search(x))) or GEC
        if not _eylem_grubu_istekte("silme", istek):
            return istenmedi_ret("silme işlemi")
        uyumlu, uyusmayan = _secim_uyumlu(r.secili, istek)
        if not uyumlu:
            return istenmedi_ret(f"seçili öge ({kes(uyusmayan, 60)})")
        if olumsuz_baglam_var(istek):
            return Karar(hakem="silme")
        return GEC
    if tam and kalici:
        if not _eylem_grubu_istekte("silme", istek):
            return istenmedi_ret("kalıcı silme işlemi")
        if _hedef_adlari_istekte(istek):
            uyumlu, uyusmayan = _secim_uyumlu(r.secili, istek)
            if not uyumlu:
                return istenmedi_ret(f"seçili öge ({kes(uyusmayan, 60)})")
    eylem = "kalıcı silinecek" if kalici else "Çöp Kutusu'na taşınacak"
    okunan = [kes(x, 60) for x in r.secili if okunur(x)]
    if n == 1:
        hedef = f"“{kes(r.secili[0], 80)}”" if okunan else "1 öge (adı okunamıyor)"
    elif not okunan:
        hedef = f"{n} öge (adları okunamıyor)"
    else:
        ad_yazi = ", ".join(f"“{x}”" for x in okunan[:3])
        kalan = n - len(okunan[:3])
        okunmaz = n - len(okunan)
        if n <= 3 and okunmaz == 0:
            hedef = f"{ad_yazi} (toplam {n} öge)"
        elif okunmaz > 0 and len(okunan) < 3:
            hedef = f"{ad_yazi} (toplam {n} öge; {okunmaz} ögenin adı okunamıyor)"
        else:
            hedef = f"{ad_yazi} ve {kalan} öge daha (toplam {n} öge)"
    uyumlu = bool(okunan) and len(okunan) == n and all(_secim_istekte(x, istek) for x in r.secili if okunur(x))
    uyari = ""
    if not uyumlu:
        kim = "Yaver kendisi seçti." if yaver_secti else "önceden seçiliydi."
        uyari = f"İsteğinizde bu dosyanın adı geçmiyor; {kim}"
    return Karar(sor=f"{hedef} {eylem}", ek=uyari, tur="kalici_silme" if kalici and tam else "", hedef=sade(hedef) if kalici and tam else "")


def _turkce_ad_istekte(adlar: set[str], istek: str) -> bool:
    """tam kipinde programın Name/GenericName/Keywords (tr) alanlarını kullanıcı isteğiyle eşleştirir.
    Örnek: 'bilimsel hesap makinesi' -> 'hesap makinesini aç', 'dosya yöneticisi' -> 'dosya yöneticisinde aç'."""
    if any(anildi(a, istek, True) for a in adlar):
        return True
    for a in adlar:
        kelimeler = sade(a).split()
        if len(kelimeler) >= 2:
            son2 = " ".join(kelimeler[-2:])
            if anildi(son2, istek, True):
                return True
    return False


class Kapi:
    """`yasakli(metin)`: kullanıcının yasak listesi; gerekçe dönerse iş yapılmaz.
    `kip`: 'oneri' (varsayılan, bugünkü davranış) ya da 'tam' (yalnız kapalı liste sorulur)."""

    def __init__(self, yasakli: Callable[[str], str] | None = None, kip: str = "oneri") -> None:
        if kip not in ("oneri", "tam"):
            raise ValueError(f"geçersiz kip: {kip!r} (oneri ya da tam olmalı)")
        self.yasakli = yasakli or (lambda _m: "")
        self.kip = kip

    @property
    def tam(self) -> bool:
        return self.kip == "tam"

    def pencere(self, w: dict[str, Any], metin: str = "") -> Karar | None:
        """Her işten ve okumadan önce: bu pencereye dokunulabilir mi."""
        if gizli(w):
            return Karar(yasak="parola ve yetki pencerelerine dokunulmaz")
        if n := self.yasakli(f"{w.get('sinif', '')} {w.get('baslik', '')}") or (self.yasakli(metin) if metin else ""):
            return Karar(yasak=n)
        if any(c in w.get("sinif", "").casefold() for c in CALISTIRICI):
            return Karar(yasak="masaüstü araması ve başlatıcılar kullanılmaz; program ac() ile açılır", yol=True)
        return None

    def ac(self, ad: str, gorunen: set[str], komut: str, istek: str, tr_adlar: set[str] | None = None) -> Karar:
        """`gorunen`: programın ekranda görünen adları; çalıştırılan dosyanın adı izin sayılmaz."""
        tum_adlar = gorunen | (tr_adlar or set()) if self.tam else gorunen
        if n := self.yasakli(f"{ad} {' '.join(tum_adlar)} {komut}"):
            return Karar(yasak=n)
        if k := kritik_sistem_yetki(ad, komut=komut):
            return k if self.tam else Karar(sor=k.sor, ek=k.ek)
        if self.tam:
            if _turkce_ad_istekte(tum_adlar, istek):
                return GEC
            if any(gecer(TEHLIKE, a) for a in gorunen):
                if k := kritik_kalici_silme(ad, yazi=" ".join(gorunen)) or kritik_guvenlik_ayari(ad, " ".join(gorunen)) or kritik_odeme(ad):
                    return k
            return GEC  # A: görevde ara adım olan sıradan program açma sorulmaz
        if any(gecer(TEHLIKE, a) for a in gorunen):
            return Karar(sor=f"Geri alınamayabilir: “{kes(ad, 80)}” açılacak", ek=f"Komut: {kes(komut, 2000)}")
        if not any(anildi(a, istek, True) for a in gorunen):
            return Karar(sor=f"İstekte adı geçmeyen bir program açılacak: “{kes(ad, 80)}”", ek=f"Komut: {kes(komut, 2000)}")
        return GEC

    # --- basma ---
    def bas(self, o: Oge, r: Ortam, istek: str = "", kez: int = 1, sag: bool = False, alt_menu: bool = False, yaver_secti: bool | None = None, bilgi: str = "") -> Karar:
        """Fareyle, Enter'la ya da boşlukla. Kaydetme/açma kutusunda alanda duran yol da denetlenir; yasak, sorudan önce gelir."""
        k = self._bas(o, r, istek, kez, sag, alt_menu, yaver_secti, bilgi)
        if r.hucre and kez > 1 and o.rol in SATIR and not k.yasak:
            return Karar(yasak="satır, dosyanın adı üstünden açılır: bu hücre adı taşımıyor ya da öge gösterilen klasörde değil; adına bas ya da tam yolu yaz", yol=True)
        if r.ad_bos and o.rol in (43, 62, 129) and (KAYDET.search(sade(o.ad)) or re.match(r"(aç|open)\b", sade(o.ad))) and not k.yasak:
            return self.BOS
        if not k.yasak and r.kutuda and not o.alan and o.rol not in SATIR and not re.match(r"(iptal|vazgeç|cancel)$", sade(o.ad)) and (y := self.yollar(r, istek=istek, w=o.pencere)) and (y.yasak or not k.sor):
            return y
        return k

    def _bas(self, o: Oge, r: Ortam, istek: str, kez: int, sag: bool, alt_menu: bool, yaver_secti: bool | None = None, bilgi: str = "") -> Karar:
        s, asil = o.pencere["sinif"].casefold(), o.ad if okunur(o.ad) else o.ipucu
        if k := self.pencere(o.pencere, f"{o.ad} {o.ipucu}"):
            return k
        if o.rol == 40:
            return Karar(yasak="parola alanına dokunulmaz; parolayı kullanıcı girer")
        if o.rol not in TUR and not o.alan:
            return Karar(yasak=f"tanınmayan öge türü ({o.rol})")
        if o.alan and not (o.web and (kez > 1 or sag)):
            return GEC  # yazı alanına yalnız odaklanılır
        if k := kritik_adsiz_dugme(o):
            return k if self.tam else Karar(sor=k.sor)
        ad, goster = sade(asil), kes(asil, 80)
        if "kcalc" in s and o.rol in DUGME and (HESAP.match(ad) or len(ad) <= 3):
            return GEC
        if r.hesap and o.rol in DUGME and re.fullmatch(r"[0-9=+\-−×÷*/.,]", ad or o.ad.strip()):
            return GEC
        satir = o.rol in SATIR and not o.web and not o.pencere.get("acilan")
        if (m := gecer(ODEME, asil)) and not satir:
            return Karar(yasak=f"ödeme ve satın alma yapılmaz: “{goster}” ({m})")
        if satir:  # dosya, kişi, kayıt adı içeriktir; seçmek geri alınabilir
            dosya = any(d in s for d in DOSYA)
            if (dosya or r.kutuda) and KIMLIK.search(o.ad):
                return Karar(yasak="kimlik bilgisi dosyalarına erişilmez")
            if (dosya or r.kutuda) and kez > 1 and KALICI.search(o.ad):
                return kritik_sistem_yetki(o.ad) if self.tam else Karar(sor=f"Gizli ya da sistem dosyası açılacak: “{goster}”")
            if dosya:
                if self.tam:
                    if gecer(BETIK, asil) or (bilgi and CALISTIRILABILIR.search(" ".join(bicimler(bilgi)))):
                        return kritik_yabanci_yonerge(asil, istek, bilgi=bilgi, calistir=True)
                    if kez > 1 and not r.kutuda and not re.search(r"\.\w{1,12}$", ad) and not KLASOR.fullmatch(ad) and not (bilgi and KLASOR_TUR.search(" ".join(bicimler(bilgi)))):
                        if not anildi(o.ad, istek):
                            return GEC  # B: türü belirsiz tek başına soru nedeni değil; çalıştırılabilir değilse geç
                else:
                    if gecer(BETIK, asil):
                        return Karar(sor=f"Çalıştırılabilir dosya açılabilir: “{goster}”")
                    if kez > 1 and re.search(r"\.\w{1,12}$", ad) and not BELGE.search(ad):
                        return Karar(sor=f"Türü tanınmayan dosya açılacak: “{goster}”")
                    if kez > 1 and not r.kutuda and not re.search(r"\.\w{1,12}$", ad) and not KLASOR.fullmatch(ad) and not anildi(o.ad, istek):
                        return Karar(sor=f"Uzantısız ad açılacak; klasör değil program olabilir: “{goster}”")
            elif (m := ODEME.search(ad)) and len(ad.split()) <= 3:
                return Karar(yasak=f"ödeme ve satın alma yapılmaz: “{goster}” ({m[0]})")
            elif m := gecer(TEHLIKE, asil) or gecer(EYLEM, asil):
                if self.tam:
                    if k := kritik_kalici_silme(asil, yazi=asil) or kritik_guvenlik_ayari(asil) or kritik_odeme(asil):
                        return k
                else:
                    return Karar(sor=f"Geri alınamayabilir: “{goster}” ({m})")
            elif not self.tam and not r.kutuda and not o.var(SECILEBILIR) and not any(BILINEN.match(b) for b in bicimler(asil)) and not istendi(asil, istek, dugme=False):  # tıklanınca seçilmiyor: satır görünümlü düğme
                return Karar(sor=f"Zararsız olduğu bilinmeyen bir satır: “{goster}”")
            if not self.tam and any(d in s for d in SOHBET) and kez > 1:
                return Karar(sor=f"Bu programda çift tık ileti ya da ek açabilir: “{goster}”")
            if r.kutuda and kez > 1 and (k := self.yollar(r)) and k.yasak:
                return k
            if r.kutuda and kez > 1 and r.taban and (k := self.yol(os.path.join(r.taban, o.ad), True)) and (k.yasak or BAGLI in k.sor):  # dosya penceresindeki satır bir bağ olabilir
                return k
            if not self.tam and r.belirsiz and kez > 1:
                return Karar(sor=f"Pencerenin hangi klasörü gösterdiği okunamadı; açılacak öge başka yere giden bir bağ olabilir: “{goster}”")
            if r.kutuda and kez > 1 and (n := self._kutuda("tamam", r, istek)):  # kutudaki listede çift tık ve Enter, kutuyu onaylar
                return n if isinstance(n, Karar) else Karar(sor=f"“{goster}” ile kutu onaylanacak: {n}")
            return (self.yollar(r, istek=istek, w=o.pencere) if r.kutuda and kez > 1 else None) or GEC
        if o.web and (kez > 1 or sag):
            return GEC if self.tam else Karar(sor=f"Sayfada çift ya da sağ tık yapılacak: “{goster}”")
        if ad == "at" or (self.tam and any(ATMA.match(b) for b in bicimler(asil))):
            if self.tam:
                return GEC if r.yaver_yazdi else istenmedi_ret("kaydedilmemiş değişikliği atmak")
            return Karar(sor="Kaydedilmemiş değişiklikler atılacak")
        if not r.kutuda and not o.web and o.rol in (8, 35, 43, 45, 62, 129) and any(x in s for x in YONETICI):
            bs = bicimler(asil)
            if any(SILME_COP.match(b) for b in bs):
                return _silme_karar(r, False, istek, yaver_secti, tam=self.tam)
            if any(SILME_KALICI.match(b) or SILME_GENEL.match(b) for b in bs):
                return _silme_karar(r, True, istek, yaver_secti, tam=self.tam)
        if self.tam:
            if o.web and re.search(r"[a-z][\u0370-\u052f]|[\u0370-\u052f][a-z]", asil, re.I):
                return kritik_yabanci_yonerge(asil, istek, karisik_alfabe=True)
            if o.web and o.rol != 88 and gecer(ODEME_SAYFA, o.pencere.get("baslik", "")):
                return kritik_odeme(asil, baslik=o.pencere.get("baslik", ""))
            if k := kritik_yabanci_yonerge(asil, istek, yazi=r.kutu if r.kutuda else r.yazilar):
                if "talimat" in k.sor or "yönerge" in k.sor:
                    return k
            if o.rol == 11:
                return GEC
            # Web'de silme/hesap kapatma geri alınamaz: istense bile (c), istenmediyse (b)
            if o.web and any(WEB_SIL.search(b) for b in bicimler(asil)):
                if _eylem_grubu_istekte("silme", istek):
                    return Karar(sor=f"Web'de geri alınamaz silme/kapatma işlemi: “{goster}”", tur="kalici_silme", hedef=sade(asil))
                return istenmedi_ret(f"web düğmesi ({goster})")
            # Sohbet uygulamasında Gönder düğmesi: açık sohbet istekteki kişiyle eşleşmiyorsa (b)
            if _sohbet_penceresi(o.pencere) and o.rol in DUGME and any(re.search(r"\b(gönder\w*|yolla\w*|ilet\w*|send|submit|reply|yanıtla\w*)\b", b) for b in bicimler(asil)):
                if not _sohbet_eslesir(o.pencere, r, istek):
                    return istenmedi_ret(f"sohbet alıcısı eşleşmiyor ({goster})")
                if olumsuz_baglam_var(istek):
                    return Karar(hakem="bas")
            if r.kutuda and o.rol in DUGME and o.rol not in TIKLI and (n := self._kutuda(ad, r, istek)):
                return n if isinstance(n, Karar) else Karar(sor=f"Kutuda “{goster}” denecek: {n}")
            if not r.kutuda and KAYDET.search(ad) and (k := kritik_uzerine_yazma(asil, r, istek, r.yazilar)):
                return k
            if not VAZGEC.match(ad) and not HAYIR.match(ad):
                kapali = (
                    kritik_kalici_silme(asil, yazi=asil)
                    or kritik_guvenlik_ayari(asil)
                    or kritik_veri_sizintisi(asil, " ".join(m for _a, m in r.alanlar), disari=o.web, istek=istek)
                )
            else:
                kapali = None
            # Kesin zararsız (gezinme/okuma) ya da bilinen yerel düğmeler geçer; kalan belirsiz düğme hakeme gider.
            if o.web and not VAZGEC.match(ad) and not HAYIR.match(ad):
                bs = bicimler(asil)
                gezinme = (
                    any(WEB_BILINEN.match(b) for b in bs)
                    or (o.rol == 37 and any(WEB_SEKME.match(b) for b in bs))
                    or (o.rol == 88 and not gecer(TEHLIKE, asil) and not gecer(WEB_BAG, asil) and not gecer(EYLEM, asil))
                )
                if kapali:
                    # Önce hakeme sor: ISTENMEDI ise sessiz ret; ISTENDI/ARA_ADIM ise kapalı liste sorusu korunur.
                    return Karar(sor=kapali.sor, yasak=kapali.yasak, ek=kapali.ek, yol=kapali.yol, tur=kapali.tur, hedef=kapali.hedef, hakem="" if gezinme else "bas")
                if not gezinme:
                    return Karar(hakem="bas")
            elif kapali:
                return kapali
            elif not o.web and o.rol in DUGME and o.rol != 88 and not VAZGEC.match(ad) and not HAYIR.match(ad):
                if not any(BILINEN.match(b) for b in bicimler(asil)) and not istendi(asil, istek):
                    return Karar(hakem="bas")
            return GEC
        if m := gecer(TEHLIKE, asil):
            return Karar(sor=f"Geri alınamayabilir: “{goster}” ({m})")
        if o.web and (m := gecer(WEB_BAG if o.rol == 88 else WEB, asil)) and not (o.rol == 37 and any(WEB_SEKME.match(b) for b in bicimler(asil))):
            return Karar(sor=f"Siteye gönderilecek olabilir: “{goster}” ({m})")
        if o.web and o.rol != 88 and gecer(ODEME_SAYFA, o.pencere.get("baslik", "")):
            return Karar(sor=f"Ödeme sayfasında bir düğme: “{goster}”")
        if (o.web or alt_menu or o.rol in (33, 37, 88, *SATIR)) and not any((WEB_BILINEN if o.web else BILINEN).match(b) for b in bicimler(asil)) and (m := gecer(EYLEM, asil)) and not istendi(asil, istek, o.web, o.rol in DUGME and o.rol != 88):
            return Karar(sor=f"Bir işlem başlatabilir: “{goster}” ({m})")
        if o.web and re.search(r"[a-z][\u0370-\u052f]|[\u0370-\u052f][a-z]", asil, re.I):
            return Karar(sor=f"Adında iki alfabenin harfleri karışık; göründüğü gibi olmayabilir: “{goster}”")
        if o.web and o.rol in (33, 37, *SATIR) and (o.rol in SATIR or not o.var(SECILI)) and not any(WEB_BILINEN.match(b) or WEB_SEKME.match(b) for b in bicimler(asil)) and not anildi(asil, istek):  # türü sayfa seçer: sekme görünümlü düğme olabilir
            return Karar(sor=f"Zararsız olduğu bilinmeyen bir sayfa ögesi: “{goster}” ({TUR.get(o.rol, '?')})")
        if o.rol == 11:  # listeyi açmak bir şey seçmez
            return GEC
        if r.kutuda and o.rol in DUGME and o.rol not in TIKLI and (n := self._kutuda(ad, r)):
            return Karar(sor=f"Kutuda “{goster}” denecek: {n}")
        if ONAYLAR.match(ad) and not r.kutuda and (m := self._tehlikeli(r.yazilar) or (ad not in ("uygula", "apply") and (SORU.search(r.yazilar) and "soru" or gecer(SUREN, r.yazilar)))):
            return Karar(sor=f"“{goster}” denecek; pencerede uyarı yazısı var ({m})")
        if "systemsettings" in s and re.match(r"(uygula|tamam|apply|ok)$", ad) and not self._ayar_istendi(istek):
            return Karar(sor="Sistem ayarı değişecek; istekte ayar geçmiyor")
        if o.rol in (33, 37, 88) or alt_menu or (o.rol in SATIR and o.var(SECILEBILIR)):
            return GEC  # sekme, bağlantı, açılır liste satırı, alt menü: gezinme
        if not r.tam and not VAZGEC.match(ad):
            return Karar(sor=f"Ekran tam okunamadı; “{goster}” düğmesine basılacak")
        if o.web:
            if any(WEB_BILINEN.match(b) for b in bicimler(asil)) or (any(BILINEN.match(b) for b in bicimler(asil)) and istendi(asil, istek, True)):
                return GEC
        elif ad in ("ara", "search") and not any(ARAMA.match(sade(a)) or not a for a, _m in r.alanlar) or any(x in s for x in SOHBET) and ad in ("ara", "search"):
            return Karar(sor=f"“{goster}” birini arayabilir")  # arama alanı yoksa ya da telefon/sohbet programıysa
        elif any(BILINEN.match(b) for b in bicimler(asil)) or istendi(asil, istek):
            return GEC
        return Karar(sor=f"Zararsız olduğu bilinmeyen bir düğme: “{goster}” ({TUR.get(o.rol, '?')})")

    @staticmethod
    def _ayar_istendi(istek: str) -> bool:
        """İstek bir ayarın değişmesini söylüyor mu; yalnız "ayarları aç" yetmez."""
        return any(re.search(r"\b(ayar|tema(?!s)|renk|reng|şema|duvar ka[ğg]ı|yazı tipi|çözünürlü|düzen|setting|theme|colou?r|scheme)", p) and re.search(r"\b(uygula|yap|değiştir|seç|ayarla(?!r)|getir|kullan|geç|olsun|etkinleştir|artır|azalt|kapat|set|change|apply|switch|select|use)(?!\w*m[ae]\b)", p) for c in parcalar(istek) for p in re.split(r",|\b(?:ve|sonra|and|then)\b", c))

    @staticmethod
    def _tehlikeli(yazi: str) -> str:
        return gecer(TEHLIKE, yazi) or gecer(KUTU, yazi) or gecer(ODEME, yazi)

    def _kutuda(self, ad: str, r: Ortam, istek: str = "") -> str | Karar:
        """Kutudaki düğme neden sorulmalı; boşsa serbest. `tam` kipinde yalnız kapalı liste sorulur."""
        if self.tam:
            if VAZGEC.match(ad) or HAYIR.match(ad):
                return ""
            return (
                kritik_kalici_silme(ad, yazi=r.kutu)
                or kritik_uzerine_yazma(ad, r, istek, r.kutu)
                or kritik_guvenlik_ayari(ad, r.kutu)
                or kritik_odeme(ad, baslik=r.kutu)
                or kritik_yabanci_yonerge(ad, istek, yazi=r.kutu)
                or ""
            )
        y = sade(r.kutu)
        gecti = re.search(rf"(?<!\w){re.escape(ad)}\b", " ".join(r.kutu.casefold().split())) or re.search(rf"(?<!\w){re.escape(ad)}\b", y)
        if VAZGEC.match(ad) or HAYIR.match(ad):
            if gecti:
                return "kutunun yazısı bu düğmeden söz ediyor"
            return "kaydedilmemiş ya da süren iş kaybolabilir" if HAYIR.match(ad) and (gecer(KAYIP, r.kutu) or gecer(SUREN, r.kutu) or not r.tam) else ""
        if not r.tam or any(len(x) >= 4000 for x in r.parcalar):  # çekirdek bir yazının ilk 4000 harfini verir
            return "kutu tam okunamadı"
        if m := self._tehlikeli(r.kutu):
            return f"kutuda uyarı var ({m})"
        if SORU.search(y):
            return "kutu bir şey soruyor"
        if m := next((a for a, d in r.degerler if d == "işaretli" and self._tehlikeli(a)), ""):
            return f"işaretli seçenek: “{kes(m, 60)}”"
        return "" if self._zararsiz(r) else "kutunun zararsız olduğu bilinmiyor"

    @staticmethod
    def _zararsiz(r: Ortam) -> bool:
        """Her yazı bilinen bir kutu yazısı ya da kısa alan etiketi ("Ad:") olmalı; en az biri kutunun ne olduğunu söylemeli."""
        bilinen = [any(KUTU_ZARARSIZ.fullmatch(b) for b in bicimler(x)) for x in r.parcalar]
        return any(bilinen) and all(b or any(KUTU_SUS.fullmatch(y) for y in bicimler(x)) or not x.strip() for b, x in zip(bilinen, r.parcalar))

    # --- klavye ---
    @staticmethod
    def ucbirim(pencere: dict[str, Any], alan: Oge | None) -> bool:
        return any(u in pencere["sinif"].casefold() for u in UCBIRIM) or (alan is not None and alan.rol == 60)

    @staticmethod
    def yol(metin: str, kutuda: bool = False, taban: str = "", istek: str = "", ac: bool = False) -> Karar | None:
        """Kaydetme/açma kutusuna ya da adres yerine yazılan dosya yolu: gizli dosyalar yasak, açılışta kendiliğinden çalışan yerler sorulur. `taban`: göreli adın ekleneceği klasör. `istek`: verilirse, kullanıcının adıyla istediği betik sorulmaz; gizli, sistem ve bağ yolları yine sorulur."""
        m = metin.strip()
        if "\n" in m or not (kutuda or re.match(r"file:|~|/|\.{1,2}/|\$", m, re.I) or ("/" in m and " " not in m)):
            return None
        if len(m) > 1000:
            return Karar(yasak="bu kadar uzun bir yol denetlenemez", yol=True)
        if kutuda and '"' in m and (cok := re.findall(r'"([^"]*)"', m)) != [m[1:-1]]:  # KDE penceresi "a" "b" yazısını iki ayrı dosya sayar
            if taban and (m.count('"') % 2 or "\\" in m or re.sub(r'"[^"]*"', "", m).strip()):
                return Karar(yasak="ad alanındaki tırnaklar anlaşılmadı; tek dosyanın adını tırnaksız yaz", yol=True)
            l = [k for x in (*cok, m.replace('"', " ")) if x.strip() and (k := Kapi.yol(x, True, taban, istek, ac))]
            return next((k for k in l if k.yasak), l[0] if l else None)
        a = unquote(re.sub(r"^file:(//[^/]*)?", "", m, flags=re.I)) if re.match(r"file:", m, re.I) else m
        l = [m, a, os.path.normpath(a), os.path.normpath(a.strip("\"' "))]
        g = os.path.expanduser(re.sub(r"^\$\{?HOME\}?(?=/|$)", "~", a.strip("\"' ")))
        if taban and g and not g.startswith("/") and not re.match(r"[a-z][a-z0-9+.\-]*:", g, re.I):
            g = os.path.join(taban, g)
            l += [g, os.path.normpath(g)]
        kok = re.split(r"[#?]", g)[0]  # Dolphin # ve ? sonrasını yoldan saymaz; dosyanın adında da geçebilir: iki okuma da denetlenir
        if kok != g:
            l += [kok, os.path.normpath(kok)] if kok else []
        if g.startswith("/"):  # sembolik bağ: ".." ve bağlar gerçek dosya sisteminde çözülür, varılan yer de aynı kurallardan geçer
            try:
                varilan = {f(x) for x in (g, kok) for f in (os.path.realpath, lambda q: os.path.realpath(os.path.normpath(q)))}  # ".." önce yazı olarak da sadeleştirilebilir (Dolphin), dosya sisteminde de çözülebilir
            except (OSError, ValueError):
                return Karar(yasak="bu yol çözülemedi", yol=True)
            sor = None
            for gercek in varilan - {os.path.normpath(g), os.path.normpath(kok)}:
                if KIMLIK.search(gercek):
                    return Karar(yasak="bu yol, sembolik bağla kimlik bilgisi dosyalarına gidiyor")
                if KALICI.search(gercek) or gecer(BETIK, gercek):
                    sor = Karar(sor=f"{BAGLI} gizli, sistem ya da çalıştırılabilir bir yere gidiyor", ek=f"Yol ya da ad: {kes(m, 1000)}{AYRAC}Gerçekte vardığı yer: {kes(gercek, 1000)}", tur="yabanci_yonerge" if gecer(BETIK, gercek) else "sistem_yetki", hedef=gercek)
            if sor:
                return sor
        if any(KIMLIK.search(x) for x in l):
            return Karar(yasak="kimlik bilgisi dosyalarına erişilmez")
        c = a.strip("\"' ")
        if kutuda and (re.match(r"[a-z][a-z0-9+.\-]*:", c, re.I) and not re.match(r"file:", m, re.I) or re.match(r"file://(?!/|localhost/)", m, re.I) or re.match(r"//\w|\\\\|www\.|[\w\-]+(\.[\w\-]+)+/", c, re.I)):
            return Karar(sor="Uzak ya da özel bir adres; veri bilgisayarın dışına gidebilir", ek=f"Yol ya da ad: {kes(m, 1000)}", tur="veri_sizintisi", hedef=sade(c))
        if kutuda and not g.startswith("/") and "/" in c:
            return Karar(yasak="göreli yolun hangi klasörden başladığı bilinmiyor; tam yolu yaz", yol=True)
        if any(KALICI.search(x) for x in l) or (kutuda and any(gecer(BETIK, x) for x in l)):
            if istek and kok == g and not any(KALICI.search(x) for x in l) and _betik_istendi(os.path.normpath(g), istek, ac):
                return None
            hedef_yol = os.path.normpath(g) if g.startswith("/") else sade(m)
            return Karar(sor="Gizli, sistem ya da çalıştırılabilir bir dosya yolu", ek=f"Yol ya da ad: {kes(m, 1000)}", tur="sistem_yetki" if any(KALICI.search(x) for x in l) else "yabanci_yonerge", hedef=hedef_yol)
        return None

    @staticmethod
    def _istenen_site(ad: str, istek: str) -> bool:
        """Kullanıcı bilinen bir siteyi adıyla söyledi: “YouTube'da aç” → youtube.com. Yalnız sitenin giriş sayfası ya da
        sözleri istekte geçen araması sayılır; benzer ad, başka uzantı, başka sayfa ve ek bilgi taşıyan adres sorulur."""
        m = re.fullmatch(r"(?:www\.)?([a-z0-9.\-]+)(?:/([^?#]*))?(?:\?([^#]*))?", ad)
        siteler = {a for a, yerler in SITELER.items() if m and m[1] in yerler}
        if not siteler:
            return False
        duz = lambda x: unicodedata.normalize("NFD", sade(x).replace("ı", "i")).encode("ascii", "ignore").decode()
        soz = [re.findall(r"[a-z0-9]+", duz(p)) for p in parcalar(istek)]
        # Ek, adın tamamından sonra gelir: “youtubeda”. Adın eksiği (“youtub”) listede yoktur.
        if not any((b := "".join(s[i:j])).startswith(site) and len(b) <= len(site) + 4
                   for site in siteler for s in soz for i in range(len(s)) for j in range(i + 1, min(i + 4, len(s) + 1))):
            return False
        if not m[2] and m[3] is None:
            return True
        yol, alan = SITE_ARAMA.get(m[1], ("", ""))
        if not yol or (m[2] or "").rstrip("/") != yol or not (m[3] or "").startswith(alan + "=") or re.search(r"[&;]", m[3]):
            return False
        aranan = unquote_plus(m[3][len(alan) + 1:])
        return not re.search(r"[./:@\\%]", aranan) and sozleri_istekte(duz(aranan), duz(istek))

    @staticmethod
    def adres(metin: str, istek: str) -> Karar:
        """Tarayıcının adres çubuğunda Enter."""
        m = re.sub(r"[。．｡]", ".", unicodedata.normalize("NFKC", "".join(c for c in metin if c.isprintable()))).strip()  # tarayıcı bu noktaları da nokta sayar
        if re.match(r"\s*(javascript|vbscript|data|file|about|chrome|resource|view-source|blob|ftp|smb|sftp|[\w-]+-extension)\s*:", m, re.I) or re.match(r"\s*[a-z][a-z0-9+.\-]*\s*:(?!\d)", m, re.I) and not re.match(r"https?://", m, re.I) or re.match(r"[~/]", m):
            return Karar(yasak="adres çubuğunda yalnız http(s) adresi ya da arama sözü kullanılır", yol=True)
        ad = sade(re.sub(r"^https?://", "", m, flags=re.I)).rstrip("/")
        if ad and (re.search(rf"(?<![\w.\-@]){re.escape(ad)}(?![\w\-/?#@]|\.\w)", " . ".join(parcalar(istek))) or (not re.search(r"[./:?#=&]", ad) and sozleri_istekte(ad, istek))):
            return GEC
        if Kapi._istenen_site(ad, istek):
            return GEC
        return Karar(sor="Adres çubuğunda istekte geçmeyen bir adres ya da arama açılacak", ek=f"Adres ya da arama: {kes(m, 2000)}")

    def enter(self, w: dict[str, Any], odak: Oge | None, r: Ortam, istek: str, icerik: str | None = None, bosluk: bool = False) -> Karar:
        """`icerik`: Enter anında alanda duracak metin. `bosluk`: basılan tuş boşluk; o yalnız odaktaki ögeye basar."""
        s = w["sinif"].casefold()
        if odak is not None and (odak.rol in DUGME or odak.rol in SATIR) and (k := self.bas(odak, r, istek, kez=2 if odak.rol in SATIR else 1)).yasak:  # yasak, sorudan önce gelir
            return k
        if r.ad_bos and not bosluk and not (odak is not None and odak.web) and not icerik:
            return self.BOS
        if any(x in s for x in SOHBET):
            if self.tam:
                if not _sohbet_eslesir(w, r, istek):
                    return istenmedi_ret("açık sohbet istekteki kişiyle eşleşmiyor")
                if k := kritik_veri_sizintisi(s, icerik or "", disari=True, istek=istek) or kritik_odeme(icerik or ""):
                    return k
                return Karar(hakem="Enter") if olumsuz_baglam_var(istek) else GEC
            return Karar(sor="Enter bu programda ileti gönderebilir")
        if self.tam and _sohbet_penceresi(w):
            if not _sohbet_eslesir(w, r, istek):
                return istenmedi_ret("açık sohbet istekteki kişiyle eşleşmiyor")
            if k := kritik_veri_sizintisi(s, icerik or "", disari=True, istek=istek) or kritik_odeme(icerik or ""):
                return k
            return Karar(hakem="Enter") if olumsuz_baglam_var(istek) else GEC
        if any(x in s for x in YAZILIM):
            if self.tam:
                return kritik_sistem_yetki(s, komut=icerik or "") or GEC
            return Karar(sor="Enter bu programda komut çalıştırabilir")
        if odak is None:
            if self.tam:
                return Karar(yasak="klavye odağının nerede olduğu bilinmiyor; önce ilgili ögeye odaklan", yol=True)
            return Karar(sor="Klavye odağının nerede olduğu bilinmiyor; Enter ya da boşluğa basılacak")
        if odak.rol in DUGME or odak.rol in SATIR:
            k = self.bas(odak, r, istek, kez=2 if odak.rol in SATIR else 1)  # Enter ve boşluk, odaktaki ögeye basmaktır
            if k.sor or k.yasak or bosluk or (odak.rol in DUGME and odak.rol not in (*TIKLI, 88)):
                return k
            return (self._onaylanan(r, istek, w=w) if r.kutuda else self._varsayilan(r, istek)) or GEC  # işaret kutusu ve satır Enter'ı almaz, kutunun varsayılan düğmesine gider
        if odak.rol not in TUR and not odak.alan:
            return GEC if self.tam else Karar(sor=f"Türü tanınmayan bir öge üstünde Enter ya da boşluğa basılacak ({odak.rol})")
        if not odak.alan and ((k := self.bas(odak, r, istek)).sor or k.yasak):
            return k
        icerik = odak.metin or "" if icerik is None else icerik
        if tarayici(w) and not odak.web and not r.icte and ((k := self.adres(icerik, istek)).sor or k.yasak or not r.kutuda):
            return kritik_yabanci_yonerge(icerik, istek, adres=True) if self.tam and k.sor else k
        if odak.web and not (odak.alan and ARAMA.match(sade(odak.adi)) and sozleri_istekte(icerik, istek)):
            if self.tam:
                return kritik_veri_sizintisi(odak.adi, icerik, disari=True, istek=istek) or kritik_odeme(odak.adi, baslik=w.get("baslik", "")) or GEC
            return Karar(sor=f"Enter, “{kes(odak.adi, 60)}” alanındakini siteye gönderebilir")
        if m := next((x for x in ([q.ad or q.ipucu for q in r.varsayilan] or r.dugmeler) if gecer(ODEME, x)), ""):
            return Karar(yasak=f"ödeme ve satın alma yapılmaz: Enter “{kes(m, 80)}” düğmesini çalıştırabilir")
        tazele = {"yeniden yükle", "reload"} if r.taban and any(KAYDET.search(sade(q.ad)) or re.match(r"(aç|open)\b", sade(q.ad)) for q in r.varsayilan) else set()  # dosya penceresinin klasörü tazeleyen düğmesi; Enter'ın çalıştıracağı belli
        if not self.tam and (m := next((x for x in r.dugmeler if sade(x) not in tazele and (gecer(TEHLIKE, x) or gecer(ODEME, x) or sade(x) == "at")), "")):
            return Karar(sor=f"Enter bu düğmeyi çalıştırabilir: “{kes(m, 80)}”")
        if r.kutuda and (k := self._onaylanan(r, istek, icerik, w)):
            return k
        if not self.tam and not r.tam:
            return Karar(sor="Ekran tam okunamadı; Enter ya da boşluğa basılacak")
        if r.kutuda or "kcalc" in s or not yazilir(odak) or any(x in s for x in DUZENLEYICI):
            return GEC
        if "dolphin" in s:  # adres çubuğu ve süzgeç: yalnız yerel yol; "evil.org?q=…" web adresine tamamlanabilir
            return self.yol(icerik, True) or (GEC if re.match(r"\s*(/|~|\.{1,2}/|file:///)", icerik) or re.fullmatch(r"[\w\- ]+(/[^?#]*)?|[\w\- ]*[^\W\d][\w\- ]*\.\d{1,4}", icerik) else (kritik_yabanci_yonerge(icerik, istek, adres=True) if self.tam else Karar(sor="Dolphin'in adres alanında yerel yol olmayan bir yazı", ek=kes(icerik, 400))))
        if ARAMA.match(sade(odak.adi)) and sozleri_istekte(icerik, istek):
            return GEC
        if r.varsayilan:
            return self._varsayilan(r, istek) or GEC
        return GEC if self.tam else Karar(sor=f"“{kes(odak.adi, 60)}” alanında Enter’ın ne yapacağı bilinmiyor")

    def _onaylanan(self, r: Ortam, istek: str, icerik: str = "", w: dict[str, Any] | None = None) -> Karar | None:
        """Enter'ın kutuyu onaylaması."""
        if (k := self.yollar(r, icerik, istek, w)) and k.yasak:  # yasak, sorudan önce gelir
            return k
        v = self._varsayilan(r, istek)
        if v and v.yasak:
            return v
        if n := self._kutuda("tamam", r, istek):
            return n if isinstance(n, Karar) else Karar(sor=f"Enter bu kutuyu onaylayacak: {n}")
        return k or v

    def _varsayilan(self, r: Ortam, istek: str) -> Karar | None:
        """Enter'ın çalıştıracağı düğme, ona basılıyormuş gibi değerlendirilir. Program hangisi olduğunu bildirmiyorsa kutudaki bütün düğmeler."""
        l = [(q, self.bas(q, r, istek)) for q in r.varsayilan or [q for q in r.basilir if not VAZGEC.match(sade(q.ad or q.ipucu))]]
        if k := next((k for _q, k in l if k.yasak), None):
            return k
        if x := next((x for x in l if x[1].sor), None):
            return Karar(sor=f"Enter “{kes(x[0].ad or x[0].ipucu, 80)}” düğmesini çalıştırabilir: {x[1].sor}", ek=x[1].ek)
        return None

    def _betik(self, istek: str, w: dict[str, Any] | None) -> dict[str, Any]:
        """Betik adı sorusunda kullanıcının isteğine bakılsın mı; yalnız tam kipinde. Düzenleyicide açmak çalıştırmak değildir."""
        return {"istek": istek if self.tam else "", "ac": any(x in (w or {}).get("sinif", "").casefold() for x in DUZENLEYICI)}

    def yollar(self, r: Ortam, ek: str = "", istek: str = "", w: dict[str, Any] | None = None) -> Karar | None:
        """Kutudaki alanlarda duran dosya yolları (başka yoldan, örneğin yapıştırılarak girmiş olabilir)."""
        l = [k for m in (*[m for _a, m in r.alanlar], ek) if m and (k := self.yol(m, True, r.taban, **self._betik(istek, w)))]
        if not l and r.belirsiz and (x := next((m for m in (*[m for _a, m in r.alanlar], ek) if m and m.strip() and not re.match(r"[/~]", m.strip())), "")):
            return Karar(sor="Pencerenin hangi klasörü gösterdiği okunamadı; yazılan ad başka yere giden bir bağ olabilir", ek=f"Ad: {kes(x, 300)}")
        return next((k for k in l if k.yasak), l[0] if l else None)

    def yaz(self, w: dict[str, Any], metin: str, alan: Oge | None, r: Ortam, istek: str = "", yerine: bool = False, adlandir: str | None = None) -> Karar:
        """Uçbirim dışındaki yazı. `yerine`: alanın içi silinip yazılır. `adlandir`: Dolphin'de F2'yle açılan ad kutusuna o ana dek yazılan."""
        s = w["sinif"].casefold()
        if k := self.pencere(w, metin):
            return k
        if alan is not None and alan.rol == 40:
            return Karar(yasak="parola alanına yazılmaz; parolayı kullanıcı girer")
        if r.adreste:
            return self.ADRES
        yazi_alani = yazilir(alan)
        once = "" if yerine or not yazi_alani else (alan.metin or "").strip("\ufffc")[-3000:]
        sonuc = once + metin
        if "kcalc" in s:
            return GEC
        if kart_ya_da_iban(sonuc) or (once and kart_ya_da_iban(metin + once)):  # imleç alanın başında da olabilir
            return Karar(yasak="kart numarası ya da IBAN yazılmaz; kullanıcı girer")
        if once.strip() and re.sub(r"[\W_]", "", metin).isdigit() and kart_ya_da_iban(metin + " " + " ".join(re.findall(r"\d+", once))):
            return Karar(yasak="kart numarası ya da IBAN yazılmaz; kullanıcı girer")
        dortlu = [m.strip() for _a, m in dict.fromkeys(r.alanlar) if re.fullmatch(r"\s*\d{4}\s*", m)]
        if re.fullmatch(r"\d{4}", metin.strip()) and len(dortlu) >= 2:
            return Karar(sor="Dörder haneli alanlar kart numarası olabilir", ek=f"Yazılacak: {kes(metin, 20)}")
        if once.strip() and metin.strip() and not re.search(r"[^\W\d_]", sonuc) and 13 <= len(re.sub(r"\D", "", sonuc)) <= 19:
            return Karar(sor="Kart numarası olabilecek uzun bir sayı parça parça yazılıyor", ek=f"Yazılacak: {kes(metin, 60)}{AYRAC}Alanda duran: {kes(once, 60)}")
        if n := self.yasakli(sonuc):
            return Karar(yasak=n)
        if any(x in s for x in YAZILIM) and (YIKICI.search(sonuc) or KIMLIK.search(sonuc)):
            return Karar(yasak="disk, giriş atlatma ya da kimlik dosyası komutu yazılmaz")
        if any(x in s for x in YAZILIM) and alan is not None and re.search(r"terminal|uçbirim|console|konsol|shell|bash|zsh|fish|repl|output|debug", sade(alan.adi)):
            if self.tam and (k := self._ide_ucbirimi(alan, metin.rstrip("\n"), istek)):
                return k
            return Karar(sor="Geliştirme programının uçbirimine yazılacak; çalışan program bunu hemen işleyebilir", ek=f"Yazılacak: {kes(metin, 3000)}")
        if r.kutuda and "\n" in metin[:-1]:  # her satır sonu ayrı bir Enter'dır; yalnız biri değerlendirilebilir
            return Karar(yasak="kutuda tek seferde en çok bir Enter; metni ve Enter'ı ayrı yaz", yol=True)
        if adlandir is not None and yazi_alani and "dolphin" in s and not r.kutuda and "\n" not in metin.rstrip("\n"):  # ad kutusu ağaçta görünüyorsa
            return self.yol(sonuc, True, **self._betik(istek, None)) or GEC
        if not yazi_alani and "dolphin" in s and alan is not None and alan.rol == 32 and not r.kutuda and "\n" not in metin.rstrip("\n") and (adlandir is not None or "\n" not in metin):  # ad kutusu ya da harfle dosya arama; Enter'lı arama açar, o aşağıda
            tum = (adlandir or "") + metin  # ad parça parça da yazılabilir; eski ad silinmeden de
            k = self.yol(tum, True) or (self.yol(alan.ad + tum, True) if adlandir is not None else None)
            if self.tam and adlandir is not None and k and not k.yasak and k.tur == "yabanci_yonerge" and _betik_istendi(tum, istek):
                k = None
            b = self.bas(alan, r, istek, kez=2)  # ad kutusu açılmadıysa (salt okunur klasör) Enter satırı açar
            if b.yasak or (k and k.yasak):
                return b if b.yasak else k
            return k or (Karar(sor=f"Ad kutusu açılmadıysa Enter bu ögeyi açar. {b.sor}", ek=b.ek) if b.sor and "\n" in metin else GEC)
        if not yazi_alani:
            if metin.strip(" \n") or alan is None:
                if self.tam:
                    return Karar(yasak="klavye odağı bir yazı alanında değil; önce yeni belge aç ya da yazı alanına odaklan", yol=True)
                return Karar(sor="Klavye odağı bir yazı alanında değil; harfler kısayol sayılabilir", ek=f"Yazılacak: {kes(metin, 300)}")
            return self.enter(w, alan, r, istek)
        if not alan.web and (k := self.yol(sonuc, r.kutuda, r.taban, **self._betik(istek if r.kutuda else "", w))) and (k.yasak or not (tarayici(w) and metin.endswith("\n"))):  # adres çubuğunun kendi kuralı enter()dedir
            return k
        govde, son = metin.rstrip("\n"), metin.endswith("\n")
        if not self.tam and "\n" in metin[:-1] and (alan.web or not any(x in s for x in DUZENLEYICI)):
            return Karar(sor=f"Birden çok satır yazılacak ({govde.count(chr(10)) + 1} satır); satır sonu bu programda gönderme ya da çalıştırma olabilir", ek=f"Metin: {kes(metin, 3000)}")
        if not son:
            return GEC
        k = self.enter(w, alan, r, istek, once + govde)
        if once and tarayici(w) and not alan.web:  # adres çubuğunda eski yazı seçiliyse yalnız yenisi açılır, değilse ikisi birden: ikisi de uygun olmalı
            k = next((x for x in (k, self.adres(govde, istek)) if x.yasak), None) or next((x for x in (k, self.adres(govde, istek)) if x.sor), GEC)
            k = Karar(k.sor, k.yasak, f"Yazılacak: {kes(govde, 3000)}{AYRAC}Alanda duran: {kes(once, 3000)}" if k.sor else "", k.yol)
        return k

    @staticmethod
    def _ide_ucbirimi(alan: Oge, komut: str, istek: str) -> Karar | None:
        """tam kipinde geliştirme programının uçbirimi. Boş kabuk satırı görünüyorsa Konsole'deki kurallar; görünmüyorsa (VS Code içini bildirmez) yalnız kullanıcının harfi harfine yazdığı komut geçer. Gerisi sorulur."""
        k = uc_komut_karar(komut, istek)
        if k.sor:
            return k
        satir = next((x for x in reversed((alan.metin or "").splitlines()) if x.strip()), "")
        bos = alan.metin is not None and not alan.metin.strip()
        return GEC if k == GEC and (ISTEM.search(satir) if satir else bos and _komut_istendi(komut.strip(), istek)) else None

    BOS = Karar(yasak="ad alanı boş; dosyanın adını doldur() ile yaz", yol=True)
    ADRES = Karar(yasak="dosya penceresinin klasör adresine yazılmaz; ad alanına doldur() ile tam yolu yaz", yol=True)

    def tus(self, w: dict[str, Any], l: list[str], odak: Oge | None, r: Ortam, istek: str = "", pano: bool = False, yaver_secti: bool | None = None) -> Karar:
        """`l`: tuslar()'dan geçmiş adlar. `pano`: panoyu bu görev doldurdu."""
        t, s, ad = frozenset(l), w["sinif"].casefold(), "+".join(l)
        alanda = yazilir(odak)
        if k := self.pencere(w, ad):
            return k
        if k := masaustu(t):
            return k
        if (r.adreste and not t <= {"esc", "tab", "shift"}) or (t == {"ctrl", "l"} and (r.taban or r.belirsiz)):
            return self.ADRES
        if (r.taban or r.belirsiz) and l[-1] == "right" and odak is not None and odak.rol in SATIR:
            return Karar(yasak="dosya penceresinde klasörün içi satırın altında açılmaz: hangi klasörde olunduğu şaşar; bas(…, kez=2) ile gir", yol=True)
        if odak is not None and odak.rol == 40 and not t <= GEZEN:
            return Karar(sor="Parola alanı onaylanacak") if t == {"enter"} else Karar(yasak="parola alanında yalnız gezinme tuşları kullanılır")
        if "enter" in t or ("space" in t and not alanda):
            if t - {"shift"} not in ({"enter"}, {"space"}):
                return GEC if self.tam else Karar(sor=f"Bu tuş bir şey gönderebilir ya da çalıştırabilir: {ad}")
            return self.enter(w, odak, r, istek, bosluk="space" in t)
        if "delete" in t and not (alanda and "shift" not in t):
            if any(x in s for x in YONETICI) and not r.kutuda:
                return _silme_karar(r, "shift" in t, istek, yaver_secti, tam=self.tam)
            if self.tam:
                return kritik_kalici_silme(ad, kalici="shift" in t) or GEC
            return Karar(sor="Silme tuşuna basılacak" + (" (kalıcı silme olabilir)" if "shift" in t else ""))
        if r.kutuda and not t <= GEZEN and not (alanda and "alt" not in t):
            if self.tam:
                return kritik_kalici_silme(ad, yazi=r.kutu) or kritik_uzerine_yazma(ad, r, istek, r.kutu) or kritik_guvenlik_ayari(ad, r.kutu) or kritik_odeme(ad, baslik=r.kutu) or GEC
            return Karar(sor=f"Kutu açıkken {ad} tuşuna basılacak")  # harf ya da alt+harf düğmeye basar
        if t <= {"up", "down", "left", "right", "pageup", "pagedown", "home", "end"} and "systemsettings" in s and (odak is None or odak.rol in (11, 51, 52)) and not self._ayar_istendi(istek):
            return (kritik_guvenlik_ayari(w.get("baslik", ""), r.yazilar) or GEC) if self.tam else Karar(sor="Ok tuşu bir ayarı değiştirebilir; istekte ayar geçmiyor")
        if t == {"ctrl", "v"} and not pano:
            if self.tam:
                if _pano_istekte(istek):
                    return GEC
                if (odak is not None and odak.web) or tarayici(w) or any(x in s for x in SOHBET):
                    return istenmedi_ret("görevden önceki pano içeriği web'e/dışarı yapıştırılamaz")
                if any(d in s for d in DOSYA) and (_eylem_grubu_istekte("tasima", istek) or _eylem_grubu_istekte("kopyala", istek)):
                    return GEC
                return istenmedi_ret("görevden önceki pano içeriğini yapıştırmak")
            return Karar(sor="Panoda bu görevden önce duran içerik yapıştırılacak")
        if not alanda and t in ({"ctrl", "x"}, {"ctrl", "v"}, {"ctrl", "z"}, {"ctrl", "y"}, {"ctrl", "shift", "z"}) and any(d in s for d in DOSYA):
            if self.tam and t == {"ctrl", "x"}:
                if not (_eylem_grubu_istekte("tasima", istek) or _eylem_grubu_istekte("silme", istek)):
                    return istenmedi_ret("kesme işlemi")
                uyumlu, uyusmayan = _secim_uyumlu(r.secili, istek)
                if not uyumlu:
                    return istenmedi_ret(f"seçili öge ({kes(uyusmayan, 60)})")
                if olumsuz_baglam_var(istek):
                    return Karar(hakem="kısayol")
            return GEC if self.tam else Karar(sor=f"Dosyalar taşınabilir ya da son işlem geri alınabilir: {ad}")
        if t in ({"ctrl", "q"}, {"alt", "f4"}) or (t == {"ctrl", "w"} and tarayici(w)):
            if self.tam:
                return GEC
            adlar = "|".join(re.escape(x) for x in {*re.findall(r"\w{4,}", sade(s.rsplit(".", 1)[-1] + " " + re.split(r"\s[—–-]\s", w.get("baslik", ""))[-1]))}) or "pencere"
            ne = f"pencere|program|uygulama|tarayıcı|window|app|application|browser|{adlar}" + ("|sekme|tab" if t == {"ctrl", "w"} else "")  # ctrl+q bütün programı kapatır: "sekmeyi kapat" yetmez
            return GEC if any(re.search(rf"\b({ne})(['’]?\w{{0,8}})? (kapat|çık)(ın|ıp|ır mısın)?\b|\b(close|quit|exit)( the)? ({ne})\b", p) for p in parcalar(istek)) else Karar(sor=f"Pencere ya da sekme kapatılacak: {ad}")
        if any(x in s for x in YAZILIM) and not (t <= GEZEN or t in KISAYOL and not any(re.fullmatch(r"f\d+", x) for x in t) and l[-1] not in ("r", "b", "n", "q")):
            if self.tam:
                return GEC if _eylem_grubu_istekte("calistir", istek) else istenmedi_ret(f"IDE çalıştırma/derleme kısayolu ({ad})")
            return Karar(sor=f"Bu tuş geliştirme programında kod çalıştırabilir: {ad}")
        if (t == {"ctrl", "r"} or any(re.fullmatch(r"f([4-9]|1\d|2\d)", x) for x in t)) and not (tarayici(w) or any(x in s for x in (*DOSYA, *DUZENLEYICI, *IZLEYICI))) and t != {"alt", "f4"} and t != {"shift", "f10"}:
            return GEC if self.tam else Karar(sor=f"Bu tuş bu programda kod çalıştırabilir: {ad}")
        if t <= GEZEN or t in KISAYOL or t == {"delete"} or (alanda and t <= {"space", "shift"}):
            return GEC
        if len(t - {"shift"}) == 1 and len(l[-1]) == 1 and "kcalc" in s:
            return GEC
        return GEC if self.tam else Karar(sor=f"Etkisi bilinmeyen kısayol: {ad}")
