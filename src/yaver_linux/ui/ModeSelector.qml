import QtQuick

UiCombo {
    id: mode
    objectName: "modeSelector"
    property var rootDialog: null
    readonly property bool rootActive: backend.mode === "Root"
    leadingGlyph: rootActive ? "shield" : "bulb"
    emphasis: modeTheme.textSecondary
    emphasized: false
    Theme { id: modeTheme }
    model: ["Öneri", "Tam Yetki"]
    currentIndex: rootActive ? 1 : 0
    displayText: rootActive ? "Tam Yetki" : "Öneri"
    Accessible.name: "Çalışma modu · " + displayText
    onActivated: function(index) {
        if (index === 0)
            backend.setMode("Sadece Öneri")
        else if (!rootActive && rootDialog)
            rootDialog.open()
        currentIndex = Qt.binding(function() { return mode.rootActive ? 1 : 0 })
    }
}
