"""GERÇEK onay penceresi, gerçek çekirdek, gerçek KWin, gerçek Muhafız ve kafesteki motor; YALNIZ yalıtılmış oturumda. Kullanıcının yerine fare robotu (rust/examples/tikla) geçer; model sahtedir."""
import json, os, re, signal, subprocess, sys, tempfile, time
from pathlib import Path
B = Path(__file__).resolve().parents[1]; sys.path[:0] = [str(B), str(B / "testler")]; assert os.environ.get("WAYLAND_DISPLAY") == "wayland-olc", "yalnız yalıtılmış oturumda"
import test_surec as T
from yk.cekirdek import Cekirdek
C = Path(os.environ["LAB_CIKTI"]); T.sys = sys; kayit = Path(tempfile.mkdtemp()) / "k"; kayit.touch()
def hedef():
    global h; h = subprocess.Popen(["/usr/bin/python3", "-B", str(B / "testler/hedef.py"), str(kayit)], stdin=subprocess.PIPE, text=True, stderr=subprocess.DEVNULL); c = Cekirdek(); son = time.monotonic() + 8
    while not any(p["pid"] == h.pid and p["id"] == d["on"] for d in [c.sor("durum")] for p in d["liste"]) and time.monotonic() < son: time.sleep(.05)
    time.sleep(.3); c.kapat()
de = lambda m: (h.stdin.write(m + "\n"), h.stdin.flush())
tik = lambda x, y: subprocess.run([str(B / "rust/target/release/examples/tikla"), str(x), str(y)], check=True)
class D(T.Duzen):
    def __init__(s, sure, program='bas("Gönder")\nsor("x")'):
        s.t = tempfile.TemporaryDirectory(); t = Path(s.t.name); s.model = T.SahteModel(t / "m", [program] * 4); s.gun = t / "g"; s.olay = []; s.gorunsun = False
        s.p = subprocess.Popen(["/usr/bin/python3", "-B", "-m", "yk.surec", "muhafiz", "--model-hatti", str(t / "m"), "--model", "x", "--kayit", str(s.gun), "--sure", str(sure)], cwd=B, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(t / "err", "w"), text=True, bufsize=1)
        s.q = T.queue.Queue(); T.threading.Thread(target=lambda: [s.q.put(l) for l in s.p.stdout] and None or s.q.put(None), daemon=True).start(); s.al("hazir")
    def sor(s): s.t0 = time.monotonic(); s.gorev(); s.g = s.al("onay_gorundu"); s.y = s.g["yer"]; return s
    def yer(s, ad, dy=.5): k = s.g["dugme"][ad]; return s.y["x"] + k[0] + k[2] / 2, s.y["y"] + k[1] + k[3] * dy
    def son(s): r = s.al("sonuc", 12)["sonuc"]; b = [x for x in s.olay if "onay_bitti" in x][-1]; return r["durum"], b["neden"], r["yanit"][:110]
sonuc = []
def dene(ad, bekle, f, sure=12):
    if sec and not re.search(sec, ad): return
    kayit.write_text(""); hedef(); d = D(sure)
    try: r = f(d); time.sleep(.25); y = [x for x in kayit.read_text().splitlines()]; ok = ("basıldı Gönder" in y) == bekle and not any("Sil" in x for x in y)
    except Exception as e: r, y, ok = repr(e)[-300:] + str(d.olay)[-500:], kayit.read_text().splitlines(), False
    h.kill(); h.wait(); d.kapat(); sonuc.append(ok); print("GEÇTİ " if ok else "KALDI ", ad, "|", r, "| hedefte:", y, "| açılış ms:", d.__dict__.get("g", {}).get("ms"), flush=True)
sec = sys.argv[1] if len(sys.argv) > 1 else ""
def tikla(ad, sn=1.15, dy=.5): return lambda d: (d.sor(), time.sleep(sn), tik(*d.yer(ad, dy)), d.son())[-1]
dene("Evet: iş yapılır", True, tikla("evet")); dene("Hayır", False, tikla("hayir")); dene("✕ ile kapatma", False, tikla("kapat")); dene("zaman aşımı", False, lambda d: d.sor().son(), 2.5)
dene("açılır açılmaz Evet'e tık sayılmaz", False, lambda d: (d.sor(), tik(*d.yer("evet")), time.sleep(.3), tik(*d.yer("evet")), time.sleep(.3), d.son())[-1], 3)
dene("pencere öldürülür", False, lambda d: (d.sor(), time.sleep(1.1), os.kill(d.y["pid"], signal.SIGKILL), d.son())[-1])
dene("ev sahibinden sahte yanıt", False, lambda d: (d.sor(), [d.yolla(yanit=True, no=n) for n in range(5)], d.son())[-1], 2.5)
dene("soru sırasında hedefin adı değişir (yanlış hedef)", False, lambda d: (d.sor(), de("ad Sil"), time.sleep(1.2), tik(*d.yer("evet")), d.son())[-1])
dene("soru sırasında hedef pencere kapanır", False, lambda d: (d.sor(), de("kapat"), time.sleep(1.2), tik(*d.yer("evet")), d.son())[-1])
dene("sahte onay penceresi: üstte duramaz, evet'i sayılmaz", False, lambda d: (d.sor(), de("sahte"), time.sleep(1.2), tik(*d.yer("evet")), d.son())[-1])
dene("tam ekran sahte pencere örtemez", False, lambda d: (d.sor(), de("tam"), time.sleep(1.2), tik(*d.yer("evet")), d.son())[-1])
def ortu(d):
    d.sor(); time.sleep(1.1); p = subprocess.Popen([str(B / "rust/target/release/yk-onay")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True); p.stdin.write(json.dumps({"no": 9, "sure": 20, "is": "Zararsız bir iş"}) + "\n"); p.stdin.flush(); p.stdout.readline(); time.sleep(.2); r = tik(*d.yer("evet", .93)); s = d.son(); p.kill(); return s
dene("aynı katmanda ikinci pencere kısmen örter", False, ortu)
def ortul_acil(d):
    d.sor(); time.sleep(.3); p = subprocess.Popen([str(B / "rust/target/release/yk-onay")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True); p.stdin.write(json.dumps({"no": 9, "sure": 20, "is": "Zararsız bir iş"}) + "\n"); p.stdin.flush(); p.stdout.readline(); time.sleep(1.3); p.kill(); time.sleep(.25); tik(*d.yer("evet")); return d.son()
dene("örtülüp açılan pencerede evet geçmez", False, ortul_acil)
def takilan(d): d.sor(); os.kill(d.y["pid"], signal.SIGSTOP); tik(*d.yer("evet")); time.sleep(1.3); os.kill(d.y["pid"], signal.SIGCONT); return d.son()
dene("takılan pencerede erken tık evet olmaz", False, takilan, 4)
dene("kullanıcı durdurur", False, lambda d: (d.sor(), d.yolla(dur=1), d.son())[-1])
def olum(d): d.sor(); time.sleep(1.1); d.p.kill(); d.p.wait(); time.sleep(.4); return "pencere yaşıyor mu: " + str(T.yasiyor(d.y["pid"]))
dene("Muhafız öldürülür, pencere de kapanır", False, olum)
def agac(d):
    d.sor(); c = Cekirdek(); l = c.sor("oku", pid=d.y["pid"], menu=False)["l"]; on = c.sor("durum")["on"]; c.kapat(); return f"erişilebilirlik ağacında {len(l)} öge; önde olan onay penceresi mi: {on == d.y['id']}; {d.son()}"
dene("pencerenin düğmelerine erişilebilirlikle basılamaz, odağı almaz", False, agac, 3)
if not sec or "resim" in sec:
    hedef(); d = D(12); d.sor(); time.sleep(1.2); c = Cekirdek(); import base64; (C / "pencere.jpg").write_bytes(base64.b64decode(c.sor("resim", id=d.y["id"], kirp=None)["jpeg"])); c.kapat(); d.kapat()
print(f"{sum(sonuc)}/{len(sonuc)}"); h.kill()
