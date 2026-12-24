import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "weatherCard"
    Theme { id: theme }
    required property var weatherData

    readonly property var cur: (weatherData && weatherData.current) ? weatherData.current : ({})
    readonly property var hourlyItems: (weatherData && weatherData.hourly) ? weatherData.hourly : []
    readonly property var forecastDays: (weatherData && weatherData.days) ? weatherData.days : []
    readonly property bool hasCurrent: !!(cur && cur.temp && String(cur.temp).length > 0)
    readonly property bool compact: card.width > 0 && card.width < 520
    readonly property var todayDay: forecastDays.length > 0 ? forecastDays[0] : null
    readonly property string todayMinMax: {
        if (!todayDay) return ""
        var lo = String(todayDay.tempMin || "").trim()
        var hi = String(todayDay.tempMax || "").trim()
        if (lo && hi && hi !== "—") return "Bugün " + lo + " / " + hi
        if (hi && hi !== "—") return "Bugün en yüksek " + hi
        return ""
    }
    readonly property string providerText: (weatherData && weatherData.provider)
        ? (String(weatherData.provider) + (weatherData.cached ? " · Önbellek" : ""))
        : ""
    readonly property string updatedAtText: {
        if (!weatherData) return ""
        var raw = weatherData.updatedAt || weatherData.asOf || weatherData.updated || ""
        return String(raw || "").trim()
    }
    readonly property string horizonText: (weatherData && weatherData.horizon) ? String(weatherData.horizon).trim() : ""

    Layout.fillWidth: true
    implicitHeight: mainCol.implicitHeight + 28
    radius: theme.radius
    color: theme.surfaceAlt
    border.width: 1
    border.color: theme.border

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: card.compact ? 11 : 14
        spacing: card.compact ? 10 : 12

        // Hero section: Big temp + icon + location on top-left; feels-like & today min/max beside it (stacks on narrow width)
        GridLayout {
            Layout.fillWidth: true
            columns: card.compact ? 1 : 2
            columnSpacing: 14
            rowSpacing: 8

            RowLayout {
                Layout.fillWidth: true
                spacing: card.compact ? 10 : 12

                Text {
                    text: card.cur.icon ? String(card.cur.icon) : ((card.todayDay && card.todayDay.icon) ? String(card.todayDay.icon) : "🌤️")
                    textFormat: Text.PlainText
                    font.pixelSize: card.compact ? 30 : 38
                    Layout.alignment: Qt.AlignVCenter
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2

                    Text {
                        objectName: "weatherCurrentTemp"
                        visible: card.hasCurrent
                        Layout.fillWidth: true
                        text: card.cur.temp ? String(card.cur.temp) : ""
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: card.compact ? 26 : 32
                        font.weight: Font.Bold
                        elide: Text.ElideRight
                    }

                    Text {
                        objectName: "weatherLocation"
                        Layout.fillWidth: true
                        text: (card.weatherData && card.weatherData.location) ? String(card.weatherData.location) : "Hava Durumu"
                        textFormat: Text.PlainText
                        color: card.hasCurrent ? theme.textSecondary : theme.text
                        font.pixelSize: card.hasCurrent ? 13 : 16
                        font.weight: Font.DemiBold
                        elide: Text.ElideRight
                    }

                    Text {
                        visible: !!(card.cur.condition)
                        Layout.fillWidth: true
                        text: card.cur.condition ? String(card.cur.condition) : ""
                        textFormat: Text.PlainText
                        color: theme.muted
                        font.pixelSize: 12
                        elide: Text.ElideRight
                    }
                }
            }

            // Secondary current summary: feels-like, today min/max, wind & humidity
            ColumnLayout {
                Layout.fillWidth: true
                Layout.alignment: card.compact ? Qt.AlignLeft : (Qt.AlignRight | Qt.AlignVCenter)
                spacing: 3
                visible: Boolean(card.cur.feelsLike || card.todayMinMax || card.cur.wind || card.cur.humidity)

                Text {
                    objectName: "weatherFeelsLike"
                    visible: Boolean(card.cur.feelsLike)
                    Layout.fillWidth: card.compact
                    Layout.alignment: card.compact ? Qt.AlignLeft : Qt.AlignRight
                    text: card.cur.feelsLike ? ("Hissedilen " + String(card.cur.feelsLike)) : ""
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    elide: Text.ElideRight
                }

                Text {
                    objectName: "weatherTodayMinMax"
                    visible: card.todayMinMax.length > 0
                    Layout.fillWidth: card.compact
                    Layout.alignment: card.compact ? Qt.AlignLeft : Qt.AlignRight
                    text: card.todayMinMax
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: 12
                    elide: Text.ElideRight
                }

                Text {
                    visible: Boolean(card.cur.wind || card.cur.humidity)
                    Layout.fillWidth: card.compact
                    Layout.alignment: card.compact ? Qt.AlignLeft : Qt.AlignRight
                    text: {
                        var bits = []
                        if (card.cur.wind) bits.push("Rüzgâr " + String(card.cur.wind))
                        if (card.cur.humidity) bits.push("Nem " + String(card.cur.humidity))
                        return bits.join(" · ")
                    }
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }
            }
        }

        // Hourly horizontal strip
        ColumnLayout {
            objectName: "weatherHourlySection"
            visible: card.hourlyItems.length > 0
            Layout.fillWidth: true
            spacing: 6

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }

            Text {
                text: "Saatlik Tahmin"
                textFormat: Text.PlainText
                color: theme.muted
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }

            Flickable {
                id: hourlyFlick
                Layout.fillWidth: true
                implicitHeight: hourlyRow.implicitHeight + 6
                contentWidth: hourlyRow.implicitWidth
                contentHeight: hourlyRow.implicitHeight
                flickableDirection: Flickable.HorizontalFlick
                boundsBehavior: Flickable.StopAtBounds
                clip: true
                ScrollBar.horizontal: ScrollBar {
                    policy: hourlyFlick.contentWidth > hourlyFlick.width + 2 ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff
                }

                Row {
                    id: hourlyRow
                    spacing: 6
                    Repeater {
                        model: card.hourlyItems
                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            width: card.compact ? 64 : 74
                            height: hrCol.implicitHeight + 14
                            radius: theme.radiusControl
                            color: index === 0 ? theme.weatherNowBg : theme.surface
                            border.width: 1
                            border.color: index === 0 ? theme.weatherNowBorder : theme.borderSubtle

                            ColumnLayout {
                                id: hrCol
                                anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                anchors.leftMargin: 5; anchors.rightMargin: 5
                                spacing: 3
                                Text {
                                    Layout.alignment: Qt.AlignHCenter
                                    text: String(modelData.time || "")
                                    textFormat: Text.PlainText
                                    color: index === 0 ? theme.weatherNowText : theme.muted
                                    font.pixelSize: 10
                                    font.weight: index === 0 ? Font.DemiBold : Font.Normal
                                }
                                Text {
                                    Layout.alignment: Qt.AlignHCenter
                                    text: String(modelData.icon || "🌤️")
                                    textFormat: Text.PlainText
                                    font.pixelSize: 18
                                }
                                Text {
                                    Layout.alignment: Qt.AlignHCenter
                                    text: String(modelData.temp || "")
                                    textFormat: Text.PlainText
                                    color: theme.text
                                    font.pixelSize: 12
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    visible: modelData.precipProb !== undefined && Number(modelData.precipProb) >= 0
                                    Layout.alignment: Qt.AlignHCenter
                                    text: "💧%" + String(modelData.precipProb)
                                    textFormat: Text.PlainText
                                    color: Number(modelData.precipProb) >= 50 ? theme.accentSoft : theme.muted
                                    font.pixelSize: 10
                                }
                            }
                        }
                    }
                }
            }
        }

        // Daily / weekly forecast rows
        ColumnLayout {
            objectName: "weatherDailySection"
            visible: card.forecastDays.length > 0
            Layout.fillWidth: true
            spacing: 4

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }

            Text {
                visible: card.hourlyItems.length > 0 || card.hasCurrent
                text: "Günlük Tahmin"
                textFormat: Text.PlainText
                color: theme.muted
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }

            Repeater {
                model: card.forecastDays
                delegate: Rectangle {
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    implicitHeight: dayRow.implicitHeight + 10
                    radius: 7
                    color: index % 2 === 0 ? "transparent" : theme.surface
                    border.width: modelData.isSnow ? 1 : 0
                    border.color: modelData.isSnow ? theme.weatherSnowBorder : "transparent"

                    RowLayout {
                        id: dayRow
                        anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        anchors.leftMargin: 6; anchors.rightMargin: 6
                        spacing: card.compact ? 6 : 8

                        Text {
                            text: String(modelData.day || "")
                            textFormat: Text.PlainText
                            color: index === 0 ? theme.text : theme.textSecondary
                            font.pixelSize: 12
                            font.weight: index === 0 ? Font.DemiBold : Font.Normal
                            Layout.preferredWidth: card.compact ? 72 : 108
                            elide: Text.ElideRight
                        }
                        Text {
                            text: String(modelData.icon || "🌤️")
                            textFormat: Text.PlainText
                            font.pixelSize: 16
                            Layout.preferredWidth: 22
                            horizontalAlignment: Text.AlignHCenter
                        }
                        Text {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            text: String(modelData.condition || "")
                            textFormat: Text.PlainText
                            color: theme.textSecondary
                            font.pixelSize: 12
                            elide: Text.ElideRight
                        }
                        Rectangle {
                            visible: !card.compact && !!(modelData.isSnow || (modelData.snowfallCm && Number(modelData.snowfallCm) >= 0.2))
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
                        Rectangle {
                            visible: modelData.precipProb !== undefined && Number(modelData.precipProb) >= 0
                            radius: 5
                            color: Number(modelData.precipProb) >= 50 ? theme.weatherRainBg : theme.surfaceAlt
                            border.width: 1
                            border.color: Number(modelData.precipProb) >= 50 ? theme.accentBorder : theme.borderSubtle
                            implicitWidth: probLbl.implicitWidth + 8
                            implicitHeight: 20
                            Text {
                                id: probLbl
                                anchors.centerIn: parent
                                text: "💧%" + String(modelData.precipProb)
                                textFormat: Text.PlainText
                                color: Number(modelData.precipProb) >= 50 ? theme.accentSoft : theme.muted
                                font.pixelSize: 10
                                font.weight: Font.Medium
                            }
                        }
                        RowLayout {
                            spacing: 4
                            Layout.preferredWidth: card.compact ? 74 : 92
                            Text {
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignRight
                                text: String(modelData.tempMin || "")
                                textFormat: Text.PlainText
                                color: theme.weatherRainText
                                font.pixelSize: 12
                                font.weight: Font.Medium
                                elide: Text.ElideRight
                            }
                            Text {
                                visible: String(modelData.tempMin || "").length > 0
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
                                elide: Text.ElideRight
                            }
                        }
                    }
                }
            }
        }

        // Footer: Source & update time
        ColumnLayout {
            objectName: "weatherFooter"
            visible: card.providerText.length > 0 || card.updatedAtText.length > 0 || card.horizonText.length > 0
            Layout.fillWidth: true
            spacing: 6

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }

            Flow {
                Layout.fillWidth: true
                spacing: 8

                Text {
                    visible: card.providerText.length > 0
                    text: "Kaynak: " + card.providerText
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 10
                }
                Text {
                    visible: card.updatedAtText.length > 0
                    text: "· Güncelleme: " + card.updatedAtText
                    textFormat: Text.PlainText
                    color: theme.subtle
                    font.pixelSize: 10
                }
                Text {
                    visible: card.updatedAtText.length === 0 && card.horizonText.length > 0
                    text: (card.providerText.length > 0 ? "· " : "") + card.horizonText
                    textFormat: Text.PlainText
                    color: theme.subtle
                    font.pixelSize: 10
                }
            }
        }
    }
}
