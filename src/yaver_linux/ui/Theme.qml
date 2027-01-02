import QtQuick
QtObject {
    // Three palettes: Obsidian Black (default; calm near-black surfaces, cyan accent), Classic Blue (the original
    // palette) and Kumtaşı / Sandstone (original light theme: sand-paper surfaces, navy ink, terracotta accent).
    readonly property string name: (typeof backend !== "undefined" && backend !== null && typeof backend.themeName === "string") ? backend.themeName : "obsidian"
    readonly property bool sandstone: name === "sandstone"
    readonly property bool light: sandstone
    // Kept for existing components: "obsidian" means a theme-derived palette (every theme but Classic Blue).
    readonly property bool obsidian: name !== "classic_blue"
    function pick(obsidianValue, blueValue, sandstoneValue) {
        return name === "classic_blue" ? blueValue : (name === "sandstone" ? sandstoneValue : obsidianValue)
    }

    readonly property color background: pick("#1B2023", "#080f19", "#EFE9DD")
    readonly property color windowBg: pick("#1B2023", "#0b1220", "#EFE9DD")
    readonly property color sidebar: pick("#13171A", "#0b1420", "#E7DFD0")
    readonly property color titleBarBg: pick("#13171A", "#080f19", "#E7DFD0")
    readonly property color titleBarText: pick("#B8C1BD", "#cbd5e1", "#2C3442")
    readonly property color titleBarIcon: pick("#9AA5A0", "#94a3b8", "#4A5262")
    readonly property color titleBarIconHover: pick("#E7EBE8", "#f8fafc", "#111827")
    readonly property color titleBarBtnHover: pick("#262D31", "#1b2b3e", "#DBD1C0")
    readonly property color surface: pick("#21272A", "#111e2e", "#FBF8F2")
    readonly property color surfaceAlt: pick("#1B2023", "#0e1b29", "#F5F0E6")
    readonly property color raised: pick("#262D31", "#132536", "#FFFFFF")
    readonly property color inputBg: pick("#161B1D", "#0c1826", "#FFFDF8")
    readonly property color codeBg: pick("#161B1D", "#0b1523", "#F3EDE2")
    readonly property color buttonBg: pick("#2B3337", "#102b39", "#F2EBDF")
    readonly property color buttonHover: pick("#353F44", "#1b2b3e", "#E9DFCF")
    readonly property color buttonDisabled: pick("#1F2528", "#172131", "#ECE6DA")
    readonly property color border: pick("#30383C", "#294256", "#D3C7B3")
    readonly property color borderSubtle: pick("#2A3135", "#1e2b3d", "#E3DACB")
    readonly property color borderStrong: pick("#465156", "#365365", "#B9AA92")
    readonly property color accent: pick("#22D3EE", "#39d9eb", "#A8401A")
    readonly property color accentSoft: pick("#67E8F9", "#8beaf0", "#C0552B")
    readonly property color accentBorder: pick("#2A5C66", "#285363", "#E0B49C")
    readonly property color text: pick("#E7EBE8", "#e4eef7", "#1C2433")
    readonly property color textSecondary: pick("#B8C1BD", "#b7cbdc", "#384255")
    readonly property color muted: pick("#A8B3AE", "#91a8bb", "#555D6C")
    // At least 4.5:1 on every surface up to "raised"; it carries small texts such as times and hints.
    readonly property color subtle: pick("#A0ABA6", "#768da6", "#5C6370")
    readonly property color navActiveTop: pick("#262D31", "#155362", "#F6E6DA")
    readonly property color navActiveBottom: pick("#21272A", "#102d3d", "#F1DCCC")
    readonly property color navHover: pick("#1B2023", "#122535", "#EAE1D2")
    readonly property color userBubbleTop: pick("#2B3337", "#144857", "#F5E3D5")
    readonly property color userBubbleBottom: pick("#262D31", "#0d2e3d", "#F0DACA")
    readonly property color userBubbleBorder: pick("#3E494E", "#2a7183", "#DDB79E")
    readonly property color assistantBubbleTop: pick("#21272A", "#122231", "#FFFDF9")
    readonly property color assistantBubbleBottom: pick("#1F2528", "#0c1825", "#FAF6EE")
    readonly property color assistantBubbleBorder: pick("#30383C", "#253b50", "#DCD0BD")
    readonly property color mottoTop: pick("#1B2023", "#142a39", "#F3EADC")
    readonly property color mottoBottom: pick("#161B1D", "#0a1723", "#ECE1D0")
    readonly property color danger: pick("#F59C90", "#eaa4b2", "#A61E14")
    readonly property color dangerBg: pick("#35272A", "#34232e", "#FBE9E5")
    readonly property color dangerBgBottom: pick("#2D2326", "#201d2c", "#F7DED8")
    readonly property color dangerBorder: pick("#6E3D45", "#664052", "#E3ADA3")
    readonly property color warning: pick("#F5B942", "#dfc58f", "#8A4B05")
    readonly property color success: pick("#34D399", "#62e4cf", "#16693F")
    readonly property color selectedBg: pick("#26343A", "#163445", "#F5E4D7")
    readonly property color rootAccent: pick("#B8C1BD", "#8beaf0", "#7A3A1C")
    readonly property color rootText: pick("#E7EBE8", "#e4eef7", "#1C2433")
    readonly property color rootConfirm: pick("#2B3337", "#163445", "#F1E1D4")
    readonly property color accentTextOn: pick("#05191F", "#05191F", "#FFF8F1")
    // The icon of a filled button that cannot be pressed now.
    readonly property color accentDisabledInk: pick("#A0ABA6", "#05191F", "#FFF8F1")
    readonly property color primaryHover: pick("#353F44", "#2E2E2E", "#F3ECE1")
    readonly property color dangerHover: pick("#432D31", "#2E191B", "#F6D9D2")
    readonly property color chartGrid: pick("#30383C", "#262626", "#DDD3C3")
    readonly property color chartLine: pick("#22D3EE", "#22D3EE", "#A8401A")
    readonly property color weatherSnowBorder: pick("#2B4A62", "#2B4A62", "#9DB7CC")
    readonly property color weatherNowBg: pick("#152B3C", "#152B3C", "#E3EEF6")
    readonly property color weatherNowBorder: pick("#38BDF8", "#38BDF8", "#2F6E9B")
    readonly property color weatherNowText: pick("#7DD3FC", "#7DD3FC", "#1F5A82")
    readonly property color weatherRainBg: pick("#183042", "#183042", "#E6EEF4")
    readonly property color weatherRainText: pick("#93C5FD", "#93C5FD", "#2A5E8C")
    // Informational (non-alarm) tone: the accent on the dark themes, a calm navy on Kumtaşı so it never
    // reads like the terracotta/red of critical states.
    readonly property color info: pick("#22D3EE", "#39d9eb", "#1F5A82")
    // The full-screen Yaver page stays dark in every theme; only its dark theme follows the surfaces above.
    readonly property color stageTop: pick("#0A0C0E", "#030712", "#030712")
    readonly property color stageMid: pick("#101417", "#061024", "#061024")
    readonly property color stageBottom: pick("#0A0C0E", "#02040a", "#02040a")
    readonly property color stageCard: pick("#171C1F", "#0b1326", "#0b1326")
    readonly property color stageText: "#E7EBE8"
    readonly property color stageMuted: "#A8B3AE"
    readonly property color stageAccent: pick("#22D3EE", "#39d9eb", "#22D3EE")
    readonly property color stagePanel: pick("#21272A", "#0b1326", "#0b1326")
    readonly property color stageButton: pick("#2B3337", "#111c33", "#111c33")
    readonly property color stageButtonQuiet: pick("#262D31", "#0f172a", "#0f172a")
    readonly property color stageButtonHover: pick("#353F44", "#1e293b", "#1e293b")
    readonly property color stageButtonOn: pick("#26343A", "#162a4a", "#162a4a")
    readonly property color stageMic: pick("#2B3337", "#162038", "#162038")
    readonly property color stageSteer: pick("#2B3337", "#11243d", "#11243d")
    readonly property color stageBorder: pick("#465156", "#334155", "#334155")
    readonly property color dropVeil: pick("#E013171A", "#DB0A121C", "#E6F5F0E6")
    readonly property color overlay: pick("#A6000000", "#A6000000", "#66201A12")
    // Controls carry no outline: how strongly a surface stands out tells what it is. "soft" for the many quiet ones, "firm" for the
    // ordinary ones, the accent for the one main action. An outline means keyboard focus, a text field or a warning.
    readonly property color controlSoft: pick("#14FFFFFF", "#26508FB0", "#0F1C2433")
    readonly property color controlFirm: pick("#24FFFFFF", "#40508FB0", "#1A1C2433")
    readonly property color controlHover: pick("#33FFFFFF", "#595E9CBE", "#291C2433")
    readonly property int radiusControl: 10
    readonly property int radius: 14
    readonly property int radiusCard: 16
    readonly property int cardPadding: 20
    readonly property int tilePadding: 16
    readonly property int spaceSmall: 8
    readonly property int spaceMedium: 12
    readonly property int controlHeight: 38
    readonly property int fontSmall: 12
    readonly property int fontBody: 13
    readonly property int fontHeading: 15
    readonly property int fontTitle: 18
    readonly property int fontDisplay: 22
    readonly property int fontGreeting: 28  // the one line that greets, nowhere else
    readonly property int motion: typeof backend !== "undefined" && backend.reducedMotion ? 0 : 145
    readonly property int gap: 14
}
