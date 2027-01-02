import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// One skill in LearningCenterPage; "root", "theme" and "lrn" are that page's.
Rectangle {
    id: skillItemCard
    required property var modelData
    readonly property string skId: String(modelData.id || modelData.slug || "")
    readonly property string protTier: String(modelData.protection_tier || (modelData.is_bundled ? "core" : "personal")).toLowerCase()
    readonly property bool canDeleteSkill: Boolean(modelData.can_delete) && protTier !== "core" && protTier !== "mandatory" && protTier !== "protected" && !Boolean(modelData.is_bundled)
    readonly property bool isSkillEnabled: (typeof modelData.enabled === "boolean") ? modelData.enabled : (modelData.status === "active")

    objectName: "skillCard_" + skId
    implicitHeight: skItemCol.implicitHeight + 24
    radius: 12
    color: theme.surfaceAlt
    border.width: 1
    border.color: isSkillEnabled ? theme.border : theme.borderSubtle

    ColumnLayout {
        id: skItemCol
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 3
                Text {
                    Layout.fillWidth: true
                    text: String(modelData.name || modelData.title_tr || "Beceri")
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }
            }

            Rectangle {
                implicitWidth: skProtLbl.implicitWidth + 12
                implicitHeight: 22
                radius: 8
                readonly property color ptc: skillItemCard.protTier === "core"
                    ? theme.info
                    : (skillItemCard.protTier === "protected" ? theme.success : theme.accent)
                color: Qt.rgba(ptc.r, ptc.g, ptc.b, 0.14)
                border.width: 1
                border.color: Qt.rgba(ptc.r, ptc.g, ptc.b, 0.38)
                Text {
                    id: skProtLbl
                    anchors.centerIn: parent
                    text: String(modelData.protection_label_tr || (skillItemCard.protTier === "core" ? "Zorunlu temel" : (skillItemCard.protTier === "protected" ? "Korunan" : "Kişisel")))
                    color: parent.ptc
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                    textFormat: Text.PlainText
                }
            }

            PillSwitch {
                objectName: "skillToggle_" + skillItemCard.skId
                checked: skillItemCard.isSkillEnabled
                enabled: modelData.integrity_ok !== false
                onToggled: if (lrn) lrn.setSkillEnabled(skillItemCard.skId, checked)
            }
        }

        // Ne yaptığı
        Text {
            Layout.fillWidth: true
            text: String(modelData.plain_summary_tr || modelData.description_tr || "Bu beceri günlük işlemlerinizi hızlandırır.")
            color: theme.textSecondary
            font.pixelSize: 12
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
        }

        Text {
            objectName: "skillUsage_" + skillItemCard.skId
            visible: text.length > 0
            Layout.fillWidth: true
            text: String(modelData.usage_tr || "")
            color: theme.muted; font.pixelSize: 12
            wrapMode: Text.WordWrap; textFormat: Text.PlainText
        }

        // Örnek kullanıcı komutu
        Rectangle {
            visible: Boolean(modelData.example_command_tr)
            Layout.fillWidth: true
            implicitHeight: exCmdTxt.implicitHeight + 14
            radius: 8
            color: theme.codeBg
            border.width: 1
            border.color: theme.borderSubtle
            Text {
                id: exCmdTxt
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 7 }
                text: "Örnek komut: " + String(modelData.example_command_tr || "")
                color: theme.accentSoft
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }
        }

        // Alt eylemler (zorunlu/korunan becerilerde silme düğmesi YOK!)
        Flow {
            Layout.fillWidth: true
            spacing: 8

            ActionButton {
                visible: Boolean(modelData.technical_details_tr || modelData.content_md)
                compact: true
                quiet: true
                text: root.expandedSkillId === skillItemCard.skId ? "Ayrıntıları gizle" : "Ayrıntıları incele"
                onClicked: root.expandedSkillId = (root.expandedSkillId === skillItemCard.skId ? "" : skillItemCard.skId)
            }

            ActionButton {
                visible: Boolean(modelData.is_evolved)
                compact: true
                quiet: true
                text: "Varsayılana dön"
                onClicked: root.requestConfirm(
                    "reset_bundled_skill",
                    skillItemCard.skId,
                    "Hazır beceriyi varsayılana döndür",
                    "Bu beceri üzerindeki deneyim geliştirmesi kaldırılıp uygulamayla gelen özgün sürüme dönülecek.",
                    false
                )
            }

            ActionButton {
                objectName: "approveSkillBtn_" + skillItemCard.skId
                visible: modelData.status === "candidate" && modelData.integrity_ok !== false
                compact: true
                accentFill: true
                consent: true
                text: "Beceriyi Onayla"
                onClicked: root.requestConfirm(
                    "approve_skill",
                    skillItemCard.skId,
                    "Öğrenilmiş beceriyi etkinleştir",
                    "Bu beceri yol gösterici rehber olarak etkinleştirilecek. Güvenlik ve onay kurallarını değiştiremez.",
                    false
                )
            }

            ActionButton {
                objectName: "deleteSkillBtn_" + skillItemCard.skId
                visible: skillItemCard.canDeleteSkill
                compact: true
                tone: "danger"
                text: "Sil"
                onClicked: root.requestConfirm(
                    "delete_skill",
                    skillItemCard.skId,
                    "Kişisel beceriyi kaldır",
                    "Bu kişisel beceri kalıcı olarak kaldırılacak. Öncesinde yerel kurtarma yedeği saklanır.",
                    true
                )
            }
        }

        Loader {  // the whole skill text; laying out 86 hidden ones froze the tab
            active: root.expandedSkillId === skillItemCard.skId
            visible: active
            Layout.fillWidth: true
            sourceComponent: Rectangle {
                implicitHeight: skTechCol.implicitHeight + 16
                clip: true
                radius: 8
                color: theme.codeBg
                border.width: 1
                border.color: theme.borderSubtle
                ColumnLayout {
                    id: skTechCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                    spacing: 6
                    Text {
                        visible: Boolean(modelData.technical_details_tr)
                        Layout.fillWidth: true
                        text: String(modelData.technical_details_tr || "")
                        color: theme.accentSoft
                        font.family: "monospace"
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                    Text {
                        visible: Boolean(modelData.content_md)
                        Layout.fillWidth: true
                        text: String(modelData.content_md || "")
                        color: theme.textSecondary
                        font.family: "monospace"
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                }
            }
        }
    }
}
