"""Paletas de color de la interfaz: oscura y clara.

Los nombres se conservan de la versión anterior (BLUE es ahora el color de
acento, violeta) para no cambiar todo el código que ya los usa. Los textos
secundarios (TEXT2, TEXT3) tienen más contraste que antes: TEXT3 cumple al
menos 4.5:1 sobre el fondo en ambos temas.
"""

GRADIENT = ["#8B5CF6", "#EC4899", "#F59E0B", "#10B981", "#0EA5E9"]

DARK = dict(
    NAME="dark",
    BG="#0B1020", PANEL="#151B2E", PANEL2="#1F2740", BORDER="#303B5E",
    TEXT="#F8FAFC", TEXT2="#DCE3F1", TEXT3="#A3AEC8",
    BLUE="#8B5CF6", BLUE_DIM="#7C3AED", ON_ACCENT="#FFFFFF", SEL_BG="#3B2F6B",
    GREEN_TEXT="#6EE7A8", GREEN_BG="#0E3A26", GREEN_DIM="#0E3A26",
    RED_TEXT="#FDA4AF", RED_BG="#4A1020", RED_DIM="#4A1020",
    YELLOW_TEXT="#FCD34D", YELLOW_BG="#3F2D08", YELLOW_DIM="#3F2D08",
    GOLD="#FBBF24", GOLD_BG="#3A2A06", SKY="#7DD3FC", SKY_BG="#0C2F45",
    PINK="#F472B6",
    CUT_RELEVANT="#0A2418", CUT_REDUNDANT="#2C0C14", CUT_CONTEXTUAL="#2A1E06",
    DROP_HOVER="#221B45", SCROLL="#56628A", DISABLED_BG="#252D47", DISABLED_FG="#8790AB",
    CANCEL_BG="#4A1020", CANCEL_HOVER="#6B1730",
    # forma de onda
    CLS_RELEVANT="#34D399", CLS_REDUNDANT="#FB7185", CLS_CONTEXTUAL="#FBBF24",
    CLS_PENDING="#8B5CF6", CUT_WAVE="#4B5575",
    WAVE_SEL="#2A2350", PLAYHEAD="#FFFFFF", HOVER_LINE="#A3AEC8", SEG_LINE="#3E4A6E",
    GOLD_BAND="#FBBF24", SKIP_BAND="#FB7185", START_LINE="#38BDF8",
    BADGES={
        "claude_cli": ("#F5B39A", "#3B1A10"), "anthropic_api": ("#F5B39A", "#3B1A10"),
        "openai_api": ("#6EE7B7", "#022C22"), "gemini_api": ("#A5B4FC", "#1E1B4B"),
        "cloud": ("#93C5FD", "#172554"), "lm_studio": ("#FDBA74", "#431407"),
        "bedrock": ("#FCD34D", "#3F2D08"), "local": ("#6EE7A8", "#0E3A26"),
    },
)

LIGHT = dict(
    NAME="light",
    BG="#F3F5FB", PANEL="#FFFFFF", PANEL2="#EEF1F8", BORDER="#D3D9E7",
    TEXT="#0B1220", TEXT2="#2B364D", TEXT3="#525C75",
    BLUE="#7C3AED", BLUE_DIM="#6D28D9", ON_ACCENT="#FFFFFF", SEL_BG="#E4DBFF",
    GREEN_TEXT="#0F6B3B", GREEN_BG="#DCFCE7", GREEN_DIM="#DCFCE7",
    RED_TEXT="#A3122F", RED_BG="#FFE4E8", RED_DIM="#FFE4E8",
    YELLOW_TEXT="#874B00", YELLOW_BG="#FEF3C7", YELLOW_DIM="#FEF3C7",
    GOLD="#A15C07", GOLD_BG="#FEF3C7", SKY="#0369A1", SKY_BG="#E0F2FE",
    PINK="#BE185D",
    CUT_RELEVANT="#F0F7F2", CUT_REDUNDANT="#FBF0F2", CUT_CONTEXTUAL="#FBF6EA",
    DROP_HOVER="#F1ECFF", SCROLL="#A7B0C6", DISABLED_BG="#E3E7F0", DISABLED_FG="#7D869C",
    CANCEL_BG="#FFE4E8", CANCEL_HOVER="#FECDD3",
    CLS_RELEVANT="#16A34A", CLS_REDUNDANT="#E11D48", CLS_CONTEXTUAL="#D97706",
    CLS_PENDING="#7C3AED", CUT_WAVE="#B8C0D2",
    WAVE_SEL="#ECE5FF", PLAYHEAD="#0B1220", HOVER_LINE="#525C75", SEG_LINE="#C9D0DF",
    GOLD_BAND="#F59E0B", SKIP_BAND="#F43F5E", START_LINE="#0284C7",
    BADGES={
        "claude_cli": ("#9A3412", "#FFEDD5"), "anthropic_api": ("#9A3412", "#FFEDD5"),
        "openai_api": ("#047857", "#D1FAE5"), "gemini_api": ("#4338CA", "#E0E7FF"),
        "cloud": ("#1D4ED8", "#DBEAFE"), "lm_studio": ("#C2410C", "#FFEDD5"),
        "bedrock": ("#92400E", "#FEF3C7"), "local": ("#0F6B3B", "#DCFCE7"),
    },
)

THEMES = {"dark": DARK, "light": LIGHT}
