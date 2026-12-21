import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

SurfaceCard {
    Theme { id: theme }
    FolderDialog { id: whisperFolder; title: "Whisper model klasörünü seç"; acceptLabel: "Seç"; rejectLabel: "Vazgeç"; onAccepted: stt.text=backend.voice.localModelPath(selectedFolder.toString()) }
    FileDialog { id: piperFile; title: "Türkçe Piper modelini seç"; nameFilters: ["Piper modeli (*.onnx)"]; acceptLabel: "Seç"; rejectLabel: "Vazgeç"; onAccepted: tts.text=backend.voice.localModelPath(selectedFile.toString()) }
    implicitHeight: settings.implicitHeight + 36
    ColumnLayout {
        id: settings
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 18; spacing: 12
        Text { text: "Ses ve konuşma tercihleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
        UiSwitch { objectName: "voiceEnabled"; text: "Sesli asistan"; checked: backend.voice.enabled; onToggled: backend.voice.setEnabled(checked) }
        UiSwitch {
            objectName: "wakeWordEnabled"
            text: "Uyandırma kelimesi ('Yaver uyan') · Çevrimdışı, isteğe bağlı"
            enabled: backend.voice.enabled
            checked: backend.voice.wakeWordEnabled
            onToggled: backend.voice.setWakeWordEnabled(checked)
        }
        Text {
            objectName: "wakeWordStatusText"
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: backend.voice.wakeWordStatus
            color: backend.voice.wakeWordListening ? theme.accentSoft : theme.muted
            font.pixelSize: 12
        }
        RowLayout {
            visible: backend.voice.wakeWordEnabled
            Layout.fillWidth: true
            spacing: 8
            Text { objectName: "wakeWordSensitivityLabel"; text: "Hassasiyet · " + backend.voice.wakeWordSensitivity.toFixed(2); color: theme.textSecondary; font.pixelSize: 12 }
            UiSlider {
                id: wakeSens
                objectName: "wakeWordSensitivity"
                Layout.fillWidth: true
                from: 0.25; to: 0.85; stepSize: 0.05
                value: backend.voice.wakeWordSensitivity
                onMoved: backend.voice.configureWakeWord(value, backend.voice.wakeWordChime)
            }
            UiCheck {
                objectName: "wakeWordChime"
                text: "Aktivasyon sesi"
                checked: backend.voice.wakeWordChime
                onToggled: backend.voice.configureWakeWord(backend.voice.wakeWordSensitivity, checked)
            }
        }
        UiCheck {
            visible: backend.voice.wakeWordEnabled
            objectName: "wakeWordShowWindow"
            text: "Uyandırmada Yaver penceresini öne getir"
            checked: backend.voice.wakeWordShowWindow
            onToggled: backend.voice.setWakeWordShowWindow(checked)
        }
        Text { text: "Asistanın sesi"; color: theme.textSecondary }
        UiCombo { label: "Asistanın sesi"
            objectName: "assistantVoice"
            Layout.fillWidth: true
            model: (typeof setupWizard === "undefined" || setupWizard.pocketAvailable)
                ? ["Erkek · Doğal ses (Yerel Pocket)", "Kadın · Doğal ses (Yerel Pocket)", "Piper · Yerel ses", "Google Chirp 3 HD · Doğal Türkçe (Bulut · İsteğe bağlı)"]
                : ["Erkek · Doğal ses (Pocket kurulu değil)", "Kadın · Doğal ses (Pocket kurulu değil)", "Piper · Yerel ses", "Google Chirp 3 HD · Doğal Türkçe (Bulut · İsteğe bağlı)"]
            currentIndex: backend.voice.ttsEngine === "chirp3" ? 3 : (backend.voice.ttsEngine === "piper" ? 2 : (backend.voice.pocketVoice.indexOf("female") === 0 ? 1 : 0))
            onActivated: {
                if (currentIndex === 3) backend.voice.selectEngine("chirp3", backend.voice.pocketVoice)
                else backend.voice.selectEngine(currentIndex === 2 ? "piper" : "pocket", currentIndex === 1 ? "female_1" : "male_1")
            }
        }
        // Google Chirp 3 HD doğal ses yapılandırma ve kota koruma kartı
        Rectangle {
            objectName: "chirp3SettingsCard"
            visible: backend.voice.ttsEngine === "chirp3"
            Layout.fillWidth: true
            implicitHeight: chirp3Col.implicitHeight + 24
            radius: 10
            color: theme.surfaceAlt
            border.color: backend.voice.chirp3QuotaReached ? theme.warning : theme.borderSubtle
            ColumnLayout {
                id: chirp3Col
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 12
                spacing: 8
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    Text { text: "Google Cloud Chirp 3 HD (Türkçe Erkek Sesler)"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; Layout.fillWidth: true }
                    Text {
                        objectName: "chirp3AuthBadge"
                        text: backend.integrations.chirp3ApiConfigured ? "● API anahtarı kayıtlı" : "○ İsteğe bağlı (anahtar yok · yerel yedek)"
                        color: backend.integrations.chirp3ApiConfigured ? theme.success : theme.muted
                        font.pixelSize: 11
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    UiCombo { label: "Chirp 3 sesi"
                        id: chirp3VoiceSelector
                        objectName: "chirp3VoiceSelector"
                        Layout.fillWidth: true
                        model: backend.voice.chirp3Voices
                        textRole: "label"
                        valueRole: "id"
                        currentIndex: Math.max(0, indexOfValue(backend.voice.chirp3Voice))
                        onActivated: backend.voice.selectChirp3Voice(currentValue || "tr-TR-Chirp3-HD-Charon")
                    }
                    ActionButton {
                        objectName: "refreshChirp3VoicesBtn"
                        text: "API'den keşfet"
                        quiet: true
                        onClicked: backend.voice.refreshChirp3Voices()
                    }
                    ActionButton {
                        objectName: "previewChirp3VoiceBtn"
                        text: "Önizle"
                        enabled: !backend.voice.active
                        onClicked: backend.voice.previewChirp3Voice(chirp3VoiceSelector.currentValue || backend.voice.chirp3Voice)
                    }
                }
                Text {
                    objectName: "chirp3DiscoveryStatusText"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: theme.muted
                    text: backend.voice.chirp3DiscoveryStatus
                }
                Text {
                    objectName: "chirp3UsageSummaryText"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 12
                    color: backend.voice.chirp3QuotaReached ? theme.warning : theme.textSecondary
                    text: backend.voice.chirp3UsageSummary
                }
                UiProgress {
                    objectName: "chirp3UsageProgress"
                    Layout.fillWidth: true; from: 0; to: 1; value: backend.voice.chirp3UsageRatio
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    SettingInput {
                        id: chirp3KeyInput
                        objectName: "chirp3ApiKeyInput"
                        Layout.fillWidth: true
                        maximumLength: 512
                        echoMode: TextInput.Password
                        placeholderText: "Google Cloud TTS API anahtarı (KWallet'ta güvenle saklanır)"
                        selectByMouse: true
                    }
                    ActionButton {
                        objectName: "saveChirp3KeyBtn"
                        text: "Kaydet"
                        enabled: !backend.integrations.busy && chirp3KeyInput.text.length >= 8
                        onClicked: { backend.integrations.saveKey("google-cloud-tts", chirp3KeyInput.text); chirp3KeyInput.clear() }
                    }
                    ActionButton {
                        objectName: "clearChirp3KeyBtn"
                        text: "Kaldır"
                        quiet: true
                        enabled: backend.integrations.chirp3ApiConfigured && !backend.integrations.busy
                        onClicked: backend.integrations.clearKey("google-cloud-tts")
                    }
                }
                UiCheck {
                    objectName: "chirp3AllowPaidOverageCheck"
                    text: "Aylık yerel sınır (950.000 karakter) dolunca ücretli Google Cloud kullanımına izin ver (varsayılan kapalı)"
                    checked: backend.voice.chirp3AllowPaidOverage
                    onToggled: backend.voice.setChirp3QuotaPolicy(backend.voice.chirp3MonthlyLimit, checked)
                }
                Text {
                    objectName: "chirp3BillingNoticeText"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: theme.subtle
                    text: backend.voice.chirp3BillingNotice
                }
            }
        }
        Text { text: "Ses çıkış aygıtı"; color: theme.textSecondary; font.weight: Font.Medium }
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            UiCombo { label: "Ses çıkış aygıtı"; id: output; objectName: "voiceOutputDevice"; Layout.fillWidth: true; model: backend.voice.outputs; currentIndex: indexOfValue(backend.voice.outputDevice); textRole: "name"; valueRole: "id"; onActivated: backend.voice.selectOutputDevice(currentValue || "") }
            ActionButton { objectName: "refreshAudioDevicesBtn"; text: "Yenile"; quiet: true; onClicked: backend.voice.refreshDevices() }
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Text { text: "Ses düzeyi · %" + Math.round(volume.value * 100); color: theme.textSecondary; Layout.minimumWidth: 112 }
            UiSlider { id: volume; objectName: "voiceOutputVolume"; from: 0; to: 1; stepSize: 0.05; value: backend.voice.volume; Layout.fillWidth: true; onMoved: backend.voice.setPlayback(speed.value, value) }
            ActionButton {
                objectName: "voiceOutputMuteToggle"
                text: (backend.voice.outputMuted || backend.voice.outputStreamMuted) ? "Sesi aç" : "Sessize al"
                quiet: !(backend.voice.outputMuted || backend.voice.outputStreamMuted)
                onClicked: {
                    if (backend.voice.outputMuted || backend.voice.outputStreamMuted) {
                        backend.voice.unmuteSystemOutputStream()
                    } else {
                        backend.voice.setOutputMuted(true)
                    }
                }
            }
        }
        Text {
            objectName: "voiceOutputConnectionStatus"
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: backend.voice.outputConnectionStatus || ""
            color: (backend.voice.outputMuted || backend.voice.outputStreamMuted) ? theme.warning : theme.accentSoft
            font.pixelSize: 12
        }
        RowLayout {
            spacing: 8
            ActionButton { objectName: "previewAssistantVoice"; text: "Ses önizlemesi"; enabled: backend.voice.canPreview && !backend.voice.active; onClicked: backend.voice.preview() }
            ActionButton { objectName: "stopPreviewSpeech"; text: "Sesi durdur"; quiet: true; visible: backend.voice.state === "speaking" || backend.voice.state === "synthesizing"; onClicked: backend.voice.stopAllSpeech() }
        }
        RowLayout {
            visible: Boolean(backend.voice.outputStreamWarning && backend.voice.outputStreamWarning.length > 0)
            Layout.fillWidth: true
            spacing: 8
            Notice {
                objectName: "voiceSettingsMixerWarning"
                Layout.fillWidth: true
                tone: "warning"
                text: backend.voice.outputStreamWarning || ""
            }
            ActionButton {
                objectName: "unmuteYaverMixerBtn"
                text: "Yaver sesini aç"
                onClicked: backend.voice.unmuteSystemOutputStream()
            }
        }
        Text { text: "Konuşma hızı"; color: theme.textSecondary }
        UiSlider { id: speed; objectName: "speechRate"; Layout.fillWidth: true; from: 0.7; to: 1.4; value: backend.voice.speechRate; enabled: backend.voice.ttsEngine === "piper" || backend.voice.ttsEngine === "chirp3"; onMoved: backend.voice.setPlayback(value,backend.voice.volume) }
        Text { visible: backend.voice.ttsEngine === "pocket"; text: "Pocket TTS doğal hızında çalışır; hız ayarı Piper ve Google Chirp 3 HD motorlarında etkindir."; color: theme.muted }
        Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: backend.voice.microphoneStatus; color: theme.muted }
        Text { text: "Ne seslendirilsin?"; color: theme.textSecondary; font.bold: true }
        Repeater {
            model: [
                { key: "spokenReplies", label: "Sohbet yanıtlarını seslendir" },
                { key: "spokenTaskCompletions", label: "Görev bitince tek bir sesli bildirim (başarılı, kısmi veya başarısız)" },
                { key: "spokenAutomationNotifications", label: "Zamanlanmış görev ve arka plan işlem bildirimlerini seslendir" },
                { key: "spokenSecurityAlerts", label: "Kritik sistem sağlığı ve güvenlik uyarılarını seslendir" }
            ]
            delegate: UiSwitch {
                required property var modelData
                objectName: "speechPref_" + modelData.key
                Layout.fillWidth: true
                text: modelData.label
                checked: backend.voice.speechPreferences[modelData.key] === true
                onToggled: backend.voice.setSpeechPreference(modelData.key, checked)
            }
        }
        UiSwitch {
            objectName: "voiceStartupGreeting"
            Layout.fillWidth: true
            text: "Yaver penceresi gün içinde ilk kez açıldığında kısa sesli karşılama"
            enabled: backend.voice.enabled
            checked: backend.startupVoiceGreeting
            onToggled: backend.setStartupVoiceGreeting(checked)
        }
        Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 11; text: "Bir seçeneği kapatmak o anki seslendirmeyi durdurur ve bekleyen sesli bildirimleri siler. Pencereyi X ile kapatmak sesi susturur; tepsi, Muhafız ve zamanlanmış görevler çalışmaya devam eder." }
        UiCheck { id: detailed; objectName: "showAdvancedVoiceSettings"; text: "Detaylı ayarları göster"; checked: false }
        ColumnLayout {
            objectName: "advancedVoiceSettings"; visible: detailed.checked; Layout.fillWidth: true; spacing: 12
            Text { text: "Konuşma motoru"; color: theme.textSecondary }
            UiCombo { label: "Konuşma motoru"; objectName: "ttsEngineSelector"; Layout.fillWidth: true; model: ["Pocket TTS Turkish · Varsayılan", "Piper · Yedek", "Google Chirp 3 HD · Doğal Bulut"]; currentIndex: backend.voice.ttsEngine === "chirp3" ? 2 : (backend.voice.ttsEngine === "piper" ? 1 : 0); onActivated: backend.voice.selectEngine(currentIndex === 2 ? "chirp3" : (currentIndex === 0 ? "pocket" : "piper"), backend.voice.pocketVoice) }
            UiCombo { label: "Pocket sesi"; objectName: "pocketVoiceSelector"; Layout.fillWidth: true; visible: backend.voice.ttsEngine === "pocket"; model: ["male_1", "male_2", "male_3", "female_1", "female_2", "female_3"]; currentIndex: Math.max(0,model.indexOf(backend.voice.pocketVoice)); onActivated: backend.voice.selectEngine("pocket",currentText) }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: backend.voice.engineStatus; color: theme.muted }
            Text { text: "Konuşma tanıma motoru"; color: theme.textSecondary }
            UiCombo { label: "Konuşma tanıma motoru"; objectName: "sttEngineSelector"; Layout.fillWidth: true; model: ["Yerel · Whisper", "OpenAI API · Her kayıtta ücret/onay", "Otomatik · Önce yerel, bulut için açık onay"]; currentIndex: backend.voice.sttEngine === "openai" ? 1 : backend.voice.sttEngine === "auto" ? 2 : 0; onActivated: backend.voice.selectSttEngine(["local","openai","auto"][currentIndex]) }
            Text { text: "Yerel STT modeli ve dil"; color: theme.textSecondary }
            UiCombo { label: "Konuşma tanıma modeli"; id: sttModelChoice; objectName: "sttModelSelector"; Layout.fillWidth: true; model: backend.voice.sttModels; textRole: "name"; valueRole: "id"; currentIndex: backend.voice.sttModelIndex; displayText: currentIndex < 0 ? "Özel model yolu: " + backend.voice.sttModel : currentText }
            UiCombo { label: "Konuşma tanıma dili"; id: sttLanguageChoice; objectName: "sttLanguageSelector"; Layout.fillWidth: true; model: ["Türkçe · tr (önerilen)", "Otomatik dil algılama", "İngilizce · en"]; currentIndex: backend.voice.sttLanguage === "auto" ? 1 : backend.voice.sttLanguage === "en" ? 2 : 0 }
            ActionButton { text: "STT modelini ve dili uygula"; enabled: sttModelChoice.currentIndex >= 0; onClicked: backend.voice.selectSttModel(sttModelChoice.currentValue,["tr","auto","en"][sttLanguageChoice.currentIndex]) }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Mikrofon yalnızca başlattığın görüşmede açılır. Ses bu cihazda çözümlenir; metin seçili modele gönderilir. Cevap sırasında mikrofon kapalıdır. Model indirme ve ücretli bulut ses hizmeti otomatik açılmaz."; color: theme.muted; font.pixelSize: 12 }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.textSecondary; text: "Pocket TTS mevcut Python 3.12 ortamında ve yerel önbellekte çalışır; male_1 nötr ses varsayılandır. Whisper çok dilli yerel klasörü okur. Piper dfki medium yedek olarak korunur. Pocket model kartı CC BY 4.0, Piper ses veri kaynağı CC BY-NC-SA 4.0 bildirir; modeller uygulama paketine eklenmez ve otomatik indirilmez." }
            Flow {
                Layout.fillWidth: true; spacing: 8
                ActionButton { text: "Whisper kaynağını aç"; onClicked: backend.openSource("https://huggingface.co/Systran/faster-whisper-base") }
                ActionButton { text: "Piper kaynağını aç"; onClicked: backend.openSource("https://huggingface.co/rhasspy/piper-voices/tree/main/tr/tr_TR/dfki/medium") }
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text { text: "Mikrofon aygıtı"; color: theme.textSecondary }
                UiCombo { label: "Mikrofon aygıtı"; id: input; objectName: "voiceInputDevice"; Layout.fillWidth: true; model: backend.voice.inputs; currentIndex: indexOfValue(backend.voice.inputDevice); textRole: "name"; valueRole: "id"; onActivated: backend.voice.selectInputDevice(currentValue || "") }
            }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: backend.voice.microphoneStatus; color: theme.muted }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: backend.voice.setupStatus; color: theme.warning }
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap; visible: advancedModels.checked; text: "Whisper model klasörü (faster-whisper, çok dilli)"; color: theme.muted; font.pixelSize: 12 }
            SettingInput { id: stt; visible: advancedModels.checked; Layout.fillWidth: true; text: backend.voice.sttModel; placeholderText: "Yerel model klasörünün tam yolu" }
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap; visible: advancedModels.checked; text: "Piper Türkçe ses modeli (.onnx ve yanındaki .json)"; color: theme.muted; font.pixelSize: 12 }
            SettingInput { id: tts; visible: advancedModels.checked; Layout.fillWidth: true; text: backend.voice.ttsModel; placeholderText: "tr_TR-dfki-medium.onnx dosyasının tam yolu" }
            Flow {
                Layout.fillWidth: true; spacing: 8
                ActionButton { text: "Whisper klasörünü seç"; onClicked: { advancedModels.checked=true; whisperFolder.open() } }
                ActionButton { text: "Piper dosyasını seç"; onClicked: { advancedModels.checked=true; piperFile.open() } }
            }
            UiCheck { id: advancedModels; text: "Model yolları ve kurulum adımları"; checked: false }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Seçtiğin yolları ‘Ses ayarlarını kaydet’ ile uygula. Kaynak düğmeleri model sayfasını açar; uygulama indirme başlatmaz."; color: theme.muted; font.pixelSize: 11 }
            MessageBody { visible: advancedModels.checked; message: backend.voice.setupInstructions }
            ActionButton { text: "Kaydedilen modelleri denetle"; onClicked: backend.voice.checkModels() }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Konuşma bitiş beklemesi · Kısa duraklamalarda kayıt sürer"; color: theme.textSecondary }
            RowLayout {
                UiSlider { id: silence; Layout.fillWidth: true; from: 600; to: 3000; stepSize: 100; value: backend.voice.silenceMs }
                Text { text: (silence.value / 1000).toFixed(1) + " saniye"; color: theme.textSecondary }
            }
            Text { Layout.fillWidth: true; text: "Konuşma algılama eşiği · Düşük değer sessiz konuşmayı ve ortam sesini daha kolay algılar"; wrapMode: Text.WordWrap; color: theme.textSecondary }
            RowLayout {
                UiSlider { id: threshold; Layout.fillWidth: true; from: 0.005; to: 0.08; stepSize: 0.001; value: backend.voice.vadThreshold }
                Text { text: threshold.value.toFixed(3); color: theme.textSecondary }
            }
            UiProgress { Layout.fillWidth: true; from: 0; to: 1; value: backend.voice.inputLevel }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Mikrofon seviyesi yalnızca dinlerken gösterilir. Sesli görüşmede konuşma bölümleri en fazla 20 saniye işlenir. Yanıt bittikten sonra mikrofonun yeniden açılması için kısa bir ses sönme aralığı bırakılır. Görüşmeyi bitirerek mikrofonu kapatabilirsin."; color: theme.muted; font.pixelSize: 11 }
            UiCheck { id: spoken; visible: false; checked: backend.voice.speechPreferences.spokenReplies }
            GridLayout {
                Layout.fillWidth: true
                columns: width >= 540 ? 4 : 2
                Text { text: "Sesli yanıt"; color: theme.textSecondary }
                UiCombo { label: "Sesli yanıt uzunluğu"; id: voiceLength; objectName: "voiceResponseLength"; Layout.fillWidth: true; model: ["Kısa · 1–3 cümle", "Ayrıntılı"]; currentIndex: backend.voice.voiceResponseLength === "detailed" ? 1 : 0 }
                Text { text: "Yazılı yanıt"; color: theme.textSecondary }
                UiCombo { label: "Yazılı yanıt uzunluğu"; id: textLength; objectName: "textResponseLength"; Layout.fillWidth: true; model: ["Dengeli", "Kısa", "Ayrıntılı"]; currentIndex: ["balanced","short","detailed"].indexOf(backend.voice.textResponseLength) }
            }
            RowLayout {
                ActionButton {
                    text: "Ses ayarlarını kaydet"
                    onClicked: {
                        backend.voice.configure(stt.text, tts.text, speed.value, volume.value, spoken.checked)
                        backend.voice.configureDetection(Math.round(silence.value), threshold.value)
                        backend.voice.configureAnswers(voiceLength.currentIndex === 1 ? "detailed" : "short",["balanced","short","detailed"][textLength.currentIndex])
                        stt.text = backend.voice.sttModel
                        tts.text = backend.voice.ttsModel
                    }
                }
            }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: backend.voice.status; color: backend.voice.state === "error" ? theme.danger : theme.muted; font.pixelSize: 12 }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: backend.voice.wakeWordSetupInfo; color: theme.subtle; font.pixelSize: 11 }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Özgün sakin ses profili · Oyuncu klonlama yok · Perde kontrolü bu motorda sunulmuyor."; color: theme.subtle; font.pixelSize: 11 }
        }
    }
}
