"""Yaver Linux — Hakkında bölümü, üçüncü taraf lisansları ve arındırılmış hata raporu köprüsü.

Gizlilik sınırı:
- Kullanıcı görmeden ve açıkça onaylamadan hiçbir rapor, günlük, ekran görüntüsü veya
  kişisel veri dışarı gönderilmez.
- İsteğe bağlı hata raporu kullanıcı adı, ev dizini (/home/<kullanıcı>), makine adı,
  IP adresi, e-posta, API anahtarı, konuşma geçmişi ve hafıza kayıtlarından arındırılır.
"""
from __future__ import annotations
from .paths import project_root as _yaver_root

import os
from pathlib import Path
import platform
import re
import sys
from urllib.parse import quote

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication

from . import __version__ as APP_VERSION
from .app_updates import GITHUB_RELEASES_PAGE_URL, GITHUB_REPO

APP_NAME = "Yaver Linux"
APP_DESCRIPTION_TR = "Türkçe, yerel kontrol odaklı açık kaynak KDE Plasma masaüstü asistanı."
DEVELOPER_NAME = "Enes Yücel"
ORIGIN_TR = "Türkiye'de geliştirilen açık kaynak yazılım"
LICENSE_SPDX = "GPL-3.0-or-later"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_REPO}"
GITHUB_ISSUES_URL = f"https://github.com/{GITHUB_REPO}/issues"
GITHUB_DISCUSSIONS_URL = f"https://github.com/{GITHUB_REPO}/discussions"
# 2026-12-14 gh repo view doğrulaması: Issues etkin (true), Discussions şu an kapalı (false).
GITHUB_ISSUES_ENABLED = True
GITHUB_DISCUSSIONS_ENABLED = False

PRIVACY_SUMMARY_TR = (
    "Yaver Linux gizlilik ilkeleri:\n"
    "• Kişisel hafıza notları, konuşma geçmişi, öğrenme kayıtları ve ayarlar yalnızca bu cihazda saklanır.\n"
    "• API anahtarları ve hassas kimlik bilgileri düz metin dosyalara değil, işletim sisteminin güvenli "
    "anahtarlığına (KWallet / Secret Service) kaydedilir.\n"
    "• Kullanıcı açıkça inceleyip onaylamadan hiçbir hata raporu, günlük, ekran görüntüsü veya kişisel veri "
    "GitHub'a veya başka bir sunucuya gönderilmez.\n"
    "• Yerel ses tanıma (Whisper) ve yerel seslendirme (Piper/Pocket) tamamen çevrimdışı çalışır; "
    "isteğe bağlı Google Chirp 3 HD bulut sesi yalnızca kullanıcı yapılandırdığında etkinleşir.\n"
    "• Uygulama açık kaynaklıdır ve GNU Genel Kamu Lisansı v3 veya sonrası (GPL-3.0-or-later) altında dağıtılır."
)

_SENSITIVE_SCRUB_PATTERNS = (
    (re.compile(r"/home/[A-Za-z0-9._-]+"), "/home/<kullanıcı>"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "<e-posta-gizlendi>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<ip-gizlendi>"),
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,}|ghp_[A-Za-z0-9]{20,})\b"), "<anahtar-gizlendi>"),
)


def scrub_personal_data(text: str) -> str:
    """Rapor metninden kullanıcı yolu, e-posta, IP ve olası API anahtarlarını temizler."""
    out = str(text or "")
    for pat, repl in _SENSITIVE_SCRUB_PATTERNS:
        out = pat.sub(repl, out)
    from .sensitive_text import mask_personal, mask_secrets
    return mask_personal(mask_secrets(out))


def _read_os_pretty_name() -> str:
    os_release = Path("/etc/os-release")
    try:
        if os_release.is_file():
            for line in os_release.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("PRETTY_NAME="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return platform.system()


def build_sanitized_system_report(
    *,
    app_version: str = APP_VERSION,
    user_description: str = "",
    include_system_info: bool = True,
    active_provider: str = "",
    active_tts_engine: str = "",
) -> str:
    """Kullanıcı incelemesi için kişisel verilerden tamamen arındırılmış hata raporu taslağı üretir."""
    lines: list[str] = ["### Hata Açıklaması"]
    desc = scrub_personal_data(user_description.strip())
    lines.append(desc if desc else "_Lütfen karşılaştığınız sorunu ve adımları kısaca yazın._")

    if include_system_info:
        try:
            import PySide6
            pyside_ver = str(getattr(PySide6, "__version__", "bilinmiyor"))
        except Exception:
            pyside_ver = "bilinmiyor"
        session_type = os.environ.get("XDG_SESSION_TYPE", "bilinmiyor")
        desktop_env = os.environ.get("XDG_CURRENT_DESKTOP", "bilinmiyor")
        lines.extend([
            "",
            "### Arındırılmış Sistem Özeti (Kişisel Veri İçermez)",
            f"- **Yaver Linux Sürümü:** `v{app_version}`",
            f"- **İşletim Sistemi:** `{_read_os_pretty_name()}`",
            f"- **Çekirdek / Mimari:** `{platform.release()}` (`{platform.machine()}`)",
            f"- **Masaüstü / Oturum:** `{desktop_env}` / `{session_type}`",
            f"- **Python / PySide6:** `{platform.python_version()}` / `{pyside_ver}`",
        ])
        if active_provider:
            lines.append(f"- **Aktif Sağlayıcı Türü:** `{active_provider}`")
        if active_tts_engine:
            lines.append(f"- **Aktif Ses Motoru:** `{active_tts_engine}`")
        lines.append("- **Not:** Kullanıcı adı, ev dizini, hesap e-postası, hafıza, günlük ve ekran görüntüsü eklenmedi.")

    return scrub_personal_data("\n".join(lines).strip())


def load_third_party_notices(app_root: Path) -> str:
    notices_path = app_root / "THIRD_PARTY_NOTICES.md"
    if notices_path.is_file():
        try:
            return notices_path.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return "Üçüncü taraf lisans bildirimleri THIRD_PARTY_NOTICES.md dosyasında yer alır (GPL-3.0-or-later)."


class AboutBridge(QObject):
    """Ayarlar → Hakkında bölümü için salt-okunur bilgi ve onaylı geri bildirim köprüsü."""

    changed = Signal()

    def __init__(
        self,
        *,
        app_root: Path | None = None,
        provider_getter=None,
        tts_engine_getter=None,
        version_getter=None,
        open_url_fn=None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.app_root = Path(app_root).resolve() if app_root is not None else _yaver_root()
        self._provider_getter = provider_getter or (lambda: "")
        self._tts_engine_getter = tts_engine_getter or (lambda: "")
        self._version_getter = version_getter or (lambda: APP_VERSION)
        self._open_url_fn = open_url_fn or (lambda url: QDesktopServices.openUrl(QUrl(url)))
        self._report_preview = build_sanitized_system_report(app_version=self.appVersion)
        self._status_message = ""

    @Property(str, constant=True)
    def appName(self) -> str:
        return APP_NAME

    @Property(str, constant=True)
    def appDescription(self) -> str:
        return APP_DESCRIPTION_TR

    @Property(str, notify=changed)
    def appVersion(self) -> str:
        return str(self._version_getter() or APP_VERSION)

    @Property(str, constant=True)
    def developer(self) -> str:
        return DEVELOPER_NAME

    @Property(str, constant=True)
    def originText(self) -> str:
        return ORIGIN_TR

    @Property(str, constant=True)
    def licenseSpdx(self) -> str:
        return LICENSE_SPDX

    @Property(str, constant=True)
    def githubUrl(self) -> str:
        return GITHUB_REPO_URL

    @Property(str, constant=True)
    def releasesUrl(self) -> str:
        return GITHUB_RELEASES_PAGE_URL

    @Property(str, constant=True)
    def issuesUrl(self) -> str:
        return GITHUB_ISSUES_URL

    @Property(bool, constant=True)
    def issuesEnabled(self) -> bool:
        return GITHUB_ISSUES_ENABLED

    @Property(bool, constant=True)
    def discussionsEnabled(self) -> bool:
        return GITHUB_DISCUSSIONS_ENABLED

    @Property(str, constant=True)
    def feedbackChannelNote(self) -> str:
        if GITHUB_DISCUSSIONS_ENABLED:
            return "GitHub Discussions ve Issues erişilebilir."
        return (
            "GitHub Issues etkin; Discussions şu anda depoda kapalı olduğu için görüş ve öneriler "
            "GitHub Issues (öneri etiketi) üzerinden açılır."
        )

    @Property(str, constant=True)
    def privacySummary(self) -> str:
        return PRIVACY_SUMMARY_TR

    @Property(str, constant=True)
    def thirdPartyNotices(self) -> str:
        return load_third_party_notices(self.app_root)

    @Property(str, notify=changed)
    def bugReportPreview(self) -> str:
        return self._report_preview

    @Property(str, notify=changed)
    def statusMessage(self) -> str:
        return self._status_message

    @Slot(str, bool, result=str)
    def prepareBugReport(self, user_description: str, include_system_info: bool) -> str:
        """Yalnızca yerel önizleme üretir; hiçbir veriyi otomatik göndermez."""
        self._report_preview = build_sanitized_system_report(
            app_version=self.appVersion,
            user_description=user_description,
            include_system_info=bool(include_system_info),
            active_provider=str(self._provider_getter() or ""),
            active_tts_engine=str(self._tts_engine_getter() or ""),
        )
        self._status_message = "Arındırılmış hata raporu önizlemesi hazırlandı. Onaylamadan hiçbir veri gönderilmez."
        self.changed.emit()
        return self._report_preview

    @Slot(str)
    def copyBugReport(self, text: str) -> None:
        clean = scrub_personal_data(text or self._report_preview)
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(clean)
            self._status_message = "Arındırılmış rapor panoya kopyalandı."
            self.changed.emit()

    @Slot(str, str)
    def openApprovedBugReport(self, title: str, approved_body: str) -> None:
        """Kullanıcının inceleyip açıkça onayladığı arındırılmış raporu GitHub Issues formunda açar."""
        clean_title = scrub_personal_data(title.strip()) or f"Hata bildirimi (v{self.appVersion})"
        clean_body = scrub_personal_data(approved_body.strip() or self._report_preview)[:1800]
        url = (
            f"{GITHUB_ISSUES_URL}/new"
            f"?labels=bug&title={quote(clean_title)}&body={quote(clean_body)}"
        )
        self._open_url_fn(url)
        self._status_message = "GitHub hata bildirimi sayfası tarayıcıda açıldı (göndermek için GitHub'da onaylayın)."
        self.changed.emit()

    @Slot()
    def openFeedback(self) -> None:
        url = (
            GITHUB_DISCUSSIONS_URL
            if GITHUB_DISCUSSIONS_ENABLED
            else f"{GITHUB_ISSUES_URL}/new?labels=enhancement&title={quote('Görüş ve öneri')}"
        )
        self._open_url_fn(url)
        self._status_message = "Görüş ve öneri sayfası tarayıcıda açıldı."
        self.changed.emit()

    @Slot()
    def openGitHubSource(self) -> None:
        self._open_url_fn(GITHUB_REPO_URL)

    @Slot()
    def openReleaseNotesPage(self) -> None:
        self._open_url_fn(GITHUB_RELEASES_PAGE_URL)
