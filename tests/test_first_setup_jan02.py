"""The first setup: only install, AI, search and ready; no way around it. The full wizard stays for Settings."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication

from yaver_linux import setup_wizard as W, system_packages as sp
from yaver_linux.preferences import Preferences

ROOT = Path(__file__).resolve().parents[1]
CODE = r'''
import json, os, sys
from PySide6.QtCore import QObject, QUrl, QMetaObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent
from PySide6.QtQuick import QQuickView, QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
QQuickStyle.setStyle("Basic")
app = QGuiApplication([]); root, out = sys.argv[1], sys.argv[2]
size = (int(sys.argv[3]), int(sys.argv[4]))
view = QQuickView(); view.setResizeMode(QQuickView.SizeRootObjectToView)
said = []; view.engine().warnings.connect(lambda l: said.extend(w.toString() for w in l))
QML = """import QtQuick
Item {
    id: top
    property var asked: []
    function note(x) { asked = asked.concat([x]) }
    property QtObject fakeWiz: QtObject { id: w; objectName: "w"; signal changed()
        property var setupParts: [{name:"Temel program",state:"missing",missing:["Çekirdek"]},{name:"Ses",state:"missing",missing:["Ses modeli"]}]
        property bool setupPartsReady: false; property bool installBusy: false; property int installProgress: 0; property string installStage: ""
        property string lastError: ""; property string setupCommand: ""; property bool verifyBusy: false
        property var providerClis: ({antigravity_acp:{usable:false,error:"",installing:false},codex:{usable:true,error:"",installing:false}})
        function readProviderVersions() {} function installSetupParts() { top.note("kur"); installBusy = true; changed() }
        function installProvider(p) { top.note("cli " + p); installBusy = true; changed() }
        function runVerification() { top.note("denetle") } function finish() { top.note("bitti") }
        function connectionSummary(p, t, a, r, s) { return {verified: t === "ok" || (p === "openai_api" && a && r), provider: p, title: "Bağlantı doğrulandı"} }
    }
    property QtObject fakeKeys: QtObject { id: k; objectName: "k"; signal changed(); property bool busy: false; property string status: ""
        property bool openaiApiConfigured: false; property bool openrouterFreeConfigured: false
        property bool tavilyConfigured: false; property bool serperConfigured: false; property bool exaConfigured: false; property bool braveConfigured: false
        function saveKey(s, v) { top.note("anahtar " + s + " " + v.length); busy = true; changed() } }
    property QtObject fakeNet: QtObject { id: n; objectName: "n"; signal changed(); property bool busy: false; property string status: ""
        property string errorCategory: ""; property string exaCheckStatus: ""
        function checkProvider(p) { top.note("dene " + p); busy = true; exaCheckStatus = "sürüyor"; changed() } }
    property QtObject fakeApp: QtObject { id: a; objectName: "a"; property QtObject integrations: k; property QtObject network: n
        property string chatProvider: ""; property string accountTestState: ""; property string accountTestMessage: ""; property string errorMessage: ""
        property bool authenticated: false; property bool serviceReady: false; property string apiService: "openrouter_free"; property bool busy: false
        property bool loginPending: false; property bool loginCodeRequired: false; property bool loginVerifying: false; property bool loginAvailable: false
        function connectProviderAccount(p) { chatProvider = p; loginPending = true; top.note("giriş " + p) } function setChatProvider(p) { chatProvider = p }
        function setApiService(s) { apiService = s } function connectOpenAiApi() { top.note("api") } function submitLoginCode(c) { top.note("kod " + c.length) }
        function openLogin() {} function cancelLogin() { loginPending = false } }
    FirstSetup { id: s; anchors.fill: parent; wiz: w; app: a }
}"""
c = QQmlComponent(view.engine()); c.setData(QML.encode(), QUrl.fromLocalFile(root + "/src/yaver_linux/ui/Deneme.qml"))
top = c.create(); assert top, c.errorString()
view.setContent(QUrl(), c, top); view.resize(*size); view.show()
setup = top.findChild(QObject, "firstSetup"); w, k, n, a = (top.property(x) for x in ("fakeWiz", "fakeKeys", "fakeNet", "fakeApp"))
def spin(ms=250):
    from PySide6.QtCore import QEventLoop, QTimer
    l = QEventLoop(); QTimer.singleShot(ms, l.quit); l.exec()
def js(v):
    return v.toVariant() if hasattr(v, "toVariant") else v
def button(): spin(60); m = js(setup.property("main")); return m["text"], m["on"]
def press(): QMetaObject.invokeMethod(setup, "press"); spin(60)
def texts(i):
    if not i.isVisible(): return
    for p in ("text", "placeholderText"):
        if isinstance(i.property(p), str): yield i.property(p)
    for ch in i.childItems(): yield from texts(ch)
def find(name): return setup.findChild(QObject, name)
shots = 0
def shot():
    global shots; spin(350)
    f = setup.findChild(QObject, "firstSetupMain"); p = f.mapToItem(top, 0, 0)
    fits.append([p.x() >= 0 and p.x() + f.width() <= size[0], " | ".join(texts(setup))])
    if out != "-": view.grabWindow().save(f"{out}/{size[0]}-{shots}.png")
    shots += 1
fits = []; log = []
shot(); log.append(button()); press(); w.setProperty("installProgress", 40); w.setProperty("installStage", "Kuruluyor (1/2): Ses modeli…"); log.append(button()); press(); shot()
w.setProperty("setupParts", [{"name": "Temel program", "state": "done", "missing": []}, {"name": "Ses", "state": "done", "missing": []}])
w.setProperty("installBusy", False); w.setProperty("setupPartsReady", True); w.changed.emit(); log.append(button()); press()
shot(); log.append(button()); press(); log.append(button())
w.setProperty("providerClis", {"antigravity_acp": {"usable": True, "error": "", "installing": False}, "codex": {"usable": True, "error": "", "installing": False}})
w.setProperty("installBusy", False); w.changed.emit(); log.append(button())
a.setProperty("loginCodeRequired", True); log.append(button()); find("firstSetupCode").setProperty("text", "abc"); log.append(button()); shot(); press()
a.setProperty("loginPending", False); a.setProperty("accountTestState", "ok"); log.append(button()); shot()
a.setProperty("accountTestState", ""); setup.setProperty("aiChoice", "openai_api"); log.append(button()); find("firstSetupAiKey").setProperty("text", "sk-or-12345"); log.append(button()); shot(); press()
k.setProperty("openrouterFreeConfigured", True); k.setProperty("busy", False); k.changed.emit(); spin(50)
a.setProperty("authenticated", True); a.setProperty("serviceReady", True); log.append(button()); press()
shot(); log.append(button()); find("firstSetupSearchKey").setProperty("text", "tvly-12345"); log.append(button()); press(); log.append(button())
k.setProperty("tavilyConfigured", True); k.setProperty("busy", False); k.changed.emit(); spin(50)
def answer(code, text): n.setProperty("errorCategory", code); n.setProperty("exaCheckStatus", text); n.setProperty("busy", False); n.changed.emit(); spin(50)
answer("auth", "Anahtar geçersiz."); log.append(button()); shot(); press(); answer("timeout", "Zaman aşımı."); log.append(button()); shot()
setup.setProperty("searchState", ""); press(); answer("", "Tamam."); log.append(button()); shot(); press(); log.append(button()); shot(); press()
print("SONUC" + json.dumps({"log": log, "asked": js(top.property("asked")), "said": said, "fits": fits}), flush=True); os._exit(0)
'''


def drive(out="-", size=(1180, 760)):
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "PYTHONPATH": str(ROOT / "src")}
    run = subprocess.run([sys.executable, "-c", CODE, str(ROOT), out, *map(str, size)], env=env, capture_output=True, text=True, timeout=90)
    line = next((x for x in run.stdout.splitlines() if x.startswith("SONUC")), "")
    assert line, run.stderr[-2500:]
    return json.loads(line.removeprefix("SONUC"))


class FirstSetupScreenTests(unittest.TestCase):
    def test_from_install_to_ready_with_one_button(self):
        for size in ((1180, 760), (480, 560)):
            with self.subTest(size=size):
                r = drive(size=size)
                self.assertEqual(r["said"], [])
                self.assertEqual([tuple(x) for x in r["log"]], [
                    ("Kur", True), ("Kuruluyor…  %40", False), ("Devam", True),
                    ("Google ile giriş yap", True), ("Gereken program kuruluyor…", False), ("Tarayıcıdaki girişi tamamla…", False),
                    ("Kodu doğrula", False), ("Kodu doğrula", True), ("Devam", True),
                    ("Bağlantıyı dene", False), ("Bağlantıyı dene", True), ("Devam", True),
                    ("Kaydet ve dene", False), ("Kaydet ve dene", True), ("Deneniyor…", False), ("Kaydet ve dene", True), ("Devam", True),
                    ("Devam", True), ("Yaver'i aç", True)])
                self.assertEqual(r["asked"], ["kur", "cli antigravity_acp", "giriş antigravity_acp", "kod 3", "anahtar openrouter-free 11", "api",
                                              "anahtar tavily-search 10", "dene tavily", "dene tavily", "dene tavily", "denetle", "bitti"])
                shown = " ".join(text for _, text in r["fits"])
                for word in ("Atla", "Sonra devam", "atlayın", "İsteğe bağlı"):
                    self.assertNotIn(word, shown)
                self.assertTrue(all(ok for ok, _ in r["fits"]))


class FirstSetupRuleTests(unittest.TestCase):
    def setUp(self):
        self.qt = QCoreApplication.instance() or QCoreApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)

    def wizard(self):
        return W.SetupWizardBridge(Preferences(self.home), fresh_profile=True, isolated_profile=True, models_dir=self.home / "models")

    def test_only_the_very_first_setup_is_the_short_one(self):
        wiz = self.wizard()
        self.assertTrue(wiz.property("firstSetup"))
        wiz.setStep(2)
        self.assertTrue(self.wizard().property("firstSetup"))  # closed half-way: it comes back
        wiz.finish()
        self.assertFalse(wiz.property("firstSetup"))
        wiz.reopen()
        self.assertTrue(wiz.property("needed"))
        self.assertFalse(wiz.property("firstSetup"))
        self.assertFalse(self.wizard().property("firstSetup"))  # left open in Settings: still the full one

    def test_a_failed_core_part_blocks_and_another_one_does_not(self):
        wiz = self.wizard()
        wiz._checks = []
        with mock.patch.object(sp, "can_install", return_value=True), mock.patch.object(sp, "missing", return_value=["pdf"]) as gone, \
                mock.patch.object(wiz, "_start_install_thread"), mock.patch.object(wiz, "_build_catalog", return_value=[]):
            self.assertFalse(wiz.property("setupPartsReady"))  # not before it was tried
            wiz.installSetupParts()
            self.assertTrue(wiz.property("setupPartsReady"))
            self.assertEqual([p["missing"] for p in wiz.property("setupParts")][-1], ["PDF metni okuma"])
            gone.return_value = ["keys"]
            self.assertFalse(wiz.property("setupPartsReady"))
            gone.return_value = ["sandbox"]  # an API key still works without it
            self.assertTrue(wiz.property("setupPartsReady"))
            sp.can_install.return_value = False  # nothing here can install it: named, not a dead end
            self.assertTrue(wiz.property("setupPartsReady"))
            with mock.patch.object(sp, "manager", return_value="apt"):
                self.assertEqual(wiz.property("setupCommand"), "sudo apt install bubblewrap xdg-dbus-proxy")
                self.assertEqual(wiz.property("setupParts")[0]["state"], "manual")

    def test_without_a_password_window_the_terminal_asks_and_the_app_says_what_to_do(self):
        calls = []

        def run(argv, **more):
            calls.append((argv, more["stdin"]))
            return mock.Mock(stdout=iter(["Setting up\n"]), wait=lambda: 0)
        real = os.access
        with mock.patch.object(sp, "manager", return_value="apt"), mock.patch.object(sp, "present", return_value=True), \
                mock.patch("os.access", side_effect=lambda p, m: False if p == sp.PKEXEC else True if "apt-get" in str(p) else real(p, m)), \
                mock.patch("shutil.which", side_effect=lambda name, **_: {"su": "/usr/bin/su"}.get(name)):
            ok, said = sp.install_all(["pdf"], lambda *_: None, run=run)
            self.assertFalse(ok)
            self.assertIn("sudo apt install pkexec poppler-utils", said)
            self.assertTrue(sp.install_all(["admin", "pdf"], lambda *_: None, run=run, terminal=True)[0])
        self.assertEqual(calls, [(["/usr/bin/su", "-", "root", "-c", "/usr/bin/apt-get install -y -- pkexec poppler-utils"], None)])


if __name__ == "__main__":
    unittest.main()
