"""2026-12-20: Muhafiz UI (HealthSecurityPage.qml) offscreen QQmlComponent/QQmlApplicationEngine
dogrulama testleri:
- 6 blokluk ana ozet (malware_status, verified_vulnerabilities, needs_review, unverified_packages,
  pending_security_updates, recommended_safe_actions)
- 5 soruluk sade kartlar + varsayilan kapali acilir teknik cekmece
- Aktif cekirdek vs calismayan yedek LTS cekirdek (her zaman amber, asla kirmizi degil)
- Python 79 paketten 1'i etkilendi (78'i temiz) — orjson / python-orjson ayrımı
- Siki renk disiplini ve hem obsidian hem sandstone temalarinda 0 hata / 0 uyari
- Yeni 'Yaver ile incele' slotlari ve mevcut objectName/aksiyon baglamalarinin korunmasi.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
UI_DIR = REPO_ROOT / "src" / "yaver_linux" / "ui"


class HealthSecurityPageUiDec20Tests(unittest.TestCase):
    def test_qml_component_loads_cleanly_in_obsidian_and_sandstone_with_rich_guardian_data(self) -> None:
        script = f"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["YAVER_DESKTOP_SIDE_EFFECTS"] = "0"

from pathlib import Path
from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow

warnings = []
def handler(mode, ctx, msg):
    if any(k in msg for k in ("ReferenceError", "TypeError", "Error", "Unable to assign", "Binding loop", "Cannot read property", "Cannot read properties")):
        warnings.append(str(msg))
qInstallMessageHandler(handler)

app = QGuiApplication(sys.argv)
ui_dir = Path({str(UI_DIR)!r})

# 1) Direct QQmlComponent syntax/load check
comp_engine = QQmlEngine()
comp_engine.addImportPath(str(ui_dir))
comp = QQmlComponent(comp_engine, QUrl.fromLocalFile(str(ui_dir / "HealthSecurityPage.qml")))
assert comp.status() == QQmlComponent.Status.Ready, f"QQmlComponent error: {{comp.errorString()}}"

# 2) Rich realistic fake automation backend covering all Dec 20 Priority-2 data contracts
class FakeAutomation(QObject):
    guardianChanged = Signal()
    busyChanged = Signal()
    statusChanged = Signal()

    def __init__(self):
        super().__init__()
        self.calls = []

    @Property(bool, notify=busyChanged)
    def busy(self):
        return False

    @Property(str, notify=statusChanged)
    def statusMessage(self):
        return ""

    @Property(bool, notify=guardianChanged)
    def guardianEnabled(self):
        return True

    @Property(bool, notify=guardianChanged)
    def guardianRealtimeEnabled(self):
        return True

    @Property(bool, notify=guardianChanged)
    def guardianAntivirusRealtimeEnabled(self):
        return True

    @Property(bool, notify=guardianChanged)
    def guardianSpokenCritical(self):
        return False

    @Property(bool, notify=guardianChanged)
    def guardianSecurityUpdating(self):
        return False

    @Property(bool, notify=guardianChanged)
    def guardianAccessBusy(self):
        return False

    @Property("QVariantMap", notify=guardianChanged)
    def guardianFeedState(self):
        return {{
            "last_security_update_tr": "20.12.2026 21:15",
            "last_success_tr": "20.12.2026 20:00 TSİ",
            "auto_update_enabled": True,
            "yara_forge_enabled": True,
            "engine_auto_update_enabled": True,
            "has_previous_backup": True,
            "abuse_ch_key_configured": False,
            "history": [
                {{"at_tr": "20.12.2026 21:15", "status": "ok", "detail": "Arch, CISA KEV ve YARA-Forge güncellendi."}},
            ],
            "signatures": {{"total_signatures": 84210}},
        }}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianSecurityUpdateProgress(self):
        return {{"status": "idle", "running": False}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianEnginesStatus(self):
        return {{"active_engines_tr": "Yerleşik Muhafız + YARA-X", "signatures": {{"total_signatures": 84210}}}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianDaemonStatus(self):
        return {{"active": True, "enabled": True, "label_tr": "Arka plan koruması etkin."}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianRealtimeStatus(self):
        return {{"active": True}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastFileScan(self):
        return {{
            "scanned_at_tr": "20.12.2026 20:40",
            "mode_tr": "Hızlı Tarama",
            "scanned_files": 412,
            "duration_ms": 2300,
            "confirmed_count": 0,
            "suspected_count": 0,
            "findings": [],
        }}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianScanProgress(self):
        return {{"running": False, "scanned": 0, "total": 0, "current": ""}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianThresholds(self):
        return {{"cpu_temp_warn_c": 85, "gpu_edge_warn_c": 85, "disk_used_pct_warn": 85, "ram_avail_pct_warn": 12}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianQuickScanSchedule(self):
        return {{"enabled": True, "frequency": "daily", "hour": 13}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianFullScanSchedule(self):
        return {{"enabled": True, "frequency": "weekly", "weekday": 6, "hour": 21}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianDeferredScanStatus(self):
        return {{}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianAccessMonitor(self):
        return {{"installed": True, "label_tr": "Çekirdek koruması etkin."}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianSecurityInvestigation(self):
        return {{}}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastRemediation(self):
        return {{}}

    @Property("QVariantList", notify=guardianChanged)
    def guardianRuleMetrics(self):
        return [{{"key": "cpu_temp", "label": "İşlemci sıcaklığı", "unit": "°C"}}]

    @Property("QVariantList", notify=guardianChanged)
    def guardianCustomRules(self):
        return []

    @Property("QVariantList", notify=guardianChanged)
    def guardianPermissions(self):
        return [
            {{
                "id": "perm-1",
                "app_name": "Brave",
                "scope_tr": "Tarayıcı profili",
                "grant_type_tr": "Kalıcı",
                "created_at_tr": "20.12.2026 19:00",
                "expires_at_tr": "Süresiz",
                "reason_tr": "Kullanıcı onayıyla verildi.",
            }}
        ]

    @Property("QVariantList", notify=guardianChanged)
    def guardianQuarantineItems(self):
        return [
            {{
                "id": "q-1",
                "name": "supheli-ornek.sh",
                "status": "quarantined",
                "status_tr": "Karantinada",
                "reason_tr": "İndirilen dosya şüpheli imza eşleşmesi nedeniyle yalıtıldı.",
                "original_path": "~/Downloads/supheli-ornek.sh",
                "isolation_tr": "Çalıştırma izni kaldırıldı ve kasaya taşındı",
                "next_step_tr": "Dosyayı tanımıyorsanız kalıcı silebilirsiniz.",
                "quarantined_at_tr": "20.12.2026 20:10",
                "size_bytes": 1024,
                "sha256": "deadbeef1234567890abcdef",
                "can_restore": True,
                "can_delete": True,
                "evidence": {{"rule": "yara_sample", "sha256": "deadbeef1234567890abcdef"}},
            }}
        ]

    @Property("QVariantList", notify=guardianChanged)
    def guardianHistory(self):
        return [
            {{
                "id": "log-1",
                "rule_id": "realtime_password_access",
                "created_tr": "20.12.2026 19:50",
                "title_tr": "Parola kasasına erişim kaydı",
                "plain_what": "Bir uygulama parola kasası klasörünü listeledi.",
                "measurements_tr": "PID 41200 ~/test",
            }}
        ]

    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesAcknowledged(self):
        return []

    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesResolved(self):
        return []

    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesActive(self):
        return [
            {{
                "key": "sec-issue-1",
                "domain": "security",
                "rule_id": "realtime_password_access",
                "status": "active",
                "status_tr": "Aktif",
                "severity": "high",
                "severity_tr": "Yüksek",
                "severity_tier": "attention",
                "threat_badge_tr": "Şüpheli olay",
                "title_tr": "Beklenmeyen parola kasası erişimi",
                "actor_name": "yedek-araci",
                "first_seen_tr": "20.12.2026 20:05",
                "last_seen_tr": "20.12.2026 20:06",
                "occurrences": 2,
                "plain_what": "Beklenmeyen bir uygulama KWallet klasörüne erişti.",
                "plain_affects_me": "Kesin değil — işlemi siz başlattıysanız zararsız olabilir.",
                "plain_severity": "İncelenmeli — kesin zararlı kanıtlanmadı.",
                "plain_how_to_fix": "Tanıyorsanız izin verin, tanımıyorsanız Yaver ile inceleyin.",
                "plain_fix_available": "Evet — izin verebilir veya Yaver ile inceleyebilirsiniz.",
                "technical_details": {{
                    "package": "yedek-araci",
                    "path_masked": "~/.local/share/kwalletd/kdewallet.kwl",
                    "pid": 48211,
                    "sha256": "abc123def456",
                    "identifiers": ["RULE-PW-01"],
                    "source_db": "Yaver Muhafız",
                    "summary_text": "PID 48211 fanotify erisimi",
                }},
                "can_allow_once": True,
                "can_allow_always": True,
                "can_block": False,
                "can_quarantine": False,
                "can_investigate_jarvis": True,
                "can_remediate_health": False,
            }},
            {{
                "key": "sec-issue-2",
                "domain": "security",
                "rule_id": "arch_pkg_vulnerabilities",
                "status": "active",
                "status_tr": "Aktif",
                "severity": "critical",
                "severity_tr": "Kritik",
                "severity_tier": "critical",
                "threat_badge_tr": "Doğrulanmış açık",
                "title_tr": "Doğrulanmış paket güvenlik açığı",
                "component": "openssl",
                "first_seen_tr": "20.12.2026 20:10",
                "last_seen_tr": "20.12.2026 20:10",
                "occurrences": 1,
                "plain_what": "Aktif sistemdeki bir pakette doğrulanmış güvenlik açığı eşleşti.",
                "plain_affects_me": "Evet — kurulu sürüm etkilenen aralıkta.",
                "plain_severity": "Kritik — en kısa sürede onaylı sistem güncellemesi önerilir.",
                "plain_how_to_fix": "Root modunda onaylı tam sistem güncellemesi yapın.",
                "plain_fix_available": "Evet — güncel paket sürümü yayınlandı.",
                "technical_details": {{
                    "package": "openssl",
                    "installed_version": "3.3.1-1",
                    "fixed_version": "3.3.2-1",
                    "identifiers": ["CVE-2026-9999", "AVG-9999"],
                    "source_db": "Arch Security Tracker",
                }},
                "can_investigate_jarvis": True,
            }},
        ]

    @Property("QVariantMap", notify=guardianChanged)
    def guardianExtendedCoverage(self):
        return {{
            "available": True,
            "checked_at_tr": "20.12.2026 21:10",
            "badge_counts": {{"audited": 1, "affected": 1, "outdated_unknown": 0, "unverified": 2}},
            "python_deps": {{
                "total_count": 79,
                "clean_count": 78,
                "affected_count": 1,
                "items_preview": [
                    {{
                        "name": "orjson",
                        "version": "3.10.12",
                        "managed_by": "pacman",
                        "pacman_package": "python-orjson",
                        "fix_available": False,
                        "fixed_version": "",
                        "cve_aliases": ["CVE-2026-12345", "PYSEC-2026-1"],
                        "upstream_fix_commit": "abcdef1234567890",
                        "remediation_tr": "python-orjson sistem paketi pacman ile yönetiliyor; pip ile üzerine yazmayın, resmi paket güncellemesini bekleyin.",
                    }}
                ],
            }},
            "categories": [
                {{
                    "id": "python_deps",
                    "title_tr": "Python ve .venv bağımlılıkları",
                    "status": "affected",
                    "badge_tr": "Açık kayıt",
                    "total_count": 79,
                    "clean_count": 78,
                    "affected_count": 1,
                    "note_tr": "79 Python paketinden 1'i (python-orjson) etkilendi; 78'i temiz.",
                    "items_preview": [
                        {{
                            "name": "orjson",
                            "version": "3.10.12",
                            "managed_by": "pacman",
                            "pacman_package": "python-orjson",
                            "fix_available": False,
                            "fixed_version": "",
                            "cve_aliases": ["CVE-2026-12345", "PYSEC-2026-1"],
                            "upstream_fix_commit": "abcdef1234567890",
                            "remediation_tr": "python-orjson sistem paketi pacman ile yönetiliyor; pip ile üzerine yazmayın.",
                        }}
                    ],
                }},
                {{
                    "id": "aur_pkgs",
                    "title_tr": "AUR ve özel paketler",
                    "status": "unverified",
                    "badge_tr": "Doğrulanamadı",
                    "count": 14,
                    "note_tr": "14 özel paket otomatik doğrulanamadı.",
                }},
            ],
        }}

    @Property("QVariantList", notify=guardianChanged)
    def guardianSixBlocks(self):
        return [
            {{
                "id": "malware_status",
                "title_tr": "Zararlı Yazılım Durumu",
                "tier": "clean",
                "count": 0,
                "headline_tr": "Aktif zararlı yazılım bulgusu yok",
                "detail_tr": "Son dosya taraması temiz; karantinada 1 öğe yalıtılmış durumda.",
                "items_preview": [],
            }},
            {{
                "id": "verified_vulnerabilities",
                "title_tr": "Doğrulanmış Açıklar",
                "tier": "attention",
                "count": 1,
                "headline_tr": "1 doğrulanmış güvenlik açığı kaydı",
                "detail_tr": "79 Python paketinden 1'i (python-orjson; 78 temiz)",
                "items_preview": [
                    {{"package": "python-orjson", "plain_what": "Python bağımlılığı python-orjson için 1 kayıt bulundu.", "severity_tier": "attention"}},
                ],
            }},
            {{
                "id": "needs_review",
                "title_tr": "İncelenmesi Gereken Kayıtlar",
                "tier": "attention",
                "count": 2,
                "headline_tr": "2 kayıt ek inceleme bekliyor",
                "detail_tr": "1 yedek çekirdek (linux-lts; şu an aktif çalışmıyor) · 1 belirsiz güvenlik olayı",
                "items_preview": [
                    {{"kind": "standby_kernel", "title_tr": "linux-lts (6.6.65-1) — yedek çekirdek"}},
                    {{"kind": "event", "title_tr": "Beklenmeyen parola kasası erişimi", "key": "sec-issue-1"}},
                ],
            }},
            {{
                "id": "unverified_packages",
                "title_tr": "Doğrulanamayan Paketler",
                "tier": "unverified",
                "count": 14,
                "headline_tr": "14 paket otomatik doğrulanamadı",
                "detail_tr": "CachyOS özel ve AUR paketleri güvenli ilan edilmez; üretici duyurularından doğrulanmalıdır.",
                "items_preview": [{{"name": "linux-cachyos"}}, {{"name": "cachyos-settings"}}],
            }},
            {{
                "id": "pending_security_updates",
                "title_tr": "Bekleyen Güvenlik Güncellemeleri",
                "tier": "attention",
                "count": 1,
                "headline_tr": "1 doğrulanmış güvenlik güncellemesi bekliyor",
                "detail_tr": "Onaylı tam sistem güncellemesiyle uygulanabilir.",
                "items_preview": [{{"name": "openssl", "old_version": "3.3.1-1", "new_version": "3.3.2-1", "classification": "confirmed_security_fix"}}],
            }},
            {{
                "id": "recommended_safe_actions",
                "title_tr": "Önerilen Güvenli İşlemler",
                "tier": "attention",
                "count": 2,
                "headline_tr": "Belirsiz güvenlik olaylarını Yaver ile inceleyin",
                "detail_tr": "2 önerilen güvenli adım hazır.",
                "items_preview": [
                    {{"id": "investigate_events", "label_tr": "Belirsiz güvenlik olaylarını Yaver ile salt-okunur incele"}},
                    {{"id": "review_standby_kernel", "label_tr": "Yedek LTS çekirdeği bir sonraki güncellemede yükselt (acil değil)"}},
                ],
            }},
        ]

    @Property("QVariantMap", notify=guardianChanged)
    def guardianDashboardSummary(self):
        return {{
            "schema": 1,
            "updated_at_tr": "20.12.2026 21:15",
            "overall_tier": "attention",
            "overall_label_tr": "İncelenmesi gereken kayıtlar var",
            "running_kernel": {{"package": "linux-cachyos", "release": "6.12.6-2-cachyos"}},
            "blocks": self.guardianSixBlocks,
        }}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianReportManifest(self):
        return {{
            "report_generated_at": "20.12.2026 21:15",
            "available_sections": ["overview", "vulnerabilities", "python_deps", "unverified_packages"],
            "counts": {{"active_issues": 2, "standby_kernel": 1}},
            "hint_tr": "Her bloktaki 'Yaver ile incele' düğmesi güncel raporu tam bağlamıyla sohbete taşır.",
        }}

    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastScan(self):
        ext = self.guardianExtendedCoverage
        return {{
            "scanned_at": "2026-12-20T21:15:00Z",
            "scanned_at_tr": "20.12.2026 21:15",
            "health": {{"state": "ok"}},
            "security": {{"state": "attention"}},
            "coverage": [
                {{"domain": "security", "area": "Arch güvenlik takipçisi", "available": True, "status": "Etkin", "detail": "Çekirdek paketler denetleniyor."}},
                {{"domain": "security", "area": "CachyOS / AUR özel paketler", "available": False, "status": "Kapsam dışı", "detail": "Doğrulanamayan paketler ayrıca listelenir."}},
            ],
            "extended_coverage": ext,
            "dashboard_summary": self.guardianDashboardSummary,
            "report_manifest": self.guardianReportManifest,
            "security_cards": [
                {{"id": "realtime", "title": "Gerçek Zamanlı Koruma", "icon": "radar", "status": "ok", "status_tr": "Etkin", "headline": "Etkin", "subtitle": "Anlık koruma açık", "view": {{"kind": "realtime", "modules": [{{"name": "Parola kasası izleme", "note": "KWallet ve SSH korunuyor", "status": "ok", "status_tr": "Etkin", "icon": "lock"}}], "counters": [{{"label": "İzlenen klasör", "value": "12"}}, {{"label": "Uyarı", "value": "1"}}, {{"label": "Karantina", "value": "1"}}], "investigate_card_id": "realtime"}}}},
                {{"id": "privacy", "title": "Gizlilik ve Parola Koruması", "icon": "lock", "status": "ok", "status_tr": "Korunuyor", "headline": "Korunuyor", "subtitle": "İçerik okunmaz", "view": {{"kind": "privacy", "vault_count": 3, "vaults": [{{"label_tr": "KWallet"}}], "browser_count": 1, "browsers": [{{"label_tr": "Brave", "profile": "Default"}}], "investigate_card_id": "privacy"}}}},
                {{"id": "suspicious_apps", "title": "Şüpheli Uygulamalar", "icon": "app_scan", "status": "ok", "status_tr": "Temiz", "headline": "0 şüpheli", "subtitle": "Çalışan uygulamalar temiz", "view": {{"kind": "rows", "rows": [{{"label": "Durum", "value": "Temiz"}}], "investigate_card_id": "suspicious_apps"}}}},
                {{"id": "network", "title": "Ağ Güvenliği", "icon": "network", "status": "attention", "status_tr": "İncelenmeli", "headline": "1 port", "subtitle": "Ağ dinleyicileri", "view": {{"kind": "network", "total_listeners": 5, "ports": [{{"port": "8080", "app": "yerel-sunucu", "scope": "Dışa açık (0.0.0.0/::)", "status": "attention", "status_tr": "İnceleme gerekli"}}], "investigate_card_id": "network"}}}},
                {{"id": "integrity", "title": "Sistem Bütünlüğü", "icon": "file_shield", "status": "ok", "status_tr": "Normal", "headline": "Normal", "subtitle": "Başlangıç öğeleri normal", "view": {{"kind": "rows", "rows": [{{"label": "Başlangıç öğeleri", "value": "Normal"}}], "investigate_card_id": "integrity"}}}},
                {{
                    "id": "vulnerabilities",
                    "title": "Güvenlik Açıkları",
                    "icon": "bug_shield",
                    "status": "attention",
                    "status_tr": "İncelenmeli",
                    "headline": "1 Python · 1 yedek çekirdek",
                    "subtitle": "Aktif çekirdek: linux-cachyos",
                    "view": {{
                        "kind": "vulnerabilities",
                        "tracked_count": 912,
                        "untracked_count": 14,
                        "running_kernel_package": "linux-cachyos",
                        "running_kernel_release": "6.12.6-2-cachyos",
                        "partial_note": "14 paket (CachyOS özel/AUR) Arch güvenlik takipçisinin kapsamı dışındadır; güvenli ilan edilmez.",
                        "matched": [],
                        "standby_kernel_vulnerabilities": [
                            {{
                                "package": "linux-lts",
                                "installed": "6.6.65-1",
                                "impact_scope": "standby_kernel",
                                "is_running_kernel": False,
                                "running_kernel_package": "linux-cachyos",
                                "running_kernel_release": "6.12.6-2-cachyos",
                                "severity_tier": "critical",
                                "plain_what": "Yedek çekirdek paketi «linux-lts» (6.6.65-1) için 2 güvenlik kaydı bulunuyor.",
                                "plain_affects_me": "Şu an hayır — bilgisayarınız şu anda linux-cachyos çekirdeği ile çalışıyor.",
                                "plain_severity": "Düşük öncelik — yedek çekirdek aktif değil.",
                                "plain_how_to_fix": "Bir sonraki onaylı sistem güncellemesinde linux-lts paketini yükseltin.",
                                "plain_fix_available": "Evet — 6.6.67-1 sürümüyle düzeltme mevcut.",
                                "technical_details": {{
                                    "package": "linux-lts",
                                    "impact_scope": "standby_kernel",
                                    "installed_version": "6.6.65-1",
                                    "fixed_version": "6.6.67-1",
                                    "identifiers": ["CVE-2026-0001", "CVE-2026-0002"],
                                    "source_db": "Arch Security Tracker",
                                }},
                            }}
                        ],
                        "needs_review": [
                            {{
                                "package": "sample-lib",
                                "installed": "1.2.0",
                                "severity_tier": "attention",
                                "plain_what": "«sample-lib» için güvenlik kaydının kapsamı kesinleşmedi.",
                                "plain_affects_me": "Henüz kesin değil — incelenmesi gerekiyor.",
                                "plain_severity": "İncelenmeli — orta öncelik.",
                                "plain_how_to_fix": "Üretici notlarını Yaver ile doğrulayın.",
                                "plain_fix_available": "Henüz kesinleşmedi.",
                            }}
                        ],
                        "extended_coverage": ext,
                        "investigate_card_id": "vulnerabilities",
                    }},
                }},
            ],
        }}

    @Slot(bool)
    def setSecurityPageActive(self, v): self.calls.append(("setSecurityPageActive", v))
    @Slot(bool)
    def setHealthPageActive(self, v): self.calls.append(("setHealthPageActive", v))
    @Slot(str)
    def investigateGuardianBlockWithYaver(self, block_id): self.calls.append(("investigateGuardianBlockWithYaver", block_id))
    @Slot()
    def investigateGuardianOverviewWithYaver(self): self.calls.append(("investigateGuardianOverviewWithYaver",))
    @Slot(str)
    def investigateGuardianIssueWithYaver(self, key): self.calls.append(("investigateGuardianIssueWithYaver", key))
    @Slot(str)
    def investigateGuardianCardWithYaver(self, cid): self.calls.append(("investigateGuardianCardWithYaver", cid))
    @Slot(str)
    def investigateQuarantineItemWithYaver(self, qid): self.calls.append(("investigateQuarantineItemWithYaver", qid))
    @Slot()
    def runGuardianScan(self): self.calls.append(("runGuardianScan",))
    @Slot()
    def updateGuardianSecurity(self): self.calls.append(("updateGuardianSecurity",))
    @Slot(bool)
    def setGuardianAntivirusRealtimeEnabled(self, v): self.calls.append(("setGuardianAntivirusRealtimeEnabled", v))
    @Slot(str)
    def dismissGuardianIssue(self, k): self.calls.append(("dismissGuardianIssue", k))
    @Slot(str)
    def dismissAllGuardianIssues(self, d): self.calls.append(("dismissAllGuardianIssues", d))
    @Slot(str)
    def restoreQuarantineItem(self, qid): self.calls.append(("restoreQuarantineItem", qid))
    @Slot(str, bool)
    def deleteQuarantineItem(self, qid, confirmed): self.calls.append(("deleteQuarantineItem", qid, confirmed))


class FakeBackend(QObject):
    themeNameChanged = Signal()
    def __init__(self, auto_obj):
        super().__init__()
        self._auto = auto_obj
        self._theme = "obsidian"
    @Property(QObject, constant=True)
    def automation(self):
        return self._auto
    @Property(str, notify=themeNameChanged)
    def themeName(self):
        return self._theme
    def set_theme(self, name):
        self._theme = name
        self.themeNameChanged.emit()
    @Property(bool, constant=True)
    def reducedMotion(self):
        return True
    @Property("QVariantMap", constant=True)
    def metrics(self):
        return {{"cpu": 18, "ram": 42, "cpuTemp": 54, "disk": 61, "gpu": {{"usage": 12}}}}


auto = FakeAutomation()
backend = FakeBackend(auto)

if True:
    for theme_name in ("obsidian", "sandstone", "classic_blue"):
        backend.set_theme(theme_name)
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("backend", backend)
        engine.addImportPath(str(ui_dir))
        wrapper = '''
import QtQuick
import QtQuick.Window
Window {{
    id: win
    width: 1280; height: 880; visible: true
    HealthSecurityPage {{
        id: page
        objectName: "secRoot"
        anchors.fill: parent
        scope: "security"
    }}
}}
'''
        engine.loadData(wrapper.encode("utf-8"), QUrl.fromLocalFile(str(ui_dir / "Dec20TestHost.qml")))
        assert engine.rootObjects(), f"Failed to load HealthSecurityPage in {{theme_name}}: {{warnings}}"
        win = engine.rootObjects()[0]
        for _ in range(10):
            app.processEvents()

        def walk_items(item):
            out = []
            if item is None:
                return out
            out.append(item)
            if hasattr(item, "childItems"):
                for c in item.childItems():
                    out.extend(walk_items(c))
            return out

        def all_nodes():
            nodes = walk_items(win.contentItem())
            seen = set(id(x) for x in nodes)
            for o in win.findChildren(QObject):
                if id(o) not in seen:
                    nodes.append(o)
                    seen.add(id(o))
                    if hasattr(o, "childItems"):
                        for sub in walk_items(o):
                            if id(sub) not in seen:
                                nodes.append(sub)
                                seen.add(id(sub))
            # Also include QQuickPopup contentItems (e.g. cardDetailDialog inside Overlay.overlay)
            for o in list(nodes):
                ci = o.property("contentItem") if hasattr(o, "property") else None
                if ci is not None and id(ci) not in seen:
                    for sub in walk_items(ci):
                        if id(sub) not in seen:
                            nodes.append(sub)
                            seen.add(id(sub))
            return nodes

        def is_really_visible(n):
            if hasattr(n, "isVisible"):
                return bool(n.isVisible())
            return bool(n.property("visible"))

        def find_item(name, only_visible=False):
            for n in all_nodes():
                if hasattr(n, "objectName") and n.objectName() == name:
                    if not only_visible or is_really_visible(n):
                        return n
            return None

        page = find_item("secRoot")
        assert page is not None

        # Check preserved controls + last_security_update_tr priority
        assert find_item("securityStatusCard") is not None
        assert find_item("guardianOverviewAvSwitch") is not None
        assert find_item("guardianScanButton") is not None
        assert find_item("guardianUpdateAllBtn") is not None
        last_upd = find_item("guardianLastUpdateText")
        assert last_upd is not None and "20.12.2026 21:15" in str(last_upd.property("text")), last_upd.property("text")

        # Check 6 blocks exist and 'Yaver ile incele' connects to investigateGuardianBlockWithYaver
        block_ids = [
            "malware_status",
            "verified_vulnerabilities",
            "needs_review",
            "unverified_packages",
            "pending_security_updates",
            "recommended_safe_actions",
        ]
        for bid in block_ids:
            blk = find_item(f"guardianBlock_{{bid}}")
            assert blk is not None, f"Missing 6-block card: {{bid}} ({{theme_name}})"
            inv_btn = find_item(f"guardianBlockInvestigateBtn_{{bid}}")
            assert inv_btn is not None, f"Missing Yaver button on block: {{bid}}"
            if theme_name == "obsidian":
                inv_btn.clicked.emit()

        ov_inv = find_item("guardianOverviewInvestigateBtn")
        assert ov_inv is not None, "Missing guardianOverviewInvestigateBtn"
        if theme_name == "obsidian":
            ov_inv.clicked.emit()
            for bid in block_ids:
                assert ("investigateGuardianBlockWithYaver", bid) in auto.calls, f"Missing block call {{bid}}: {{auto.calls}}"
            assert ("investigateGuardianOverviewWithYaver",) in auto.calls, auto.calls

        # Verify strict color discipline on unverified_packages (neutral/blue, never danger)
        unv_blk = find_item("guardianBlock_unverified_packages")
        assert str(unv_blk.property("tier")) == "unverified"

        # Switch through tabs (Active Alerts, Quarantine, Permissions, History/Coverage, Rules, Scan) & verify preserved hooks
        page.setProperty("tab", 2)
        for _ in range(5):
            app.processEvents()
        assert find_item("dismissAllIssues_security") is not None

        # Verify clean single-glance card structure (no 5-question box walls; shows short title,
        # severity badge, impact summary, "Ne yapmalısın?", primary action + Yaver ile incele,
        # and collapsed "Teknik ayrıntılar ▾" drawer)
        texts_tab2 = [str(n.property("text") or "") for n in all_nodes() if n.property("text") is not None and is_really_visible(n)]
        for legacy_lbl in ("Ne olmuş?", "Beni etkiliyor mu?", "Ne kadar önemli?", "Nasıl çözülür?", "Çözüm mevcut mu?"):
            assert not any(legacy_lbl == t for t in texts_tab2), f"Legacy 5-question box label '{{legacy_lbl}}' should not appear in {{theme_name}}"
        assert any(t == "Ne yapmalısın?" for t in texts_tab2), f"Missing 'Ne yapmalısın?' heading in {{theme_name}}"
        assert any(t == "Kritik" for t in texts_tab2) and any(t == "İncelenmeli" for t in texts_tab2), f"Missing severity badges in {{theme_name}}"
        assert find_item("primaryActionIssue_sec-issue-1", only_visible=True) is not None
        assert find_item("investigateIssue_sec-issue-1", only_visible=True) is not None
        assert not any("CVE-2026-9999" in t or "abc123def456" in t for t in texts_tab2), "Technical details must be collapsed by default"

        tech_btn = find_item("techDetailsIssue_sec-issue-1", only_visible=True)
        assert tech_btn is not None
        assert "Teknik ayrıntılar" in str(tech_btn.property("text") or "")
        tech_btn.clicked.emit()
        for _ in range(4):
            app.processEvents()
        texts_after_open = [str(n.property("text") or "") for n in all_nodes() if n.property("text") is not None and is_really_visible(n)]
        assert any("48211" in t and "abc123def456" in t for t in texts_after_open), "Technical drawer failed to reveal details on click"

        for tab_idx in (5, 6, 4, 3, 7, 0):
            page.setProperty("tab", tab_idx)
            for _ in range(5):
                app.processEvents()

        assert find_item("quarantineItem_q-1") is not None
        assert find_item("restoreQuarantine_q-1") is not None
        assert find_item("deleteQuarantine_q-1") is not None
        assert find_item("investigateQuarantine_q-1") is not None
        assert find_item("extendedCoverageCard") is not None

        # Open Vulnerabilities detail dialog and verify active kernel, Python 1/79 orjson, and standby kernel amber discipline
        page.openCardDetail("vulnerabilities")
        for _ in range(8):
            app.processEvents()
        rk_banner = find_item("guardianRunningKernelBanner")
        py_hdr = find_item("guardianPythonDepsHeader")
        st_sec = find_item("guardianStandbyKernelSection")
        assert rk_banner is not None and bool(rk_banner.property("visible")), "Running kernel banner missing"
        assert py_hdr is not None and "79 paketten 1'i etkilendi (78 tanesinde bilinen açık kaydı yok)" in str(py_hdr.property("text")), py_hdr.property("text")
        assert st_sec is not None and bool(st_sec.property("visible")), "Standby kernel section missing"

        # Standby kernel card MUST force tier == 'attention' (amber), even when raw item had severity_tier == 'critical'
        standby_tiers = [
            str(child.property("resolvedTier"))
            for child in walk_items(st_sec)
            if child.property("resolvedTier") is not None
        ]
        assert standby_tiers and all(t == "attention" for t in standby_tiers), f"Standby kernel must be amber/attention, got: {{standby_tiers}}"

        # Responsive resize test
        for w, h in ((1280, 880), (880, 720), (540, 680)):
            win.setWidth(w); win.setHeight(h)
            for _ in range(4):
                app.processEvents()

        del engine

assert not warnings, f"QML runtime warnings: {{warnings}}"
print("DEC20_UI_OK")
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=45, env=env, check=False)
        self.assertEqual(r.returncode, 0, f"STDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        self.assertIn("DEC20_UI_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
