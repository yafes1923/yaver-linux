import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// Settings > Gizlilik ve Güvenlik, shown by SettingsPage (`settings`).
ColumnLayout {
    id: privacySecurityPage
    objectName: "privacySecurityPage"
    Layout.fillWidth: true
    spacing: 10

    SurfaceCard {
        Layout.fillWidth: true
        implicitHeight: privacyCol.implicitHeight + 36
        ColumnLayout {
            id: privacyCol
            objectName: "privacySettings"
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            anchors.margins: 18
            spacing: 10

            Text { text: "Veri saklama ve hafıza izinleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
            UiCheck { objectName: "useMemory"; text: "Kalıcı hafızayı kullan"; checked: backend.memory.enabled; enabled: backend.memory.ready && !backend.memory.busy && !backend.busy; onToggled: backend.memory.configure(checked,backend.memory.historyEnabled,backend.memory.voiceEnabled) }
            UiCheck { objectName: "saveHistory"; text: "Konuşma geçmişini bu cihazda sakla"; checked: backend.memory.historyEnabled; enabled: backend.memory.ready && !backend.memory.busy && !backend.busy; onToggled: backend.memory.configure(backend.memory.enabled,checked,backend.memory.voiceEnabled) }
            UiCheck { objectName: "saveVoiceText"; text: "Sesli konuşmaların metnini de sakla"; checked: backend.memory.voiceEnabled; enabled: backend.memory.ready && !backend.memory.busy && !backend.busy; onToggled: backend.memory.configure(backend.memory.enabled,backend.memory.historyEnabled,checked) }
            ActionButton { text: "Yerel kayıtları görüntüle ve yönet"; quiet: true; onClicked: settings.expandGeneralSection("memory") }

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

            Text { text: "Paylaşım ve konum izinleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
            UiCheck { objectName: "shareMetrics"; text: "Sistem ölçümlerinin sayısal özetini modele gönder"; checked: backend.shareMetrics; onToggled: backend.setShareMetrics(checked) }
            UiCheck { objectName: "allowScreenSharing"; text: "KDE izniyle ekran paylaşımını kullan"; checked: backend.screenSharingAllowed; onToggled: backend.setScreenSharingAllowed(checked) }
            UiCheck { objectName: "allowDesktopNotifications"; text: "Uzun görev bitince yerel masaüstü bildirimi gönder (hassas içerik gösterilmez)"; checked: backend.desktopNotifications; onToggled: backend.setDesktopNotifications(checked) }
            UiCheck { objectName: "allowLocationUse"; text: "Hava durumu için kayıtlı veya seçtiğim konumu kullan"; checked: backend.network.locationUseAllowed; onToggled: backend.network.setLocationUseAllowed(checked) }
            UiCheck { text: "İsteğim üzerine yaklaşık cihaz konumunu sor"; checked: backend.network.autoLocation; onToggled: backend.network.setAutoLocation(checked) }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: "Konum yalnızca Kaydet dediğinde kalıcı saklanır; Genel → Kişisel tercihler bölümünden silinebilir. Geçmişi veya hafızayı kapatmak mevcut kayıtları silmez. Ses dosyası kaydedilmez. Pasif ekran izlemesinde değişen görüntüler en sık 15 saniyede bir gönderilir; otonom masaüstü işlemlerinde ise yalnızca gerektiğinde anlık taze kare yakalanır. Paylaşımı durdurmak erişimi keser." }

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

            Text { text: "Güvenlik ve çalışma modu korumaları"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: "Sadece Öneri modu salt okunurdur ve hiçbir sistem değişikliği yapmaz. Tam Yetki modunda güvenli uygulama açma doğrudan yürütülür; paket işlemleri, pencere kapatma ve kritik sistem işlemleri her zaman ayrı açık onay ile sistem yetkilendirmesi (Polkit) ister. Şifren Yaver’e veya modele aktarılmaz." }

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

            Text { text: "Fiziksel masaüstü kontrolü (KDE Uzaktan Denetim)"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
            Text {
                objectName: "portalInputStatusText"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: backend.agent.portalInputActive ? theme.accent : theme.muted
                font.pixelSize: 12
                text: backend.agent.portalInputStatus
            }
            Flow {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "requestPortalInputBtn"
                    text: backend.agent.portalInputPending ? "Portal onayı bekleniyor…" : "KDE Portal kontrol izni iste"
                    enabled: backend.mode === "Root" && !backend.agent.portalInputActive && !backend.agent.portalInputPending
                    onClicked: backend.agent.requestPortalInput()
                }
                ActionButton {
                    objectName: "stopPortalInputBtn"
                    text: "Kontrolü durdur"
                    quiet: true
                    enabled: backend.agent.portalInputActive || backend.agent.portalInputPending
                    onClicked: backend.stopDesktopControl()
                }
                ActionButton {
                    objectName: "forgetPortalPermissionsBtn"
                    text: "Kayıtlı KDE izinlerini unut"
                    quiet: true
                    consent: true
                    onClicked: backend.forgetPortalPermissions()
                }
            }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: "Fiziksel fare/klavye kontrolü yalnızca Tam Yetki modunda ve KDE Uzaktan Denetim onayınla açılır; doğrudan sistem girişi atlatılmaz ve parola veya yetkilendirme pencerelerinde otomatik olarak engellenir." }

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

            Text { text: "MK v1 · Masaüstü kontrolü"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
            UiSwitch {
                objectName: "desktopEnginePermissionSwitch"
                text: "Masaüstü kontrolü"
                checked: Boolean(backend.desktopEnginePermissionEnabled)
                onToggled: backend.setDesktopEnginePermission(checked)
            }
            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: theme.muted
                font.pixelSize: 12
                text: "Bu kalıcı bir KWin iznidir: motorun ekranı görmesi ve fare/klavye kullanması için bir .desktop kaydı eklenir. Kendiliğinden açılmaz; anahtarı kapattığında kayıt silinir ve çalışan motor hemen durdurulur."
            }
            Text {
                objectName: "desktopEngineBuildStatusText"
                visible: Boolean(backend.desktopEngineBuildMessage && backend.desktopEngineBuildMessage.length > 0)
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                color: backend.desktopEngineBuildState === "ready" ? theme.success : (backend.desktopEngineBuildState === "building" ? theme.accent : theme.warning)
                font.pixelSize: 12
                text: backend.desktopEngineBuildMessage || ""
            }
            Flow {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "buildDesktopEngineBtn"
                    text: backend.desktopEngineBuildState === "building" ? "Derleniyor…" : "Motoru derle / yenile"
                    quiet: true
                    enabled: backend.desktopEngineBuildState !== "building"
                    onClicked: backend.startDesktopEngineBuild()
                }
                ActionButton {
                    objectName: "installCargoBtn"
                    visible: backend.desktopEngineBuildState === "cargo_missing"
                    text: "cargo kur"
                    onClicked: backend.suggestInstallCargo()
                }
                ActionButton {
                    objectName: "stopDesktopEngineBtn"
                    visible: Boolean(backend.desktopEngineBusy || backend.desktopEngineRunning)
                    text: "Motoru durdur"
                    quiet: true
                    onClicked: backend.stopDesktopEngine()
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

            Text { text: "Yetkili Muhafız sistem koruması (Arch/CachyOS paketi)"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
            Text {
                objectName: "helperLifecycleStatusText"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                color: backend.helpersOutdated ? theme.warning : (backend.helperStatusSummary.indexOf("kurulamaz") >= 0 ? theme.textSecondary : theme.success)
                font.pixelSize: 12
                text: backend.helperStatusSummary
            }
            Flow {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "updateHelpersButton"
                    visible: backend.helpersOutdated
                    text: "Muhafız korumasını güncelle (Tek sistem onayı)"
                    enabled: backend.mode === "Root" && !backend.packages.busy
                    onClicked: backend.updatePrivilegedHelpers()
                }
            }

            UiCheck { id: privacyDetails; objectName: "privacyDetailsCheck"; text: "Yerel tanılama araçları"; checked: false }
            DiagnosticActions { visible: privacyDetails.checked }
        }
    }

    StandingBansCard { Layout.fillWidth: true; bridge: backend.standingBans }

    Loader {
        active: settings.currentCategory === 5
        visible: active
        Layout.fillWidth: true
        sourceComponent: PrivacyRollbackPanel {
            objectName: "settingsPrivacyRollbackPanel"
            embedded: false
            activeTab: 0
        }
    }

    // External MCP server settings card hidden in UI; MCP infrastructure & permissions remain intact.
    McpSettings { objectName: "mcpSettingsCard"; visible: false; Layout.fillWidth: true }
}
