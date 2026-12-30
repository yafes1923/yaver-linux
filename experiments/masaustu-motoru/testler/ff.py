import os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from yk import dbus as D
P="org.freedesktop.DBus.Properties"; A="org.a11y.atspi.Accessible"
o=D.oturum(); y=D.erisilebilirlik(o)
for oz in ("IsEnabled","ScreenReaderEnabled"):
    print(oz, o.cok([("org.a11y.Bus","/org/a11y/bus",P,"Get","ss",("org.a11y.Status",oz))]))
print(o.cok([("org.a11y.Bus","/org/a11y/bus",P,"Set","ssv",("org.a11y.Status","IsEnabled",D.V("b",True)))],3))
print(o.cok([("org.a11y.Bus","/org/a11y/bus",P,"Get","ss",("org.a11y.Status","IsEnabled"))]))

for oz in ("IsEnabled","ScreenReaderEnabled"):
    try: o.sor("org.a11y.Bus","/org/a11y/bus",P,"Set","ssv","org.a11y.Status",oz,D.V("b",True)); print("yazıldı",oz)
    except D.Hata as e: print(e)
print(o.cok([("org.a11y.Bus","/org/a11y/bus",P,"Get","ss",("org.a11y.Status","IsEnabled"))]))
Path("/tmp/s.html").write_text("<title>Sayfa</title><h1>Baslik</h1><p>metin <a href='#a'>bag</a><input placeholder=ad><input type=password value=gizli><button>Gonder</button>")
os.makedirs("/tmp/ff",exist_ok=True); p=subprocess.Popen(["firefox-esr","--no-remote","--profile","/tmp/ff","--new-window","file:///tmp/s.html"],stdout=subprocess.DEVNULL,stderr=open("/tmp/ff.log","w")); t=time.monotonic(); son=None
def ini(c,d=0,say=[0]):
    say[0]+=1
    if say[0]>140 or d>14: return
    ad,rol,n,ch,dur=y.cok([(*c,P,"Get","ss",(A,"Name")),(*c,A,"GetRoleName"),(*c,P,"Get","ss",(A,"ChildCount")),(*c,A,"GetChildren"),(*c,A,"GetState")])
    print("  "*d,rol and rol[0],ad and ad[0][:50],n and n[0],len(ch[0]) if ch else ch, dur and bool(dur[0][0]>>25&1))
    for x in (ch or [[]])[0]: ini(x,d+1)
while time.monotonic()-t<32:
    u=[c for c in y.cok([("org.a11y.atspi.Registry","/org/a11y/atspi/accessible/root",A,"GetChildren")])[0][0] if (y.cok([(*c,P,"Get","ss",(A,"Name"))])[0] or [""])[0]=="firefox"]
    if u:
        n=y.cok([(*u[0],A,"GetChildren")])[0]
        if n!=son: son=n; print(round(time.monotonic()-t,1),n,flush=True)
        if n and n[0] and time.monotonic()-t>24: break
    time.sleep(.3)
if u: t=time.monotonic(); ini(u[0]); print(time.monotonic()-t)
p.terminate()
