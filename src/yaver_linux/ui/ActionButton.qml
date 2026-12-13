import QtQuick
import QtQuick.Controls

Button {
    id: control
    property string glyph: ""
    Theme { id: theme }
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

    implicitHeight: compact ? 34 : theme.controlHeight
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
                ink: control.destructiveTone ? theme.danger
                    : control.accentFill && !control.privileged ? theme.accentTextOn
                    : control.selected ? theme.accent
                    : control.primary && !theme.obsidian && !control.privileged ? theme.accentTextOn
                    : control.primary ? theme.text
                    : theme.textSecondary
                opacity: control.enabled ? 1 : .4
            }
            Text {
                id: label; text: control.text; textFormat: Text.PlainText
                readonly property real maxLabelW: Math.max(0, control.width - (control.compact ? 20 : 26) - (control.glyph ? (control.compact ? 22 : 27) : 0))
                width: control.width > 0 && implicitWidth > maxLabelW ? maxLabelW : implicitWidth
                elide: Text.ElideRight
                color: !control.enabled ? theme.subtle
                    : control.destructiveTone ? theme.danger
                    : control.accentFill && !control.privileged ? theme.accentTextOn
                    : control.primary
                        ? (theme.obsidian || control.privileged ? theme.text : theme.accentTextOn)
                        : theme.text
                font.pixelSize: control.compact ? 12 : 13
                font.weight: (control.primary || control.accentFill) ? Font.DemiBold : Font.Medium
                anchors.verticalCenter: parent.verticalCenter
            }
        }
    }
    background: Rectangle {
        radius: theme.radiusControl
        color: !control.enabled
            ? theme.buttonDisabled
            : control.destructiveTone && control.primary
                ? (control.hovered ? theme.dangerHover : theme.dangerBg)
                : control.accentFill && !control.privileged
                    ? (control.down ? Qt.darker(theme.accent, 1.15) : control.hovered ? theme.accentSoft : theme.accent)
                    : control.selected ? theme.selectedBg
                    : control.primary
                        ? (theme.obsidian || control.privileged
                            ? (control.down ? theme.inputBg : control.hovered ? theme.primaryHover : theme.raised)
                            : (control.down ? Qt.darker(theme.accent, 1.15) : control.hovered ? theme.accentSoft : theme.accent))
                        : control.hovered
                            ? theme.buttonHover
                            : control.quiet
                                ? "transparent"
                                : theme.buttonBg
        border.width: control.activeFocus ? 1.5 : 1
        border.color: control.activeFocus ? (control.destructiveTone ? theme.danger : (control.accentFill ? theme.text : theme.accent))
            : control.destructiveTone ? theme.dangerBorder
            : control.accentFill && !control.privileged ? (control.enabled ? theme.accent : theme.border)
            : control.selected ? theme.accentBorder
            : control.primary ? (theme.obsidian || control.privileged ? theme.borderStrong : "transparent")
            : (control.quiet ? theme.border : theme.borderStrong)
        Behavior on color { ColorAnimation { duration: theme.motion } }
    }
}
