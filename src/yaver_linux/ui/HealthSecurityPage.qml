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
            { id: "malware_status", title_tr: "Zararlı Yazılım Durumu", tier: "clean", count: 0, headline_tr: "Tarama sonucu hazırlanıyor", detail_tr: "Gerçek zamanlı koruma ve dosya taraması sonuçları burada özetlenir.", items_preview: [] },
            { id: "verified_vulnerabilities", title_tr: "Doğrulanmış Açıklar", tier: "clean", count: 0, headline_tr: "Tarama sonucu hazırlanıyor", detail_tr: "Yalnız aktif sistemi etkileyen doğrulanmış paket ve Python açıkları gösterilir.", items_preview: [] },
            { id: "needs_review", title_tr: "İncelenmesi Gereken Kayıtlar", tier: "clean", count: 0, headline_tr: "Bekleyen kayıt yok", detail_tr: "Çalışmayan yedek çekirdek kayıtları ve belirsiz uyarılar burada ayrılır.", items_preview: [] },
            { id: "unverified_packages", title_tr: "Doğrulanamayan Paketler", tier: "unverified", count: 0, headline_tr: "Kapsam bilgisi hazırlanıyor", detail_tr: "CachyOS'a özel, AUR veya yerel paketler güvenli ilan edilmeden ayrıca listelenir.", items_preview: [] },
            { id: "pending_security_updates", title_tr: "Bekleyen Güvenlik Güncellemeleri", tier: "clean", count: 0, headline_tr: "Güncelleme durumu kontrol ediliyor", detail_tr: "Doğrulanmış güvenlik düzeltmesi içeren bekleyen paketler burada özetlenir.", items_preview: [] },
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

    // ---- Clean, box-free plain-Turkish finding body (1-2 impact sentences + "Ne yapmalısın?" + 1 actionable sentence) ----
    component SimpleFindingBody: ColumnLayout {
        id: sfBody
        property string affectsSummary: ""
        property string whatToDo: ""
        Layout.fillWidth: true
        spacing: 8

        Text {
            objectName: "findingAffectsText"
            visible: sfBody.affectsSummary.length > 0
            Layout.fillWidth: true
            text: sfBody.affectsSummary
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: theme.textSecondary
            font.pixelSize: 13
            lineHeight: 1.32
        }

        ColumnLayout {
            visible: sfBody.whatToDo.length > 0
            Layout.fillWidth: true
            spacing: 2
            Text {
                objectName: "findingWhatToDoHeading"
                Layout.fillWidth: true
                text: "Ne yapmalısın?"
                textFormat: Text.PlainText
                color: theme.text
                font.pixelSize: 12
                font.weight: Font.DemiBold
            }
            Text {
                objectName: "findingWhatToDoText"
                Layout.fillWidth: true
                text: sfBody.whatToDo
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                color: theme.textSecondary
                font.pixelSize: 12
                lineHeight: 1.3
            }
        }
    }

    // ---- Clean Single-Glance Vulnerability / Kernel / Python Record Card with Collapsible Technical Drawer ----
    component VulnerabilityPlainCard: Rectangle {
        id: vCard
        required property var itemData
        property string forcedTier: ""
        property string subtitleTag: ""
        property bool techOpen: false
        readonly property var scObj: (vCard.itemData && vCard.itemData.simple_card && typeof vCard.itemData.simple_card === "object")
            ? vCard.itemData.simple_card
            : null
        readonly property string resolvedTier: vCard.forcedTier !== ""
            ? vCard.forcedTier
            : (String(vCard.itemData.impact_scope || "") === "standby_kernel"
                ? "attention"
                : String(vCard.itemData.severity_tier || (vCard.scObj && vCard.scObj.severity_tier) || "attention"))
        readonly property color toneInk: root.tierColor(vCard.resolvedTier)
        readonly property string resolvedSeverityLabel: {
            var explicit = String(vCard.itemData.severity_label || (vCard.scObj && vCard.scObj.severity_label) || "").trim()
            if (explicit.length > 0) return explicit
            return root.tierLabel(vCard.resolvedTier)
        }
        readonly property string resolvedVerificationStatus: String(
            vCard.itemData.verification_status || (vCard.scObj && vCard.scObj.verification_status) || ""
        ).trim()
        readonly property string resolvedVerificationLabel: {
            var explicit = String(
                vCard.itemData.verification_label_tr || (vCard.scObj && vCard.scObj.verification_label_tr) || ""
            ).trim()
            if (explicit.length > 0) return explicit
            return root.verificationLabel(vCard.resolvedVerificationStatus)
        }
        readonly property color verificationInk: root.verificationColor(vCard.resolvedVerificationStatus)
        readonly property string rawPkgName: String(vCard.itemData.package || vCard.itemData.name || vCard.itemData.pacman_package || "").trim()
        readonly property string pkgLabel: String(vCard.itemData.pacman_package || vCard.itemData.package || vCard.itemData.name || "Paket")
        readonly property string cardKey: {
            if (vCard.itemData && vCard.itemData.card_key) return String(vCard.itemData.card_key)
            if (vCard.scObj && vCard.scObj.card_key) return String(vCard.scObj.card_key)
            var isPy = (String(vCard.itemData.source || "") === "OSV PyPI" || vCard.subtitleTag === "Python paketi")
            return vCard.rawPkgName ? ((isPy ? "python:" : "vuln:") + vCard.rawPkgName) : ""
        }
        readonly property bool focused: {
            var fk = String(root.focusIssueKey || "").trim().toLowerCase()
            if (!fk) return false
            var ck = vCard.cardKey.toLowerCase()
            var p1 = vCard.rawPkgName.toLowerCase()
            var p2 = String(vCard.itemData.pacman_package || "").trim().toLowerCase()
            if (ck && fk === ck) return true
            if (p1 && (fk === "vuln:" + p1 || fk === "python:" + p1)) return true
            if (p2 && (fk === "vuln:" + p2 || fk === "python:" + p2)) return true
            return false
        }
        readonly property string recommendedAction: String(
            vCard.itemData.recommended_action || (vCard.scObj && vCard.scObj.recommended_action) || ""
        ).trim()
        readonly property string primaryActionKey: String(
            vCard.itemData.primary_action || (vCard.scObj && vCard.scObj.primary_action) || vCard.recommendedAction || ""
        ).trim()
        readonly property bool isUpdateAction: vCard.primaryActionKey === "update"
            || vCard.primaryActionKey === "update_system"
            || vCard.recommendedAction === "update_system"
        readonly property bool isWaitFollowAction: vCard.primaryActionKey === "follow_fix"
            || vCard.primaryActionKey === "wait_security_update"
            || vCard.recommendedAction === "wait_security_update"
            || (vCard.itemData.fix_available === false && vCard.primaryActionLabel === "Güncellemeyi takip et")
        readonly property bool isRemoveAction: vCard.primaryActionKey === "consider_remove_package"
            || vCard.recommendedAction === "consider_remove_package"
        readonly property bool isRestartAppAction: vCard.primaryActionKey === "restart_app"
            || vCard.recommendedAction === "restart_app"
        readonly property bool isRebootAction: vCard.primaryActionKey === "reboot_system"
            || vCard.recommendedAction === "reboot_system"
        readonly property bool isQuarantineAction: (
            vCard.primaryActionKey === "quarantine"
            || vCard.primaryActionKey === "quarantine_malware"
            || vCard.recommendedAction === "quarantine_malware"
        ) && Boolean(vCard.itemData.can_quarantine) && Boolean(vCard.itemData.issue_key || vCard.itemData.key)
        readonly property bool isNoAction: vCard.primaryActionKey === "no_action"
            || vCard.primaryActionKey === "no_action_needed"
            || vCard.recommendedAction === "no_action_needed"
        readonly property bool isExtraInvestigationOnly: !vCard.isUpdateAction
            && !vCard.isWaitFollowAction
            && !vCard.isRemoveAction
            && !vCard.isRestartAppAction
            && !vCard.isRebootAction
            && !vCard.isQuarantineAction
            && !vCard.isNoAction
        readonly property bool isFollowed: root.isSecurityPackageFollowed(vCard.rawPkgName, vCard.itemData.pacman_package, vCard.cardKey)
        property string followFeedback: ""
        readonly property string shortTitle: {
            if (vCard.itemData.short_title && String(vCard.itemData.short_title).trim().length > 0)
                return String(vCard.itemData.short_title).trim()
            if (vCard.scObj && vCard.scObj.short_title && String(vCard.scObj.short_title).trim().length > 0)
                return String(vCard.scObj.short_title).trim()
            if (vCard.itemData.title_tr && String(vCard.itemData.title_tr).trim().length > 0)
                return String(vCard.itemData.title_tr).trim()
            return vCard.subtitleTag ? (vCard.pkgLabel + " — " + vCard.subtitleTag) : (vCard.pkgLabel + " — güvenlik kaydı")
        }
        readonly property string whatFoundText: String(
            vCard.itemData.plain_what || vCard.itemData.detail_tr || vCard.shortTitle
        ).trim()
        readonly property string affectsText: root.composeAffectsSummary(
            vCard.itemData.plain_affects_me,
            vCard.itemData.affects_summary_tr || (vCard.scObj && vCard.scObj.affects_summary_tr),
            vCard.itemData.plain_what || vCard.itemData.detail_tr
        )
        readonly property string riskText: String(
            vCard.itemData.plain_risk || vCard.itemData.plain_severity || vCard.resolvedSeverityLabel
        ).trim()
        readonly property string urgencyReasonText: String(
            vCard.itemData.urgency_reason_tr || (vCard.scObj && vCard.scObj.urgency_reason_tr) || ""
        ).trim()
        readonly property string whatToDoText: String(
            vCard.itemData.what_to_do_tr
            || (vCard.scObj && vCard.scObj.what_to_do_tr)
            || vCard.itemData.plain_how_to_fix
            || vCard.itemData.remediation_tr
            || vCard.itemData.fix
            || "Onaylı sistem güncellemesiyle güncelleyin."
        ).trim()
        readonly property string primaryActionLabel: {
            if (vCard.itemData.primary_action_label_tr && String(vCard.itemData.primary_action_label_tr).trim().length > 0)
                return String(vCard.itemData.primary_action_label_tr).trim()
            if (vCard.scObj && vCard.scObj.primary_action_label_tr && String(vCard.scObj.primary_action_label_tr).trim().length > 0)
                return String(vCard.scObj.primary_action_label_tr).trim()
            if (vCard.itemData.primary_action_short_tr && String(vCard.itemData.primary_action_short_tr).trim().length > 0)
                return String(vCard.itemData.primary_action_short_tr).trim()
            if (vCard.isUpdateAction || vCard.itemData.fix_available === true) return "Güncelle"
            if (vCard.isWaitFollowAction) return vCard.primaryActionKey === "follow_fix" ? "Düzeltmeyi takip et" : "Güncelleme bekle"
            if (vCard.isRemoveAction) return "Paketi kaldırmayı değerlendir"
            if (vCard.isRestartAppAction || vCard.isRebootAction) return "Yeniden başlat"
            if (vCard.isQuarantineAction) return "Karantinaya al"
            if (vCard.isNoAction) return "İşlem gerekmiyor"
            return "Yaver ile incele"
        }
        readonly property var techObj: (vCard.itemData.technical_details && typeof vCard.itemData.technical_details === "object")
            ? vCard.itemData.technical_details
            : ({
                package: String(vCard.itemData.package || vCard.itemData.name || ""),
                pacman_package: String(vCard.itemData.pacman_package || ""),
                managed_by: String(vCard.itemData.managed_by || ""),
                impact_scope: String(vCard.itemData.impact_scope || ""),
                installed_version: String(vCard.itemData.installed || vCard.itemData.version || ""),
                fixed_version: String(vCard.itemData.fixed || vCard.itemData.fixed_version || ""),
                upstream_fix_commit: String(vCard.itemData.upstream_fix_commit || ""),
                identifiers: (vCard.itemData.cve_aliases && vCard.itemData.cve_aliases.length)
                    ? vCard.itemData.cve_aliases
                    : (vCard.itemData.issues || []),
                source_db: String(vCard.itemData.source || ""),
                verification_label_tr: vCard.resolvedVerificationLabel
            })

        Layout.fillWidth: true
        implicitHeight: vCardCol.implicitHeight + 28
        radius: 12
        color: vCard.focused ? Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.08) : theme.surface
        border.width: vCard.focused ? 2 : 1
        border.color: vCard.focused
            ? theme.accent
            : (vCard.resolvedTier === "critical" ? theme.dangerBorder : theme.border)

        ColumnLayout {
            id: vCardCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
            spacing: 10

            // 1. Short title + 2. Exact severity_label + 5-state verification_label_tr badges
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text {
                    objectName: "vulnShortTitle"
                    Layout.fillWidth: true
                    text: vCard.shortTitle
                    color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                Rectangle {
                    objectName: "vulnVerificationBadge"
                    visible: vCard.resolvedVerificationLabel.length > 0 && vCard.resolvedVerificationLabel !== vCard.resolvedSeverityLabel
                    radius: 8; implicitHeight: 22; implicitWidth: vVerLbl.implicitWidth + 14
                    color: vCard.resolvedVerificationStatus === "unverified"
                        ? theme.surfaceAlt
                        : Qt.rgba(vCard.verificationInk.r, vCard.verificationInk.g, vCard.verificationInk.b, 0.11)
                    border.width: 1
                    border.color: vCard.resolvedVerificationStatus === "unverified"
                        ? theme.border
                        : Qt.rgba(vCard.verificationInk.r, vCard.verificationInk.g, vCard.verificationInk.b, 0.34)
                    Text {
                        id: vVerLbl
                        anchors.centerIn: parent
                        text: vCard.resolvedVerificationLabel
                        color: vCard.verificationInk; font.pixelSize: 11; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                }
                Rectangle {
                    objectName: "vulnSeverityBadge"
                    radius: 8; implicitHeight: 22; implicitWidth: vTierLbl.implicitWidth + 14
                    color: vCard.resolvedTier === "unverified"
                        ? theme.surfaceAlt
                        : Qt.rgba(vCard.toneInk.r, vCard.toneInk.g, vCard.toneInk.b, 0.13)
                    border.width: 1
                    border.color: vCard.resolvedTier === "unverified"
                        ? theme.border
                        : Qt.rgba(vCard.toneInk.r, vCard.toneInk.g, vCard.toneInk.b, 0.36)
                    Text {
                        id: vTierLbl
                        anchors.centerIn: parent
                        text: vCard.resolvedSeverityLabel
                        color: vCard.toneInk; font.pixelSize: 11; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                }
            }

            // 3. Plain-Turkish 4-part summary: Ne bulundu? / Bilgisayarım gerçekten etkileniyor mu? / Risk nedir? / Ne yapmalıyım?
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 6

                ColumnLayout {
                    visible: vCard.whatFoundText.length > 0
                    Layout.fillWidth: true; spacing: 1
                    Text {
                        text: "Ne bulundu?"
                        color: theme.text; font.pixelSize: 11; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                    Text {
                        objectName: "vulnWhatFoundText"
                        Layout.fillWidth: true
                        text: vCard.whatFoundText
                        color: theme.textSecondary; font.pixelSize: 12; lineHeight: 1.28
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }

                ColumnLayout {
                    visible: vCard.affectsText.length > 0
                    Layout.fillWidth: true; spacing: 1
                    Text {
                        text: "Bilgisayarım gerçekten etkileniyor mu?"
                        color: theme.text; font.pixelSize: 11; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                    Text {
                        objectName: "vulnAffectsMeText"
                        Layout.fillWidth: true
                        text: vCard.affectsText
                        color: theme.textSecondary; font.pixelSize: 12; lineHeight: 1.28
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }

                ColumnLayout {
                    visible: vCard.riskText.length > 0
                    Layout.fillWidth: true; spacing: 1
                    Text {
                        text: "Risk nedir?"
                        color: theme.text; font.pixelSize: 11; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                    Text {
                        objectName: "vulnRiskText"
                        Layout.fillWidth: true
                        text: vCard.riskText
                        color: theme.textSecondary; font.pixelSize: 12; lineHeight: 1.28
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Text {
                        objectName: "vulnUrgencyReasonText"
                        visible: vCard.urgencyReasonText.length > 0
                        Layout.fillWidth: true
                        text: vCard.urgencyReasonText
                        color: theme.warning; font.pixelSize: 11; lineHeight: 1.25
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }

                ColumnLayout {
                    visible: vCard.whatToDoText.length > 0
                    Layout.fillWidth: true; spacing: 1
                    Text {
                        text: "Ne yapmalıyım?"
                        color: theme.text; font.pixelSize: 11; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                    Text {
                        objectName: "vulnWhatToDoText"
                        Layout.fillWidth: true
                        text: vCard.whatToDoText
                        color: theme.textSecondary; font.pixelSize: 12; lineHeight: 1.28
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }
            }

            // 5. Single primary action button (all 7 states wired cleanly; no duplicate Yaver button when extra_investigation)
            Flow {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "vulnPrimaryActionBtn"
                    visible: !vCard.isExtraInvestigationOnly
                    compact: true
                    primary: !vCard.isNoAction && !(vCard.isWaitFollowAction && vCard.isFollowed)
                    quiet: vCard.isNoAction
                    enabled: !vCard.isNoAction && !backend.automation.busy
                    text: (vCard.isWaitFollowAction && vCard.isFollowed) ? "Güncelleme takipte ✓" : vCard.primaryActionLabel
                    onClicked: {
                        if (vCard.isWaitFollowAction) {
                            if (vCard.rawPkgName) {
                                if (!vCard.isFollowed) {
                                    backend.automation.followSecurityUpdate(vCard.rawPkgName, vCard.cardKey)
                                    vCard.followFeedback = "«" + vCard.rawPkgName + "» güncellemesi takibe alındı. Düzeltme yayımlandığında bildirim alacaksınız."
                                } else {
                                    vCard.followFeedback = "«" + vCard.rawPkgName + "» zaten güvenlik güncellemesi takibinde."
                                }
                            }
                        } else if (vCard.isUpdateAction) {
                            backend.automation.investigateGuardianBlockWithYaver("pending_security_updates")
                        } else if (vCard.isRemoveAction) {
                            vCard.followFeedback = "«" + vCard.pkgLabel + "» için salt-okunur kaldırma değerlendirmesi Yaver ile açılıyor."
                            backend.automation.investigateGuardianCardWithYaver("vulnerabilities")
                        } else if (vCard.isRestartAppAction) {
                            vCard.followFeedback = "Açık pencerelerinizi kaydedip «" + vCard.pkgLabel + "» uygulamasını kapatıp yeniden açın."
                        } else if (vCard.isRebootAction) {
                            vCard.followFeedback = "Güncel çekirdeğin etkinleşmesi için çalışmalarınızı kaydedip bilgisayarınızı uygun zamanda yeniden başlatın."
                        } else if (vCard.isQuarantineAction) {
                            backend.automation.quarantineGuardianIssue(String(vCard.itemData.issue_key || vCard.itemData.key))
                        }
                    }
                }
                ActionButton {
                    objectName: "vulnInvestigateBtn"
                    compact: true
                    primary: vCard.isExtraInvestigationOnly
                    quiet: !vCard.isExtraInvestigationOnly
                    enabled: !backend.automation.busy
                    text: "Yaver ile incele"
                    onClicked: backend.automation.investigateGuardianCardWithYaver("vulnerabilities")
                }
            }

            Text {
                objectName: "vulnFollowFeedback"
                visible: vCard.followFeedback.length > 0 || (vCard.isWaitFollowAction && vCard.isFollowed)
                Layout.fillWidth: true
                text: vCard.followFeedback.length > 0
                    ? vCard.followFeedback
                    : ("«" + vCard.rawPkgName + "» takibe alındı — düzeltme yayımlandığında Muhafız bildirim gönderecek.")
                color: theme.success
                font.pixelSize: 11
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }

            // 6. Default-collapsed Technical details drawer
            ActionButton {
                objectName: "vulnTechDetailsToggle"
                compact: true; quiet: true
                text: vCard.techOpen ? "Teknik ayrıntılar ▴" : "Teknik ayrıntılar ▾"
                onClicked: vCard.techOpen = !vCard.techOpen
            }

            Rectangle {
                Layout.fillWidth: true
                visible: vCard.techOpen
                radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
                implicitHeight: vTechTxt.implicitHeight + 16
                TextEdit {
                    id: vTechTxt
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                    readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                    color: theme.textSecondary; font.pixelSize: 11; font.family: "monospace"
                    text: root.formatTechLines(vCard.techObj, "")
                }
            }
        }
    }

    // ---- 6-Block Plain-Turkish Guardian Overview Card (calm borders, minimal visual clutter) ----
    component GuardianBlockCard: SurfaceCard {
        id: blk
        required property var blockData
        readonly property string bid: String(blockData.id || "")
        readonly property string tier: String(blockData.tier || "clean")
        readonly property color toneInk: root.tierColor(blk.tier)
        readonly property int itemCount: Number(blockData.count || 0)
        objectName: "guardianBlock_" + blk.bid
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.preferredWidth: 1
        implicitHeight: blkCol.implicitHeight + 28
        radius: 14
        border.width: 1
        border.color: blk.tier === "critical" ? theme.dangerBorder : theme.border

        ColumnLayout {
            id: blkCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
            spacing: 9

            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                Rectangle {
                    width: 34; height: 34; radius: 9
                    color: blk.tier === "unverified"
                        ? theme.surfaceAlt
                        : Qt.rgba(blk.toneInk.r, blk.toneInk.g, blk.toneInk.b, 0.11)
                    LineIcon {
                        anchors.centerIn: parent
                        width: 17; height: 17
                        kind: root.blockIconKind(blk.bid)
                        ink: blk.toneInk
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: String(blk.blockData.title_tr || "")
                    color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                Rectangle {
                    objectName: "guardianBlockCount_" + blk.bid
                    radius: 8; implicitHeight: 22; implicitWidth: blkCntTxt.implicitWidth + 14
                    color: blk.tier === "unverified"
                        ? theme.surfaceAlt
                        : Qt.rgba(blk.toneInk.r, blk.toneInk.g, blk.toneInk.b, 0.12)
                    border.width: 1
                    border.color: blk.tier === "unverified"
                        ? theme.border
                        : Qt.rgba(blk.toneInk.r, blk.toneInk.g, blk.toneInk.b, 0.34)
                    Text {
                        id: blkCntTxt
                        anchors.centerIn: parent
                        text: blk.blockData.badge_tr ? String(blk.blockData.badge_tr)
                            : (blk.itemCount > 0 ? (String(blk.itemCount) + " · " + root.tierLabel(blk.tier)) : root.tierLabel(blk.tier))
                        color: blk.toneInk; font.pixelSize: 10; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                }
            }

            Text {
                objectName: "guardianBlockHeadline_" + blk.bid
                Layout.fillWidth: true
                text: String(blk.blockData.headline_tr || "")
                color: theme.text; font.pixelSize: 13; font.weight: Font.Medium
                wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
            Text {
                objectName: "guardianBlockDetail_" + blk.bid
                Layout.fillWidth: true
                visible: Boolean(blk.blockData.detail_tr) && String(blk.blockData.detail_tr) !== String(blk.blockData.headline_tr || "")
                text: String(blk.blockData.detail_tr || "")
                color: theme.textSecondary; font.pixelSize: 12
                wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
            // Önem derecesi, mevcut sistem riski ve güncelleme durumu ayrı satırlar
            Repeater {
                model: blk.blockData.facts_tr || []
                delegate: Text {
                    required property var modelData
                    Layout.fillWidth: true
                    text: String(modelData)
                    color: theme.text; font.pixelSize: 11
                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
            }

            // Compact plain-Turkish preview items (max 3)
            ColumnLayout {
                Layout.fillWidth: true
                visible: (blk.blockData.items_preview || []).length > 0
                spacing: 4
                Repeater {
                    model: (blk.blockData.items_preview || []).slice(0, 3)
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 6
                        readonly property string previewTier: modelData.kind === "standby_kernel"
                            ? "attention"
                            : String(modelData.severity_tier || blk.tier)
                        Rectangle {
                            width: 6; height: 6; radius: 3
                            color: root.tierColor(previewTier)
                            Layout.alignment: Qt.AlignTop; Layout.topMargin: 5
                        }
                        Text {
                            Layout.fillWidth: true
                            text: {
                                if (modelData.label_tr) return String(modelData.label_tr)
                                if (modelData.short_title) return String(modelData.short_title)
                                if (modelData.title_tr) return String(modelData.title_tr)
                                if (modelData.plain_what) return String(modelData.plain_what)
                                if (modelData.name && modelData.new_version) return String(modelData.name) + " (yeni sürüm mevcut)"
                                if (modelData.name) return String(modelData.name)
                                if (modelData.package) return String(modelData.package)
                                return ""
                            }
                            color: theme.muted; font.pixelSize: 11
                            wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                            textFormat: Text.PlainText
                        }
                    }
                }
            }

            Item { Layout.fillHeight: true }

            Flow {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "guardianBlockDetailBtn_" + blk.bid
                    compact: true
                    primary: blk.bid === "recommended_safe_actions"
                    enabled: !backend.automation.busy
                    text: root.blockDetailLabel(blk.bid)
                    onClicked: root.openBlockDetail(blk.bid)
                }
                ActionButton {
                    objectName: "guardianBlockInvestigateBtn_" + blk.bid
                    compact: true; quiet: true
                    enabled: !backend.automation.busy
                    text: "Yaver ile incele"
                    onClicked: backend.automation.investigateGuardianBlockWithYaver(blk.bid)
                }
            }
        }
    }

    // ---- Clean Single-Glance Issue Card (6 essential elements in default view; all technical details & secondary actions inside drawer) ----
    component IssueCard: SurfaceCard {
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
                    color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                Rectangle {
                    objectName: "issueVerificationBadge_" + (card.issue.key || "")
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
                        anchors.centerIn: parent
                        text: card.resolvedIssueVerificationLabel
                        color: root.verificationColor(card.resolvedIssueVerificationStatus)
                        font.pixelSize: 11; font.weight: Font.DemiBold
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
                        font.pixelSize: 11; font.weight: Font.DemiBold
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
                color: theme.success; font.pixelSize: 11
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
                        color: theme.subtle; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: Boolean(card.issue.permission_scope_tr) && card.issue.status === "active"
                        text: "İzin kapsamı: " + String(card.issue.permission_scope_tr || "")
                        color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    TextEdit {
                        id: evTxt
                        Layout.fillWidth: true
                        readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                        color: theme.textSecondary; font.pixelSize: 11; font.family: "monospace"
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

    // ---- Modern Avast-Style Clickable Subsystem Card (Graphical LineIcon, zero abbreviation boxes) ----
    component SubsystemCard: Rectangle {
        id: tile
        required property var cardData
        readonly property bool selected: root.selectedCardId === String(cardData.id || "")
        readonly property color stColor: root.statusColor(cardData.status)
        objectName: "guardianCard_" + (cardData.id || "")
        Layout.fillWidth: true
        implicitHeight: 142
        radius: 16
        color: tile.selected ? theme.selectedBg : (tileHover.containsMouse ? theme.raised : theme.surface)
        border.width: tile.selected ? 1.5 : 1
        border.color: tile.selected ? theme.accent : (cardData.status === "critical" ? theme.dangerBorder : (tileHover.containsMouse ? theme.borderStrong : theme.border))

        Accessible.role: Accessible.Button
        Accessible.name: (cardData.title || "") + " — " + (cardData.status_tr || "") + " — " + (cardData.headline || "")
        Accessible.onPressAction: root.openCardDetail(cardData.id)

        Behavior on color { ColorAnimation { duration: theme.motion } }
        Behavior on border.color { ColorAnimation { duration: theme.motion } }

        RowLayout {
            anchors { fill: parent; margins: 16 }
            spacing: 14
            Rectangle {
                Layout.preferredWidth: 52
                Layout.preferredHeight: 70
                radius: 16
                color: Qt.alpha(tile.stColor, 0.11)
                LineIcon { anchors.centerIn: parent; width: 28; height: 28; kind: cardData.icon || "shield"; ink: tile.stColor }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 6
                Text { Layout.fillWidth: true; text: cardData.title || ""; color: theme.textSecondary; font.pixelSize: 13; elide: Text.ElideRight }
                Text { Layout.fillWidth: true; text: cardData.headline || "—"; color: theme.text; font.pixelSize: 20; font.weight: Font.DemiBold; elide: Text.ElideRight }
                Text { Layout.fillWidth: true; text: cardData.subtitle || ""; color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight }
                RowLayout {
                    Rectangle { implicitWidth: 7; implicitHeight: 7; radius: 4; color: tile.stColor }
                    Text { text: cardData.status_tr || ""; color: tile.stColor; font.pixelSize: 11 }
                    Item { Layout.fillWidth: true }
                    Text { text: "Ayrıntı ›"; color: theme.accent; font.pixelSize: 12 }
                }
            }
        }

        MouseArea {
            id: tileHover
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: root.openCardDetail(cardData.id)
        }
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

            // ---- TAB 0: AVAST-STYLE CLICKABLE 6-CARD DASHBOARD ----
            UiScrollView {
                id: ovScroll
                ColumnLayout {
                    width: ovScroll.availableWidth - 4
                    spacing: 14

                    Notice {
                        Layout.fillWidth: true
                        visible: !backend.automation.guardianEnabled
                        tone: "warning"
                        text: "İzleme kapalı. Durum yalnız elle başlattığınız taramalarda güncellenir; Ayarlar sekmesinden yeniden açabilirsiniz."
                    }

                    // ---- GUARDIAN-STANDARD HEALTH HERO STATUS CARD (Health Overview Tab) ----
                    SurfaceCard {
                        id: healthHeroCard
                        objectName: "healthStatusCard"
                        visible: root.scope !== "security"
                        Layout.fillWidth: true
                        implicitHeight: healthHeroCol.implicitHeight + 40
                        radius: theme.radiusCard
                        color: theme.surface
                        readonly property color statusTone: root.healthHeroColor()
                        border.width: 1
                        border.color: root.domainBlock.state === "critical"
                            ? theme.dangerBorder
                            : (root.domainBlock.state === "attention" ? theme.warning : theme.border)

                        ColumnLayout {
                            id: healthHeroCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
                            spacing: 16

                            // 1. Top-left: status icon, health status title, and truthful coverage description
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 14

                                Rectangle {
                                    width: 52; height: 52; radius: 15
                                    Layout.alignment: Qt.AlignTop
                                    color: Qt.rgba(healthHeroCard.statusTone.r, healthHeroCard.statusTone.g, healthHeroCard.statusTone.b, 0.14)
                                    border.width: 1.5
                                    border.color: Qt.rgba(healthHeroCard.statusTone.r, healthHeroCard.statusTone.g, healthHeroCard.statusTone.b, 0.45)
                                    LineIcon {
                                        anchors.centerIn: parent
                                        width: 26; height: 26
                                        kind: root.heroIconKind()
                                        ink: healthHeroCard.statusTone
                                    }
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 4
                                    Text {
                                        objectName: "healthHeroTitle"
                                        Layout.fillWidth: true
                                        text: root.heroTitle()
                                        color: theme.text; font.pixelSize: 20; font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    Text {
                                        objectName: "healthHeroSubtitle"
                                        Layout.fillWidth: true
                                        text: root.healthHeroDescription()
                                        color: theme.textSecondary; font.pixelSize: 13
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                            }

                            GridLayout {
                                Layout.fillWidth: true
                                columns: width >= 680 ? 5 : 3
                                columnSpacing: 12
                                rowSpacing: 12
                                Repeater {
                                    model: ["İşlemci", "Ekran kartı", "Bellek", "İşlemci sıcaklığı", "Disk doluluğu"]
                                    delegate: ColumnLayout {
                                        required property int index
                                        required property string modelData
                                        readonly property var metrics: backend.metrics || ({})
                                        readonly property var reading: [metrics.cpu, (metrics.gpu || {}).usage,
                                            metrics.ram, metrics.cpuTemp, metrics.disk][index]
                                        id: healthReading
                                        Layout.fillWidth: true
                                        Layout.preferredWidth: 120
                                        spacing: 4
                                        Text {
                                            Layout.fillWidth: true
                                            text: healthReading.modelData
                                            color: theme.textSecondary; font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: typeof healthReading.reading !== "number" || !isFinite(healthReading.reading) || healthReading.reading < 0
                                                ? "—" : healthReading.index === 3 ? Math.round(healthReading.reading) + " °C" : "%" + Math.round(healthReading.reading)
                                            color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold
                                        }
                                    }
                                }
                            }

                            // 2. Thin horizontal divider line
                            Rectangle {
                                Layout.fillWidth: true
                                height: 1
                                color: theme.border
                            }

                            // 3. Automatic monitoring toggle row (synced with İzleme Ayarları)
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 14

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 3
                                    Text {
                                        Layout.fillWidth: true
                                        text: "Otomatik sağlık izleme"
                                        color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                                        textFormat: Text.PlainText
                                    }
                                    Text {
                                        objectName: "healthOverviewMonitorSubtitle"
                                        Layout.fillWidth: true
                                        text: backend.automation.guardianEnabled
                                            ? "Açık · Donanım sıcaklığı, disk sağlığı ve sistem servisleri 5 dakikada bir denetleniyor."
                                            : "Kapalı · Yalnız elle başlattığınız sağlık taramaları çalışır."
                                        color: theme.muted; font.pixelSize: 12
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }

                                PillSwitch {
                                    objectName: "healthOverviewMonitorSwitch"
                                    checked: backend.automation.guardianEnabled
                                    Accessible.name: "Otomatik sağlık izleme"
                                    Accessible.description: checked ? "Açık. Kapatmak için tıklayın." : "Kapalı. Açmak için tıklayın."
                                    onToggled: backend.automation.setGuardianEnabled(checked)
                                }
                            }

                            // 4. Equal-width action row: Sağlık Taraması + Ölçüm Kapsamı
                            GridLayout {
                                Layout.fillWidth: true
                                columns: healthHeroCard.width >= 460 ? 2 : 1
                                columnSpacing: 12
                                rowSpacing: 10

                                ActionButton {
                                    objectName: "guardianHealthScanButton"
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    implicitHeight: 44
                                    accentFill: true
                                    glyph: "pulse"
                                    enabled: !backend.automation.busy
                                    text: backend.automation.busy ? "Taranıyor…" : "Sağlık Taraması"
                                    onClicked: backend.automation.runGuardianScan()
                                }

                                ActionButton {
                                    objectName: "healthCoverageShortcutBtn"
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    implicitHeight: 44
                                    glyph: "layers"
                                    text: root.domainCoverage.length > 0
                                        ? ("Ölçüm Kapsamı (" + root.domainMeasured + "/" + root.domainCoverage.length + ")")
                                        : "Ölçüm Kapsamı"
                                    onClicked: {
                                        root.historyFilter = "coverage"
                                        root.tab = 4
                                    }
                                }
                            }

                            // 5. Bottom timestamp
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 6
                                LineIcon { width: 14; height: 14; kind: "clock"; ink: theme.muted }
                                Text {
                                    objectName: "healthLastScanText"
                                    Layout.fillWidth: true
                                    text: root.scan.live_updated_tr
                                        ? ("Son canlı güncelleme: " + root.scan.live_updated_tr + (root.scan.scanned_at_tr ? " · Son tam tarama: " + root.scan.scanned_at_tr : ""))
                                        : (root.scanned ? ("Son sağlık taraması: " + (root.scan.scanned_at_tr || "—")) : "Son sağlık taraması: Bekleniyor")
                                    color: theme.muted; font.pixelSize: 12
                                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                        }
                    }

                    CollapsibleCard {
                        id: yaverResources
                        objectName: "yaverResourcePanel"
                        toggleObjectName: "toggleYaverResourcePanel"
                        Layout.fillWidth: true
                        visible: root.scope === "health"
                        glyph: "chip"
                        title: "Yaver’in kaynak kullanımı"
                        expanded: false
                        subtitle: snapshot.measured_at ? memoryText(snapshot.total) : ""
                        readonly property var snapshot: backend && typeof backend.yaverResourceUsage !== "undefined"
                            ? (backend.yaverResourceUsage || ({})) : ({})

                        function format(value, digits) {
                            return Number(value).toLocaleString(Qt.locale("tr_TR"), "f", digits)
                        }

                        function memoryText(row) {
                            if (row.status === "inactive") return "Ayrı süreç yok"
                            if (row.status === "in_process") return "Ayrı ölçüm yok"
                            if (row.pss_mib === undefined || row.pss_mib === null) return "Bellek ölçülemedi"
                            return format(row.pss_mib, 1) + " MiB PSS"
                                + (row.status === "partial" ? " · " + row.pss_count + "/" + row.process_count + " süreç" : "")
                        }

                        function cpuText(row) {
                            if (row.cpu_pct === undefined || row.cpu_pct === null) return ""
                            var prefix = row.cpu_count < row.process_count ? "Ölçülen CPU " : "CPU "
                            return prefix + "%" + format(row.cpu_pct, 1)
                        }

                        ActionButton {
                            text: "Yaver ile incele"
                            quiet: true
                            enabled: backend && !backend.busy && Boolean(yaverResources.snapshot.measured_at)
                            onClicked: backend.inspectAppContext("health", "application_resources")
                        }

                        Timer {
                            interval: 15000
                            running: yaverResources.visible && yaverResources.expanded
                                && yaverResources.Window.visibility !== Window.Minimized
                            triggeredOnStart: true
                            repeat: true
                            onTriggered: {
                                if (backend && typeof backend.refreshYaverResourceUsage === "function")
                                    backend.refreshYaverResourceUsage()
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            visible: !yaverResources.snapshot.measured_at
                            text: "Ölçüm bekleniyor…"
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            color: theme.textSecondary
                            font.pixelSize: theme.fontBody
                        }

                        Repeater {
                            model: yaverResources.snapshot.components || []
                            delegate: RowLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                spacing: 12
                                Text {
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    text: modelData.label
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                    color: theme.text
                                    font.pixelSize: theme.fontBody
                                }
                                Text {
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    horizontalAlignment: Text.AlignRight
                                    text: {
                                        var cpu = yaverResources.cpuText(modelData)
                                        return yaverResources.memoryText(modelData) + (cpu ? " · " + cpu : "")
                                    }
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                    color: theme.textSecondary
                                    font.pixelSize: theme.fontBody
                                }
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            visible: Boolean(yaverResources.snapshot.measured_at)
                            text: "PSS, paylaşılan belleğin süreçlere düşen payını gösterir. CPU’da %100 bir çekirdektir. Bileşen başına GPU ölçümü yok."
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            color: theme.textSecondary
                            font.pixelSize: theme.fontSmall
                        }
                    }

                    // ---- CENTRALIZED GUARDIAN SECURITY HERO PROTECTION CARD (Overview Tab) ----
                    SurfaceCard {
                        id: securityHeroCard
                        objectName: "securityStatusCard"
                        visible: root.scope === "security"
                        Layout.fillWidth: true
                        implicitHeight: secHeroCol.implicitHeight + 40
                        radius: 16
                        color: theme.surface
                        readonly property color shieldTone: root.securityHeroColor()
                        readonly property string secHeroTier: (root.dashboardSummary && root.dashboardSummary.overall_tier)
                            ? String(root.dashboardSummary.overall_tier)
                            : String(root.domainBlock.state || "clean")
                        border.width: 1
                        border.color: securityHeroCard.secHeroTier === "critical"
                            ? theme.dangerBorder
                            : theme.border

                        ColumnLayout {
                            id: secHeroCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
                            spacing: 16

                            // 1. Top-left: Shield icon, protection status title, and short plain description
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 14

                                Rectangle {
                                    width: 52; height: 52; radius: 15
                                    Layout.alignment: Qt.AlignTop
                                    color: Qt.rgba(securityHeroCard.shieldTone.r, securityHeroCard.shieldTone.g, securityHeroCard.shieldTone.b, 0.14)
                                    border.width: 1.5
                                    border.color: Qt.rgba(securityHeroCard.shieldTone.r, securityHeroCard.shieldTone.g, securityHeroCard.shieldTone.b, 0.45)
                                    LineIcon {
                                        anchors.centerIn: parent
                                        width: 26; height: 26
                                        kind: (securityHeroCard.secHeroTier === "critical" || securityHeroCard.secHeroTier === "attention")
                                            ? "alert"
                                            : "file_shield"
                                        ink: securityHeroCard.shieldTone
                                    }
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 4
                                    Text {
                                        objectName: "securityHeroTitle"
                                        Layout.fillWidth: true
                                        text: root.heroTitle()
                                        color: theme.text; font.pixelSize: 20; font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    Text {
                                        objectName: "securityHeroSubtitle"
                                        Layout.fillWidth: true
                                        text: root.securityHeroDescription()
                                        color: theme.textSecondary; font.pixelSize: 13
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                            }

                            // 2. Thin horizontal divider line
                            Rectangle {
                                Layout.fillWidth: true
                                height: 1
                                color: theme.border
                            }

                            // 3. Anlık antivirüs row: title + description on left, toggle switch on right
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 14

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 3
                                    Text {
                                        Layout.fillWidth: true
                                        text: "Anlık antivirüs"
                                        color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                                        textFormat: Text.PlainText
                                    }
                                    Text {
                                        objectName: "guardianOverviewAvSubtitle"
                                        Layout.fillWidth: true
                                        text: !(backend.automation.guardianEnabled && backend.automation.guardianRealtimeEnabled)
                                            ? "Temel gerçek zamanlı izleme kapalı olduğu için duraklatıldı."
                                            : (backend.automation.guardianAntivirusRealtimeEnabled
                                                ? "Yeni indirilen dosyalar ve fidye yazılımı davranışı anlık taranıyor."
                                                : "Kapalı · Parola, ağ ve sistem bütünlüğü izlemesi bağımsız sürer.")
                                        color: theme.muted; font.pixelSize: 12
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }

                                Switch {
                                    id: overviewAvSwitch
                                    objectName: "guardianOverviewAvSwitch"
                                    Layout.alignment: Qt.AlignVCenter
                                    Layout.preferredWidth: 52
                                    Layout.preferredHeight: 32
                                    implicitWidth: 52
                                    implicitHeight: 32
                                    padding: 4
                                    hoverEnabled: true
                                    focusPolicy: Qt.StrongFocus
                                    checked: backend.automation.guardianAntivirusRealtimeEnabled
                                    enabled: backend.automation.guardianEnabled && backend.automation.guardianRealtimeEnabled
                                    Accessible.name: "Anlık antivirüs"
                                    Accessible.description: checked
                                        ? "Açık. Kapatmak için tıklayın."
                                        : "Kapalı. Açmak için tıklayın."
                                    onToggled: backend.automation.setGuardianAntivirusRealtimeEnabled(checked)
                                    indicator: Rectangle {
                                        width: 44
                                        height: 24
                                        radius: 12
                                        anchors.centerIn: parent
                                        color: overviewAvSwitch.checked
                                            ? Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.22)
                                            : (overviewAvSwitch.hovered ? theme.buttonHover : theme.background)
                                        border.width: overviewAvSwitch.activeFocus ? 2 : 1
                                        border.color: overviewAvSwitch.checked
                                            ? theme.accent
                                            : (overviewAvSwitch.activeFocus ? theme.textSecondary : theme.borderStrong)
                                        opacity: overviewAvSwitch.enabled ? 1 : 0.45
                                        Behavior on color { ColorAnimation { duration: theme.motion } }
                                        Rectangle {
                                            x: overviewAvSwitch.checked ? parent.width - width - 4 : 4
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 16; height: 16; radius: 8
                                            color: overviewAvSwitch.checked ? theme.accent : theme.muted
                                            Behavior on x { NumberAnimation { duration: theme.motion } }
                                        }
                                    }
                                    contentItem: Item {}
                                }
                            }

                            // 4. Bottom row: Equal-width icon buttons (Akıllı Tarama + Güvenliği Güncelle)
                            GridLayout {
                                Layout.fillWidth: true
                                columns: securityHeroCard.width >= 460 ? 2 : 1
                                columnSpacing: 12
                                rowSpacing: 10

                                Button {
                                    id: smartScanBtn
                                    objectName: "guardianScanButton"
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    implicitHeight: 44
                                    hoverEnabled: true
                                    focusPolicy: Qt.StrongFocus
                                    enabled: !backend.automation.busy
                                    text: (backend.automation.busy && !root.securityUpdating) ? "Taranıyor…" : "Akıllı Tarama"
                                    Accessible.name: text
                                    Accessible.onPressAction: { if (enabled) clicked() }
                                    onClicked: backend.automation.runGuardianScan()
                                    contentItem: Item {
                                        clip: true
                                        Row {
                                            anchors.centerIn: parent
                                            spacing: 8
                                            LineIcon {
                                                width: 18; height: 18
                                                anchors.verticalCenter: parent.verticalCenter
                                                kind: "radar"
                                                ink: smartScanBtn.enabled ? theme.accentTextOn : theme.subtle
                                            }
                                            Text {
                                                text: smartScanBtn.text
                                                textFormat: Text.PlainText
                                                color: smartScanBtn.enabled ? theme.accentTextOn : theme.subtle
                                                font.pixelSize: 13; font.weight: Font.DemiBold
                                                anchors.verticalCenter: parent.verticalCenter
                                            }
                                        }
                                    }
                                    background: Rectangle {
                                        radius: 12
                                        color: !smartScanBtn.enabled
                                            ? theme.buttonDisabled
                                            : (smartScanBtn.down ? Qt.darker(theme.accent, 1.15) : (smartScanBtn.hovered ? theme.accentSoft : theme.accent))
                                        border.width: smartScanBtn.activeFocus ? 2 : 1
                                        border.color: smartScanBtn.activeFocus ? theme.text : (smartScanBtn.enabled ? theme.accent : theme.border)
                                        Behavior on color { ColorAnimation { duration: theme.motion } }
                                    }
                                }

                                Button {
                                    id: updateAllBtn
                                    objectName: "guardianUpdateAllBtn"
                                    Layout.fillWidth: true
                                    Layout.preferredWidth: 1
                                    implicitHeight: 44
                                    hoverEnabled: true
                                    focusPolicy: Qt.StrongFocus
                                    enabled: !backend.automation.busy && !root.securityUpdating
                                    text: root.securityUpdating ? "Güncelleniyor…" : "Güvenlik veritabanını güncelle"
                                    Accessible.name: text
                                    Accessible.onPressAction: { if (enabled) clicked() }
                                    onClicked: backend.automation.updateGuardianSecurity()
                                    contentItem: Item {
                                        clip: true
                                        Row {
                                            anchors.centerIn: parent
                                            spacing: 8
                                            LineIcon {
                                                width: 18; height: 18
                                                anchors.verticalCenter: parent.verticalCenter
                                                kind: "refresh"
                                                ink: updateAllBtn.enabled ? theme.accent : theme.subtle
                                            }
                                            Text {
                                                text: updateAllBtn.text
                                                textFormat: Text.PlainText
                                                color: updateAllBtn.enabled ? theme.text : theme.subtle
                                                font.pixelSize: 13; font.weight: Font.DemiBold
                                                anchors.verticalCenter: parent.verticalCenter
                                            }
                                        }
                                    }
                                    background: Rectangle {
                                        radius: 12
                                        color: !updateAllBtn.enabled
                                            ? theme.buttonDisabled
                                            : (updateAllBtn.down ? theme.background : (updateAllBtn.hovered ? theme.raised : theme.surfaceAlt))
                                        border.width: updateAllBtn.activeFocus ? 2 : 1
                                        border.color: updateAllBtn.activeFocus
                                            ? theme.accent
                                            : (updateAllBtn.hovered && updateAllBtn.enabled ? theme.accent : theme.borderStrong)
                                        Behavior on color { ColorAnimation { duration: theme.motion } }
                                        Behavior on border.color { ColorAnimation { duration: theme.motion } }
                                    }
                                }
                            }

                            // 4b. Inline bulk update progress & succeeded/failed sources summary
                            Rectangle {
                                id: updateStatusStrip
                                objectName: "guardianUpdateProgressStrip"
                                Layout.fillWidth: true
                                visible: root.securityUpdating
                                    || Boolean(root.securityUpdateProgress && (root.securityUpdateProgress.status === "ok"
                                        || root.securityUpdateProgress.status === "partial"
                                        || root.securityUpdateProgress.status === "error"
                                        || root.securityUpdateProgress.status === "rolled_back"
                                        || root.securityUpdateProgress.status === "offline"))
                                radius: 10
                                color: theme.background
                                border.width: 1
                                border.color: root.securityUpdating
                                    ? theme.accentBorder
                                    : (root.securityUpdateProgress.status === "error" || root.securityUpdateProgress.status === "rolled_back"
                                        ? theme.dangerBorder
                                        : (root.securityUpdateProgress.status === "partial" ? theme.warning : theme.borderSubtle))
                                implicitHeight: updStripCol.implicitHeight + 20

                                ColumnLayout {
                                    id: updStripCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                    spacing: 6

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            objectName: "guardianUpdateStageText"
                                            Layout.fillWidth: true
                                            text: String(root.securityUpdateProgress.stage_tr || root.securityUpdateProgress.summary_tr || "")
                                            color: theme.text; font.pixelSize: 12; font.weight: Font.Medium
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text {
                                            visible: root.securityUpdating
                                            text: String(root.securityUpdateProgress.completed || 0) + " / " + String(root.securityUpdateProgress.total || 6)
                                            color: theme.accent; font.pixelSize: 11; font.weight: Font.DemiBold
                                        }
                                    }

                                    UiProgress {
                                        Layout.fillWidth: true
                                        visible: root.securityUpdating
                                        from: 0
                                        to: Math.max(1, Number(root.securityUpdateProgress.total || 6))
                                        value: Number(root.securityUpdateProgress.completed || 0)
                                    }

                                    Text {
                                        objectName: "guardianUpdateSucceededText"
                                        Layout.fillWidth: true
                                        visible: !root.securityUpdating && (root.securityUpdateProgress.succeeded || []).length > 0
                                        text: "Başarılı (" + (root.securityUpdateProgress.succeeded || []).length + "): " + root.sourceNamesCsv(root.securityUpdateProgress.succeeded)
                                        color: theme.success; font.pixelSize: 11
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }

                                    Text {
                                        objectName: "guardianUpdateFailedText"
                                        Layout.fillWidth: true
                                        visible: !root.securityUpdating && (root.securityUpdateProgress.failed || []).length > 0
                                        text: "Başarısız (" + (root.securityUpdateProgress.failed || []).length + "): " + root.sourceNamesCsv(root.securityUpdateProgress.failed)
                                        color: theme.danger; font.pixelSize: 11
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                            }

                            // 5. Very bottom: Last security update date and time + full report investigation shortcut
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                LineIcon {
                                    width: 14; height: 14
                                    kind: "clock"
                                    ink: theme.muted
                                }
                                Text {
                                    objectName: "guardianLastUpdateText"
                                    Layout.fillWidth: true
                                    text: root.lastSecurityUpdateText
                                        ? ("Son güvenlik veritabanı güncellemesi: " + root.lastSecurityUpdateText)
                                        : "Son güvenlik veritabanı güncellemesi: Henüz yapılmadı"
                                    color: theme.muted; font.pixelSize: 12
                                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                ActionButton {
                                    objectName: "guardianOverviewInvestigateBtn"
                                    compact: true; quiet: true
                                    enabled: !backend.automation.busy
                                    text: "Raporu Yaver ile incele"
                                    onClicked: backend.automation.investigateGuardianOverviewWithYaver()
                                }
                            }
                        }
                    }

                    // ---- 6-BLOCK PLAIN-TURKISH SECURITY DASHBOARD (Security Overview only) ----
                    ColumnLayout {
                        id: sixBlocksSection
                        objectName: "guardianSixBlocksSection"
                        visible: root.scope === "security"
                        Layout.fillWidth: true
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    text: "Güvenlik Durumu Özeti (6 Alan)"
                                    color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                                    textFormat: Text.PlainText
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: "Zararlı yazılım, doğrulanmış açık, incelenmesi gereken kayıt ve doğrulanamayan paketler birbirine karıştırılmadan ayrı gösterilir."
                                    color: theme.muted; font.pixelSize: 12
                                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                            Text {
                                visible: Boolean(root.dashboardSummary && root.dashboardSummary.updated_at_tr)
                                text: "Güncel: " + String((root.dashboardSummary && root.dashboardSummary.updated_at_tr) || "")
                                color: theme.subtle; font.pixelSize: 11; textFormat: Text.PlainText
                            }
                        }

                        GridLayout {
                            objectName: "guardianSixBlocksGrid"
                            Layout.fillWidth: true
                            columns: root.width >= 760 ? 2 : 1
                            columnSpacing: 12
                            rowSpacing: 12
                            Repeater {
                                model: root.sixBlocks.length
                                delegate: GuardianBlockCard {
                                    required property int index
                                    blockData: root.sixBlocks[index] || ({})
                                }
                            }
                        }

                    }

                    Text {
                        visible: root.scope === "security"
                        Layout.fillWidth: true
                        text: "Koruma Alanları ve Ayrıntılı Kontroller"
                        color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }

                    // Balanced 3x2 / 2x3 / 1x6 Clickable Card Grid (stable integer model keeps delegates/focus/AT-SPI intact across 3s live refreshes!)
                    GridLayout {
                        Layout.fillWidth: true
                        columns: root.width >= 960 ? 3 : (root.width >= 560 ? 2 : 1)
                        columnSpacing: 14
                        rowSpacing: 14
                        Repeater {
                            model: root.cardsModel.length
                            delegate: SubsystemCard {
                                required property int index
                                cardData: root.cardsModel[index] || ({})
                            }
                        }
                    }

                    // Compact Active Findings Section (ONLY shown when there ARE active findings for this scope)
                    ColumnLayout {
                        Layout.fillWidth: true
                        visible: root.scoped(root.activeIssues).length > 0
                        spacing: 8
                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                Layout.fillWidth: true
                                text: root.scope === "security" ? "Aktif güvenlik uyarıları" : "Aktif sağlık sorunları"
                                color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                            }
                            ActionButton {
                                compact: true; quiet: true
                                visible: root.scoped(root.activeIssues).length > 2
                                text: "Tümünü gör (" + root.scoped(root.activeIssues).length + ")"
                                onClicked: root.tab = root.scope === "security" ? 2 : 1
                            }
                        }
                        Repeater {
                            model: root.scoped(root.activeIssues).slice(0, 2)
                            delegate: IssueCard { required property var modelData; issue: modelData }
                        }
                    }

                    // Health-only Recommendations Card (NEVER shows security recommendations on Sistem Sağlığı!)
                    SurfaceCard {
                        objectName: "healthRecommendationsCard"
                        Layout.fillWidth: true
                        visible: root.scope === "health" && root.scanned && root.byDomain(root.activeIssues, "health").length > 0 && (root.scan.health_recommendations_tr || []).length > 0
                        implicitHeight: recCol.implicitHeight + 20
                        ColumnLayout {
                            id: recCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                            spacing: 4
                            Text { text: "Sağlık önerileri"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                            Repeater {
                                model: (root.scan.health_recommendations_tr || []).slice(0, 3)
                                delegate: Text {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    text: "• " + String(modelData || "")
                                    color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                        }
                    }
                    Item { Layout.preferredHeight: 8 }
                }
            }

            // ---- TAB 1: AKTİF SAĞLIK SORUNLARI ----
            UiScrollView {
                id: hScroll
                ColumnLayout {
                    width: hScroll.availableWidth - 4
                    spacing: 10
                    EmptyState {
                        Layout.fillWidth: true
                        visible: root.byDomain(root.activeIssues, "health").length === 0
                        glyph: "check"
                        text: root.scanned ? "Ölçülen sağlık alanlarında aktif sorun yok." : "Henüz tarama yapılmadı."
                    }
                    ActionButton {
                        objectName: "dismissAllIssues_health"
                        Layout.alignment: Qt.AlignRight
                        compact: true; quiet: true
                        visible: root.byDomain(root.activeIssues, "health").length > 1
                        enabled: !backend.automation.busy
                        text: "Tümünü kaldır (" + root.byDomain(root.activeIssues, "health").length + ")"
                        hint: "Yalnızca bu sekmedeki uyarıları kapatır. Dosya silmez, programa izin vermez; kötüleşen veya yeni olaylar yeniden gösterilir."
                        onClicked: backend.automation.dismissAllGuardianIssues("health")
                    }
                    Repeater {
                        model: root.byDomain(root.activeIssues, "health")
                        delegate: IssueCard { required property var modelData; issue: modelData }
                    }
                    Text {
                        visible: root.byDomain(root.ackIssues, "health").length > 0 || root.byDomain(root.resolvedIssues, "health").length > 0
                        text: "Çözülen ve doğrulanan kayıtlar Sağlık Geçmişi sekmesinde saklanır."
                        color: theme.subtle; font.pixelSize: 11
                    }
                    Item { Layout.preferredHeight: 6 }
                }
            }

            // ---- TAB 2: AKTİF GÜVENLİK UYARILARI ----
            UiScrollView {
                id: sScroll
                ColumnLayout {
                    width: sScroll.availableWidth - 4
                    spacing: 10
                    EmptyState {
                        Layout.fillWidth: true
                        visible: root.byDomain(root.activeIssues, "security").length === 0
                        glyph: "shield"
                        text: root.scanned ? "Ölçülen güvenlik alanlarında aktif uyarı yok." : "Henüz tarama yapılmadı."
                    }
                    ActionButton {
                        objectName: "dismissAllIssues_security"
                        Layout.alignment: Qt.AlignRight
                        compact: true; quiet: true
                        visible: root.byDomain(root.activeIssues, "security").length > 1
                        enabled: !backend.automation.busy
                        text: "Tümünü kaldır (" + root.byDomain(root.activeIssues, "security").length + ")"
                        hint: "Yalnızca bu sekmedeki uyarıları kapatır. Dosya silmez, programa izin vermez; kötüleşen veya yeni olaylar yeniden gösterilir."
                        onClicked: backend.automation.dismissAllGuardianIssues("security")
                    }
                    Repeater {
                        model: root.byDomain(root.activeIssues, "security")
                        delegate: IssueCard { required property var modelData; issue: modelData }
                    }
                    Text {
                        visible: root.byDomain(root.ackIssues, "security").length > 0 || root.byDomain(root.resolvedIssues, "security").length > 0
                        text: "Çözülen ve doğrulanan kayıtlar Olay Geçmişi sekmesinde saklanır."
                        color: theme.subtle; font.pixelSize: 11
                    }
                    Item { Layout.preferredHeight: 6 }
                }
            }

            // ---- TAB 3: İZLEME / KORUMA AYARLARI (Dedicated settings section!) ----
            UiScrollView {
                id: rScroll
                ColumnLayout {
                    width: rScroll.availableWidth - 4
                    spacing: 14

                    SurfaceCard {
                        objectName: "guardianSettingsCard"
                        Layout.fillWidth: true
                        implicitHeight: setCol.implicitHeight + 28
                        ColumnLayout {
                            id: setCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                            spacing: 10
                            Text {
                                text: root.scope === "security" ? "Koruma ve izleme ayarları" : "Sağlık izleme ayarları"
                                color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                            }
                            UiSwitch {
                                objectName: "guardianEnableSwitch"
                                text: "Arka planda düzenli sistem sağlığı denetimi (5 dakikada bir)"
                                checked: backend.automation.guardianEnabled
                                onToggled: backend.automation.setGuardianEnabled(checked)
                            }
                            UiSwitch {
                                objectName: "guardianRealtimeSwitch"
                                visible: root.scope === "security"
                                text: "Temel gerçek zamanlı izleme (parola, sistem bütünlüğü, ağ)"
                                checked: backend.automation.guardianRealtimeEnabled
                                enabled: backend.automation.guardianEnabled
                                onToggled: backend.automation.setGuardianRealtimeEnabled(checked)
                            }
                            UiSwitch {
                                objectName: "guardianAntivirusRealtimeSwitch"
                                visible: root.scope === "security"
                                text: "Anlık antivirüs dosya ve indirme taraması"
                                checked: backend.automation.guardianAntivirusRealtimeEnabled
                                enabled: backend.automation.guardianEnabled && backend.automation.guardianRealtimeEnabled
                                onToggled: backend.automation.setGuardianAntivirusRealtimeEnabled(checked)
                            }
                            Text {
                                objectName: "guardianAntivirusRealtimeNote"
                                visible: root.scope === "security"
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 11
                                text: backend.automation.guardianAntivirusRealtimeEnabled
                                    ? "Açık: Yeni indirilen dosyalar ve fidye yazılımı davranışı anlık taranır. Kapattığınızda ilgili tarama işçisi durur; parola, bütünlük, ağ ve sistem sağlığı izlemesi bağımsız sürer."
                                    : "Kapalı: Antivirüs anlık tarama işçisi çalışmıyor (yeni kurulumda varsayılan kapalı). Parola kasaları, sistem bütünlüğü, ağ ve sistem sağlığı izlemesi bağımsız olarak devam eder."
                            }
                            UiSwitch {
                                objectName: "guardianContinuousDaemonSwitch"
                                visible: root.scope === "security"
                                text: "Yaver kapalıyken de koru"
                                checked: Boolean(root.daemonStatus.active && root.daemonStatus.enabled)
                                onToggled: backend.automation.setGuardianContinuousDaemon(checked)
                            }
                            Text {
                                visible: root.scope === "security"
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 11
                                text: String(root.daemonStatus.label_tr || "")
                            }
                            UiSwitch {
                                objectName: "guardianSpokenSwitch"
                                text: "Kritik olaylarda sesli uyarı ver"
                                checked: backend.automation.guardianSpokenCritical
                                onToggled: backend.automation.setGuardianSpokenCritical(checked)
                            }
                            ColumnLayout {
                                id: scanSchedCard
                                objectName: "scanScheduleSettingsCard"
                                visible: root.scope === "security"
                                Layout.fillWidth: true
                                spacing: 8
                                readonly property var qSched: backend.automation.guardianQuickScanSchedule || ({enabled: true, frequency: "daily", hour: 13})
                                readonly property var fSched: backend.automation.guardianFullScanSchedule || ({enabled: true, frequency: "weekly", weekday: 6, hour: 21})
                                readonly property var defStatus: backend.automation.guardianDeferredScanStatus || ({})
                                readonly property var quickFreqKeys: ["off", "daily", "every_3_days", "weekly"]
                                readonly property var quickFreqLabels: ["Kapalı", "Günlük", "3 günde bir", "Haftalık"]
                                readonly property var fullFreqKeys: ["off", "weekly", "biweekly", "monthly"]
                                readonly property var fullFreqLabels: ["Kapalı", "Haftalık", "2 haftada bir", "Aylık"]
                                readonly property var weekdayLabels: ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
                                readonly property var hourLabels: ["00:00", "01:00", "02:00", "03:00", "04:00", "05:00", "06:00", "07:00", "08:00", "09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00", "18:00", "19:00", "20:00", "21:00", "22:00", "23:00"]
                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
                                Text {
                                    text: "Otomatik dosya tarama zamanlaması"
                                    color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    Row {
                                        spacing: 6
                                        Text { text: "Hızlı tarama"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                                        UiCombo { label: "Hızlı tarama sıklığı"
                                            id: quickFreqCombo
                                            objectName: "guardianQuickScanFreqCombo"
                                            implicitWidth: 130
                                            model: scanSchedCard.quickFreqLabels
                                            currentIndex: {
                                                var sc = scanSchedCard.qSched
                                                if (!sc || sc.enabled === false) return 0
                                                var idx = scanSchedCard.quickFreqKeys.indexOf(String(sc.frequency || "daily"))
                                                return idx >= 0 ? idx : 1
                                            }
                                            onActivated: backend.automation.setGuardianScanSchedule("quick", scanSchedCard.quickFreqKeys[currentIndex], quickHourCombo.currentIndex, 0)
                                        }
                                        UiCombo { label: "Hızlı tarama saati"
                                            id: quickHourCombo
                                            objectName: "guardianQuickScanHourCombo"
                                            implicitWidth: 92
                                            enabled: quickFreqCombo.currentIndex > 0
                                            model: scanSchedCard.hourLabels
                                            currentIndex: Math.max(0, Math.min(23, Number(scanSchedCard.qSched.hour !== undefined ? scanSchedCard.qSched.hour : 13)))
                                            onActivated: backend.automation.setGuardianScanSchedule("quick", scanSchedCard.quickFreqKeys[quickFreqCombo.currentIndex], currentIndex, 0)
                                        }
                                    }
                                    Row {
                                        spacing: 6
                                        Text { text: "Tam tarama"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                                        UiCombo { label: "Tam tarama sıklığı"
                                            id: fullFreqCombo
                                            objectName: "guardianFullScanFreqCombo"
                                            implicitWidth: 135
                                            model: scanSchedCard.fullFreqLabels
                                            currentIndex: {
                                                var sc = scanSchedCard.fSched
                                                if (!sc || sc.enabled === false) return 0
                                                var idx = scanSchedCard.fullFreqKeys.indexOf(String(sc.frequency || "weekly"))
                                                return idx >= 0 ? idx : 1
                                            }
                                            onActivated: backend.automation.setGuardianScanSchedule("full", scanSchedCard.fullFreqKeys[currentIndex], fullHourCombo.currentIndex, fullDayCombo.currentIndex)
                                        }
                                        UiCombo { label: "Tam tarama günü"
                                            id: fullDayCombo
                                            objectName: "guardianFullScanDayCombo"
                                            implicitWidth: 112
                                            enabled: fullFreqCombo.currentIndex > 0
                                            model: scanSchedCard.weekdayLabels
                                            currentIndex: Math.max(0, Math.min(6, Number(scanSchedCard.fSched.weekday !== undefined ? scanSchedCard.fSched.weekday : 6)))
                                            onActivated: backend.automation.setGuardianScanSchedule("full", scanSchedCard.fullFreqKeys[fullFreqCombo.currentIndex], fullHourCombo.currentIndex, currentIndex)
                                        }
                                        UiCombo { label: "Tam tarama saati"
                                            id: fullHourCombo
                                            objectName: "guardianFullScanHourCombo"
                                            implicitWidth: 92
                                            enabled: fullFreqCombo.currentIndex > 0
                                            model: scanSchedCard.hourLabels
                                            currentIndex: Math.max(0, Math.min(23, Number(scanSchedCard.fSched.hour !== undefined ? scanSchedCard.fSched.hour : 21)))
                                            onActivated: backend.automation.setGuardianScanSchedule("full", scanSchedCard.fullFreqKeys[fullFreqCombo.currentIndex], currentIndex, fullDayCombo.currentIndex)
                                        }
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 11
                                    text: "Oyun veya yüksek işlemci/ekran kartı yükünde ağır taramalar otomatik ertelenir; sıcaklık yükseldiğinde yavaşlatılır. Değişmeyen temiz dosyalar yeni imzalar gelene kadar tekrar taranmaz."
                                }
                                Text {
                                    visible: Boolean(scanSchedCard.defStatus && scanSchedCard.defStatus.reason_tr)
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.warning; font.pixelSize: 11
                                    text: "Son erteleme: " + String(scanSchedCard.defStatus.mode_tr || "Tarama") + " — " + String(scanSchedCard.defStatus.reason_tr || "")
                                        + (scanSchedCard.defStatus.at_tr ? " (" + scanSchedCard.defStatus.at_tr + ")" : "")
                                }
                            }
                            ColumnLayout {
                                objectName: "accessMonitorCard"
                                visible: root.scope === "security"
                                Layout.fillWidth: true
                                spacing: 6
                                readonly property var acc: backend.automation.guardianAccessMonitor || ({})
                                Text {
                                    text: "Muhafız çekirdek koruması (isteğe bağlı)"
                                    color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.textSecondary; font.pixelSize: 11
                                    text: (parent.acc.label_tr || "") + "\nParola kasalarını ve /etc/shadow dosyasını hangi uygulamanın açtığını gösterir. "
                                        + "Dosya içeriklerini okumaz, hiçbir şeyi engellemez. Kurulum Polkit onayı ister."
                                }
                                RowLayout {
                                    ActionButton {
                                        objectName: "installAccessMonitor"
                                        text: parent.parent.acc.installed ? "Muhafız korumasını güncelle" : "Muhafız korumasını etkinleştir (Polkit onayı)"
                                        primary: !parent.parent.acc.installed
                                        enabled: !backend.automation.guardianAccessBusy
                                        onClicked: backend.automation.installGuardianAccessMonitor()
                                    }
                                    ActionButton {
                                        objectName: "uninstallAccessMonitor"
                                        text: "Kaldır"
                                        quiet: true
                                        visible: !!parent.parent.acc.installed
                                        enabled: !backend.automation.guardianAccessBusy
                                        onClicked: backend.automation.uninstallGuardianAccessMonitor()
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    visible: Boolean(parent.acc.technical_detail)
                                    wrapMode: Text.WordWrap
                                    color: theme.subtle
                                    font.pixelSize: 11
                                    font.family: "monospace"
                                    textFormat: Text.PlainText
                                    text: String(parent.acc.technical_detail || "")
                                }
                            }
                            ColumnLayout {
                                objectName: "threatFeedsSettingsCard"
                                visible: root.scope === "security"
                                Layout.fillWidth: true
                                spacing: 6
                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
                                Text {
                                    text: "Otomatik tehdit veritabanı güncellemeleri"
                                    color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                }
                                UiSwitch {
                                    objectName: "guardianFeedAutoSwitch"
                                    text: "Tehdit veritabanını otomatik güncelle (4 saatte bir)"
                                    checked: root.feedState.auto_update_enabled !== false
                                    onToggled: backend.automation.setGuardianFeedAutoUpdate(checked)
                                }
                                UiSwitch {
                                    objectName: "guardianYaraForgeSwitch"
                                    text: "YARA-Forge kurallarını kullan"
                                    checked: root.feedState.yara_forge_enabled !== false
                                    onToggled: backend.automation.setGuardianYaraForgeEnabled(checked)
                                }
                                UiSwitch {
                                    objectName: "guardianEngineAutoUpdateSwitch"
                                    text: "Tarama motorunu otomatik güncelle"
                                    checked: root.feedState.engine_auto_update_enabled !== false
                                    onToggled: backend.automation.setGuardianEngineAutoUpdate(checked)
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 11
                                    text: "Her güncelleme önce test edilir; sorun çıkarsa önceki sürüme dönülür."
                                }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    visible: Boolean(root.feedState.has_previous_backup)
                                    ActionButton {
                                        objectName: "guardianRollbackFeedsBtn"
                                        compact: true; quiet: true
                                        enabled: !backend.automation.busy && !root.securityUpdating
                                        text: "Önceki veritabanı sürümüne dön"
                                        onClicked: backend.automation.rollbackGuardianFeeds()
                                    }
                                }
                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 4 }
                                Text {
                                    text: "abuse.ch tehdit akışları (isteğe bağlı)"
                                    color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.textSecondary; font.pixelSize: 11
                                    readonly property var acFeed: (root.feedState.feeds && root.feedState.feeds.abuse_ch) ? root.feedState.feeds.abuse_ch : ({})
                                    readonly property var acSrc: acFeed.sources || ({})
                                    text: (root.feedState.abuse_ch_key_configured
                                        ? ("Anahtar KWallet'ta kayıtlı."
                                           + (acFeed.status === "ok"
                                              ? (" (ThreatFox: " + Number(acSrc.threatfox || 0) + " · MalwareBazaar: " + Number(acSrc.malwarebazaar || 0) + " · URLhaus: " + Number(acSrc.urlhaus || 0) + ")")
                                              : " İlk güncelleme bekleniyor."))
                                        : "auth.abuse.ch üzerinden ücretsiz Auth-Key alıp buraya yapıştırın. Anahtar yalnız KWallet'ta saklanır.")
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    SettingInput {
                                        id: abuseChKeyInput
                                        objectName: "abuseChKeyInput"
                                        Layout.fillWidth: true
                                        echoMode: TextInput.Password
                                        placeholderText: root.feedState.abuse_ch_key_configured ? "Yeni Auth-Key ile değiştir…" : "abuse.ch ücretsiz Auth-Key yapıştırın"
                                    }
                                    ActionButton {
                                        objectName: "saveAbuseChKeyBtn"
                                        compact: true; primary: true
                                        enabled: abuseChKeyInput.text.trim().length >= 8
                                        text: "KWallet'a kaydet"
                                        onClicked: {
                                            backend.automation.saveAbuseChApiKey(abuseChKeyInput.text.trim())
                                            abuseChKeyInput.text = ""
                                        }
                                    }
                                    ActionButton {
                                        objectName: "clearAbuseChKeyBtn"
                                        compact: true; quiet: true
                                        visible: Boolean(root.feedState.abuse_ch_key_configured)
                                        text: "Anahtarı sil"
                                        onClicked: backend.automation.clearAbuseChApiKey()
                                    }
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: root.scope === "security"
                                    ? "Yenileme sıklığı: Sistem sağlığı 5 dk · SSD kontrolü günde bir · Tehdit veritabanı 4 saatte bir · Hızlı tarama günlük · Tam tarama haftalık · Gerçek zamanlı olaylar anında algılanır."
                                    : "Yenileme sıklığı: Sayfa açıkken canlı değerler 3 sn · Sistem sağlığı taraması 5 dk · Ayrıntılı SSD SMART kontrolü günde bir · Kritik olaylar anında."
                                color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap
                            }
                        }
                    }

                    // Health-specific thresholds & custom monitoring rules live inside İzleme Ayarları
                    ColumnLayout {
                        Layout.fillWidth: true
                        visible: root.scope === "health"
                        spacing: 12

                        Text { text: "Yerleşik donanım eşikleri"; color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold }
                        SurfaceCard {
                            Layout.fillWidth: true
                            implicitHeight: thrFlow.implicitHeight + 24
                            Flow {
                                id: thrFlow
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                spacing: 10
                                Row { spacing: 6; Text { text: "İşlemci uyarı °C"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: thrCpu; implicitWidth: 70; text: String(backend.automation.guardianThresholds.cpu_temp_warn_c || 85) } }
                                Row { spacing: 6; Text { text: "GPU uyarı °C"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: thrGpu; implicitWidth: 70; text: String(backend.automation.guardianThresholds.gpu_edge_warn_c || 85) } }
                                Row { spacing: 6; Text { text: "Disk doluluk %"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: thrDisk; implicitWidth: 70; text: String(backend.automation.guardianThresholds.disk_used_pct_warn || 85) } }
                                Row { spacing: 6; Text { text: "En az boş RAM %"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: thrRam; implicitWidth: 70; text: String(backend.automation.guardianThresholds.ram_avail_pct_warn || 12) } }
                                ActionButton {
                                    objectName: "saveThresholdsButton"
                                    text: "Eşikleri kaydet"
                                    onClicked: backend.automation.updateGuardianThresholds(
                                        root.sayi(thrCpu.text || "85"), root.sayi(thrGpu.text || "85"),
                                        root.sayi(thrDisk.text || "85"), root.sayi(thrRam.text || "12"))
                                }
                            }
                        }

                        CollapsibleCard {
                            Layout.fillWidth: true
                            title: "Yeni özel izleme kuralı"
                            subtitle: "Bir ölçüm belirli bir süre eşiği aşınca bildirim gönderir."
                            glyph: "bulb"
                            toggleObjectName: "newRuleToggle"
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                SettingInput { id: nrTitle; objectName: "newRuleTitle"; Layout.fillWidth: true; placeholderText: "Kural adı (ör. Uzun süreli yüksek bellek)" }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ColumnLayout {
                                        spacing: 3
                                        Text { text: "Ölçüm"; color: theme.muted; font.pixelSize: 11 }
                                        UiCombo { label: "Ölçüm"; id: nrMetric; objectName: "newRuleMetric"; implicitWidth: 220; model: (backend.automation.guardianRuleMetrics || []).map(function(m) { return m.label + " (" + m.unit + ")" }) }
                                    }
                                    ColumnLayout {
                                        spacing: 3
                                        Text { text: "Koşul"; color: theme.muted; font.pixelSize: 11 }
                                        UiCombo { label: "Koşul"; id: nrOp; implicitWidth: 80; model: root.ops }
                                    }
                                    ColumnLayout {
                                        spacing: 3
                                        Text { text: "Eşik"; color: theme.muted; font.pixelSize: 11 }
                                        SettingInput { id: nrThr; objectName: "newRuleThreshold"; implicitWidth: 90; placeholderText: "ör. 90" }
                                    }
                                    ColumnLayout {
                                        spacing: 3
                                        Text { text: "Kesintisiz süre (sn)"; color: theme.muted; font.pixelSize: 11 }
                                        SettingInput { id: nrSust; objectName: "newRuleSustain"; implicitWidth: 130; placeholderText: "0 = hemen"; text: "300" }
                                    }
                                    ColumnLayout {
                                        spacing: 3
                                        Text { text: "Önem"; color: theme.muted; font.pixelSize: 11 }
                                        UiCombo { label: "Önem"; id: nrSev; implicitWidth: 120; model: root.severities.map(function(s) { return s.label }); currentIndex: 1 }
                                    }
                                    ColumnLayout {
                                        spacing: 3
                                        Text { text: " "; font.pixelSize: 11 }
                                        ActionButton {
                                            objectName: "createRuleButton"
                                            text: "Kuralı ekle"
                                            primary: true
                                            enabled: nrThr.text.length > 0 && nrMetric.currentIndex >= 0
                                            onClicked: {
                                                var m = backend.automation.guardianRuleMetrics[nrMetric.currentIndex]
                                                backend.automation.createGuardianRule({
                                                    title: nrTitle.text, metric: m.key, op: root.ops[nrOp.currentIndex],
                                                    threshold: root.sayi(nrThr.text), sustained_seconds: parseInt(nrSust.text || "0"),
                                                    severity: root.severities[nrSev.currentIndex].key
                                                })
                                                nrTitle.text = ""; nrThr.text = ""
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        Text { text: "Özel kurallar (" + backend.automation.guardianCustomRules.length + ")"; color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold }
                        EmptyState {
                            Layout.fillWidth: true
                            visible: backend.automation.guardianCustomRules.length === 0
                            glyph: "bulb"
                            text: "Henüz özel kural yok. Yukarıdan veya sohbetten ekleyebilirsiniz."
                        }
                        Repeater {
                            model: backend.automation.guardianCustomRules
                            delegate: SurfaceCard {
                                id: ruleCard
                                required property var modelData
                                readonly property bool editing: root.editingRuleId === modelData.id
                                Layout.fillWidth: true
                                implicitHeight: ruleCol.implicitHeight + 20
                                opacity: modelData.enabled === false ? 0.72 : 1
                                ColumnLayout {
                                    id: ruleCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                    spacing: 6
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        UiSwitch {
                                            objectName: "ruleEnabled_" + modelData.id
                                            Layout.fillWidth: false
                                            checked: modelData.enabled !== false
                                            Accessible.name: "Kural etkin: " + (modelData.title || "")
                                            onToggled: backend.automation.setGuardianRuleEnabled(modelData.id, checked)
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 1
                                            Text { Layout.fillWidth: true; text: modelData.title || "Özel kural"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap }
                                            Text {
                                                Layout.fillWidth: true
                                                text: (modelData.metric_label_tr || modelData.metric) + " " + (modelData.op || ">=") + " " + modelData.threshold + (modelData.unit || "")
                                                    + ((modelData.sustained_seconds || 0) > 0 ? " · " + root.minutes(modelData.sustained_seconds) + " boyunca" : " · anında")
                                                    + " · " + ({critical: "Kritik", high: "Yüksek", medium: "Orta", low: "Düşük"}[modelData.severity] || "Yüksek")
                                                color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap
                                            }
                                        }
                                        ActionButton { compact: true; quiet: true; text: ruleCard.editing ? "Vazgeç" : "Düzenle"; onClicked: root.editingRuleId = ruleCard.editing ? "" : modelData.id }
                                        ActionButton { objectName: "deleteRule_" + modelData.id; compact: true; quiet: true; tone: "danger"; visible: root.deletingRuleId !== modelData.id; text: "Sil"; onClicked: root.deletingRuleId = modelData.id }
                                        ActionButton { objectName: "confirmDeleteRule_" + modelData.id; compact: true; tone: "danger"; visible: root.deletingRuleId === modelData.id; text: "Evet, sil"; onClicked: { root.deletingRuleId = ""; backend.automation.removeGuardianRule(modelData.id) } }
                                        ActionButton { compact: true; quiet: true; visible: root.deletingRuleId === modelData.id; text: "Vazgeç"; onClicked: root.deletingRuleId = "" }
                                    }
                                    Flow {
                                        Layout.fillWidth: true
                                        visible: ruleCard.editing
                                        spacing: 8
                                        Row { spacing: 6; Text { text: "Ad"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: erTitle; implicitWidth: 220; text: modelData.title || "" } }
                                        Row { spacing: 6; Text { text: "Koşul"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } UiCombo { label: "Koşul"; id: erOp; implicitWidth: 80; model: root.ops; currentIndex: Math.max(0, root.ops.indexOf(modelData.op || ">")) } }
                                        Row { spacing: 6; Text { text: "Eşik"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: erThr; implicitWidth: 85; text: String(modelData.threshold) } }
                                        Row { spacing: 6; Text { text: "Süre (sn)"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: erSust; implicitWidth: 95; text: String(modelData.sustained_seconds || 0) } }
                                        Row { spacing: 6; Text { text: "Önem"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } UiCombo { label: "Önem"; id: erSev; implicitWidth: 110; model: root.severities.map(function(s) { return s.label }); currentIndex: Math.max(0, root.severities.map(function(s) { return s.key }).indexOf(modelData.severity || "high")) } }
                                        ActionButton {
                                            text: "Kaydet"; primary: true
                                            onClicked: {
                                                var ruleId = modelData.id
                                                var changes = { title: erTitle.text, op: root.ops[erOp.currentIndex], threshold: root.sayi(erThr.text), sustained_seconds: parseInt(erSust.text || "0"), severity: root.severities[erSev.currentIndex].key }
                                                root.editingRuleId = ""
                                                backend.automation.updateGuardianRule(ruleId, changes)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                    Item { Layout.preferredHeight: 6 }
                }
            }

            // ---- TAB 4: GEÇMİŞ & KAPSAM ----
            UiScrollView {
                id: histScroll
                ColumnLayout {
                    width: histScroll.availableWidth - 4
                    spacing: 10
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Flow {
                            Layout.fillWidth: true
                            spacing: 8
                            TabAction { text: "Tümü"; selected: root.historyFilter === "all"; onClicked: root.historyFilter = "all" }
                            TabAction { text: "Çözülenler (" + root.scoped(root.resolvedIssues).length + ")"; selected: root.historyFilter === "resolved"; onClicked: root.historyFilter = "resolved" }
                            TabAction { text: "Doğrulananlar (" + root.scoped(root.ackIssues).length + ")"; selected: root.historyFilter === "acknowledged"; onClicked: root.historyFilter = "acknowledged" }
                            TabAction { objectName: "hsHistoryNotifications"; text: "Olay kaydı (" + root.scopedLogHistory().length + ")"; selected: root.historyFilter === "log"; onClicked: root.historyFilter = "log" }
                            TabAction {
                                objectName: "hsHistoryUpdates"
                                visible: root.scope === "security"
                                text: "Güncelleme geçmişi (" + ((root.feedState.history || []).length) + ")"
                                selected: root.historyFilter === "updates"
                                onClicked: root.historyFilter = "updates"
                            }
                            TabAction { text: (root.scope === "security" ? "Güvenlik Kapsamı (" : "Sağlık Kapsamı (") + root.domainMeasured + "/" + root.domainCoverage.length + ")"; selected: root.historyFilter === "coverage"; onClicked: root.historyFilter = "coverage" }
                        }
                        ActionButton {
                            objectName: "clearMuhafızHistoryBtn"
                            compact: true; quiet: true; tone: "danger"
                            visible: (root.scoped(root.resolvedIssues).length + root.scoped(root.ackIssues).length + root.scopedLogHistory().length) > 0
                            text: "Geçmişi temizle"
                            onClicked: clearGuardianHistoryDialog.open()
                        }
                    }
                    EmptyState {
                        Layout.fillWidth: true
                        visible: root.historyFilter !== "log" && root.historyFilter !== "coverage" && root.historyFilter !== "updates" && root.historyItems().length === 0
                        glyph: "clock"
                        text: "Bu filtrede kayıt yok."
                    }
                    EmptyState {
                        Layout.fillWidth: true
                        visible: root.historyFilter === "updates" && ((root.feedState.history || []).length === 0)
                        glyph: "refresh"
                        text: "Henüz güvenlik güncelleme kaydı yok."
                    }
                    Repeater {
                        model: (root.historyFilter === "log" || root.historyFilter === "coverage" || root.historyFilter === "updates") ? [] : root.historyItems()
                        delegate: IssueCard { required property var modelData; issue: modelData }
                    }
                    Repeater {
                        model: root.historyFilter === "updates" ? (root.feedState.history || []) : []
                        delegate: SurfaceCard {
                            required property var modelData
                            Layout.fillWidth: true
                            implicitHeight: updHistCol.implicitHeight + 16
                            ColumnLayout {
                                id: updHistCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                spacing: 2
                                Text {
                                    Layout.fillWidth: true
                                    text: (modelData.at_tr || "") + " · " + ({
                                        ok: "Başarılı",
                                        partial: "Kısmen güncel",
                                        rolled_back: "Geri alındı",
                                        offline_cached: "Çevrimdışı",
                                        error: "Başarısız"
                                    }[modelData.status] || String(modelData.status || "Güncelleme"))
                                    color: modelData.status === "ok" ? theme.success : (modelData.status === "partial" ? theme.warning : (modelData.status === "error" || modelData.status === "rolled_back" ? theme.danger : theme.text))
                                    font.pixelSize: 12; font.weight: Font.Medium; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.detail || "")
                                    color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                        }
                    }
                    Repeater {
                        model: root.historyFilter === "log" ? root.scopedLogHistory() : []
                        delegate: SurfaceCard {
                            id: logCard
                            required property var modelData
                            property bool techOpen: false
                            Layout.fillWidth: true
                            implicitHeight: logCol.implicitHeight + 20
                            ColumnLayout {
                                id: logCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: (modelData.created_tr || "") + " · " + (modelData.title_tr || "Olay kaydı")
                                        color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    ActionButton {
                                        compact: true; quiet: true
                                        text: logCard.techOpen ? "Teknik ayrıntıları gizle" : "Teknik ayrıntıları göster"
                                        onClicked: logCard.techOpen = !logCard.techOpen
                                    }
                                    ActionButton {
                                        objectName: "deleteHistoryLog_" + (modelData.id || "")
                                        compact: true; quiet: true; tone: "danger"
                                        text: "Sil"
                                        onClicked: backend.automation.deleteGuardianHistoryLog(modelData.id)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.plain_what || modelData.what_happened_tr || modelData.measurements_tr || "")
                                    color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                Rectangle {
                                    Layout.fillWidth: true
                                    visible: logCard.techOpen
                                    radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
                                    implicitHeight: logTechTxt.implicitHeight + 14
                                    TextEdit {
                                        id: logTechTxt
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 7 }
                                        readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                                        color: theme.textSecondary; font.pixelSize: 11; font.family: "monospace"
                                        text: root.formatTechLines(modelData.technical_details, String(modelData.measurements_tr || ("Kural: " + (modelData.rule_id || "—"))))
                                    }
                                }
                            }
                        }
                    }
                    SurfaceCard {
                        Layout.fillWidth: true
                        visible: root.historyFilter === "coverage" && root.domainCoverage.length > 0
                        implicitHeight: covList.implicitHeight + 20
                        ColumnLayout {
                            id: covList
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                            spacing: 8
                            Repeater {
                                model: root.domainCoverage
                                delegate: RowLayout {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    spacing: 10
                                    Rectangle { width: 8; height: 8; radius: 4; color: modelData.available ? theme.success : theme.info; Layout.alignment: Qt.AlignTop; Layout.topMargin: 4 }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 1
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Text { Layout.fillWidth: true; text: modelData.area || ""; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold }
                                            Text { text: modelData.status || ""; color: modelData.available ? theme.success : theme.info; font.pixelSize: 11 }
                                        }
                                        Text { Layout.fillWidth: true; text: modelData.detail || ""; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap }
                                    }
                                }
                            }
                        }
                    }
                    SurfaceCard {
                        objectName: "extendedCoverageCard"
                        Layout.fillWidth: true
                        visible: root.scope === "security" && root.historyFilter === "coverage" && ((root.extendedCoverage.categories || []).length > 0)
                        implicitHeight: extCovCol.implicitHeight + 24
                        ColumnLayout {
                            id: extCovCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                            spacing: 10
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    Layout.fillWidth: true
                                    text: "Genişletilmiş Güvenlik Kapsamı (Ek Yüzeyler)"
                                    color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                    textFormat: Text.PlainText
                                }
                                Text {
                                    visible: Boolean(root.extendedCoverage.checked_at_tr)
                                    text: "Son denetim: " + String(root.extendedCoverage.checked_at_tr || "")
                                    color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText
                                }
                            }
                            Flow {
                                Layout.fillWidth: true
                                spacing: 6
                                Repeater {
                                    model: [
                                        { key: "audited", label: "Denetlendi", cnt: Number((root.extendedCoverage.badge_counts || {}).audited || 0) },
                                        { key: "affected", label: "Açık kayıt", cnt: Number((root.extendedCoverage.badge_counts || {}).affected || 0) },
                                        { key: "outdated_unknown", label: "Yeni sürüm", cnt: Number((root.extendedCoverage.badge_counts || {}).outdated_unknown || 0) },
                                        { key: "unverified", label: "Doğrulanamadı", cnt: Number((root.extendedCoverage.badge_counts || {}).unverified || 0) }
                                    ]
                                    delegate: Rectangle {
                                        required property var modelData
                                        readonly property color bTone: root.extStatusColor(modelData.key)
                                        radius: 8; implicitHeight: 22; implicitWidth: bLbl.implicitWidth + 14
                                        color: Qt.rgba(bTone.r, bTone.g, bTone.b, 0.14)
                                        border.width: 1; border.color: Qt.rgba(bTone.r, bTone.g, bTone.b, 0.4)
                                        Text {
                                            id: bLbl; anchors.centerIn: parent
                                            text: modelData.label + ": " + modelData.cnt
                                            color: bTone; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }
                            Repeater {
                                model: root.extendedCoverage.categories || []
                                delegate: RowLayout {
                                    required property var modelData
                                    readonly property color rowTone: root.extStatusColor(modelData.status)
                                    Layout.fillWidth: true
                                    spacing: 10
                                    Rectangle { width: 8; height: 8; radius: 4; color: rowTone; Layout.alignment: Qt.AlignTop; Layout.topMargin: 5 }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 2
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text { Layout.fillWidth: true; text: modelData.title_tr || ""; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                            Rectangle {
                                                radius: 8; implicitHeight: 20; implicitWidth: stTxt.implicitWidth + 12
                                                color: Qt.rgba(rowTone.r, rowTone.g, rowTone.b, 0.14)
                                                border.width: 1; border.color: Qt.rgba(rowTone.r, rowTone.g, rowTone.b, 0.35)
                                                Text { id: stTxt; anchors.centerIn: parent; text: modelData.badge_tr || ""; color: rowTone; font.pixelSize: 10; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                            }
                                        }
                                        Text {
                                            visible: modelData.id === "python_deps" && Number(modelData.total_count || 0) > 0
                                            Layout.fillWidth: true
                                            text: Number(modelData.total_count || 0) + " Python paketinden "
                                                + Number(modelData.affected_count || 0) + "'i etkilendi ("
                                                + Number(modelData.clean_count || 0) + " tanesinde bilinen açık kaydı yok)."
                                            color: Number(modelData.affected_count || 0) > 0 ? theme.warning : theme.success
                                            font.pixelSize: 11; font.weight: Font.Medium; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text { Layout.fillWidth: true; text: modelData.note_tr || ""; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }
                    }
                    Item { Layout.preferredHeight: 6 }
                }
            }

            // ---- TAB 5: KARANTİNA YÖNETİMİ (Security only — 5-Question Plain View + Collapsible Technical Drawer) ----
            UiScrollView {
                id: quarScroll
                ColumnLayout {
                    width: quarScroll.availableWidth - 4
                    spacing: 10

                    SurfaceCard {
                        Layout.fillWidth: true
                        implicitHeight: qIntro.implicitHeight + 24
                        ColumnLayout {
                            id: qIntro
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                            spacing: 4
                            Text { text: "Karantina Kasası"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true
                                text: "Karantinaya alınan dosyalar silinmeden güvenli bir klasöre taşınır ve otomatik çalışmaları engellenir. Her öğeyi Yaver ile inceleyebilir, özgün konumuna geri yükleyebilir veya açık onay vererek kalıcı silebilirsiniz."
                                color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            text: "Aktif Karantina"
                            color: theme.text
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                        }
                        Text {
                            text: root.quarantineActiveItems.length > 0
                                ? ("(" + root.quarantineActiveItems.length + " dosya)")
                                : ""
                            color: theme.muted
                            font.pixelSize: 12
                            visible: text.length > 0
                        }
                        Item { Layout.fillWidth: true }
                    }

                    EmptyState {
                        objectName: "quarantineEmptyState"
                        Layout.fillWidth: true
                        visible: root.quarantineActiveItems.length === 0
                        glyph: "shield"
                        text: "Karantinada dosya bulunmuyor"
                    }

                    Repeater {
                        model: root.quarantineActiveItems
                        delegate: SurfaceCard {
                            id: qCard
                            required property var modelData
                            property bool evOpen: false
                            readonly property string qTier: "attention"
                            readonly property color qTone: theme.warning
                            objectName: "quarantineItem_" + (modelData.id || "")
                            Layout.fillWidth: true
                            implicitHeight: qCol.implicitHeight + 28
                            border.color: theme.border
                            ColumnLayout {
                                id: qCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                                spacing: 10
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.name || modelData.id || ""
                                        color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    Rectangle {
                                        radius: 8; implicitHeight: 22; implicitWidth: qStLbl.implicitWidth + 14
                                        color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.13)
                                        border.width: 1
                                        border.color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.36)
                                        Text {
                                            id: qStLbl
                                            anchors.centerIn: parent
                                            text: modelData.status_tr || "Karantinada"
                                            color: theme.warning
                                            font.pixelSize: 11; font.weight: Font.DemiBold
                                        }
                                    }
                                }

                                SimpleFindingBody {
                                    affectsSummary: String(modelData.reason_tr || "Şüpheli dosya yalıtıldı ve çalıştırılması engellendi.")
                                        + (modelData.isolation_tr ? " (" + modelData.isolation_tr + ")" : "")
                                    whatToDo: String(modelData.next_step_tr || "Dosyayı tanıyorsanız geri yükleyebilir, tanımıyorsanız Yaver ile inceleyip kalıcı silebilirsiniz.")
                                }

                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ActionButton {
                                        objectName: "restoreQuarantine_" + (modelData.id || "")
                                        compact: true; primary: true
                                        visible: Boolean(modelData.can_restore)
                                        enabled: visible && !backend.automation.busy
                                        text: "Geri yükle"
                                        onClicked: backend.automation.restoreQuarantineItem(modelData.id)
                                    }
                                    ActionButton {
                                        objectName: "investigateQuarantine_" + (modelData.id || "")
                                        compact: true; quiet: true
                                        enabled: !backend.automation.busy
                                        text: "Yaver ile incele"
                                        onClicked: backend.automation.investigateQuarantineItemWithYaver(modelData.id)
                                    }
                                    ActionButton {
                                        objectName: "deleteQuarantine_" + (modelData.id || "")
                                        compact: true; quiet: true; tone: "danger"
                                        visible: Boolean(modelData.can_delete)
                                        enabled: visible && !backend.automation.busy
                                        text: "Kalıcı sil"
                                        onClicked: {
                                            root.pendingDeleteQuarantine = modelData
                                            quarantineDeleteDialog.open()
                                        }
                                    }
                                }
                                ActionButton {
                                    compact: true; quiet: true
                                    text: qCard.evOpen ? "Teknik ayrıntılar ▴" : "Teknik ayrıntılar ▾"
                                    onClicked: qCard.evOpen = !qCard.evOpen
                                }
                                Rectangle {
                                    Layout.fillWidth: true
                                    visible: qCard.evOpen
                                    radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
                                    implicitHeight: qEvCol.implicitHeight + 16
                                    ColumnLayout {
                                        id: qEvCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                        spacing: 4
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Özgün konum: " + (modelData.original_path || "—")
                                                + "\nTarih: " + (modelData.quarantined_at_tr || "—")
                                                + (modelData.size_bytes ? " · Boyut: " + modelData.size_bytes + " bayt" : "")
                                                + (modelData.sha256 ? "\nSHA-256: " + String(modelData.sha256) : "")
                                            color: theme.muted; font.pixelSize: 11; font.family: "monospace"; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        TextEdit {
                                            id: qEvTxt
                                            Layout.fillWidth: true
                                            readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                                            color: theme.textSecondary; font.pixelSize: 11; font.family: "monospace"
                                            text: JSON.stringify(modelData.evidence || {}, null, 2)
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // ---- İşlem Geçmişi (Geri yüklenen / kaldırılan kayıtlar — kompakt görünüm) ----
                    ColumnLayout {
                        objectName: "quarantineHistorySection"
                        Layout.fillWidth: true
                        Layout.topMargin: 8
                        spacing: 6
                        visible: root.quarantineHistoryItems.length > 0

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                text: "İşlem Geçmişi"
                                color: theme.muted
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                            }
                            Text {
                                text: "(" + root.quarantineHistoryItems.length + " kayıt)"
                                color: theme.muted
                                font.pixelSize: 12
                            }
                            Item { Layout.fillWidth: true }
                        }

                        SurfaceCard {
                            Layout.fillWidth: true
                            implicitHeight: qHistCol.implicitHeight + 12
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: qHistCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 6 }
                                spacing: 0

                                Repeater {
                                    model: root.quarantineHistoryItems
                                    delegate: ColumnLayout {
                                        id: qHistRow
                                        required property var modelData
                                        required property int index
                                        property bool detailOpen: false
                                        readonly property string actionDateText: modelData.restored_at_tr
                                            || modelData.deleted_at_tr
                                            || modelData.quarantined_at_tr
                                            || "—"
                                        readonly property color badgeColor: modelData.status === "restored"
                                            ? theme.info : theme.muted
                                        objectName: "quarantineHistoryItem_" + (modelData.id || "")
                                        Layout.fillWidth: true
                                        spacing: 0

                                        Rectangle {
                                            Layout.fillWidth: true
                                            height: 1
                                            color: theme.borderSubtle
                                            visible: qHistRow.index > 0
                                        }

                                        RowLayout {
                                            Layout.fillWidth: true
                                            Layout.leftMargin: 8
                                            Layout.rightMargin: 6
                                            Layout.topMargin: 7
                                            Layout.bottomMargin: 7
                                            spacing: 8

                                            Text {
                                                Layout.fillWidth: true
                                                text: modelData.name || modelData.id || ""
                                                color: theme.textSecondary
                                                font.pixelSize: 12
                                                font.weight: Font.Medium
                                                elide: Text.ElideMiddle
                                                textFormat: Text.PlainText
                                            }
                                            Rectangle {
                                                radius: 6; implicitHeight: 20; implicitWidth: qHistStLbl.implicitWidth + 12
                                                color: modelData.status === "restored"
                                                    ? Qt.rgba(theme.info.r, theme.info.g, theme.info.b, 0.12)
                                                    : theme.surfaceAlt
                                                border.width: 1
                                                border.color: modelData.status === "restored"
                                                    ? Qt.rgba(theme.info.r, theme.info.g, theme.info.b, 0.30)
                                                    : theme.borderSubtle
                                                Text {
                                                    id: qHistStLbl
                                                    anchors.centerIn: parent
                                                    text: modelData.status_tr || (modelData.status === "restored" ? "Geri yüklendi" : (modelData.status === "deleted" ? "Kalıcı silindi" : "Kaldırıldı"))
                                                    color: qHistRow.badgeColor
                                                    font.pixelSize: 10; font.weight: Font.DemiBold
                                                }
                                            }
                                            Text {
                                                text: qHistRow.actionDateText
                                                color: theme.muted
                                                font.pixelSize: 11
                                                textFormat: Text.PlainText
                                            }
                                            ActionButton {
                                                objectName: "quarantineHistoryToggle_" + (modelData.id || "")
                                                compact: true; quiet: true
                                                text: qHistRow.detailOpen ? "Gizle ▴" : "Detay ▾"
                                                onClicked: qHistRow.detailOpen = !qHistRow.detailOpen
                                            }
                                        }

                                        Rectangle {
                                            Layout.fillWidth: true
                                            Layout.leftMargin: 8
                                            Layout.rightMargin: 8
                                            Layout.bottomMargin: 8
                                            visible: qHistRow.detailOpen
                                            radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
                                            implicitHeight: qHistDetCol.implicitHeight + 14
                                            ColumnLayout {
                                                id: qHistDetCol
                                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                                spacing: 6
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: (modelData.reason_tr ? modelData.reason_tr + "\n" : "")
                                                        + "Özgün konum: " + (modelData.original_path || "—")
                                                        + "\nKarantina tarihi: " + (modelData.quarantined_at_tr || "—")
                                                        + (modelData.restored_at_tr ? "\nGeri yüklendi: " + modelData.restored_at_tr : "")
                                                        + (modelData.deleted_at_tr ? "\nKalıcı silindi: " + modelData.deleted_at_tr : "")
                                                        + (modelData.size_bytes ? " · Boyut: " + modelData.size_bytes + " bayt" : "")
                                                        + (modelData.sha256 ? "\nSHA-256: " + String(modelData.sha256) : "")
                                                    color: theme.muted; font.pixelSize: 11; font.family: "monospace"; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                                }
                                                ActionButton {
                                                    objectName: "investigateQuarantine_" + (modelData.id || "")
                                                    compact: true; quiet: true
                                                    enabled: !backend.automation.busy
                                                    text: "Yaver ile incele"
                                                    onClicked: backend.automation.investigateQuarantineItemWithYaver(modelData.id)
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                    Item { Layout.preferredHeight: 6 }
                }
            }

            // ---- TAB 6: İZİN VERİLEN UYGULAMALAR (Security only, scoped & revocable) ----
            UiScrollView {
                id: permScroll
                ColumnLayout {
                    width: permScroll.availableWidth - 4
                    spacing: 10

                    SurfaceCard {
                        Layout.fillWidth: true
                        implicitHeight: pIntro.implicitHeight + 24
                        ColumnLayout {
                            id: pIntro
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                            spacing: 4
                            Text { text: "İzin Verilen Uygulamalar"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true
                                text: "İzinler yalnızca belirli uygulama ve erişim kapsamı için geçerlidir. Python, bash veya node gibi genel yorumlayıcılara asla toplu kalıcı izin verilmez. Buradan istediğiniz izni tek tıkla geri alabilirsiniz."
                                color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                            }
                        }
                    }

                    EmptyState {
                        objectName: "permissionsEmptyState"
                        Layout.fillWidth: true
                        visible: root.permissionsList.length === 0
                        glyph: "lock"
                        text: "Şu anda tanımlı kalıcı veya geçici uygulama izni bulunmuyor."
                    }

                    Repeater {
                        model: root.permissionsList
                        delegate: SurfaceCard {
                            required property var modelData
                            objectName: "permissionItem_" + (modelData.id || "")
                            Layout.fillWidth: true
                            implicitHeight: pCol.implicitHeight + 24
                            ColumnLayout {
                                id: pCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    LineIcon { width: 18; height: 18; kind: "lock"; ink: theme.accent }
                                    Text {
                                        Layout.fillWidth: true
                                        text: (modelData.app_name || "Uygulama") + " · " + (modelData.scope_tr || "")
                                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    ActionButton {
                                        objectName: "revokePerm_" + (modelData.id || "")
                                        compact: true; tone: "danger"
                                        text: "İzni geri al"
                                        onClicked: backend.automation.revokeGuardianPermission(modelData.id)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: "Tür: " + (modelData.grant_type_tr || "") + " · Verildi: " + (modelData.created_at_tr || "—")
                                        + " · Geçerlilik: " + (modelData.expires_at_tr || "Süresiz")
                                    color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap
                                }
                                Text {
                                    Layout.fillWidth: true
                                    visible: Boolean(modelData.reason_tr)
                                    text: String(modelData.reason_tr || "")
                                    color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap
                                }
                            }
                        }
                    }
                    Item { Layout.preferredHeight: 6 }
                }
            }
            // ---- TAB 7: TARAMA MERKEZİ (Security only) ----
            UiScrollView {
                id: scanTabScroll
                FolderDialog {
                    id: scanFolderDialog
                    title: "Taranacak klasörü seçin"
                    acceptLabel: "Seç"; rejectLabel: "Vazgeç"
                    onAccepted: customScanInput.text = backend.automation.localPathFromUrl(selectedFolder.toString())
                }
                FileDialog {
                    id: scanFileDialog
                    title: "Taranacak dosyayı seçin"
                    fileMode: FileDialog.OpenFile
                    acceptLabel: "Seç"; rejectLabel: "Vazgeç"
                    onAccepted: customScanInput.text = backend.automation.localPathFromUrl(selectedFile.toString())
                }
                ColumnLayout {
                    width: scanTabScroll.availableWidth - 4
                    spacing: 14
                    // Security Scan Center + Engine Telemetry + Progress/Cancel (Security scope only)
                    SurfaceCard {
                        objectName: "guardianScanCenterCard"
                        Layout.fillWidth: true
                        visible: root.scope === "security"
                        implicitHeight: scanCenterCol.implicitHeight + 28
                        ColumnLayout {
                            id: scanCenterCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                            spacing: 10
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 3
                                    Text { text: "Tarama"; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold }
                                    Text {
                                        objectName: "guardianEnginesSummaryText"
                                        Layout.fillWidth: true
                                        readonly property var sigs: root.enginesStatus.signatures || root.feedState.signatures || ({})
                                        readonly property int total: Number(sigs.total_signatures || sigs.malware_signatures || 0)
                                        text: (root.enginesStatus.active_engines_tr || "Yerleşik Muhafız")
                                            + (total > 0 ? " · " + root.fmtCount(total) + " imza" : "")
                                            + (root.feedState.last_success_tr && root.feedState.last_success_tr !== "—" ? " · güncellendi " + root.feedState.last_success_tr : " · imzalar henüz indirilmedi")
                                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap
                                    }
                                    Text {
                                        objectName: "guardianScanPrivacyNote"
                                        Layout.fillWidth: true
                                        text: "Parola kasaları, SSH/GPG anahtarları ve tarayıcı parola/çerez dosyaları gizlilik için taranmaz; bu dosyalara erişim Gizlilik ve Parola Koruması ile izlenir."
                                        color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap
                                    }
                                }
                                Flow {
                                    spacing: 8
                                    ActionButton {
                                        objectName: "guardianQuickScanBtn"
                                        compact: true; primary: true
                                        enabled: !backend.automation.busy
                                        text: "Hızlı Tarama"
                                        onClicked: backend.automation.runMalwareScan("quick", "")
                                    }
                                    ActionButton {
                                        objectName: "guardianFullScanBtn"
                                        compact: true
                                        enabled: !backend.automation.busy
                                        text: "Tam Tarama"
                                        onClicked: backend.automation.runMalwareScan("full", "")
                                    }
                                    ActionButton {
                                        objectName: "guardianScheduleScanBtn"
                                        compact: true; quiet: true
                                        enabled: !backend.automation.busy
                                        text: "Günlük Zamanla"
                                        onClicked: backend.automation.scheduleGuardianScan("daily", "21:00")
                                    }
                                    ActionButton {
                                        objectName: "guardianStopScanBtn"
                                        compact: true; tone: "danger"
                                        visible: Boolean(root.scanProgress.running)
                                        text: "Taramayı durdur"
                                        onClicked: backend.automation.stopMalwareScan()
                                    }
                                }
                            }
                            // Live Scan Progress Bar (visible during active scan)
                            ColumnLayout {
                                objectName: "guardianScanProgressBox"
                                Layout.fillWidth: true
                                visible: Boolean(root.scanProgress.running)
                                spacing: 4
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        Layout.fillWidth: true
                                        text: "Taranıyor: " + (root.scanProgress.current || "…")
                                        color: theme.textSecondary; font.pixelSize: 11; elide: Text.ElideMiddle
                                    }
                                    Text {
                                        text: String(root.scanProgress.scanned || 0) + (root.scanProgress.total > 0 ? " / " + root.scanProgress.total : " dosya")
                                        color: theme.accent; font.pixelSize: 11; font.weight: Font.DemiBold
                                    }
                                }
                                UiProgress {
                                    Layout.fillWidth: true
                                    from: 0; to: Math.max(1, Number(root.scanProgress.total || 1))
                                    value: Number(root.scanProgress.scanned || 0)
                                    indeterminate: Number(root.scanProgress.total || 0) === 0
                                }
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                SettingInput {
                                    id: customScanInput
                                    objectName: "guardianCustomScanPath"
                                    Layout.fillWidth: true
                                    placeholderText: "Özel tarama: dosya veya klasör seçin ya da yol yazın"
                                }
                                ActionButton {
                                    objectName: "guardianPickFolderBtn"
                                    compact: true
                                    enabled: !backend.automation.busy
                                    text: "Klasör seç…"
                                    onClicked: scanFolderDialog.open()
                                }
                                ActionButton {
                                    objectName: "guardianPickFileBtn"
                                    compact: true
                                    enabled: !backend.automation.busy
                                    text: "Dosya seç…"
                                    onClicked: scanFileDialog.open()
                                }
                                ActionButton {
                                    objectName: "guardianCustomScanBtn"
                                    compact: true
                                    enabled: !backend.automation.busy && customScanInput.text.trim().length > 0
                                    text: "Tara"
                                    onClicked: backend.automation.runMalwareScan("custom", customScanInput.text.trim())
                                }
                            }
                        }
                    }

                    // Last scan result: coverage and findings
                    SurfaceCard {
                        objectName: "guardianScanResultCard"
                        Layout.fillWidth: true
                        visible: !root.scanProgress.running && Boolean(root.lastFileScan.scanned_at_tr)
                        implicitHeight: scanResCol.implicitHeight + 28
                        ColumnLayout {
                            id: scanResCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                            spacing: 8
                            readonly property int hits: Number(root.lastFileScan.confirmed_count || 0) + Number(root.lastFileScan.suspected_count || 0)
                            RowLayout {
                                spacing: 10
                                LineIcon {
                                    width: 22; height: 22
                                    kind: (scanResCol.hits > 0 || root.lastFileScan.cancelled) ? "alert" : "check"
                                    ink: Number(root.lastFileScan.confirmed_count || 0) > 0 ? theme.danger
                                        : (scanResCol.hits > 0 ? theme.warning : (root.lastFileScan.cancelled ? theme.muted : theme.success))
                                }
                                Text {
                                    objectName: "guardianScanResultTitle"
                                    text: root.lastFileScan.cancelled ? "Tarama durduruldu"
                                        : (scanResCol.hits > 0 ? (scanResCol.hits + " bulgu") : "Tehdit bulunamadı")
                                    color: theme.text; font.pixelSize: 17; font.weight: Font.DemiBold
                                }
                            }
                            Text {
                                objectName: "guardianScanCoverageText"
                                Layout.fillWidth: true
                                text: String(root.lastFileScan.mode_tr || "") + " · " + String(root.lastFileScan.scanned_files || 0)
                                    + (root.lastFileScan.cancelled ? " / " + String(root.lastFileScan.total_files || 0) : "") + " dosya · "
                                    + Math.round(Number(root.lastFileScan.duration_ms || 0) / 1000) + " sn · " + String(root.lastFileScan.scanned_at_tr || "")
                                color: theme.textSecondary; font.pixelSize: 13; wrapMode: Text.WordWrap
                            }
                            Text {
                                Layout.fillWidth: true
                                visible: Boolean(root.lastFileScan.limit_reached)
                                text: "Dosya sınırına ulaşıldı; kalan dosyalar için Özel tarama kullanın."
                                color: theme.warning; font.pixelSize: 12; wrapMode: Text.WordWrap
                            }
                            Text {
                                Layout.fillWidth: true
                                visible: Number(root.lastFileScan.skipped_credential_stores || 0) > 0
                                text: "Parola ve anahtar depoları gizlilik için taranmadı (şifreli içerik; Muhafız bunları ayrıca gerçek zamanlı korur)."
                                color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                            }
                            Repeater {
                                model: root.lastFileScan.findings || []
                                delegate: Text {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    text: "• " + String(modelData.title_tr || "") + (modelData.path ? "  —  " + modelData.path : "")
                                    color: modelData.finding_class === "confirmed" ? theme.danger : theme.warning
                                    font.pixelSize: 12; elide: Text.ElideMiddle
                                }
                            }
                            ActionButton {
                                visible: scanResCol.hits > 0
                                compact: true
                                text: "Tehditleri incele"
                                onClicked: root.tab = 2
                            }
                        }
                    }
                    Item { Layout.preferredHeight: 6 }
                }
            }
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
        onOpened: { expanded = false; detailScroll.contentY = 0 }
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        glyph: root.selectedCard ? String(root.selectedCard.icon || "shield") : "shield"
        tone: root.selectedCard && root.selectedCard.status === "critical" ? "error"
            : (root.selectedCard && (root.selectedCard.status === "attention" || root.selectedCard.status === "partial") ? "warning" : "")
        title: root.selectedCard ? String(root.selectedCard.title || "Ayrıntılar") : "Ayrıntılar"
        onClosed: root.selectedCardId = ""

        ColumnLayout {
            width: parent.width
            spacing: 12

            // Minimalist compact status strip (replaces oversized hero banner)
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Rectangle {
                    radius: 8; implicitHeight: 24; implicitWidth: dlgStRow.implicitWidth + 16
                    color: Qt.rgba(cardDetailDialog.ink.r, cardDetailDialog.ink.g, cardDetailDialog.ink.b, 0.13)
                    border.width: 1; border.color: Qt.rgba(cardDetailDialog.ink.r, cardDetailDialog.ink.g, cardDetailDialog.ink.b, 0.35)
                    Row {
                        id: dlgStRow; anchors.centerIn: parent; spacing: 6
                        Rectangle { width: 7; height: 7; radius: 4; anchors.verticalCenter: parent.verticalCenter; color: cardDetailDialog.ink }
                        Text {
                            text: String(cardDetailDialog.dataCard.status_tr || "—")
                            color: cardDetailDialog.ink; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: String(cardDetailDialog.dataCard.subtitle || "")
                    color: theme.textSecondary; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                }
            }

            Flickable {
                id: detailScroll
                Layout.fillWidth: true
                Layout.preferredHeight: Math.min(Math.max(160, root.height - 190), dlgBody.implicitHeight + 12)
                contentWidth: width
                contentHeight: dlgBody.implicitHeight
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                ColumnLayout {
                    id: dlgBody
                    width: parent.width - 10
                    spacing: 12

                    // Active issues scoped to this card (always structured with 5 questions)
                    Repeater {
                        model: root.cardIssues(root.selectedCard)
                        delegate: IssueCard { required property var modelData; issue: modelData }
                    }

                    // ==== 1. THERMAL: 2x2 Component Cards (CPU, GPU, SSD, RAM) + Junction/Fan/Power + Optional Real History ====
                    ColumnLayout {
                        visible: cardDetailDialog.viewKind === "thermal"
                        Layout.fillWidth: true
                        spacing: 10

                        GridLayout {
                            Layout.fillWidth: true
                            columns: width >= 460 ? 2 : 1
                            columnSpacing: 10; rowSpacing: 10
                            Repeater {
                                model: cardDetailDialog.viewData.tiles || []
                                delegate: Rectangle {
                                    required property var modelData
                                    readonly property color tInk: root.statusColor(modelData.status)
                                    Layout.fillWidth: true; Layout.preferredWidth: 1
                                    implicitHeight: thmTileCol.implicitHeight + 24
                                    radius: 12; color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: (modelData.status === "critical" || modelData.status === "attention")
                                        ? Qt.rgba(tInk.r, tInk.g, tInk.b, 0.45) : theme.borderSubtle
                                    ColumnLayout {
                                        id: thmTileCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                        spacing: 6
                                        RowLayout {
                                            Layout.fillWidth: true; spacing: 8
                                            LineIcon { width: 16; height: 16; kind: modelData.icon || "thermometer"; ink: tInk }
                                            Text { Layout.fillWidth: true; text: modelData.name || ""; color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                                            Text { text: modelData.status_tr || ""; color: tInk; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        }
                                        Text {
                                            text: modelData.value || "—"
                                            color: theme.text; font.pixelSize: 24; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }
                        }

                        // Supplementary GPU Junction, Fan RPM, GPU Power rows
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: thmExtraCol.implicitHeight + 20
                            radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: thmExtraCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                spacing: 6
                                Repeater {
                                    model: cardDetailDialog.viewData.extra_rows || []
                                    delegate: RowLayout {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        Text { Layout.fillWidth: true; text: modelData.label || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                        Text { text: modelData.value || "—"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }

                        // Optional real historical temperature graph (ONLY shown if >= 2 real persisted samples exist)
                        RowLayout {
                            visible: (cardDetailDialog.viewData.history_cpu || []).length >= 2 || (cardDetailDialog.viewData.history_gpu || []).length >= 2
                            Layout.fillWidth: true
                            spacing: 10
                            ColumnLayout {
                                visible: (cardDetailDialog.viewData.history_cpu || []).length >= 2
                                Layout.fillWidth: true; spacing: 4
                                Text { text: "İşlemci sıcaklık geçmişi (°C)"; color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                MetricSparkline { Layout.fillWidth: true; implicitHeight: 46; samples: cardDetailDialog.viewData.history_cpu || []; strokeColor: theme.accent }
                            }
                            ColumnLayout {
                                visible: (cardDetailDialog.viewData.history_gpu || []).length >= 2
                                Layout.fillWidth: true; spacing: 4
                                Text { text: "GPU sıcaklık geçmişi (°C)"; color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                MetricSparkline { Layout.fillWidth: true; implicitHeight: 46; samples: cardDetailDialog.viewData.history_gpu || []; strokeColor: theme.info }
                            }
                        }
                    }

                    // ==== 2. STABILITY: Clean metric rows + Active vs Resolved Crashes + Yaver Log Analysis ====
                    ColumnLayout {
                        visible: cardDetailDialog.viewKind === "stability"
                        Layout.fillWidth: true
                        spacing: 10

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: stabRowsCol.implicitHeight + 20
                            radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: stabRowsCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                spacing: 7
                                Repeater {
                                    model: cardDetailDialog.viewData.rows || []
                                    delegate: RowLayout {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        Text { Layout.fillWidth: true; text: modelData.label || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                        Text { text: modelData.value || "—"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }

                        ColumnLayout {
                            visible: (cardDetailDialog.viewData.active_events || []).length > 0
                            Layout.fillWidth: true; spacing: 6
                            Text { text: "Aktif çökme olayları"; color: theme.warning; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                            Repeater {
                                model: cardDetailDialog.viewData.active_events || []
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true; implicitHeight: evRowCol.implicitHeight + 16
                                    radius: 10; color: theme.surface; border.width: 1; border.color: theme.border
                                    ColumnLayout {
                                        id: evRowCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                        spacing: 3
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Text { Layout.fillWidth: true; text: modelData.app || "Bilinmeyen uygulama"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                            Text { text: (modelData.time_tr || "—") + " · " + (modelData.status_tr || "Aktif"); color: theme.warning; font.pixelSize: 11; textFormat: Text.PlainText }
                                        }
                                        Text { Layout.fillWidth: true; text: modelData.reason || "Neden bilinmiyor"; color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }

                        ColumnLayout {
                            visible: (cardDetailDialog.viewData.resolved_events || []).length > 0
                            Layout.fillWidth: true; spacing: 6
                            Text { text: "Geçmişte çözülmüş olaylar"; color: theme.muted; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                            Repeater {
                                model: cardDetailDialog.viewData.resolved_events || []
                                delegate: RowLayout {
                                    required property var modelData
                                    Layout.fillWidth: true; spacing: 8
                                    Text { text: "• " + (modelData.app || ""); color: theme.textSecondary; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                    Text { Layout.fillWidth: true; text: modelData.reason || "Çözüldü"; color: theme.muted; font.pixelSize: 11; elide: Text.ElideRight; textFormat: Text.PlainText }
                                    Text { text: modelData.time_tr || ""; color: theme.subtle; font.pixelSize: 10; textFormat: Text.PlainText }
                                }
                            }
                        }
                    }

                    // ==== 3. STORAGE: Disk info + Single Fullness Bar + Separated SSD Wear vs SMART ====
                    ColumnLayout {
                        visible: cardDetailDialog.viewKind === "storage"
                        Layout.fillWidth: true
                        spacing: 10

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: stoMainCol.implicitHeight + 24
                            radius: 12; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: stoMainCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    LineIcon { width: 18; height: 18; kind: "disk"; ink: cardDetailDialog.ink }
                                    Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.disk_name || "Ana Disk"; color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold; elide: Text.ElideRight; textFormat: Text.PlainText }
                                    Text { text: cardDetailDialog.viewData.capacity_tr || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                }
                                // Single meaningful usage bar ONLY for disk fullness
                                ColumnLayout {
                                    visible: typeof cardDetailDialog.viewData.disk_percent === "number"
                                    Layout.fillWidth: true; spacing: 4
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.used_free_tr || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                        Text {
                                            readonly property real pct: Number(cardDetailDialog.viewData.disk_percent || 0)
                                            text: "%" + pct.toFixed(1)
                                            color: pct >= 90 ? theme.danger : (pct >= 80 ? theme.warning : theme.text)
                                            font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                        }
                                    }
                                    Rectangle {
                                        Layout.fillWidth: true; implicitHeight: 8; radius: 4; color: theme.border
                                        Rectangle {
                                            readonly property real pct: Math.max(0, Math.min(100, Number(cardDetailDialog.viewData.disk_percent || 0)))
                                            height: parent.height; radius: 4
                                            width: parent.width * (pct / 100.0)
                                            color: pct >= 90 ? theme.danger : (pct >= 80 ? theme.warning : theme.accent)
                                        }
                                    }
                                }
                                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.borderSubtle }
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.status_label_tr || "SMART sağlık durumu"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                    Text { text: cardDetailDialog.viewData.smart_status_tr || "—"; color: cardDetailDialog.ink; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: "Disk sıcaklığı"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                    Text { text: cardDetailDialog.viewData.temp_tr || "Ölçülemedi"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                }
                                RowLayout {
                                    visible: cardDetailDialog.viewData.wear_label_tr !== ""
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.wear_label_tr || "Aşınma sayacı"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                    Text { Layout.maximumWidth: 380; horizontalAlignment: Text.AlignRight; wrapMode: Text.WordWrap; text: cardDetailDialog.viewData.wear_tr || "Ölçülemedi"; color: theme.text; font.pixelSize: 12; textFormat: Text.PlainText }
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.spare_label_tr || "Medya hatası / Yedek blok"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                    Text { text: (cardDetailDialog.viewData.media_errors_tr ? cardDetailDialog.viewData.media_errors_tr + " · " : "") + (cardDetailDialog.viewData.spare_tr || "—"); color: theme.text; font.pixelSize: 12; textFormat: Text.PlainText }
                                }
                            }
                        }
                    }

                    // ==== 4. PERFORMANCE: CPU/GPU/RAM/Disk Compact Tiles + Top Apps + Real History ====
                    ColumnLayout {
                        visible: cardDetailDialog.viewKind === "performance"
                        Layout.fillWidth: true
                        spacing: 10

                        GridLayout {
                            Layout.fillWidth: true
                            columns: width >= 460 ? 4 : 2
                            columnSpacing: 8; rowSpacing: 8
                            Repeater {
                                model: cardDetailDialog.viewData.metrics || []
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true; Layout.preferredWidth: 1
                                    implicitHeight: perfTileCol.implicitHeight + 20
                                    radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: perfTileCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 4
                                        RowLayout {
                                            spacing: 6
                                            LineIcon { width: 14; height: 14; kind: modelData.icon || "gauge"; ink: theme.accent }
                                            Text { text: modelData.name || ""; color: theme.textSecondary; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        }
                                        Text { text: modelData.value || "—"; color: theme.text; font.pixelSize: 20; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { text: modelData.sub || ""; color: theme.muted; font.pixelSize: 10; elide: Text.ElideRight; Layout.fillWidth: true; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }

                        RowLayout {
                            visible: (cardDetailDialog.viewData.history_cpu || []).length >= 2 || (cardDetailDialog.viewData.history_ram || []).length >= 2
                            Layout.fillWidth: true; spacing: 10
                            ColumnLayout {
                                visible: (cardDetailDialog.viewData.history_cpu || []).length >= 2
                                Layout.fillWidth: true; spacing: 4
                                Text { text: "İşlemci kullanım geçmişi (%)"; color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                MetricSparkline { Layout.fillWidth: true; implicitHeight: 44; samples: cardDetailDialog.viewData.history_cpu || []; strokeColor: theme.accent }
                            }
                            ColumnLayout {
                                visible: (cardDetailDialog.viewData.history_ram || []).length >= 2
                                Layout.fillWidth: true; spacing: 4
                                Text { text: "Bellek kullanım geçmişi (%)"; color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                MetricSparkline { Layout.fillWidth: true; implicitHeight: 44; samples: cardDetailDialog.viewData.history_ram || []; strokeColor: theme.info }
                            }
                        }

                        Rectangle {
                            visible: (cardDetailDialog.viewData.top_processes || []).length > 0
                            Layout.fillWidth: true; implicitHeight: topProcCol.implicitHeight + 20
                            radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: topProcCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 6
                                Text { text: "En fazla kaynak kullanan uygulamalar"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                Repeater {
                                    model: cardDetailDialog.viewData.top_processes || []
                                    delegate: RowLayout {
                                        required property var modelData
                                        Layout.fillWidth: true; spacing: 8
                                        Text { Layout.fillWidth: true; text: modelData.name || ""; color: theme.textSecondary; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText }
                                        Text { visible: Number(modelData.cpu_pct || 0) > 0; text: "CPU %" + Number(modelData.cpu_pct || 0).toFixed(1); color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                        Text { Layout.preferredWidth: 82; horizontalAlignment: Text.AlignRight; text: Number(modelData.ram_mib || 0).toFixed(0) + " MiB"; color: theme.text; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }
                    }

                    // ==== 5. REALTIME PROTECTION: Plain Summary + 4 Module Rows + 3 Plain Numeric Summary Tiles ====
                    ColumnLayout {
                        visible: cardDetailDialog.viewKind === "realtime"
                        Layout.fillWidth: true
                        spacing: 10

                        Rectangle {
                            Layout.fillWidth: true; implicitHeight: rtIntroCol.implicitHeight + 16
                            radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: rtIntroCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                spacing: 3
                                Text {
                                    Layout.fillWidth: true
                                    text: "Gerçek zamanlı koruma nasıl çalışır?"
                                    color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: "Parola kasalarınıza, sistem başlangıç dosyalarına ve isteğe bağlı anlık antivirüs açıksa yeni indirilen dosyalara erişimleri izler. Parola veya kişisel dosya içeriği asla okunmaz."
                                    color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true; implicitHeight: rtModCol.implicitHeight + 20
                            radius: 12; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: rtModCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                spacing: 8
                                Repeater {
                                    model: cardDetailDialog.viewData.modules || []
                                    delegate: RowLayout {
                                        required property var modelData
                                        readonly property color mInk: modelData.status === "ok" ? theme.success : (modelData.status === "partial" ? theme.warning : theme.muted)
                                        Layout.fillWidth: true; spacing: 10
                                        LineIcon { width: 16; height: 16; kind: modelData.icon || "shield"; ink: mInk }
                                        ColumnLayout {
                                            Layout.fillWidth: true; spacing: 2
                                            Text { text: modelData.name || ""; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                            Text { Layout.fillWidth: true; text: modelData.note || ""; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                        }
                                        Rectangle {
                                            radius: 7; implicitHeight: 22; implicitWidth: rtPillTxt.implicitWidth + 14
                                            color: Qt.rgba(mInk.r, mInk.g, mInk.b, 0.13)
                                            border.width: 1; border.color: Qt.rgba(mInk.r, mInk.g, mInk.b, 0.35)
                                            Text { id: rtPillTxt; anchors.centerIn: parent; text: modelData.status_tr || ""; color: mInk; font.pixelSize: 10; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        }
                                    }
                                }
                            }
                        }

                        GridLayout {
                            Layout.fillWidth: true; columns: 3; columnSpacing: 8
                            Repeater {
                                model: cardDetailDialog.viewData.counters || []
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: rtCntCol.implicitHeight + 18
                                    radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: rtCntCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                        spacing: 3
                                        Text { text: modelData.label || ""; color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                        Text { text: modelData.value || "0"; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }
                    }

                    // ==== 6. PRIVACY & PASSWORD PROTECTION: Monitored Vaults & Browser Profiles (Plain Turkish) ====
                    ColumnLayout {
                        visible: cardDetailDialog.viewKind === "privacy"
                        Layout.fillWidth: true
                        spacing: 10

                        Rectangle {
                            Layout.fillWidth: true; implicitHeight: privListCol.implicitHeight + 20
                            radius: 12; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: privListCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                spacing: 8
                                Text {
                                    text: "İzlenen parola ve anahtar depoları (" + Number(cardDetailDialog.viewData.vault_count || 0) + ")"
                                    color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                }
                                Repeater {
                                    model: cardDetailDialog.viewData.vaults || []
                                    delegate: RowLayout {
                                        required property var modelData
                                        Layout.fillWidth: true; spacing: 8
                                        LineIcon { width: 14; height: 14; kind: "lock"; ink: theme.success }
                                        Text { Layout.fillWidth: true; text: modelData.label_tr || modelData.tag || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                        Text { text: "İzleniyor"; color: theme.success; font.pixelSize: 11; textFormat: Text.PlainText }
                                    }
                                }
                                Text {
                                    visible: (cardDetailDialog.viewData.vaults || []).length === 0
                                    text: "KWallet, SSH, GnuPG ve sistem anahtarlığı dizinleri otomatik izlenir."
                                    color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.borderSubtle }
                                Text {
                                    text: "İzlenen tarayıcı profilleri (" + Number(cardDetailDialog.viewData.browser_count || 0) + ")"
                                    color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                }
                                Repeater {
                                    model: cardDetailDialog.viewData.browsers || []
                                    delegate: RowLayout {
                                        required property var modelData
                                        Layout.fillWidth: true; spacing: 8
                                        LineIcon { width: 14; height: 14; kind: "globe"; ink: theme.info }
                                        Text { Layout.fillWidth: true; text: (modelData.label_tr || modelData.tag || "") + (modelData.profile ? " · " + modelData.profile : ""); color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                        Text { text: "İzleniyor"; color: theme.success; font.pixelSize: 11; textFormat: Text.PlainText }
                                    }
                                }
                                Text {
                                    visible: (cardDetailDialog.viewData.browsers || []).length === 0
                                    text: "Kurulu Brave, Firefox ve Chromium profilleri otomatik izlenir."
                                    color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true; implicitHeight: privNoteCol.implicitHeight + 18
                            radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: privNoteCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                spacing: 4
                                Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.monitoring_note || "Parola ve çerez içeriği hiçbir koşulda okunmaz; yalnızca hangi uygulamanın eriştiği izlenir."; color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                Text { Layout.fillWidth: true; visible: Boolean(cardDetailDialog.viewData.identity_mode); text: cardDetailDialog.viewData.identity_mode || ""; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            }
                        }
                    }

                    // ==== 7. NETWORK SECURITY: Plain Explanation + Open Ports with Collapsible Technical Details ====
                    ColumnLayout {
                        visible: cardDetailDialog.viewKind === "network"
                        Layout.fillWidth: true
                        spacing: 10

                        Rectangle {
                            Layout.fillWidth: true; implicitHeight: netIntroTxt.implicitHeight + 16
                            radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                            Text {
                                id: netIntroTxt
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                text: "Yerel dinleyiciler bilgisayarınızın olağan çalışmasıdır ve tehdit sayılmaz. Kırmızı renk yalnızca doğrulanmış şüpheli bağlantılarda, amber renk ise incelenmesi gereken kayıtlarda kullanılır."
                                color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true; implicitHeight: netCol.implicitHeight + 20
                            radius: 12; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: netCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: "Ağ bağlantıları ve açık portlar"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    Text { text: "Toplam yerel dinleyici: " + Number(cardDetailDialog.viewData.total_listeners || 0); color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                }
                                Text {
                                    visible: (cardDetailDialog.viewData.ports || []).length === 0
                                    text: "Dışa açık dinleyen bağlantı noktası yok. Yerel bağlantılar normaldir."
                                    color: theme.success; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                Repeater {
                                    model: cardDetailDialog.viewData.ports || []
                                    delegate: Rectangle {
                                        id: portCard
                                        required property var modelData
                                        property bool techOpen: false
                                        readonly property string pTier: modelData.status === "critical" ? "critical" : (modelData.status === "attention" ? "attention" : "clean")
                                        readonly property color pInk: root.tierColor(portCard.pTier)
                                        Layout.fillWidth: true
                                        implicitHeight: pRowCol.implicitHeight + 14
                                        radius: 9
                                        color: theme.surface
                                        border.width: 1
                                        border.color: portCard.pTier === "critical" ? theme.dangerBorder : theme.borderSubtle
                                        ColumnLayout {
                                            id: pRowCol
                                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 7 }
                                            spacing: 6
                                            RowLayout {
                                                Layout.fillWidth: true; spacing: 8
                                                Rectangle { width: 7; height: 7; radius: 4; color: portCard.pInk }
                                                Text { Layout.fillWidth: true; text: (modelData.app || "Bilinmeyen uygulama") + " — " + (modelData.status_tr || ""); color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; elide: Text.ElideRight; textFormat: Text.PlainText }
                                                Rectangle {
                                                    radius: 7; implicitHeight: 20; implicitWidth: pStTxt.implicitWidth + 10
                                                    color: Qt.rgba(portCard.pInk.r, portCard.pInk.g, portCard.pInk.b, 0.14)
                                                    border.width: 1; border.color: Qt.rgba(portCard.pInk.r, portCard.pInk.g, portCard.pInk.b, 0.38)
                                                    Text { id: pStTxt; anchors.centerIn: parent; text: root.tierLabel(portCard.pTier); color: portCard.pInk; font.pixelSize: 10; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                                }
                                            }
                                            SimpleFindingBody {
                                                visible: portCard.pTier !== "clean"
                                                affectsSummary: String(modelData.scope || "").indexOf("Dışa") >= 0
                                                    ? ("«" + (modelData.app || "Bir uygulama") + "» aynı ağdaki diğer cihazlardan erişilebilen bir bağlantı noktası dinliyor.")
                                                    : ("«" + (modelData.app || "Bir uygulama") + "» yalnızca bu bilgisayar içinden erişilebilen bir bağlantı noktası dinliyor.")
                                                whatToDo: "Bu uygulamayı kendiniz başlattıysanız sorun yoktur; tanımıyorsanız Yaver ile inceleyin."
                                            }
                                            ActionButton {
                                                compact: true; quiet: true
                                                text: portCard.techOpen ? "Teknik ayrıntılar ▴" : "Teknik ayrıntılar ▾"
                                                onClicked: portCard.techOpen = !portCard.techOpen
                                            }
                                            Text {
                                                visible: portCard.techOpen
                                                Layout.fillWidth: true
                                                text: "Port: " + String(modelData.port || "—") + " · Kapsam: " + String(modelData.scope || "—") + " · Uygulama: " + String(modelData.app || "—")
                                                color: theme.muted; font.pixelSize: 11; font.family: "monospace"; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // ==== 8. VULNERABILITIES: 5-Question Active vs Standby Kernel (Amber) + Python 1/79 + Unverified (Neutral/Blue) ====
                    ColumnLayout {
                        id: vulnSection
                        objectName: "guardianVulnerabilitiesView"
                        visible: cardDetailDialog.viewKind === "vulnerabilities"
                        Layout.fillWidth: true
                        spacing: 12
                        readonly property var pyDeps: root.findPythonDeps(cardDetailDialog.viewData.extended_coverage) || root.pythonDepsSummary
                        readonly property int pyTotal: pyDeps ? Number(pyDeps.total_count || pyDeps.count || 0) : 0
                        readonly property int pyAffected: pyDeps ? Number(pyDeps.affected_count || 0) : 0
                        readonly property int pyClean: pyDeps ? Number(pyDeps.clean_count !== undefined ? pyDeps.clean_count : Math.max(0, pyTotal - pyAffected)) : 0
                        readonly property var pyItems: pyDeps ? (pyDeps.items_preview || []) : []
                        readonly property var standbyList: cardDetailDialog.viewData.standby_kernel_vulnerabilities || []
                        readonly property var needsReviewList: {
                            var raw = cardDetailDialog.viewData.needs_review || []
                            var out = []
                            for (var i = 0; i < raw.length; i++) {
                                if (raw[i] && String(raw[i].impact_scope || "") !== "standby_kernel") out.push(raw[i])
                            }
                            return out
                        }
                        readonly property string activeKernelStr: {
                            var pkg = String(cardDetailDialog.viewData.running_kernel_package || "")
                            var rel = String(cardDetailDialog.viewData.running_kernel_release || "")
                            if (pkg && rel) return pkg + " (" + rel + ")"
                            return pkg || rel || root.runningKernelText()
                        }

                        // Active running kernel banner (clearly distinguishes running kernel from standby LTS kernel)
                        Rectangle {
                            objectName: "guardianRunningKernelBanner"
                            visible: vulnSection.activeKernelStr !== ""
                            Layout.fillWidth: true; implicitHeight: rkRow.implicitHeight + 14
                            radius: 10; color: theme.surfaceAlt
                            border.width: 1; border.color: Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.35)
                            RowLayout {
                                id: rkRow
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 7 }
                                spacing: 8
                                Rectangle { width: 8; height: 8; radius: 4; color: theme.success }
                                Text {
                                    Layout.fillWidth: true
                                    text: "Şu an çalışan aktif çekirdek: " + vulnSection.activeKernelStr
                                    color: theme.text; font.pixelSize: 12; font.weight: Font.Medium
                                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                        }

                        // Summary tiles: Tracked (clean/neutral) + Unverified (neutral/blue) + Python (clean/amber)
                        GridLayout {
                            Layout.fillWidth: true
                            columns: vulnSection.pyTotal > 0 ? 3 : 2
                            columnSpacing: 10; rowSpacing: 8
                            Rectangle {
                                Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: vTrkCol.implicitHeight + 18
                                radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                                ColumnLayout {
                                    id: vTrkCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                    spacing: 3
                                    Text { text: "Denetlenen sistem paketi"; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Text { text: cardDetailDialog.viewData.tracked_count !== null && cardDetailDialog.viewData.tracked_count !== undefined ? String(cardDetailDialog.viewData.tracked_count) : "Ölçülemedi"; color: theme.text; font.pixelSize: 19; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                }
                            }
                            Rectangle {
                                Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: vUntCol.implicitHeight + 18
                                radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                                ColumnLayout {
                                    id: vUntCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                    spacing: 3
                                    Text { Layout.fillWidth: true; text: "Doğrulanamayan paket"; color: theme.muted; font.pixelSize: 11; elide: Text.ElideRight; textFormat: Text.PlainText }
                                    Text { text: cardDetailDialog.viewData.untracked_count !== null && cardDetailDialog.viewData.untracked_count !== undefined ? String(cardDetailDialog.viewData.untracked_count) : "—"; color: theme.textSecondary; font.pixelSize: 19; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                }
                            }
                            Rectangle {
                                visible: vulnSection.pyTotal > 0
                                Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: vPyCol.implicitHeight + 18
                                radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                                ColumnLayout {
                                    id: vPyCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                    spacing: 3
                                    Text { text: "Python bağımlılıkları"; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Text {
                                        objectName: "guardianPythonDepsSummaryValue"
                                        text: vulnSection.pyAffected > 0
                                            ? (vulnSection.pyAffected + " / " + vulnSection.pyTotal + " etkilendi")
                                            : (vulnSection.pyTotal + " / " + vulnSection.pyTotal + " temiz")
                                        color: vulnSection.pyAffected > 0 ? theme.warning : theme.success
                                        font.pixelSize: 17; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                    }
                                    Text {
                                        text: vulnSection.pyClean + " paket temiz"
                                        color: theme.success; font.pixelSize: 10; textFormat: Text.PlainText
                                    }
                                }
                            }
                        }

                        // 1) Active system verified vulnerabilities
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                text: "Doğrulanmış Güvenlik Açıkları (Aktif Sistem)"
                                color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText
                            }
                            Rectangle {
                                visible: (cardDetailDialog.viewData.matched || []).length === 0
                                Layout.fillWidth: true; implicitHeight: noMatchTxt.implicitHeight + 16
                                radius: 10; color: theme.surface; border.width: 1; border.color: Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.35)
                                Text {
                                    id: noMatchTxt; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                    text: "Aktif sistem paketlerinde bilinen güvenlik açığı bulunamadı."
                                    color: theme.success; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                            Repeater {
                                model: cardDetailDialog.viewData.matched || []
                                delegate: VulnerabilityPlainCard {
                                    required property var modelData
                                    itemData: modelData
                                }
                            }
                        }

                        // 2) Python dependencies split (e.g. 79 paketten 1'i etkilendi, 78'inde bilinen açık yok)
                        ColumnLayout {
                            objectName: "guardianPythonDepsSection"
                            visible: vulnSection.pyTotal > 0
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                objectName: "guardianPythonDepsHeader"
                                Layout.fillWidth: true
                                text: "Python Bağımlılıkları: " + vulnSection.pyTotal + " paketten " + vulnSection.pyAffected + "'i etkilendi (" + vulnSection.pyClean + " tanesinde bilinen açık kaydı yok)"
                                color: vulnSection.pyAffected > 0 ? theme.warning : theme.success
                                font.pixelSize: 13; font.weight: Font.DemiBold
                                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            Repeater {
                                model: vulnSection.pyItems
                                delegate: VulnerabilityPlainCard {
                                    required property var modelData
                                    readonly property var sc: (modelData && modelData.simple_card) ? modelData.simple_card : ({})
                                    readonly property string pName: String(modelData.pacman_package || modelData.name || "Python paketi")
                                    readonly property bool hasFix: Boolean(modelData.fix_available)
                                    subtitleTag: "Python paketi"
                                    forcedTier: String(sc.severity_tier || (String(modelData.severity || "").toLowerCase() === "critical" ? "critical" : "attention"))
                                    itemData: ({
                                        card_key: String(sc.card_key || ("python:" + String(modelData.name || ""))),
                                        short_title: String(sc.short_title || modelData.short_title || ((modelData.name || pName) + " — Python güvenlik açığı")),
                                        severity_label: String(sc.severity_label || modelData.severity_label || ""),
                                        severity_tier: String(sc.severity_tier || modelData.severity_tier || (String(modelData.severity || "").toLowerCase() === "critical" ? "critical" : "attention")),
                                        verification_status: String(sc.verification_status || modelData.verification_status || "verified_affected"),
                                        verification_label_tr: String(sc.verification_label_tr || modelData.verification_label_tr || "Doğrulanmış açık"),
                                        package: String(modelData.name || ""),
                                        pacman_package: String(modelData.pacman_package || ""),
                                        managed_by: String(modelData.managed_by || "pacman"),
                                        installed: String(modelData.version || ""),
                                        fixed: String(modelData.fixed_version || ""),
                                        fix_available: hasFix,
                                        upstream_fix_commit: String(modelData.upstream_fix_commit || ""),
                                        cve_aliases: modelData.cve_aliases || [],
                                        issues: modelData.issues || [],
                                        source: "OSV PyPI",
                                        plain_what: String(modelData.plain_what || ("Python bağımlılığı «" + String(modelData.name || pName) + "» için doğrulanmış güvenlik kaydı bulundu.")),
                                        plain_affects_me: String(modelData.plain_affects_me || sc.affects_summary_tr || ("Bu paket bilgisayarında kurulu. Güvenlik kaydı mevcut" + (hasFix ? " ve düzeltme yayımlanmış." : " ancak henüz doğrulanmış bir düzeltme yayımlanmamış."))).replace(/`/g, ""),
                                        plain_risk: String(modelData.plain_risk || modelData.plain_severity || sc.severity_label || ""),
                                        urgency_reason_tr: String(sc.urgency_reason_tr || modelData.urgency_reason_tr || ""),
                                        affects_summary_tr: String(sc.affects_summary_tr || modelData.affects_summary_tr || modelData.plain_affects_me || ("Bu paket bilgisayarında kurulu. Güvenlik kaydı mevcut" + (hasFix ? " ve düzeltme yayımlanmış." : " ancak henüz doğrulanmış bir düzeltme yayımlanmamış."))).replace(/`/g, ""),
                                        what_to_do_tr: String(sc.what_to_do_tr || modelData.what_to_do_tr || modelData.plain_how_to_fix || modelData.remediation_tr || (String(modelData.managed_by || "") === "pacman"
                                            ? "Şimdilik güncellemeyi bekle. Muhafız düzeltme yayımlandığında sana haber verecek."
                                            : (pName + " paketini sanal ortamda güvenli sürüme güncelleyin."))).replace(/`/g, ""),
                                        primary_action: String(sc.primary_action || modelData.primary_action || (hasFix ? "update" : (modelData.upstream_fix_commit ? "follow_fix" : "wait_security_update"))),
                                        primary_action_short_tr: String(sc.primary_action_short_tr || modelData.primary_action_short_tr || ""),
                                        primary_action_label_tr: String(sc.primary_action_label_tr || modelData.primary_action_label_tr || (hasFix ? "Güncellemeyi önizle" : "Güncellemeyi takip et")),
                                        recommended_action: String(sc.recommended_action || (hasFix ? "update_system" : "wait_security_update")),
                                        removal_impact: sc.removal_impact || modelData.removal_impact || null,
                                        simple_card: sc
                                    })
                                }
                            }
                        }

                        // 3) Standby kernel vulnerabilities (ALWAYS AMBER — NEVER RED!)
                        ColumnLayout {
                            objectName: "guardianStandbyKernelSection"
                            visible: vulnSection.standbyList.length > 0
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                Layout.fillWidth: true
                                text: "Çalışmayan Yedek Çekirdek Kayıtları (Şu an aktif değil)"
                                color: theme.warning; font.pixelSize: 13; font.weight: Font.DemiBold
                                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Bu kayıtlar şu an bilgisayarınızda çalışmayan yedek çekirdeğe (ör. LTS) aittir; yalnızca açılışta bu çekirdeği seçerseniz etkili olur."
                                color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            Repeater {
                                model: vulnSection.standbyList
                                delegate: VulnerabilityPlainCard {
                                    required property var modelData
                                    forcedTier: "attention"
                                    subtitleTag: "Yedek çekirdek · Aktif değil"
                                    itemData: modelData
                                }
                            }
                        }

                        // 4) Needs review / uncertain CVE records (AMBER)
                        ColumnLayout {
                            objectName: "guardianNeedsReviewVulnsSection"
                            visible: vulnSection.needsReviewList.length > 0
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                Layout.fillWidth: true
                                text: "İncelenmesi Gereken Kayıtlar (Kesinleşmemiş)"
                                color: theme.warning; font.pixelSize: 13; font.weight: Font.DemiBold
                                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            Repeater {
                                model: vulnSection.needsReviewList
                                delegate: VulnerabilityPlainCard {
                                    required property var modelData
                                    forcedTier: "attention"
                                    subtitleTag: "İncelenmeli"
                                    itemData: modelData
                                }
                            }
                        }

                        // 5) Unverified / Out-of-scope packages honest boundary note (NEUTRAL)
                        Rectangle {
                            visible: Boolean(cardDetailDialog.viewData.partial_note)
                            Layout.fillWidth: true; implicitHeight: vPartCol.implicitHeight + 16
                            radius: 10; color: theme.surface; border.width: 1; border.color: theme.border
                            ColumnLayout {
                                id: vPartCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                spacing: 4
                                Text {
                                    text: "Doğrulanamayan Paketler ve Kapsam Sınırı"
                                    color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: cardDetailDialog.viewData.partial_note || ""
                                    color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                        }

                        Rectangle {
                            visible: Boolean(cardDetailDialog.viewData.extended_coverage && (cardDetailDialog.viewData.extended_coverage.categories || []).length > 0)
                            Layout.fillWidth: true
                            implicitHeight: dlgExtCol.implicitHeight + 18
                            radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: dlgExtCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                spacing: 6
                                Text {
                                    text: "Ek Güvenlik Kapsamı (Python, AUR, Flatpak, AppImage, Yerel Araçlar)"
                                    color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                }
                                Repeater {
                                    model: (cardDetailDialog.viewData.extended_coverage && cardDetailDialog.viewData.extended_coverage.categories) || []
                                    delegate: RowLayout {
                                        required property var modelData
                                        readonly property color cTone: root.extStatusColor(modelData.status)
                                        Layout.fillWidth: true; spacing: 8
                                        Rectangle { width: 7; height: 7; radius: 4; color: cTone }
                                        Text { Layout.fillWidth: true; text: modelData.title_tr || ""; color: theme.textSecondary; font.pixelSize: 11; textFormat: Text.PlainText }
                                        Text { text: modelData.badge_tr || ""; color: cTone; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }
                    }

                    // ==== 9. GENERIC COMPACT ROWS (Hardware Errors, Services, Suspicious Apps, Integrity) ====
                    Rectangle {
                        visible: cardDetailDialog.viewKind === "rows"
                        Layout.fillWidth: true
                        implicitHeight: genRowsCol.implicitHeight + 20
                        radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                        ColumnLayout {
                            id: genRowsCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                            spacing: 7
                            Repeater {
                                model: (cardDetailDialog.viewData.rows && cardDetailDialog.viewData.rows.length)
                                    ? cardDetailDialog.viewData.rows
                                    : (cardDetailDialog.dataCard.details || []).slice(0, 4)
                                delegate: RowLayout {
                                    required property var modelData
                                    Layout.fillWidth: true; spacing: 10
                                    Text { Layout.fillWidth: true; text: modelData.label || ""; color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Text { Layout.maximumWidth: 360; horizontalAlignment: Text.AlignRight; text: modelData.value || "—"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                }
                            }
                        }
                    }

                    // ==== COLLAPSIBLE TECHNICAL DETAILS (Thresholds, raw telemetry, sensor limits) ====
                    ActionButton {
                        objectName: "guardianTechnicalToggle"
                        quiet: true
                        text: cardDetailDialog.expanded ? "Teknik ayrıntıları gizle  ▴" : "Teknik ayrıntıları göster  ▾"
                        onClicked: cardDetailDialog.expanded = !cardDetailDialog.expanded
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        visible: cardDetailDialog.expanded
                        implicitHeight: techCol.implicitHeight + 20
                        radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                        ColumnLayout {
                            id: techCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                            spacing: 6
                            Text {
                                Layout.fillWidth: true
                                visible: Boolean(cardDetailDialog.dataCard.summary_tr)
                                text: cardDetailDialog.dataCard.summary_tr || ""
                                color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.Wrap; textFormat: Text.PlainText
                            }
                            Repeater {
                                model: cardDetailDialog.dataCard.details || []
                                delegate: RowLayout {
                                    required property var modelData
                                    Layout.fillWidth: true; spacing: 10
                                    Text { Layout.preferredWidth: 195; text: modelData.label || ""; color: theme.muted; font.pixelSize: 11; wrapMode: Text.Wrap; textFormat: Text.PlainText }
                                    Text { Layout.fillWidth: true; text: modelData.value || ""; color: theme.text; font.pixelSize: 12; wrapMode: Text.Wrap; textFormat: Text.PlainText }
                                }
                            }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        visible: root.selectedCard && root.selectedCard.id === "suspicious_apps" && Boolean((backend.automation.guardianSecurityInvestigation || ({})).summary)
                        radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
                        implicitHeight: invDlgTxt.implicitHeight + 16
                        TextEdit {
                            id: invDlgTxt
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                            readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                            color: theme.textSecondary; font.pixelSize: 11
                            text: String((backend.automation.guardianSecurityInvestigation || ({})).summary || "")
                        }
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "guardianCardDetailAction"
                    compact: true; primary: true
                    visible: Boolean(root.selectedCard && root.selectedCard.action_label)
                    enabled: !backend.automation.busy
                    text: root.selectedCard ? (root.selectedCard.action_label || "") : ""
                    onClicked: if (root.selectedCard) root.runCardAction(root.selectedCard.action_key)
                }
                ActionButton {
                    objectName: "guardianCardInvestigateBtn"
                    compact: true
                    visible: Boolean(cardDetailDialog.viewData.investigate_card_id)
                    enabled: !backend.automation.busy
                    text: "Yaver ile incele"
                    onClicked: {
                        var cid = String(cardDetailDialog.viewData.investigate_card_id || "")
                        cardDetailDialog.close()
                        if (cid) backend.automation.investigateGuardianCardWithYaver(cid)
                    }
                }
                ActionButton {
                    objectName: "guardianCardOpenSettingsBtn"
                    compact: true; quiet: true
                    visible: cardDetailDialog.viewKind === "realtime" || cardDetailDialog.viewKind === "privacy"
                    text: "Koruma Ayarları"
                    onClicked: {
                        cardDetailDialog.close()
                        root.tab = 3
                    }
                }
                Item { Layout.fillWidth: true }
                ActionButton {
                    objectName: "guardianCardDetailClose"
                    compact: true; quiet: true
                    text: "Kapat"
                    onClicked: cardDetailDialog.close()
                }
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
