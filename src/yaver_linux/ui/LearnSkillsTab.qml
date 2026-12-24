import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// The skills in their six groups. Shown by LearningCenterPage, whose `root`, `lrn` and `theme` it uses.
UiScrollView {
    id: skillsScroll
    objectName: "skillsScrollView"
    contentWidth: availableWidth

    // 86 cards at once froze the tab for a second. Two are built per frame, from the top; Qt's asynchronous loading
    // warned about every card still unfinished when the tab was left.
    property int cardsBuilt: 6
    readonly property int cardsTotal: root.visibleSkillCategoryGroups.reduce((sum, group) => sum + (group.items || []).length, 0)
    Timer {
        interval: 16
        repeat: true
        running: skillsScroll.cardsBuilt < skillsScroll.cardsTotal
        onTriggered: skillsScroll.cardsBuilt += 2
    }

    ColumnLayout {
        width: Math.max(0, skillsScroll.availableWidth - 10)
        spacing: 12

        // Arama, ortam bilgisi ve 6 kategori filtresi
        SurfaceCard {
            objectName: "skillsHeaderCard"
            Layout.fillWidth: true
            implicitHeight: skHeadCol.implicitHeight + 28

            ColumnLayout {
                id: skHeadCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                spacing: 10

                Flow {
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        width: Math.min(parent.width, Math.max(220, parent.width - 210))
                        text: "Yaver'in kullandığı beceriler 6 ana kategoride düzenlenir. Zorunlu temel ve korunan beceriler silinemez; yalnızca etkinleştirilebilir veya kapatılabilir."
                        color: theme.textSecondary
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                    Rectangle {
                        implicitWidth: envVerTxt.implicitWidth + 16
                        implicitHeight: 24
                        radius: 9
                        readonly property bool isVer: Boolean(root.envSummary && root.envSummary.verified_on_current_os)
                        readonly property color tc: isVer ? theme.success : theme.accent
                        color: Qt.rgba(tc.r, tc.g, tc.b, 0.14)
                        border.width: 1
                        border.color: Qt.rgba(tc.r, tc.g, tc.b, 0.40)
                        Text {
                            id: envVerTxt
                            anchors.centerIn: parent
                            text: String((root.envSummary && root.envSummary.verification_badge_tr) || "6 Beceri Kategorisi")
                            color: parent.tc
                            font.pixelSize: 12
                            font.weight: Font.DemiBold
                            textFormat: Text.PlainText
                        }
                    }
                }

                UiSearchField {
                    objectName: "skillsSearchField"
                    Layout.fillWidth: true
                    placeholderText: "Becerilerde ara (ör. dosya, tarayıcı, haber, sistem, yedek)..."
                    text: lrn ? String(lrn.skillSearchQuery || "") : ""
                    onTextEdited: if (lrn) lrn.setSkillSearchQuery(text)
                }

                Flow {
                    objectName: "skillCategoryFilterFlow"
                    Layout.fillWidth: true
                    spacing: 6

                    TabAction {
                        objectName: "skillCat_all"
                        text: "Tüm kategoriler"
                        selected: root.selectedSkillCategoryKey === "all"
                        onClicked: root.selectedSkillCategoryKey = "all"
                    }

                    Repeater {
                        model: root.skillCategoryGroups
                        delegate: TabAction {
                            chip: true
                            required property var modelData
                            objectName: "skillCat_" + String(modelData.category_key || "")
                            text: String(modelData.category_label_tr || "") + " (" + String((modelData.items || []).length) + ")"
                            selected: root.selectedSkillCategoryKey === String(modelData.category_key || "")
                            onClicked: root.selectedSkillCategoryKey = String(modelData.category_key || "")
                        }
                    }
                }
            }
        }

        // 6 kategori grubu
        Repeater {
            objectName: "skillCategoryGroupsRepeater"
            model: root.visibleSkillCategoryGroups.length
            delegate: SurfaceCard {
                id: skillGroupCard
                required property int index
                readonly property var modelData: root.visibleSkillCategoryGroups[index] || ({})
                objectName: "skillCategoryGroup_" + String(modelData.category_key || "")
                Layout.fillWidth: true
                implicitHeight: catGroupCol.implicitHeight + 28
                readonly property var groupItems: modelData.items || []
                readonly property int cardsAbove: root.visibleSkillCategoryGroups.slice(0, index).reduce((sum, group) => sum + (group.items || []).length, 0)

                ColumnLayout {
                    id: catGroupCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            objectName: "skillCategoryTitle_" + String(modelData.category_key || "")
                            Layout.fillWidth: true
                            text: String(modelData.category_label_tr || "Beceri Grubu")
                            color: theme.text
                            font.pixelSize: 15
                            font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap
                            textFormat: Text.PlainText
                        }
                        Text {
                            text: String(skillGroupCard.groupItems.length) + " beceri"
                            color: theme.muted
                            font.pixelSize: 12
                            textFormat: Text.PlainText
                        }
                    }

                    Text {
                        visible: skillGroupCard.groupItems.length === 0
                        Layout.fillWidth: true
                        text: "Bu kategoride mevcut filtreye uyan beceri yok."
                        color: theme.muted
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }

                    Repeater {
                        model: skillGroupCard.groupItems.length
                        delegate: Loader {
                            id: skillSlot
                            required property int index
                            readonly property var modelData: skillGroupCard.groupItems[index] || ({})
                            Layout.fillWidth: true
                            Layout.preferredHeight: item ? item.implicitHeight : 128
                            active: skillGroupCard.cardsAbove + index < skillsScroll.cardsBuilt
                            sourceComponent: SkillCard { modelData: skillSlot.modelData }
                        }
                    }
                }
            }
        }
    }
}
