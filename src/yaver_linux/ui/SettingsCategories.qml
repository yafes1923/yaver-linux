pragma Singleton
import QtQuick

// The sections of Settings, in their fixed order. Settings and the command palette read the same list.
QtObject {
    readonly property var list: [
        {key: "general", title: "Genel", subtitle: "Kişisel tercihler, hafıza ve arka plan araştırması", keywords: "oturum başlangıç sistem tepsisi bildirim konum dil proaktif öneri sabah brifingi sessiz saatler bilgi merkezi belge indeks arka plan araştırma", glyph: "settings"},
        {key: "accounts", title: "Hesaplar ve Abonelikler", subtitle: "ChatGPT aboneliği, OpenAI API bağlantısı ve model seçimi", keywords: "hesap giriş çıkış codex antigravity acp gemini openrouter api anahtarı kota model yedek sağlayıcı", glyph: "key"},
        {key: "voice", title: "Sesli Asistan", subtitle: "Ses motorları, mikrofon algılama ve konuşma tercihleri", keywords: "sesli karşılama konuşma sesi ses motoru mikrofon hoparlör uyan uyandırma yankı ses tanıma tts stt", glyph: "mic"},
        {key: "appearance", title: "Görünüm", subtitle: "Tema seçimi, animasyon kalitesi ve küre tercihleri", keywords: "açık koyu tema hareket fps küre animasyon", glyph: "layers"},
        {key: "internet", title: "İnternet", subtitle: "Arama sağlayıcı önceliği, kotalar ve bağlantı ayarları", keywords: "arama ağ brave searxng hava durumu internet", glyph: "globe"},
        {key: "privacy", title: "Gizlilik ve Güvenlik", subtitle: "İzinler, veri saklama tercihleri, çalışma modu koruması ve yerel tanılama", keywords: "yasak yasaklar asla kaldır ekran paylaşımı portal masaüstü izni konum root izin gizlilik geçmiş verileri saklama denetim tanılama", glyph: "shield"},
        {key: "updates", title: "Bileşen Güncellemeleri", subtitle: "Kurulu sürümler, karşılaştırma ve geri dönüş", keywords: "bileşen güncelleme sürüm güncelle güncelleştirme geri dönüş", glyph: "layers"},
        {key: "learning_performance", title: "Öğrenme ve Performans", subtitle: "Otomatik öğrenme, sistem kaynak koruması, bakım ve saklama süreleri", keywords: "öğrenme bellek ram cpu oyun duraklat otomatik sil kalıcı silme bakım ders beceri kaynak tüketimi", glyph: "bulb"},
        {key: "about", title: "Hakkında", subtitle: "Sürüm bilgisi, uygulama güncellemeleri, lisans ve geri bildirim", keywords: "sürüm lisans uygulama güncellemesi uygulamayı güncelle geri bildirim", glyph: "info"}
    ]

    function indexOf(key) {
        for (var i = 0; i < list.length; i++) if (list[i].key === key) return i
        return -1
    }
}
