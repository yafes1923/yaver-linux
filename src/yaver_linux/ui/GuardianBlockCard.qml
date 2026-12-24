import QtQuick
import QtQuick.Layouts

// 6-Block Plain-Turkish Guardian Overview Card (calm borders, minimal visual clutter)
// Part of HealthSecurityPage; "root" and "theme" are that page's.
SurfaceCard {
    id: blk
    required property var blockData
    readonly property string bid: String(blockData.id || "")
    readonly property string tier: String(blockData.tier || "clean")
    readonly property color toneInk: root.tierColor(blk.tier)
    readonly property int itemCount: Number(blockData.count || 0)
    objectName: "guardianBlock_" + blk.bid
    Layout.fillWidth: true
    Layout.fillHeight: true
    Layout.preferredWidth: 1
    implicitHeight: blkCol.implicitHeight + 28
    radius: 14
    border.width: 1
    border.color: blk.tier === "critical" ? theme.dangerBorder : theme.border

    ColumnLayout {
        id: blkCol
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
        spacing: 9

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Rectangle {
                width: 34; height: 34; radius: 9
                color: blk.tier === "unverified"
                    ? theme.surfaceAlt
                    : Qt.rgba(blk.toneInk.r, blk.toneInk.g, blk.toneInk.b, 0.11)
                LineIcon {
                    anchors.centerIn: parent
                    width: 17; height: 17
                    kind: root.blockIconKind(blk.bid)
                    ink: blk.toneInk
                }
            }
            Text {
                Layout.fillWidth: true
                text: String(blk.blockData.title_tr || "")
                color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
            Rectangle {
                objectName: "guardianBlockCount_" + blk.bid
                radius: 8; implicitHeight: 22; implicitWidth: blkCntTxt.implicitWidth + 14
                color: blk.tier === "unverified"
                    ? theme.surfaceAlt
                    : Qt.rgba(blk.toneInk.r, blk.toneInk.g, blk.toneInk.b, 0.12)
                border.width: 1
                border.color: blk.tier === "unverified"
                    ? theme.border
                    : Qt.rgba(blk.toneInk.r, blk.toneInk.g, blk.toneInk.b, 0.34)
                Text {
                    id: blkCntTxt
                    anchors.centerIn: parent
                    text: blk.blockData.badge_tr ? String(blk.blockData.badge_tr)
                        : (blk.itemCount > 0 ? (String(blk.itemCount) + " · " + root.tierLabel(blk.tier)) : root.tierLabel(blk.tier))
                    color: blk.toneInk; font.pixelSize: 12; font.weight: Font.DemiBold
                    textFormat: Text.PlainText
                }
            }
        }

        Text {
            objectName: "guardianBlockHeadline_" + blk.bid
            Layout.fillWidth: true
            text: String(blk.blockData.headline_tr || "")
            color: theme.text; font.pixelSize: 13; font.weight: Font.Medium
            wrapMode: Text.WordWrap; textFormat: Text.PlainText
        }
        Text {
            objectName: "guardianBlockDetail_" + blk.bid
            Layout.fillWidth: true
            visible: Boolean(blk.blockData.detail_tr) && String(blk.blockData.detail_tr) !== String(blk.blockData.headline_tr || "")
            text: String(blk.blockData.detail_tr || "")
            color: theme.textSecondary; font.pixelSize: 12
            wrapMode: Text.WordWrap; textFormat: Text.PlainText
        }
        // Önem derecesi, mevcut sistem riski ve güncelleme durumu ayrı satırlar
        Repeater {
            model: blk.blockData.facts_tr || []
            delegate: Text {
                required property var modelData
                Layout.fillWidth: true
                text: String(modelData)
                color: theme.text; font.pixelSize: 12
                wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
        }

        // Compact plain-Turkish preview items (max 3)
        ColumnLayout {
            Layout.fillWidth: true
            visible: (blk.blockData.items_preview || []).length > 0
            spacing: 4
            Repeater {
                model: (blk.blockData.items_preview || []).slice(0, 3)
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 6
                    readonly property string previewTier: modelData.kind === "standby_kernel"
                        ? "attention"
                        : String(modelData.severity_tier || blk.tier)
                    Rectangle {
                        width: 6; height: 6; radius: 3
                        color: root.tierColor(previewTier)
                        Layout.alignment: Qt.AlignTop; Layout.topMargin: 5
                    }
                    Text {
                        Layout.fillWidth: true
                        text: {
                            if (modelData.label_tr) return String(modelData.label_tr)
                            if (modelData.short_title) return String(modelData.short_title)
                            if (modelData.title_tr) return String(modelData.title_tr)
                            if (modelData.plain_what) return String(modelData.plain_what)
                            if (modelData.name && modelData.new_version) return String(modelData.name) + " (yeni sürüm mevcut)"
                            if (modelData.name) return String(modelData.name)
                            if (modelData.package) return String(modelData.package)
                            return ""
                        }
                        color: theme.muted; font.pixelSize: 12
                        wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                        textFormat: Text.PlainText
                    }
                }
            }
        }

        Item { Layout.fillHeight: true }

        Flow {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "guardianBlockDetailBtn_" + blk.bid
                compact: true
                primary: blk.bid === "recommended_safe_actions"
                enabled: !backend.automation.busy
                text: root.blockDetailLabel(blk.bid)
                onClicked: root.openBlockDetail(blk.bid)
            }
            ActionButton {
                objectName: "guardianBlockInvestigateBtn_" + blk.bid
                compact: true; quiet: true
                enabled: !backend.automation.busy
                text: "Yaver ile incele"
                onClicked: backend.automation.investigateGuardianBlockWithYaver(blk.bid)
            }
        }
    }
}
