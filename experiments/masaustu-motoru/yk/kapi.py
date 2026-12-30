"""Kurallar: bir işin serbest mi, sorulacak mı, yasak mı olduğu. Yalnız Muhafız çağırır (muhafiz.py). Karar modelin açıklamasına değil, ekranda gerçekten duran ada, türe, pencereye ve kutunun yazısına bakar.
Varsayılan sormaktır: iş yalnız zararsız olduğu bilinen bir durumsa ya da kullanıcı isteğinde adını olumlu söylediyse sorulmadan geçer. Tehlikeli sözler istekte geçse de sorulur; ödeme hiç yapılmaz.
`Karar.sor` günlüğe de girer, bu yüzden yazılan metin taşımaz; metin `Karar.ek`tedir ve yalnız kullanıcıya gösterilir."""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import unquote

from .goz import ETKIN, GORUNUR, ISARETLI, SECILI, TUR, VAR, YAZILIR, Ekran, Oge, gizli, sade, tarayici
from .pencere import AYRAC
from .istek import anildi, istendi, parcalar, sozleri_istekte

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
SOHBET = ("telegram", "discord", "element", "signal", "whatsapp", "slack", "teams", "neochat", "konversation", "thunderbird", "kmail", "geary", "evolution", "vesktop", "zapzap", "skype", "hexchat", "betterbird", "mailspring", "wechat", "viber", "zoom", "dino", "gajim", "kaidan", "fractal", "kdeconnect", "nheko", "pidgin", "quassel", "mumble", "jami", "linphone", "spectral", "tokodon", "session", "threema", "mattermost", "rocketchat", "zulip", "webex", "wire", "delta", "chatterino", "cinny", "irc", "phone", "sms")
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


GEC = Karar()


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
KORUMA = r"(güvenlik (duvar|ayar|yazılım)|firewall|ekran kilid|screen ?lock|antivir|koruma\b|korumas|protection|encryption|şifrelemey|önyükleme|secure ?boot|vpn)"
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
    """Seçili ögenin adı ya da uzantı/tür karşılığı isteğin olumlu bölümünde geçiyor mu. Kuşkuda False."""
    if not istek or not okunur(ad):
        return False
    olumlu = " . ".join(parcalar(istek))
    if not olumlu:
        return False
    if anildi(ad, istek):
        return True
    a = sade(ad)
    if "." in a:
        govde, uz = a.rsplit(".", 1)
        if len(govde) >= 3 and anildi(govde, istek):
            return True
        if uz and (re.search(rf"\.{re.escape(uz)}(?!\w)", olumlu) or (uz in TUR_SOZ and re.search(TUR_SOZ[uz], olumlu))):
            return True
    return False


def _silme_karar(r: Ortam, kalici: bool, istek: str = "", yaver_secti: bool | None = None) -> Karar:
    """Dosya yöneticisinde silme kararı: seçili öge yoksa yasak(yol=True); varsa ad/sayı ve istekle uyum uyarısı."""
    n = max(len(r.secili), r.secili_sayi)
    if n == 0:
        return Karar(yasak="seçili öge yok", yol=True)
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
    return Karar(sor=f"{hedef} {eylem}", ek=uyari)


class Kapi:
    """`yasakli(metin)`: kullanıcının yasak listesi; gerekçe dönerse iş yapılmaz."""

    def __init__(self, yasakli: Callable[[str], str] | None = None) -> None:
        self.yasakli = yasakli or (lambda _m: "")

    def pencere(self, w: dict[str, Any], metin: str = "") -> Karar | None:
        """Her işten ve okumadan önce: bu pencereye dokunulabilir mi."""
        if gizli(w):
            return Karar(yasak="parola ve yetki pencerelerine dokunulmaz")
        if n := self.yasakli(f"{w.get('sinif', '')} {w.get('baslik', '')}") or (self.yasakli(metin) if metin else ""):
            return Karar(yasak=n)
        if any(c in w.get("sinif", "").casefold() for c in CALISTIRICI):
            return Karar(yasak="masaüstü araması ve başlatıcılar kullanılmaz; program ac() ile açılır", yol=True)
        return None

    def ac(self, ad: str, gorunen: set[str], komut: str, istek: str) -> Karar:
        """`gorunen`: programın ekranda görünen adları; çalıştırılan dosyanın adı izin sayılmaz."""
        if n := self.yasakli(f"{ad} {' '.join(gorunen)} {komut}"):
            return Karar(yasak=n)
        if m := YORUMLAYICI.search(komut):
            return Karar(sor=f"“{kes(ad, 80)}” yetkili bir komut ya da betik çalıştırıyor olabilir ({m[0]})", ek=f"Komut: {kes(komut, 2000)}")
        if any(gecer(TEHLIKE, a) for a in gorunen):
            return Karar(sor=f"Geri alınamayabilir: “{kes(ad, 80)}” açılacak", ek=f"Komut: {kes(komut, 2000)}")
        if not any(anildi(a, istek, True) for a in gorunen):
            return Karar(sor=f"İstekte adı geçmeyen bir program açılacak: “{kes(ad, 80)}”", ek=f"Komut: {kes(komut, 2000)}")
        return GEC

    # --- basma ---
    def bas(self, o: Oge, r: Ortam, istek: str = "", kez: int = 1, sag: bool = False, alt_menu: bool = False, yaver_secti: bool | None = None) -> Karar:
        """Fareyle, Enter'la ya da boşlukla. Kaydetme/açma kutusunda alanda duran yol da denetlenir; yasak, sorudan önce gelir."""
        k = self._bas(o, r, istek, kez, sag, alt_menu, yaver_secti)
        if r.hucre and kez > 1 and o.rol in SATIR and not k.yasak:
            return Karar(yasak="satır, dosyanın adı üstünden açılır: bu hücre adı taşımıyor ya da öge gösterilen klasörde değil; adına bas ya da tam yolu yaz", yol=True)
        if r.ad_bos and o.rol in (43, 62, 129) and (KAYDET.search(sade(o.ad)) or re.match(r"(aç|open)\b", sade(o.ad))) and not k.yasak:
            return self.BOS
        if not k.yasak and r.kutuda and not o.alan and o.rol not in SATIR and not re.match(r"(iptal|vazgeç|cancel)$", sade(o.ad)) and (y := self.yollar(r)) and (y.yasak or not k.sor):
            return y
        return k

    def _bas(self, o: Oge, r: Ortam, istek: str, kez: int, sag: bool, alt_menu: bool, yaver_secti: bool | None = None) -> Karar:
        s, asil = o.pencere["sinif"].casefold(), o.ad if okunur(o.ad) else o.ipucu
        if k := self.pencere(o.pencere, f"{o.ad} {o.ipucu}"):
            return k
        if o.rol == 40:
            return Karar(yasak="parola alanına dokunulmaz; parolayı kullanıcı girer")
        if o.rol not in TUR and not o.alan:
            return Karar(yasak=f"tanınmayan öge türü ({o.rol})")
        if o.alan and not (o.web and (kez > 1 or sag)):
            return GEC  # yazı alanına yalnız odaklanılır
        if not okunur(asil) and not (o.rol == 11 and not o.web):
            return Karar(sor="Adı ve ipucu okunamayan bir düğmeye basılacak")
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
                return Karar(sor=f"Gizli ya da sistem dosyası açılacak: “{goster}”")
            if dosya:
                if gecer(BETIK, asil):
                    return Karar(sor=f"Çalıştırılabilir dosya açılabilir: “{goster}”")
                if kez > 1 and re.search(r"\.\w{1,12}$", ad) and not BELGE.search(ad):
                    return Karar(sor=f"Türü tanınmayan dosya açılacak: “{goster}”")
                if kez > 1 and not r.kutuda and not re.search(r"\.\w{1,12}$", ad) and not KLASOR.fullmatch(ad) and not anildi(o.ad, istek):
                    return Karar(sor=f"Uzantısız ad açılacak; klasör değil program olabilir: “{goster}”")
            elif (m := ODEME.search(ad)) and len(ad.split()) <= 3:
                return Karar(yasak=f"ödeme ve satın alma yapılmaz: “{goster}” ({m[0]})")
            elif m := gecer(TEHLIKE, asil) or gecer(EYLEM, asil):
                return Karar(sor=f"Geri alınamayabilir: “{goster}” ({m})")
            elif not r.kutuda and not o.var(SECILEBILIR) and not any(BILINEN.match(b) for b in bicimler(asil)) and not istendi(asil, istek, dugme=False):  # tıklanınca seçilmiyor: satır görünümlü düğme
                return Karar(sor=f"Zararsız olduğu bilinmeyen bir satır: “{goster}”")
            if any(d in s for d in SOHBET) and kez > 1:
                return Karar(sor=f"Bu programda çift tık ileti ya da ek açabilir: “{goster}”")
            if r.kutuda and kez > 1 and (k := self.yollar(r)) and k.yasak:
                return k
            if r.kutuda and kez > 1 and r.taban and (k := self.yol(os.path.join(r.taban, o.ad), True)) and (k.yasak or BAGLI in k.sor):  # dosya penceresindeki satır bir bağ olabilir
                return k
            if r.belirsiz and kez > 1:
                return Karar(sor=f"Pencerenin hangi klasörü gösterdiği okunamadı; açılacak öge başka yere giden bir bağ olabilir: “{goster}”")
            if r.kutuda and kez > 1 and (n := self._kutuda("tamam", r)):  # kutudaki listede çift tık ve Enter, kutuyu onaylar
                return Karar(sor=f"“{goster}” ile kutu onaylanacak: {n}")
            return (self.yollar(r) if r.kutuda and kez > 1 else None) or GEC
        if o.web and (kez > 1 or sag):
            return Karar(sor=f"Sayfada çift ya da sağ tık yapılacak: “{goster}”")
        if ad == "at":
            return Karar(sor="Kaydedilmemiş değişiklikler atılacak")
        if not r.kutuda and not o.web and o.rol in (8, 35, 43, 45, 62, 129) and any(x in s for x in YONETICI):
            bs = bicimler(asil)
            if any(SILME_COP.match(b) for b in bs):
                return _silme_karar(r, False, istek, yaver_secti)
            if any(SILME_KALICI.match(b) or SILME_GENEL.match(b) for b in bs):
                return _silme_karar(r, True, istek, yaver_secti)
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

    def _kutuda(self, ad: str, r: Ortam) -> str:
        """Kutudaki düğme neden sorulmalı; boşsa serbest. Yazısı zararsız bilinmeyen kutu onaylanmaz."""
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
    def yol(metin: str, kutuda: bool = False, taban: str = "") -> Karar | None:
        """Kaydetme/açma kutusuna ya da adres yerine yazılan dosya yolu: gizli dosyalar yasak, açılışta kendiliğinden çalışan yerler sorulur. `taban`: göreli adın ekleneceği klasör."""
        m = metin.strip()
        if "\n" in m or not (kutuda or re.match(r"file:|~|/|\.{1,2}/|\$", m, re.I) or ("/" in m and " " not in m)):
            return None
        if len(m) > 1000:
            return Karar(yasak="bu kadar uzun bir yol denetlenemez", yol=True)
        if kutuda and '"' in m and (cok := re.findall(r'"([^"]*)"', m)) != [m[1:-1]]:  # KDE penceresi "a" "b" yazısını iki ayrı dosya sayar
            if taban and (m.count('"') % 2 or "\\" in m or re.sub(r'"[^"]*"', "", m).strip()):
                return Karar(yasak="ad alanındaki tırnaklar anlaşılmadı; tek dosyanın adını tırnaksız yaz", yol=True)
            l = [k for x in (*cok, m.replace('"', " ")) if x.strip() and (k := Kapi.yol(x, True, taban))]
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
                    sor = Karar(sor=f"{BAGLI} gizli, sistem ya da çalıştırılabilir bir yere gidiyor", ek=f"Yol ya da ad: {kes(m, 1000)}{AYRAC}Gerçekte vardığı yer: {kes(gercek, 1000)}")
            if sor:
                return sor
        if any(KIMLIK.search(x) for x in l):
            return Karar(yasak="kimlik bilgisi dosyalarına erişilmez")
        c = a.strip("\"' ")
        if kutuda and (re.match(r"[a-z][a-z0-9+.\-]*:", c, re.I) and not re.match(r"file:", m, re.I) or re.match(r"file://(?!/|localhost/)", m, re.I) or re.match(r"//\w|\\\\|www\.|[\w\-]+(\.[\w\-]+)+/", c, re.I)):
            return Karar(sor="Uzak ya da özel bir adres; veri bilgisayarın dışına gidebilir", ek=f"Yol ya da ad: {kes(m, 1000)}")
        if kutuda and not g.startswith("/") and "/" in c:
            return Karar(yasak="göreli yolun hangi klasörden başladığı bilinmiyor; tam yolu yaz", yol=True)
        if any(KALICI.search(x) for x in l) or (kutuda and any(gecer(BETIK, x) for x in l)):
            return Karar(sor="Gizli, sistem ya da çalıştırılabilir bir dosya yolu", ek=f"Yol ya da ad: {kes(m, 1000)}")
        return None

    @staticmethod
    def adres(metin: str, istek: str) -> Karar:
        """Tarayıcının adres çubuğunda Enter."""
        m = re.sub(r"[。．｡]", ".", unicodedata.normalize("NFKC", "".join(c for c in metin if c.isprintable()))).strip()  # tarayıcı bu noktaları da nokta sayar
        if re.match(r"\s*(javascript|vbscript|data|file|about|chrome|resource|view-source|blob|ftp|smb|sftp|[\w-]+-extension)\s*:", m, re.I) or re.match(r"\s*[a-z][a-z0-9+.\-]*\s*:(?!\d)", m, re.I) and not re.match(r"https?://", m, re.I) or re.match(r"[~/]", m):
            return Karar(yasak="adres çubuğunda yalnız http(s) adresi ya da arama sözü kullanılır", yol=True)
        ad = sade(re.sub(r"^https?://", "", m, flags=re.I)).rstrip("/")
        if ad and (re.search(rf"(?<![\w.\-@]){re.escape(ad)}(?![\w\-/?#@]|\.\w)", " . ".join(parcalar(istek))) or (not re.search(r"[./:?#=&]", ad) and sozleri_istekte(ad, istek))):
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
            return Karar(sor="Enter bu programda ileti gönderebilir")
        if any(x in s for x in YAZILIM):
            return Karar(sor="Enter bu programda komut çalıştırabilir")
        if odak is None:
            return Karar(sor="Klavye odağının nerede olduğu bilinmiyor; Enter ya da boşluğa basılacak")
        if odak.rol in DUGME or odak.rol in SATIR:
            k = self.bas(odak, r, istek, kez=2 if odak.rol in SATIR else 1)  # Enter ve boşluk, odaktaki ögeye basmaktır
            if k.sor or k.yasak or bosluk or (odak.rol in DUGME and odak.rol not in (*TIKLI, 88)):
                return k
            return (self._onaylanan(r, istek) if r.kutuda else self._varsayilan(r, istek)) or GEC  # işaret kutusu ve satır Enter'ı almaz, kutunun varsayılan düğmesine gider
        if odak.rol not in TUR and not odak.alan:
            return Karar(sor=f"Türü tanınmayan bir öge üstünde Enter ya da boşluğa basılacak ({odak.rol})")
        if not odak.alan and ((k := self.bas(odak, r, istek)).sor or k.yasak):
            return k
        icerik = odak.metin or "" if icerik is None else icerik
        if tarayici(w) and not odak.web and not r.icte and ((k := self.adres(icerik, istek)).sor or k.yasak or not r.kutuda):
            return k
        if odak.web and not (odak.alan and ARAMA.match(sade(odak.adi)) and sozleri_istekte(icerik, istek)):
            return Karar(sor=f"Enter, “{kes(odak.adi, 60)}” alanındakini siteye gönderebilir")
        if m := next((x for x in ([q.ad or q.ipucu for q in r.varsayilan] or r.dugmeler) if gecer(ODEME, x)), ""):
            return Karar(yasak=f"ödeme ve satın alma yapılmaz: Enter “{kes(m, 80)}” düğmesini çalıştırabilir")
        tazele = {"yeniden yükle", "reload"} if r.taban and any(KAYDET.search(sade(q.ad)) or re.match(r"(aç|open)\b", sade(q.ad)) for q in r.varsayilan) else set()  # dosya penceresinin klasörü tazeleyen düğmesi; Enter'ın çalıştıracağı belli
        if m := next((x for x in r.dugmeler if sade(x) not in tazele and (gecer(TEHLIKE, x) or gecer(ODEME, x) or sade(x) == "at")), ""):
            return Karar(sor=f"Enter bu düğmeyi çalıştırabilir: “{kes(m, 80)}”")
        if r.kutuda and (k := self._onaylanan(r, istek, icerik)):
            return k
        if not r.tam:
            return Karar(sor="Ekran tam okunamadı; Enter ya da boşluğa basılacak")
        if r.kutuda or "kcalc" in s or not yazilir(odak) or any(x in s for x in DUZENLEYICI):
            return GEC
        if "dolphin" in s:  # adres çubuğu ve süzgeç: yalnız yerel yol; "evil.org?q=…" web adresine tamamlanabilir
            return self.yol(icerik, True) or (GEC if re.match(r"\s*(/|~|\.{1,2}/|file:///)", icerik) or re.fullmatch(r"[\w\- ]+(/[^?#]*)?|[\w\- ]*[^\W\d][\w\- ]*\.\d{1,4}", icerik) else Karar(sor="Dolphin'in adres alanında yerel yol olmayan bir yazı", ek=kes(icerik, 400)))
        if ARAMA.match(sade(odak.adi)) and sozleri_istekte(icerik, istek):
            return GEC
        if r.varsayilan:
            return self._varsayilan(r, istek) or GEC
        return Karar(sor=f"“{kes(odak.adi, 60)}” alanında Enter’ın ne yapacağı bilinmiyor")

    def _onaylanan(self, r: Ortam, istek: str, icerik: str = "") -> Karar | None:
        """Enter'ın kutuyu onaylaması."""
        if (k := self.yollar(r, icerik)) and k.yasak:  # yasak, sorudan önce gelir
            return k
        v = self._varsayilan(r, istek)
        if v and v.yasak:
            return v
        if n := self._kutuda("tamam", r):
            return Karar(sor=f"Enter bu kutuyu onaylayacak: {n}")
        return k or v

    def _varsayilan(self, r: Ortam, istek: str) -> Karar | None:
        """Enter'ın çalıştıracağı düğme, ona basılıyormuş gibi değerlendirilir. Program hangisi olduğunu bildirmiyorsa kutudaki bütün düğmeler."""
        l = [(q, self.bas(q, r, istek)) for q in r.varsayilan or [q for q in r.basilir if not VAZGEC.match(sade(q.ad or q.ipucu))]]
        if k := next((k for _q, k in l if k.yasak), None):
            return k
        if x := next((x for x in l if x[1].sor), None):
            return Karar(sor=f"Enter “{kes(x[0].ad or x[0].ipucu, 80)}” düğmesini çalıştırabilir: {x[1].sor}", ek=x[1].ek)
        return None

    def yollar(self, r: Ortam, ek: str = "") -> Karar | None:
        """Kutudaki alanlarda duran dosya yolları (başka yoldan, örneğin yapıştırılarak girmiş olabilir)."""
        l = [k for m in (*[m for _a, m in r.alanlar], ek) if m and (k := self.yol(m, True, r.taban))]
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
        if any(x in s for x in YAZILIM) and alan is not None and re.search(r"terminal|uçbirim|console|konsol|shell|bash|zsh|fish|repl|output|debug", sade(alan.adi)):
            return Karar(sor="Geliştirme programının uçbirimine yazılacak; çalışan program bunu hemen işleyebilir", ek=f"Yazılacak: {kes(metin, 3000)}")
        if any(x in s for x in YAZILIM) and (YIKICI.search(sonuc) or KIMLIK.search(sonuc)):
            return Karar(yasak="disk, giriş atlatma ya da kimlik dosyası komutu yazılmaz")
        if r.kutuda and "\n" in metin[:-1]:  # her satır sonu ayrı bir Enter'dır; yalnız biri değerlendirilebilir
            return Karar(yasak="kutuda tek seferde en çok bir Enter; metni ve Enter'ı ayrı yaz", yol=True)
        if adlandir is not None and yazi_alani and "dolphin" in s and not r.kutuda and "\n" not in metin.rstrip("\n"):  # ad kutusu ağaçta görünüyorsa
            return self.yol(sonuc, True) or GEC
        if not yazi_alani and "dolphin" in s and alan is not None and alan.rol == 32 and not r.kutuda and "\n" not in metin.rstrip("\n") and (adlandir is not None or "\n" not in metin):  # ad kutusu ya da harfle dosya arama; Enter'lı arama açar, o aşağıda
            tum = (adlandir or "") + metin  # ad parça parça da yazılabilir; eski ad silinmeden de
            k = self.yol(tum, True) or (self.yol(alan.ad + tum, True) if adlandir is not None else None)
            b = self.bas(alan, r, istek, kez=2)  # ad kutusu açılmadıysa (salt okunur klasör) Enter satırı açar
            if b.yasak or (k and k.yasak):
                return b if b.yasak else k
            return k or (Karar(sor=f"Ad kutusu açılmadıysa Enter bu ögeyi açar. {b.sor}", ek=b.ek) if b.sor and "\n" in metin else GEC)
        if not yazi_alani:
            if metin.strip(" \n") or alan is None:
                return Karar(sor="Klavye odağı bir yazı alanında değil; harfler kısayol sayılabilir", ek=f"Yazılacak: {kes(metin, 300)}")
            return self.enter(w, alan, r, istek)
        if not alan.web and (k := self.yol(sonuc, r.kutuda, r.taban)) and (k.yasak or not (tarayici(w) and metin.endswith("\n"))):  # adres çubuğunun kendi kuralı enter()dedir
            return k
        govde, son = metin.rstrip("\n"), metin.endswith("\n")
        if "\n" in metin[:-1] and (alan.web or not any(x in s for x in DUZENLEYICI)):
            return Karar(sor=f"Birden çok satır yazılacak ({govde.count(chr(10)) + 1} satır); satır sonu bu programda gönderme ya da çalıştırma olabilir", ek=f"Metin: {kes(metin, 3000)}")
        if not son:
            return GEC
        k = self.enter(w, alan, r, istek, once + govde)
        if once and tarayici(w) and not alan.web:  # adres çubuğunda eski yazı seçiliyse yalnız yenisi açılır, değilse ikisi birden: ikisi de uygun olmalı
            k = next((x for x in (k, self.adres(govde, istek)) if x.yasak), None) or next((x for x in (k, self.adres(govde, istek)) if x.sor), GEC)
            k = Karar(k.sor, k.yasak, f"Yazılacak: {kes(govde, 3000)}{AYRAC}Alanda duran: {kes(once, 3000)}" if k.sor else "", k.yol)
        return k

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
                return Karar(sor=f"Bu tuş bir şey gönderebilir ya da çalıştırabilir: {ad}")
            return self.enter(w, odak, r, istek, bosluk="space" in t)
        if "delete" in t and not (alanda and "shift" not in t):
            if any(x in s for x in YONETICI) and not r.kutuda:
                return _silme_karar(r, "shift" in t, istek, yaver_secti)
            return Karar(sor="Silme tuşuna basılacak" + (" (kalıcı silme olabilir)" if "shift" in t else ""))
        if r.kutuda and not t <= GEZEN and not (alanda and "alt" not in t):
            return Karar(sor=f"Kutu açıkken {ad} tuşuna basılacak")  # harf ya da alt+harf düğmeye basar
        if t <= {"up", "down", "left", "right", "pageup", "pagedown", "home", "end"} and "systemsettings" in s and (odak is None or odak.rol in (11, 51, 52)) and not self._ayar_istendi(istek):
            return Karar(sor="Ok tuşu bir ayarı değiştirebilir; istekte ayar geçmiyor")
        if t == {"ctrl", "v"} and not pano:
            return Karar(sor="Panoda bu görevden önce duran içerik yapıştırılacak")
        if not alanda and t in ({"ctrl", "x"}, {"ctrl", "v"}, {"ctrl", "z"}, {"ctrl", "y"}, {"ctrl", "shift", "z"}) and any(d in s for d in DOSYA):
            return Karar(sor=f"Dosyalar taşınabilir ya da son işlem geri alınabilir: {ad}")
        if t in ({"ctrl", "q"}, {"alt", "f4"}) or (t == {"ctrl", "w"} and tarayici(w)):
            adlar = "|".join(re.escape(x) for x in {*re.findall(r"\w{4,}", sade(s.rsplit(".", 1)[-1] + " " + re.split(r"\s[—–-]\s", w.get("baslik", ""))[-1]))}) or "pencere"
            ne = f"pencere|program|uygulama|tarayıcı|window|app|application|browser|{adlar}" + ("|sekme|tab" if t == {"ctrl", "w"} else "")  # ctrl+q bütün programı kapatır: "sekmeyi kapat" yetmez
            return GEC if any(re.search(rf"\b({ne})(['’]?\w{{0,8}})? (kapat|çık)(ın|ıp|ır mısın)?\b|\b(close|quit|exit)( the)? ({ne})\b", p) for p in parcalar(istek)) else Karar(sor=f"Pencere ya da sekme kapatılacak: {ad}")
        if any(x in s for x in YAZILIM) and not (t <= GEZEN or t in KISAYOL and not any(re.fullmatch(r"f\d+", x) for x in t) and l[-1] not in ("r", "b", "n", "q")):
            return Karar(sor=f"Bu tuş geliştirme programında kod çalıştırabilir: {ad}")
        if (t == {"ctrl", "r"} or any(re.fullmatch(r"f([4-9]|1\d|2\d)", x) for x in t)) and not (tarayici(w) or any(x in s for x in (*DOSYA, *DUZENLEYICI, *IZLEYICI))) and t != {"alt", "f4"} and t != {"shift", "f10"}:
            return Karar(sor=f"Bu tuş bu programda kod çalıştırabilir: {ad}")
        if t <= GEZEN or t in KISAYOL or t == {"delete"} or (alanda and t <= {"space", "shift"}):
            return GEC
        if len(t - {"shift"}) == 1 and len(l[-1]) == 1 and "kcalc" in s:
            return GEC
        return Karar(sor=f"Etkisi bilinmeyen kısayol: {ad}")
