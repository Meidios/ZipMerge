"""设计令牌：语义化颜色与度量，深浅两套值。

业务代码只引用语义令牌，不硬编码颜色 / 圆角 / 间距（见 PLAN 6.1）。
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from zipmerge.i18n import tr

DARK = "dark"
LIGHT = "light"
MODES: tuple[str, ...] = (DARK, LIGHT)

# Fixed theme colors, independent of Windows accent preferences.
DEFAULT_ACCENT = "#A8DDFD"
LIGHT_ACCENT = "#1C6096"


def _clamp(value: float) -> int:
    return max(0, min(255, int(round(value))))


def parse_hex(color: str) -> tuple[int, int, int]:
    text = color.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        raise ValueError(tr("无法解析颜色：{0}", repr(color)))
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def to_hex(rgb: tuple[float, float, float]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(_clamp(value) for value in rgb))


def mix(color_a: str, color_b: str, ratio: float) -> str:
    """按 ratio 从 color_a 向 color_b 混合（0 → a，1 → b）。"""
    first = parse_hex(color_a)
    second = parse_hex(color_b)
    return to_hex(tuple(first[i] + (second[i] - first[i]) * ratio for i in range(3)))


def lighten(color: str, ratio: float) -> str:
    return mix(color, "#FFFFFF", ratio)


def darken(color: str, ratio: float) -> str:
    return mix(color, "#000000", ratio)


def rgba(color: str, alpha: float) -> str:
    r, g, b = parse_hex(color)
    return f"rgba({r}, {g}, {b}, {max(0.0, min(1.0, alpha)):.2f})"


def luminance(color: str) -> float:
    """返回 WCAG 定义的 sRGB 相对亮度。"""

    def linear(channel: int) -> float:
        value = channel / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(channel) for channel in parse_hex(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def on_color(background: str) -> str:
    """返回叠加在给定背景上至少达到 WCAG AA 的黑 / 白文本色。"""
    background_luminance = luminance(background)
    white_contrast = 1.05 / (background_luminance + 0.05)
    return "#FFFFFF" if white_contrast >= 4.5 else "#000000"


def _contrast_ratio(color_a: str, color_b: str) -> float:
    lighter, darker = sorted((luminance(color_a), luminance(color_b)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def _visible_accent(accent: str, background: str, mode: str, minimum: float = 3.0) -> str:
    """仅在对比度不足时调整文字和细线的颜色。"""
    if _contrast_ratio(accent, background) >= minimum:
        return accent
    target = "#FFFFFF" if mode == DARK else "#000000"
    # 以 8-bit 色阶逐步靠近高对比端点；结果确定，且不会无谓改动已合格颜色。
    for step in range(1, 256):
        candidate = mix(accent, target, step / 255)
        if _contrast_ratio(candidate, background) >= minimum:
            return candidate
    return target


@dataclass(frozen=True)
class Palette:
    """一套语义颜色。"""

    mode: str
    base: str
    chrome: str
    layer: str
    card: str
    canvas: str
    hover: str
    pressed: str
    divider: str
    border_subtle: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_disabled: str
    disabled_fill: str
    disabled_edge: str
    accent: str
    accent_edge: str
    accent_text: str
    link: str
    accent_hover: str
    accent_pressed: str
    on_accent: str
    danger: str
    danger_bg: str
    warning: str
    success: str
    waveform: str
    source_badge: str
    selection: str
    selection_solid: str
    selection_on_card: str
    scrollbar: str
    tooltip: str


@dataclass(frozen=True)
class Metrics:
    """间距 / 圆角 / 字号 / 行高 / 动效时长。"""

    radius_small: int = 5
    radius_control: int = 7
    radius_panel: int = 9
    radius_section: int = 12
    space_xs: int = 4
    space_tight: int = 6
    space_sm: int = 8
    space_inline: int = 10
    space_md: int = 12
    settings_card_gap: int = 14
    settings_service_icon: int = 30
    space_lg: int = 16
    space_xl: int = 24
    font_small: int = 12
    font_note: int = 13
    font_body: int = 14
    font_subtitle: int = 17
    font_history: int = 18
    font_dialog: int = 19
    font_title: int = 20
    note_line_height: int = 21
    prose_line_height: int = 23
    caption_height: int = 34
    dialog_caption_height: int = 38
    settings_title_inset: int = 24
    settings_body_inset: int = 13
    settings_label_gap: int = 7
    settings_button_width: int = 64
    settings_field_width: int = 150
    settings_segment_width: int = 84
    settings_segment_inset: int = 3
    toolbar_height: int = 58
    toolbar_inset: int = 18
    history_button_width: int = 40
    history_button_height: int = 26
    menu_header_width: int = 56
    menu_header_height: int = 26
    menu_face_left: int = 5
    menu_face_right: int = 9
    menu_header_padding: int = 7
    menu_row_width: int = 168
    menu_row_height: int = 22
    menu_mark_width: int = 20
    caption_button_width: int = 46
    caption_button_height: int = 30
    session_close_width: int = 32
    nav_icon: int = 17
    nav_width: int = 160
    nav_tile_margin: int = 2
    nav_tile_padding_x: int = 13
    nav_tile_padding_y: int = 10
    row_height: int = 32
    control_height: int = 32
    icon_sm: int = 14
    icon_md: int = 18
    icon_lg: int = 22
    duration_panel: int = 200
    duration_tab: int = 150
    duration_drop: int = 120
    duration_toast: int = 200
    pointer_light_radius: int = 64
    pointer_light_alpha: int = 43
    duration_pointer_light: int = 140


SOURCE_MARKERS = ("#629AC0", "#A08DB8", "#6FA58D", "#B38D67", "#B78298")
SELECTION_STRIPE = 3

COMFORTABLE = Metrics()


#: 界面字号缩放（百分数）的可用范围与默认值；设置页与主题服务共用同一套边界
FONT_SCALE_MIN = 80
FONT_SCALE_MAX = 150
FONT_SCALE_STEP = 5
DEFAULT_FONT_SCALE = 100


def clamp_font_scale(percent: object) -> int:
    """把任意输入收敛到合法缩放百分比，非法值回落到默认值。"""
    try:
        value = int(round(float(percent)))
    except (TypeError, ValueError):
        return DEFAULT_FONT_SCALE
    return max(FONT_SCALE_MIN, min(FONT_SCALE_MAX, value))


def _scale_font(size: int, percent: int) -> int:
    return max(1, int(round(size * percent / 100)))


def metrics_for_font_scale(font_scale: int = DEFAULT_FONT_SCALE) -> Metrics:
    """固定舒适间距，仅缩放字号。"""
    base = COMFORTABLE
    scale = clamp_font_scale(font_scale)
    if scale == DEFAULT_FONT_SCALE:
        return base
    return replace(
        base,
        font_small=_scale_font(base.font_small, scale),
        font_note=_scale_font(base.font_note, scale),
        font_body=_scale_font(base.font_body, scale),
        font_subtitle=_scale_font(base.font_subtitle, scale),
        font_history=_scale_font(base.font_history, scale),
        font_dialog=_scale_font(base.font_dialog, scale),
        font_title=_scale_font(base.font_title, scale),
    )


def palette_for(mode: str) -> Palette:
    """固定主题配色，微暖灰浅色使用深蓝操作色与不透明选中底色。"""
    if mode == LIGHT:
        selection = "#AFD1EC"
        return Palette(
            mode=LIGHT,
            base="#CDCAC5",
            chrome="#DAD7D2",
            layer="#E6E3DE",
            card="#F4F2EE",
            canvas="#D1CEC9",
            hover="#E2DFDA",
            pressed="#C8C4BE",
            divider="#ADA9A3",
            border_subtle="#ADA9A3",
            border_strong="#6D6B68",
            text_primary="#242526",
            text_secondary="#494947",
            text_disabled="#75736F",
            disabled_fill="#CECBC6",
            disabled_edge="#B7B4AF",
            accent=LIGHT_ACCENT,
            accent_edge=LIGHT_ACCENT,
            accent_text="#104D79",
            link="#104D79",
            accent_hover="#174E7F",
            accent_pressed="#103D64",
            on_accent=on_color(LIGHT_ACCENT),
            danger="#A42933",
            danger_bg=rgba("#A42933", 0.10),
            warning=_visible_accent("#8A5B00", "#C8C4BE", LIGHT, 4.5),
            success=_visible_accent("#217450", "#C8C4BE", LIGHT, 4.5),
            waveform="#145D4B",
            source_badge="#3F719D",
            selection=selection,
            selection_solid=selection,
            selection_on_card=selection,
            scrollbar=rgba("#494947", 0.30),
            tooltip="#F4F2EE",
        )
    layer, card = "#202022", "#252628"
    selection_alpha = 0.18
    return Palette(
        mode=DARK,
        base="#141416",
        chrome="#1B1B1D",
        layer=layer,
        card=card,
        canvas="#18181A",
        hover="#2A2B2E",
        pressed="#18181A",
        divider="#34373C",
        border_subtle="#34373C",
        border_strong="#44484E",
        text_primary="#ECEEF1",
        text_secondary="#A5AAB2",
        text_disabled="#6E747C",
        disabled_fill="#141416",
        disabled_edge="#34373C",
        accent=DEFAULT_ACCENT,
        accent_edge=DEFAULT_ACCENT,
        accent_text=DEFAULT_ACCENT,
        link=DEFAULT_ACCENT,
        accent_hover=lighten(DEFAULT_ACCENT, 0.14),
        accent_pressed=darken(DEFAULT_ACCENT, 0.12),
        on_accent=on_color(DEFAULT_ACCENT),
        danger="#E04F4F",
        danger_bg=rgba("#E04F4F", 0.16),
        warning="#E0AE4A",
        success="#3CCE76",
        waveform="#92AFC5",
        source_badge="#477FA8",
        selection=rgba(DEFAULT_ACCENT, selection_alpha),
        selection_solid=mix(layer, DEFAULT_ACCENT, selection_alpha),
        selection_on_card=mix(card, DEFAULT_ACCENT, selection_alpha),
        scrollbar="#4E5258",
        tooltip=layer,
    )
