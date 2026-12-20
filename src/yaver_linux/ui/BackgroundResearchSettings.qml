import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: bgRoot
    objectName: "backgroundResearchSettings"
    property bool embedded: false
    Theme { id: theme }
    color: embedded ? "transparent" : theme.surface
    border.color: embedded ? "transparent" : theme.border
    border.width: embedded ? 0 : 1
    Layout.fillWidth: true
    implicitHeight: col.implicitHeight + (embedded ? 0 : 36)

    readonly property var intervalOptions: [
        { label: "30 dakika", value: 30 },
        { label: "1 saat (Varsayılan)", value: 60 },
        { label: "2 saat", value: 120 },
        { label: "3 saat", value: 180 }
    ]

    readonly property var categoryItems: [
        { id: "turkey", label: "🇹🇷 Türkiye gündemi" },
        { id: "world", label: "🌍 Dünya gündemi" },
        { id: "x_trends", label: "𝕏 X gündemi" },
        { id: "technology", label: "💻 Teknoloji ve yapay zekâ" },
        { id: "economy", label: "📈 Ekonomi" },
        { id: "science", label: "🔬 Bilim" },
        { id: "linux", label: "🐧 Linux ve açık kaynak" },
        { id: "weather", label: "🌤️ Hava durumu" },
        { id: "ai_models", label: "🧠 Yapay zekâ model karşılaştırmaları" }
    ]

    ColumnLayout {
        id: col
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: bgRoot.embedded ? 0 : 18
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            Text {
                visible: !bgRoot.embedded
                text: "Arka Plan Araştırması"
                color: theme.text
                font.pixelSize: 18
                font.weight: Font.DemiBold
            }
            Text {
                visible: bgRoot.embedded
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: theme.muted
                font.pixelSize: 12
                text: "Ücretsiz RSS, resmî kaynaklar ve herkese açık sıralamalar yerel bilgi deposunu arka planda güncel tutar."
            }
            Item { Layout.fillWidth: !bgRoot.embedded }
            ActionButton {
                objectName: "bgResearchRefreshNow"
                compact: true
                primary: true
                text: backend.backgroundResearch.busy ? "Güncelleniyor…" : "Şimdi Güncelle"
                enabled: !backend.backgroundResearch.busy
                onClicked: backend.backgroundResearch.refreshNow()
            }
        }

        Text {
            visible: !bgRoot.embedded
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            color: theme.muted
            font.pixelSize: 12
            text: "Yaver ücretsiz RSS, resmî kaynaklar ve herkese açık sıralamalarla yerel bilgi deposunu arka planda güncel tutar. Arka planda ücretli model veya ücretli arama API'si kullanılmaz."
        }

        UiSwitch {
            objectName: "bgResearchEnabled"
            text: "Otomatik arka plan bilgi toplamasını etkinleştir"
            checked: backend.backgroundResearch.enabled
            onToggled: backend.backgroundResearch.setEnabled(checked)
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Text { text: "Güncelleme sıklığı"; color: theme.textSecondary; font.pixelSize: 13 }
            UiCombo { label: "Güncelleme sıklığı"
                id: intervalBox
                objectName: "bgResearchInterval"
                Layout.preferredWidth: 220
                model: bgRoot.intervalOptions.map(function(o) { return o.label })
                enabled: backend.backgroundResearch.enabled
                function syncInterval() {
                    var v = backend.backgroundResearch.interval
                    for (var i = 0; i < bgRoot.intervalOptions.length; i++) {
                        if (bgRoot.intervalOptions[i].value === v) {
                            if (currentIndex !== i) currentIndex = i
                            return
                        }
                    }
                    currentIndex = 1
                }
                Component.onCompleted: syncInterval()
                onActivated: function(idx) {
                    if (idx >= 0 && idx < bgRoot.intervalOptions.length)
                        backend.backgroundResearch.setInterval(bgRoot.intervalOptions[idx].value)
                }
                Connections {
                    target: backend.backgroundResearch
                    function onChanged() { intervalBox.syncInterval() }
                }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            implicitHeight: statusCol.implicitHeight + 20
            radius: theme.radiusControl
            color: theme.surfaceAlt
            border.color: theme.borderSubtle
            ColumnLayout {
                id: statusCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 10
                spacing: 4
                Text {
                    objectName: "bgResearchStatus"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: theme.text
                    font.pixelSize: 12
                    text: "Durum: " + backend.backgroundResearch.status
                }
                Text {
                    objectName: "bgResearchLastUpdate"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: theme.muted
                    font.pixelSize: 11
                    text: "Son başarılı güncelleme: " + (backend.backgroundResearch.lastUpdate.length > 0 ? backend.backgroundResearch.lastUpdate : "Henüz tamamlanmadı")
                }
                Text {
                    objectName: "bgResearchAiModels"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: theme.muted
                    font.pixelSize: 11
                    text: "Artificial Analysis: " + backend.backgroundResearch.aiModelsSummary
                }
            }
        }

        Text {
            text: "Kategoriler (kapatılan kategoriler sorulduğunda anlık araştırılır)"
            color: theme.textSecondary
            font.pixelSize: 13
            font.weight: Font.Medium
            Layout.topMargin: 2
        }

        GridLayout {
            Layout.fillWidth: true
            columns: bgRoot.width >= 560 ? 2 : 1
            columnSpacing: 14
            rowSpacing: 4
            Repeater {
                model: bgRoot.categoryItems
                delegate: UiCheck {
                    required property var modelData
                    objectName: "bgCategory_" + modelData.id
                    Layout.fillWidth: true
                    text: modelData.label
                    checked: backend.backgroundResearch.categories.indexOf(modelData.id) >= 0
                    onToggled: backend.backgroundResearch.setCategory(modelData.id, checked)
                }
            }
        }
    }
}
