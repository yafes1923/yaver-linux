#!/usr/bin/python3
"""Çekirdeğin yerine geçen süreç: masaüstüne dokunmaz, yaptığı işleri SAHTE_KAYIT dosyasına yazar."""
import ctypes, json, os, sys, time
ctypes.CDLL(None).prctl(1, 9, 0, 0, 0)
G = 1 << 8 | 1 << 25 | 1 << 30; K = os.environ["SAHTE_KAYIT"]
w = dict(id="{w}", sinif="org.kde.kate", baslik="Deneme", pid=1, x=0, y=0, en=800, boy=600, kucuk=False, normal=True, acilan=False, kipli=False)
l = [[":1", "/0", 23, G, "Deneme", [0, 0, 800, 600], -1, 0, None, "", False], [":1", "/1", 43, G, "Gönder", [10, 10, 80, 30], 0, 1, None, "", False], [":1", "/2", 43, G, "Kaydet", [10, 50, 80, 30], 0, 1, None, "", False], [":1", "/3", 61, G | 1 << 7 | 1 << 12, "Ad", [10, 90, 80, 30], 0, 1, "", "", False]]
open(K, "a").write(f"pid {os.getpid()}\n")
for s in sys.stdin:
    q = json.loads(s); i = q["is"]; y = True
    if i in ("durum", "bekle"):
        try: ek = [x for x in json.load(open(K + ".pencere")) if x["pid"] == 1 or b"sahte_pencere" in open(f"/proc/{x['pid']}/cmdline", "rb").read()]  # kapanan pencere listeden düşer
        except (OSError, ValueError): ek = []
        y = {"on": "{w}", "surum": 1, "liste": [w, *(ek if any(x["pid"] != 1 for x in ek) or len(ek) == 1 and ek[0]["id"] == "{onay}" else [])]}
    elif i == "oku": y = {"l": l, "tam": True}
    elif i == "tek": y = [x for x in l if x[1] == q["p"]]
    elif i == "metin": y = next(x for x in l if x[1] == q["p"])[8]
    elif i != "ac":
        if i == "yaz":
            for h in q["metin"]:  # gerçek çekirdek gibi parça parça: ortasında ölürse kalanı yazılmaz
                open(K, "a").write(f"harf {h}\n"); time.sleep(float(os.environ.get("SAHTE_YAVAS", "0")))
            l[3][8] = q["metin"]
        else: open(K, "a").write(f"{i} {q.get('ad') or q.get('tus') or ''}\n")
    print(json.dumps({"ms": 0, "no": q["no"], "tamam": y}), flush=True)
