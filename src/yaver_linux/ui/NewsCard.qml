import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "newsCard"
    Theme { id: theme }
    required property var newsData

    readonly property string title: (newsData && newsData.title) ? String(newsData.title) : "Güncel Haberler"
    readonly property string subtitle: (newsData && newsData.subtitle) ? String(newsData.subtitle) : ""
    readonly property var items: (newsData && newsData.items) ? newsData.items : []

    Layout.fillWidth: true
    implicitHeight: mainCol.implicitHeight + 24
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: theme.border

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            LineIcon {
                kind: "globe"
                Layout.preferredWidth: 18; Layout.preferredHeight: 18
                ink: theme.accent
            }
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
                radius: 6
                color: theme.raised
                border.color: theme.border
                implicitWidth: cntTxt.implicitWidth + 12
                implicitHeight: 22
                Text {
                    id: cntTxt
                    anchors.centerIn: parent
                    text: card.items.length + " Haber"
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: 10
                    font.weight: Font.Medium
                }
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 8

            Repeater {
                model: card.items
                delegate: Rectangle {
                    id: article
                    required property var modelData
                    property string thumbData: ""
                    readonly property string rawThumb: String(modelData.thumbnailUrl || "")
                    readonly property string articleUrl: String(modelData.url || "")

                    function loadThumb() {
                        thumbData = ""
                        if (!rawThumb) return
                        if (typeof backend !== "undefined" && backend && backend.images) {
                            var res = backend.images.resolve(rawThumb, "news_" + articleUrl.slice(-16))
                            if (res && res.data) thumbData = res.data
                        }
                    }

                    Component.onCompleted: loadThumb()
                    Connections {
                        target: (typeof backend !== "undefined" && backend) ? backend.images : null
                        function onReady(url, result) {
                            if (url === article.rawThumb && result && result.data) article.thumbData = result.data
                        }
                    }

                    Layout.fillWidth: true
                    implicitHeight: artRow.implicitHeight + 18
                    radius: theme.radiusControl
                    color: artHover.containsMouse ? theme.buttonHover : theme.raised
                    border.color: artHover.containsMouse ? theme.accentBorder : theme.borderSubtle
                    Behavior on color { ColorAnimation { duration: theme.motion } }

                    MouseArea {
                        id: artHover
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: article.articleUrl.length > 0 ? Qt.PointingHandCursor : Qt.ArrowCursor
                        onClicked: {
                            if (article.articleUrl.length > 0 && typeof backend !== "undefined" && backend) {
                                backend.openSource(article.articleUrl)
                            }
                        }
                    }

                    RowLayout {
                        id: artRow
                        anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        anchors.margins: 9
                        spacing: 10

                        // Optional thumbnail
                        Rectangle {
                            visible: article.thumbData.length > 0
                            Layout.preferredWidth: 92
                            Layout.preferredHeight: 68
                            Layout.alignment: Qt.AlignTop
                            radius: 7
                            color: theme.inputBg
                            border.color: theme.borderSubtle
                            clip: true
                            Image {
                                anchors.fill: parent
                                source: article.thumbData
                                fillMode: Image.PreserveAspectCrop
                                asynchronous: true
                                cache: false
                                sourceSize.width: 240
                                sourceSize.height: 180
                            }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Rectangle {
                                    visible: String(article.modelData.category || "").length > 0
                                    radius: 4
                                    color: theme.surfaceAlt
                                    border.color: theme.accentBorder
                                    implicitWidth: catLbl.implicitWidth + 8
                                    implicitHeight: 18
                                    Text {
                                        id: catLbl
                                        anchors.centerIn: parent
                                        text: String(article.modelData.category || "")
                                        textFormat: Text.PlainText
                                        color: theme.accentSoft
                                        font.pixelSize: 10
                                        font.weight: Font.DemiBold
                                    }
                                }
                                Text {
                                    text: String(article.modelData.source || article.modelData.domain || "")
                                    textFormat: Text.PlainText
                                    color: theme.accentSoft
                                    font.pixelSize: 11
                                    font.weight: Font.Medium
                                    elide: Text.ElideRight
                                }
                                Text {
                                    visible: String(article.modelData.published || "").length > 0
                                    text: "· " + String(article.modelData.published || "")
                                    textFormat: Text.PlainText
                                    color: theme.subtle
                                    font.pixelSize: 10
                                }
                                Item { Layout.fillWidth: true }
                            }

                            Text {
                                Layout.fillWidth: true
                                text: String(article.modelData.title || "")
                                textFormat: Text.PlainText
                                color: theme.text
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                                wrapMode: Text.WordWrap
                                maximumLineCount: 3
                                elide: Text.ElideRight
                            }

                            Text {
                                visible: String(article.modelData.summary || "").length > 0
                                Layout.fillWidth: true
                                text: String(article.modelData.summary || "")
                                textFormat: Text.PlainText
                                color: theme.textSecondary
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                maximumLineCount: 3
                                elide: Text.ElideRight
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                Text {
                                    Layout.fillWidth: true
                                    text: String(article.modelData.domain || "")
                                    textFormat: Text.PlainText
                                    color: theme.subtle
                                    font.pixelSize: 10
                                    elide: Text.ElideRight
                                }
                                ActionButton {
                                    objectName: "openNewsSourceButton"
                                    text: "Kaynağa Git ↗"
                                    compact: true
                                    quiet: true
                                    implicitHeight: 24
                                    onClicked: if (typeof backend !== "undefined" && backend) backend.openSource(article.articleUrl)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
