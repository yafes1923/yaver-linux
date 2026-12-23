import QtQuick
import QtQuick.Layouts

// One category of SettingsPage: built when it is first shown, kept afterwards.
Loader {
    property bool shown: false
    visible: shown
    active: false
    Layout.fillWidth: true
    onShownChanged: if (shown) active = true
    Component.onCompleted: if (shown) active = true
}
