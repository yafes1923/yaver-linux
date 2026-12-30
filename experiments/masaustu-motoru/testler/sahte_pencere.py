#!/usr/bin/python3
"""Onay penceresinin yerine geçen süreç: YALNIZ SINAMA. Ekrana bir şey çizmez; yanıtını sınama kodunun yazdığı dosyadan alır. sahte_pencere.py KAYIT"""
import json, os, select, sys, time
from pathlib import Path
K = Path(sys.argv[1]); l = sys.stdin.buffer.readline().rstrip(b"\n"); q = json.loads(l); h = 0xCBF29CE484222325
for x in l: h = ((h ^ x) * 0x100000001B3) & (1 << 64) - 1
ort = {"no": q["no"], "ozet": f"{h:016x}"}; yolla = lambda d: print(json.dumps(d), flush=True)
Path(f"{K}.soru").write_text(l.decode()); kip = Path(f"{K}.kip").read_text() if Path(f"{K}.kip").exists() else ""
w = {"id": "{onay}", "sinif": "", "baslik": "", "pid": os.getpid(), "x": 50, "y": 50, "en": 700, "boy": 300, "kucuk": False, "burada": True, "normal": True, "acilan": False, "kipli": False}
ust = {**w, "id": "{ust}", "pid": 1, "x": 100, "y": 100, "en": 50, "boy": 50}
Path(f"{K}.pencere").write_text(json.dumps({"ortulu": [w, ust], "alta": [w, {**ust, "x": 5000}], "kucuk": [{**w, "kucuk": True}], "yok": [], "boyu_baska": [{**w, "boy": 100}], "baskasi": [{**w, "pid": 1}]}.get(kip, [w])))
gor = {"gorundu": True, **ort, "tam": kip != "sigmadi", "en": 700, "boy": 300, "evet": [1, 1, 1, 1], "hayir": [2, 2, 1, 1], "kapat": [3, 3, 1, 1]}
if kip == "coktu": os._exit(1)
if kip == "cop": sys.stdout.write("evet\n{\n"); sys.stdout.flush(); time.sleep(1); sys.exit()
if kip == "dizi": sys.stdout.write('[true]\n'); sys.stdout.flush(); time.sleep(1); sys.exit()
if kip == "uzun": sys.stdout.write("x" * 600000); sys.stdout.flush(); time.sleep(1); sys.exit()
if kip == "gorunmeden": yolla({"yanit": True, **ort}); time.sleep(1); sys.exit()
if kip == "ozetsiz": yolla(gor); yolla({"yanit": True, **ort, "ozet": "0" * 16}); time.sleep(1); sys.exit()
if kip == "gorundu_evet": yolla({**gor, "gorundu": "evet"}); yolla({"yanit": True, **ort}); time.sleep(1); sys.exit()
yolla(gor)
Y = Path(f"{K}.yanit")
while True:
    if select.select([0], [], [], .01)[0]: break  # Muhafız hattı kapattı
    if Y.exists():
        d = json.loads(Y.read_text()); Y.unlink()
        if d == "ol": os._exit(1)
        yolla({**ort, "neden": "evet" if d.get("yanit") is True else "hayır", **d})
        if d.get("yanit") is not True: break
