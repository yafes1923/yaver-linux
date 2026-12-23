import QtQuick
import QtQuick.Layouts

// Clean, box-free plain-Turkish finding body (1-2 impact sentences + "Ne yapmalısın?" + 1 actionable sentence)
// Part of HealthSecurityPage; "root" and "theme" are that page's.
ColumnLayout {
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
