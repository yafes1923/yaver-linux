import json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from yk.cekirdek import Cekirdek, Hata
t=time.monotonic(); c=Cekirdek(); print("açılış", round(time.monotonic()-t,3)); C=Path(os.environ["LAB_CIKTI"])
def sure(is_,**a):
    t=time.monotonic(); r=c.sor(is_,**a); return r, round((time.monotonic()-t)*1000,1)
def ac(*k,sinif):
    d=c.sor("durum"); t=time.monotonic(); subprocess.Popen(k,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    while time.monotonic()-t<30:
        w=[p for p in d["liste"] or [] if sinif in p["sinif"] and p["normal"]]
        if w and d["on"]==w[-1]["id"]: print(sinif,"açıldı",round(time.monotonic()-t,2)); return w[-1]
        d=c.sor("bekle",surum=d["surum"],ms=1000)
Path("/tmp/a.txt").write_text(""); k=ac("kate","-n","-b","/tmp/a.txt",sinif="kate"); time.sleep(1.5)
for m in (False,True):
    r,ms=sure("oku",pid=k["pid"],menu=m); print("kate",len(r["l"]),r["tam"],ms)
r,ms=sure("yaz",pencere=k["id"],metin="Merhaba dünya: ğüşıöç ĞÜŞİÖÇ @#{}[]|€ \"'\n"*5); print("yaz 5 satır",ms)
print("kaydet",sure("tus",pencere=k["id"],tus=["ctrl","s"])[1]); time.sleep(1); x=Path("/tmp/a.txt").read_text(); print(repr(x[:60]), x=="Merhaba dünya: ğüşıöç ĞÜŞİÖÇ @#{}[]|€ \"'\n"*5)
h=ac("kcalc",sinif="kcalc"); time.sleep(.6); r,ms=sure("oku",pid=h["pid"]); print("kcalc",len(r["l"]),ms)
for ad in ("Dört","İki","Çarp","Üç","Eşittir"):
    d=next(d for d in r["l"] if d[4]==ad); a=dict(pencere=h["id"],b=d[0],p=d[1],ad=ad,rol=d[2]); print("bas",ad,*sure("bas",**a))
d=next(d for d in r["l"] if d[4]=="Yedi"); X=d[5]; print("fareyle Yedi",sure("tikla",**{**a,"b":d[0],"p":d[1],"ad":"Yedi","x":h["x"]+X[0]+X[2]/2,"y":h["y"]+X[1]+X[3]/2}))
try: c.sor("bas",**{**a,"ad":"Sekiz"})
except Hata as e: print("yanlış ad:",e)
time.sleep(.2); print([ (d[2],d[4],d[8]) for d in c.sor("oku",pid=h["pid"])["l"] if d[8]])
print("öne al kate",sure("one_al",id=k["id"]))
try: c.sor("yaz",pencere=h["id"],metin="x")
except Hata as e: print("arkadaki pencereye yazma:",e)
r,ms=sure("resim",id=k["id"]); print("resim",r["en"],r["boy"],r["oran"],len(r["jpeg"])//1024,"KB",ms); import base64; (C/"kate.jpg").write_bytes(base64.b64decode(r["jpeg"]))
print("bellek",[l.split()[1] for l in open(f"/proc/{c.p.pid}/status") if l.startswith(("VmRSS","RssAnon"))]); c.kapat()
