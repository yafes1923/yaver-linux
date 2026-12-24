import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: overview
    property var rootDialog: null
    spacing: 4

    ConversationHeader {
        id: overviewHeader
        Layout.fillWidth: true
        rootDialog: overview.rootDialog
        greeted: chatPanel.empty
        onOpenHistoryRequested: chatPanel.openHistoryDialog()
    }

    ChatPanel {
        id: chatPanel
        Layout.fillWidth: true
        Layout.fillHeight: true
    }
}
