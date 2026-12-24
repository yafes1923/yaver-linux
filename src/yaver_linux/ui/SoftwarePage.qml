import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Yazılım Bilgileri — Muhafız tasarım standardına uyumlu ana sistem kartı + anahtar-değer kartları.
UiScrollView {
    id: page
    objectName: "softwarePage"
    contentWidth: availableWidth
    clip: true
    property var s: (backend.metrics.inventory || {}).software || ({})
    Theme { id: theme }

    function value(v) { return typeof v === "string" && v.length ? v : "Ölçülemiyor" }
    function cleanPlasma(v) {
        var txt = value(v)
        return txt.replace(/^plasmashell\s+/i, "Plasma ")
    }

    ColumnLayout {
        width: Math.max(360, page.availableWidth - 6)
        spacing: 14

        // ---- MAIN SYSTEM HERO CARD (Distribution + Kernel + Desktop + System Update CTA) ----
        SurfaceCard {
            id: systemHeroCard
            objectName: "systemUpdateCard"
            Layout.fillWidth: true
            implicitHeight: heroCol.implicitHeight + 40
            radius: theme.radiusCard

            ColumnLayout {
                id: heroCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
                spacing: 16

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14

                    Rectangle {
                        width: 52; height: 52; radius: 15
                        Layout.alignment: Qt.AlignTop
                        color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.14)
                        border.width: 1.5
                        border.color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.42)
                        LineIcon {
                            anchors.centerIn: parent
                            width: 26; height: 26
                            kind: "layers"
                            ink: theme.accent
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text {
                            objectName: "softwareDistroTitle"
                            Layout.fillWidth: true
                            text: page.value(page.s.distribution)
                            color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        Text {
                            objectName: "softwareHeroSubtitle"
                            Layout.fillWidth: true
                            text: "Çekirdek " + page.value(page.s.kernel) + " · " + page.value(page.s.desktop) + " (" + page.cleanPlasma(page.s.plasmaVersion) + ")"
                            color: theme.textSecondary; font.pixelSize: 13
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }

                    ActionButton {
                        objectName: "systemUpdatePreview"
                        implicitHeight: 42
                        accentFill: true
                        glyph: "refresh"
                        text: backend.packages.busy ? "Hazırlanıyor…" : "Güncellemeleri Önizle"
                        enabled: !backend.packages.busy
                        onClicked: backend.requestSystemUpdatePreview()
                    }
                }

                Rectangle { Layout.fillWidth: true; height: 1; color: theme.border }

                // Clean 3-column summary row inside the hero card
                GridLayout {
                    Layout.fillWidth: true
                    columns: systemHeroCard.width >= 600 ? 3 : 1
                    columnSpacing: 14
                    rowSpacing: 10

                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 2
                        Text { text: "Linux dağıtımı"; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { Layout.fillWidth: true; text: page.value(page.s.distribution); color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight; textFormat: Text.PlainText }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 2
                        Text { text: "Çekirdek (Kernel)"; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { Layout.fillWidth: true; text: page.value(page.s.kernel); color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight; textFormat: Text.PlainText }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 2
                        Text { text: "Masaüstü ortamı"; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { Layout.fillWidth: true; text: page.value(page.s.desktop) + " · " + page.cleanPlasma(page.s.plasmaVersion); color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight; textFormat: Text.PlainText }
                    }
                }

                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                    text: "Önizleme sistemi değiştirmez. Gerçek sistem güncellemesi ayrı onay ve KDE Polkit yetkilendirmesi ister."
                }

                PackageReview { Layout.fillWidth: true }
            }
        }

        // ---- STRUCTURED KEY-VALUE CARDS GRID ----
        GridLayout {
            Layout.fillWidth: true
            columns: page.availableWidth >= 820 ? 2 : 1
            columnSpacing: 14
            rowSpacing: 14

            KeyValueCard {
                objectName: "softwareBootCard"
                title: "Önyükleyici ve Dosya Sistemi"
                glyph: "disk"
                iconColor: page.s.bootloader && page.s.bootloader !== "Doğrulanamadı" ? theme.success : theme.warning
                rows: [
                    { label: "Önyükleyici", value: page.value(page.s.bootloader), highlight: page.s.bootloader === "Limine" },
                    { label: "Kök (/) dosya sistemi", value: page.value(page.s.rootFilesystem) },
                    { label: (page.s.bootMount || "/boot") + " dosya sistemi", value: page.s.bootMount ? page.value(page.s.bootFilesystem) : "Ayrı önyükleme bölümü görünmüyor" },
                    { label: "Snapshot aracı", value: page.s.snapshotTool === "Doğrulanamadı" ? "Snapper veya Timeshift kurulu değil" : page.value(page.s.snapshotTool) },
                    { label: "Paket yöneticisi", value: page.value(page.s.packageManager) }
                ]
            }

            KeyValueCard {
                objectName: "softwareRuntimeCard"
                title: "Oturum ve Çalışma Ortamı"
                glyph: "chip"
                iconColor: theme.accent
                rows: [
                    { label: "Görüntü oturumu", value: page.value(page.s.session) },
                    { label: "İşlemci mimarisi", value: page.value(page.s.architecture) },
                    { label: "Python sürümü", value: page.value(page.s.pythonVersion) },
                    { label: "Qt arayüz sürümü", value: page.value(page.s.qtVersion) }
                ]
            }

            KeyValueCard {
                objectName: "softwareServicesCard"
                title: "Ses ve Bağlantı Servisleri"
                glyph: "globe"
                iconColor: theme.accent
                rows: [
                    { label: "Ses sunucusu", value: page.value(page.s.services) },
                    { label: "Mikrofon", value: backend.voice.microphoneStatus || "Bilinmiyor" },
                    { label: "İnternet erişimi", value: backend.network.status || "Bilinmiyor" }
                ]
            }

            KeyValueCard {
                objectName: "softwareModelCard"
                title: "Yapay Zekâ Bağlantısı"
                glyph: "bulb"
                iconColor: backend.authenticated ? theme.success : theme.muted
                rows: [
                    { label: "Aktif sağlayıcı", value: backend.providerBadgeText || "Bağlı değil" },
                    { label: "Seçili model", value: backend.selectedModelLabel || "Varsayılan" },
                    { label: "Bağlantı durumu", value: backend.status || "Hazır" }
                ]
            }
        }
    }
}
