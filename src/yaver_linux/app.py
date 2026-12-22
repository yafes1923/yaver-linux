from .paths import project_root as _yaver_root
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time
from tempfile import TemporaryDirectory

from .security import require_normal_user, PolicyError


APP_ICON_SIZES = (16, 22, 24, 32, 44, 48, 64, 96, 128, 256, 512)


def build_crisp_icon_from_png(png_path: Path, sizes: tuple[int, ...] = APP_ICON_SIZES):
    """Build a multi-size QIcon from the approved 512x512 master PNG using Lanczos downscaling.

    KDE Plasma Wayland StatusNotifierItem (QSystemTrayIcon) and KWin request exact pixel sizes
    (e.g. 16, 22, 24, 32, 48, 64 and HiDPI 2x equivalents). Using QIcon('*.svg') on an embedded-PNG
    SVG triggers QtSvg's low-quality raster scaling and empty availableSizes(), producing pixelated
    tray icons. Pre-populating Lanczos-downscaled QPixmaps keeps every DPI sharp without altering
    the approved original logo files.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QImage, QPixmap

    icon = QIcon()
    if not png_path.is_file():
        return icon

    try:
        from PIL import Image

        with Image.open(png_path) as opened:
            base = opened.convert("RGBA")
            for sz in sizes:
                resized = base if base.size == (sz, sz) else base.resize((sz, sz), Image.Resampling.LANCZOS)
                raw = resized.tobytes("raw", "RGBA")
                qimg = QImage(raw, sz, sz, sz * 4, QImage.Format_RGBA8888).copy()
                if not qimg.isNull():
                    pm = QPixmap.fromImage(qimg)
                    if not pm.isNull():
                        icon.addPixmap(pm)
        if not icon.isNull():
            return icon
    except Exception:
        pass

    qbase = QImage(str(png_path))
    if not qbase.isNull():
        for sz in sizes:
            scaled = qbase if (qbase.width() == sz and qbase.height() == sz) else qbase.scaled(
                sz, sz, Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            pm = QPixmap.fromImage(scaled)
            if not pm.isNull():
                icon.addPixmap(pm)
    return icon


def load_app_icon(project: Path):
    from PySide6.QtGui import QIcon

    for png_candidate in (
        project / "assets" / "yaver-linux.png",
        Path(__file__).resolve().parent / "assets" / "yaver-linux.png",
    ):
        if png_candidate.is_file():
            icon = build_crisp_icon_from_png(png_candidate)
            if not icon.isNull():
                return icon

    for svg_candidate in (
        project / "assets" / "yaver-linux.svg",
        Path(__file__).resolve().parent / "assets" / "yaver-linux.svg",
    ):
        if svg_candidate.is_file():
            icon = QIcon(str(svg_candidate))
            if not icon.isNull():
                return icon
    return QIcon()


def finish_item_creation(engine, limit_s: float = 0.5) -> int:
    """Finish the items QML still builds in small steps, and return how many were left.

    Long lists create their off-screen rows that way. Destroying the engine halfway through leaves them half-built
    (Qt: "There are still 2 items in the process of being created at engine destruction")."""
    controller = engine.incubationController()
    until = time.monotonic() + limit_s
    while controller is not None and controller.incubatingObjectCount() and time.monotonic() < until:
        controller.incubateFor(20)
    return controller.incubatingObjectCount() if controller is not None else 0


def main() -> int:
    try:
        require_normal_user()
    except PolicyError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    parser = argparse.ArgumentParser(description="Yaver Linux masaüstü asistanı")
    parser.add_argument("--smoke-test", action="store_true", help="Arayüzü 4 saniye açıp kapat; ağ bağlantısı kurmaz")
    parser.add_argument("--screenshot", type=Path, help="Yalnızca Yaver penceresinin ekran görüntüsünü kaydet")
    parser.add_argument("--autostart", action="store_true", help="Masaüstü oturumu açılışındaki başlatma")
    parser.add_argument("--run-due-jobs", action="store_true", help="GUI açmadan zamanı gelen arka plan görevlerini çalıştır ve çık")
    parser.add_argument("--guardian-daemon", action="store_true",
                        help="GUI kapalıyken de çalışan hafif gerçek zamanlı Guardian koruma hizmetini başlat")
    parser.add_argument("--update-guardian-feeds", action="store_true",
                        help="GUI açmadan Guardian tehdit veritabanını doğrulanmış kaynaklardan atomik güncelle ve çık")
    parser.add_argument("--discover-component-updates", action="store_true",
                        help="GUI veya görev çalıştırmadan günlük bileşen kontrolünü yap ve çık")
    parser.add_argument("--run-autonomous-research", action="store_true",
                        help="GUI kapalıyken etkinse otonom araştırma döngüsünü güvenli sınırlarla çalıştır ve çık")
    parser.add_argument("--learning-observation-report", action="store_true",
                        help="24–48 saatlik gerçek kullanım gözlem telemetrisi özetini salt okunur yazdır ve çık")
    parser.add_argument("--profile", type=Path, help="Ayarlar, görevler ve hafıza için ayrı yerel profil dizini")
    parser.add_argument("--open-page", type=str, default="",
                        help="Yaver açıldığında veya öne getirildiğinde doğrulanmış hedef sayfayı aç")
    parser.add_argument("--focus-detail", type=str, default="",
                        help="Yaver açıldığında doğrulanmış bildirim ayrıntısına odaklan")
    args = parser.parse_args()
    os.umask(0o077)
    project = _yaver_root()
    from .paths import ensure_installed_layout, is_source_checkout
    if not is_source_checkout():
        ensure_installed_layout(project)
    default_runtime = (project / ".runtime").resolve()
    is_default_profile = False
    if args.profile:
        prof_res = args.profile.resolve()
        is_default_profile = prof_res in (default_runtime, (default_runtime / "actions").resolve())
    if (args.profile and not is_default_profile) or args.smoke_test:
        from .credentials import isolate_profile
        isolate_profile(args.profile or project / ".runtime" / "smoke-test")
    if args.guardian_daemon or args.update_guardian_feeds or args.discover_component_updates or args.run_autonomous_research or args.run_due_jobs:
        from .wipe import running
        if running(args.profile.resolve() if args.profile else project / ".runtime"):
            return 0  # the owner is deleting everything at this moment
    from .providers.cli_setup import user_programs_on_path
    user_programs_on_path()
    if args.guardian_daemon:
        from .agent.guardian_daemon import run_guardian_daemon
        runtime_dir = args.profile.resolve() if args.profile else project / ".runtime"
        runtime_dir.mkdir(mode=0o700, exist_ok=True)
        return run_guardian_daemon(runtime_dir)
    if args.update_guardian_feeds:
        from .agent.guardian_feeds import GuardianFeedManager
        runtime_dir = args.profile.resolve() if args.profile else project / ".runtime"
        runtime_dir.mkdir(mode=0o700, exist_ok=True)
        res = GuardianFeedManager(runtime_dir).update_feeds(force=True, allow_network=True)
        print(json.dumps({"ok": bool(res.get("ok")), "state": res.get("state") or {}}, ensure_ascii=False))
        return 0 if res.get("ok") or res.get("offline_fallback") else 1
    if args.discover_component_updates:
        from .component_updates import INSTALL, check_daily_components
        runtime_dir = args.profile.resolve() if args.profile else project / ".runtime"
        fixture = runtime_dir / "managed-components"
        root = fixture if args.profile and fixture.is_dir() and not fixture.is_symlink() else INSTALL
        try:
            print(json.dumps(check_daily_components(runtime_dir, root=root), ensure_ascii=False))
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        return 0
    if args.run_autonomous_research:
        from .learning.researcher import run_due_research_headless
        runtime_dir = args.profile.resolve() if args.profile else project / ".runtime"
        runtime_dir.mkdir(mode=0o700, exist_ok=True)
        res = run_due_research_headless(runtime_dir, force_manual=False, allow_network=True)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if args.learning_observation_report:
        from .learning.observation import LearningObservationTracker
        from .learning.store import LearningStore
        runtime_dir = args.profile.resolve() if args.profile else project / ".runtime"
        db_path = runtime_dir / "learning" / "learning.sqlite3"
        if not db_path.is_file():
            print(json.dumps({"active": False, "elapsed_hours": 0.0, "ready_for_24h_verdict": False, "ready_for_48h_verdict": False, "status_tr": "Henüz öğrenme veritabanı oluşmadı."}, ensure_ascii=False))
            return 0
        st = LearningStore(db_path)
        try:
            print(json.dumps(LearningObservationTracker(st).summarize(), ensure_ascii=False))
        finally:
            st.close()
        return 0
    if args.run_due_jobs:
        from .agent.automation import run_due_jobs_cli
        runtime_dir = args.profile.resolve() if args.profile else project / ".runtime"
        runtime_dir.mkdir(mode=0o700, exist_ok=True)
        return run_due_jobs_cli(runtime_dir)
    if args.smoke_test:
        # Smoke tests must not append/prune real event history or reuse its cache.
        with TemporaryDirectory(prefix="jarvis-smoke-") as directory:
            return _run(args, project, Path(directory))
    return _run(args, project, args.profile.resolve() if args.profile else project / ".runtime")


def _again_argv() -> list[str]:
    """How this Yaver was started, now as an open window on the page with the result."""
    out, skip = [sys.executable], False
    for word in sys.orig_argv[1:]:
        if skip or word in ("--open-page", "--focus-detail"):
            skip = not skip
        elif word != "--autostart" and not word.startswith(("--open-page=", "--focus-detail=")):
            out.append(word)
    return [*out, "--open-page", "settings", "--focus-detail", "privacy"]


def _run(args, project: Path, runtime: Path) -> int:
    from .preferences import Preferences
    # Automated UI drivers simulate an already-installed user; they opt out of the first-run wizard explicitly.
    fresh_profile = not (runtime / "preferences.json").exists() and os.environ.get("YAVER_SKIP_SETUP_WIZARD") != "1"
    from .workload_state import apply_profile, has_graphics_driver
    apply_profile(Preferences(runtime).values["performanceProfile"])
    if not has_graphics_driver():
        os.environ.setdefault("QT_QUICK_BACKEND", "software")  # nothing to draw with: Qt's own painter beats an emulated graphics card
    automatic = getattr(args, "autostart", False) and not args.smoke_test
    if automatic and not Preferences(runtime).values["startAtLogin"]:
        return 0
    runtime.mkdir(mode=0o700, exist_ok=True)
    # Keep QML's disk cache in the independent project workspace.
    os.environ.setdefault("QML_DISK_CACHE_PATH", str(runtime / "qml-cache"))
    # Expose the QML UI to screen readers and AT-SPI clients. Consent/Root/destructive buttons
    # ignore accessibility press actions (ActionButton.physicalPressOnly) and Yaver's own agent
    # cannot act on its window, so this does not open a self-approval route. YAVER_ACCESSIBILITY=0
    # turns it off.
    if os.environ.get("YAVER_ACCESSIBILITY", "1") != "0":
        os.environ.setdefault("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "1")
        # Qt's AT-SPI bridge logs one warning per GetText probe of value widgets; keep logs readable.
        rules = os.environ.get("QT_LOGGING_RULES", "")
        if "qt.accessibility" not in rules:
            os.environ["QT_LOGGING_RULES"] = ";".join(filter(None, (rules, "qt.accessibility.atspi.warning=false")))
    from PySide6.QtCore import QCoreApplication, QLockFile, QTimer, QUrl, Qt
    from PySide6.QtGui import QFont
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtQuickControls2 import QQuickStyle
    try:
        from PySide6.QtWidgets import QApplication as _QtAppClass
    except Exception:
        from PySide6.QtGui import QGuiApplication as _QtAppClass
    from shiboken6 import delete
    from .controller import Controller

    # QtWebEngine is NEVER initialized in the main Yaver process; embedded videos run in an
    # ephemeral isolated subprocess (`video_player_worker.py`) that exits when playback closes,
    # releasing 100% of Chromium RAM back to the OS.
    QQuickStyle.setStyle("Basic")
    app = _QtAppClass(sys.argv[:1])
    app.setApplicationName("Yaver Linux")
    app.setDesktopFileName("yaver-linux")
    app.setOrganizationName("Yaver Linux")
    # Localize all built-in Qt dialogs, standard buttons, and text-field context menus to Turkish
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
    QLocale.setDefault(QLocale("tr_TR"))
    _translators = []
    _trans_dir = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    for _cat in ("qtbase_tr", "qtdeclarative_tr", "qt_tr"):
        _tr = QTranslator(app)
        if _tr.load(_cat, _trans_dir):
            app.installTranslator(_tr)
            _translators.append(_tr)
    app._jarvis_translators = _translators
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from .desktop_notifications import (
        decode_activation_message,
        encode_activation_message,
        validate_activation_route,
    )
    from .desktop_startup import profile_id
    raw_open_page = str(getattr(args, "open_page", "") or "")
    raw_focus_detail = str(getattr(args, "focus_detail", "") or "")
    pending_route = validate_activation_route(raw_open_page, raw_focus_detail) if raw_open_page else None
    socket_name = f"yaver-{os.getuid()}-{profile_id(runtime)}"
    profile_lock = QLockFile(str(runtime / 'app.lock'))
    profile_lock.setStaleLockTime(0)
    if not profile_lock.tryLock(0):
        if automatic:
            return 0
        socket = QLocalSocket()
        socket.connectToServer(socket_name)
        if socket.waitForConnected(1500):
            if pending_route is not None:
                socket.write(encode_activation_message(pending_route[0], pending_route[1]))
                socket.waitForBytesWritten(500)
            socket.disconnectFromServer()
            return 0
        print("Yaver'in bu profilde açık olan penceresine ulaşılamadı.", file=sys.stderr)
        return 1
    if app.platformName() == 'wayland' and not args.smoke_test:
        from .actions.screen_restore import register_portal_app
        register_portal_app(app)
    server = QLocalServer(app)
    server.setSocketOptions(QLocalServer.UserAccessOption)
    QLocalServer.removeServer(socket_name)
    if not server.listen(socket_name):
        print("Yaver'in yerel pencere bağlantısı açılamadı.", file=sys.stderr)
        return 1
    app_icon = load_app_icon(project)
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)
    app.setFont(QFont("Noto Sans", 10))
    from .memory_store import data_directory
    isolated = args.smoke_test or getattr(args, "profile", None) is not None
    background = automatic and Preferences(runtime).values["startInBackground"] and pending_route is None
    controller = Controller(runtime, auto_connect=not args.smoke_test,
                            memory_directory=runtime / 'personal' if isolated else data_directory(),
                            background_launch=background,
                            alternate_profile=runtime if getattr(args, "profile", None) is not None else None,
                            startup_greeting_allowed=not args.smoke_test,
                            automatic_startup=automatic)
    from PySide6.QtQml import qmlRegisterType
    from .ui.holographic_face import HolographicFaceItem
    qmlRegisterType(HolographicFaceItem, "YaverUi", 1, 0, "HolographicFace")
    engine = QQmlApplicationEngine()
    engine.addImageProvider('screen-preview',controller.visionImages)
    engine.addImageProvider('attachment-preview',controller.attachmentImages)
    engine.rootContext().setContextProperty("backend", controller)
    engine.rootContext().setContextProperty("learning", controller.learning)
    from .ui.holographic_face import (
        BUNDLED_FACE_ANCHORS,
        FACE_REFERENCE_ANCHORS,
        bundled_face_source_url,
        face_reference_url,
    )
    local_face_ref = face_reference_url(runtime / 'personal' if isolated else data_directory())
    engine.rootContext().setContextProperty("yaverFaceReference", local_face_ref)
    engine.rootContext().setContextProperty("yaverFaceDefaultSource", bundled_face_source_url())
    engine.rootContext().setContextProperty(
        "yaverFaceAnchors",
        list(FACE_REFERENCE_ANCHORS if local_face_ref else BUNDLED_FACE_ANCHORS),
    )
    from .setup_wizard import SetupWizardBridge
    setup_wizard = SetupWizardBridge(
        controller.preferences,
        fresh_profile=fresh_profile and not args.smoke_test,
        isolated_profile=isolated,
        parent=controller,
    )
    engine.rootContext().setContextProperty("setupWizard", setup_wizard)
    # New speech files are found now, without a restart or a visit to the voice settings.
    setup_wizard.installed.connect(
        lambda added: controller._voice.checkModels() if {"voice", "piper_model", "whisper_model"} & set(added) else None)
    setup_wizard.installed.connect(lambda _added: controller.stateChanged.emit())  # a provider's program may have arrived
    engine.setInitialProperties({"backgroundLaunch": background and controller.tray_indicator.native_available})
    app.applicationStateChanged.connect(lambda state: controller.reset_root() if state != Qt.ApplicationState.ApplicationActive else None)
    cleaned_up = False
    status_orb_ref = [None]

    def shutdown():
        nonlocal cleaned_up
        if cleaned_up:
            return
        cleaned_up = True
        if status_orb_ref[0] is not None:
            try:
                status_orb_ref[0].close()
            except Exception:
                pass
            status_orb_ref[0] = None
        # QML bindings must be destroyed while their Python context is alive.
        # deleteLater() after exec() cannot guarantee that ordering.
        finish_item_creation(engine)
        delete(engine)
        controller.close()

    app.aboutToQuit.connect(shutdown)
    previous_handlers = {}
    try:
        engine.load(QUrl.fromLocalFile(str(Path(__file__).parent / "ui/Main.qml")))
        if not engine.rootObjects():
            return 2
        window = engine.rootObjects()[0]
        controller.attachWindow(window)
        if not isolated:
            from .desktop_entry import ensure_user_desktop_in_background
            QTimer.singleShot(3000, app, ensure_user_desktop_in_background)
        from .status_orb import install_status_orb
        status_orb_ref[0] = install_status_orb(engine, controller, window)
        if status_orb_ref[0] is not None:
            engine.rootContext().setContextProperty("statusOrb", status_orb_ref[0])
        def _release_ui_resources():
            try:
                if hasattr(window, "releaseResources"):
                    window.releaseResources()
                engine.collectGarbage()
                engine.trimComponentCache()
            except Exception:
                pass
        controller._release_ui_resources_cb = _release_ui_resources
        def _apply_activation_route(route_page: str, route_detail: str) -> None:
            validated = validate_activation_route(route_page, route_detail)
            if validated is None:
                return
            vp, vd = validated
            controller.tray_indicator.show_window()
            if hasattr(controller, "openNotificationRoute"):
                controller.openNotificationRoute(vp, vd)
            elif hasattr(controller, "notificationNavigateRequested"):
                controller.notificationNavigateRequested.emit(vp, vd)

        def reopen():
            while server.hasPendingConnections():
                peer = server.nextPendingConnection()
                raw = b""
                try:
                    if peer.bytesAvailable() > 0 or peer.waitForReadyRead(120):
                        raw = bytes(peer.read(512))
                except Exception:
                    raw = b""
                finally:
                    peer.deleteLater()
                route = decode_activation_message(raw) if raw else None
                if route is not None:
                    _apply_activation_route(route[0], route[1])
                else:
                    controller.tray_indicator.show_window()
        server.newConnection.connect(reopen)
        if pending_route is not None:
            QTimer.singleShot(150, lambda r=pending_route: _apply_activation_route(r[0], r[1]))
        if not args.smoke_test:
            QTimer.singleShot(800, controller, lambda: (not controller._closed) and controller.backgroundResearch.start())
            controller._schedule_heap_trim(1500)
        if not app_icon.isNull() and hasattr(window, "setIcon"):
            window.setIcon(app_icon)
        if args.screenshot:
            target = args.screenshot.resolve()
            if not target.is_relative_to(project):
                print("Ekran görüntüsü proje klasöründe olmalı.", file=sys.stderr)
                return 2
            target.parent.mkdir(parents=True, exist_ok=True)
            def capture():
                if not window.grabWindow().save(str(target)):
                    print("Ekran görüntüsü kaydedilemedi.", file=sys.stderr)
            QTimer.singleShot(2500, capture)
        if args.smoke_test:
            QTimer.singleShot(4000, app.quit)
        pulse = QTimer()
        pulse.timeout.connect(lambda: None)
        pulse.start(250)
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous_handlers[sig] = signal.signal(sig, lambda *_: app.quit())
        code = app.exec()
    finally:
        shutdown()
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
    if controller.wipe_order is not None and not args.smoke_test:
        from .wipe import hand_over
        server.close()
        profile_lock.unlock()
        hand_over(runtime, runtime / 'personal' if isolated else data_directory(), files_too=controller.wipe_order['files_too'], start_again=_again_argv())
    return code
