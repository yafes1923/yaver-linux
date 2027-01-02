"""Kurulum sihirbazının sabit bilgileri: dağıtıma göre komut, bileşenlerin etkisi ve arama sağlayıcıları. Ağa çıkmaz, sistemi değiştirmez."""
from __future__ import annotations

from pathlib import Path

# secret-tool, bwrap, KDE izin penceresi ve ClamAV'ın dağıtımlardaki paket adları
PACKAGES = {
    "keys": {"arch": "libsecret", "debian": "libsecret-tools", "fedora": "libsecret"},
    "sandbox": {f: "bubblewrap xdg-dbus-proxy" for f in ("arch", "debian", "fedora")},
    "portal": {"arch": "xdg-desktop-portal-kde", "debian": "xdg-desktop-portal-kde", "fedora": "xdg-desktop-portal-kde"},
    "clamav": {"arch": "clamav", "debian": "clamav", "fedora": "clamav"},
}
_INSTALL = {"arch": "sudo pacman -S --needed ", "debian": "sudo apt install ", "fedora": "sudo dnf install "}
_PORTAL_PATTERNS = ("lib/xdg-desktop-portal-kde", "libexec/xdg-desktop-portal-kde", "lib/*/libexec/xdg-desktop-portal-kde")


def distro(os_release: Path = Path("/etc/os-release")) -> tuple[str, str]:
    """(aile, görünen ad). Aile: arch | debian | fedora; tanınmıyorsa boş."""
    values: dict[str, str] = {}
    try:
        for line in os_release.read_text(encoding="utf-8", errors="replace").splitlines():
            key, sep, value = line.partition("=")
            if sep:
                values[key.strip()] = value.strip().strip("\"'")
    except OSError:
        pass
    ids = [values.get("ID", ""), *values.get("ID_LIKE", "").split()]
    family = next((f for i in ids for f in ("arch", "debian", "fedora") if i == f or (i, f) == ("ubuntu", "debian")), "")
    return family, values.get("PRETTY_NAME") or values.get("NAME") or "Bilinmeyen Linux dağıtımı"


def package_command(component: str, family: str) -> str:
    """Bu dağıtımın kurulum komutu; dağıtım tanınmıyorsa boş (yanlış komut göstermekten iyidir)."""
    name = PACKAGES.get(component, {}).get(family, "")
    return _INSTALL[family] + name if name else ""


def portal_backend(prefix: Path = Path("/usr")) -> Path | None:
    """KDE'nin ekran ve girdi izni hizmeti; yeri dağıtıma göre değişir."""
    return next((p for pattern in _PORTAL_PATTERNS for p in sorted(prefix.glob(pattern)) if p.is_file()), None)


def _info(purpose: str, without: str, ram: str, security: str, quota: str = "Yok") -> dict[str, str]:
    return {"purpose": purpose, "without": without, "ram": ram, "security": security, "quota": quota}


_LIGHT = "Düşük"
_NONE = "Yok"
COMPONENT_INFO = {
    "core_runtime": _info("Yaver'in kendisini çalıştırır.", "Yaver açılmaz.", "Uygulama açıkken sürekli", "Kullanıcı yetkisiyle çalışır."),
    "keys": _info("API anahtarlarını KWallet'ta şifreli saklar.", "Anahtar kaydedilemez; anahtar isteyen sağlayıcılar kullanılamaz.", _NONE, "Güvenliği artırır: anahtar düz dosyaya yazılmaz."),
    "sandbox": _info("Araçları ve betikleri dosyalarınızdan yalıtılmış çalıştırır.", "Yalıtım isteyen işler reddedilir.", _LIGHT, "Güvenliği artırır."),
    "portal": _info("Ekran paylaşımı ile fare ve klavye iznini KDE penceresinde size sorar.", "Ekran okuma ve bilgisayar kontrolü çalışmaz.", _LIGHT, "İzin her zaman sizin onayınıza bağlıdır."),
    "screen": _info("Paylaştığınız ekran görüntüsünü Yaver'e aktarır.", "Ekran okuma ve bilgisayar kontrolü çalışmaz.", _LIGHT, "Yalnız sizin paylaştığınız ekran okunur."),
    "chat": _info("Sorularınızı yanıtlayan yapay zekâ modeline bağlanır.", "Sohbet ve yapay zekâ gerektiren görevler çalışmaz.", _LIGHT, "Yazdıklarınız seçtiğiniz sağlayıcıya gider.", "Aboneliğinizin ya da API hesabınızın sınırı"),
    "voice": _info("Konuşmanızı yazıya çevirir, yanıtları seslendirir.", "Mikrofon ve sesli yanıt çalışmaz; yazışma çalışır.", "Yüksek (yalnız ses kullanılırken)", "Yerel motorda ses bilgisayardan çıkmaz."),
    "piper_model": _info("Türkçe sesli yanıtın ses dosyası.", "Piper ile sesli yanıt verilmez.", "Orta (konuşurken)", "İndirilen dosyanın özeti doğrulanır."),
    "whisper_model": _info("Konuşma tanımanın dil modeli.", "Yerel konuşma tanıma çalışmaz.", "Yüksek (dinlerken)", "İndirilen dosyanın özeti doğrulanır."),
    "web": _info("Web sayfalarının asıl metnini ayıklar.", "Sayfa okuma zayıflar; araştırma yanıtları daha az ayrıntılı olur.", _LIGHT, "Yalnız herkese açık adresler okunur."),
    "guardian": _info("Dosyaları bilinen zararlı yazılım kurallarıyla tarar.", "Muhafız'ın dosya taraması çalışmaz.", "Orta (tarama sırasında)", "Güvenliği artırır; tarama yereldir."),
    "guardian_feeds": _info("Taramada kullanılan güncel tehdit kuralları.", "Tarama eski ya da boş kurallarla kalır.", _LIGHT, "Güvenliği artırır."),
    "desktop_entry": _info("Yaver'i uygulama menüsüne ekler.", "Yaver yalnız komutla açılır.", _NONE, "Etkisi yok."),
    "wakeword_models": _info("“Yaver uyan” deyince dinlemeyi başlatır.", "Mikrofon düğmesine basmanız gerekir.", "Orta (açık olduğu sürece)", "Mikrofon sürekli dinlenir; ses bilgisayardan çıkmaz."),
    "ocr": _info("Resimdeki ve ekrandaki yazıyı okur.", "Yazısı okunamayan pencerelerde ve resimlerde metin bulunamaz.", "Yüksek (okurken)", "Görüntü yerelde işlenir."),
    "documents": _info("PDF belgelerinin metnini okur.", "PDF özetleme ve arama çalışmaz.", _LIGHT, "Belge yerelde okunur."),
    "browser": _info("Web sayfalarını ayrı bir tarayıcıda açıp işlem yapar.", "Yalnız düz metin sayfaları okunur, sayfada işlem yapılmaz.", "Yüksek (kullanılırken)", "Kendi tarayıcı profilinizden ayrıdır."),
    "computer_use": _info("Fare, klavye ve pencereleri sizin yerinize kullanır.", "Yaver masaüstünde işlem yapamaz.", "Orta (kullanılırken)", "Yüksek yetkidir: yalnız Tam Yetki modunda ve KDE izniyle çalışır."),
    "pocket_tts": _info("Daha doğal Türkçe ses üretir.", "Sesli yanıt Piper sesiyle verilir.", "Yüksek (konuşurken)", "Ses yerelde üretilir."),
    "clamav": _info("Dosyaları ikinci bir antivirüsle tarar.", "Muhafız yalnız kendi kurallarıyla tarar.", "Yüksek (tarama sırasında)", "Güvenliği artırır; sistem paketidir."),
    "root_helpers": _info("Yönetici yetkisi isteyen işleri dar kapsamlı yardımcılarla yapar.", "Sistem paketleri ve kök alanındaki denetimler yapılamaz.", _LIGHT, "Yüksek yetkidir: her işte yönetici onayı istenir."),
}

# Fiyatlar 29 Aralık 2026'da web aramasından alındı; sihirbaz bunu tarihiyle gösterir.
PRICE_DATE = "29 Aralık 2026"
SEARCH_GUIDES = (
    {"id": "free", "service": "", "label": "Açık kaynaklar", "quota": "Anahtar gerekmez", "cost": "Ücretsiz",
     "purpose": "Haber akışları, Vikipedi, GitHub ve benzeri açık kaynaklarda arar. Genel web araması değildir; onun için aşağıdan bir anahtar gerekir.", "without": ""},
    {"id": "tavily", "service": "tavily-search", "label": "Tavily", "quota": "Ayda 1.000 ücretsiz kredi, kart istemez", "cost": "Sonrası 1.000 arama 8 dolar",
     "purpose": "Genel web araması; başlamak için en kolayı.", "without": "Sıradaki sağlayıcı ya da ücretsiz arama kullanılır."},
    {"id": "serper", "service": "serper-search", "label": "Google (Serper)", "quota": "Bir kez 2.500 ücretsiz sorgu", "cost": "Sonrası 1.000 arama en çok 1 dolar",
     "purpose": "Google sonuçları; yerel ve güncel konularda güçlü.", "without": "Sıradaki sağlayıcı ya da ücretsiz arama kullanılır."},
    {"id": "exa", "service": "exa-search", "label": "Exa", "quota": "Ayda 10 dolar ücretsiz kredi", "cost": "1.000 arama yaklaşık 7 dolar",
     "purpose": "Teknik belge ve araştırma sayfalarında anlam araması.", "without": "Sıradaki sağlayıcı ya da ücretsiz arama kullanılır."},
    {"id": "brave", "service": "brave-search", "label": "Brave Search", "quota": "Ayda 5 dolar ücretsiz kredi, kart ister", "cost": "1.000 arama 5 dolar",
     "purpose": "Bağımsız dizin; görsel aramayı yalnız bu sağlar.", "without": "Görsel arama yalnız açık kaynaklardan yapılır."},
)
