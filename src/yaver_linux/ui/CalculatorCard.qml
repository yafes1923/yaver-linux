import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Safe declarative interactive calculator.
// Strictly supports only 9 predefined modes with finite math — ZERO eval() / Function() / arbitrary code.
Rectangle {
    id: card
    objectName: "calculatorCard"
    Theme { id: theme }
    required property var calcData

    readonly property string mode: (calcData && calcData.mode) ? String(calcData.mode) : "percentage"
    readonly property string title: (calcData && calcData.title) ? String(calcData.title) : "Hesaplayıcı"
    readonly property string subtitle: (calcData && calcData.subtitle) ? String(calcData.subtitle) : ""
    readonly property string note: (calcData && calcData.note) ? String(calcData.note) : ""
    readonly property var defs: (calcData && calcData.defaults) ? calcData.defaults : ({})

    // Interactive state fields (populated safely from defs)
    property string f1: ""
    property string f2: ""
    property string f3: ""
    property string f4: ""
    property string unitCategory: "length"
    property string fromUnit: "km"
    property string toUnit: "m"
    property string percentOp: "of"
    property string sizeUnit: "GB"
    property string currency: "₺"
    property string fromCurrency: "USD"
    property string toCurrency: "TRY"
    property bool copied: false

    Timer { id: copyTimer; interval: 1400; onTriggered: card.copied = false }

    function resetDefaults() {
        var d = card.defs || {}
        currency = String(d.currency || "₺")
        if (mode === "unit") {
            unitCategory = String(d.category || "length")
            fromUnit = String(d.fromUnit || "km")
            toUnit = String(d.toUnit || "m")
            f1 = numText(d.value !== undefined ? d.value : 1)
        } else if (mode === "currency_rate") {
            fromCurrency = String(d.fromCurrency || "USD")
            toCurrency = String(d.toCurrency || "TRY")
            f1 = numText(d.amount !== undefined ? d.amount : 100)
            f2 = numText(d.rate !== undefined ? d.rate : 1)
        } else if (mode === "percentage") {
            percentOp = String(d.operation || "of")
            f1 = numText(d.base !== undefined ? d.base : 1000)
            f2 = numText(d.percent !== undefined ? d.percent : 18)
        } else if (mode === "loan_emi") {
            f1 = numText(d.principal !== undefined ? d.principal : 100000)
            f2 = numText(d.annualRate !== undefined ? d.annualRate : 36)
            f3 = numText(d.months !== undefined ? d.months : 12)
        } else if (mode === "compound") {
            f1 = numText(d.principal !== undefined ? d.principal : 10000)
            f2 = numText(d.annualRate !== undefined ? d.annualRate : 25)
            f3 = numText(d.years !== undefined ? d.years : 3)
            f4 = numText(d.monthlyContribution !== undefined ? d.monthlyContribution : 0)
        } else if (mode === "power_cost") {
            f1 = numText(d.watts !== undefined ? d.watts : 500)
            f2 = numText(d.hoursPerDay !== undefined ? d.hoursPerDay : 4)
            f3 = numText(d.days !== undefined ? d.days : 30)
            f4 = numText(d.kwhPrice !== undefined ? d.kwhPrice : 3.5)
        } else if (mode === "download_time") {
            sizeUnit = String(d.sizeUnit || "GB")
            f1 = numText(d.sizeValue !== undefined ? d.sizeValue : 50)
            f2 = numText(d.speedMbps !== undefined ? d.speedMbps : 100)
        } else if (mode === "bmi") {
            f1 = numText(d.weightKg !== undefined ? d.weightKg : 75)
            f2 = numText(d.heightCm !== undefined ? d.heightCm : 175)
        } else if (mode === "tip_split") {
            f1 = numText(d.bill !== undefined ? d.bill : 1200)
            f2 = numText(d.tipPercent !== undefined ? d.tipPercent : 10)
            f3 = numText(d.people !== undefined ? d.people : 2)
        }
    }

    Component.onCompleted: resetDefaults()
    onCalcDataChanged: resetDefaults()

    function numText(n) { return String(n).replace(".", ",") }

    function parseNum(raw, fallback) {
        var s = String(raw || "").replace(/\s+/g, "")
        // "1.500,50" and "100.000" are written the Turkish way; "3.5" stays a decimal
        if (s.indexOf(",") >= 0 || /^-?[1-9]\d{0,2}(\.\d{3})+$/.test(s)) s = s.replace(/\./g, "").replace(",", ".")
        var n = Number(s)
        return isFinite(n) ? n : fallback
    }

    function fmtTr(val, decimals) {
        if (!isFinite(val)) return "—"
        var d = decimals !== undefined ? decimals : 2
        var fixed = val.toFixed(d)
        var parts = fixed.split(".")
        var intPart = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ".")
        if (d <= 0 || !parts[1]) return intPart
        var frac = parts[1].replace(/0+$/, "")
        return frac.length > 0 ? (intPart + "," + frac) : intPart
    }

    function unitOptions(cat) {
        if (cat === "weight") return ["mg", "g", "kg", "t", "oz", "lb"]
        if (cat === "temperature") return ["C", "F", "K"]
        if (cat === "data") return ["KB", "MB", "GB", "TB", "KiB", "MiB", "GiB", "TiB"]
        if (cat === "speed") return ["m/s", "km/h", "mph", "Mbps", "MB/s"]
        return ["mm", "cm", "m", "km", "in", "ft", "mi"]
    }

    function convertUnit(val, cat, fromU, toU) {
        if (!isFinite(val)) return NaN
        if (fromU === toU) return val
        if (cat === "temperature") {
            var c = fromU === "F" ? (val - 32) * 5 / 9 : (fromU === "K" ? val - 273.15 : val)
            return toU === "F" ? (c * 9 / 5 + 32) : (toU === "K" ? c + 273.15 : c)
        }
        var factors = {
            "length": { "mm": 0.001, "cm": 0.01, "m": 1, "km": 1000, "in": 0.0254, "ft": 0.3048, "mi": 1609.344 },
            "weight": { "mg": 0.001, "g": 1, "kg": 1000, "t": 1000000, "oz": 28.349523125, "lb": 453.59237 },
            "data": { "KB": 1000, "MB": 1e6, "GB": 1e9, "TB": 1e12, "KiB": 1024, "MiB": 1048576, "GiB": 1073741824, "TiB": 1099511627776 },
            "speed": { "m/s": 1, "km/h": 1 / 3.6, "mph": 0.44704, "Mbps": 125000, "MB/s": 1000000 }
        }
        var tbl = factors[cat] || factors["length"]
        var fA = tbl[fromU], fB = tbl[toU]
        if (!fA || !fB) return NaN
        return (val * fA) / fB
    }

    readonly property var computed: {
        var v1 = parseNum(f1, NaN)
        var v2 = parseNum(f2, NaN)
        var v3 = parseNum(f3, NaN)
        var v4 = parseNum(f4, 0)
        if (mode === "unit") {
            var res = convertUnit(v1, unitCategory, fromUnit, toUnit)
            return {
                primary: isFinite(res) ? (fmtTr(res, 4) + " " + toUnit) : "Geçersiz sayı",
                secondary: isFinite(res) ? (fmtTr(v1, 4) + " " + fromUnit + " = " + fmtTr(res, 4) + " " + toUnit) : ""
            }
        }
        if (mode === "currency_rate") {
            if (!isFinite(v1) || !isFinite(v2) || v2 <= 0) return { primary: "Geçersiz değer", secondary: "" }
            var total = v1 * v2
            return {
                primary: fmtTr(total, 2) + " " + toCurrency,
                secondary: "1 " + fromCurrency + " = " + fmtTr(v2, 4) + " " + toCurrency + " · Ters: 1 " + toCurrency + " = " + fmtTr(1 / v2, 4) + " " + fromCurrency
            }
        }
        if (mode === "percentage") {
            if (!isFinite(v1) || !isFinite(v2)) return { primary: "Geçersiz değer", secondary: "" }
            if (percentOp === "increase") {
                var inc = v1 * (1 + v2 / 100)
                return { primary: fmtTr(inc, 2), secondary: "Artış miktarı: +" + fmtTr(inc - v1, 2) }
            }
            if (percentOp === "decrease") {
                var dec = v1 * (1 - v2 / 100)
                return { primary: fmtTr(dec, 2), secondary: "İndirim miktarı: -" + fmtTr(v1 - dec, 2) }
            }
            if (percentOp === "change") {
                if (Math.abs(v1) < 1e-12) return { primary: "Tanımsız (başlangıç 0)", secondary: "" }
                var pctChg = ((v2 - v1) / Math.abs(v1)) * 100
                return { primary: (pctChg >= 0 ? "+" : "") + "%" + fmtTr(pctChg, 2), secondary: "Fark: " + fmtTr(v2 - v1, 2) }
            }
            var part = v1 * (v2 / 100)
            return { primary: fmtTr(part, 2), secondary: fmtTr(v1, 2) + " değerinin %" + fmtTr(v2, 2) + " oranı" }
        }
        if (mode === "loan_emi") {
            var months = Math.max(1, Math.min(600, Math.round(isFinite(v3) ? v3 : 12)))
            if (!isFinite(v1) || v1 <= 0 || !isFinite(v2) || v2 < 0) return { primary: "Geçersiz değer", secondary: "" }
            var r = (v2 / 100) / 12
            var emi = r === 0 ? (v1 / months) : (v1 * r * Math.pow(1 + r, months)) / (Math.pow(1 + r, months) - 1)
            var totalPay = emi * months
            var interest = totalPay - v1
            return {
                primary: fmtTr(emi, 2) + " " + currency + " / ay",
                secondary: "Toplam ödeme: " + fmtTr(totalPay, 2) + " " + currency + " · Toplam faiz: " + fmtTr(interest, 2) + " " + currency
            }
        }
        if (mode === "compound") {
            if (!isFinite(v1) || v1 < 0 || !isFinite(v2) || v2 < 0 || !isFinite(v3) || v3 <= 0) return { primary: "Geçersiz değer", secondary: "" }
            var n = 12
            var rate = v2 / 100
            var yrs = Math.min(100, v3)
            var fvPrincipal = v1 * Math.pow(1 + rate / n, n * yrs)
            var contrib = isFinite(v4) && v4 > 0 ? v4 : 0
            var fvContrib = contrib > 0
                ? (rate === 0 ? contrib * n * yrs : contrib * ((Math.pow(1 + rate / n, n * yrs) - 1) / (rate / n)))
                : 0
            var finalAmt = fvPrincipal + fvContrib
            var invested = v1 + contrib * n * yrs
            return {
                primary: fmtTr(finalAmt, 2) + " " + currency,
                secondary: "Ana para + ekleme: " + fmtTr(invested, 2) + " " + currency + " · Net kazanç: " + fmtTr(finalAmt - invested, 2) + " " + currency
            }
        }
        if (mode === "power_cost") {
            if (!isFinite(v1) || v1 < 0 || !isFinite(v2) || v2 < 0 || !isFinite(v3) || v3 <= 0 || !isFinite(v4) || v4 < 0) {
                return { primary: "Geçersiz değer", secondary: "" }
            }
            var kwh = (v1 / 1000) * Math.min(24, v2) * Math.min(366, v3)
            var cost = kwh * v4
            return {
                primary: fmtTr(cost, 2) + " " + currency,
                secondary: "Toplam tüketim: " + fmtTr(kwh, 2) + " kWh · Günlük: " + fmtTr(cost / Math.max(1, v3), 2) + " " + currency
            }
        }
        if (mode === "download_time") {
            if (!isFinite(v1) || v1 <= 0 || !isFinite(v2) || v2 <= 0) return { primary: "Geçersiz değer", secondary: "" }
            var multMB = sizeUnit === "TB" ? 1048576 : (sizeUnit === "GB" ? 1024 : 1)
            var totalMB = v1 * multMB
            var speedMBs = v2 / 8.0
            var secs = totalMB / speedMBs
            var h = Math.floor(secs / 3600)
            var m = Math.floor((secs % 3600) / 60)
            var s = Math.round(secs % 60)
            var parts = []
            if (h > 0) parts.push(h + " sa")
            if (m > 0 || h > 0) parts.push(m + " dk")
            parts.push(s + " sn")
            return {
                primary: parts.join(" "),
                secondary: "Etkin indirme hızı: ~" + fmtTr(speedMBs, 2) + " MB/sn (" + fmtTr(v2, 1) + " Mbps)"
            }
        }
        if (mode === "bmi") {
            if (!isFinite(v1) || v1 <= 0 || !isFinite(v2) || v2 <= 0) return { primary: "Geçersiz değer", secondary: "" }
            var hm = v2 / 100.0
            var bmi = v1 / (hm * hm)
            var cat = bmi < 18.5 ? "Zayıf" : (bmi < 25 ? "Normal" : (bmi < 30 ? "Fazla Kilolu" : "Obezite"))
            return {
                primary: fmtTr(bmi, 1) + " kg/m² (" + cat + ")",
                secondary: "Bilgilendirme amaçlıdır; tıbbi tanı yerine geçmez."
            }
        }
        if (mode === "tip_split") {
            var ppl = Math.max(1, Math.min(100, Math.round(isFinite(v3) ? v3 : 1)))
            if (!isFinite(v1) || v1 < 0 || !isFinite(v2) || v2 < 0) return { primary: "Geçersiz değer", secondary: "" }
            var tip = v1 * (v2 / 100)
            var grand = v1 + tip
            return {
                primary: fmtTr(grand / ppl, 2) + " " + currency + " / kişi",
                secondary: "Toplam: " + fmtTr(grand, 2) + " " + currency + " (Bahşiş: " + fmtTr(tip, 2) + " " + currency + ")"
            }
        }
        return { primary: "—", secondary: "" }
    }

    Layout.fillWidth: true
    Layout.maximumWidth: 680
    implicitHeight: mainCol.implicitHeight + 24
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: theme.border

    component CalcField: ColumnLayout {
        property string fieldLabel: ""
        property alias text: input.text
        Layout.fillWidth: true
        spacing: 3
        Text {
            text: parent.fieldLabel
            textFormat: Text.PlainText
            color: theme.muted
            font.pixelSize: 12
        }
        TextField {
            id: input
            Layout.fillWidth: true
            implicitHeight: 34
            color: theme.text
            font.family: "monospace"
            font.pixelSize: 13
            selectByMouse: true
            background: Rectangle {
                radius: 8
                color: theme.inputBg
                border.color: input.activeFocus ? theme.accent : theme.border
            }
        }
    }

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            LineIcon {
                kind: "sliders"
                Layout.preferredWidth: 18; Layout.preferredHeight: 18
                ink: theme.accent
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    Layout.fillWidth: true
                    text: card.title
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap
                }
                Text {
                    visible: card.subtitle.length > 0
                    Layout.fillWidth: true
                    text: card.subtitle
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
            }
            ActionButton {
                text: "Sıfırla"
                compact: true; quiet: true
                implicitHeight: 26
                onClicked: card.resetDefaults()
            }
        }

        // Mode-specific unit / operation selectors
        Flow {
            visible: card.mode === "percentage" || card.mode === "download_time"
            Layout.fillWidth: true
            spacing: 6
            Repeater {
                model: card.mode === "percentage"
                    ? [
                        { id: "of", label: "Yüzdesi" },
                        { id: "increase", label: "Artış (+%)" },
                        { id: "decrease", label: "İndirim (-%)" },
                        { id: "change", label: "Değişim %" }
                    ]
                    : [
                        { id: "MB", label: "MB" },
                        { id: "GB", label: "GB" },
                        { id: "TB", label: "TB" }
                    ]
                delegate: ActionButton {
                    required property var modelData
                    text: modelData.label
                    compact: true
                    selected: card.mode === "percentage" ? (card.percentOp === modelData.id) : (card.sizeUnit === modelData.id)
                    implicitHeight: 26
                    onClicked: {
                        if (card.mode === "percentage") card.percentOp = modelData.id
                        else card.sizeUnit = modelData.id
                    }
                }
            }
        }

        RowLayout {
            visible: card.mode === "unit"
            Layout.fillWidth: true
            spacing: 8
            ComboBox {
                Layout.fillWidth: true
                model: card.unitOptions(card.unitCategory)
                currentIndex: Math.max(0, model.indexOf(card.fromUnit))
                onActivated: card.fromUnit = currentText
            }
            ActionButton {
                text: "⇄"
                compact: true; quiet: true
                onClicked: {
                    var tmp = card.fromUnit
                    card.fromUnit = card.toUnit
                    card.toUnit = tmp
                }
            }
            ComboBox {
                Layout.fillWidth: true
                model: card.unitOptions(card.unitCategory)
                currentIndex: Math.max(0, model.indexOf(card.toUnit))
                onActivated: card.toUnit = currentText
            }
        }

        // Numeric Input Grid
        GridLayout {
            Layout.fillWidth: true
            columns: card.width >= 480 ? 2 : 1
            columnSpacing: 10
            rowSpacing: 8

            CalcField {
                fieldLabel: card.mode === "unit" ? ("Değer (" + card.fromUnit + ")")
                    : card.mode === "currency_rate" ? ("Tutar (" + card.fromCurrency + ")")
                    : card.mode === "percentage" ? (card.percentOp === "change" ? "İlk Değer" : "Ana Sayı")
                    : card.mode === "loan_emi" ? ("Kredi Tutarı (" + card.currency + ")")
                    : card.mode === "compound" ? ("Başlangıç Ana Para (" + card.currency + ")")
                    : card.mode === "power_cost" ? "Cihaz Gücü (Watt)"
                    : card.mode === "download_time" ? ("Dosya Boyutu (" + card.sizeUnit + ")")
                    : card.mode === "bmi" ? "Kilo (kg)"
                    : ("Hesap Tutarı (" + card.currency + ")")
                text: card.f1
                onTextChanged: if (card.f1 !== text) card.f1 = text
            }

            CalcField {
                visible: card.mode !== "unit"
                fieldLabel: card.mode === "currency_rate" ? ("Kur (1 " + card.fromCurrency + " → " + card.toCurrency + ")")
                    : card.mode === "percentage" ? (card.percentOp === "change" ? "Son Değer" : "Yüzde (%)")
                    : card.mode === "loan_emi" ? "Yıllık Faiz Oranı (%)"
                    : card.mode === "compound" ? "Yıllık Getiri (%)"
                    : card.mode === "power_cost" ? "Günlük Kullanım (Saat)"
                    : card.mode === "download_time" ? "İnternet Hızı (Mbps)"
                    : card.mode === "bmi" ? "Boy (cm)"
                    : "Bahşiş Oranı (%)"
                text: card.f2
                onTextChanged: if (card.f2 !== text) card.f2 = text
            }

            CalcField {
                visible: card.mode === "loan_emi" || card.mode === "compound" || card.mode === "power_cost" || card.mode === "tip_split"
                fieldLabel: card.mode === "loan_emi" ? "Vade (Ay)"
                    : card.mode === "compound" ? "Süre (Yıl)"
                    : card.mode === "power_cost" ? "Gün Sayısı"
                    : "Kişi Sayısı"
                text: card.f3
                onTextChanged: if (card.f3 !== text) card.f3 = text
            }

            CalcField {
                visible: card.mode === "compound" || card.mode === "power_cost"
                fieldLabel: card.mode === "compound" ? ("Aylık Düzenli Ekleme (" + card.currency + ")")
                    : ("kWh Birim Fiyatı (" + card.currency + ")")
                text: card.f4
                onTextChanged: if (card.f4 !== text) card.f4 = text
            }
        }

        // Result Strip
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: resRow.implicitHeight + 16
            radius: theme.radiusControl
            color: theme.selectedBg
            border.color: theme.accentBorder

            RowLayout {
                id: resRow
                anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: 12; anchors.rightMargin: 12
                spacing: 8
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        objectName: "calcResultPrimary"
                        Layout.fillWidth: true
                        text: card.computed.primary
                        textFormat: Text.PlainText
                        color: theme.accentSoft
                        font.family: "monospace"
                        font.pixelSize: 18
                        font.weight: Font.Bold
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        visible: card.computed.secondary.length > 0
                        Layout.fillWidth: true
                        text: card.computed.secondary
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }
                }
                IconButton {
                    glyph: card.copied ? "check" : "copy"
                    hint: "Sonucu kopyala"
                    onClicked: {
                        if (typeof backend !== "undefined" && backend && backend.copyText) {
                            backend.copyText(card.computed.primary)
                            card.copied = true
                            copyTimer.restart()
                        }
                    }
                }
            }
        }

        Text {
            visible: card.note.length > 0
            Layout.fillWidth: true
            text: card.note
            textFormat: Text.PlainText
            color: theme.subtle
            font.pixelSize: 12
            wrapMode: Text.WordWrap
        }
    }
}
