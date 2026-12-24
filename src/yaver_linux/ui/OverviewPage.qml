import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: overview
    Theme { id: theme }
    property var rootDialog: null
    property bool animate: true
    spacing: 4

    ConversationHeader {
        id: overviewHeader
        Layout.fillWidth: true
        rootDialog: overview.rootDialog
        greeted: chatPanel.empty
        onOpenHistoryRequested: chatPanel.openHistoryDialog()
    }

    RowLayout {
        id: content
        Layout.fillWidth: true
        Layout.fillHeight: true
        spacing: 10

        ChatPanel {
            id: chatPanel
            Layout.fillWidth: true
            Layout.fillHeight: true
        }

        Loader {
            id: panel
            active: backend.orbPanelOpen && overview.visible
            visible: active
            Layout.preferredWidth: Math.max(152, Math.min(224, content.width * .195))
            Layout.fillHeight: true
            sourceComponent: Rectangle {
                id: jarvisPanel
                objectName: "jarvisIdentity"
                color: theme.surface
                border.color: theme.border
                radius: theme.radiusCard



                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 10

                    // Cohesive center block: Orb -> Yaver + voice status -> compact connection/model/search info + small details control
                    Item { Layout.fillHeight: true }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 7

                        Orb {
                            Layout.alignment: Qt.AlignHCenter
                            width: Math.min(jarvisPanel.width - 24, Math.max(128, jarvisPanel.height * .34))
                            height: width
                            Layout.preferredWidth: width
                            Layout.preferredHeight: height
                            running: overview.animate
                            busy: backend.busy
                            voiceState: backend.voice.state
                            inputLevel: backend.voice.inputLevel
                            outputLevel: backend.voice.outputLevel
                            quality: backend.animationQuality
                        }
                        Text {
                            objectName: "jarvisPanelTitle"
                            Layout.alignment: Qt.AlignHCenter
                            text: "Yaver"
                            color: theme.accent
                            font.pixelSize: 18
                            font.weight: Font.DemiBold
                        }
                        Text {
                            objectName: "orbVoiceStatus"
                            Layout.fillWidth: true
                            text: backend.voice.state === "error"
                                ? (backend.voice.status.indexOf("Hata") >= 0 ? backend.voice.status : "Hata oluştu · " + backend.voice.status)
                                : (backend.voice.state === "idle" && backend.busy
                                   ? (backend.network.searchBusy ? "Kaynaklar aranıyor…" : "Yanıt hazırlanıyor")
                                   : (!backend.busy && backend.voice.state === "thinking"
                                      ? "Dinlemiyor"
                                      : (!backend.busy && backend.voice.state === "synthesizing"
                                         ? "Ses hazırlanıyor…"
                                         : backend.voice.displayState)))
                            textFormat: Text.PlainText
                            color: backend.voice.state === "error" ? theme.danger : theme.textSecondary
                            horizontalAlignment: Text.AlignHCenter
                            wrapMode: Text.Wrap
                            font.pixelSize: 12
                        }

                        // Compact status directly underneath Yaver identity (not pushed to bottom)
                        Rectangle {
                            Layout.fillWidth: true
                            Layout.topMargin: 6
                            Layout.bottomMargin: 2
                            height: 1
                            color: theme.borderSubtle
                        }
                        ColumnLayout {
                            objectName: "jarvisPanelStatusStrip"
                            Layout.fillWidth: true
                            spacing: 4

                            Text {
                                objectName: "panelModelStatus"
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignHCenter
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                font.pixelSize: 12
                                color: backend.authenticated && backend.modelWarning.length > 0 ? theme.danger : theme.textSecondary
                                text: backend.providerBadgeText
                                Accessible.name: text
                            }
                            Text {
                                objectName: "panelSelectedModel"
                                visible: backend.authenticated && backend.selectedModelLabel.length > 0
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignHCenter
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                font.pixelSize: 12
                                color: theme.muted
                                text: backend.selectedModelLabel
                                Accessible.name: text
                            }
                            Text {
                                objectName: "panelSearchModeStatus"
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignHCenter
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                font.pixelSize: 12
                                color: theme.subtle
                                text: (backend.network.searchRoutingMode === "auto" ? "Arama: Otomatik" : "Arama: Manuel")
                                    + (backend.network.mainSearchProviderLabel ? " · " + backend.network.mainSearchProviderLabel : "")
                                Accessible.name: text
                            }
                            ResearchStatus {
                                Layout.fillWidth: true
                                Layout.topMargin: 3
                                compactPanel: true
                            }
                        }
                    }
                    Item { Layout.fillHeight: true }
                }
            }
        }
    }
}
