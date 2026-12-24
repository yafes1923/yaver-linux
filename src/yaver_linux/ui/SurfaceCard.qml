import QtQuick

Rectangle {
    Theme { id: theme }
    radius: theme.radiusCard
    color: theme.surface
    border.width: 1
    border.color: theme.borderSubtle
    Behavior on color { ColorAnimation { duration: theme.motion } }
    Behavior on border.color { ColorAnimation { duration: theme.motion } }
}
