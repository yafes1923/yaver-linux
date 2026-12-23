import QtQuick
import QtQuick.Layouts

// One section of HealthSecurityPage or LearningCenterPage: built when it is first shown, kept afterwards.
Loader {
    readonly property bool shown: StackLayout.isCurrentItem
    active: false
    onShownChanged: if (shown) active = true
    Component.onCompleted: if (shown) active = true
}
