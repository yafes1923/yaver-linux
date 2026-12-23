import QtQuick
import QtQuick.Controls

Button {
    id: control
    property string glyph: ""
    property bool primary: false
    property bool accentFill: false
    property bool quiet: false
    property bool compact: false
    property bool selected: false
    property string tone: ""
    property string hint: ""
    readonly property bool privileged: tone === "root"
    readonly property bool destructiveTone: tone === "danger"
    // Consent, Root and destructive buttons answer only a physical press (mouse, keyboard, or a
    // screen reader's keyboard). An accessibility "press" action from another process — Yaver's
    // own agent or any AT-SPI client — must never approve, escalate or delete on the user's behalf.
    property bool consent: false
    readonly property bool physicalPressOnly: consent || privileged || destructiveTone
    Accessible.name: text
    Accessible.description: physicalPressOnly
        ? (hint.length > 0 ? hint + " · " : "") + "Yalnız fiziksel tıklama veya klavye ile onaylanır."
        : hint
    Accessible.onPressAction: {
        if (control.physicalPressOnly || !control.enabled)
            return
        if (control.checkable)
            control.toggle()
        control.clicked()
    }
    Loader {
        anchors.fill: parent
        active: control.hint.length > 0 && control.hovered
        sourceComponent: UiTooltip { visible: true; text: control.hint }
    }

    implicitHeight: compact ? 34 : SharedTheme.controlHeight
    implicitWidth: label.implicitWidth + (compact ? 22 : 28) + (glyph ? (compact ? 22 : 26) : 0)
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    contentItem: Item {
        clip: true
        Row {
            anchors.centerIn: parent
            spacing: control.compact ? 6 : 8
            LineIcon {
                visible: control.glyph.length > 0
                kind: control.glyph
                width: control.compact ? 16 : 19
                height: control.compact ? 16 : 19
                anchors.verticalCenter: parent.verticalCenter
                ink: control.destructiveTone ? SharedTheme.danger
                    : control.accentFill && !control.privileged ? SharedTheme.accentTextOn
                    : control.selected ? SharedTheme.accent
                    : control.primary && !SharedTheme.obsidian && !control.privileged ? SharedTheme.accentTextOn
                    : control.primary ? SharedTheme.text
                    : SharedTheme.textSecondary
                opacity: control.enabled ? 1 : .4
            }
            Text {
                id: label; text: control.text; textFormat: Text.PlainText
                readonly property real maxLabelW: Math.max(0, control.width - (control.compact ? 20 : 26) - (control.glyph ? (control.compact ? 22 : 27) : 0))
                width: control.width > 0 && implicitWidth > maxLabelW ? maxLabelW : implicitWidth
                elide: Text.ElideRight
                color: !control.enabled ? SharedTheme.subtle
                    : control.destructiveTone ? SharedTheme.danger
                    : control.accentFill && !control.privileged ? SharedTheme.accentTextOn
                    : control.primary
                        ? (SharedTheme.obsidian || control.privileged ? SharedTheme.text : SharedTheme.accentTextOn)
                        : SharedTheme.text
                font.pixelSize: control.compact ? 12 : 13
                font.weight: (control.primary || control.accentFill) ? Font.DemiBold : Font.Medium
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
    background: Rectangle {
        radius: SharedTheme.radiusControl
        color: !control.enabled
            ? SharedTheme.buttonDisabled
            : control.destructiveTone && control.primary
                ? (control.hovered ? SharedTheme.dangerHover : SharedTheme.dangerBg)
                : control.accentFill && !control.privileged
                    ? (control.down ? Qt.darker(SharedTheme.accent, 1.15) : control.hovered ? SharedTheme.accentSoft : SharedTheme.accent)
                    : control.selected ? SharedTheme.selectedBg
                    : control.primary
                        ? (SharedTheme.obsidian || control.privileged
                            ? (control.down ? SharedTheme.inputBg : control.hovered ? SharedTheme.primaryHover : SharedTheme.raised)
                            : (control.down ? Qt.darker(SharedTheme.accent, 1.15) : control.hovered ? SharedTheme.accentSoft : SharedTheme.accent))
                        : control.hovered
                            ? SharedTheme.buttonHover
                            : control.quiet
                                ? "transparent"
                                : SharedTheme.buttonBg
        border.width: control.activeFocus ? 1.5 : 1
        border.color: control.activeFocus ? (control.destructiveTone ? SharedTheme.danger : (control.accentFill ? SharedTheme.text : SharedTheme.accent))
            : control.destructiveTone ? SharedTheme.dangerBorder
            : control.accentFill && !control.privileged ? (control.enabled ? SharedTheme.accent : SharedTheme.border)
            : control.selected ? SharedTheme.accentBorder
            : control.primary ? (SharedTheme.obsidian || control.privileged ? SharedTheme.borderStrong : "transparent")
            : (control.quiet ? SharedTheme.border : SharedTheme.borderStrong)
        Behavior on color { ColorAnimation { duration: SharedTheme.motion } }
    }
}
