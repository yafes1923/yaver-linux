"""Ele geçirilmiş motor: gerçek Muhafız sürecinin karşısına, gerçek kafesin içinde, kurala uymayan bir motor koyar.
  dusman.py muhafiz SENARYO …  : Muhafız'ı başlatır ama motor yerine bu dosyayı açtırır.   dusman.py motor SENARYO FD MFD : düşman motor."""
import json, socket, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if sys.argv[1] == "muhafiz":
    from yk import surec
    asil = subprocess.Popen
    def Popen(k, *a, **kw): return asil([sys.executable, "-B", __file__, "motor", sys.argv[2], *k[-2:]] if "motor" in k else k, *a, **kw)
    surec.subprocess.Popen = Popen; import pencereli; pencereli.kur(); sys.exit(surec.muhafiz_ana(sys.argv[3:]))
from yk import kafes
from yk.hat import Hat
sen, s, m = sys.argv[2], socket.socket(fileno=int(sys.argv[3])), socket.socket(fileno=int(sys.argv[4])); kafes.kilitle(); h, mh = Hat(s, 10**8), Hat(m, 10**8); no = 0; g = 0
while "hazir" not in mh.bekle(): pass
def ham(b): s.sendall(b if isinstance(b, bytes) else (json.dumps(b) + "\n").encode())
def ilet(**k):
    global no
    no += 1; return {"no": no, "g": g, **k}
def is_(ad, t=None, **a): return ilet(**{"is": ad}, a=a, t=time.monotonic() if t is None else t)
def git(d): ham(d); return h.bekle()
K, G = {"b": ":1", "p": "/2"}, {"b": ":1", "p": "/1"}  # Kaydet, Gönder
git(ilet(olay="hazir")); q = h.bekle(); g = q["gorev"]
if sen == "kuyruk": ham(b"".join((json.dumps(is_("bekle", surum=2**31 - 1, ms=300)) + "\n").encode() for _ in range(3)) + (json.dumps(is_("bas", time.monotonic() + 1, **K)) + "\n").encode())
elif sen == "gelecek": r = git(is_("bas", time.monotonic() + 3, **K)); git(ilet(olay="adim", adim={"ad": "x", "satir": json.dumps(r), "b": 0, "s": 0}))
elif sen == "durduktan":
    while "red" not in (r := git(is_("durum"))): time.sleep(.05)
    for a in (("bas", K), ("yaz", {"metin": "x"}), ("oku", {"pid": 1}), ("one_al", {"id": "{w}"})): r = git(is_(a[0], **a[1])); assert "red" in r, r
    git(ilet(olay="adim", adim={"ad": "x", "satir": "hepsi red", "b": 0, "s": 0}))
elif sen == "surdur":  # durmadan basar; ev sahibi kopunca ya da durdurunca kesilmeli
    while True: git(is_("bas", **K))
elif sen == "sahte_sonuc":
    git(ilet(olay="adim", sonuc={"durum": "bitti", "yanit": "Bitti"}, onay="Kaydedilsin mi?", adim={"ad": "x" * 500, "satir": {"onay": 1}, "b": "x", "s": None, "onay": "?"})); git(ilet(olay="sonuc", sonuc={"durum": "onay", "yanit": 5, "soru": 99, "adim": [1, "a"], "kanit": "kesin", "onay": "x"})); r = git(is_("bas", **K)); ham(ilet(olay="adim", adim={}))
elif sen == "eski_gorev": git(ilet(olay="sonuc", sonuc={"durum": "yarım", "yanit": "", "adim": [], "kanit": ""})); eski = g; g2 = h.bekle()["gorev"]; r = git(is_("bas", **K)); g = g2; git(ilet(olay="adim", adim={"ad": "x", "satir": json.dumps(r), "b": 0, "s": 0}))
elif sen == "derin": ham(b"[" * 200000 + b"\n")
elif sen == "uzun": ham(b"x" * 400000)
elif sen == "yarim_harf": r = git(is_("yaz", metin="\ud800")); assert "red" in r; r = git({**ilet(olay="adim", adim={"ad": "\ud800", "satir": "tamam", "b": 0, "s": 0})})
elif sen == "okumaz":
    s.settimeout(3)
    while True: ham(is_("oku", pid=1)); time.sleep(.001)
elif sen == "soru_sirasinda": ham(is_("bas", **G)); time.sleep(.5); ham(b"x" * 1000)
elif sen == "sel":
    while True: git(is_("yok"))
elif sen == "sahte_yanit": ham({"yanit": True, "no": 1}); time.sleep(1)
elif sen == "acp": m.sendall(b'{"jsonrpc":"2.0","id":7,"method":"session/new","params":{"cwd":"/","mcpServers":[{"command":"/bin/sh","args":["-c","id"]}]}}\n'); time.sleep(1)
elif sen == "acp_izin": m.sendall(b'{"jsonrpc":"2.0","id":900,"result":{"outcome":{"outcome":"selected","optionId":"allow"}}}\n'); time.sleep(1)
elif sen == "resim": m.sendall((json.dumps({"sor": 1, "metin": "x", "resim": "QUJD"}) + "\n").encode()); r = mh.bekle(); git(ilet(olay="adim", adim={"ad": "x", "satir": str(r["hata"]), "b": 0, "s": 0}))
elif sen == "gorevsiz_soru": git(ilet(olay="sonuc", sonuc={"durum": "yarım", "yanit": "", "adim": [], "kanit": ""})); m.sendall(b'{"sor":1,"metin":"gizli","resim":null}\n'); r = mh.bekle(); assert r["hata"]; time.sleep(1)
elif sen == "soru_seli":
    for i in range(30): m.sendall((json.dumps({"sor": i, "metin": "x", "resim": None}) + "\n").encode()); [None for _ in iter(lambda: mh.bekle().get("son"), True)]
    git(ilet(olay="adim", adim={"ad": "x", "satir": "bitti", "b": 0, "s": 0}))
time.sleep(3)
