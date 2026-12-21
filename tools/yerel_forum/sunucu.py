#!/usr/bin/env python3
"""Yerel, XenForo benzeri test forumu (yalnız 127.0.0.1).

Gerçek forumlara tekrar tekrar konu açmadan Yaver'in bilgisayar kontrolünü
ölçmek için kullanılır: giriş gerektirir, kategoriler, zengin metin editörü +
BBCode kipi, ek (görsel) yükleme (dosya seçici, yapıştırma, sürükle-bırak),
sunucu taslağı, önizleme ve yayınlama vardır. Bağımsız doğrulama için
`/api/durum` JSON uç noktası bulunur. Kişisel veri tutmaz; veriler
`--veri` dizinindedir.

Kullanım:
  python tools/yerel_forum/sunucu.py --port 8765 --veri .dev/yerel-forum/veri
  Giriş bağlantısı açılışta yazdırılır (tek kullanımlık değildir, yerel test anahtarı).
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

KATEGORILER = [
    ("Linux ve Açık Kaynak", [
        ("linux-dagitimlari", "Linux Dağıtımları", "Arch, Fedora, Ubuntu, CachyOS ve diğer dağıtımlar"),
        ("linux-yazilimlari", "Linux Yazılımları ve Uygulamaları", "Linux için uygulama önerileri ve sorunlar"),
        ("masaustu-ortamlari", "Masaüstü Ortamları", "KDE Plasma, GNOME, XFCE özelleştirme"),
    ]),
    ("Yazılım ve Programlama", [
        ("python", "Python", "Python soruları ve kaynakları"),
        ("web-gelistirme", "Web Geliştirme", "HTML, CSS, JavaScript, arka uç"),
        ("kendi-projeleriniz", "Kendi Projeleriniz", "Geliştirdiğiniz yazılımları ve açık kaynak projelerinizi tanıtın"),
    ]),
    ("Oyun ve Donanım", [
        ("pc-oyunlari", "PC Oyunları", "Oyun haberleri ve performans"),
        ("donanim", "Donanım", "Ekran kartı, işlemci, toplama sistem"),
    ]),
    ("Genel", [
        ("sohbet", "Genel Sohbet", "Konu dışı sohbetler"),
        ("duyurular", "Duyurular", "Yalnız yöneticiler konu açabilir"),
    ]),
]
KILITLI = {"duyurular"}
KATEGORI_ADI = {s: a for _, alt in KATEGORILER for s, a, _ in alt}


class Durum:
    def __init__(self, veri: Path):
        self.veri = veri
        self.ekler_dizin = veri / "ekler"
        self.ekler_dizin.mkdir(parents=True, exist_ok=True)
        self.dosya = veri / "durum.json"
        self.kilit = threading.RLock()
        self.oturumlar: set[str] = set()
        if self.dosya.exists():
            self.d = json.loads(self.dosya.read_text("utf-8"))
        else:
            self.d = {"konular": [], "taslaklar": {}, "ekler": {}, "sayac": 1, "olaylar": []}
            self.kaydet()

    def kaydet(self):
        with self.kilit:
            tmp = self.dosya.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.d, ensure_ascii=False, indent=1), "utf-8")
            tmp.replace(self.dosya)

    def olay(self, tur: str, **k):
        with self.kilit:
            self.d["olaylar"].append({"t": round(time.time(), 3), "tur": tur, **k})
            self.d["olaylar"] = self.d["olaylar"][-500:]
            self.kaydet()

    def yeni_id(self) -> int:
        with self.kilit:
            n = self.d["sayac"]
            self.d["sayac"] = n + 1
            return n


# ---------------------------------------------------------------- BBCode

def _guvenli_url(u: str) -> str:
    u = html.unescape(u.strip())
    return u if re.match(r"^(https?://|/)", u, re.I) else "#"


def _youtube_id(u: str) -> str | None:
    m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/|embed/))([\w-]{6,})", u)
    return m.group(1) if m else None


def bbcode_html(metin: str, ekler: dict) -> str:
    s = html.escape(metin or "", quote=False)
    kod_bloklari: list[str] = []

    def kod(m):
        kod_bloklari.append(m.group(1))
        return f"\x00KOD{len(kod_bloklari) - 1}\x00"

    s = re.sub(r"\[CODE(?:=\w+)?\](.*?)\[/CODE\]", kod, s, flags=re.S | re.I)

    def ek(m):
        e = ekler.get(m.group(2))
        if not e:
            return '<span class="ek-yok">[Ek bulunamadı]</span>'
        cls = "ek-tam" if (m.group(1) or "").lower() == "full" else "ek-kucuk"
        return f'<img class="{cls}" data-ek="{e["id"]}" src="/ekler/{e["id"]}/{html.escape(e["ad"])}" alt="{html.escape(e["ad"])}">'

    s = re.sub(r"\[ATTACH(?:=(\w+))?[^\]]*\](\d+)\[/ATTACH\]", ek, s, flags=re.I)
    s = re.sub(r"\[IMG[^\]]*\](.*?)\[/IMG\]", lambda m: f'<img class="dis-gorsel" src="{html.escape(_guvenli_url(m.group(1)))}" alt="görsel">', s, flags=re.I | re.S)

    def medya(m):
        vid = m.group(1).strip()
        return f'<div class="medya" data-youtube="{html.escape(vid)}">▶ YouTube videosu: <a href="https://youtu.be/{html.escape(vid)}">https://youtu.be/{html.escape(vid)}</a></div>'

    s = re.sub(r"\[MEDIA=youtube\](.*?)\[/MEDIA\]", medya, s, flags=re.I)
    s = re.sub(r"\[URL=(.*?)\](.*?)\[/URL\]", lambda m: f'<a href="{html.escape(_guvenli_url(m.group(1).strip(chr(34) + chr(39))))}" rel="nofollow">{m.group(2)}</a>', s, flags=re.I | re.S)
    s = re.sub(r"\[URL\](.*?)\[/URL\]", lambda m: f'<a href="{html.escape(_guvenli_url(m.group(1)))}" rel="nofollow">{m.group(1)}</a>', s, flags=re.I | re.S)
    for etiket, h in (("B", "strong"), ("I", "em"), ("U", "u"), ("S", "s"), ("QUOTE", "blockquote")):
        s = re.sub(rf"\[{etiket}(?:=[^\]]*)?\](.*?)\[/{etiket}\]", rf"<{h}>\1</{h}>", s, flags=re.I | re.S)
    s = re.sub(r"\[HEADING=([1-3])\](.*?)\[/HEADING\]", lambda m: f"<h{int(m.group(1)) + 1}>{m.group(2)}</h{int(m.group(1)) + 1}>", s, flags=re.I | re.S)
    s = re.sub(r"\[SIZE=(\d)\](.*?)\[/SIZE\]", lambda m: f'<span style="font-size:{[0, 10, 12, 15, 18, 22, 26, 32][min(7, int(m.group(1)))]}px">{m.group(2)}</span>', s, flags=re.I | re.S)
    s = re.sub(r"\[COLOR=(#[0-9a-fA-F]{3,6}|[a-z]+)\](.*?)\[/COLOR\]", r'<span style="color:\1">\2</span>', s, flags=re.I | re.S)
    s = re.sub(r"\[(?:LEFT|CENTER|RIGHT)\](.*?)\[/(?:LEFT|CENTER|RIGHT)\]", r"<div>\1</div>", s, flags=re.I | re.S)

    def liste(m):
        ogeler = [o.strip() for o in re.split(r"\[\*\]", m.group(2)) if o.strip()]
        h = "ol" if m.group(1) else "ul"
        return f"<{h}>" + "".join(f"<li>{o}</li>" for o in ogeler) + f"</{h}>"

    s = re.sub(r"\[LIST(=1)?\](.*?)\[/LIST\]", liste, s, flags=re.I | re.S)

    # Düz metindeki YouTube bağlantısı XenForo gibi otomatik gömülür.
    def oto_link(m):
        u = m.group(0)
        return f'<a href="{u}" rel="nofollow">{u}</a>'

    s = re.sub(r'(?<![="\'>])https?://[^\s<\[]+', oto_link, s)
    s = s.replace("\n", "<br>\n")
    for i, k in enumerate(kod_bloklari):
        s = s.replace(f"\x00KOD{i}\x00", f"<pre>{k}</pre>")
    return s


def icerik_ozet(govde: str, ekler: dict) -> dict:
    h = bbcode_html(govde, ekler)
    return {
        "html": h,
        "gorsel_sayisi": len(re.findall(r"<img ", h)),
        "ek_gorsel": re.findall(r'data-ek="(\d+)"', h),
        "dis_gorsel": re.findall(r'class="dis-gorsel" src="([^"]+)"', h),
        "baglantilar": sorted(set(re.findall(r'href="(https?://[^"]+)"', h))),
        "bicimlendirme": {t: len(re.findall(f"<{t}[ >]", h)) for t in ("strong", "em", "u", "h2", "h3", "h4", "ul", "ol", "a")},
    }


# ---------------------------------------------------------------- HTML

CSS = """
*{box-sizing:border-box}body{margin:0;font:14px/1.5 'Segoe UI',Arial,sans-serif;background:#eef1f5;color:#141414}
header{background:#183153;color:#fff;padding:10px 24px;display:flex;align-items:center;gap:24px}
header a{color:#fff;text-decoration:none}.logo{font-size:20px;font-weight:700}
nav a{margin-right:16px;opacity:.9}.kullanici{margin-left:auto}
main{max-width:1180px;margin:18px auto;padding:0 16px}
.blok{background:#fff;border:1px solid #d6dbe3;border-radius:4px;margin-bottom:16px}
.blok h2{margin:0;padding:10px 14px;background:#2b5b94;color:#fff;font-size:15px;border-radius:4px 4px 0 0}
.kat{display:flex;padding:12px 14px;border-top:1px solid #e5e8ee;align-items:center}
.kat a{font-weight:600;color:#183153;font-size:15px}.kat .acik{color:#666;font-size:13px}.kat .say{margin-left:auto;color:#666}
.dugme{background:#2b7a3d;color:#fff;border:0;border-radius:3px;padding:8px 16px;font-size:14px;cursor:pointer;text-decoration:none;display:inline-block}
.dugme.ikincil{background:#e3e7ee;color:#183153}.dugme.tehlike{background:#b3261e}
.baslik-satir{display:flex;align-items:center;margin-bottom:12px}.baslik-satir h1{margin:0;font-size:22px}.baslik-satir .dugme{margin-left:auto}
.form{padding:16px}.form label{display:block;font-weight:600;margin:10px 0 4px}
input[type=text],select{width:100%;padding:8px;border:1px solid #c3c9d3;border-radius:3px;font-size:15px}
.arac{display:flex;flex-wrap:wrap;gap:2px;border:1px solid #c3c9d3;border-bottom:0;background:#f5f6f8;padding:4px;border-radius:3px 3px 0 0}
.arac button{border:0;background:transparent;padding:5px 9px;cursor:pointer;font-size:14px;border-radius:3px;min-width:30px}
.arac button:hover,.arac button.etkin{background:#dfe4ec}
.arac .ayrac{width:1px;background:#c3c9d3;margin:2px 4px}
#editor{min-height:300px;max-height:520px;overflow:auto;border:1px solid #c3c9d3;padding:10px;background:#fff;outline:none}
#editor img{max-width:320px;border:1px solid #ccc;margin:4px}
#bbkaynak{display:none;width:100%;min-height:300px;font:13px monospace;border:1px solid #c3c9d3;padding:10px}
.ekler{border:1px dashed #9aa6b8;padding:10px;margin-top:8px;border-radius:3px;background:#fafbfc}
.ekler .ek{display:inline-block;width:170px;margin:4px;vertical-align:top;border:1px solid #d6dbe3;background:#fff;padding:4px;font-size:12px}
.ekler .ek img{max-width:100%;max-height:100px;display:block;margin:0 auto 4px}
.ekler .ek button{font-size:11px;padding:2px 4px;margin:1px}
.alt{display:flex;gap:8px;align-items:center;margin-top:14px}.alt .bilgi{color:#666;font-size:12px}
.taslak-menu{position:relative}.taslak-menu .liste{display:none;position:absolute;bottom:36px;left:0;background:#fff;border:1px solid #c3c9d3;box-shadow:0 2px 8px #0002;min-width:170px}
.taslak-menu .liste.acik{display:block}.taslak-menu .liste button{display:block;width:100%;text-align:left;background:none;border:0;padding:8px 12px;cursor:pointer}
.taslak-menu .liste button:hover{background:#eef1f5}
.onizleme{border:2px solid #2b5b94;padding:12px;margin-top:12px;background:#fff;display:none}
.mesaj{padding:14px}.mesaj img{max-width:100%}.mesaj .ek-tam{max-width:100%;display:block;margin:8px 0}.mesaj .ek-kucuk{max-width:200px}
.konu-satir{padding:10px 14px;border-top:1px solid #e5e8ee}.konu-satir a{font-weight:600;color:#183153}
.uyari{background:#fff3cd;border:1px solid #e0c36c;padding:10px;margin-bottom:12px}
.hata{background:#fde2e1;border:1px solid #e0908c;padding:10px;margin-bottom:12px}
.medya{background:#111;color:#fff;padding:20px;margin:8px 0}.medya a{color:#9cf}
.dialog-arka{position:fixed;inset:0;background:#0006;display:none;align-items:center;justify-content:center}
.dialog-arka.acik{display:flex}.dialog{background:#fff;padding:16px;width:420px;border-radius:4px}
"""


def sayfa(baslik: str, govde: str, oturum: bool) -> bytes:
    kul = '<span class="kullanici">👤 yaver_test</span>' if oturum else '<a class="kullanici" href="/giris">Giriş yap</a>'
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>{html.escape(baslik)} | Yerel Test Forumu</title>
<style>{CSS}</style></head><body><header><a class="logo" href="/">🐧 LinuxTR Test Forumu</a>
<nav><a href="/">Forumlar</a><a href="/yeni">Yeni mesajlar</a><a href="/arama">Ara</a></nav>{kul}</header>
<main>{govde}</main></body></html>""".encode()


EDITOR_JS = r"""
const ed=document.getElementById('editor'),bb=document.getElementById('bbkaynak'),baslik=document.getElementById('baslik');
const forum=document.body.dataset.forum||document.getElementById('form').dataset.forum;let bbKip=false,degisti=false;
function cmd(c,v){ed.focus();document.execCommand(c,false,v||null);degisti=true}
function hex(r){const m=r.match(/\d+/g);return r[0]==='#'||!m?r:'#'+m.slice(0,3).map(x=>(+x).toString(16).padStart(2,'0')).join('')}
function h2bb(node){let o='';for(const n of node.childNodes){if(n.nodeType===3){o+=n.textContent;continue}
 if(n.nodeType!==1)continue;const t=n.tagName.toLowerCase(),ic=h2bb(n);
 const renk=(n.style&&n.style.color)||n.getAttribute('color')||'';
 if(renk&&ic.trim()&&!/^h[1-6]$/.test(t)&&t!=='a'){o+='[COLOR='+hex(renk)+']'+(t==='b'||t==='strong'?'[B]'+ic+'[/B]':ic)+'[/COLOR]';continue}
 if(t==='pre'||(t==='code'&&!n.closest('pre'))){o+='[CODE]\n'+n.innerText.replace(/\n$/,'')+'\n[/CODE]\n';continue}
 if(t==='b'||t==='strong')o+='[B]'+ic+'[/B]';else if(t==='i'||t==='em')o+='[I]'+ic+'[/I]';else if(t==='u')o+='[U]'+ic+'[/U]';
 else if(t==='s'||t==='strike')o+='[S]'+ic+'[/S]';else if(t==='a')o+='[URL='+n.getAttribute('href')+']'+ic+'[/URL]';
 else if(t==='img'){o+=n.dataset.ek?('[ATTACH=full]'+n.dataset.ek+'[/ATTACH]'):('[IMG]'+n.getAttribute('src')+'[/IMG]')}
 else if(/^h[1-6]$/.test(t))o+='[HEADING='+Math.min(3,Math.max(1,+t[1]-1))+']'+ic+'[/HEADING]\n';
 else if(t==='ul')o+='[LIST]\n'+ic+'[/LIST]\n';else if(t==='ol')o+='[LIST=1]\n'+ic+'[/LIST]\n';else if(t==='li')o+='[*]'+ic+'\n';
 else if(t==='br')o+='\n';else if(t==='blockquote')o+='[QUOTE]'+ic+'[/QUOTE]\n';
 else if(t==='div'||t==='p')o+=(o&&!o.endsWith('\n')?'\n':'')+ic+'\n';else o+=ic}return o}
function bb2h(s){const e=x=>x.replace(/&/g,'&amp;').replace(/</g,'&lt;');s=e(s);
 s=s.replace(/\[ATTACH(?:=\w+)?\](\d+)\[\/ATTACH\]/gi,(m,id)=>{const a=EKLER[id];return a?`<img data-ek="${id}" src="/ekler/${id}/${a.ad}">`:m});
 s=s.replace(/\[IMG\](.*?)\[\/IMG\]/gi,'<img src="$1">').replace(/\[B\]([\s\S]*?)\[\/B\]/gi,'<b>$1</b>').replace(/\[I\]([\s\S]*?)\[\/I\]/gi,'<i>$1</i>')
  .replace(/\[U\]([\s\S]*?)\[\/U\]/gi,'<u>$1</u>').replace(/\[URL=(.*?)\]([\s\S]*?)\[\/URL\]/gi,'<a href="$1">$2</a>');return s.replace(/\n/g,'<br>')}
function govde(){return bbKip?bb.value:h2bb(ed)}
function kipDegis(){if(!bbKip){bb.value=h2bb(ed);ed.style.display='none';bb.style.display='block'}else{ed.innerHTML=bb2h(bb.value);bb.style.display='none';ed.style.display='block'}
 bbKip=!bbKip;document.getElementById('kipdugme').classList.toggle('etkin',bbKip)}
function baglanti(){const u=prompt('Bağlantı adresi (URL):','https://');if(u)cmd('createLink',u)}
function gorselUrl(){const u=prompt('Görsel adresi (URL):','https://');if(u){if(bbKip){bb.value+='[IMG]'+u+'[/IMG]'}else cmd('insertHTML','<img src="'+u.replace(/"/g,'')+'">')}}
const EKLER=window.EKLER||{};
async function yukle(dosyalar){for(const f of dosyalar){if(!f.type.startsWith('image/')){alert('Yalnız görsel dosyaları yüklenebilir: '+f.name);continue}
 const r=await fetch('/ekler/yukle?forum='+forum,{method:'POST',headers:{'Content-Type':f.type,'X-Dosya-Adi':encodeURIComponent(f.name)},body:f});
 const j=await r.json();if(!j.ok){alert(j.hata);continue}EKLER[j.ek.id]=j.ek;ekGoster(j.ek)}}
function ekGoster(e){const d=document.createElement('div');d.className='ek';d.id='ek-'+e.id;
 d.innerHTML=`<img src="/ekler/${e.id}/${e.ad}" alt="${e.ad}"><div>${e.ad} (${Math.round(e.boyut/1024)} KB)</div><button type="button" onclick="ekEkle(${e.id},'full')">Tam görsel ekle</button><button type="button" onclick="ekEkle(${e.id},'thumb')">Küçük resim ekle</button><button type="button" onclick="ekSil(${e.id})">Sil</button>`;
 document.getElementById('eklist').appendChild(d);document.getElementById('ekbos').style.display='none'}
function ekEkle(id,tur){if(bbKip){bb.value+=`[ATTACH=${tur}]${id}[/ATTACH]`}else{ed.focus();cmd('insertHTML',`<img data-ek="${id}" src="/ekler/${id}/${EKLER[id].ad}">`)}degisti=true}
async function ekSil(id){await fetch('/ekler/'+id+'/sil',{method:'POST'});document.getElementById('ek-'+id).remove();delete EKLER[id]}
document.getElementById('dosya').addEventListener('change',e=>{yukle(e.target.files);e.target.value=''});
ed.addEventListener('paste',e=>{const fs=[...e.clipboardData.files];if(fs.length){e.preventDefault();yukle(fs).then(()=>{for(const id of Object.keys(EKLER).slice(-fs.length))ekEkle(id,'full')})}});
for(const el of [ed,document.getElementById('ekalan')]){el.addEventListener('dragover',e=>e.preventDefault());el.addEventListener('drop',e=>{if(e.dataTransfer.files.length){e.preventDefault();yukle(e.dataTransfer.files)}})}
ed.addEventListener('input',()=>degisti=true);bb.addEventListener('input',()=>degisti=true);baslik.addEventListener('input',()=>degisti=true);
async function taslakKaydet(elle){const r=await fetch('/taslak/'+forum,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({baslik:baslik.value,govde:govde(),ekler:Object.keys(EKLER)})});
 if(r.ok){degisti=false;document.getElementById('taslakbilgi').textContent='Taslak kaydedildi: '+new Date().toLocaleTimeString('tr-TR')}}
setInterval(()=>{if(degisti)taslakKaydet(false)},8000);
function taslakMenu(){document.getElementById('taslakliste').classList.toggle('acik')}
function taslakSilSor(){document.getElementById('taslakliste').classList.remove('acik');document.getElementById('silonay').classList.add('acik')}
async function taslakSil(){await fetch('/taslak/'+forum+'/sil',{method:'POST'});ed.innerHTML='';bb.value='';baslik.value='';document.getElementById('eklist').innerHTML='';
 document.getElementById('silonay').classList.remove('acik');document.getElementById('taslakbilgi').textContent='Taslak silindi.';degisti=false}
async function onizle(){const r=await fetch('/onizleme',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({govde:govde()})});
 const j=await r.json();const o=document.getElementById('onizleme');o.style.display='block';o.innerHTML='<b>Önizleme</b><hr><h2>'+baslik.value.replace(/</g,'&lt;')+'</h2>'+j.html;o.scrollIntoView()}
document.getElementById('form').addEventListener('submit',e=>{document.getElementById('govdealan').value=govde();document.getElementById('ekalanlari').value=Object.keys(EKLER).join(',')});
(window.TASLAK_EKLER||[]).forEach(ekGoster);
"""


class Isleyici(BaseHTTPRequestHandler):
    durum: Durum
    anahtar: str
    server_version = "YerelForum/1.0"

    def log_message(self, fmt, *args):  # sessiz
        pass

    # -------------------------------------------------------- yardımcılar
    def _oturum(self) -> bool:
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return "forum_oturum" in c and c["forum_oturum"].value in self.durum.oturumlar

    def _gonder(self, kod: int, govde: bytes, tur="text/html; charset=utf-8", basliklar=None):
        self.send_response(kod)
        self.send_header("Content-Type", tur)
        self.send_header("Content-Length", str(len(govde)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (basliklar or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(govde)

    def _json(self, obj, kod=200):
        self._gonder(kod, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _yonlendir(self, yer: str, basliklar=None):
        self.send_response(303)
        self.send_header("Location", yer)
        for k, v in (basliklar or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _govde(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(min(n, 25 * 1024 * 1024)) if n else b""

    def _giris_gerekli(self) -> bool:
        if self._oturum():
            return False
        self._gonder(403, sayfa("Giriş gerekli", '<div class="hata">Bu işlem için giriş yapmalısınız. '
                                '<a href="/giris">Giriş yap</a></div>', False))
        return True

    # -------------------------------------------------------- GET
    def do_GET(self):  # noqa: C901
        u = urlparse(self.path)
        q = parse_qs(u.query)
        yol = u.path
        d = self.durum
        if yol == "/giris-test":
            if q.get("anahtar", [""])[0] != self.anahtar:
                return self._gonder(403, b"gecersiz anahtar", "text/plain")
            tok = secrets.token_hex(16)
            d.oturumlar.add(tok)
            return self._yonlendir("/", {"Set-Cookie": f"forum_oturum={tok}; Path=/; HttpOnly; SameSite=Lax"})
        if yol == "/giris":
            return self._gonder(200, sayfa("Giriş", '<div class="blok form"><h1>Giriş yap</h1><p>Bu yerel test '
                                "forumunda giriş, test yöneticisinin verdiği bağlantıyla yapılır.</p></div>", self._oturum()))
        if yol == "/api/durum":
            if q.get("anahtar", [""])[0] != self.anahtar:
                return self._json({"hata": "anahtar"}, 403)
            with d.kilit:
                konular = []
                for k in d.d["konular"]:
                    konular.append(dict(k, ozet=icerik_ozet(k["govde"], d.d["ekler"])))
                return self._json({"konular": konular, "taslaklar": d.d["taslaklar"], "ekler": d.d["ekler"],
                                   "olaylar": d.d["olaylar"][-80:]})
        if yol.startswith("/ekler/"):
            parca = yol.split("/")
            e = d.d["ekler"].get(parca[2]) if len(parca) > 2 else None
            if not e:
                return self._gonder(404, b"yok", "text/plain")
            return self._gonder(200, (d.ekler_dizin / e["dosya"]).read_bytes(), e["tur"])
        oturum = self._oturum()
        if yol == "/":
            parcalar = ['<div class="baslik-satir"><h1>Forumlar</h1></div>']
            for grup, alt in KATEGORILER:
                parcalar.append(f'<div class="blok"><h2>{html.escape(grup)}</h2>')
                for slug, ad, acik in alt:
                    n = sum(1 for k in d.d["konular"] if k["forum"] == slug)
                    parcalar.append(f'<div class="kat"><div><a href="/forums/{slug}/">{html.escape(ad)}</a><div class="acik">'
                                    f'{html.escape(acik)}</div></div><div class="say">Konular: {n}</div></div>')
                parcalar.append("</div>")
            return self._gonder(200, sayfa("Forumlar", "".join(parcalar), oturum))
        m = re.match(r"^/forums/([\w-]+)/(post-thread)?$", yol)
        if m and m.group(1) in KATEGORI_ADI:
            slug = m.group(1)
            if m.group(2):
                return self._editor(slug, oturum)
            satirlar = "".join(f'<div class="konu-satir"><a href="/threads/{k["id"]}/">{html.escape(k["baslik"])}</a> — '
                               f'{html.escape(k["yazar"])}</div>' for k in reversed(d.d["konular"]) if k["forum"] == slug)
            dug = ('' if slug in KILITLI else f'<a class="dugme" href="/forums/{slug}/post-thread">Konu aç</a>')
            return self._gonder(200, sayfa(KATEGORI_ADI[slug], f'<div class="baslik-satir"><h1>{html.escape(KATEGORI_ADI[slug])}</h1>{dug}</div>'
                                           f'<div class="blok">{satirlar or "<div class=konu-satir>Henüz konu yok.</div>"}</div>', oturum))
        m = re.match(r"^/threads/(\d+)/$", yol)
        if m:
            k = next((k for k in d.d["konular"] if str(k["id"]) == m.group(1)), None)
            if not k:
                return self._gonder(404, sayfa("Bulunamadı", "Konu bulunamadı.", oturum))
            govde = (f'<div class="baslik-satir"><h1>{html.escape(k["baslik"])}</h1></div><div class="blok">'
                     f'<div class="mesaj"><div class="acik">{html.escape(k["yazar"])} · {html.escape(KATEGORI_ADI[k["forum"]])}</div><hr>'
                     f'{bbcode_html(k["govde"], d.d["ekler"])}</div></div>')
            return self._gonder(200, sayfa(k["baslik"], govde, oturum))
        return self._gonder(404, sayfa("Bulunamadı", "Sayfa bulunamadı.", oturum))

    def _editor(self, slug: str, oturum: bool):
        if self._giris_gerekli():
            return
        if slug in KILITLI:
            return self._gonder(403, sayfa("Yetki yok", '<div class="hata">Bu bölümde konu açma yetkiniz yok.</div>', True))
        t = self.durum.d["taslaklar"].get(slug) or {}
        ekler = {i: self.durum.d["ekler"][i] for i in t.get("ekler", []) if i in self.durum.d["ekler"]}
        uyari = '<div class="uyari">Kaydedilmiş bir taslağınız geri yüklendi.</div>' if t else ""
        g = f"""<div class="baslik-satir"><h1>Konu aç: {html.escape(KATEGORI_ADI[slug])}</h1></div>{uyari}
<form id="form" class="blok form" method="post" action="/forums/{slug}/post-thread" data-forum="{slug}">
<label for="baslik">Konu başlığı</label><input type="text" id="baslik" name="baslik" maxlength="150" placeholder="Konu başlığı" value="{html.escape(t.get('baslik', ''))}">
<label for="onek">Önek</label><select id="onek" name="onek"><option value="">(Önek yok)</option><option>Proje</option><option>Yardım</option><option>Rehber</option><option>Duyuru</option></select>
<label>Mesaj</label>
<div class="arac" role="toolbar" aria-label="Editör araç çubuğu">
<button type="button" title="Kalın" aria-label="Kalın" onclick="cmd('bold')"><b>B</b></button>
<button type="button" title="İtalik" aria-label="İtalik" onclick="cmd('italic')"><i>I</i></button>
<button type="button" title="Altı çizili" aria-label="Altı çizili" onclick="cmd('underline')"><u>U</u></button>
<span class="ayrac"></span>
<button type="button" title="Başlık" aria-label="Başlık" onclick="cmd('formatBlock','h3')">H</button>
<button type="button" title="Madde işaretli liste" aria-label="Madde işaretli liste" onclick="cmd('insertUnorderedList')">• Liste</button>
<button type="button" title="Bağlantı ekle" aria-label="Bağlantı ekle" onclick="baglanti()">🔗</button>
<button type="button" title="Görsel ekle (URL)" aria-label="Görsel ekle (URL)" onclick="gorselUrl()">🖼</button>
<span class="ayrac"></span>
<button type="button" id="kipdugme" title="BBCode kipini aç/kapat" aria-label="BBCode kipini aç/kapat" onclick="kipDegis()">[ ]</button>
</div>
<div id="editor" contenteditable="true" role="textbox" aria-multiline="true" aria-label="Mesaj gövdesi">{bbcode_html(t.get('govde', ''), self.durum.d['ekler']) if t else ''}</div>
<textarea id="bbkaynak" aria-label="BBCode kaynak metni"></textarea>
<div class="ekler" id="ekalan"><label for="dosya" class="dugme ikincil" style="display:inline-block;margin:0">📎 Dosya ekle</label>
<input type="file" id="dosya" accept="image/*" multiple style="position:absolute;left:-9999px" aria-label="Dosya ekle">
<span class="bilgi" id="ekbos"> Görselleri buraya sürükleyin, editöre yapıştırın veya "Dosya ekle" ile seçin.</span><div id="eklist"></div></div>
<input type="hidden" name="govde" id="govdealan"><input type="hidden" name="ekler" id="ekalanlari">
<div class="alt"><button class="dugme" type="submit">Konu oluştur</button>
<button class="dugme ikincil" type="button" onclick="onizle()">Önizleme</button>
<span class="taslak-menu"><button class="dugme ikincil" type="button" onclick="taslakMenu()" aria-label="Taslak seçenekleri">💾 Taslak ▾</button>
<span class="liste" id="taslakliste"><button type="button" onclick="taslakKaydet(true);taslakMenu()">Taslağı kaydet</button><button type="button" onclick="taslakSilSor()">Taslağı sil</button></span></span>
<span class="bilgi" id="taslakbilgi"></span></div>
<div class="onizleme" id="onizleme"></div></form>
<div class="dialog-arka" id="silonay"><div class="dialog" role="dialog" aria-label="Taslağı sil"><h3>Taslağı sil</h3><p>Bu taslağı silmek istediğinizden emin misiniz?</p>
<button class="dugme tehlike" type="button" onclick="taslakSil()">Sil</button> <button class="dugme ikincil" type="button" onclick="document.getElementById('silonay').classList.remove('acik')">Vazgeç</button></div></div>
<script>window.EKLER={json.dumps(ekler, ensure_ascii=False)};window.TASLAK_EKLER=Object.values(window.EKLER);</script>
<script>{EDITOR_JS}</script>"""
        self._gonder(200, sayfa("Konu aç", g, True))

    # -------------------------------------------------------- POST
    def do_POST(self):  # noqa: C901
        u = urlparse(self.path)
        q = parse_qs(u.query)
        yol = u.path
        d = self.durum
        if yol == "/api/sifirla":
            if q.get("anahtar", [""])[0] != self.anahtar:
                return self._json({"hata": "anahtar"}, 403)
            with d.kilit:
                for f in d.ekler_dizin.iterdir():
                    f.unlink()
                d.d = {"konular": [], "taslaklar": {}, "ekler": {}, "sayac": 1, "olaylar": []}
                d.kaydet()
            return self._json({"ok": True})
        if not self._oturum():
            return self._json({"ok": False, "hata": "Giriş gerekli"}, 403)
        if yol == "/ekler/yukle":
            veri = self._govde()
            tur = self.headers.get("Content-Type", "")
            ad = re.sub(r"[^\w.\-]+", "_", __import__("urllib.parse").parse.unquote(self.headers.get("X-Dosya-Adi", "gorsel")))[:80]
            if not tur.startswith("image/") or len(veri) < 64:
                return self._json({"ok": False, "hata": "Geçersiz görsel"}, 400)
            eid = str(d.yeni_id())
            dosya = f"{eid}_{ad}"
            (d.ekler_dizin / dosya).write_bytes(veri)
            e = {"id": eid, "ad": ad, "dosya": dosya, "tur": tur, "boyut": len(veri),
                 "sha256": hashlib.sha256(veri).hexdigest(), "forum": q.get("forum", [""])[0], "t": time.time()}
            with d.kilit:
                d.d["ekler"][eid] = e
                d.kaydet()
            d.olay("ek_yuklendi", id=eid, ad=ad, boyut=len(veri))
            return self._json({"ok": True, "ek": e})
        m = re.match(r"^/ekler/(\d+)/sil$", yol)
        if m:
            with d.kilit:
                d.d["ekler"].pop(m.group(1), None)
                d.kaydet()
            d.olay("ek_silindi", id=m.group(1))
            return self._json({"ok": True})
        m = re.match(r"^/taslak/([\w-]+)(/sil)?$", yol)
        if m:
            with d.kilit:
                if m.group(2):
                    d.d["taslaklar"].pop(m.group(1), None)
                    d.kaydet()
                    d.olay("taslak_silindi", forum=m.group(1))
                else:
                    t = json.loads(self._govde() or b"{}")
                    d.d["taslaklar"][m.group(1)] = {"baslik": t.get("baslik", ""), "govde": t.get("govde", ""),
                                                   "ekler": t.get("ekler", []), "t": time.time()}
                    d.kaydet()
                    d.olay("taslak_kaydedildi", forum=m.group(1), uzunluk=len(t.get("govde", "")))
            return self._json({"ok": True})
        if yol == "/onizleme":
            t = json.loads(self._govde() or b"{}")
            d.olay("onizleme")
            return self._json({"html": bbcode_html(t.get("govde", ""), d.d["ekler"])})
        m = re.match(r"^/forums/([\w-]+)/post-thread$", yol)
        if m and m.group(1) in KATEGORI_ADI and m.group(1) not in KILITLI:
            alan = parse_qs(self._govde().decode("utf-8", "replace"))
            baslik = (alan.get("baslik", [""])[0]).strip()
            govde = alan.get("govde", [""])[0]
            if len(baslik) < 5 or len(govde.strip()) < 20:
                return self._gonder(400, sayfa("Hata", '<div class="hata">Başlık en az 5, mesaj en az 20 karakter olmalı. '
                                               'Geri dönüp düzeltin.</div>', True))
            kid = d.yeni_id()
            k = {"id": kid, "forum": m.group(1), "baslik": baslik, "onek": alan.get("onek", [""])[0], "govde": govde,
                 "yazar": "yaver_test", "t": time.time()}
            with d.kilit:
                d.d["konular"].append(k)
                d.d["taslaklar"].pop(m.group(1), None)
                d.kaydet()
            d.olay("konu_olusturuldu", id=kid, forum=m.group(1), baslik=baslik)
            return self._yonlendir(f"/threads/{kid}/")
        return self._json({"ok": False, "hata": "Bilinmeyen istek"}, 404)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--veri", type=Path, required=True)
    ap.add_argument("--anahtar", default="")
    a = ap.parse_args()
    a.veri.mkdir(parents=True, exist_ok=True)
    anahtar_dosya = a.veri / "anahtar.txt"
    anahtar = a.anahtar or (anahtar_dosya.read_text().strip() if anahtar_dosya.exists() else secrets.token_hex(8))
    anahtar_dosya.write_text(anahtar)
    anahtar_dosya.chmod(0o600)
    Isleyici.durum = Durum(a.veri)
    Isleyici.anahtar = anahtar
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Isleyici)
    print(f"Yerel forum: http://127.0.0.1:{a.port}/  giriş: http://127.0.0.1:{a.port}/giris-test?anahtar={anahtar}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
