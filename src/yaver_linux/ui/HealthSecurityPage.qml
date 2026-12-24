import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import QtQuick.Window

// Sistem Sağlığı ve Güvenlik: Avast tarzı modern, sade ve profesyonel arayüz.
// Yaver'in mevcut koyu temasını korur; sağlık ve güvenlik kapsamları kesin olarak ayrıdır.
// Ölçülemeyen veya kapalı alanlar asla güvenli/etkin gösterilmez; yapay 0-100 puan kullanılmaz.
Item {
    id: root
    objectName: root.scope === "security" ? "securityPage" : "systemHealthPage"
    Theme { id: theme }

    property string scope: "health"
    property int tab: 0
    property string selectedCardId: ""
    property string deletingRuleId: ""
    property string historyFilter: "all"
    property string editingRuleId: ""
    property var pendingDeleteQuarantine: null
    property string pendingDeleteHistoryKey: ""

    readonly property var quarantineItems: (backend && backend.automation) ? (backend.automation.guardianQuarantineItems || []) : []
    readonly property var permissionsList: (backend && backend.automation) ? (backend.automation.guardianPermissions || []) : []
    readonly property var followedSecurityPackages: (backend && backend.automation && backend.automation.guardianFollowedSecurityPackages)
        ? backend.automation.guardianFollowedSecurityPackages : []
    // "85,5" -> 85.5; "abc" ve "90abc" -> NaN. Geçersiz değeri kaydetmeyi Muhafız reddeder.
    function sayi(text) {
        var clean = String(text).trim().replace(",", ".")
        return clean.length > 0 ? Number(clean) : NaN
    }

    function isSecurityPackageFollowed(pkg, pacmanPkg, cardKey) {
        var list = root.followedSecurityPackages || []
        var p1 = String(pkg || "").trim().toLowerCase()
        var p2 = String(pacmanPkg || "").trim().toLowerCase()
        var ck = String(cardKey || "").trim().toLowerCase()
        for (var i = 0; i < list.length; i++) {
            var it = list[i] || ({})
            var lp = String(it.package || "").trim().toLowerCase()
            var lpac = String(it.pacman_package || "").trim().toLowerCase()
            var lck = String(it.card_key || "").trim().toLowerCase()
            if ((p1 && (lp === p1 || lpac === p1)) || (p2 && (lp === p2 || lpac === p2)) || (ck && lck === ck))
                return true
        }
        return false
    }
    readonly property var feedState: (backend && backend.automation) ? (backend.automation.guardianFeedState || ({})) : ({})
    readonly property var lastFileScan: (backend && backend.automation) ? (backend.automation.guardianLastFileScan || ({})) : ({})
    readonly property var scanProgress: (backend && backend.automation) ? (backend.automation.guardianScanProgress || ({})) : ({})
    readonly property var securityUpdateProgress: (backend && backend.automation) ? (backend.automation.guardianSecurityUpdateProgress || ({})) : ({})
    readonly property bool securityUpdating: (backend && backend.automation) ? Boolean(backend.automation.guardianSecurityUpdating) : false
    readonly property var enginesStatus: (backend && backend.automation) ? (backend.automation.guardianEnginesStatus || ({})) : ({})
    readonly property string lastSecurityUpdateText: {
        var fs = root.feedState || ({})
        if (fs.last_security_update_tr && fs.last_security_update_tr !== "—") return String(fs.last_security_update_tr)
        var prog = root.securityUpdateProgress || ({})
        if (prog.finished_at_tr) return String(prog.finished_at_tr)
        if (fs.last_success_tr && fs.last_success_tr !== "—") return String(fs.last_success_tr).replace(/\s*TSİ$/, "")
        return ""
    }
    function countLabel(label, n) { return n > 0 ? label + " (" + n + ")" : label }
    readonly property var daemonStatus: (backend && backend.automation) ? (backend.automation.guardianDaemonStatus || ({})) : ({})
    readonly property var quarantineActiveItems: {
        var out = []
        for (var i = 0; i < root.quarantineItems.length; i++) {
            var it = root.quarantineItems[i]
            if (it && it.status === "quarantined") out.push(it)
        }
        return out
    }
    readonly property var quarantineHistoryItems: {
        var out = []
        for (var i = 0; i < root.quarantineItems.length; i++) {
            var it = root.quarantineItems[i]
            if (it && it.status !== "quarantined") out.push(it)
        }
        return out
    }
    readonly property int quarantineActiveCount: root.quarantineActiveItems.length
    // Desktop notification click: open the exact event (issue key, or its rule id) with its evidence shown.
    property string focusIssueKey: ""
    function openIssue(key) {
        var k = String(key || "")
        if (!k) return false
        if (k.indexOf("vuln:") === 0 || k.indexOf("python:") === 0) {
            root.tab = 0
            root.focusIssueKey = k
            root.openCardDetail("vulnerabilities")
            if (backend && typeof backend.updateAppContextState === "function") {
                backend.updateAppContextState("security", "vulnerabilities", "vulnerabilities", k)
            }
            return true
        }
        var lists = [[root.byDomain(root.activeIssues, root.scope), root.scope === "security" ? 2 : 1, ""],
                     [root.scoped(root.ackIssues), 4, "acknowledged"], [root.scoped(root.resolvedIssues), 4, "resolved"]]
        for (var pass = 0; pass < 2; pass++) {
            for (var l = 0; l < lists.length; l++) {
                var items = lists[l][0]
                for (var i = 0; i < items.length; i++) {
                    if ((pass === 0 && items[i].key === k) || (pass === 1 && items[i].rule_id === k)) {
                        root.tab = lists[l][1]
                        if (lists[l][2]) root.historyFilter = lists[l][2]
                        root.focusIssueKey = items[i].key || k
                        if (backend && typeof backend.updateAppContextState === "function") {
                            backend.updateAppContextState(root.scope, String(root.tab), "", root.focusIssueKey)
                        }
                        return true
                    }
                }
            }
        }
        root.tab = root.scope === "security" ? 2 : 1
        return false
    }
    function openCardDetail(cardId) {
        var id = String(cardId || "")
        if (!id) return
        root.selectedCardId = id
        if (backend && typeof backend.updateAppContextState === "function") {
            backend.updateAppContextState(root.scope, "overview", id, root.focusIssueKey)
        }
        cardDetailDialog.open()
    }

    onVisibleChanged: {
        if (!visible && cardDetailDialog.opened) cardDetailDialog.close()
        if (!backend || !backend.automation) return
        if (root.scope === "security") backend.automation.setSecurityPageActive(visible)
        else backend.automation.setHealthPageActive(visible)
    }
    Component.onCompleted: {
        if (!backend || !backend.automation) return
        if (root.scope === "security") backend.automation.setSecurityPageActive(visible)
        else backend.automation.setHealthPageActive(visible)
    }

    readonly property var scan: (backend && backend.automation) ? (backend.automation.guardianLastScan || ({})) : ({})
    readonly property bool scanned: Boolean(root.scan.scanned_at)
    readonly property var health: root.scan.health || ({})
    readonly property var security: root.scan.security || ({})
    readonly property var activeIssues: (backend && backend.automation) ? (backend.automation.guardianIssuesActive || []) : []
    readonly property var ackIssues: (backend && backend.automation) ? (backend.automation.guardianIssuesAcknowledged || []) : []
    readonly property var resolvedIssues: (backend && backend.automation) ? (backend.automation.guardianIssuesResolved || []) : []
    readonly property var lastRemediation: (backend && backend.automation) ? (backend.automation.guardianLastRemediation || ({})) : ({})
    readonly property var coverage: root.scan.coverage || []
    readonly property var extendedCoverage: (root.scan.extended_coverage && root.scan.extended_coverage.available)
        ? root.scan.extended_coverage
        : ((backend && backend.automation) ? (backend.automation.guardianExtendedCoverage || ({})) : ({}))
    readonly property var dashboardSummary: (backend && backend.automation && backend.automation.guardianDashboardSummary)
        ? backend.automation.guardianDashboardSummary
        : (root.scan.dashboard_summary || ({}))
    readonly property var sixBlocks: {
        var direct = (backend && backend.automation) ? backend.automation.guardianSixBlocks : null
        if (direct && direct.length) return direct
        var dash = root.dashboardSummary || ({})
        if (dash.blocks && dash.blocks.length) return dash.blocks
        return root.fallbackSixBlocks()
    }
    readonly property var reportManifest: (backend && backend.automation && backend.automation.guardianReportManifest)
        ? backend.automation.guardianReportManifest
        : (root.scan.report_manifest || ({}))
    readonly property var pythonDepsSummary: root.findPythonDeps(root.extendedCoverage)
    readonly property var domainBlock: root.scope === "security" ? root.security : root.health
    readonly property var domainCoverage: root.scoped(root.coverage)
    readonly property int domainMeasured: root.countAvailable(root.domainCoverage)
    readonly property var cardsModel: root.scope === "security"
        ? (root.scan.security_cards && root.scan.security_cards.length ? root.scan.security_cards : root.fallbackSecurityCards())
        : (root.scan.health_cards && root.scan.health_cards.length ? root.scan.health_cards : root.fallbackHealthCards())
    readonly property var selectedCard: root.findCard(root.selectedCardId)
    readonly property var severities: [
        { key: "critical", label: "Kritik" }, { key: "high", label: "Yüksek" },
        { key: "medium", label: "Orta" }, { key: "low", label: "Düşük" }
    ]
    readonly property var ops: [">", ">=", "<", "<="]

    function findPythonDeps(ext) {
        if (!ext) return null
        if (ext.python_deps && typeof ext.python_deps === "object") return ext.python_deps
        var cats = ext.categories || []
        for (var i = 0; i < cats.length; i++) {
            if (cats[i] && cats[i].id === "python_deps") return cats[i]
        }
        return null
    }
    function scoped(list) { return root.byDomain(list, root.scope) }
    function byDomain(list, domain) {
        var out = []
        if (!list) return out
        for (var i = 0; i < list.length; i++)
            if ((list[i].domain || "health") === domain) out.push(list[i])
        return out
    }
    function countAvailable(list) {
        var n = 0
        for (var i = 0; i < list.length; i++) if (list[i].available) n++
        return n
    }
    function findCard(cid) {
        if (!cid) return null
        var list = root.cardsModel || []
        for (var i = 0; i < list.length; i++)
            if (list[i].id === cid) return list[i]
        return null
    }
    function cardIssues(card) {
        if (!card || !card.issue_keys || !card.issue_keys.length) return []
        var keys = card.issue_keys
        var out = []
        for (var i = 0; i < root.activeIssues.length; i++) {
            var it = root.activeIssues[i]
            if (keys.indexOf(String(it.key || "")) >= 0) out.push(it)
        }
        return out
    }
    // Strict color discipline:
    // - Red (theme.danger): ONLY confirmed critical/active risks.
    // - Amber (theme.warning): Needs review, standby kernel, moderate/attention items.
    // - Neutral (theme.muted / theme.textSecondary): Unverified packages & informational states.
    // - Green (theme.success): ONLY verified clean states ("Bilinen açık yok", never "tamamen güvenli").
    function tierColor(tier) {
        var t = String(tier || "")
        if (t === "critical") return theme.danger
        if (t === "attention" || t === "partial") return theme.warning
        if (t === "clean" || t === "ok") return theme.success
        if (t === "unverified") return theme.muted
        if (t === "info") return theme.textSecondary
        return theme.muted
    }
    function tierLabel(tier) {
        var t = String(tier || "")
        if (t === "critical") return "Kritik"
        if (t === "attention" || t === "partial") return "İncelenmeli"
        if (t === "unverified") return "Doğrulanamadı"
        if (t === "clean" || t === "ok") return "Bilinen açık yok"
        return "Bilgi"
    }
    function verificationLabel(vStatus) {
        var s = String(vStatus || "").trim().toLowerCase()
        if (s === "verified_affected") return "Doğrulanmış açık"
        if (s === "potential_match") return "Olası eşleşme"
        if (s === "unaffected") return "Etkilenmiyor"
        if (s === "fixed") return "Düzeltildi"
        if (s === "unverified") return "Doğrulanamadı"
        return ""
    }
    function verificationColor(vStatus) {
        var s = String(vStatus || "").trim().toLowerCase()
        if (s === "verified_affected") return theme.danger
        if (s === "potential_match") return theme.warning
        if (s === "unaffected" || s === "fixed") return theme.success
        return theme.muted
    }
    function composeAffectsSummary(explicitSummary, affectsMe, whatText) {
        var direct = String(explicitSummary || "").trim()
        if (direct.length > 0) return direct
        var aff = String(affectsMe || "").trim()
        var what = String(whatText || "").trim()
        if (aff.length > 0 && what.length > 0) {
            if (aff.toLowerCase().indexOf(what.toLowerCase().slice(0, 24)) >= 0 || aff.length >= 90) {
                return aff
            }
            return aff + " " + what
        }
        return aff || what
    }
    function blockIconKind(blockId) {
        if (blockId === "malware_status") return "file_shield"
        if (blockId === "verified_vulnerabilities") return "bug_shield"
        if (blockId === "needs_review") return "alert"
        if (blockId === "unverified_packages") return "layers"
        if (blockId === "pending_security_updates") return "refresh"
        if (blockId === "recommended_safe_actions") return "check"
        return "shield"
    }
    function statusColor(st) {
        if (st === "critical") return theme.danger
        if (st === "attention" || st === "partial") return theme.warning
        if (st === "ok" || st === "clean") return theme.success
        if (st === "unverified") return theme.muted
        return theme.muted
    }
    function extStatusColor(st) {
        if (st === "audited") return theme.success
        if (st === "affected") return theme.warning
        if (st === "outdated_unknown") return theme.warning
        if (st === "unverified") return theme.muted
        return theme.muted
    }
    // Critical alerts are never closed in bulk without a confirmation; the keys are the ones the dialog names.
    property var pendingDismissAll: ({ domain: "security", critical: [], total: 0 })
    function requestDismissAll(domain) {
        var active = root.byDomain(root.activeIssues, domain)
        var critical = active.filter(function(i) { return Boolean(i.critical_alert) })
        if (critical.length === 0) {
            backend.automation.dismissAllGuardianIssues(domain)
            return
        }
        root.pendingDismissAll = { domain: domain, critical: critical, total: active.length }
        dismissCriticalDialog.open()
    }
    function issueTier(issue) {
        if (!issue) return "unverified"
        if (issue.false_positive) return "unverified"
        if (issue.severity_tier) return String(issue.severity_tier)
        if (String(issue.impact_scope || "") === "standby_kernel") return "attention"
        var badge = String(issue.threat_badge_tr || "")
        if (badge === "Şüpheli olay") return "attention"
        var sev = String(issue.severity || "medium")
        if (sev === "critical") return "critical"
        if (sev === "high" || sev === "medium") return "attention"
        return "unverified"
    }
    function runningKernelText() {
        var ds = root.dashboardSummary || ({})
        var rk = ds.running_kernel || ({})
        var pkg = String(rk.package || "")
        var rel = String(rk.release || "")
        if (pkg && rel) return pkg + " (" + rel + ")"
        return pkg || rel || ""
    }
    function fallbackSixBlocks() {
        return [
            { id: "malware_status", title_tr: "Zararlı Yazılım Durumu", tier: "unverified", count: 0, headline_tr: "Tarama sonucu hazırlanıyor", detail_tr: "Gerçek zamanlı koruma ve dosya taraması sonuçları burada özetlenir.", items_preview: [] },
            { id: "verified_vulnerabilities", title_tr: "Doğrulanmış Açıklar", tier: "unverified", count: 0, headline_tr: "Tarama sonucu hazırlanıyor", detail_tr: "Yalnız aktif sistemi etkileyen doğrulanmış paket ve Python açıkları gösterilir.", items_preview: [] },
            { id: "needs_review", title_tr: "İncelenmesi Gereken Kayıtlar", tier: "unverified", count: 0, headline_tr: "Kayıtlar hazırlanıyor", detail_tr: "Çalışmayan yedek çekirdek kayıtları ve belirsiz uyarılar burada ayrılır.", items_preview: [] },
            { id: "unverified_packages", title_tr: "Doğrulanamayan Paketler", tier: "unverified", count: 0, headline_tr: "Kapsam bilgisi hazırlanıyor", detail_tr: "CachyOS'a özel, AUR veya yerel paketler güvenli ilan edilmeden ayrıca listelenir.", items_preview: [] },
            { id: "pending_security_updates", title_tr: "Bekleyen Güvenlik Güncellemeleri", tier: "unverified", count: 0, headline_tr: "Güncelleme durumu kontrol ediliyor", detail_tr: "Doğrulanmış güvenlik düzeltmesi içeren bekleyen paketler burada özetlenir.", items_preview: [] },
            { id: "recommended_safe_actions", title_tr: "Önerilen Güvenli İşlemler", tier: "clean", count: 1, headline_tr: "Akıllı Tarama veya Yaver ile inceleme başlatabilirsiniz", detail_tr: "Sisteminizde izinsiz değişiklik yapılmaz; tüm adımlar onaylı ilerler.", items_preview: [] }
        ]
    }
    function openBlockDetail(blockId) {
        var bid = String(blockId || "")
        if (bid === "malware_status") {
            root.tab = root.byDomain(root.activeIssues, "security").length > 0 ? 2 : 7
        } else if (bid === "verified_vulnerabilities" || bid === "unverified_packages") {
            root.openCardDetail("vulnerabilities")
        } else if (bid === "needs_review") {
            if (root.byDomain(root.activeIssues, "security").length > 0) root.tab = 2
            else root.openCardDetail("vulnerabilities")
        } else if (bid === "pending_security_updates") {
            backend.automation.investigateGuardianBlockWithYaver("pending_security_updates")
        } else if (bid === "recommended_safe_actions") {
            backend.automation.runGuardianScan()
        }
    }
    function blockDetailLabel(blockId) {
        var bid = String(blockId || "")
        if (bid === "malware_status") return root.byDomain(root.activeIssues, "security").length > 0 ? "Uyarıları gör" : "Taramayı aç"
        if (bid === "verified_vulnerabilities") return "Açıkları gör"
        if (bid === "needs_review") return "Kayıtları gör"
        if (bid === "unverified_packages") return "Kapsamı gör"
        if (bid === "pending_security_updates") return "Güncellemeleri önizle"
        if (bid === "recommended_safe_actions") return "Akıllı Tarama"
        return "Ayrıntı"
    }
    function formatTechLines(techObj, fallbackText) {
        var lines = []
        if (techObj && typeof techObj === "object") {
            if (techObj.package) lines.push("Paket: " + String(techObj.package))
            if (techObj.pacman_package && techObj.pacman_package !== techObj.package) lines.push("Sistem paketi (pacman): " + String(techObj.pacman_package))
            if (techObj.managed_by) lines.push("Paket yönetimi: " + String(techObj.managed_by))
            if (techObj.installed_version) lines.push("Kurulu sürüm: " + String(techObj.installed_version))
            if (techObj.fixed_version) lines.push("Düzeltme sürümü: " + String(techObj.fixed_version))
            if (techObj.upstream_fix_commit) lines.push("Üst kaynak düzeltmesi: " + String(techObj.upstream_fix_commit))
            if (techObj.impact_scope) {
                var sc = String(techObj.impact_scope)
                lines.push("Etki kapsamı: " + (sc === "standby_kernel" ? "Çalışmayan yedek çekirdek (standby_kernel)" : (sc === "active_system" ? "Aktif sistem" : sc)))
            }
            if (techObj.running_kernel_package || techObj.running_kernel_release) {
                lines.push("Aktif çekirdek: " + String(techObj.running_kernel_package || "") + (techObj.running_kernel_release ? " (" + String(techObj.running_kernel_release) + ")" : ""))
            }
            if (techObj.identifiers && techObj.identifiers.length) {
                lines.push("Kimlikler (CVE/AVG/PYSEC): " + techObj.identifiers.join(", "))
            }
            if (techObj.source_db) lines.push("Kaynak veritabanı: " + String(techObj.source_db))
            if (techObj.verification_label_tr) lines.push("Doğrulama durumu: " + String(techObj.verification_label_tr))
            if (techObj.path_masked) lines.push("Dosya yolu: " + String(techObj.path_masked))
            if (techObj.pid && Number(techObj.pid) > 0) lines.push("Süreç kimliği (PID): " + String(techObj.pid))
            if (techObj.sha256) lines.push("SHA-256: " + String(techObj.sha256))
            if (techObj.summary_text) {
                if (lines.length > 0) lines.push("")
                lines.push(String(techObj.summary_text))
            }
        }
        if (lines.length > 0) return lines.join("\n")
        return String(fallbackText || "Ek teknik kayıt bulunmuyor.")
    }
    function heroIconKind() {
        var st = root.scanned ? String(root.domainBlock.state || "inactive") : "inactive"
        if (st === "critical" || st === "attention") return "alert"
        if (root.scope === "security") return backend.automation.guardianRealtimeEnabled ? "file_shield" : "shield"
        return st === "ok" ? "check" : "pulse"
    }
    function heroTitle() {
        if (!backend.automation.guardianEnabled)
            return root.scope === "security" ? "Güvenlik izleme kapalı" : "Sağlık izleme kapalı"
        if (!root.scanned)
            return root.scope === "security" ? "Güvenlik taraması hazırlanıyor…" : "Sağlık taraması hazırlanıyor…"
        var st = String(root.domainBlock.state || "unknown")
        if (root.scope === "security") {
            if (st === "critical") return "Kritik güvenlik uyarısı var"
            if (st === "attention") return "İncelenmesi gereken güvenlik uyarısı var"
            if (st === "ok") return backend.automation.guardianRealtimeEnabled ? "Koruma etkin" : "Ölçülen alanlarda tehdit yok"
            if (st === "partial") return backend.automation.guardianRealtimeEnabled ? "Koruma etkin · Kısmi kapsam" : "Ölçülen alanlarda tehdit yok"
            return "Henüz taranmadı"
        }
        if (st === "critical") return "Kritik sistem sağlığı sorunu"
        if (st === "attention") return "Dikkat gerektiren sağlık bulgusu"
        if (st === "ok") return "Sistem sağlıklı"
        if (st === "partial") return "Ölçülen bileşenler sağlıklı"
        return "Henüz taranmadı"
    }
    function healthHeroColor() {
        if (!backend.automation.guardianEnabled) return theme.muted
        var st = root.scanned ? String(root.domainBlock.state || "ok") : "inactive"
        if (st === "critical") return theme.danger
        if (st === "attention") return theme.warning
        if (st === "ok" || st === "partial") return theme.success
        return theme.info
    }
    function healthHeroDescription() {
        if (!backend.automation.guardianEnabled)
            return "Otomatik sağlık izleme kapalı. Durum yalnız elle tarama yaptığınızda güncellenir."
        if (!root.scanned)
            return "Donanım sensörleri, SSD sağlığı, kararlılık ve sistem servisleri kontrol ediliyor."
        var covTxt = root.domainCoverage.length > 0
            ? (root.domainMeasured + "/" + root.domainCoverage.length + " bileşen ölçülüyor")
            : "Ölçüm kapsamı hazırlanıyor"
        var st = String(root.domainBlock.state || "unknown")
        if (st === "critical")
            return covTxt + " · Kritik sistem sağlığı sorunu saptandı; Aktif Sorunlar sekmesini inceleyin."
        if (st === "attention")
            return covTxt + " · Dikkat gerektiren sağlık bulgusu var; ayrıntıları karttan görebilirsiniz."
        if (st === "partial")
            return covTxt + " · Ölçülen bileşenler sağlıklı; ölçülemeyen alanları Kapsam sekmesinden görebilirsiniz."
        return covTxt + " · Depolama, sıcaklık, performans ve sistem servisleri normal aralıkta."
    }
    function securityHeroColor() {
        if (!backend.automation.guardianEnabled) return theme.muted
        var ds = root.dashboardSummary || ({})
        if (ds.overall_tier) return root.tierColor(ds.overall_tier)
        var st = root.scanned ? String(root.domainBlock.state || "ok") : "ok"
        if (st === "critical") return theme.danger
        if (st === "attention") return theme.warning
        if (st === "unverified") return theme.info
        return theme.success
    }
    function securityHeroDescription() {
        if (!backend.automation.guardianEnabled)
            return "Güvenlik izleme duraklatıldı. Koruma Ayarları sekmesinden yeniden açabilirsiniz."
        var ds = root.dashboardSummary || ({})
        if (ds.overall_label_tr) {
            var kTxt = root.runningKernelText()
            return String(ds.overall_label_tr) + (kTxt ? " · Aktif çekirdek: " + kTxt : "")
        }
        var st = root.scanned ? String(root.domainBlock.state || "unknown") : "unknown"
        if (st === "critical")
            return "İncelenmesi gereken kritik güvenlik uyarısı bulundu. Aktif Uyarılar sekmesini kontrol edin."
        if (st === "attention")
            return "Dikkat gerektiren güvenlik bulgusu var. Ayrıntıları ilgili karttan inceleyebilirsiniz."
        if (!backend.automation.guardianRealtimeEnabled)
            return "Gerçek zamanlı koruma kapalı. İsteğe bağlı tarama ve güvenlik güncellemeleri hazır."
        if (st !== "ok") return "Bazı kontroller tamamlanmadı. Kapsamı aşağıdaki kartlardan inceleyin."
        return "Tamamlanan kontrollerde etkin bir uyarı bulunmadı."
    }
    function sourceNamesCsv(list) {
        if (!list || !list.length) return ""
        var out = []
        for (var i = 0; i < list.length; i++) {
            var lbl = String((list[i] && list[i].label_tr) || "")
            if (lbl) out.push(lbl)
        }
        return out.join(", ")
    }
    function heroSubtitle() {
        var parts = []
        if (root.scan.live_updated_tr) parts.push("Canlı: " + root.scan.live_updated_tr)
        else if (root.scanned) parts.push("Son tarama: " + (root.scan.scanned_at_tr || "—"))
        else parts.push("İlk tarama bekleniyor")
        if (root.domainCoverage.length > 0)
            parts.push(root.domainMeasured + "/" + root.domainCoverage.length + " alan ölçülüyor")
        if (root.scope === "security") {
            var rt = backend.automation.guardianRealtimeStatus || ({})
            parts.push(rt.active ? "Anlık koruma açık" : "Anlık koruma kapalı")
        }
        return parts.join(" · ")
    }
    function minutes(sec) {
        var s = Number(sec || 0)
        return s >= 60 ? Math.round(s / 60) + " dk" : s + " sn"
    }
    function fmtCount(n) {
        var v = Math.max(0, Math.floor(Number(n || 0)))
        return String(v).replace(/\B(?=(\d{3})+(?!\d))/g, ".")
    }
    function historyItems() {
        var out = []
        if (root.historyFilter === "all" || root.historyFilter === "resolved")
            out = out.concat(root.scoped(root.resolvedIssues))
        if (root.historyFilter === "all" || root.historyFilter === "acknowledged")
            out = out.concat(root.scoped(root.ackIssues))
        out.sort(function(a, b) { return String(b.last_seen || "").localeCompare(String(a.last_seen || "")) })
        return out
    }
    function scopedLogHistory() {
        var raw = backend.automation.guardianHistory || []
        var out = []
        for (var i = 0; i < raw.length; i++) {
            var rid = String(raw[i].rule_id || "")
            var isSec = rid.indexOf("realtime_") === 0 || rid === "auth_failure_burst" || rid === "new_listening_port"
                || rid === "persistence_changed" || rid === "sensitive_file_changed"
                || rid === "yaver_managed_file_modified" || rid === "arch_pkg_vulnerabilities"
            if ((root.scope === "security" && isSec) || (root.scope === "health" && !isSec)) out.push(raw[i])
        }
        return out
    }
    function fallbackHealthCards() {
        return [
            { id: "storage", title: "Depolama Sağlığı", icon: "disk", status: "inactive", status_tr: "Bekliyor", headline: "—", subtitle: "Disk sağlığı kontrol ediliyor", summary_tr: "Disk sağlığı, tahmini aşınma, SMART hataları ve disk gecikmesi.", details: [], action_key: "smart_polkit", action_label: "Tam SMART Oku (Polkit)" },
            { id: "thermal", title: "Sıcaklık ve Soğutma", icon: "thermometer", status: "inactive", status_tr: "Bekliyor", headline: "—", subtitle: "Sensörler okunuyor", summary_tr: "Aşırı ısınma ve soğutma durumu.", details: [] },
            { id: "hardware_errors", title: "Donanım ve Sürücü Hataları", icon: "driver", status: "inactive", status_tr: "Bekliyor", headline: "—", subtitle: "Günlükler inceleniyor", summary_tr: "Grafik sürücüsü ve donanım arıza kayıtları.", details: [] },
            { id: "stability", title: "Sistem Kararlılığı", icon: "pulse", status: "inactive", status_tr: "Bekliyor", headline: "—", subtitle: "Çökme kayıtları inceleniyor", summary_tr: "Bellek taşması ve uygulama çökmeleri.", details: [] },
            { id: "performance", title: "Performans ve Tepki", icon: "gauge", status: "inactive", status_tr: "Bekliyor", headline: "—", subtitle: "Darboğazlar ölçülüyor", summary_tr: "Sistem bekleme baskısı ve bellek sıkışması.", details: [] },
            { id: "services", title: "Sistem Servisleri", icon: "server", status: "inactive", status_tr: "Bekliyor", headline: "—", subtitle: "Arka plan servisleri denetleniyor", summary_tr: "Başarısız sistem ve kullanıcı servisleri.", details: [] }
        ]
    }
    function fallbackSecurityCards() {
        var rt = backend.automation.guardianRealtimeStatus || ({})
        var rtOn = Boolean(rt.active)
        return [
            { id: "realtime", title: "Gerçek Zamanlı Koruma", icon: "radar", status: rtOn ? "ok" : "inactive", status_tr: rtOn ? "Etkin" : "Kapalı", headline: rtOn ? "Etkin" : "Kapalı", subtitle: rtOn ? "Anlık dosya ve süreç koruması açık" : "Koruma ayarlarından açılabilir", summary_tr: "Anlık dosya, süreç ve yetki yükseltme izleme.", details: [], action_key: "toggle_realtime", action_label: rtOn ? "Korumayı Duraklat" : "Gerçek Zamanlı Korumayı Aç" },
            { id: "privacy", title: "Gizlilik ve Parola Koruması", icon: "lock", status: rtOn ? "ok" : "inactive", status_tr: rtOn ? "Korunuyor" : "Kapalı", headline: rtOn ? "Korunuyor" : "Kapalı", subtitle: "Parola ve çerez içeriği asla okunmaz", summary_tr: "KWallet, SSH, GnuPG ve tarayıcı çerez koruması.", details: [] },
            { id: "suspicious_apps", title: "Şüpheli Uygulamalar", icon: "app_scan", status: "inactive", status_tr: "Bekliyor", headline: "—", subtitle: "Çalışan uygulamalar inceleniyor", summary_tr: "Süreç kökeni ve silinmiş ikili denetimi.", details: [], action_key: "investigate_security", action_label: "Süreç ve Bağlantı İncelemesi Çalıştır" },
            { id: "network", title: "Ağ Güvenliği", icon: "network", status: "inactive", status_tr: "Bekliyor", headline: "—", subtitle: "Açık portlar doğrulanıyor", summary_tr: "Açık portlar ve dış bağlantılar.", details: [] },
            { id: "integrity", title: "Sistem Bütünlüğü", icon: "file_shield", status: "partial", status_tr: "Kısmi", headline: "—", subtitle: "Başlangıç öğeleri izleniyor", summary_tr: "Autostart, systemd ve sistem dosyası bütünlüğü.", details: [] },
            { id: "vulnerabilities", title: "Güvenlik Açıkları", icon: "bug_shield", status: "inactive", status_tr: "Bekliyor", headline: "—", subtitle: "Paket güvenlik kayıtları", summary_tr: "Kurulu paketler için resmî güvenlik duyuruları.", details: [] }
        ]
    }
    function runCardAction(key) {
        if (key === "smart_polkit") backend.automation.runAuthorizedSmartScan()
        else if (key === "toggle_realtime") backend.automation.setGuardianRealtimeEnabled(!backend.automation.guardianRealtimeEnabled)
        else if (key === "investigate_security") backend.automation.runSecurityInvestigation()
    }
    function remediationRelevant() {
        var r = root.lastRemediation
        if (!r || !r.id) return false
        var rid = String(r.rule_id || "")
        if (!rid) return true
        var isSec = rid.indexOf("realtime_") === 0 || rid === "auth_failure_burst" || rid === "new_listening_port"
            || rid === "persistence_changed" || rid === "sensitive_file_changed"
            || rid === "yaver_managed_file_modified" || rid === "arch_pkg_vulnerabilities"
        return (root.scope === "security" && isSec) || (root.scope === "health" && !isSec)
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 12

        // ---- CLEAN TAB NAVIGATION (Both Health & Security use dedicated Overview Hero Card inside Tab 0) ----
        Flow {
            Layout.fillWidth: true
            spacing: 8
            TabAction { objectName: "hsTabOverview"; text: "Genel Bakış"; selected: root.tab === 0; onClicked: root.tab = 0 }
            TabAction {
                objectName: "hsTabScan"
                visible: root.scope === "security"
                text: "Tarama"
                selected: root.tab === 7; onClicked: root.tab = 7
            }
            TabAction {
                objectName: "hsTabHealth"
                visible: root.scope === "health"
                text: root.countLabel("Aktif Sorunlar", root.byDomain(root.activeIssues, "health").length)
                selected: root.tab === 1; onClicked: root.tab = 1
            }
            TabAction {
                objectName: "hsTabSecurity"
                visible: root.scope === "security"
                text: root.countLabel("Aktif Uyarılar", root.byDomain(root.activeIssues, "security").length)
                selected: root.tab === 2; onClicked: root.tab = 2
            }
            TabAction {
                objectName: "hsTabPermissions"
                visible: root.scope === "security"
                text: root.countLabel("İzin Verilenler", root.permissionsList.length)
                selected: root.tab === 6; onClicked: root.tab = 6
            }
            TabAction {
                objectName: "hsTabQuarantine"
                visible: root.scope === "security"
                text: root.countLabel("Karantina", root.quarantineActiveCount)
                selected: root.tab === 5; onClicked: root.tab = 5
            }
            TabAction {
                objectName: "hsTabRules"
                text: root.scope === "security" ? "Koruma Ayarları" : "İzleme Ayarları"
                selected: root.tab === 3; onClicked: root.tab = 3
            }
            TabAction {
                objectName: "hsTabHistory"
                text: root.scope === "security" ? "Olay Geçmişi" : "Sağlık Geçmişi"
                selected: root.tab === 4; onClicked: root.tab = 4
            }
        }

        // ---- REMEDIATION RESULT / APPROVAL / ROLLBACK CARD ----
        SurfaceCard {
            id: remediationCard
            objectName: "guardianRemediationCard"
            Layout.fillWidth: true
            visible: root.remediationRelevant()
            implicitHeight: remCol.implicitHeight + 24
            border.color: root.lastRemediation.status === "needs_approval" ? theme.warning
                : (root.lastRemediation.status === "resolved" ? theme.success : theme.accentBorder)
            ColumnLayout {
                id: remCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    LineIcon {
                        width: 18; height: 18
                        kind: root.lastRemediation.status === "resolved" ? "check" : "wrench"
                        ink: root.lastRemediation.status === "needs_approval" ? theme.warning
                            : (root.lastRemediation.status === "resolved" ? theme.success : theme.info)
                    }
                    Text {
                        Layout.fillWidth: true
                        text: String(root.lastRemediation.title_tr || "Çözüm özeti")
                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap
                    }
                    ActionButton {
                        compact: true; quiet: true
                        text: "Kapat"
                        onClicked: backend.automation.clearGuardianRemediation()
                    }
                }
                Text {
                    Layout.fillWidth: true
                    visible: Boolean(root.lastRemediation.root_cause_tr)
                    text: "Kök neden: " + String(root.lastRemediation.root_cause_tr || "")
                    color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                Text {
                    Layout.fillWidth: true
                    visible: Boolean(root.lastRemediation.proposed_action_tr || root.lastRemediation.action_taken_tr)
                    text: (root.lastRemediation.status === "needs_approval" ? "Önerilen işlem: " : "Sonuç: ")
                        + String(root.lastRemediation.proposed_action_tr || root.lastRemediation.action_taken_tr || "")
                    color: theme.text; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                Text {
                    Layout.fillWidth: true
                    visible: Boolean(root.lastRemediation.risk_tr)
                    text: "Etki: " + String(root.lastRemediation.risk_tr || "")
                    color: theme.warning; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 8
                    visible: root.lastRemediation.status === "needs_approval" || Boolean(root.lastRemediation.can_rollback)
                    ActionButton {
                        objectName: "approveRemediationButton"
                        compact: true; primary: true
                        visible: root.lastRemediation.status === "needs_approval"
                        enabled: !backend.automation.busy
                        text: "Onayla ve uygula"
                        onClicked: backend.automation.remediateGuardianIssue(root.lastRemediation.key, true)
                    }
                    ActionButton {
                        objectName: "rollbackRemediationButton"
                        compact: true; quiet: true
                        visible: Boolean(root.lastRemediation.can_rollback) && root.lastRemediation.status === "resolved"
                        enabled: !backend.automation.busy
                        text: "Geri al"
                        onClicked: backend.automation.rollbackGuardianRemediation(root.lastRemediation.id)
                    }
                }
            }
        }

        Text {
            Layout.fillWidth: true
            visible: backend.automation.statusMessage !== "" && !remediationCard.visible && root.tab !== 7 && !(root.scope === "security" && root.tab === 0)
            text: backend.automation.statusMessage
            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: root.tab

            // Each section is its own file and is built when it is first opened. Qt's compile time grows with the square of a
            // file's size: in one file this page took 3.2 s after every update (Celeron N3350).
            HsTab { source: "HsOverviewTab.qml" }
            HsTab { source: "HsHealthIssuesTab.qml" }
            HsTab { source: "HsAlertsTab.qml" }
            HsTab { source: "HsSettingsTab.qml" }
            HsTab { source: "HsHistoryTab.qml" }
            HsTab { source: "HsQuarantineTab.qml" }
            HsTab { source: "HsAllowedTab.qml" }
            HsTab { source: "HsScanTab.qml" }
        }
    }

    // ---- DEDICATED CARD DETAIL MODAL DIALOG (Minimalist, compact, component-specific layout) ----
    UiDialog {
        id: cardDetailDialog
        objectName: "guardianCardDetailPanel"
        anchors.centerIn: Overlay.overlay
        preferredWidth: Math.min(740, Math.max(320, (Overlay.overlay ? Overlay.overlay.width : root.width) - 28))
        property bool expanded: false
        readonly property var dataCard: root.selectedCard || ({})
        readonly property var viewData: dataCard.view || ({})
        readonly property string viewKind: String(viewData.kind || "rows")
        readonly property color ink: root.statusColor(dataCard.status)
        onAboutToShow: { detailLoader.active = true; detailLoader.item.toTop() }
        onOpened: expanded = false
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        glyph: root.selectedCard ? String(root.selectedCard.icon || "shield") : "shield"
        tone: root.selectedCard && root.selectedCard.status === "critical" ? "error"
            : (root.selectedCard && (root.selectedCard.status === "attention" || root.selectedCard.status === "partial") ? "warning" : "")
        title: root.selectedCard ? String(root.selectedCard.title || "Ayrıntılar") : "Ayrıntılar"
        onClosed: root.selectedCardId = ""

        Loader {
            id: detailLoader
            width: parent.width
            active: false
            source: "HsCardDetail.qml"
        }
    }

    // ---- EXPLICIT CONFIRMATION BEFORE CRITICAL ALERTS ARE CLOSED IN BULK ----
    UiDialog {
        id: dismissCriticalDialog
        objectName: "dismissCriticalDialog"
        anchors.centerIn: Overlay.overlay
        preferredWidth: 500
        glyph: "alert"
        tone: "error"
        destructive: true
        hasActions: true
        confirmText: "Kritikler dahil kaldır"
        title: root.pendingDismissAll.critical.length + " kritik uyarı da kapatılacak"
        onAccepted: backend.automation.dismissAllGuardianIssues(
            root.pendingDismissAll.domain, root.pendingDismissAll.critical.map(function(i) { return String(i.key) }))
        contentItem: Text {
            objectName: "dismissCriticalText"
            wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: theme.textSecondary; font.pixelSize: 13
            text: {
                var critical = root.pendingDismissAll.critical
                var names = critical.slice(0, 5).map(function(i) { return "• " + String(i.short_title || i.title_tr || "Kritik uyarı") })
                if (critical.length > 5) names.push("• ve " + (critical.length - 5) + " kritik uyarı daha")
                return "Bu sekmedeki " + root.pendingDismissAll.total + " uyarının tümü kapatılacak. Kritik olanlar:\n\n" + names.join("\n")
                    + "\n\nKapatmak sorunu gidermez: dosya silinmez, karantinaya alınmaz ve izin verilmez."
            }
        }
    }

    // ---- CONFIRMATION DIALOGS FOR GUARDIAN HISTORY DELETION (NEVER AFFECTS ACTIVE THREATS/QUARANTINE/PERMISSIONS) ----
    UiDialog {
        id: deleteHistoryIssueDialog
        objectName: "deleteHistoryIssueDialog"
        anchors.centerIn: Overlay.overlay
        preferredWidth: 460
        glyph: "alert"
        tone: "warning"
        destructive: true
        hasActions: true
        confirmText: "Kaydı sil"
        title: "Olay geçmişi kaydını sil"
        onAccepted: {
            if (root.pendingDeleteHistoryKey) {
                backend.automation.deleteGuardianHistoryIssue(root.pendingDeleteHistoryKey)
            }
            root.pendingDeleteHistoryKey = ""
        }
        onRejected: root.pendingDeleteHistoryKey = ""
        contentItem: Text {
            wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: theme.textSecondary; font.pixelSize: 13
            text: "Bu geçmiş kaydı kalıcı olarak silinecek ve yeniden oluşmayacak. Aktif tehditler, karantina ve izinler etkilenmez."
        }
    }

    UiDialog {
        id: clearGuardianHistoryDialog
        objectName: "clearMuhafızHistoryDialog"
        anchors.centerIn: Overlay.overlay
        preferredWidth: 480
        glyph: "alert"
        tone: "warning"
        destructive: true
        hasActions: true
        confirmText: "Geçmişi temizle"
        title: root.scope === "security" ? "Güvenlik olay geçmişini temizle" : "Sağlık geçmişini temizle"
        onAccepted: backend.automation.clearGuardianHistory(root.scope)
        contentItem: Text {
            wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: theme.textSecondary; font.pixelSize: 13
            text: "Çözülen, doğrulanan kayıtlar ve olay günlükleri kalıcı olarak silinecek. Aktif tehditler, karantina kasası ve kayıtlı uygulama izinleri kesinlikle etkilenmez."
        }
    }

    // ---- EXPLICIT CONFIRMATION DIALOG FOR PERMANENT QUARANTINE DELETION ----
    UiDialog {
        id: quarantineDeleteDialog
        objectName: "quarantineDeleteConfirmDialog"
        anchors.centerIn: Overlay.overlay
        preferredWidth: 500
        glyph: "alert"
        tone: "error"
        destructive: true
        hasActions: true
        confirmText: "Kalıcı olarak sil"
        title: "Karantinadaki dosyayı kalıcı olarak sil"
        onAccepted: {
            if (root.pendingDeleteQuarantine && root.pendingDeleteQuarantine.id) {
                backend.automation.deleteQuarantineItem(root.pendingDeleteQuarantine.id, true)
            }
            root.pendingDeleteQuarantine = null
        }
        onRejected: root.pendingDeleteQuarantine = null

        ColumnLayout {
            width: parent.width
            spacing: 8
            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                color: theme.text; font.pixelSize: 13
                text: root.pendingDeleteQuarantine
                    ? ("'" + (root.pendingDeleteQuarantine.name || "") + "' dosyası karantinadan kalıcı olarak silinecek.")
                    : ""
            }
            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                color: theme.muted; font.pixelSize: 11
                text: root.pendingDeleteQuarantine
                    ? ("Özgün konum: " + (root.pendingDeleteQuarantine.original_path || "—"))
                    : ""
            }
            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                color: theme.warning; font.pixelSize: 12
                text: "Bu işlem geri alınamaz. Dosyaya ihtiyacınız olabileceğini düşünüyorsanız önce 'Geri yükle' seçeneğini kullanın."
            }
        }
    }
}
