import QtQuick
import QtQuick.Layouts

// Part of HealthSecurityPage; "root" and "theme" are that page's.
UiScrollView {
    id: quarScroll
    ColumnLayout {
        width: quarScroll.availableWidth - 4
        spacing: 10

        SurfaceCard {
            Layout.fillWidth: true
            implicitHeight: qIntro.implicitHeight + 24
            ColumnLayout {
                id: qIntro
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                spacing: 4
                Text { text: "Karantina Kasası"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                Text {
                    Layout.fillWidth: true
                    text: "Karantinaya alınan dosyalar silinmeden güvenli bir klasöre taşınır ve otomatik çalışmaları engellenir. Her öğeyi Yaver ile inceleyebilir, özgün konumuna geri yükleyebilir veya açık onay vererek kalıcı silebilirsiniz."
                    color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                }
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Text {
                text: "Aktif Karantina"
                color: theme.text
                font.pixelSize: 13
                font.weight: Font.DemiBold
            }
            Text {
                text: root.quarantineActiveItems.length > 0
                    ? ("(" + root.quarantineActiveItems.length + " dosya)")
                    : ""
                color: theme.muted
                font.pixelSize: 12
                visible: text.length > 0
            }
            Item { Layout.fillWidth: true }
        }

        EmptyState {
            objectName: "quarantineEmptyState"
            Layout.fillWidth: true
            visible: root.quarantineActiveItems.length === 0
            glyph: "shield"
            text: "Karantinada dosya bulunmuyor"
        }

        Repeater {
            model: root.quarantineActiveItems
            delegate: SurfaceCard {
                id: qCard
                required property var modelData
                property bool evOpen: false
                readonly property string qTier: "attention"
                readonly property color qTone: theme.warning
                objectName: "quarantineItem_" + (modelData.id || "")
                Layout.fillWidth: true
                implicitHeight: qCol.implicitHeight + 28
                border.color: theme.border
                ColumnLayout {
                    id: qCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                    spacing: 10
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            Layout.fillWidth: true
                            text: modelData.name || modelData.id || ""
                            color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        Rectangle {
                            radius: 8; implicitHeight: 22; implicitWidth: qStLbl.implicitWidth + 14
                            color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.13)
                            border.width: 1
                            border.color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.36)
                            Text {
                                id: qStLbl
                                anchors.centerIn: parent
                                text: modelData.status_tr || "Karantinada"
                                color: theme.warning
                                font.pixelSize: 11; font.weight: Font.DemiBold
                            }
                        }
                    }

                    SimpleFindingBody {
                        affectsSummary: String(modelData.reason_tr || "Şüpheli dosya yalıtıldı ve çalıştırılması engellendi.")
                            + (modelData.isolation_tr ? " (" + modelData.isolation_tr + ")" : "")
                        whatToDo: String(modelData.next_step_tr || "Dosyayı tanıyorsanız geri yükleyebilir, tanımıyorsanız Yaver ile inceleyip kalıcı silebilirsiniz.")
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        ActionButton {
                            objectName: "restoreQuarantine_" + (modelData.id || "")
                            compact: true; primary: true
                            visible: Boolean(modelData.can_restore)
                            enabled: visible && !backend.automation.busy
                            text: "Geri yükle"
                            onClicked: backend.automation.restoreQuarantineItem(modelData.id)
                        }
                        ActionButton {
                            objectName: "investigateQuarantine_" + (modelData.id || "")
                            compact: true; quiet: true
                            enabled: !backend.automation.busy
                            text: "Yaver ile incele"
                            onClicked: backend.automation.investigateQuarantineItemWithYaver(modelData.id)
                        }
                        ActionButton {
                            objectName: "deleteQuarantine_" + (modelData.id || "")
                            compact: true; quiet: true; tone: "danger"
                            visible: Boolean(modelData.can_delete)
                            enabled: visible && !backend.automation.busy
                            text: "Kalıcı sil"
                            onClicked: {
                                root.pendingDeleteQuarantine = modelData
                                quarantineDeleteDialog.open()
                            }
                        }
                    }
                    ActionButton {
                        compact: true; quiet: true
                        text: qCard.evOpen ? "Teknik ayrıntılar ▴" : "Teknik ayrıntılar ▾"
                        onClicked: qCard.evOpen = !qCard.evOpen
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        visible: qCard.evOpen
                        radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
                        implicitHeight: qEvCol.implicitHeight + 16
                        ColumnLayout {
                            id: qEvCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                            spacing: 4
                            Text {
                                Layout.fillWidth: true
                                text: "Özgün konum: " + (modelData.original_path || "—")
                                    + "\nTarih: " + (modelData.quarantined_at_tr || "—")
                                    + (modelData.size_bytes ? " · Boyut: " + modelData.size_bytes + " bayt" : "")
                                    + (modelData.sha256 ? "\nSHA-256: " + String(modelData.sha256) : "")
                                color: theme.muted; font.pixelSize: 11; font.family: "monospace"; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            TextEdit {
                                id: qEvTxt
                                Layout.fillWidth: true
                                readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                                color: theme.textSecondary; font.pixelSize: 11; font.family: "monospace"
                                text: JSON.stringify(modelData.evidence || {}, null, 2)
                            }
                        }
                    }
                }
            }
        }

        // ---- İşlem Geçmişi (Geri yüklenen / kaldırılan kayıtlar — kompakt görünüm) ----
        ColumnLayout {
            objectName: "quarantineHistorySection"
            Layout.fillWidth: true
            Layout.topMargin: 8
            spacing: 6
            visible: root.quarantineHistoryItems.length > 0

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text {
                    text: "İşlem Geçmişi"
                    color: theme.muted
                    font.pixelSize: 13
                    font.weight: Font.DemiBold
                }
                Text {
                    text: "(" + root.quarantineHistoryItems.length + " kayıt)"
                    color: theme.muted
                    font.pixelSize: 12
                }
                Item { Layout.fillWidth: true }
            }

            SurfaceCard {
                Layout.fillWidth: true
                implicitHeight: qHistCol.implicitHeight + 12
                border.color: theme.borderSubtle
                ColumnLayout {
                    id: qHistCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 6 }
                    spacing: 0

                    Repeater {
                        model: root.quarantineHistoryItems
                        delegate: ColumnLayout {
                            id: qHistRow
                            required property var modelData
                            required property int index
                            property bool detailOpen: false
                            readonly property string actionDateText: modelData.restored_at_tr
                                || modelData.deleted_at_tr
                                || modelData.quarantined_at_tr
                                || "—"
                            readonly property color badgeColor: modelData.status === "restored"
                                ? theme.info : theme.muted
                            objectName: "quarantineHistoryItem_" + (modelData.id || "")
                            Layout.fillWidth: true
                            spacing: 0

                            Rectangle {
                                Layout.fillWidth: true
                                height: 1
                                color: theme.borderSubtle
                                visible: qHistRow.index > 0
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                Layout.leftMargin: 8
                                Layout.rightMargin: 6
                                Layout.topMargin: 7
                                Layout.bottomMargin: 7
                                spacing: 8

                                Text {
                                    Layout.fillWidth: true
                                    text: modelData.name || modelData.id || ""
                                    color: theme.textSecondary
                                    font.pixelSize: 12
                                    font.weight: Font.Medium
                                    elide: Text.ElideMiddle
                                    textFormat: Text.PlainText
                                }
                                Rectangle {
                                    radius: 6; implicitHeight: 20; implicitWidth: qHistStLbl.implicitWidth + 12
                                    color: modelData.status === "restored"
                                        ? Qt.rgba(theme.info.r, theme.info.g, theme.info.b, 0.12)
                                        : theme.surfaceAlt
                                    border.width: 1
                                    border.color: modelData.status === "restored"
                                        ? Qt.rgba(theme.info.r, theme.info.g, theme.info.b, 0.30)
                                        : theme.borderSubtle
                                    Text {
                                        id: qHistStLbl
                                        anchors.centerIn: parent
                                        text: modelData.status_tr || (modelData.status === "restored" ? "Geri yüklendi" : (modelData.status === "deleted" ? "Kalıcı silindi" : "Kaldırıldı"))
                                        color: qHistRow.badgeColor
                                        font.pixelSize: 10; font.weight: Font.DemiBold
                                    }
                                }
                                Text {
                                    text: qHistRow.actionDateText
                                    color: theme.muted
                                    font.pixelSize: 11
                                    textFormat: Text.PlainText
                                }
                                ActionButton {
                                    objectName: "quarantineHistoryToggle_" + (modelData.id || "")
                                    compact: true; quiet: true
                                    text: qHistRow.detailOpen ? "Gizle ▴" : "Detay ▾"
                                    onClicked: qHistRow.detailOpen = !qHistRow.detailOpen
                                }
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                Layout.leftMargin: 8
                                Layout.rightMargin: 8
                                Layout.bottomMargin: 8
                                visible: qHistRow.detailOpen
                                radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
                                implicitHeight: qHistDetCol.implicitHeight + 14
                                ColumnLayout {
                                    id: qHistDetCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                    spacing: 6
                                    Text {
                                        Layout.fillWidth: true
                                        text: (modelData.reason_tr ? modelData.reason_tr + "\n" : "")
                                            + "Özgün konum: " + (modelData.original_path || "—")
                                            + "\nKarantina tarihi: " + (modelData.quarantined_at_tr || "—")
                                            + (modelData.restored_at_tr ? "\nGeri yüklendi: " + modelData.restored_at_tr : "")
                                            + (modelData.deleted_at_tr ? "\nKalıcı silindi: " + modelData.deleted_at_tr : "")
                                            + (modelData.size_bytes ? " · Boyut: " + modelData.size_bytes + " bayt" : "")
                                            + (modelData.sha256 ? "\nSHA-256: " + String(modelData.sha256) : "")
                                        color: theme.muted; font.pixelSize: 11; font.family: "monospace"; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    ActionButton {
                                        objectName: "investigateQuarantine_" + (modelData.id || "")
                                        compact: true; quiet: true
                                        enabled: !backend.automation.busy
                                        text: "Yaver ile incele"
                                        onClicked: backend.automation.investigateQuarantineItemWithYaver(modelData.id)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        Item { Layout.preferredHeight: 6 }
    }
}
