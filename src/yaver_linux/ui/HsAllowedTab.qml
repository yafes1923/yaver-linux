import QtQuick
import QtQuick.Layouts

// Part of HealthSecurityPage; "root" and "theme" are that page's.
UiScrollView {
    id: permScroll
    ColumnLayout {
        width: permScroll.availableWidth - 4
        spacing: 10

        SurfaceCard {
            Layout.fillWidth: true
            implicitHeight: pIntro.implicitHeight + 24
            ColumnLayout {
                id: pIntro
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                spacing: 4
                Text { text: "İzin Verilen Uygulamalar"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                Text {
                    Layout.fillWidth: true
                    text: "İzinler yalnızca belirli uygulama ve erişim kapsamı için geçerlidir. Python, bash veya node gibi genel yorumlayıcılara asla toplu kalıcı izin verilmez. Buradan istediğiniz izni tek tıkla geri alabilirsiniz."
                    color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                }
            }
        }

        EmptyState {
            objectName: "permissionsEmptyState"
            Layout.fillWidth: true
            visible: root.permissionsList.length === 0
            glyph: "lock"
            text: "Şu anda tanımlı kalıcı veya geçici uygulama izni bulunmuyor."
        }

        Repeater {
            model: root.permissionsList
            delegate: SurfaceCard {
                required property var modelData
                objectName: "permissionItem_" + (modelData.id || "")
                Layout.fillWidth: true
                implicitHeight: pCol.implicitHeight + 24
                ColumnLayout {
                    id: pCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                    spacing: 6
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        LineIcon { width: 18; height: 18; kind: "lock"; ink: theme.accent }
                        Text {
                            Layout.fillWidth: true
                            text: (modelData.app_name || "Uygulama") + " · " + (modelData.scope_tr || "")
                            color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        ActionButton {
                            objectName: "revokePerm_" + (modelData.id || "")
                            compact: true; tone: "danger"
                            text: "İzni geri al"
                            onClicked: backend.automation.revokeGuardianPermission(modelData.id)
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Tür: " + (modelData.grant_type_tr || "") + " · Verildi: " + (modelData.created_at_tr || "—")
                            + " · Geçerlilik: " + (modelData.expires_at_tr || "Süresiz")
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: Boolean(modelData.reason_tr)
                        text: String(modelData.reason_tr || "")
                        color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                    }
                }
            }
        }
        Item { Layout.preferredHeight: 6 }
    }
}
