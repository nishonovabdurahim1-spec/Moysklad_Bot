"""Mini App ranglari: brend palitrasi bitta joyda va matn hamma yuzada o'qiladigan kontrastda bo'lishi kerak."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "webapp" / "static"
# Ilova manbasi bir nechta faylda: ranglar app.css da, Telegram sozlamalari js/ da — hammasi birga tekshiriladi
HTML = "\n".join(f.read_text(encoding="utf-8") for f in [STATIC / "app.css", STATIC / "index.html", *sorted((STATIC / "js").glob("*.js"))])


def css_var(name: str) -> str:
    m = re.search(rf"--{name}:\s*(#[0-9A-Fa-f]{{6}})", HTML)
    assert m, f"--{name} palitrada topilmadi"
    return m.group(1).upper()


def rgb(h: str) -> tuple[int, int, int]:
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def mix(a: str, b: str, pct_a: float) -> str:
    """CSS color-mix(in srgb, a pct%, b) ning hisobi."""
    return "#" + "".join(f"{round(x * pct_a / 100 + y * (100 - pct_a) / 100):02X}" for x, y in zip(rgb(a), rgb(b), strict=True))


def luminance(h: str) -> float:
    def f(v: float) -> float:
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = rgb(h)
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


NAVY, CREAM, CORAL, CARD, VIO = "#1E1B4B", "#F6F3FF", "#FF7A3D", "#FFFFFF", "#6C4DF6"


def test_brand_palette_values():
    assert (css_var("navy"), css_var("cream"), css_var("coral"), css_var("vio")) == (NAVY, CREAM, CORAL, VIO)


def test_derived_colors_use_the_formulas_checked_below():
    """CSS dagi formulalar o'zgarsa, quyidagi kontrast hisoblari ham yangilanishi shart."""
    for formula in (
        "--hint:color-mix(in srgb,var(--navy) 70%,var(--cream))",
        "--coral-hi:color-mix(in srgb,var(--coral) 74%,#fff)",
        "--coral-lo:color-mix(in srgb,var(--coral) 92%,var(--navy))",
        "--navy-hi:color-mix(in srgb,var(--navy) 62%,#7C5CFF)",
        "--sand:color-mix(in srgb,var(--cream) 70%,#FFB58A)",
        "--vio-lo:color-mix(in srgb,var(--vio) 86%,var(--navy))",
    ):
        assert formula in HTML, f"formula topilmadi yoki o'zgargan: {formula}"
    assert css_var("bg") == CARD


def test_text_is_readable_on_every_surface():
    assert contrast(NAVY, CREAM) >= 7, "asosiy matn / sahifa foni"
    assert contrast(NAVY, CARD) >= 7, "asosiy matn / kartochka"
    hint = mix(NAVY, CREAM, 70)
    assert contrast(hint, CARD) >= 4.5 and contrast(hint, CREAM) >= 4.5, "ikkinchi darajali matn"


def test_coral_buttons_and_active_menu_keep_navy_text_readable():
    coral_hi, coral_lo = mix(CORAL, "#FFFFFF", 74), mix(CORAL, NAVY, 92)
    for bg in (coral_hi, CORAL, coral_lo):   # gradient butun uzunligi bo'ylab
        assert contrast(NAVY, bg) >= 4.5, f"navy matn / {bg}"


def test_dark_tiles_and_total_banner_keep_cream_text_readable():
    navy_hi = mix(NAVY, "#7C5CFF", 62)
    assert contrast(CREAM, NAVY) >= 7 and contrast(CREAM, navy_hi) >= 4.5, "Kirim plitkasi va 'Jami' paneli"


def test_sand_tile_keeps_navy_text_readable():
    sand = mix(CREAM, "#FFB58A", 70)
    sand_dark = mix(sand, "#E6A97E", 68)
    assert contrast(NAVY, sand) >= 4.5 and contrast(NAVY, sand_dark) >= 4.5, "Списание plitkasi"


def test_violet_tile_stats_and_badge_keep_white_text_readable():
    """Zakaz plitkasi, statistika kartalari va tab belgisi: binafsha ustida oq matn."""
    vio_lo = mix(VIO, NAVY, 86)
    for bg in (VIO, vio_lo):
        assert contrast("#FFFFFF", bg) >= 4.5, f"oq matn / {bg}"


def test_count_pill_keeps_navy_text_readable():
    pill_bg = mix(VIO, CARD, 16)                      # .cnt foni (kartochka ustida)
    assert contrast(NAVY, pill_bg) >= 7


def test_orange_theme_is_readable_too():
    """🎨 tugmasi bilan yoqiladigan apelsin mavzusi."""
    navy, cream, coral = "#2B1708", "#FFF3EA", "#FF6B2C"
    assert 'html[data-theme="orange"]' in HTML and f"--navy:{navy}" in HTML
    assert contrast(navy, cream) >= 7 and contrast(navy, CARD) >= 7
    hint = mix(navy, cream, 70)
    assert contrast(hint, CARD) >= 4.5 and contrast(hint, cream) >= 4.5
    for bg in (mix(coral, "#FFFFFF", 74), coral, mix(coral, navy, 92)):
        assert contrast(navy, bg) >= 4.5, f"navy matn / {bg}"      # tugma va faol menyu
    assert contrast(mix(navy, "#C2763C", 66), cream) >= 4.5         # 'Jami' paneli matni


def test_telegram_theme_does_not_override_brand_colors():
    assert "--tg-theme-" not in HTML, "Telegram mavzusi brend ranglarini buzmasligi kerak"


def test_telegram_window_matches_the_cream_page():
    assert '["setHeaderColor", "#F6F3FF"]' in HTML and '["setBackgroundColor", "#F6F3FF"]' in HTML
