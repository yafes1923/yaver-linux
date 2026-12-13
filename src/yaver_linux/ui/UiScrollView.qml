import QtQuick
import QtQuick.Controls

ScrollView {
    id: view
    rightPadding: 10
    ScrollBar.vertical: UiScrollBar {
        parent: view
        x: view.width - width
        y: view.topPadding
        width: 10
        height: view.availableHeight
    }
    ScrollBar.horizontal: UiScrollBar {
        parent: view
        x: view.leftPadding
        y: view.height - height
        width: view.availableWidth
        height: 10
    }
}
