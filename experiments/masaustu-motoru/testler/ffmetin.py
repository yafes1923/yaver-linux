import os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1])); 
from yk.cekirdek import Cekirdek; from yk.goz import *
from yk import dbus as D
c=Cekirdek(); g=Goz(c); o=D.oturum(); y=D.erisilebilirlik(o)
Path("/tmp/s.html").write_text("<title>Sayfa</title><h1>Baslik</h1><div>Oyunda <b>83</b> derece</div><p>duz metin</p><form>Ad <input id=a value=ilk><br><textarea>uzun</textarea></form>"); os.makedirs("/tmp/ff",exist_ok=True)
subprocess.Popen(["firefox-esr","--no-remote","--profile","/tmp/ff","--new-window","file:///tmp/s.html"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); t=time.monotonic()
while time.monotonic()-t<35:
    e=g.bak()
    if e.pencere and any(q.web and q.rol==61 or q.rol==79 and q.web for q in e.hepsi): break
    time.sleep(.3)
P="org.freedesktop.DBus.Properties"; T="org.a11y.atspi.Text"
for q in e.hepsi:
    if q.web:
        r=y.cok([(q.b,q.p,"org.a11y.atspi.Accessible","GetInterfaces"),(q.b,q.p,P,"Get","ss",(T,"CharacterCount")),(q.b,q.p,T,"GetText","ii",(0,-1)),(q.b,q.p,T,"GetText","ii",(0,3)),(q.b,q.p,T,"GetText","ii",(0,4000))])
        print(q.rol,repr(q.ad),q.metin,[x.split(".")[-1] for x in (r[0] or [[]])[0]],r[1:],flush=True)
subprocess.run(["pkill","firefox"])
