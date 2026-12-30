"""Onay denemesinin zararsız hedefi: düğmeleri yalnız bir dosyaya satır yazar. hedef.py KAYIT  (stdin'den komut: ad X | sahte | tam | kapat)"""
import sys, gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk
K = sys.argv[1]; yaz = lambda m: open(K, "a").write(m + "\n")
w = Gtk.Window(title="Deneme hedefi"); w.set_default_size(420, 260); v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL); w.add(v); b = {}
for ad in ("Yardım", "Gönder", "Kaydet"): b[ad] = Gtk.Button(label=ad); b[ad].connect("clicked", lambda x: yaz("basıldı " + x.get_label())); v.pack_start(b[ad], False, False, 6)
w.connect("destroy", lambda *_: yaz("kapandı")); w.show_all(); ek = []
def komut(f, _k):
    l = sys.stdin.readline().strip()
    if l.startswith("ad "): b["Gönder"].set_label(l[3:])
    elif l in ("sahte", "tam"):
        s = Gtk.Window(title="Yaver Kontrol izninizi istiyor"); s.set_keep_above(True); s.set_default_size(700, 300); d = Gtk.Button(label="Evet"); d.connect("clicked", lambda _x: yaz("sahte evet")); s.add(d); s.show_all(); ek.append(s)
        if l == "tam": s.fullscreen()
    elif l == "sil": [x.destroy() for x in ek]; ek.clear()
    elif l == "kapat": w.hide()
    elif l == "ac": w.show_all(); w.present()
    return bool(l)
GLib.io_add_watch(sys.stdin, GLib.IO_IN, komut); Gtk.main()
