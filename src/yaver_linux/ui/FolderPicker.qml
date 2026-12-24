import QtCore
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Qt.labs.folderlistmodel

// Folder chooser in the application's own look. The button always takes the folder that is open and says its name;
// Qt's fallback dialog took a subfolder it had highlighted by itself.
UiDialog {
    id: picker
    Theme { id: theme }
    property url currentFolder: home
    readonly property url selectedFolder: currentFolder
    property string acceptLabel: "Bu klasörü seç"
    property bool homeAllowed: true
    property string homeNote: "Ev klasörünün tamamı seçilemez; içinden bir klasör açın."
    readonly property url home: StandardPaths.writableLocation(StandardPaths.HomeLocation)
    readonly property string path: pathOf(currentFolder)
    readonly property bool acceptable: homeAllowed || (path !== pathOf(home) && path !== "/")
    readonly property var places: {
        var out = [{ name: "Ev", url: home }]
        var kinds = [[StandardPaths.DocumentsLocation, "Belgeler"], [StandardPaths.DownloadLocation, "İndirilenler"], [StandardPaths.DesktopLocation, "Masaüstü"]]
        for (var i = 0; i < kinds.length; i++) {
            if (String(StandardPaths.locate(kinds[i][0], ".", StandardPaths.LocateDirectory)).length > 0
                    && pathOf(StandardPaths.writableLocation(kinds[i][0])) !== pathOf(home))
                out.push({ name: kinds[i][1], url: StandardPaths.writableLocation(kinds[i][0]) })
        }
        return out
    }

    function pathOf(u) { return decodeURIComponent(String(u).replace(/^file:\/\//, "")).replace(/(.)\/$/, "$1") || "/" }
    // Opens where the reader's documents are, and later where they last were
    property bool visited: false
    onAboutToShow: {
        if (!visited && places.length > 1 && places[1].name === "Belgeler") currentFolder = places[1].url
        visited = true
    }

    glyph: "layers"
    preferredWidth: 620
    parent: Overlay.overlay
    anchors.centerIn: parent
    footer: UiDialogActions {
        ActionButton { text: "Vazgeç"; onClicked: picker.reject() }
        ActionButton {
            objectName: "folderPickerAccept"
            text: picker.acceptLabel
            primary: true
            enabled: picker.acceptable
            onClicked: picker.accept()
        }
    }

    FolderListModel {
        id: folders
        folder: picker.currentFolder
        showFiles: false
        showDotAndDotDot: false
        sortCaseSensitive: false
    }

    contentItem: ColumnLayout {
        spacing: 10
        Flow {
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: picker.places
                delegate: ActionButton {
                    required property var modelData
                    compact: true
                    quiet: picker.path !== picker.pathOf(modelData.url)
                    text: modelData.name
                    onClicked: picker.currentFolder = modelData.url
                }
            }
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "folderPickerUp"
                compact: true
                text: "Üst klasör"
                enabled: picker.path !== "/"
                onClicked: picker.currentFolder = folders.parentFolder
            }
            Text {
                objectName: "folderPickerPath"
                Layout.fillWidth: true
                text: picker.path
                elide: Text.ElideMiddle
                textFormat: Text.PlainText
                color: theme.text
                font.pixelSize: theme.fontBody
                font.weight: Font.DemiBold
            }
        }
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 280
            radius: theme.radiusControl
            color: theme.surfaceAlt
            border.color: theme.borderSubtle
            ListView {
                id: list
                objectName: "folderPickerList"
                anchors { fill: parent; margins: 4 }
                clip: true
                focus: true
                activeFocusOnTab: true
                currentIndex: -1
                boundsBehavior: Flickable.StopAtBounds
                model: folders
                ScrollBar.vertical: ScrollBar {}
                Keys.onReturnPressed: if (currentItem) currentItem.enter()
                delegate: Rectangle {
                    id: row
                    required property string fileName
                    required property url fileUrl
                    required property int index
                    function enter() { list.currentIndex = -1; picker.currentFolder = fileUrl }
                    objectName: "folderPickerRow"
                    width: ListView.view.width
                    height: 36
                    radius: theme.radiusControl
                    color: area.containsMouse || ListView.isCurrentItem ? theme.selectedBg : "transparent"
                    Accessible.role: Accessible.ListItem
                    Accessible.name: fileName + " klasörünü aç"
                    RowLayout {
                        anchors { fill: parent; leftMargin: 10; rightMargin: 14 }
                        spacing: 10
                        Text { Layout.fillWidth: true; text: row.fileName; elide: Text.ElideRight; textFormat: Text.PlainText; color: theme.text; font.pixelSize: theme.fontBody }
                        LineIcon { Layout.preferredWidth: 14; Layout.preferredHeight: 14; kind: "right"; ink: theme.muted }
                    }
                    MouseArea { id: area; anchors.fill: parent; hoverEnabled: true; onClicked: row.enter() }
                }
            }
            Text {
                anchors.centerIn: parent
                visible: folders.status === FolderListModel.Ready && folders.count === 0
                text: "Bu klasörün içinde başka klasör yok."
                textFormat: Text.PlainText
                color: theme.muted
                font.pixelSize: theme.fontSmall
            }
        }
        Text {
            Layout.fillWidth: true
            text: picker.acceptable ? "Seçilecek klasör: " + (picker.path.split("/").pop() || "/") : picker.homeNote
            elide: Text.ElideRight
            textFormat: Text.PlainText
            color: picker.acceptable ? theme.textSecondary : theme.warning
            font.pixelSize: theme.fontSmall
        }
    }
}
