// Ayarlar → Genel içine eklenecek "Masaüstü durum küresi" bölümü (bağlam özelliği: statusOrb).
// Değerler mevcut preferences.json içinde saklanır; ayrı ayar veritabanı yoktur.
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: section
    required property var orb
    spacing: 8

    Label { text: "Masaüstü durum küresi"; font.bold: true }
    Label {
        Layout.fillWidth: true
        wrapMode: Text.Wrap
        opacity: 0.75
        text: "Yaver arka planda veya tepsideyken dinleme, düşünme, işlem, onay ve konuşma durumunu küçük bir küreyle gösterir."
    }
    Switch {
        objectName: "statusOrbEnabledSwitch"
        text: "Masaüstü durum küresi"
        checked: section.orb.enabled
        onToggled: section.orb.set_enabled(checked)
    }
    RowLayout {
        enabled: section.orb.enabled
        Label { text: "Küre boyutu" }
        ComboBox {
            objectName: "statusOrbSizeCombo"
            textRole: "label"
            valueRole: "key"
            model: [{ key: "small", label: "Küçük" }, { key: "normal", label: "Normal" }, { key: "large", label: "Büyük" }]
            Component.onCompleted: currentIndex = indexOfValue(section.orb.sizeKey)
            onActivated: section.orb.set_size(currentValue)
        }
    }
    Switch {
        objectName: "statusOrbHideInGamesSwitch"
        enabled: section.orb.enabled
        text: "Oyun sırasında gizle"
        checked: section.orb.hideInGames
        onToggled: section.orb.set_hide_in_games(checked)
    }
    Button {
        objectName: "statusOrbResetPositionButton"
        enabled: section.orb.enabled && section.orb.positionCustom
        text: "Küre konumunu sıfırla"
        onClicked: section.orb.reset_position()
    }
}
