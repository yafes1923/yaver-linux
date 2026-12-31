// Yaver Kontrol: pencere değişikliklerini bildirir, "öne al" emrini bekler. Başka hiçbir şeyi değiştirmez.
const AD = "@AD@", YOL = "/yk", ARA = "yk.Pencere";
const zaman = new QTimer(); zaman.singleShot = true; zaman.interval = 8;
function bilgi(w) {
    const g = w.clientGeometry, t = w.bufferGeometry || g;
    return { id: String(w.internalId), sinif: String(w.resourceClass), baslik: w.caption, pid: w.pid, x: g.x, y: g.y, en: g.width, boy: g.height, tx: t.x, ty: t.y, ten: t.width, tboy: t.height, kucuk: w.minimized, normal: (w.normalWindow || w.dialog) && !w.dock, panel: w.dock, acilan: w.popupWindow, kipli: w.modal, ozel: w.skipTaskbar, burada: w.onAllDesktops || !w.desktops || w.desktops.indexOf(workspace.currentDesktop) >= 0 };
}
zaman.timeout.connect(function () {
    const a = workspace.activeWindow, l = [];
    for (const w of workspace.stackingOrder) if (!w.deleted && !w.desktopWindow && !(w.dock && w.hidden)) l.push(bilgi(w));
    callDBus(AD, YOL, ARA, "Durum", JSON.stringify({ kim: "@KIM@", on: a ? String(a.internalId) : "", liste: l }));
});
function degisti() { if (!zaman.active) zaman.start(); }  // sürekli değişen başlık bildirimi geciktiremez
function bagla(w) {
    for (const s of ["captionChanged", "clientGeometryChanged", "minimizedChanged", "windowClassChanged"]) if (w[s]) w[s].connect(degisti);
}
workspace.stackingOrder.forEach(bagla);
workspace.windowAdded.connect(function (w) { bagla(w); degisti(); });
workspace.windowRemoved.connect(degisti);
workspace.windowActivated.connect(degisti);
if (workspace.currentDesktopChanged) workspace.currentDesktopChanged.connect(degisti);
function emir() {
    callDBus(AD, YOL, ARA, "Emir", function (id) {
        if (id) for (const w of workspace.stackingOrder) if (String(w.internalId) === id) { if (w.minimized) w.minimized = false; workspace.activeWindow = w; }
        if (id) degisti();
        emir();
    });
}
degisti(); emir();
