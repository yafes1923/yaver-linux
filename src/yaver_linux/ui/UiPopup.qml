import QtQuick
import QtQuick.Controls

Popup {
    Theme { id: theme }
    padding: theme.spaceMedium
    focus: true
    closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
    background: SurfaceCard { border.color: theme.borderStrong }
}
