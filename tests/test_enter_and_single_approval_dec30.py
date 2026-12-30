"""Offscreen QML regression tests for Enter handling and single-step package approval (30 Dec 2026)."""
from __future__ import annotations

import os
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import QCoreApplication, QObject, QPointF, QUrl, Property, Signal, Slot, Qt
from PySide6.QtGui import QGuiApplication, QInputMethodEvent
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem, QQuickView, QQuickWindow
from PySide6.QtTest import QTest

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "src" / "yaver_linux" / "ui"


def _ensure_app() -> QGuiApplication:
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    return app


def _pump(ms: int = 40) -> None:
    QTest.qWait(ms)


def _walk_items(root):
    if root is None:
        return
    yield root
    if isinstance(root, QQuickItem):
        for child in root.childItems():
            yield from _walk_items(child)


def _find_object(root, object_name: str):
    if root is None:
        return None
    obj = root.findChild(QObject, object_name)
    if obj is not None:
        return obj
    for item in _walk_items(root):
        if item.objectName() == object_name:
            return item
    return None


class _FakeListModel(QObject):
    countChanged = Signal()

    @Property(int, notify=countChanged)
    def count(self) -> int:
        return 0


class _FakeAttachments(QObject):
    changed = Signal()

    @Property(bool, notify=changed)
    def processing(self) -> bool:
        return False

    @Property(int, notify=changed)
    def pendingCount(self) -> int:
        return 0

    @Property("QVariantList", notify=changed)
    def pending(self) -> list:
        return []


class _FakeVoice(QObject):
    changed = Signal()

    @Property(bool, notify=changed)
    def active(self) -> bool:
        return False

    @Property(bool, notify=changed)
    def continuous(self) -> bool:
        return False

    @Property(str, notify=changed)
    def transcript(self) -> str:
        return ""

    @Property(str, notify=changed)
    def state(self) -> str:
        return "idle"


class _FakeNetwork(QObject):
    changed = Signal()

    @Property(bool, notify=changed)
    def busy(self) -> bool:
        return False

    @Property(str, notify=changed)
    def status(self) -> str:
        return ""


class _FakeMemory(QObject):
    changed = Signal()

    @Property(bool, notify=changed)
    def ready(self) -> bool:
        return True

    @Property(bool, notify=changed)
    def busy(self) -> bool:
        return False

    @Property("QVariantList", notify=changed)
    def conversations(self) -> list:
        return []

    @Property(str, notify=changed)
    def status(self) -> str:
        return ""

    @Slot(str)
    def searchHistory(self, _q: str) -> None:
        pass

    @Slot(int)
    def historyPage(self, _d: int) -> None:
        pass


class _FakePackages(QObject):
    changed = Signal()
    progressChanged = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._active = True
        self._busy = False
        self._can_approve = True
        self._backup_failed = False
        self._state = "Onay bekliyor"
        self._output = ""
        self._percent = 0
        self._backup_status = ""
        self._digest = "digest-initial-001"
        self._review: dict = {}
        self._meta: dict = {}
        self.approved_calls: list[tuple[bool, str, str]] = []
        self.rejected_count = 0

    def set_state(
        self,
        *,
        review: dict,
        digest: str,
        meta: dict | None = None,
        backup_failed: bool = False,
        can_approve: bool = True,
        active: bool = True,
        backup_status: str = "",
    ) -> None:
        self._review = dict(review)
        self._digest = digest
        self._meta = dict(meta or {})
        self._backup_failed = backup_failed
        self._can_approve = can_approve
        self._active = active
        self._backup_status = backup_status
        self.changed.emit()

    def set_digest_only(self, digest: str) -> None:
        self._digest = digest
        self.changed.emit()

    @Property(bool, notify=changed)
    def active(self) -> bool:
        return self._active

    @Property(bool, notify=changed)
    def busy(self) -> bool:
        return self._busy

    @Property(bool, notify=changed)
    def canApprove(self) -> bool:
        return self._can_approve

    @Property(bool, notify=changed)
    def backupFailed(self) -> bool:
        return self._backup_failed

    @Property(str, notify=progressChanged)
    def state(self) -> str:
        return self._state

    @Property(str, notify=progressChanged)
    def output(self) -> str:
        return self._output

    @Property(int, notify=progressChanged)
    def percent(self) -> int:
        return self._percent

    @Property(str, notify=changed)
    def backupStatus(self) -> str:
        return self._backup_status

    @Property(str, notify=changed)
    def reviewDigest(self) -> str:
        return self._digest

    @Property("QVariantMap", notify=changed)
    def review(self) -> dict:
        return self._review

    @Property("QVariantMap", notify=changed)
    def meta(self) -> dict:
        return self._meta

    @Slot(bool, str, str)
    def approve(self, backup_override: bool, target: str, digest: str) -> None:
        self.approved_calls.append((bool(backup_override), str(target), str(digest)))

    @Slot()
    def reject(self) -> None:
        self.rejected_count += 1


class _FakeAgent(QObject):
    changed = Signal()

    @Property(bool, notify=changed)
    def active(self) -> bool:
        return False


class _FakeBackend(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._packages = _FakePackages()
        self._voice = _FakeVoice()
        self._attachments = _FakeAttachments()
        self._network = _FakeNetwork()
        self._memory = _FakeMemory()
        self._agent = _FakeAgent()
        self._chat_model = []
        self._mode = "Root"
        self.sent_messages: list[str] = []
        self.accept_send = True

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self.changed.emit()

    @Property(QObject, constant=True)
    def packages(self) -> QObject:
        return self._packages

    @Property(QObject, constant=True)
    def voice(self) -> QObject:
        return self._voice

    @Property(QObject, constant=True)
    def attachments(self) -> QObject:
        return self._attachments

    @Property(QObject, constant=True)
    def network(self) -> QObject:
        return self._network

    @Property(QObject, constant=True)
    def memory(self) -> QObject:
        return self._memory

    @Property(QObject, constant=True)
    def agent(self) -> QObject:
        return self._agent

    @Property("QVariantList", notify=changed)
    def chatModel(self) -> list:
        return self._chat_model

    @Property("QVariantList", notify=changed)
    def messages(self) -> list:
        return []

    @Property(str, notify=changed)
    def mode(self) -> str:
        return self._mode

    @Property(str, notify=changed)
    def themeMode(self) -> str:
        return "dark"

    @Property(str, notify=changed)
    def theme(self) -> str:
        return "dark"

    @Property(bool, notify=changed)
    def busy(self) -> bool:
        return False

    @Property(str, notify=changed)
    def errorMessage(self) -> str:
        return ""

    @Property(str, notify=changed)
    def authRequiredMessage(self) -> str:
        return ""

    @Property(str, notify=changed)
    def authRequiredButtonLabel(self) -> str:
        return ""

    @Property(bool, notify=changed)
    def visionOfferPending(self) -> bool:
        return False

    @Property(str, notify=changed)
    def quotaFallbackOffer(self) -> str:
        return ""

    @Property(bool, notify=changed)
    def screenNeedsMonitorChoice(self) -> bool:
        return False

    @Property(bool, notify=changed)
    def canRedirectTurn(self) -> bool:
        return False

    @Property(str, notify=changed)
    def statusMessage(self) -> str:
        return ""

    @Slot(str, result=bool)
    def sendMessage(self, text: str) -> bool:
        if not self.accept_send:
            return False
        self.sent_messages.append(text)
        return True

    @Slot(str)
    def noteComposing(self, _text: str) -> None:
        pass

    @Slot(result=bool)
    def pasteClipboardImage(self) -> bool:
        return False

    @Slot(str)
    def copyOperationText(self, _text: str) -> None:
        pass

    @Slot(str, result=str)
    def formatDateTime(self, s: str) -> str:
        return s

    @Slot(str, result=str)
    def displayMessageTime(self, s: str) -> str:
        return s

    @Slot()
    def dismissError(self) -> None:
        pass

    @Slot()
    def cancelResponse(self) -> None:
        pass

    @Slot()
    def cancelCurrentResponse(self) -> None:
        pass


class _QmlHost:
    """Loads a QML component inside a QQuickWindow for real QTest key/mouse delivery."""

    def __init__(self, qml_file: Path, backend: _FakeBackend, width: int = 900, height: int = 640) -> None:
        self.app = _ensure_app()
        self.engine = QQmlEngine()
        self.engine.rootContext().setContextProperty("backend", backend)
        self.window = QQuickWindow()
        self.window.resize(width, height)
        self.component = QQmlComponent(self.engine, QUrl.fromLocalFile(str(qml_file)))
        if self.component.status() != QQmlComponent.Status.Ready:
            raise AssertionError(self.component.errorString())
        self.root = self.component.create()
        if self.root is None:
            raise AssertionError(self.component.errorString())
        self.root.setParentItem(self.window.contentItem())
        self.root.setWidth(width)
        self.root.setHeight(height)
        self.window.show()
        QTest.qWaitForWindowExposed(self.window)
        _pump(60)

    def close(self) -> None:
        self.root.deleteLater()
        self.window.close()
        self.window.deleteLater()
        _pump(40)


def _click_item(window: QQuickWindow, item: QQuickItem) -> None:
    pt = item.mapToScene(QPointF(item.width() / 2.0, item.height() / 2.0)).toPoint()
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
    _pump(60)


class EnterKeyBehaviorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = _FakeBackend()
        self.host = _QmlHost(UI_DIR / "ChatPanel.qml", self.backend, width=960, height=700)
        self.composer = _find_object(self.host.window.contentItem(), "messageComposer")
        self.assertIsNotNone(self.composer, "messageComposer bulunamadı")
        self.composer.forceActiveFocus()
        _pump(40)

    def tearDown(self) -> None:
        self.host.close()

    def test_main_return_and_numpad_enter_send_message(self) -> None:
        # Main Enter (Key_Return)
        self.composer.setProperty("text", "kruler kur")
        self.composer.setProperty("cursorPosition", len("kruler kur"))
        QTest.keyClick(self.host.window, Qt.Key.Key_Return)
        _pump(40)
        self.assertEqual(self.backend.sent_messages, ["kruler kur"])
        self.assertEqual(self.composer.property("text"), "")

        # Numpad Enter (Key_Enter)
        self.composer.setProperty("text", "kruler kaldır")
        self.composer.setProperty("cursorPosition", len("kruler kaldır"))
        QTest.keyClick(self.host.window, Qt.Key.Key_Enter)
        _pump(40)
        self.assertEqual(self.backend.sent_messages, ["kruler kur", "kruler kaldır"])
        self.assertEqual(self.composer.property("text"), "")

    def test_shift_return_and_shift_enter_insert_newline(self) -> None:
        self.composer.setProperty("text", "satır1")
        self.composer.setProperty("cursorPosition", len("satır1"))
        QTest.keyClick(self.host.window, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        _pump(40)
        self.assertEqual(self.backend.sent_messages, [])
        self.assertIn("\n", self.composer.property("text"))

        self.composer.setProperty("text", "satırA")
        self.composer.setProperty("cursorPosition", len("satırA"))
        QTest.keyClick(self.host.window, Qt.Key.Key_Enter, Qt.KeyboardModifier.ShiftModifier)
        _pump(40)
        self.assertEqual(self.backend.sent_messages, [])
        self.assertIn("\n", self.composer.property("text"))

    def test_rejected_send_keeps_text_without_newline(self) -> None:
        self.backend.accept_send = False
        self.composer.setProperty("text", "bekleyen mesaj")
        self.composer.setProperty("cursorPosition", len("bekleyen mesaj"))
        QTest.keyClick(self.host.window, Qt.Key.Key_Return)
        _pump(40)
        self.assertEqual(self.composer.property("text"), "bekleyen mesaj")
        self.assertNotIn("\n", self.composer.property("text"))

        QTest.keyClick(self.host.window, Qt.Key.Key_Enter)
        _pump(40)
        self.assertEqual(self.composer.property("text"), "bekleyen mesaj")
        self.assertNotIn("\n", self.composer.property("text"))

    def test_preedit_ime_composition_blocks_enter_send(self) -> None:
        self.composer.setProperty("text", "merh")
        self.composer.setProperty("cursorPosition", 4)
        ime_event = QInputMethodEvent("aba", [])
        QCoreApplication.sendEvent(self.host.window.focusObject(), ime_event)
        _pump(40)
        self.assertTrue(
            bool(self.composer.property("inputMethodComposing"))
            or bool(self.composer.property("preeditText"))
        )
        QTest.keyClick(self.host.window, Qt.Key.Key_Return)
        _pump(40)
        QTest.keyClick(self.host.window, Qt.Key.Key_Enter)
        _pump(40)
        self.assertEqual(self.backend.sent_messages, [])


class SingleStepPackageApprovalTests(unittest.TestCase):
    def _kruler_install_review(self) -> dict:
        return {
            "operation": "install",
            "package": "kruler",
            "provider": "apt",
            "mode": "Root",
            "risk": 2,
            "changes": [
                {
                    "name": "kruler",
                    "old": "",
                    "new": "4:25.04.0-1",
                    "source": "debian-stable",
                    "operation": "install",
                    "download": 180000,
                }
            ],
        }

    def _kruler_remove_review(self) -> dict:
        # Matches real apt_worker.py output: every apt remove receives risk=3.
        return {
            "operation": "remove",
            "package": "kruler",
            "provider": "apt",
            "mode": "Root",
            "risk": 3,
            "changes": [
                {
                    "name": "kruler",
                    "old": "4:25.04.0-1",
                    "new": "",
                    "source": "debian-stable",
                    "operation": "remove",
                    "download": 0,
                }
            ],
        }

    def _kmousetool_multi_remove_review(self) -> dict:
        return {
            "operation": "remove",
            "package": "kmousetool",
            "provider": "apt",
            "mode": "Root",
            "risk": 3,
            "changes": [
                {
                    "name": "kmousetool",
                    "old": "4:25.04.0-1",
                    "new": "",
                    "source": "debian-stable",
                    "operation": "remove",
                    "download": 0,
                },
                {
                    "name": "kdeaccessibility",
                    "old": "4:25.04.0-1",
                    "new": "",
                    "source": "debian-stable",
                    "operation": "remove",
                    "download": 0,
                },
            ],
        }

    def _pacman_critical_remove_review(self) -> dict:
        return {
            "operation": "remove",
            "package": "systemd",
            "provider": "pacman",
            "mode": "Root",
            "risk": 3,
            "changes": [
                {
                    "name": "systemd",
                    "old": "257.1-1",
                    "new": "",
                    "source": "local",
                    "operation": "remove",
                    "download": 0,
                }
            ],
        }

    def test_routine_install_single_click_approves_directly_without_dialog(self) -> None:
        backend = _FakeBackend()
        backend.packages.set_state(
            review=self._kruler_install_review(),
            digest="digest-kruler-install",
            meta={"manager": "apt (PackageKit)", "repo": "debian-stable"},
        )
        host = _QmlHost(UI_DIR / "PackageReview.qml", backend, width=760, height=480)
        try:
            card = host.root
            btn = _find_object(card, "approvePackageOperation")
            self.assertIsNotNone(btn)
            self.assertEqual(btn.property("text"), "Onayla ve kur")
            self.assertTrue(bool(btn.property("enabled")))
            self.assertFalse(bool(btn.property("activeFocus")), "Onay düğmesi kendiliğinden odak almamalı")
            self.assertIn("kruler", card.property("packageHeadline"))
            self.assertIn("4:25.04.0-1", card.property("packageHeadline"))
            self.assertIn("debian-stable", card.property("packageHeadline"))
            self.assertIn("Toplam 1 paket", card.property("packageCompactSummary"))

            _click_item(host.window, btn)
            self.assertEqual(backend.packages.approved_calls, [(False, "", "digest-kruler-install")])
            consent = _find_object(card, "packageConsent") or _find_object(host.window, "packageConsent")
            self.assertIsNotNone(consent)
            self.assertFalse(bool(consent.property("visible")))
        finally:
            host.close()

    def test_routine_remove_single_click_approves_directly(self) -> None:
        backend = _FakeBackend()
        backend.packages.set_state(
            review=self._kruler_remove_review(),
            digest="digest-kruler-remove",
            meta={"manager": "apt (PackageKit)", "repo": "debian-stable"},
        )
        host = _QmlHost(UI_DIR / "PackageReview.qml", backend, width=760, height=480)
        try:
            card = host.root
            btn = _find_object(card, "approvePackageOperation")
            card_warn = _find_object(card, "packageCardCriticalWarning")
            consent = _find_object(card, "packageConsent") or _find_object(host.window, "packageConsent")
            self.assertIsNotNone(consent)
            consent_warn = _find_object(consent, "packageConsentCriticalWarning")
            self.assertIsNotNone(consent_warn)
            self.assertFalse(bool(card.property("needsSecondDialog")))
            self.assertFalse(bool(card_warn.property("visible")))
            self.assertFalse(bool(consent_warn.property("visible")))
            self.assertEqual(btn.property("text"), "Onayla ve kaldır")
            self.assertTrue(bool(btn.property("enabled")))
            _click_item(host.window, btn)
            self.assertEqual(backend.packages.approved_calls, [(False, "", "digest-kruler-remove")])
            self.assertFalse(bool(consent.property("visible")))
        finally:
            host.close()

    def test_package_summary_hides_critical_warning_only_for_single_apt_remove(self) -> None:
        from yaver_linux.actions.packages import PackageService
        from yaver_linux.security import Mode

        svc = PackageService.__new__(PackageService)
        svc._mode = Mode.ROOT
        svc._meta = {"manager": "apt (PackageKit)", "repo": "debian-stable"}
        svc._fresh = True
        svc._backup_status = ""

        svc._review = self._kruler_remove_review()
        single_desc = svc.describe()
        self.assertNotIn("Kritik sistem", single_desc)

        svc._review = self._kmousetool_multi_remove_review()
        multi_desc = svc.describe()
        self.assertIn("Kritik sistem", multi_desc)

        svc._meta = {"manager": "pacman", "repo": "local"}
        svc._review = self._pacman_critical_remove_review()
        pacman_desc = svc.describe()
        self.assertIn("Kritik sistem", pacman_desc)

    def test_digest_change_locks_button_at_least_1s_and_blocks_old_approval(self) -> None:
        backend = _FakeBackend()
        backend.packages.set_state(
            review=self._kruler_install_review(),
            digest="digest-v1",
            meta={"manager": "apt (PackageKit)", "repo": "debian-stable"},
        )
        host = _QmlHost(UI_DIR / "PackageReview.qml", backend, width=760, height=480)
        try:
            card = host.root
            btn = _find_object(card, "approvePackageOperation")
            notice = _find_object(card, "packagePlanChangedNotice")
            self.assertTrue(bool(btn.property("enabled")))
            self.assertEqual(card.property("displayedDigest"), "digest-v1")

            # Background plan change arrives!
            backend.packages.set_digest_only("digest-v2")
            _pump(80)
            self.assertFalse(bool(btn.property("enabled")), "Plan değiştiğinde düğme kapanmalı")
            self.assertIn("plan değişti", str(btn.property("text")).lower())
            self.assertTrue(bool(notice.property("visible")))

            # Even clicking during lock must NOT call approve()
            _click_item(host.window, btn)
            self.assertEqual(backend.packages.approved_calls, [])

            # Still locked near 1 second (total ~900 ms)
            _pump(800)
            self.assertFalse(bool(btn.property("enabled")), "Plan değişti kilidi en az 1 sn sürmeli")

            # After lock expires (~1200 ms total), button re-enables with new digest
            _pump(550)
            self.assertTrue(bool(btn.property("enabled")))
            self.assertEqual(card.property("displayedDigest"), "digest-v2")
            _click_item(host.window, btn)
            self.assertEqual(backend.packages.approved_calls, [(False, "", "digest-v2")])
        finally:
            host.close()

    def test_advice_mode_keeps_approve_button_disabled(self) -> None:
        backend = _FakeBackend()
        backend.set_mode("Sadece Öneri")
        backend.packages.set_state(
            review={**self._kruler_install_review(), "mode": "Sadece Öneri"},
            digest="digest-advice",
            can_approve=False,
        )
        host = _QmlHost(UI_DIR / "PackageReview.qml", backend, width=760, height=480)
        try:
            btn = _find_object(host.root, "approvePackageOperation")
            self.assertFalse(bool(btn.property("enabled")))
            _click_item(host.window, btn)
            self.assertEqual(backend.packages.approved_calls, [])
        finally:
            host.close()

    def test_second_dialog_kept_for_backup_failed_multi_remove_critical_and_update(self) -> None:
        cases = [
            (
                "backup_failed",
                self._kruler_install_review(),
                True,
                "Yedek uyarısını incele",
            ),
            (
                "install_removes_other_pkg",
                {
                    **self._kruler_install_review(),
                    "changes": [
                        {"name": "kruler", "old": "", "new": "4:25.04.0-1", "source": "debian-stable", "operation": "install", "download": 100},
                        {"name": "other-pkg", "old": "1.0", "new": "", "source": "debian-stable", "operation": "remove", "download": 0},
                    ],
                },
                False,
                "İncele ve onayla",
            ),
            (
                "remove_multiple_pkgs",
                self._kmousetool_multi_remove_review(),
                False,
                "İncele ve onayla",
            ),
            (
                "pacman_critical_remove",
                self._pacman_critical_remove_review(),
                False,
                "İncele ve onayla",
            ),
            (
                "single_apt_remove_backup_failed",
                self._kruler_remove_review(),
                True,
                "Yedek uyarısını incele",
            ),
            (
                "critical_package",
                {**self._kruler_install_review(), "risk": 3},
                False,
                "İncele ve onayla",
            ),
            (
                "system_update",
                {
                    "operation": "update",
                    "package": "",
                    "provider": "apt",
                    "mode": "Root",
                    "risk": 3,
                    "changes": [
                        {"name": "curl", "old": "8.0", "new": "8.1", "source": "debian-stable", "download": 500000},
                    ],
                },
                False,
                "İncele ve onayla",
            ),
        ]
        for label, review, backup_failed, expected_btn_text in cases:
            with self.subTest(case=label):
                backend = _FakeBackend()
                backend.packages.set_state(
                    review=review,
                    digest=f"digest-{label}",
                    backup_failed=backup_failed,
                )
                host = _QmlHost(UI_DIR / "PackageReview.qml", backend, width=760, height=480)
                try:
                    btn = _find_object(host.root, "approvePackageOperation")
                    card_warn = _find_object(host.root, "packageCardCriticalWarning")
                    self.assertEqual(bool(host.root.property("needsSecondDialog")), bool(backup_failed))
                    if label in ("remove_multiple_pkgs", "pacman_critical_remove", "critical_package", "system_update"):
                        self.assertTrue(bool(card_warn.property("visible")), f"{label} için kritik uyarı görünmeli")
                    if backup_failed:
                        self.assertEqual(btn.property("text"), expected_btn_text)
                        _click_item(host.window, btn)
                        # Backup failure MUST keep its second dialog
                        self.assertEqual(backend.packages.approved_calls, [])
                        consent = _find_object(host.root, "packageConsent") or _find_object(host.window, "packageConsent")
                        self.assertIsNotNone(consent)
                        self.assertTrue(bool(consent.property("visible")), f"{label} için ikinci pencere açılmalı")
                    else:
                        _click_item(host.window, btn)
                        # Non-backup-failure cases use single approval (no second modal dialog)
                        self.assertEqual(len(backend.packages.approved_calls), 1)
                finally:
                    host.close()


if __name__ == "__main__":
    unittest.main()
