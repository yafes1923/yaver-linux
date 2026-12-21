import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "comparisonCard"
    Theme { id: theme }
    required property var compareData

    readonly property string title: (compareData && compareData.title) ? String(compareData.title) : "Karşılaştırma"
    readonly property string subtitle: (compareData && compareData.subtitle) ? String(compareData.subtitle) : ""
    readonly property string verdict: (compareData && compareData.verdict) ? String(compareData.verdict) : ""
    readonly property var products: (compareData && compareData.products) ? compareData.products : []
    readonly property var featureRows: (compareData && compareData.featureRows) ? compareData.featureRows : []
    readonly property bool compact: card.width > 0 && card.width < 540
    readonly property int gridCols: {
        var count = Math.max(1, products.length)
        if (card.width > 0 && card.width < 540) return 1
        if (card.width > 0 && card.width < 760) return Math.min(2, count)
        return Math.min(3, count)
    }

    function hasRealRating(raw) {
        if (raw === null || raw === undefined) return false
        var s = String(raw).trim()
        if (!s) return false
        var lower = s.toLowerCase()
        if (lower === "-" || lower === "—" || lower === "n/a" || lower === "na"
                || lower === "yok" || lower === "bilinmiyor" || lower === "none"
                || lower === "null" || lower === "0" || lower === "0.0" || lower === "0,0") {
            return false
        }
        return true
    }

    Layout.fillWidth: true
    implicitHeight: mainCol.implicitHeight + 24
    radius: theme.radius
    color: theme.surfaceAlt
    border.width: 1
    border.color: theme.border

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12
        spacing: 10

        // Header
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    Layout.fillWidth: true
                    text: card.title
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap
                }
                Text {
                    visible: card.subtitle.length > 0
                    Layout.fillWidth: true
                    text: card.subtitle
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
            }
            Rectangle {
                visible: card.products.length > 0
                radius: 6
                color: theme.surface
                border.width: 1
                border.color: theme.border
                implicitWidth: cmpBadge.implicitWidth + 12
                implicitHeight: 22
                Text {
                    id: cmpBadge
                    anchors.centerIn: parent
                    text: card.products.length + " Seçenek"
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: 10
                    font.weight: Font.Medium
                }
            }
        }

        // Responsive product cards grid (side-by-side <=3 options on wide, single column on narrow)
        GridLayout {
            objectName: "comparisonGrid"
            Layout.fillWidth: true
            columns: card.gridCols
            columnSpacing: 10
            rowSpacing: 10

            Repeater {
                model: card.products
                delegate: Rectangle {
                    id: prodCard
                    required property var modelData
                    property string resolvedThumb: ""
                    readonly property string rawImg: String(modelData.imageUrl || "")
                    readonly property bool isWinner: Boolean(modelData.isWinner)
                    readonly property bool showRating: card.hasRealRating(modelData.rating)

                    function resolveThumb() {
                        resolvedThumb = ""
                        if (!rawImg) return
                        if (rawImg.indexOf("file://") === 0 || rawImg.indexOf("data:image/") === 0) {
                            resolvedThumb = rawImg
                            return
                        }
                        if (typeof backend !== "undefined" && backend && backend.images) {
                            var res = backend.images.resolve(rawImg, "cmp_" + String(modelData.name || ""))
                            if (res && res.data) resolvedThumb = res.data
                        }
                    }

                    Component.onCompleted: resolveThumb()
                    Connections {
                        target: (typeof backend !== "undefined" && backend) ? backend.images : null
                        function onReady(url, result) {
                            if (url === prodCard.rawImg && result && result.data) prodCard.resolvedThumb = result.data
                        }
                    }

                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    Layout.alignment: Qt.AlignTop
                    implicitHeight: prodCol.implicitHeight + 20
                    radius: theme.radiusControl
                    color: isWinner ? theme.selectedBg : theme.surface
                    border.width: 1
                    border.color: isWinner ? theme.accentBorder : theme.border

                    ColumnLayout {
                        id: prodCol
                        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                        anchors.margins: 10
                        spacing: 8

                        // Optional product image
                        Rectangle {
                            visible: prodCard.resolvedThumb.length > 0
                            Layout.fillWidth: true
                            implicitHeight: 112
                            radius: 8
                            color: theme.inputBg
                            border.width: 1
                            border.color: theme.borderSubtle
                            clip: true
                            Image {
                                anchors.fill: parent
                                anchors.margins: 4
                                source: prodCard.resolvedThumb
                                fillMode: Image.PreserveAspectFit
                                asynchronous: true
                                cache: false
                                sourceSize.width: 480
                                sourceSize.height: 280
                            }
                        }

                        // Name + Badge
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 6
                            Text {
                                Layout.fillWidth: true
                                text: String(prodCard.modelData.name || "")
                                textFormat: Text.PlainText
                                color: theme.text
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                                wrapMode: Text.WordWrap
                            }
                            Rectangle {
                                visible: String(prodCard.modelData.badge || "").length > 0
                                radius: 5
                                color: prodCard.isWinner
                                    ? Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.14)
                                    : theme.surfaceAlt
                                border.width: 1
                                border.color: prodCard.isWinner
                                    ? Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.45)
                                    : theme.border
                                implicitWidth: pBadgeTxt.implicitWidth + 10
                                implicitHeight: 20
                                Text {
                                    id: pBadgeTxt
                                    anchors.centerIn: parent
                                    text: String(prodCard.modelData.badge || "")
                                    textFormat: Text.PlainText
                                    color: prodCard.isWinner ? theme.success : theme.textSecondary
                                    font.pixelSize: 10
                                    font.weight: Font.DemiBold
                                }
                            }
                        }

                        // Price + Real Rating (never fabricated when absent)
                        RowLayout {
                            visible: String(prodCard.modelData.price || "").length > 0 || prodCard.showRating
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                visible: String(prodCard.modelData.price || "").length > 0
                                text: String(prodCard.modelData.price || "")
                                textFormat: Text.PlainText
                                color: theme.accentSoft
                                font.family: "monospace"
                                font.pixelSize: 13
                                font.weight: Font.Bold
                            }
                            Item { Layout.fillWidth: true }
                            Rectangle {
                                objectName: "comparisonRatingBadge"
                                visible: prodCard.showRating
                                radius: 5
                                color: theme.surfaceAlt
                                border.width: 1
                                border.color: theme.border
                                implicitWidth: rateTxt.implicitWidth + 10
                                implicitHeight: 20
                                Text {
                                    id: rateTxt
                                    anchors.centerIn: parent
                                    text: "★ " + String(prodCard.modelData.rating || "")
                                    textFormat: Text.PlainText
                                    color: theme.warning
                                    font.pixelSize: 10
                                    font.weight: Font.DemiBold
                                }
                            }
                        }

                        // Specs
                        ColumnLayout {
                            visible: (prodCard.modelData.specs || []).length > 0
                            Layout.fillWidth: true
                            spacing: 4
                            Repeater {
                                model: prodCard.modelData.specs || []
                                delegate: RowLayout {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    spacing: 6
                                    Text {
                                        text: String(modelData.label || "")
                                        textFormat: Text.PlainText
                                        color: theme.muted
                                        font.pixelSize: 11
                                        Layout.preferredWidth: Math.min(110, implicitWidth + 2)
                                        elide: Text.ElideRight
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        horizontalAlignment: Text.AlignRight
                                        text: String(modelData.value || "")
                                        textFormat: Text.PlainText
                                        color: theme.text
                                        font.pixelSize: 11
                                        wrapMode: Text.WordWrap
                                    }
                                }
                            }
                        }

                        // Pros
                        ColumnLayout {
                            visible: (prodCard.modelData.pros || []).length > 0
                            Layout.fillWidth: true
                            spacing: 2
                            Repeater {
                                model: prodCard.modelData.pros || []
                                delegate: Text {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    text: "+ " + String(modelData || "")
                                    textFormat: Text.PlainText
                                    color: theme.success
                                    font.pixelSize: 11
                                    wrapMode: Text.WordWrap
                                }
                            }
                        }

                        // Cons
                        ColumnLayout {
                            visible: (prodCard.modelData.cons || []).length > 0
                            Layout.fillWidth: true
                            spacing: 2
                            Repeater {
                                model: prodCard.modelData.cons || []
                                delegate: Text {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    text: "− " + String(modelData || "")
                                    textFormat: Text.PlainText
                                    color: theme.danger
                                    font.pixelSize: 11
                                    wrapMode: Text.WordWrap
                                }
                            }
                        }

                        ActionButton {
                            visible: String(prodCard.modelData.url || "").length > 0
                            text: "Kaynağı Aç ↗"
                            compact: true
                            quiet: true
                            implicitHeight: 26
                            onClicked: if (typeof backend !== "undefined" && backend) backend.openSource(prodCard.modelData.url)
                        }
                    }
                }
            }
        }

        // Optional feature comparison rows
        Rectangle {
            visible: card.featureRows.length > 0
            Layout.fillWidth: true
            implicitHeight: matrixCol.implicitHeight + 14
            radius: theme.radiusControl
            color: theme.surface
            border.width: 1
            border.color: theme.borderSubtle

            ColumnLayout {
                id: matrixCol
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 8
                spacing: 5

                Repeater {
                    model: card.featureRows
                    delegate: RowLayout {
                        required property var modelData
                        required property int index
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            text: String(modelData.label || "")
                            textFormat: Text.PlainText
                            color: theme.muted
                            font.pixelSize: 11
                            font.weight: Font.Medium
                            Layout.preferredWidth: card.compact ? 84 : 120
                            elide: Text.ElideRight
                        }
                        Repeater {
                            model: modelData.values || []
                            delegate: Text {
                                required property var modelData
                                Layout.fillWidth: true
                                text: String(modelData || "—")
                                textFormat: Text.PlainText
                                color: theme.text
                                font.pixelSize: 11
                                wrapMode: Text.WordWrap
                            }
                        }
                    }
                }
            }
        }

        // Recommendation / Verdict banner
        Rectangle {
            objectName: "comparisonVerdict"
            visible: card.verdict.length > 0
            Layout.fillWidth: true
            implicitHeight: verdictRow.implicitHeight + 16
            radius: theme.radiusControl
            color: theme.selectedBg
            border.width: 1
            border.color: theme.accentBorder

            RowLayout {
                id: verdictRow
                anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: 10; anchors.rightMargin: 10
                spacing: 8
                LineIcon {
                    kind: "check"
                    Layout.preferredWidth: 16; Layout.preferredHeight: 16
                    Layout.alignment: Qt.AlignTop
                    Layout.topMargin: 2
                    ink: theme.accent
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        text: "Öneri"
                        textFormat: Text.PlainText
                        color: theme.accent
                        font.pixelSize: 11
                        font.weight: Font.DemiBold
                    }
                    Text {
                        Layout.fillWidth: true
                        text: card.verdict
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }
                }
            }
        }
    }
}
