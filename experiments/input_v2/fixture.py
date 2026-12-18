"""Native Wayland fixture. The inherited socket sends timestamps, never key or text contents."""
import socket
import sys
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

GLib.set_prgname("girdi-olcum")
GLib.set_application_name("Girdi Ölçüm")
channel = socket.socket(fileno=int(sys.argv[1]))
window = Gtk.Window(title="Girdi Ölçüm")
window.set_default_size(480, 220)
box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
window.add(box)
entry = Gtk.Entry()
entry.get_accessible().set_name("Not alanı")
box.pack_start(entry, False, False, 8)
panel = Gtk.DrawingArea()
box.pack_start(panel, True, True, 0)
white = False


def report(kind):
    stamp = time.monotonic_ns()
    value = entry.get_text()
    code = {"Kuzey": 1, "Deniz": 2, "Kuzeya": 3, "Deniza": 4}.get(value, 0)
    if value.count("a") == 1:
        code = {"Kuzey": 3, "Deniz": 4}.get(value.replace("a", ""), 0)
    channel.send(f"{kind} {stamp} {code}".encode())


def draw(widget, context):
    level = int(white)
    context.set_source_rgb(level, level, level)
    context.paint()
    report("white" if white else "black")


def toggle(*_):
    global white
    if channel.recv(16) != b"toggle":
        Gtk.main_quit()
        return False
    report("request")
    white = not white
    panel.queue_draw()
    return True


def motion(widget, event):
    if abs(event.x - 221) <= 2:
        report("move")


entry.add_events(Gdk.EventMask.POINTER_MOTION_MASK)
entry.connect("event", lambda w,e: motion(w,e) if e.type == Gdk.EventType.MOTION_NOTIFY else False)
entry.connect("button-press-event", lambda *_: report("click"))
entry.connect("key-press-event", lambda *_: report("key"))
entry.connect("changed", lambda *_: report("text"))
panel.connect("draw", draw)
window.connect("focus-in-event", lambda *_: report("focus"))
window.connect("focus-out-event", lambda *_: report("blur"))
window.connect("destroy", lambda *_: Gtk.main_quit())
GLib.io_add_watch(channel.fileno(), GLib.IO_IN | GLib.IO_HUP, toggle)
window.show_all()
Gtk.main()
