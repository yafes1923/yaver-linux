import QtQuick

ActionButton {
    property bool chip: false  // a filter inside a page, not a place to go
    tab: !chip
    compact: true
    quiet: true
    glyph: chip && selected ? "check" : ""
    Accessible.role: chip ? Accessible.Button : Accessible.PageTab
    Accessible.selected: selected
}
