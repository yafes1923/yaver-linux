import subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1])); sys.argv=["x"]
from yk.cekirdek import Cekirdek
c=Cekirdek()
def ac(*k,sinif):
    d=c.sor("durum"); t=time.monotonic(); subprocess.Popen(k,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    while time.monotonic()-t<40:
        w=[p for p in d["liste"] or [] if sinif in p["sinif"] and p["normal"]]
        if w and d["on"]==w[-1]["id"]: return w[-1]
        d=c.sor("bekle",surum=d["surum"],ms=1000)
M="Merhaba dünya: ğüşıöç ĞÜŞİÖÇ @#{}[]|€ \"'\n"*5
for prog in ("kate","kwrite"):
    f=Path(f"/tmp/{prog}.txt"); f.write_text(""); k=ac(prog,str(f),sinif=prog); time.sleep(1.5); c.sor("yaz",pencere=k["id"],metin=M); c.sor("tus",pencere=k["id"],tus=["ctrl","s"]); time.sleep(1); x=f.read_text(); print(prog,len(x),len(M)); print(next(((i,x[max(0,i-12):i+12],M[max(0,i-12):i+12]) for i in range(len(M)) if x[i:i+1]!=M[i]),"aynı + "+repr(x[len(M):])))
h=ac("kcalc",sinif="kcalc"); time.sleep(.5); L=c.sor("oku",pid=h["pid"])["l"]; g=lambda: next(d[8] for d in c.sor("oku",pid=h["pid"])["l"] if d[8] is not None and d[2]==61)
def bas(ad): d=next(d for d in L if d[4]==ad); c.sor("bas",pencere=h["id"],b=d[0],p=d[1],ad=ad,rol=d[2])
def fare(ad): d=next(d for d in L if d[4]==ad); X=d[5]; c.sor("tikla",pencere=h["id"],b=d[0],p=d[1],ad=ad,rol=d[2],x=h["x"]+X[0]+X[2]/2,y=h["y"]+X[1]+X[3]/2)
for bek in (0,.05,.1,.15,.25):
    bas("Tümünü temizle"); time.sleep(.4); bas("Dört"); bas("İki"); t=time.monotonic(); time.sleep(bek); fare("Yedi"); time.sleep(.5); print("bekleme",bek,g())
bas("Tümünü temizle"); time.sleep(.4); bas("Dört"); t=time.monotonic()
while g()!="4": pass
print("basışın görünmesi ms",round((time.monotonic()-t)*1000))
bas("Tümünü temizle"); time.sleep(.4); [fare(a) for a in ("Dört","Sekiz","İki","Yedi","Çarp","Üç","Altı","Eşittir")]; time.sleep(.3); print("yalnız fare 4827*36",g())
bas("Tümünü temizle"); time.sleep(.4); [bas(a) for a in ("Dört","Sekiz","İki","Yedi","Çarp","Üç","Altı","Eşittir")]; time.sleep(.4); print("yalnız eylem 4827*36",g()); c.kapat()
