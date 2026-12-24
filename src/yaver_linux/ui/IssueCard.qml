import QtQuick
import QtQuick.Layouts

// Clean Single-Glance Issue Card (6 essential elements in default view; all technical details & secondary actions inside drawer)
// Part of HealthSecurityPage; "root" and "theme" are that page's.
SurfaceCard {
    id: card
    required property var issue
    readonly property bool focused: root.focusIssueKey !== "" && card.issue.key === root.focusIssueKey
    readonly property string tier: root.issueTier(card.issue)
    readonly property color toneInk: (card.issue.false_positive || card.issue.status !== "active") ? theme.muted : root.tierColor(card.tier)
    property bool evidenceOpen: card.focused

    readonly property string shortTitle: {
        if (card.issue.short_title && String(card.issue.short_title).trim().length > 0)
            return String(card.issue.short_title).trim()
        if (card.issue.title_tr && String(card.issue.title_tr).trim().length > 0)
            return String(card.issue.title_tr).trim()
        var actor = String(card.issue.component || card.issue.actor_name || card.issue.app_name || "")
        return actor ? (actor + " — güvenlik kaydı") : "Güvenlik kaydı"
    }
    readonly property string affectsText: root.composeAffectsSummary(
        card.issue.affects_summary_tr,
        card.issue.plain_affects_me,
        card.issue.plain_what || card.issue.what_happened_tr || card.issue.measurements_tr
    )
    readonly property string whatToDoText: card.issue.status === "active"
        ? String(card.issue.what_to_do_tr || card.issue.plain_how_to_fix || card.issue.guardian_recommends_tr || card.issue.recommended_action_tr || "").trim()
        : ""
    readonly property var scIssue: (card.issue && card.issue.simple_card && typeof card.issue.simple_card === "object")
        ? card.issue.simple_card
        : null
    readonly property string issuePrimaryAction: String(
        card.issue.primary_action || (card.scIssue && card.scIssue.primary_action) || card.issue.recommended_action || (card.scIssue && card.scIssue.recommended_action) || ""
    ).trim()
    readonly property string resolvedIssueSeverityLabel: {
        var explicit = String(card.issue.severity_label || (card.scIssue && card.scIssue.severity_label) || "").trim()
        if (explicit.length > 0) return explicit
        return root.tierLabel(card.tier)
    }
    readonly property string resolvedIssueVerificationStatus: String(
        card.issue.verification_status || (card.scIssue && card.scIssue.verification_status) || ""
    ).trim()
    readonly property string resolvedIssueVerificationLabel: {
        var explicit = String(card.issue.verification_label_tr || (card.scIssue && card.scIssue.verification_label_tr) || "").trim()
        if (explicit.length > 0) return explicit
        return root.verificationLabel(card.resolvedIssueVerificationStatus)
    }
    property string issueActionFeedback: ""
    readonly property bool useQuarantinePrimary: card.issue.status === "active" && Boolean(card.issue.can_quarantine)
    readonly property bool useHealthPrimary: card.issue.status === "active" && !useQuarantinePrimary && Boolean(card.issue.can_remediate_health)
    readonly property bool useGenericPrimary: card.issue.status === "active" && !useQuarantinePrimary && !useHealthPrimary
    readonly property bool isIssueNoAction: card.issuePrimaryAction === "no_action" || card.issuePrimaryAction === "no_action_needed"
    readonly property string genericPrimaryLabel: {
        if (card.issue.primary_action_label_tr && String(card.issue.primary_action_label_tr).trim().length > 0)
            return String(card.issue.primary_action_label_tr).trim()
        if (card.scIssue && card.scIssue.primary_action_label_tr && String(card.scIssue.primary_action_label_tr).trim().length > 0)
            return String(card.scIssue.primary_action_label_tr).trim()
        if (String(card.issue.rule_id || "") === "arch_pkg_vulnerabilities") return "Güncellemeyi önizle"
        return "Ek inceleme yap"
    }

    Layout.fillWidth: true
    implicitHeight: body.implicitHeight + 28
    border.color: card.focused
        ? theme.accent
        : (card.issue.status === "active" && card.tier === "critical" ? theme.dangerBorder : theme.border)
    border.width: card.focused ? 1.5 : 1

    ColumnLayout {
        id: body
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
        spacing: 10

        // 1. Short title + 2. Severity badge
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Text {
                objectName: "issueShortTitle_" + (card.issue.key || "")
                Layout.fillWidth: true
                text: card.shortTitle
                color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
            Rectangle {
                objectName: "issueVerificationBadge_" + (card.issue.key || "")
                Accessible.role: Accessible.StaticText
                Accessible.name: "Doğrulama durumu: " + card.resolvedIssueVerificationLabel
                visible: card.issue.status === "active" && card.resolvedIssueVerificationLabel.length > 0 && card.resolvedIssueVerificationLabel !== card.resolvedIssueSeverityLabel
                radius: 8; implicitHeight: 22; implicitWidth: issueVerTxt.implicitWidth + 14
                color: card.resolvedIssueVerificationStatus === "unverified"
                    ? theme.surfaceAlt
                    : Qt.rgba(root.verificationColor(card.resolvedIssueVerificationStatus).r, root.verificationColor(card.resolvedIssueVerificationStatus).g, root.verificationColor(card.resolvedIssueVerificationStatus).b, 0.11)
                border.width: 1
                border.color: card.resolvedIssueVerificationStatus === "unverified"
                    ? theme.border
                    : Qt.rgba(root.verificationColor(card.resolvedIssueVerificationStatus).r, root.verificationColor(card.resolvedIssueVerificationStatus).g, root.verificationColor(card.resolvedIssueVerificationStatus).b, 0.34)
                Text {
                    id: issueVerTxt
                    Accessible.ignored: true  // the badge itself is read out
                    anchors.centerIn: parent
                    text: card.resolvedIssueVerificationLabel
                    color: root.verificationColor(card.resolvedIssueVerificationStatus)
                    font.pixelSize: 12; font.weight: Font.DemiBold
                    textFormat: Text.PlainText
                }
            }
            Rectangle {
                objectName: "issueSeverityBadge_" + (card.issue.key || "")
                radius: 8; implicitHeight: 22; implicitWidth: badgeText.implicitWidth + 14
                color: (card.issue.status === "active" && card.tier !== "unverified")
                    ? Qt.rgba(card.toneInk.r, card.toneInk.g, card.toneInk.b, 0.13)
                    : theme.surfaceAlt
                border.width: 1
                border.color: (card.issue.status === "active" && card.tier !== "unverified")
                    ? Qt.rgba(card.toneInk.r, card.toneInk.g, card.toneInk.b, 0.36)
                    : theme.border
                Text {
                    id: badgeText
                    anchors.centerIn: parent
                    text: card.issue.status === "active"
                        ? card.resolvedIssueSeverityLabel
                        : (card.issue.status_tr || card.resolvedIssueSeverityLabel)
                    color: card.toneInk
                    font.pixelSize: 12; font.weight: Font.DemiBold
                    textFormat: Text.PlainText
                }
            }
        }

        // 3. Impact summary + 4. "Ne yapmalısın?"
        SimpleFindingBody {
            affectsSummary: card.affectsText
            whatToDo: card.whatToDoText
        }

        Text {
            Layout.fillWidth: true
            visible: card.issue.status !== "active" && Boolean(card.issue.resolution_tr)
            text: card.issue.status === "acknowledged" ? "Uyarı kapatıldı. Sorunun giderildiği doğrulanmadı." : (card.issue.resolution_tr || "")
            color: card.issue.status === "resolved" ? theme.success : theme.textSecondary
            font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
        }

        // 5. Single primary action button + quiet "Yaver ile incele"
        Flow {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "quarantineIssue_" + (card.issue.key || "")
                compact: true; primary: true
                visible: card.useQuarantinePrimary
                enabled: !backend.automation.busy
                glyph: "shield"
                text: String(card.issue.primary_action_label_tr || "Karantinaya al")
                onClicked: backend.automation.quarantineGuardianIssue(card.issue.key)
            }
            ActionButton {
                objectName: "remediateHealth_" + (card.issue.key || "")
                compact: true; primary: true
                visible: card.useHealthPrimary
                enabled: !backend.automation.busy
                glyph: "wrench"
                text: String(card.issue.primary_action_label_tr || "Çözümü incele")
                onClicked: backend.automation.remediateGuardianIssue(card.issue.key, false)
            }
            ActionButton {
                objectName: "primaryActionIssue_" + (card.issue.key || "")
                compact: true
                primary: !card.isIssueNoAction
                quiet: card.isIssueNoAction
                visible: card.useGenericPrimary
                enabled: !card.isIssueNoAction && !backend.automation.busy
                text: card.genericPrimaryLabel
                onClicked: {
                    var act = card.issuePrimaryAction
                    if (act === "update" || act === "update_system" || String(card.issue.rule_id || "") === "arch_pkg_vulnerabilities") {
                        backend.automation.investigateGuardianBlockWithYaver("pending_security_updates")
                    } else if (act === "follow_fix" || act === "wait_security_update") {
                        var pkgName = String(card.issue.package || card.issue.component || card.issue.actor_name || "").trim()
                        if (pkgName) {
                            backend.automation.followSecurityUpdate(pkgName, String(card.issue.key || ""))
                            card.issueActionFeedback = "«" + pkgName + "» güvenlik güncellemesi takibe alındı."
                        } else {
                            backend.automation.investigateGuardianIssueWithYaver(card.issue.key)
                        }
                    } else if (act === "restart_app") {
                        var appLbl = String(card.issue.actor_name || "Uygulama")
                        card.issueActionFeedback = "Açık pencerelerinizi kaydedip «" + appLbl + "» uygulamasını kapatıp yeniden açın."
                    } else if (act === "reboot_system") {
                        card.issueActionFeedback = "Güncel çekirdeğin etkinleşmesi için çalışmalarınızı kaydedip bilgisayarınızı uygun zamanda yeniden başlatın."
                    } else if (act === "consider_remove_package") {
                        card.issueActionFeedback = "Paket kaldırma değerlendirmesi Yaver ile salt-okunur açılıyor."
                        backend.automation.investigateGuardianIssueWithYaver(card.issue.key)
                    } else if (act === "quarantine" || act === "quarantine_malware") {
                        if (card.issue.can_quarantine) backend.automation.quarantineGuardianIssue(card.issue.key)
                        else backend.automation.investigateGuardianIssueWithYaver(card.issue.key)
                    } else {
                        backend.automation.investigateGuardianIssueWithYaver(card.issue.key)
                    }
                }
            }
            ActionButton {
                objectName: "investigateIssue_" + (card.issue.key || "")
                compact: true; quiet: true
                visible: Boolean(card.issue.can_investigate_jarvis)
                enabled: !backend.automation.busy
                text: "Yaver ile incele"
                onClicked: backend.automation.investigateGuardianIssueWithYaver(card.issue.key)
            }
            ActionButton {
                objectName: "deleteHistoryIssue_" + (card.issue.key || "")
                compact: true; quiet: true; tone: "danger"
                visible: card.issue.status !== "active"
                text: "Sil"
                onClicked: {
                    root.pendingDeleteHistoryKey = String(card.issue.key || "")
                    deleteHistoryIssueDialog.open()
                }
            }
        }

        // 6. Default-collapsed Technical details drawer
        Text {
            visible: card.issueActionFeedback.length > 0
            Layout.fillWidth: true
            text: card.issueActionFeedback
            color: theme.success; font.pixelSize: 12
            wrapMode: Text.WordWrap; textFormat: Text.PlainText
        }
        ActionButton {
            objectName: "techDetailsIssue_" + (card.issue.key || "")
            compact: true; quiet: true
            text: card.evidenceOpen ? "Teknik ayrıntılar ▴" : "Teknik ayrıntılar ▾"
            onClicked: card.evidenceOpen = !card.evidenceOpen
        }

        Rectangle {
            Layout.fillWidth: true
            visible: card.evidenceOpen
            radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
            implicitHeight: evCol.implicitHeight + 16
            ColumnLayout {
                id: evCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: ((card.issue.actor_name || card.issue.app_name || card.issue.component)
                            ? ("Bileşen: " + String(card.issue.actor_name || card.issue.app_name || card.issue.component) + " · ")
                            : "")
                        + "İlk: " + (card.issue.first_seen_tr || "—") + " · Son: " + (card.issue.last_seen_tr || "—")
                        + (card.issue.occurrences > 1 ? " (" + card.issue.occurrences + " kez)" : "")
                    color: theme.subtle; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                Text {
                    Layout.fillWidth: true
                    visible: Boolean(card.issue.permission_scope_tr) && card.issue.status === "active"
                    text: "İzin kapsamı: " + String(card.issue.permission_scope_tr || "")
                    color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                TextEdit {
                    id: evTxt
                    Layout.fillWidth: true
                    readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                    color: theme.textSecondary; font.pixelSize: 12; font.family: "monospace"
                    text: root.formatTechLines(
                        card.issue.technical_details,
                        String(card.issue.technical_details_tr || JSON.stringify(card.issue.evidence || {}, null, 2))
                    )
                }
                Flow {
                    Layout.fillWidth: true
                    visible: card.issue.status === "active"
                    spacing: 6
                    ActionButton {
                        objectName: "blockIssue_" + (card.issue.key || "")
                        compact: true; quiet: true; tone: "danger"
                        visible: Boolean(card.issue.can_block)
                        enabled: !backend.automation.busy
                        text: "Engelle"
                        onClicked: backend.automation.blockGuardianIssue(card.issue.key)
                    }
                    ActionButton {
                        objectName: "allowOnceIssue_" + (card.issue.key || "")
                        compact: true; quiet: true
                        visible: Boolean(card.issue.can_allow_once)
                        enabled: !backend.automation.busy
                        text: "Bir kez izin ver"
                        onClicked: backend.automation.allowGuardianIssueOnce(card.issue.key)
                    }
                    ActionButton {
                        objectName: "allowAlwaysIssue_" + (card.issue.key || "")
                        compact: true; quiet: true
                        visible: Boolean(card.issue.can_allow_always)
                        enabled: !backend.automation.busy
                        text: "Her zaman izin ver"
                        onClicked: backend.automation.allowGuardianIssueAlways(card.issue.key)
                    }
                    ActionButton {
                        objectName: "dismissIssue_" + (card.issue.key || "")
                        compact: true; quiet: true
                        visible: card.issue.status === "active"
                        text: "Uyarıyı kaldır"
                        hint: "Yalnızca uyarıyı kapatır. Sorunu çözmez veya programa izin vermez."
                        onClicked: backend.automation.dismissGuardianIssue(card.issue.key)
                    }
                }
            }
        }
    }
}
