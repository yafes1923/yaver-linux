"""Actual QML fake-chat UI, no browser, credentials, real portal or messages."""
import hashlib,json,os,sys,tempfile,traceback
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[2];sys.path[:0]=[str(ROOT/'src'),str(ROOT/'tests')]
os.environ.update(QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software',PYTHONPATH=str(ROOT/'src'))
from PySide6.QtCore import QTimer,QUrl,QObject,QMetaObject
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from yaver_linux.controller import Controller
from yaver_linux.actions.tasks import DesktopTasks
from yaver_linux.actions.messaging import MessagingAdapter
QQuickStyle.setStyle('Basic');app=QGuiApplication([])
with tempfile.TemporaryDirectory() as runtime:
 os.environ['QML_DISK_CACHE_PATH']=runtime
 with patch('yaver_linux.audio.conversation.discover_models',return_value={}):backend=Controller(Path(runtime),auto_connect=False)
 backend.preferences.values['spokenReplies']=False
 fake=QQmlApplicationEngine();fake.loadData(b'''import QtQuick
import QtQuick.Controls
ApplicationWindow { id: fakeChat; width: 400; height: 300; visible: true; property string recipientId: ""; property int sendCount: 0
 TextArea { objectName: "fakeDraft"; width: 300; height: 150 }
 Button { objectName: "fakeSend"; text: "Sahte gonder"; y: 160; onClicked: fakeChat.sendCount++ }
}''');chat=fake.rootObjects()[0];draft=chat.findChild(QQuickItem,'fakeDraft');send=chat.findChild(QQuickItem,'fakeSend')
 class Backend:
  available=True
  def signed_in(self):return True
  def open(self):pass
  def proof(self):return {'application':'whatsapp','window':'fake-chat','revision':'1','recipient':chat.property('recipientId')}
  def contacts(self,name):return [{'id':'ahmet-work','label':'Ahmet İş'},{'id':'ahmet-school','label':'Ahmet Okul'}]
  def select(self,identity):chat.setProperty('recipientId',identity)
  def draft(self,text):draft.setProperty('text',text)
  def draft_text(self):return draft.property('text')
  def cancel(self):draft.setProperty('text','')
  def send(self,key):
   QMetaObject.invokeMethod(send,'clicked')
   return {'recipient':chat.property('recipientId'),'state':'sent','text_sha256':hashlib.sha256(draft.property('text').encode()).hexdigest()}
 backend._desktop_tasks.close();backend._desktop_tasks=DesktopTasks(backend.actions,lambda:backend._mode,backend,adapter=MessagingAdapter(Backend(),True),presence=lambda:True)
 backend.actions.presence=lambda:True
 engine=QQmlApplicationEngine();engine.rootContext().setContextProperty('backend',backend);engine.load(QUrl.fromLocalFile(str(ROOT/'src/yaver_linux/ui/Main.qml')));window=engine.rootObjects()[0]
 def item(name):return window.findChild(QQuickItem,name)
 def click(name):QMetaObject.invokeMethod(item(name),'clicked')
 report={}
 def check():
  try:
   window.setProperty('page',0);backend.setMode('Root');backend.actions.setDesktopAllowed(True)
   assert backend.prepareTask("WhatsApp'tan Ahmet'e yarın saat 8'de gel diye yaz")
   click('startWorkflow');assert backend.desktopTasks.state=='Seçim bekliyor'
   item('recipientChoice').setProperty('currentIndex',1);click('chooseRecipient')
   assert backend.desktopTasks.state=='Onay bekliyor' and chat.property('sendCount')==0
   assert 'yarın saat' in item('messageReview').property('text')
   click('approveWorkflow');dialog=window.findChild(QObject,'workflowConsent');assert dialog.property('visible')
   QMetaObject.invokeMethod(dialog,'accept');assert chat.property('sendCount')==1 and chat.property('recipientId')=='ahmet-school'
   backend.desktopTasks.approve(backend.desktopTasks.plan['id']);assert chat.property('sendCount')==1
   assert backend.desktopTasks.state=='Tamamlandı'
   assert 'yarın saat' not in str(backend.actions.history)
   report.update(fake_qml_chat=True,explicit_recipient_choice=True,message_preview=True,one_confirmed_send=True,no_message_history=True)
   out=ROOT/'.dev/desktop-phase';out.mkdir(parents=True,exist_ok=True);window.grabWindow().save(str(out/'workflow-ui.png'));app.exit(0)
  except Exception:traceback.print_exc();app.exit(1)
 QTimer.singleShot(350,check);QTimer.singleShot(6000,lambda:app.exit(2));code=app.exec()
 delete(engine);backend.close();delete(fake);print(json.dumps(report));raise SystemExit(code)
