"""HealthSecurityPage is split into one file per section; tests read and compile all of them."""

from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "src" / "yaver_linux" / "ui"
PARTS = (
    "HealthSecurityPage.qml", "HsTab.qml", "HsOverviewTab.qml", "HsHealthIssuesTab.qml", "HsAlertsTab.qml",
    "HsSettingsTab.qml", "HsHistoryTab.qml", "HsQuarantineTab.qml", "HsAllowedTab.qml", "HsScanTab.qml",
    "HsCardDetail.qml", "SimpleFindingBody.qml", "VulnerabilityPlainCard.qml", "GuardianBlockCard.qml",
    "IssueCard.qml", "SubsystemCard.qml",
)


def page_source() -> str:
    return "\n".join((UI / name).read_text(encoding="utf-8") for name in PARTS)
