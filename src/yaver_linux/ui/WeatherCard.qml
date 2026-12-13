import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "weatherCard"
    Theme { id: theme }
    required property var weatherData

    readonly property var cur: (weatherData && weatherData.current) ? weatherData.current : ({})
    readonly property var forecastDays: (weatherData && weatherData.days) ? weatherData.days : []
    readonly property bool hasCurrent: !!(cur && cur.temp && String(cur.temp).length > 0)

    Layout.fillWidth: true
    implicitHeight: mainCol.implicitHeight + 24
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: theme.borderStrong

    // Subtle top accent bar
    Rectangle {
        height: 3
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.leftMargin: 10; anchors.rightMargin: 10
        radius: 2
        color: theme.accent
        opacity: 0.85
    }

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.leftMargin: 14; anchors.rightMargin: 14; anchors.topMargin: 14
        spacing: 10

        // Header: Location + horizon + provider pill
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    objectName: "weatherLocation"
                    Layout.fillWidth: true
                    text: (card.weatherData && card.weatherData.location) ? String(card.weatherData.location) : "Hava Durumu"
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    elide: Text.ElideRight
                }
                Text {
                    visible: !!(card.weatherData && card.weatherData.horizon)
                    Layout.fillWidth: true
                    text: (card.weatherData && card.weatherData.horizon) ? String(card.weatherData.horizon) : ""
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 11
                }
            }
            Rectangle {
                visible: !!(card.weatherData && card.weatherData.provider)
                radius: 6
                color: theme.raised
                border.color: theme.border
                implicitWidth: provLbl.implicitWidth + 14
                implicitHeight: 22
                Text {
                    id: provLbl
                    anchors.centerIn: parent
                    text: ((card.weatherData && card.weatherData.provider) ? String(card.weatherData.provider) : "")
                        + ((card.weatherData && card.weatherData.cached) ? " · Önbellek" : "")
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: 10
                    font.weight: Font.Medium
                }
            }
        }

        // Current conditions hero strip
        Rectangle {
            visible: card.hasCurrent
            Layout.fillWidth: true
            implicitHeight: curRow.implicitHeight + 16
            radius: theme.radiusControl
            color: theme.raised
            border.color: theme.border

            RowLayout {
                id: curRow
                anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: 12; anchors.rightMargin: 12
                spacing: 12

                Text {
                    text: card.cur.icon ? String(card.cur.icon) : "🌤️"
                    textFormat: Text.PlainText
                    font.pixelSize: 28
                }
                ColumnLayout {
                    spacing: 2
                    Text {
                        objectName: "weatherCurrentTemp"
                        text: card.cur.temp ? String(card.cur.temp) : ""
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: 20
                        font.weight: Font.Bold
                    }
                    Text {
                        visible: !!(card.cur.condition)
                        text: card.cur.condition ? String(card.cur.condition) : ""
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: 12
                    }
                }
                Item { Layout.fillWidth: true }
                ColumnLayout {
                    spacing: 3
                    Layout.alignment: Qt.AlignRight | Qt.AlignVCenter
                    Text {
                        visible: !!(card.cur.feelsLike)
                        Layout.alignment: Qt.AlignRight
                        text: card.cur.feelsLike ? ("Hissedilen " + String(card.cur.feelsLike)) : ""
                        textFormat: Text.PlainText
                        color: theme.muted
                        font.pixelSize: 11
                    }
                    Text {
                        visible: !!(card.cur.wind || card.cur.humidity)
                        Layout.alignment: Qt.AlignRight
                        text: {
                            var bits = []
                            if (card.cur.wind) bits.push("Rüzgâr " + String(card.cur.wind))
                            if (card.cur.humidity) bits.push("Nem " + String(card.cur.humidity))
                            return bits.join(" · ")
                        }
                        textFormat: Text.PlainText
                        color: theme.muted
                        font.pixelSize: 11
                    }
                }
            }
        }

        // Daily forecast rows
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4

            Repeater {
                model: card.forecastDays
                delegate: Rectangle {
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    implicitHeight: dayRow.implicitHeight + 12
                    radius: 6
                    color: index % 2 === 0 ? "transparent" : theme.raised
                    border.color: modelData.isSnow ? theme.weatherSnowBorder : "transparent"

                    RowLayout {
                        id: dayRow
                        anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 8; anchors.rightMargin: 8
                        spacing: 8

                        Text {
                            text: String(modelData.day || "")
                            textFormat: Text.PlainText
                            color: index === 0 ? theme.text : theme.textSecondary
                            font.pixelSize: 12
                            font.weight: index === 0 ? Font.DemiBold : Font.Normal
                            Layout.preferredWidth: 112
                            elide: Text.ElideRight
                        }
                        Text {
                            text: String(modelData.icon || "🌤️")
                            textFormat: Text.PlainText
                            font.pixelSize: 16
                            Layout.preferredWidth: 24
                            horizontalAlignment: Text.AlignHCenter
                        }
                        Text {
                            Layout.fillWidth: true
                            text: String(modelData.condition || "")
                            textFormat: Text.PlainText
                            color: theme.textSecondary
                            font.pixelSize: 12
                            elide: Text.ElideRight
                        }
                        // Snowfall badge when relevant
                        Rectangle {
                            visible: !!(modelData.isSnow || (modelData.snowfallCm && Number(modelData.snowfallCm) >= 0.2))
                            radius: 5
                            color: theme.weatherNowBg
                            border.color: theme.weatherNowBorder
                            implicitWidth: snowLbl.implicitWidth + 10
                            implicitHeight: 20
                            Text {
                                id: snowLbl
                                anchors.centerIn: parent
                                text: (modelData.snowfallCm && Number(modelData.snowfallCm) >= 0.2)
                                    ? ("❄ " + String(modelData.snowfallCm).replace(".", ",") + " cm")
                                    : "❄ Kar"
                                textFormat: Text.PlainText
                                color: theme.weatherNowText
                                font.pixelSize: 10
                                font.weight: Font.DemiBold
                            }
                        }
                        // Precipitation probability badge
                        Rectangle {
                            visible: modelData.precipProb !== undefined && Number(modelData.precipProb) >= 0
                            radius: 5
                            color: Number(modelData.precipProb) >= 50 ? theme.weatherRainBg : theme.surface
                            border.color: Number(modelData.precipProb) >= 50 ? theme.accent : theme.border
                            implicitWidth: probLbl.implicitWidth + 10
                            implicitHeight: 20
                            Text {
                                id: probLbl
                                anchors.centerIn: parent
                                text: "💧 %" + String(modelData.precipProb)
                                textFormat: Text.PlainText
                                color: Number(modelData.precipProb) >= 50 ? theme.accentSoft : theme.muted
                                font.pixelSize: 10
                                font.weight: Font.Medium
                            }
                        }
                        // Clear unambiguous min / max temperatures
                        RowLayout {
                            spacing: 6
                            Layout.preferredWidth: 96
                            Text {
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignRight
                                text: String(modelData.tempMin || "")
                                textFormat: Text.PlainText
                                color: theme.weatherRainText
                                font.pixelSize: 12
                                font.weight: Font.Medium
                            }
                            Text {
                                text: "/"
                                textFormat: Text.PlainText
                                color: theme.muted
                                font.pixelSize: 11
                            }
                            Text {
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignLeft
                                text: String(modelData.tempMax || "—")
                                textFormat: Text.PlainText
                                color: theme.text
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                        }
                    }
                }
            }
        }
    }
}
