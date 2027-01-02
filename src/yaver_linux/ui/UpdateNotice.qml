import QtQuick
import QtQuick.Layouts

// One notice for an app update. Optional: a small card in the corner that can wait or be declined for good.
// Mandatory: it covers the window until the update is in; the old version is not used further.
Item {
    id: notice
    objectName: "appUpdateNotice"
    Theme { id: theme }
    property var updates: null
    property bool busy: false        // a running task is finished first
    property bool quiet: false       // full screen: an optional update does not disturb
    property real cardTop: 0
    signal detailsRequested()

    readonly property bool installing: !!updates && updates.installing
    readonly property bool restart: !!updates && updates.restartRequired
    readonly property bool blocking: !!updates && updates.mandatoryActive && !busy
    readonly property bool shown: !!updates && (blocking || (updates.bannerVisible && !quiet && !updates.mandatoryActive))
    readonly property string problem: updates && !installing ? updates.errorMessage : ""
    visible: shown || card.opacity > 0.01

    Rectangle {
        objectName: "updateBlocker"
        anchors.fill: parent
        visible: notice.blocking
        color: theme.background
        focus: visible
        onVisibleChanged: if (visible) forceActiveFocus()
        Keys.onPressed: function(event) { event.accepted = true }
        MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons; onWheel: function(wheel) { wheel.accepted = true } }
    }

    Rectangle {
        id: card
        objectName: "appUpdateBanner"
        width: Math.min(notice.blocking ? 480 : 380, notice.width - 32)
        height: body.implicitHeight + 36
        x: notice.blocking ? (notice.width - width) / 2 : notice.width - width - 22
        y: (notice.blocking ? (notice.height - height) / 2 : notice.cardTop) + slide
        property real slide: notice.shown ? 0 : -14
        opacity: notice.shown ? 1 : 0
        enabled: notice.shown
        radius: 16
        color: theme.stageCard
        border.color: theme.border
        Behavior on slide { NumberAnimation { duration: 260; easing.type: Easing.OutCubic } }
        Behavior on opacity { NumberAnimation { duration: 200 } }
        MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons }

        ColumnLayout {
            id: body
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 18
            spacing: 12

            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                Rectangle {
                    Layout.alignment: Qt.AlignTop
                    implicitWidth: 38; implicitHeight: 38; radius: 11
                    color: theme.controlSoft
                    LineIcon { anchors.centerIn: parent; width: 20; height: 20; kind: notice.restart ? "refresh" : "download"; ink: notice.blocking ? theme.danger : theme.accent }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3
                    Text {
                        objectName: "appUpdateBannerTitle"
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                        text: !notice.updates ? "" : notice.restart ? "Güncelleme kuruldu"
                            : notice.installing ? "Yaver " + notice.updates.availableVersion + " kuruluyor"
                            : notice.blocking ? "Devam etmek için güncelle" : "Yaver " + notice.updates.availableVersion + " hazır"
                    }
                    Text {
                        objectName: "appUpdateBannerMeta"
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        color: theme.muted; font.pixelSize: 12
                        text: !notice.updates ? "" : notice.restart ? "Yeni sürüm Yaver yeniden açılınca başlar."
                            : [notice.updates.updateLevelLabel, notice.updates.updateSizeText, "şu an " + notice.updates.currentVersion].filter(Boolean).join("  ·  ")
                    }
                }
            }

            Text {
                objectName: "updateBlockerReason"
                visible: notice.blocking && !notice.restart
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: theme.textSecondary; font.pixelSize: 13
                text: "Bu sürüm önemli bir güvenlik ya da sistem sorununu gideriyor. Eski sürümle devam edilemez. Hesapların, hafızan ve ayarların korunur."
            }
            Repeater {
                model: notice.updates && !notice.installing && !notice.restart ? notice.updates.summaryPoints : []
                RowLayout {
                    required property string modelData
                    Layout.fillWidth: true
                    spacing: 9
                    Rectangle { Layout.alignment: Qt.AlignTop; Layout.topMargin: 7; implicitWidth: 4; implicitHeight: 4; radius: 2; color: theme.accent }
                    Text {
                        Layout.fillWidth: true
                        text: parent.modelData; textFormat: Text.PlainText
                        wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                        color: theme.textSecondary; font.pixelSize: 13
                    }
                }
            }
            Text {
                objectName: "appUpdateBannerSubtitle"
                visible: text.length > 0
                Layout.fillWidth: true
                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                color: notice.installing ? theme.muted : theme.warning; font.pixelSize: 12
                text: !notice.updates ? "" : notice.installing ? notice.updates.stageMessage : notice.problem
            }
            UiProgress {
                objectName: "bannerUpdateProgress"
                visible: notice.installing
                Layout.fillWidth: true; from: 0; to: 1
                value: notice.updates ? notice.updates.progress : 0
            }

            Flow {
                Layout.fillWidth: true
                spacing: 8
                visible: !notice.installing
                ActionButton {
                    objectName: "bannerRestartAppBtn"
                    visible: notice.restart
                    text: "Yaver'i yeniden başlat"; primary: true
                    onClicked: notice.updates.restartNow()
                }
                ActionButton {
                    objectName: "bannerUpdateNowBtn"
                    visible: !notice.restart
                    text: notice.problem.length > 0 ? "Yeniden dene" : "İndir ve güncelle"
                    primary: true
                    enabled: !!notice.updates && !notice.updates.checking && !notice.busy
                    onClicked: notice.updates.startUpdate()
                }
                ActionButton {
                    objectName: "bannerUpdateLaterBtn"
                    visible: !notice.blocking && !notice.restart
                    text: "Daha sonra"; quiet: true
                    onClicked: notice.updates.dismissForNow()
                }
                ActionButton {
                    objectName: "bannerUpdateDetailsBtn"
                    visible: !notice.restart && !notice.blocking
                    text: "Yenilikler"; quiet: true
                    onClicked: notice.detailsRequested()
                }
                ActionButton {
                    objectName: "updateBlockerQuitBtn"
                    visible: notice.blocking && !notice.restart
                    text: "Yaver'i kapat"; quiet: true
                    onClicked: notice.updates.quitApp()
                }
            }
            Text {
                objectName: "bannerSkipVersion"
                visible: !notice.blocking && !notice.restart && !notice.installing
                text: "Bu sürümü istemiyorum"
                color: skipArea.containsMouse || activeFocus ? theme.text : theme.muted
                font.pixelSize: 12; font.underline: skipArea.containsMouse || activeFocus
                activeFocusOnTab: true
                Accessible.role: Accessible.Button
                Accessible.name: text
                Accessible.onPressAction: notice.updates.skipVersion()
                Keys.onReturnPressed: notice.updates.skipVersion()
                Keys.onSpacePressed: notice.updates.skipVersion()
                MouseArea { id: skipArea; anchors.fill: parent; anchors.margins: -4; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: notice.updates.skipVersion() }
            }
        }
    }
}
