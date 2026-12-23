import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// Settings > Görünüm, shown by SettingsPage.
SurfaceCard {
    objectName: "appearanceSettings"
    Layout.fillWidth: true; implicitHeight: appearanceCol.implicitHeight + 36
    ColumnLayout {
        id: appearanceCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 18; spacing: 12
        Text { text: "Tema ve arayüz görünümü"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
        Text { text: "Tema"; color: theme.textSecondary; font.pixelSize: 12 }
        UiCombo {
            id: themeSelector
            objectName: "themeSelector"
            Accessible.name: "Tema seçimi"
            Layout.fillWidth: true
            model: ["Obsidian Black (Varsayılan)", "Classic Blue", "Kumtaşı (Açık)"]
            function syncTheme() {
                var idx = backend.themeName === "classic_blue" ? 1 : backend.themeName === "sandstone" ? 2 : 0
                if (currentIndex !== idx) currentIndex = idx
            }
            Component.onCompleted: syncTheme()
            onActivated: backend.setThemeName(currentIndex === 1 ? "classic_blue" : currentIndex === 2 ? "sandstone" : "obsidian")
            Connections {
                target: backend
                function onPreferencesChanged() { themeSelector.syncTheme(); followsSystem.checked = backend.themeFollowsSystem }
            }
        }
        UiCheck { id: followsSystem; objectName: "themeFollowsSystem"; text: "Masaüstünün açık/koyu düzenini izle"; checked: backend.themeFollowsSystem; onToggled: backend.setThemeFollowsSystem(checked) }
        Text {
            Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12
            text: "Tema değişikliği yeniden başlatma gerekmeden anında tüm menülere, sohbet kartlarına ve ayarlara uygulanır."
        }
        Text { text: "Performans profili"; color: theme.textSecondary; font.pixelSize: 13; font.weight: Font.Medium; Layout.topMargin: 4 }
        UiCombo {
            objectName: "performanceProfile"
            readonly property var names: ["auto", "low", "balanced", "high"]
            label: "Performans profili"; Layout.fillWidth: true
            model: ["Otomatik (önerilen)", "Düşük · az bellek ve işlemci", "Dengeli", "Yüksek · en akıcı"]
            currentIndex: Math.max(0, names.indexOf(backend.performanceProfile))
            onActivated: backend.setPerformanceProfile(names[currentIndex])
        }
        Text {
            Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
            text: backend.performanceSuggestion + ". Düşük profilde görünüm, beceriler, öğrenme ve koruma aynı kalır; küçük ses modeli kullanılır, yardımcı süreçler daha çabuk kapanır ve animasyon yavaşlar."
        }
        Text { text: "Animasyon ve küre"; color: theme.textSecondary; font.pixelSize: 13; font.weight: Font.Medium; Layout.topMargin: 4 }
        UiCombo { label: "Animasyon ve küre"; Layout.fillWidth: true; model: ["Düşük animasyon · 15 FPS hedef", "Dengeli · 30 FPS hedef", "Akıcı · 60 FPS hedef"]; currentIndex: backend.animationQuality; onActivated: backend.setAnimationQuality(currentIndex) }
        UiCheck { objectName: "reduceMotion"; text: "Hareketi azalt"; checked: backend.reducedMotion; onToggled: backend.setReducedMotion(checked) }
        UiCheck { objectName: "pauseOrb"; text: "Küre animasyonunu durdur"; checked: backend.orbPaused; onToggled: backend.setOrbPaused(checked) }
    }
}
