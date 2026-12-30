import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApprovalCard {
    id: card; objectName: "packageReviewCard"
    Theme { id: theme }
    visible: backend.packages.active
    property string displayedDigest: ""
    property bool planChangedLock: false
    Timer {
        id: planChangedTimer
        interval: 1200
        repeat: false
        onTriggered: {
            card.displayedDigest = String(backend.packages.reviewDigest || "")
            card.planChangedLock = false
        }
    }
    function syncDisplayedDigest() {
        var cur = String(backend.packages.reviewDigest || "")
        if (!card.visible || !cur) {
            planChangedTimer.stop()
            card.displayedDigest = cur
            card.planChangedLock = false
            return
        }
        if (!card.displayedDigest) {
            planChangedTimer.stop()
            card.displayedDigest = cur
            card.planChangedLock = false
            return
        }
        if (cur !== card.displayedDigest) {
            card.planChangedLock = true
            planChangedTimer.restart()
        }
    }
    Component.onCompleted: syncDisplayedDigest()
    Connections {
        target: backend.packages
        function onChanged() { card.syncDisplayedDigest() }
    }
    onVisibleChanged: {
        if (!visible) {
            if (consent.visible) consent.close()
            technical.expanded = false
        }
        syncDisplayedDigest()
    }
    title: {
        var op = backend.packages.review.operation || ""
        var pkg = backend.packages.review.package || ""
        if (op === "update") return "Sistem güncellemesi"
        if (op === "install") return pkg ? ("Kurulum · " + pkg) : "Paket kurulumu"
        if (op === "remove") return pkg ? ("Kaldırma · " + pkg) : "Paket kaldırma"
        return "Paket işlemi"
    }
    glyph: "layers"
    privileged: true
    stage: {
        var st = String(backend.packages.state || "")
        if (!st) return ""
        if (st === "Sistem yetkilendirmesi bekleniyor") return "Durum: Yetkilendirme bekleniyor"
        if (st === "Onay bekliyor" || st === "Yedek onayı bekliyor" || st === "Süresi doldu")
            return "Durum: " + st
        return "Durum: " + st
    }
    copyDetails: [packageHeadline, packageCompactSummary, backend.packages.output].filter(Boolean).join("\n")
    readonly property var changes: backend.packages.review.changes || []
    readonly property var meta: backend.packages.meta || ({})
    readonly property string provider: String(backend.packages.review.provider || "")
    readonly property string opType: String(backend.packages.review.operation || "")
    readonly property string targetPkg: String(backend.packages.review.package || "")
    readonly property bool isSingleAptRemove: Boolean(
        card.provider === "apt"
        && card.opType === "remove"
        && card.targetPkg.length > 0
        && card.changes.length === 1
        && !!card.changes[0]
        && String(card.changes[0].name || "") === card.targetPkg
        && (backend.packages.review.packages || []).length <= 1
    )
    readonly property bool showCriticalWarning: (
        Number(backend.packages.review.risk || 0) === 3
        && !card.isSingleAptRemove
    )
    readonly property bool removesOtherPackages: {
        if (!card.changes.length) return false
        var extraList = backend.packages.review.packages || []
        if (extraList.length > 1) return true
        var removeCount = 0
        for (var i = 0; i < card.changes.length; i++) {
            var row = card.changes[i]
            if (!row) continue
            var isRemove = (String(row.operation || "") === "remove") || (!row.new && !!row.old)
            if (!isRemove) continue
            if (card.opType === "install") return true
            if (card.opType === "remove") {
                removeCount++
                if (card.targetPkg && String(row.name || "") !== card.targetPkg) return true
            }
        }
        return card.opType === "remove" && removeCount > 1
    }
    readonly property bool needsSecondDialog: Boolean(
        backend.packages.requiresSecondDialog !== undefined
            ? backend.packages.requiresSecondDialog
            : backend.packages.backupFailed
    )
    readonly property var targetChange: {
        var pkg = backend.packages.review.package || ""
        if (!pkg) return null
        for (var i = 0; i < changes.length; i++) {
            if (changes[i].name === pkg) return changes[i]
        }
        return null
    }
    readonly property string packageHeadline: {
        var op = backend.packages.review.operation || ""
        var pkg = backend.packages.review.package || ""
        if (!pkg || op === "update") return ""
        var provider = backend.packages.review.provider === "flatpak" ? "Flatpak" : (meta.manager || "pacman")
        var repo = (targetChange && targetChange.source) ? targetChange.source : (meta.repo || "")
        var src = repo && repo !== "local" ? (provider + " (" + repo + ")") : provider
        if (op === "install") {
            if (meta.installed && !targetChange)
                return pkg + (meta.installedVersion ? (" " + meta.installedVersion) : "") + " · Zaten kurulu · " + src
            var ver = targetChange ? (targetChange.new || "") : (meta.targetVersion || "")
            var status = (targetChange && targetChange.old) ? ("Güncelleme: " + targetChange.old + " → " + ver) : ("Kurulu değil" + (ver ? (" · " + ver) : ""))
            return pkg + " · " + status + " · " + src
        }
        if (op === "remove") {
            var rver = targetChange ? (targetChange.old || "") : (meta.installedVersion || "")
            return pkg + (rver ? (" " + rver) : "") + " · Kurulu (kaldırılacak) · " + src
        }
        return ""
    }
    readonly property string packageCompactSummary: {
        if (!card.changes.length) return ""
        function fmtBytes(b) {
            if (!b || b <= 0) return ""
            if (b >= 1073741824) return (b / 1073741824).toFixed(2).replace(".", ",") + " GiB"
            if (b >= 1048576) return (b / 1048576).toFixed(1).replace(".", ",") + " MiB"
            return Math.max(1, Math.round(b / 1024)) + " KiB"
        }
        var totalBytes = card.changes.reduce(function(total, row) { return total + Math.max(0, row.download || 0) }, 0)
        var sizeStr = fmtBytes(totalBytes)
        var bits = []
        var pkg = backend.packages.review.package || ""
        var op = backend.packages.review.operation || ""
        if (op === "update" || !pkg) {
            bits.push(card.changes.length + " paket")
            if (sizeStr) bits.push(sizeStr + " indirme")
            return bits.join(" · ")
        } else {
            var tgtDl = fmtBytes(meta.targetDownload || (targetChange ? (targetChange.download || 0) : 0))
            var depDl = fmtBytes(meta.dependencyDownload || 0)
            var upgDl = fmtBytes(meta.upgradeDownload || 0)
            var deps = meta.dependencyCount || 0
            var upgs = meta.upgradeCount || 0
            if (tgtDl) bits.push("Hedef: " + tgtDl)
            if (deps > 0) bits.push(deps + " ek bağımlılık" + (depDl ? (" (" + depDl + ")") : ""))
            if (upgs > 0) bits.push(upgs + " sistem güncellemesi" + (upgDl ? (" (" + upgDl + ")") : ""))
            bits.push("Toplam " + card.changes.length + " paket")
            if (sizeStr && (deps > 0 || upgs > 0 || !tgtDl)) bits.push("Toplam: " + sizeStr)
        }
        if (backend.packages.review.provider === "flatpak" && backend.packages.review.scope === "user")
            bits.push("Yönetici şifresi gerekmez")
        else
            bits.push("Yönetici onayı (Polkit) gerekir")
        return bits.join(" · ")
    }
    readonly property string fullBackupDetail: backend.packages.backupStatus || backend.packages.review.backup_note || ""
    readonly property string shortProtectionSummary: {
        if (backend.packages.backupFailed)
            return "Sistem yedeği (snapshot) doğrulanamadı; devam etmeden önce ayrıntıları incele."
        if (fullBackupDetail.length > 0) {
            if (fullBackupDetail.indexOf("Snapper") >= 0 || fullBackupDetail.indexOf("Btrfs") >= 0 || fullBackupDetail.indexOf("snapshot") >= 0)
                return "İşlem öncesinde sistem yedeği hazırlanacak."
            if (fullBackupDetail.length > 105)
                return fullBackupDetail.slice(0, 100).trim() + "…"
            return fullBackupDetail
        }
        if (backend.packages.review.operation === "update")
            return "İşlem öncesinde sistem yedeği hazırlanacak."
        return ""
    }
    readonly property bool hasTechnicalDetails: card.changes.length > 0 || card.fullBackupDetail.length > 0

    property UiDialog approval: UiDialog {
        id: consent; objectName: "packageConsent"; parent: Overlay.overlay
        property string reviewedDigest: ""
        anchors.centerIn: parent; preferredWidth: 550; tone: "root"; glyph: "shield"
        title: backend.packages.backupFailed ? "Yedek doğrulanamadı" : "Paket işlemini onayla"
        ColumnLayout {
            width: parent.width; spacing: 10
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.textSecondary; text: "Gösterilen paketler ve bağımlılık değişiklikleri uygulanacak. Liste değişirse yeniden onay istenir. Sistem şifreni yalnızca açılan yetkilendirme ekranına gir." }
            Text { visible: text.length > 0; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: backend.packages.backupFailed ? theme.warning : theme.muted; font.pixelSize: 12; text: backend.packages.review.backup_note || "" }
            Text { visible: backend.packages.review.provider !== "flatpak"; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: "Paket kurulum betikleri ve kancaları sistem yetkisi kullanabilir." }
            UiCheck { id: backupConsent; objectName: "backupOverrideConsent"; visible: backend.packages.backupFailed; text: "Yedek doğrulanmadığı halde devam etmeyi ayrıca onaylıyorum"; checked: false }
            Text { objectName: "packageConsentCriticalWarning"; visible: card.showCriticalWarning; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.warning; text: "Kritik sistem, çekirdek veya sürücü paketleri etkileniyor. Devam etmeden önce paket listesini dikkatlice incele." }
        }
        footer: UiDialogActions {
            ActionButton { objectName: "cancelPackageConsent"; text: "Vazgeç"; quiet: true; onClicked: consent.reject() }
            ActionButton { objectName: "confirmPackageOperation"; text: "Onayla ve çalıştır"; primary: true; tone: "root"; glyph: "shield"; enabled: backend.packages.canApprove && consent.reviewedDigest === backend.packages.reviewDigest && (!backend.packages.backupFailed || backupConsent.checked); onClicked: { consent.accept(); backend.packages.approve(backend.packages.backupFailed && backupConsent.checked, "", consent.reviewedDigest) } }
        }
        onAboutToShow: { reviewedDigest = backend.packages.reviewDigest; backupConsent.checked = false }
    }

    Text {
        objectName: "packageModeHint"
        visible: backend.mode !== "Root" && !!backend.packages.review.operation
        Layout.fillWidth: true
        text: card.showCriticalWarning
            ? "Temel sistem paketleri değişiyor. Uygulamak için Tam Yetki moduna geçip isteği yeniden oluştur."
            : "Sadece Öneri modunda paket değişikliği yapılmaz. Uygulamak için Tam Yetki moduna geçip isteği yeniden oluştur."
        color: theme.warning; font.pixelSize: 12; wrapMode: Text.WordWrap
    }

    Text {
        objectName: "packageTargetHeadline"
        Layout.fillWidth: true
        visible: card.packageHeadline.length > 0
        text: card.packageHeadline
        color: theme.text
        font.pixelSize: 13
        font.weight: Font.Medium
        wrapMode: Text.WordWrap
    }

    Text {
        objectName: "packageSummaryLine"
        Layout.fillWidth: true
        visible: card.packageCompactSummary.length > 0
        text: card.packageCompactSummary
        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap
    }

    StatusBadge {
        objectName: "packageProtectionSummary"
        Layout.fillWidth: true
        visible: text.length > 0
        tone: backend.packages.backupFailed ? "warning" : ""
        text: card.shortProtectionSummary
    }

    Text {
        objectName: "packageCardCriticalWarning"
        Layout.fillWidth: true
        visible: card.showCriticalWarning
        text: "Kritik sistem paketleri değişecek. Tam Yetkisi ve ayrı onay gerekir."
        color: theme.warning; font.pixelSize: 12
        wrapMode: Text.Wrap
    }

    DetailsSection {
        id: technical
        objectName: "packageTechnicalDetails"
        Layout.fillWidth: true
        visible: card.hasTechnicalDetails
        Text {
            objectName: "packageBackupTechnicalText"
            visible: card.fullBackupDetail.length > 0
            Layout.fillWidth: true
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: backend.packages.backupFailed ? theme.warning : theme.muted
            font.pixelSize: 12
            text: card.fullBackupDetail
        }
        UiScrollView {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(128, packageRows.implicitHeight)
            visible: card.changes.length > 0
            contentWidth: availableWidth; clip: true
            ColumnLayout {
                id: packageRows; width: parent.width; spacing: 3
                Repeater {
                    model: card.changes
                    delegate: Text {
                        required property var modelData
                        Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                        color: theme.textSecondary; font.pixelSize: 12
                        text: modelData.name + " · " + (modelData.old || "Kurulu değil") + " → " + (modelData.new || "Kaldırılacak") + " · " + modelData.source
                    }
                }
            }
        }
    }

    Text {
        Layout.fillWidth: true
        text: backend.packages.output
        visible: text.length > 0
        color: backend.packages.backupFailed ? theme.warning : theme.textSecondary
        font.pixelSize: 12
        wrapMode: Text.Wrap; textFormat: Text.PlainText
    }
    Text {
        objectName: "packagePlanChangedNotice"
        visible: card.planChangedLock
        Layout.fillWidth: true
        text: "Plan değişti; yeni planı inceleyebilmen için onay düğmesi kısa süreliğine kapatıldı."
        color: theme.warning
        font.pixelSize: 12
        wrapMode: Text.WordWrap
        textFormat: Text.PlainText
    }
    UiProgress { Layout.fillWidth: true; visible: backend.packages.busy; from: 0; to: 100; value: backend.packages.percent; indeterminate: value === 0; Accessible.name: "Paket işlemi ilerlemesi" }
    Flow {
        Layout.fillWidth: true; spacing: 8
        ActionButton {
            objectName: "approvePackageOperation"
            focus: false
            focusPolicy: Qt.TabFocus
            activeFocusOnTab: true
            onVisibleChanged: if (visible && activeFocus) focus = false
            text: {
                if (card.planChangedLock) return "Plan değişti"
                if (backend.packages.backupFailed) return "Yedek uyarısını incele"
                if (card.needsSecondDialog || card.opType === "update" || card.showCriticalWarning || card.removesOtherPackages) return "İncele ve onayla"
                if (card.opType === "install") return "Onayla ve kur"
                if (card.opType === "remove") return "Onayla ve kaldır"
                return "İncele ve onayla"
            }
            primary: true
            tone: "root"
            glyph: "shield"
            enabled: (
                backend.mode !== "Sadece Öneri"
                && backend.packages.canApprove
                && !card.planChangedLock
                && card.displayedDigest.length > 0
                && card.displayedDigest === String(backend.packages.reviewDigest || "")
                && (card.changes.length > 0 || card.opType === "update")
            )
            onClicked: {
                if (backend.mode === "Sadece Öneri" || !backend.packages.canApprove)
                    return
                if (card.planChangedLock || !card.displayedDigest || card.displayedDigest !== String(backend.packages.reviewDigest || ""))
                    return
                if (card.needsSecondDialog)
                    consent.open()
                else
                    backend.packages.approve(false, "", card.displayedDigest)
            }
        }
        ActionButton { objectName: "rejectPackageReview"; text: "İptal et"; quiet: true; enabled: !backend.packages.busy; onClicked: backend.packages.reject() }
    }
    Text {
        objectName: "packageVoiceApprovalHint"
        Layout.fillWidth: true
        visible: !!backend.voice && backend.voice.active && backend.packages.canApprove
        text: "Sesli olarak onaylayabilir veya iptal edebilirsin."
        color: theme.muted
        font.pixelSize: 11
        wrapMode: Text.WordWrap
        textFormat: Text.PlainText
    }
}
