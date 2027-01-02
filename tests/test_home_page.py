"""The empty conversation: greeting, the most serious alert, running work, the last chat. Only real things, and private ones stay private."""
from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from yaver_linux.home import alert, greeting, last_chat, when, work, states
from yaver_linux.memory_store import MemoryStore
from yaver_linux.time_format import TURKEY_TZ

NOW = datetime(2026, 12, 24, 14, 30, tzinfo=TURKEY_TZ)
IDLE = dict(tasks=[], scan={"running": False}, update={"running": False}, package={"busy": False}, private=False)


def issue(key, severity="high", domain="security", seen="2026-12-24T10:00:00+03:00", **more):
    return {"key": key, "severity": severity, "domain": domain, "last_seen": seen, "short_title": key, "status": "active"} | more


class GreetingTest(unittest.TestCase):
    def test_the_hour_chooses_the_words(self):
        for hour, words in ((0, "İyi geceler"), (4, "İyi geceler"), (5, "Günaydın"), (11, "Günaydın"), (12, "İyi günler"), (17, "İyi günler"),
                            (18, "İyi akşamlar"), (22, "İyi akşamlar"), (23, "İyi geceler")):
            self.assertEqual(greeting(NOW.replace(hour=hour)), words, hour)

    def test_the_name_is_used_only_when_there_is_one(self):
        self.assertEqual(greeting(NOW, "Deniz"), "İyi günler Deniz")
        self.assertEqual(greeting(NOW, "  \n "), "İyi günler")

    def test_a_day_is_named_as_people_do(self):
        self.assertEqual(when("2026-12-24T09:05:00+03:00", NOW), "Bugün 09:05")
        self.assertEqual(when("2026-12-23T23:59:00+03:00", NOW), "Dün 23:59")
        self.assertEqual(when("2025-02-03T10:00:00+03:00", NOW), "3 Şubat 2025")
        self.assertEqual(when("", NOW), "")


class AlertTest(unittest.TestCase):
    def test_critical_comes_first_then_security_then_the_newest(self):
        rows = [issue("a", seen="2026-12-24T13:00:00+03:00"), issue("b", "critical", "health"), issue("c", "critical"), issue("d", "critical", seen="2026-12-24T11:00:00+03:00")]
        found = alert(rows, NOW)
        self.assertEqual((found["key"], found["critical"], found["page"]), ("d", True, "security"))
        self.assertIn("3 uyarı daha", found["note"])

    def test_small_closed_and_false_ones_do_not_take_the_page(self):
        self.assertEqual(alert([issue("a", "medium"), issue("b", "critical", status="resolved"), issue("c", "critical", false_positive=True)], NOW), {})


class WorkTest(unittest.TestCase):
    def test_nothing_runs(self):
        self.assertEqual(work(**IDLE), {})
        self.assertEqual(work(**IDLE | {"tasks": [{"title": "Yedekle", "status": "active"}]}), {})

    def test_a_scan_tells_how_far_it_is_and_names_no_file(self):
        found = work(**IDLE | {"scan": {"running": True, "scanned": 1250, "total": 5000, "current": "/deneme/gizli.txt"}})
        self.assertEqual((found["share"], found["note"]), (.25, "5.000 dosyadan 1.250 tanesi tarandı"))
        self.assertNotIn("gizli", str(found))

    def test_unknown_progress_shows_no_bar(self):
        self.assertEqual(work(**IDLE | {"scan": {"running": True, "scanned": 3, "total": 0}})["share"], -1)
        self.assertEqual(work(**IDLE | {"package": {"busy": True, "state": "Bağımlılıklar denetleniyor", "percent": 0, "operation": "install"}})["share"], -1)

    def test_several_are_counted_and_a_task_keeps_its_name_to_itself_while_the_screen_is_shared(self):
        rows = IDLE | {"tasks": [{"title": "Avukata yaz", "status": "running"}, {"title": "İki", "status": "running"}]}
        self.assertEqual(work(**rows)["title"], "Avukata yaz")
        self.assertIn("1 iş daha sürüyor", work(**rows)["note"])
        self.assertNotIn("Avukat", str(work(**rows | {"private": True})))


class StateTest(unittest.TestCase):
    def test_facts_only_and_an_unwatched_computer_is_not_called_fine(self):
        bare = dict(issues=[], guard=True, tasks=[], update="", learning={})
        said = lambda **more: {s["name"]: s["text"] for s in states(**bare | more)}
        self.assertEqual(said()["Güvenlik"], "Uyarı yok")
        self.assertEqual(said(guard=False)["Güvenlik"], "İzleme kapalı")
        rows = [{"domain": "security"}, {"domain": "health"}, {"domain": "security", "false_positive": True}]
        self.assertEqual((said(issues=rows)["Güvenlik"], said(issues=rows)["Sistem"]), ("1 uyarı", "1 uyarı"))
        self.assertEqual(said(tasks=[{"status": "running"}, {"status": "active"}])["Görevler"], "1 çalışıyor")
        self.assertEqual(said(update="0.5.0")["Yaver"], "0.5.0 hazır")
        self.assertNotIn("Öğrenme", said())


class ChatTest(unittest.TestCase):
    CHAT = {"id": "x", "title": "Doktor randevusu\nne zaman", "updated": "2026-12-24T12:00:00+03:00"}

    def test_the_title_is_hidden_while_sharing_or_when_the_user_wants_it(self):
        self.assertEqual(last_chat(self.CHAT, NOW, sharing=False, title_shown=True)["title"], "Doktor randevusu ne zaman")
        for how in (dict(sharing=True, title_shown=True), dict(sharing=False, title_shown=False)):
            self.assertNotIn("Doktor", str(last_chat(self.CHAT, NOW, **how)))
        self.assertEqual(last_chat({}, NOW, sharing=False, title_shown=True), {})

    def test_the_last_chat_is_the_newest_one_that_is_not_archived(self):
        with tempfile.TemporaryDirectory() as folder:
            store = MemoryStore(Path(folder))
            self.assertEqual(store.latest_conversation(), {})
            with store.db:
                store.db.executemany("INSERT INTO conversations(id,title,updated,archived) VALUES(?,?,?,?)",
                                     [("a", "eski", "2026-12-01T10:00:00+03:00", 0), ("b", "yeni", "2026-12-02T10:00:00+03:00", 0), ("c", "arşiv", "2026-12-03T10:00:00+03:00", 1)])
            self.assertEqual(store.latest_conversation()["id"], "b")
            store.close()


CODE = r'''
import os, sys, traceback
from pathlib import Path
from PySide6.QtCore import QEventLoop, QPointF, Qt, QTimer, QUrl
from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterType
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import yaver_linux
from yaver_linux.controller import Controller
from yaver_linux.setup_wizard import SetupWizardBridge
from yaver_linux.ui.holographic_face import HolographicFaceItem
QQuickStyle.setStyle("Basic"); app = QApplication(["x"]); rt = Path(sys.argv[1])
def rest(s):
    loop = QEventLoop(); QTimer.singleShot(int(s * 1000), loop.quit); loop.exec()
def run():
    c = Controller(rt, auto_connect=False, memory_directory=rt / "personal", alternate_profile=rt, startup_greeting_allowed=False)
    qmlRegisterType(HolographicFaceItem, "YaverUi", 1, 0, "HolographicFace")
    e = QQmlApplicationEngine()
    w = SetupWizardBridge(c.preferences, fresh_profile=False, isolated_profile=True, parent=c)
    for k, v in dict(backend=c, learning=c.learning, yaverFaceReference="", yaverFaceDefaultSource="", yaverFaceAnchors=[], setupWizard=w).items():
        e.rootContext().setContextProperty(k, v)
    e.load(QUrl.fromLocalFile(str(Path(yaver_linux.__file__).parent / "ui/Main.qml")))
    win = e.rootObjects()[0]; c.attachWindow(win); rest(.8)
    c.automation._sched_timer.stop(); c.automation.refresh = lambda *a, **k: None  # the real computer of the tester has no say here
    def issues(*rows): c.automation._guardian_state = {**c.automation._guardian_state, "issues_active": list(rows)}; c.automation.guardianChanged.emit(); rest(.3)
    def walk(o):
        yield o
        for k in o.childItems(): yield from walk(k)
    find = lambda n: next((o for o in walk(win.contentItem()) if o.objectName() == n and o.isVisible()), None)
    said = lambda n: " | ".join(str(k.property("text")) for k in walk(find(n)) if k.isVisible() and k.property("text"))
    def press(o): QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, o.mapToScene(QPointF(o.width() / 2, o.height() / 2)).toPoint()); rest(.3)
    issues()
    # Nothing to tell: the offers are there, they fill the box and send nothing.
    assert find("homeOffer_1") and not (find("homeAlert") or find("homeWork") or find("homeChat"))
    assert not [o for o in walk(find("homeSheet").parentItem()) if "ShaderEffect" in o.metaObject().className() or "Canvas" in o.metaObject().className()], "nothing is drawn or animated here"
    press(find("homeOffer_1")); box = find("messageComposer")
    assert box.property("text") == "Bilgisayarım neden yavaş?" and box.hasActiveFocus() and not c.busy and c.chatModel.rowCount() == 0
    box.setProperty("text", "")
    # The computer now, from the readings that are taken anyway; each opens the page that deals with it.
    c._metrics = {"available": True, "cpu": 12.4, "gpu": {}, "ram": 71, "disk": 93, "cpuTemp": 54.2}; c.metricsChanged.emit(); rest(.3)
    assert "%12" in said("homeGauge_İşlemci") and "%93" in said("homeGauge_Disk") and "54 °C" in said("homeGauge_Sıcaklık")
    assert "—" in said("homeGauge_Ekran kartı"), "what is not measured is not shown as zero"
    assert "Uyarı yok" in find("homeState_Güvenlik").property("text") and find("homeState_Öğrenme") and find("homeState_Yaver")
    if os.environ.get("FOTO"): win.resize(1180, 780); rest(.5); win.grabWindow().save(os.environ["FOTO"])
    opened = []; c.notificationNavigateRequested.connect(lambda *a: opened.append(a))
    press(find("homeGauge_Bellek")); assert opened == [("hardware", "")], opened
    win.setProperty("page", 0); rest(.3); press(find("homeState_Güvenlik")); assert opened[1:] == [("security", "")], opened
    win.setProperty("page", 0); rest(.3)
    # A chat was stored: its title shows, and can be hidden for good.
    c.memory.configure(True, True, False); rest(.3)
    c.memory.request(dict(op="append", conversation="x", messages=[dict(role="user", text="Doktor randevusu"), dict(role="assistant", text="Tamam")])); rest(.5)
    assert "Doktor randevusu" in said("homeChat") and not find("homeOffer_1"), said("homeChat")
    c.memory.searchHistory("yok böyle"); rest(.4)
    assert find("homeChat"), "a search on the history page does not change what the last chat is"
    press(find("homeEntrySide")); assert "Doktor" not in said("homeChat") and c.chatModel.rowCount() == 0, "hiding does not open it"
    assert c.preferences.values["homeChatTitle"] is False
    press(find("homeEntrySide")); assert "Doktor randevusu" in said("homeChat")
    c.memory.configure(True, False, False); rest(.5)
    assert not find("homeChat"), "with history off nothing of the past is shown"
    c.memory.configure(True, True, False); rest(.5)
    # Work and an alert, each opened where it belongs.
    c.automation._apply_scan_progress(dict(running=True, scanned=1, total=4, current="/deneme/gizli.txt")); rest(.4)
    assert "gizli" not in said("homeWork") and abs(find("homeWorkShare").width() / find("homeWorkShare").parentItem().width() - .25) < .01
    issues(dict(key="deneme", rule_id="r", severity="critical", domain="security", status="active", short_title="Deneme uyarısı", last_seen="2026-12-24T10:00:00+03:00"))
    assert "Kritik uyarı" in said("homeAlert") and find("homeAlert").y() < find("homeWork").y() < find("homeChat").y()
    went = []; c.notificationNavigateRequested.connect(lambda *a: went.append(a))
    press(find("homeAlert")); assert went == [("security", "deneme")], went
    keys = win.property("pageKeys"); keys = keys.toVariant() if hasattr(keys, "toVariant") else keys
    assert keys[win.property("page")] == "security"
    before = c.home._state; c.automation._apply_scan_progress(dict(running=False)); rest(.4)
    assert c.home._state is before, "nothing is looked at while the page is not seen"
    win.setProperty("page", 0); rest(.4); assert not find("homeWork")
    press(find("homeChat")); rest(.6); assert c.chatModel.rowCount() == 2 and not find("homeSheet") and not c.busy
try:
    run(); print("PASSED", flush=True)
except BaseException:
    traceback.print_exc(); sys.stderr.flush(); os._exit(1)
os._exit(0)
'''


class HomePageTest(unittest.TestCase):
    def test_the_real_page_in_each_of_its_states(self):
        with tempfile.TemporaryDirectory() as folder:
            env = os.environ | {"QT_QPA_PLATFORM": "offscreen", "YAVER_SKIP_SETUP_WIZARD": "1", "XDG_DATA_HOME": folder + "/data"}
            done = subprocess.run([sys.executable, "-c", CODE, folder], env=env, capture_output=True, text=True, timeout=80)
        self.assertIn("PASSED", done.stdout, done.stderr[-2500:])


if __name__ == "__main__":
    unittest.main()
