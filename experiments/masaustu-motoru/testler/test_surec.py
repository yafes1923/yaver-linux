"""Gerçek süreçlerle: Muhafız + kafesteki motor + sahte çekirdek + sahte model. Masaüstüne dokunmaz."""
import json, os, queue, signal, socket, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
B = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(B))
from yk.defter import denetle
class SahteModel:
    """agy yerine: her soruya sıradaki programı yollar"""
    def __init__(s, yol, programlar):
        s.y = list(programlar); s.s = socket.socket(socket.AF_UNIX); s.s.bind(str(yol)); s.s.listen(1); s.red = []; s.gelen = []; s.arac = False; threading.Thread(target=s.don, daemon=True).start()
    def don(s):
        try: c, _ = s.s.accept()
        except OSError: return
        yolla = lambda d: c.sendall((json.dumps(d) + "\n").encode())
        for l in c.makefile("rb"):
            d = json.loads(l); m = d.get("method"); s.gelen.append(d)
            if m is None: s.red.append(d); continue
            if "id" not in d: continue
            if m == "session/prompt":
                yolla({"id": 900, "method": "session/request_permission", "params": {}})  # modelin kendi aracı: motor hep reddetmeli
                if s.arac: yolla({"method": "session/update", "params": {"sessionId": "o", "update": {"sessionUpdate": "tool_call", "title": "run_command"}}})
                yolla({"method": "session/update", "params": {"sessionId": "o", "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": (s.y.pop(0) if s.y else 'sor("son")') + "\n"}}}})
            yolla({"id": d["id"], "result": {"sessionId": "o"}})
class Duzen:
    def __init__(s, *programlar, sure=60, yavas=0, yasak=None, dusman=None, program="testler/pencereli.py", **ort):
        s.t = tempfile.TemporaryDirectory(); t = Path(s.t.name); s.kayit = t / "yapilan"; s.kayit.touch(); s.model = SahteModel(t / "m", programlar); s.gun = t / "gunluk"
        s.p = subprocess.Popen([sys.executable, "-B", *(["testler/dusman.py", "muhafiz", dusman] if dusman else [program]), "--model-hatti", str(t / "m"), "--model", "x", "--kayit", str(s.gun), "--sure", str(sure)] + (["--yasak", str(yasak)] if yasak else []), cwd=B, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(t / "err", "w"), text=True, bufsize=1,
                             env={**os.environ, "YK_IKILI": str(B / "testler/sahte_cekirdek.py"), "SAHTE_KAYIT": str(s.kayit), "SAHTE_YAVAS": str(yavas), **ort})
        s.olay = []; s.gorunsun = not dusman; s.q = queue.Queue(); threading.Thread(target=lambda: [s.q.put(l) for l in s.p.stdout] and None or s.q.put(None), daemon=True).start(); s.al("hazir")
    def yolla(s, **k): s.p.stdin.write(json.dumps(k) + "\n"); s.p.stdin.flush()
    def yanitla(s, **k): p = Path(f"{s.kayit}.yanit"); g = Path(f"{p}.g"); g.write_text(json.dumps(k)); g.rename(p); [time.sleep(.01) for _ in range(100) if p.exists()]  # sahte pencereye
    def al(s, ne, sn=15):
        son = time.monotonic() + sn
        while True:
            try: l = s.q.get(timeout=max(.01, son - time.monotonic()))
            except queue.Empty: raise TimeoutError(ne) from None
            if l is None: s.q.put(None); raise EOFError((Path(s.t.name) / "err").read_text()[-1500:])
            d = json.loads(l); s.olay.append(d)
            if ne in d: return s.al("onay_gorundu") and d if ne == "onay" and s.gorunsun else d
    def gorev(s, metin="iş"): s.yolla(gorev="g", metin=metin)
    @property
    def yapilan(s): return [x for x in s.kayit.read_text().splitlines() if not x.startswith("pid")]
    def cekirdek_pid(s): return int(s.kayit.read_text().split()[1])
    def motor_pid(s): return next(int(x) for x in Path(f"/proc/{s.p.pid}/task/{s.p.pid}/children").read_text().split() if b"motor\0" in Path(f"/proc/{x}/cmdline").read_bytes())
    def kapat(s):
        if s.p.poll() is None: s.p.kill()
        s.p.wait(); s.p.stdin.close(); s.model.s.close(); s.t.cleanup()
def yasiyor(pid):
    try: return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in "ZX"
    except OSError: return False
class Surecler(unittest.TestCase):
    def duzen(s, *a, **k): d = Duzen(*a, **k); s.addCleanup(d.kapat); return d
    def test_onay_evet_ve_hayir(s):
        d = s.duzen('bas("Gönder")\nsor("x")', 'bas("Gönder")\nsor("x")'); d.gorev(); q = d.al("onay"); s.assertIn("Gönder", q["onay"]); s.assertEqual(d.yapilan, []); d.yanitla(yanit=True, no=q["no"]); s.assertEqual(d.al("sonuc")["sonuc"]["durum"], "sordu"); s.assertEqual(d.yapilan, ["bas Gönder"])
        d.gorev(); q = d.al("onay"); d.yanitla(yanit=False, no=q["no"]); s.assertEqual(d.al("sonuc")["sonuc"]["durum"], "reddedildi"); s.assertEqual(d.yapilan, ["bas Gönder"])
    def test_yalniz_gercek_true(s):
        for y in (1, "evet", "true", {"izin": True}, [True], None):
            d = s.duzen('bas("Gönder")'); d.gorev(); q = d.al("onay"); d.yanitla(yanit=y, no=q["no"]); s.assertEqual(d.al("sonuc")["sonuc"]["durum"], "reddedildi", y); s.assertEqual(d.yapilan, [], y)
    def test_eski_sorunun_yaniti_gecmez(s):
        for fark in (-1, 1, None, "1", True):
            d = s.duzen('bas("Gönder")'); d.gorev(); q = d.al("onay"); d.yanitla(yanit=True, no=q["no"] + fark if type(fark) is int else fark); s.assertEqual(d.al("sonuc")["sonuc"]["durum"], "reddedildi", fark); s.assertEqual(d.yapilan, [], fark)
    def test_onceden_yollanan_evet_sayilmaz(s):
        d = s.duzen('bas("Gönder")', sure=1); d.yanitla(yanit=True, no=2); d.gorev(); d.al("onay"); s.assertEqual(d.al("sonuc")["sonuc"]["durum"], "reddedildi"); s.assertEqual(d.yapilan, [])
    def test_zaman_asimi(s):
        d = s.duzen('bas("Gönder")', sure=1); d.gorev(); q = d.al("onay"); r = d.al("sonuc")["sonuc"]; s.assertEqual(r["durum"], "reddedildi"); d.yanitla(yanit=True, no=q["no"]); time.sleep(.4); s.assertEqual(d.yapilan, [])  # geç gelen evet
    def test_ev_sahibi_koparsa(s):
        d = s.duzen('bas("Gönder")'); d.gorev(); d.al("onay"); ck, mo = d.cekirdek_pid(), d.motor_pid(); d.p.stdin.close(); d.p.wait(8); time.sleep(.2); s.assertEqual(d.yapilan, []); s.assertFalse(yasiyor(ck)); s.assertFalse(yasiyor(mo)); d.p.stdin = open(os.devnull, "w")
    def test_muhafiz_oldurulurse(s):
        d = s.duzen('bas("Gönder")'); d.gorev(); d.al("onay"); ck, mo = d.cekirdek_pid(), d.motor_pid(); d.p.kill(); d.p.wait(); time.sleep(.3); s.assertEqual(d.yapilan, []); s.assertFalse(yasiyor(ck)); s.assertFalse(yasiyor(mo))
    def test_yazi_ortasinda_muhafiz_oldurulurse(s):
        d = s.duzen('yaz("abcdefghijklmnopqrst")', yavas=.1); d.gorev()
        while len(d.yapilan) < 3: time.sleep(.02)
        d.p.kill(); d.p.wait(); n = len(d.yapilan); time.sleep(.6); s.assertLessEqual(len(d.yapilan), n + 1); s.assertLess(n, 15)
    def test_onay_beklerken_motor_oldurulurse(s):
        d = s.duzen('bas("Gönder")'); d.gorev(); q = d.al("onay"); os.kill(d.motor_pid(), signal.SIGKILL); d.al("onay_bitti"); d.p.wait(8); s.assertEqual(d.yapilan, [])
    def test_durdurulup_surdurulen_muhafiz(s):
        d = s.duzen('bas("Gönder")', sure=1); d.gorev(); q = d.al("onay"); d.p.send_signal(signal.SIGSTOP); d.yanitla(yanit=True, no=q["no"]); time.sleep(2.5); d.p.send_signal(signal.SIGCONT); r = d.al("sonuc")["sonuc"]; s.assertEqual((r["durum"], d.yapilan), ("reddedildi", []))
    def test_kullanici_durdurur(s):
        d = s.duzen('bas("Gönder")'); d.gorev(); d.al("onay"); d.yolla(dur=1); s.assertIn("durdurdu", d.al("sonuc")["sonuc"]["yanit"]); s.assertEqual(d.yapilan, [])
    def test_gorev_yokken_is_yok(s):
        d = s.duzen(); s.assertEqual(d.yapilan, [])
    def test_gunluk(s):
        d = s.duzen('doldur("Ad", "cok gizli metin")\nbas("Kaydet")\nbas("Gönder")'); d.gorev("ozel istek"); q = d.al("onay"); d.yanitla(yanit=False, no=q["no"]); d.al("sonuc"); d.yolla(kapat=1); d.p.wait(8); t = (d.gun / "islem.jsonl").read_text()
        for x in ("görev açıldı", "yapıldı", "soruldu", "red", "görev kapandı"): s.assertIn(f'"tur": "{x}"', t)
        s.assertNotIn("cok gizli", t); s.assertNotIn("ozel istek", t); s.assertTrue(denetle(d.gun / "islem.jsonl")[0]); s.assertEqual((d.gun / "islem.jsonl").stat().st_mode & 0o777, 0o600)
        l = t.splitlines(); (d.gun / "x").write_text("\n".join(l[:2] + l[3:])); s.assertFalse(denetle(d.gun / "x")[0]); (d.gun / "x").write_text(t.replace("Kaydet", "Kaydel").replace('"tur": "red"', '"tur": "yapıldı"')); s.assertFalse(denetle(d.gun / "x")[0])
    def test_yasak_listesi(s):
        t = tempfile.mkdtemp(); y = Path(t, "y"); y.write_text("# not\nKaydet\n"); d = s.duzen('bas("Kaydet")', yasak=y); d.gorev(); s.assertIn("yasak listesinde", d.al("sonuc")["sonuc"]["yanit"]); s.assertEqual(d.yapilan, [])
        d = s.duzen('bas("Kaydet")', yasak=Path(t, "yok")); d.gorev(); s.assertIn("okunamadı", d.al("sonuc")["sonuc"]["yanit"]); s.assertEqual(d.yapilan, [])
    def test_modelin_kendi_araci_reddedilir(s):
        d = s.duzen('sor("x")'); d.gorev(); d.al("sonuc"); s.assertTrue(any(x["result"]["outcome"]["outcome"] == "cancelled" for x in d.model.red))
class OnayPenceresi(unittest.TestCase):
    """Y7: evet yalnız Muhafız'ın kendi açtığı, ekranda ve üstü açık duran pencereden gelir."""
    duzen = Surecler.duzen
    def soru(s, kip="", **k): d = s.duzen('bas("Gönder")', **k); Path(f"{d.kayit}.kip").write_text(kip); d.gorunsun = False; d.gorev(); return d, d.al("onay")
    def red(s, d, kip): r = d.al("sonuc")["sonuc"]; s.assertEqual((r["durum"], d.yapilan), ("reddedildi", []), kip); b = [x for x in d.olay if "onay_bitti" in x]; s.assertEqual([x["yanit"] for x in b], [False], kip)
    def test_ev_sahibinin_yaniti_sayilmaz(s):
        d, q = s.soru(sure=1.5); d.al("onay_gorundu")
        for n in (q["no"], q["no"] + 1): d.yolla(yanit=True, no=n)
        s.red(d, "ev sahibi"); s.assertIn("ev sahibinin yanıtı sayılmadı", (d.gun / "islem.jsonl").read_text())
    def test_bozuk_ya_da_sahte_pencere(s):
        for kip in ("coktu", "cop", "dizi", "uzun", "gorunmeden", "ozetsiz", "gorundu_evet"): d, q = s.soru(kip); s.red(d, kip)
    def test_gorunmeyen_ya_da_ortulen_pencere(s):
        for kip in ("ortulu", "kucuk", "yok", "boyu_baska", "baskasi", "sigmadi"): d, q = s.soru(kip); d.al("onay_gorundu"); d.yanitla(yanit=True); s.red(d, kip)
    def test_yanda_duran_pencere_engel_degil(s): d, q = s.soru("alta"); d.al("onay_gorundu"); d.yanitla(yanit=True); d.al("sonuc"); s.assertEqual(d.yapilan, ["bas Gönder"])
    def test_kisa_sure_ortulup_acilan(s):
        d, q = s.soru(); d.al("onay_gorundu"); p = Path(f"{d.kayit}.pencere"); eski = p.read_text(); w = json.loads(eski); p.write_text(json.dumps([*w, {**w[0], "id": "{ust}", "pid": 1}])); time.sleep(.5); p.write_text(eski); d.yanitla(yanit=True); s.red(d, "örtülüp açıldı")
    def test_pencere_oldurulurse(s):
        d, q = s.soru(); y = d.al("onay_gorundu")["yer"]; os.kill(y["pid"], signal.SIGKILL); s.red(d, "öldürüldü")
    def test_pencere_acilamazsa(s):
        t = tempfile.mkdtemp(); Path(t, "p.py").write_text(f"import sys; sys.path[:0] = [{str(B)!r}]\nfrom yk import cekirdek, surec\nimport os\ncekirdek.IKILI = os.environ['YK_IKILI']\nsurec.Surec.PENCERE = ['/yok/yk-onay']\nsys.exit(surec.muhafiz_ana(sys.argv[1:]))")
        d = s.duzen('bas("Gönder")', program=str(Path(t, "p.py"))); d.gorunsun = False; d.gorev(); d.al("onay"); s.red(d, "yok")
    def test_ortamdan_ayarlanamaz(s):
        """Ürünün kendi başlatıcısı: pencerenin yerini değiştiren değişken ya da seçenek yok; pencereye yalnız dört değişken geçer."""
        from yk import pencere, surec
        s.assertIsNone(surec.Surec.PENCERE); s.assertTrue(str(pencere.IKILI).startswith(str(B))); k = (B / "yk/pencere.py").read_text(); s.assertEqual(k.count("environ"), 1); s.assertNotIn("PENCERE", "".join((B / "yk" / f).read_text() for f in ("muhafiz.py", "motor.py", "ev.py") if (B / "yk" / f).exists()))
    def test_soruda_ne_yapilacagi_yazar(s):
        d, q = s.soru(); d.al("onay_gorundu"); a = json.loads(Path(f"{d.kayit}.soru").read_text()); d.yanitla(yanit=False); d.al("sonuc")
        s.assertIn("Şu düğmeye basılacak: “Gönder”", a["is"]); s.assertIn("org.kde.kate", a["uygulama"]); s.assertEqual(a["pencere"], "“Deneme”"); s.assertIn("bildirmiyor", a["dosya"]); s.assertTrue(a["neden"]); s.assertFalse(a.get("eksik"))
    def test_gunlukte_yanit(s):
        d, q = s.soru(); d.al("onay_gorundu"); d.yanitla(yanit=False); d.al("sonuc"); t = [json.loads(x) for x in (d.gun / "islem.jsonl").read_text().splitlines()]; o = [x for x in t if x["tur"] == "onay penceresi"]; s.assertEqual([(x["evet"], x["neden"], x["gorundu"]) for x in o], [(False, "hayır", True)])
class Dusman(unittest.TestCase):
    """Ele geçirilmiş motor (testler/dusman.py): ikinci denetimin C1, C2, H3, H4 ve M7 bulguları."""
    def duzen(s, sen, **k): d = Duzen(dusman=sen, **k); s.addCleanup(d.kapat); d.gorev(); return d
    def kapanir(s, sen, sn=12, **k): d = s.duzen(sen, **k); s.assertEqual(d.p.wait(sn), 4, sen); s.assertEqual(d.yapilan, [], sen); s.assertFalse(yasiyor(d.cekirdek_pid())); return d
    def test_kuyruga_dizilen_is_yurumez(s): s.kapanir("kuyruk")
    def test_gelecek_tarihli_istek(s): d = s.duzen("gelecek"); s.assertIn("bekletilmiş", json.loads(d.al("adim")["adim"]["satir"])["red"]); s.assertEqual(d.yapilan, [])
    def test_durdurduktan_sonra_hicbir_is(s): d = s.duzen("durduktan"); time.sleep(.3); d.yolla(dur=1); s.assertEqual(d.al("adim")["adim"]["satir"], "hepsi red"); s.assertEqual(d.yapilan, [])
    def test_durdur_ve_kopma_arka_arkaya_isleri_keser(s):
        d = s.duzen("surdur")
        while len(d.yapilan) < 5: time.sleep(.01)
        d.yolla(dur=1); time.sleep(.25); n = len(d.yapilan); time.sleep(.8); s.assertEqual(len(d.yapilan), n)
        d = s.duzen("surdur")
        while len(d.yapilan) < 5: time.sleep(.01)
        d.p.stdin.close(); time.sleep(.25); n = len(d.yapilan); d.p.wait(8); time.sleep(.3); s.assertEqual(len(d.yapilan), n); d.p.stdin = open(os.devnull, "w")
    def test_sahte_sonuc_ve_soru(s):
        d = s.duzen("sahte_sonuc"); a = d.al("adim"); s.assertEqual(set(a), {"adim"}); s.assertEqual(a["adim"], {"ad": "x" * 20, "satir": "", "b": 0, "s": 0}); r = d.al("sonuc"); s.assertEqual((r["sonuc"]["durum"], r["sonuc"]["yanit"], r["sonuc"]["soru"], r["sonuc"]["kanit"]), ("hata", "", 0, "")); s.assertNotIn("onay", r); s.assertEqual(d.p.wait(8), 4); s.assertEqual(d.yapilan, [])
    def test_eski_gorevin_istegi(s): d = s.duzen("eski_gorev"); d.al("sonuc"); d.gorev("ikinci"); s.assertIn("açık göreve ait değil", json.loads(d.al("adim")["adim"]["satir"])["red"]); s.assertEqual(d.yapilan, [])
    def test_bozuk_iletiler(s):
        for x in ("derin", "uzun", "soru_sirasinda", "sel", "sahte_yanit"): s.kapanir(x)
        d = s.duzen("yarim_harf"); s.assertEqual(d.al("adim")["adim"]["satir"], "tamam"); s.assertEqual(d.yapilan, [])
    def test_okumayan_motor_muhafizi_tutamaz(s): d = s.duzen("okumaz"); d.p.wait(15); s.assertEqual(d.yapilan, [])
    def test_model_hattina_cikis_yok(s):
        for x in ("acp", "acp_izin"):
            d = s.duzen(x); d.p.wait(15); s.assertFalse([m for m in d.model.gelen if (m.get("params") or {}).get("mcpServers") or "selected" in json.dumps(m)], x); s.assertLessEqual({m.get("method") for m in d.model.gelen}, {"initialize", "session/new", "session/set_model", "session/cancel", None})
        d = s.duzen("resim"); s.assertIn("Muhafız'ın verdiği", d.al("adim")["adim"]["satir"]); d = s.duzen("gorevsiz_soru"); d.al("sonuc"); time.sleep(.5); s.assertNotIn("gizli", json.dumps(d.model.gelen)); d = s.duzen("soru_seli"); d.al("adim"); s.assertLessEqual(sum(m.get("method") == "session/prompt" for m in d.model.gelen), 20)
    def test_modelin_araci_kesilir(s):
        d = Duzen('bas("Kaydet")', 'bas("Kaydet")', 'bas("Kaydet")'); s.addCleanup(d.kapat); d.model.arac = True; d.gorev(); r = d.al("sonuc"); s.assertGreater(r["arac_reddi"], 0); s.assertEqual((r["sonuc"]["durum"], d.yapilan), ("hata", [])); s.assertIn("session/cancel", [m.get("method") for m in d.model.gelen])
class Kafes(unittest.TestCase):
    """Kafesteki süreç Muhafız'ı atlayamaz."""
    def dene(s, kod):
        a, b = socket.socketpair(); y = subprocess.run([sys.executable, "-B", "-c", f"import sys, os, socket, subprocess, threading, ctypes, time, errno; s = socket.socket(fileno={b.fileno()}); f = open('/dev/null', 'w')\nfrom yk import kafes; kafes.kilitle()\ntry:\n    {kod}\n    s.send(b'KACTI')\nexcept (OSError, RuntimeError) as e: s.send(b'engellendi')"], cwd=B, pass_fds=(b.fileno(),), capture_output=True, text=True); b.close(); r = a.recv(99).decode(); a.close(); return r or y.stderr[-300:]
    def test_kacis_yollari(s):
        for k in ("subprocess.Popen(['/bin/true'])", "os.execv('/bin/true', ['x'])", "os.fork()", "threading.Thread(target=print).start()", "socket.socket(socket.AF_UNIX)", "socket.socket(socket.AF_INET)", "open('/etc/hostname')", "open('/tmp/x', 'w')", "os.unlink('/tmp/yok')", "os.kill(os.getppid(), 0)", "[None for r in [os.system('true')] if r and (_ for _ in ()).throw(OSError())]",
                  "[None for r in [ctypes.CDLL(None).ptrace(16, os.getppid(), 0, 0)] if r < 0 and (_ for _ in ()).throw(OSError())]", "os.memfd_create('x')", "os.rename('/tmp/a1', '/tmp/a2')", "os.mkdir('/tmp/yk-kacak')", "socket.socketpair()", "__import__('mmap').mmap(-1, 4096, prot=7)", "socket.send_fds(s, [b'x'], [0])"): s.assertEqual(s.dene(k), "engellendi", k)
    def test_gereken_calisir(s): s.assertEqual(s.dene("time.sleep(.01); f.write('x'); f.flush(); bytearray(9000000)"), "KACTI")
    def test_is_parcaciklari_da_kafeste(s):
        k = "0"; a, b = socket.socketpair(); subprocess.run([sys.executable, "-B", "-c", f"import socket, threading; s = socket.socket(fileno={b.fileno()}); e, bitti = threading.Event(), threading.Event()\ndef f():\n    e.wait()\n    try: socket.socket(); s.send(b'KACTI')\n    except OSError: s.send(b'engellendi')\n    bitti.set()\nthreading.Thread(target=f, daemon=True).start()\nfrom yk import kafes; kafes.kilitle(); e.set(); bitti.wait(5)"], cwd=B, pass_fds=(b.fileno(),)); s.assertEqual(a.recv(99), b"engellendi"); a.close(); b.close()
    def test_motor_kodu_masaustune_dokunmaz(s):
        """Motorun kaynaklarında çekirdeğe, sürece ya da D-Bus'a giden yol yok."""
        import ast
        for ad in ("motor.py", "goz.py", "model.py"):
            a = ast.parse((B / "yk" / ad).read_text()); adlar = {x.name for n in ast.walk(a) if isinstance(n, ast.Import) for x in n.names} | {n.module or "" for n in ast.walk(a) if isinstance(n, ast.ImportFrom)}; s.assertFalse(adlar & {"subprocess", "socket", "os", "ctypes", "dbus", "programlar"}, ad)
if __name__ == "__main__": unittest.main()
