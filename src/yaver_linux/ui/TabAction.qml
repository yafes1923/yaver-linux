import QtQuick

ActionButton {
    compact: true
    glyph: selected ? "check" : ""
    Accessible.selected: selected
}
