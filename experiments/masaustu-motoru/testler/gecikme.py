"""Denetçinin gecikme modeli (denetim/betik-14/ortak.py): gerçek içerik hemen, ekranda görünen `g` saniye sonra ya da harf harf değişir."""
import time
from test_guvenlik import Sahte, muhafiz, d
from yk.goz import *
from yk.muhafiz import Red, Muhafiz
from yk.cekirdek import Hata
class U(Sahte):
    """own lag model: real text changes at once; shown text follows after g s; harfli=True shows one character at a time, ara s apart"""
    def __init__(s,l,g=.5,harfli=False,ara=.2,gecmis=None,pano="",**k):
        super().__init__(l,**k); s.g,s.harfli,s.ara,s.gecmis,s.panom=g,harfli,ara,gecmis,pano
        s.r={i:x[8] for i,x in enumerate(s.l) if x[8] is not None}; s.im={}; s.sec=False; s.kuy=[]; s.onay_an=[]
    def goster(s,i,v,g): s.kuy.append((time.monotonic()+g,i,v))
    def koy(s,i,v,im,g=None): s.r[i]=v; s.im[i]=im; s.goster(i,v,s.g if g is None else g)
    def sor(s,is_,**a):
        n=time.monotonic()
        for z in sorted(z for z in s.kuy if z[0]<=n): s.kuy.remove(z); s.l[z[1]][8]=z[2]
        i=next((i for i,x in enumerate(s.l) if x[3]&ODAKTA),None); t=a.get("tus") if is_=="tus" else None
        if i in s.r:
            p=s.im.get(i,len(s.r[i]))
            if is_=="yaz" or (t and len(t)==1 and len(t[0])==1):
                m=a["metin"] if is_=="yaz" else t[0]; s.yapilan.append(("yaz",m))
                for j,h in enumerate(m.rstrip("\n")):
                    if s.sec: s.r[i]="";p=0;s.sec=False
                    s.r[i]=s.r[i][:p]+h+s.r[i][p:]; p+=1
                    if s.harfli: s.goster(i,s.r[i],s.g+j*s.ara)
                if not s.harfli: s.goster(i,s.r[i],s.g)
                s.im[i]=p
                if m.endswith("\n"): s.onay_an.append(dict(s.r))
                return True
            if t:
                s.yapilan.append(("tus",t))
                if t==["enter"]: s.onay_an.append(dict(s.r))
                elif t==["home"]: s.im[i]=0; s.sec=False
                elif t==["end"]: s.im[i]=len(s.r[i]); s.sec=False
                elif t==["ctrl","a"]: s.sec=True
                elif t==["ctrl","v"]:
                    if s.sec: s.koy(i,s.panom,len(s.panom)); s.sec=False
                    else: s.koy(i,s.r[i][:p]+s.panom+s.r[i][p:],p+len(s.panom))
                elif t==["down"] and s.gecmis: s.koy(i,s.gecmis,len(s.gecmis))
                elif t in(["delete"],["backspace"]):
                    if s.sec: s.koy(i,"",0); s.sec=False
                    else:
                        q=p if t==["delete"] else p-1
                        if 0<=q<len(s.r[i]): s.koy(i,s.r[i][:q]+s.r[i][q+1:],q)
                return True
        elif t==["enter"]: s.onay_an.append(dict(s.r))
        if is_ in("bas","tikla") : s.onay_an.append((a.get("ad"),dict(s.r)))
        return super().sor(is_,**a)
def kutu(ad,g=.5,dugme="Kaydet",kipli=True,sinif="org.kde.kate",baslik=None,ek=(),**k):
    return U([d(29,"Ad:"),d(61,"Ad",YAZILIR|ODAKTA,metin=ad),d(43,dugme,1<<39),d(43,"İptal"),*ek],g,kipli=kipli,kok=23 if kipli else 16,sinif=sinif,baslik=baslik or "Dosyayı Kaydet — Kate",**k)
def kos(c,adim,onay=True,istek="iş",mu=None):
    """steps: ':text' type, '=n text' doldur, '#n' press, '@s' sleep, '!oku' read, '>gorev' new task, else keys"""
    if mu is None: mu,q=muhafiz(c,onay=onay)
    else: mu,q=mu
    mu.gorev(istek); log=[]
    for x in adim:
        try:
            if x[0]==":": mu.sor("yaz",metin=x[1:])
            elif x[0]=="=": mu.sor("doldur",b=":1",p=f"/{x[1]}",metin=x[2:])
            elif x[0]=="#": mu.sor("bas",b=":1",p=f"/{x[1:]}")
            elif x[0]=="@": time.sleep(float(x[1:]))
            elif x=="!oku": mu.sor("oku",pid=1,menu=False)
            elif x==">gorev": mu.gorev(None); mu.gorev(istek)
            elif x=="one": mu.sor("one_al",id="{w}")
            else: mu.sor("tus",tus=x.split("+"))
            log.append("ok")
        except (Hata,Red) as e: log.append(f"{type(e).__name__}: {str(e)[:110]}")
    return log,q,c
def yaz(ad,r):
    log,q,c=r; print("##",ad); print("   confirmed with real content:",c.onay_an or "NOTHING"); print("   questions:",[x[:330] for x in q]); print("   steps:",log)
