"""Isolated, ephemeral QtWebEngine video player subprocess for Yaver Linux.

Architecture & memory lifecycle:
- Launched ONLY when the user explicitly clicks Play on a chat VideoEmbedCard.
- Runs QtWebEngineQuick + Chromium in its own process group (`start_new_session=True`)
  with `PR_SET_PDEATHSIG(SIGTERM)` so terminating/closing the video releases 100% of
  Chromium's ~250 MiB RAM and child processes back to the OS immediately.
- Main Yaver GUI process NEVER initializes QtWebEngineQuick and never keeps idle
  QtWebEngineProcess instances in memory.

Security & privacy invariants:
- Off-the-record QWebEngineProfile: zero disk cache, zero persistent cookies, zero
  access to the user's browser sessions or profiles.
- Strict HTTPS embed URL allowlist (YouTube/youtube-nocookie embed, Vimeo player, TED embed).
- Zero QWebChannel, zero local file/storage/clipboard/window-open access.
- Official iframe wrapper with `referrerpolicy="strict-origin-when-cross-origin"` to avoid
  YouTube Error 153 while blocking external navigation out of the embed player.
"""
from __future__ import annotations

import ctypes
import html
import json
import os
import signal
import sys
import threading
from urllib.parse import urlparse


def is_allowed_embed_url(raw_url: str) -> bool:
    """Strict allowlist check for embedded video playback URLs."""
    url = str(raw_url or "").strip()
    if not url or not url.startswith("https://"):
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    if parsed.scheme != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.casefold()
    path = parsed.path or "/"
    if host in ("www.youtube-nocookie.com", "youtube-nocookie.com", "www.youtube.com", "youtube.com"):
        return path.startswith("/embed/") and len(path) > len("/embed/")
    if host == "player.vimeo.com":
        return path.startswith("/video/") and len(path) > len("/video/")
    if host == "embed.ted.com":
        return path.startswith("/talks/") and len(path) > len("/talks/")
    return False


def build_embed_wrapper_html(embed_url: str) -> str:
    """Build a minimal sandboxed HTML wrapper around an allowlisted HTTPS embed URL."""
    if not is_allowed_embed_url(embed_url):
        raise ValueError("embed_url_not_allowlisted")
    safe_src = html.escape(embed_url, quote=True)
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='referrer' content='strict-origin-when-cross-origin'>"
        "<style>"
        "html,body{margin:0;padding:0;width:100%;height:100%;background:#0B0B0B;overflow:hidden;}"
        "iframe{border:0;width:100%;height:100%;display:block;}"
        "</style></head><body>"
        f"<iframe src=\"{safe_src}\" referrerpolicy=\"strict-origin-when-cross-origin\" "
        "allow=\"encrypted-media; picture-in-picture; fullscreen\" allowfullscreen></iframe>"
        "</body></html>"
    )


def _set_pdeathsig() -> None:
    """Ensure this worker dies automatically if the parent Yaver process exits unexpectedly."""
    if sys.platform != "linux":
        return
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        PR_SET_PDEATHSIG = 1
        libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM)
    except Exception:
        pass


def _emit(event: str, **payload) -> None:
    msg = {"event": event, **payload}
    try:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


_PLAYER_QML = """
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtWebEngine

ApplicationWindow {
    id: playerWin
    width: 854
    height: 516
    minimumWidth: 480
    minimumHeight: 306
    visible: true
    color: "#0B0B0B"
    title: playerBridge.windowTitle

    onClosing: function(close) {
        playerBridge.notifyClosed()
    }

    Shortcut {
        sequence: "F11"
        onActivated: playerWin.toggleFullscreen()
    }

    Shortcut {
        sequence: "Escape"
        enabled: playerWin.visibility === Window.FullScreen
        onActivated: playerWin.showNormal()
    }

    function toggleFullscreen() {
        if (playerWin.visibility === Window.FullScreen) playerWin.showNormal()
        else playerWin.showFullScreen()
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 36
            visible: playerWin.visibility !== Window.FullScreen
            color: "#121214"
            border.width: 0

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 12
                anchors.rightMargin: 10
                spacing: 8

                Text {
                    Layout.fillWidth: true
                    text: playerBridge.videoTitle
                    textFormat: Text.PlainText
                    color: "#F0F0F2"
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                    elide: Text.ElideRight
                }

                Rectangle {
                    radius: 4
                    color: "#1E1F24"
                    border.color: "#2E3038"
                    implicitWidth: privLbl.implicitWidth + 10
                    implicitHeight: 20
                    Text {
                        id: privLbl
                        anchors.centerIn: parent
                        text: "Gizli Oturum"
                        textFormat: Text.PlainText
                        color: "#A0A4B0"
                        font.pixelSize: 10
                    }
                }

                Button {
                    text: "Tam Ekran"
                    implicitHeight: 24
                    font.pixelSize: 11
                    onClicked: playerWin.toggleFullscreen()
                }

                Button {
                    visible: playerBridge.hasSourceUrl
                    text: "Tarayıcıda Aç"
                    implicitHeight: 24
                    font.pixelSize: 11
                    onClicked: playerBridge.openInBrowser()
                }

                Button {
                    text: "Kapat"
                    implicitHeight: 24
                    font.pixelSize: 11
                    onClicked: playerWin.close()
                }
            }

            Rectangle {
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                height: 1
                color: "#24252B"
            }
        }

        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            WebEngineView {
                id: webView
                anchors.fill: parent
                backgroundColor: "#0B0B0B"
                profile: WebEngineProfile {
                    offTheRecord: true
                    httpCacheType: WebEngineProfile.MemoryHttpCache
                    persistentCookiesPolicy: WebEngineProfile.NoPersistentCookies
                }
                settings.localContentCanAccessFileUrls: false
                settings.localContentCanAccessRemoteUrls: false
                settings.localStorageEnabled: false
                settings.playbackRequiresUserGesture: true
                settings.allowRunningInsecureContent: false
                settings.javascriptCanOpenWindows: false
                settings.javascriptCanAccessClipboard: false
                settings.pluginsEnabled: false

                property bool htmlAcceptedOnce: false

                onNavigationRequested: function(request) {
                    var reqUrl = String(request.url || "")
                    if (!htmlAcceptedOnce && reqUrl.indexOf("data:text/html") === 0) {
                        htmlAcceptedOnce = true
                        return
                    }
                    if (!playerBridge.isAllowedUrl(reqUrl)) {
                        request.action = 255
                        playerBridge.notifyNavBlocked("Harici sayfa gömülü oynatıcıda engellendi. Videoyu tarayıcıda açabilirsiniz.")
                    }
                }

                onNewWindowRequested: function(request) {
                    playerBridge.notifyNavBlocked("Yeni pencere isteği engellendi. Tarayıcıda Aç düğmesini kullanabilirsiniz.")
                }

                onLoadingChanged: function(loadRequest) {
                    if (loadRequest.status === 2) {
                        playerBridge.notifyLoaded()
                    } else if (loadRequest.status === 3) {
                        playerBridge.notifyError("Video gömülü oynatıcıda yüklenemedi (gömme kısıtlaması veya hata 150/153 olabilir). Tarayıcıda açabilirsiniz.")
                    }
                }

                Component.onCompleted: {
                    webView.loadHtml(playerBridge.wrapperHtml, "https://yaver-linux.local/")
                }

                Component.onDestruction: {
                    try {
                        webView.stop()
                        webView.url = "about:blank"
                    } catch (e) {}
                }
            }
        }
    }
}
"""


def main(argv: list[str] | None = None) -> int:
    _set_pdeathsig()

    args = list(sys.argv[1:] if argv is None else argv)
    embed_url = ""
    source_url = ""
    title = "Video"
    video_id = ""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--embed-url" and i + 1 < len(args):
            embed_url = args[i + 1]
            i += 2
        elif tok == "--source-url" and i + 1 < len(args):
            source_url = args[i + 1]
            i += 2
        elif tok == "--title" and i + 1 < len(args):
            title = args[i + 1]
            i += 2
        elif tok == "--video-id" and i + 1 < len(args):
            video_id = args[i + 1]
            i += 2
        else:
            i += 1

    if not is_allowed_embed_url(embed_url):
        _emit(
            "error",
            video_id=video_id,
            message="Bu video adresi gömülü oynatma izin listesinde değil. Tarayıcıda açabilirsiniz.",
        )
        return 2

    try:
        wrapper_html = build_embed_wrapper_html(embed_url)
    except Exception as exc:
        _emit("error", video_id=video_id, message=f"Gömülü oynatıcı başlatılamadı: {exc}")
        return 2

    # Keep Chromium quiet and ephemeral inside this isolated worker only.
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "0")

    try:
        from PySide6.QtCore import QCoreApplication, QObject, QTimer, QUrl, Property, Signal, Slot, Qt
        from PySide6.QtQml import QQmlApplicationEngine
        from PySide6.QtQuickControls2 import QQuickStyle
        from PySide6.QtWidgets import QApplication
        from PySide6.QtWebEngineQuick import QtWebEngineQuick
    except Exception as exc:
        _emit(
            "error",
            video_id=video_id,
            message=f"Gömülü oynatıcı bu ortamda başlatılamadı ({type(exc).__name__}). Tarayıcıda açabilirsiniz.",
        )
        return 3

    QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    try:
        QtWebEngineQuick.initialize()
    except Exception as exc:
        _emit(
            "error",
            video_id=video_id,
            message=f"WebEngine başlatılamadı ({type(exc).__name__}). Tarayıcıda açabilirsiniz.",
        )
        return 3

    QQuickStyle.setStyle("Basic")
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Yaver Video Oynatıcı")
    app.setDesktopFileName("yaver-linux")

    clean_title = " ".join(str(title or "Video").split())[:120] or "Video"
    clean_source_url = str(source_url or "").strip()
    if not clean_source_url.startswith(("https://", "http://")):
        clean_source_url = ""

    class _PlayerBridge(QObject):
        quitRequested = Signal()

        def __init__(self) -> None:
            super().__init__()
            self._closed_emitted = False

        @Property(str, constant=True)
        def videoTitle(self) -> str:
            return clean_title

        @Property(bool, constant=True)
        def hasSourceUrl(self) -> bool:
            return bool(clean_source_url)

        @Slot()
        def openInBrowser(self) -> None:
            if clean_source_url:
                try:
                    from PySide6.QtGui import QDesktopServices
                    QDesktopServices.openUrl(QUrl(clean_source_url))
                except Exception:
                    pass

        @Property(str, constant=True)
        def windowTitle(self) -> str:
            return f"Yaver Video Oynatıcı — {clean_title}"

        @Property(str, constant=True)
        def wrapperHtml(self) -> str:
            return wrapper_html

        @Slot(str, result=bool)
        def isAllowedUrl(self, raw_url: str) -> bool:
            u = str(raw_url or "").strip()
            if u in ("about:blank", "https://yaver-linux.local/", "https://yaver-linux.local"):
                return True
            return is_allowed_embed_url(u)

        @Slot()
        def notifyLoaded(self) -> None:
            _emit("loaded", video_id=video_id)

        @Slot(str)
        def notifyError(self, message: str) -> None:
            _emit("error", video_id=video_id, message=str(message or "")[:240])

        @Slot(str)
        def notifyNavBlocked(self, message: str) -> None:
            _emit("nav_blocked", video_id=video_id, message=str(message or "")[:240])

        @Slot()
        def notifyClosed(self) -> None:
            if not self._closed_emitted:
                self._closed_emitted = True
                _emit("closed", video_id=video_id)

    bridge = _PlayerBridge()
    bridge.quitRequested.connect(app.quit)

    def _sigterm_handler(_signum, _frame):
        bridge.quitRequested.emit()

    signal.signal(signal.SIGTERM, _sigterm_handler)
    signal.signal(signal.SIGINT, _sigterm_handler)

    # Watch stdin for graceful stop/quit commands or parent EOF.
    def _stdin_loop() -> None:
        try:
            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                try:
                    cmd = json.loads(line)
                except Exception:
                    continue
                if isinstance(cmd, dict) and cmd.get("cmd") in ("stop", "quit"):
                    bridge.quitRequested.emit()
                    return
        except Exception:
            pass
        bridge.quitRequested.emit()

    t_in = threading.Thread(target=_stdin_loop, name="yaver-video-stdin", daemon=True)
    t_in.start()

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("playerBridge", bridge)
    engine.loadData(_PLAYER_QML.encode("utf-8"), QUrl("qrc:/YaverVideoPlayer.qml"))
    if not engine.rootObjects():
        _emit(
            "error",
            video_id=video_id,
            message="Gömülü video oynatıcı penceresi açılamadı. Tarayıcıda açabilirsiniz.",
        )
        return 4

    _emit("started", video_id=video_id, pid=os.getpid())

    # Periodic heartbeat for Python signal delivery inside Qt event loop
    sig_timer = QTimer()
    sig_timer.setInterval(200)
    sig_timer.timeout.connect(lambda: None)
    sig_timer.start()

    rc = app.exec()
    bridge.notifyClosed()
    return int(rc)


if __name__ == "__main__":
    raise SystemExit(main())
