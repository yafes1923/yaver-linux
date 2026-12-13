import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

ColumnLayout {
    Theme { id: theme }
    Layout.fillWidth: true
    FileDialog {
        id: file; title: "Tanılama raporunu kaydet"; fileMode: FileDialog.SaveFile; nameFilters: ["Metin raporu (*.txt)"]; defaultSuffix: "txt"
        acceptLabel: "Kaydet"; rejectLabel: "Vazgeç"
        onAccepted: result.text = backend.exportDiagnostics(selectedFile.toString()) ? "Rapor kaydedildi." : "Kaydedilemedi. Mevcut olmayan yeni bir .txt adı seç."
    }
    Flow {
        Layout.fillWidth: true; spacing: 8
        ActionButton {
            objectName: "runYaverDoctorButton"
            text: "Sistem sağlığını denetle (Yaver Doctor)"
            onClicked: { doctorOutput.text = backend.runYaverDoctor(); result.text = "Bütünleşik Yaver Doctor denetimi tamamlandı." }
        }
        ActionButton { text: "Tanılama raporunu kopyala"; onClicked: { backend.copyDiagnostics(); result.text = "Temizlenmiş rapor panoya kopyalandı." } }
        ActionButton { text: ".txt olarak dışa aktar"; onClicked: file.open() }
    }
    Text { id: result; color: theme.muted; Layout.fillWidth: true; wrapMode: Text.WordWrap }
    TextArea {
        id: doctorOutput
        objectName: "jarvisDoctorOutput"
        Layout.fillWidth: true
        visible: text.length > 0
        readOnly: true
        selectByMouse: true
        wrapMode: TextEdit.Wrap
        textFormat: TextEdit.PlainText
        color: theme.textSecondary
        font.pixelSize: 12
        background: Rectangle { color: theme.codeBg; radius: 6 }
    }
}
