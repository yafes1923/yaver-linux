import QtQuick
import QtQuick.Controls

// Ctrl+K: goes to a page or a settings section by name. It only navigates; nothing is started, approved or deleted from here.
Popup {
    id: commands
    objectName: "commandPalette"
    property var pages: []  // {key, title, words}
    signal pageChosen(string key)
    signal settingsChosen(int category)

    readonly property var entries: pages.map(function(p) { return { title: p.title, detail: "Sayfa", words: p.title + " " + p.words, page: p.key, category: -1 } })
        .concat(SettingsCategories.list.map(function(c, i) {
            return { title: c.title, detail: "Ayarlar", words: "ayarlar " + c.title + " " + c.subtitle + " " + c.keywords, page: "settings", category: i }
        }))
    readonly property var results: find(field.text)

    function fold(text) {
        return String(text || "").replace(/İ/g, "i").toLowerCase()
            .replace(/[ışğüöç]/g, function(l) { return ({ "ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c" })[l] })
    }
    // 0: the title starts with it, 1: a word of the title does, 2: found in the title, 3: found in the description
    function rank(entry, wanted) {
        var title = fold(entry.title)
        if (title.indexOf(wanted) === 0) return 0
        if (title.indexOf(" " + wanted) > 0) return 1
        return title.indexOf(wanted) > 0 ? 2 : 3
    }
    function find(text) {
        var wanted = fold(text).trim()
        if (!wanted) return entries
        var terms = wanted.split(/\s+/)
        return entries.map(function(e, i) { return { e: e, r: rank(e, wanted), i: i, words: fold(e.words) } })
            .filter(function(x) { return terms.every(function(t) { return x.words.indexOf(t) >= 0 }) })
            .sort(function(a, b) { return a.r - b.r || a.i - b.i }).map(function(x) { return x.e })
    }
    function choose(entry) {
        if (!entry) return
        close()
        if (entry.category >= 0) settingsChosen(entry.category)
        else pageChosen(entry.page)
    }

    parent: Overlay.overlay
    x: Math.round((parent.width - width) / 2); y: Math.round(parent.height * 0.14)
    width: Math.min(560, parent.width - 32); height: Math.min(460, parent.height * 0.72)
    modal: true; focus: true; padding: 12
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    background: Rectangle { radius: SharedTheme.radius; color: SharedTheme.surface; border.color: SharedTheme.borderStrong }
    Overlay.modal: Rectangle { color: SharedTheme.overlay }
    onAboutToShow: { field.clear(); list.currentIndex = 0 }
    onOpened: field.forceActiveFocus()

    contentItem: Item {
        UiSearchField {
            id: field
            objectName: "commandPaletteField"
            width: parent.width
            placeholderText: "Sayfa veya ayar ara…"
            Accessible.name: "Sayfa veya ayar ara"
            Accessible.description: list.currentItem ? list.currentItem.Accessible.name : "Sonuç yok"
            onTextChanged: list.currentIndex = 0
            onAccepted: commands.choose(commands.results[list.currentIndex])
            Keys.onUpPressed: list.currentIndex = Math.max(0, list.currentIndex - 1)
            Keys.onDownPressed: list.currentIndex = Math.min(list.count - 1, list.currentIndex + 1)
        }
        ListView {
            id: list
            objectName: "commandPaletteList"
            anchors { top: field.bottom; topMargin: 10; left: parent.left; right: parent.right; bottom: parent.bottom }
            clip: true; model: commands.results; boundsBehavior: Flickable.StopAtBounds
            highlightMoveDuration: 0
            ScrollBar.vertical: UiScrollBar {}
            delegate: Rectangle {
                id: row
                required property var modelData
                required property int index
                readonly property bool current: ListView.isCurrentItem
                width: ListView.view.width; height: 42; radius: SharedTheme.spaceSmall
                color: current ? SharedTheme.selectedBg : mouse.containsMouse ? SharedTheme.navHover : "transparent"
                Accessible.role: Accessible.ListItem
                Accessible.name: modelData.title + ", " + modelData.detail
                Accessible.selected: current
                Accessible.onPressAction: commands.choose(modelData)
                Text {
                    anchors { left: parent.left; leftMargin: 12; right: kind.left; rightMargin: 12; verticalCenter: parent.verticalCenter }
                    text: row.modelData.title; textFormat: Text.PlainText; elide: Text.ElideRight
                    color: SharedTheme.text; font.pixelSize: SharedTheme.fontBody
                }
                Text {
                    id: kind
                    anchors { right: parent.right; rightMargin: 14; verticalCenter: parent.verticalCenter }
                    text: row.modelData.detail; color: SharedTheme.muted; font.pixelSize: SharedTheme.fontSmall
                }
                MouseArea { id: mouse; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: commands.choose(row.modelData) }
            }
        }
        Text {
            anchors.centerIn: list
            visible: list.count === 0
            text: "Eşleşen sayfa veya ayar yok"; color: SharedTheme.muted; font.pixelSize: SharedTheme.fontBody
        }
    }
}
