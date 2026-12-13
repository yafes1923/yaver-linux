import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

CollapsibleCard {
    id: mcpCard
    Theme { id: theme }
    objectName: "mcpSettingsCard"
    Layout.fillWidth: true
    title: "MCP Araç Sunucuları"
    subtitle: "İzinli yerel araç sunucuları, keşfedilen araçlar ve güvenlik sınırları"
    glyph: "terminal"
    expanded: false

    ColumnLayout {
        Layout.fillWidth: true
        spacing: 8

        Text {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            color: theme.muted
            font.pixelSize: 12
            text: "MCP sunucuları yalnızca açıkça yapılandırıldığında ve etkinleştirildiğinde bağlanır. Tüm MCP araçları Sadece Öneri / Tam Yetki modu ve onay kapılarına tabidir; sunucu yanıtları güvenilmeyen veri olarak yalıtılır."
        }

        StatusBadge {
            objectName: "mcpStatusBadge"
            Layout.fillWidth: true
            visible: backend.agent && backend.agent.mcpStatus.length > 0
            text: backend.agent ? backend.agent.mcpStatus : ""
        }

        EmptyState {
            objectName: "mcpEmptyState"
            Layout.fillWidth: true
            visible: !backend.agent || backend.agent.mcpServers.length === 0
            text: "Henüz yapılandırılmış MCP sunucusu yok. Güvenilmeyen sunucular otomatik kurulmaz veya başlatılmaz."
        }

        Repeater {
            model: backend.agent ? backend.agent.mcpServers : []
            delegate: SurfaceCard {
                required property var modelData
                objectName: "mcpServerRow"
                Layout.fillWidth: true
                implicitHeight: rowCol.implicitHeight + 22
                color: theme.surface
                border.color: modelData.connected ? theme.accentBorder : theme.border

                ColumnLayout {
                    id: rowCol
                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                    anchors.margins: 11
                    spacing: 5

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Rectangle {
                            width: 8; height: 8; radius: 4
                            color: modelData.connected ? theme.success : (modelData.lastError ? theme.danger : theme.subtle)
                        }
                        Text {
                            Layout.fillWidth: true
                            text: modelData.name + " · " + (modelData.connected ? "Bağlı (" + modelData.toolCount + " araç)" : (modelData.enabled ? "Bağlı değil" : "Devre dışı"))
                            color: theme.text
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                            textFormat: Text.PlainText
                        }
                        ActionButton {
                            compact: true
                            quiet: modelData.connected
                            text: modelData.connected ? "Bağlantıyı kes" : "Bağlan"
                            enabled: modelData.enabled && !backend.agent.busy
                            onClicked: {
                                if (modelData.connected) backend.agent.disconnectMcpServer(modelData.name)
                                else backend.agent.connectMcpServer(modelData.name)
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        color: theme.muted
                        font.pixelSize: 11
                        textFormat: Text.PlainText
                        text: "Protokol: " + (modelData.protocolVersion || "—")
                            + " · Varsayılan risk: R" + modelData.defaultRisk
                            + (modelData.description ? " · " + modelData.description : "")
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: (modelData.tools || []).length > 0
                        wrapMode: Text.WordWrap
                        color: theme.textSecondary
                        font.pixelSize: 11
                        textFormat: Text.PlainText
                        text: "Araçlar: " + (modelData.tools || []).join(", ")
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: (modelData.lastError || "").length > 0
                        wrapMode: Text.WordWrap
                        color: theme.danger
                        font.pixelSize: 11
                        textFormat: Text.PlainText
                        text: "Son hata: " + modelData.lastError
                    }
                }
            }
        }
    }
}
