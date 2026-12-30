"""Yalıtılmış oturumda programların erişilebilirlik ağacını ve ne kadar sürede okunduğunu yazar. kesif.py KOMUT;KOMUT…"""
import json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from yk import dbus as D
A, P, K, E = "org.a11y.atspi.Accessible", "org.freedesktop.DBus.Properties", "org.a11y.atspi.Component", "org.a11y.atspi.Action"
o = D.oturum(); o.cok([("org.a11y.Bus", "/org/a11y/bus", P, "Set", "ssv", ("org.a11y.Status", "IsEnabled", D.V("b", True)))]); y = D.erisilebilirlik(o)
cik = Path(os.environ["LAB_CIKTI"])
def pid(ad): return y.sor("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetConnectionUnixProcessID", "s", ad)[0]
def agac(kok, dosya):
    t = time.monotonic(); kat = [(*c, 0) for c in (y.cok([(*kok, A, "GetChildren")])[0] or [[]])[0]]; n = tur = 0; sat = []
    while kat and n < 1500:
        simdi, kat = kat[:120], kat[120:]; tur += 1; n += len(simdi)
        r = y.cok([s for b, p, _ in simdi for s in ((b, p, A, "GetRoleName"), (b, p, A, "GetState"), (b, p, P, "Get", "ss", (A, "Name")), (b, p, K, "GetExtents", "u", (1,)), (b, p, E, "GetActions"))])
        ac = []
        for i, (b, p, d) in enumerate(simdi):
            rol, dur, ad, kut, ey = r[5 * i:5 * i + 5]; dur = dur[0][0] | dur[0][1] << 32 if dur else 0; g = bool(dur >> 25 & 1)
            rol = rol[0] if rol else "?"; ad = ad[0] if ad else ""
            sat.append(f"{'  ' * d}{rol} {ad[:70]!r} {kut[0] if kut else '-'} {'G' if g else 'gizli'}{' S' if dur >> 23 & 1 else ''}{' C' if dur >> 4 & 1 else ''}{' E' if dur >> 7 & 1 else ''}{' O' if dur >> 12 & 1 else ''} {[x[0] for x in ey[0]] if ey else ''} {p[-14:]}")
            if (g or d == 0) and rol not in ("label", "static") : ac.append((b, p, d))
        s = y.cok([(b, p, P, "Get", "ss", (A, "ChildCount")) for b, p, d in ac]); ac = [a for a, c in zip(ac, s) if c and 0 < c[0] <= 300]
        for (b, p, d), c in zip(ac, y.cok([(b, p, A, "GetChildren") for b, p, d in ac])): kat += [(*x, d + 1) for x in (c or [[]])[0]]
    (cik / dosya).write_text("\n".join(sat)); return n, tur, round(time.monotonic() - t, 3)
for k in sys.argv[1].split(";"):
    p = subprocess.Popen(k.split(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True); t = time.monotonic(); kok = None
    while time.monotonic() - t < 25 and kok is None:
        for c in (y.cok([("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root", A, "GetChildren")])[0] or [[]])[0]:
            if pid(c[0]) == p.pid: kok = c
        time.sleep(.1)
    time.sleep(3); ad = k.split()[0]
    if kok:
        for i in range(3): print(ad, agac(kok, f"{ad}.txt"), flush=True)
        print("  cache", [len((x or [[]])[0]) for x in y.cok([(kok[0], "/org/a11y/atspi/cache", "org.a11y.atspi.Cache", "GetItems")])], flush=True)
    else: print(ad, "ağaçta yok", flush=True)
    p.terminate()
print("bellek", [l.split()[1] for l in open("/proc/self/status") if l.startswith(("VmRSS", "RssAnon"))])
