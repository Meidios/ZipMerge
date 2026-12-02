"""FrameNote's bundled UI faces and OpenType numeric styles."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QColorSpace, QFont, QFontDatabase, QImage, QPainter

from ...util.paths import asset_path

# 内置字体缺失时的系统回退，仅用于极端情况。
UI_FAMILY_FALLBACK = "Microsoft YaHei UI"

MONO_CANDIDATES: tuple[str, ...] = (
    "Cascadia Mono",
    "Cascadia Code",
    "Consolas",
    "Courier New",
)

_UI_SOURCES: tuple[tuple[str, str], ...] = (
    ("latin", "Inter-Regular.ttf"),
    ("latin", "Inter-Medium.ttf"),
    ("latin", "Inter-SemiBold.ttf"),
    ("latin", "Inter-Bold.ttf"),
    ("ui", "NotoSansSC.ttf"),
)

_registered: dict[str, str] = {}


def register_fonts() -> dict[str, str]:
    """把内置字体注册进 QFontDatabase，返回逻辑别名到实际 family 的映射。"""
    if _registered:
        return dict(_registered)
    for alias, filename in _UI_SOURCES:
        path = asset_path("fonts", filename)
        if not path.exists():
            continue
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id == -1:
            continue
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            _registered.setdefault(alias, families[0])
    return dict(_registered)


def ui_family() -> str:
    """界面正文字体族。"""
    register_fonts()
    return _registered.get("ui") or UI_FAMILY_FALLBACK


@lru_cache(maxsize=1)
def mono_family() -> str:
    """文本 / 代码预览的等宽字体族。"""
    available = set(QFontDatabase.families())
    for name in MONO_CANDIDATES:
        if name in available:
            return name
    return MONO_CANDIDATES[-1]


def ui_font(size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    cjk = ui_family()
    font = QFont([_registered.get("latin", "Segoe UI"), cjk])
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setPixelSize(size)
    font.setWeight(weight)
    return font


@lru_cache(maxsize=32)
def _text_ramp(ink, surface):
    # WPF composites small glyphs in linear light. Encoded-sRGB blending
    # makes the same font outlines visibly thinner on dark surfaces.
    srgb = QColorSpace(QColorSpace.NamedColorSpace.SRgb)
    linear = QColorSpace(QColorSpace.NamedColorSpace.SRgbLinear)
    decode = srgb.transformationToColorSpace(linear)
    encode = linear.transformationToColorSpace(srgb)
    background = decode.map(QColor(surface)).getRgbF()[:3]
    foreground = decode.map(QColor(ink)).getRgbF()[:3]
    table = [0]  # Leave the underlying surface untouched outside the glyph.
    for coverage in range(1, 256):
        channels = [a + (b - a) * coverage / 255 for a, b in zip(background, foreground)]
        table.append(encode.map(QColor.fromRgbF(*channels)).rgb())
    return table


@lru_cache(maxsize=128)
def _label_image(text, font, size, flags, ink, surface, ratio):
    image = QImage(size * ratio, QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.GlobalColor.transparent)
    font = QFont(font)
    font.setStyleStrategy(font.styleStrategy() | QFont.StyleStrategy.NoSubpixelAntialias)
    with QPainter(image) as painter:
        painter.setFont(font)
        painter.setPen(QColor(ink))
        painter.drawText(QRect(0, 0, size.width(), size.height()), flags, text)
    image = image.convertToFormat(QImage.Format.Format_Alpha8)
    image.reinterpretAsFormat(QImage.Format.Format_Indexed8)
    image.setColorTable(_text_ramp(ink, surface))
    return image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def draw_ui_label(painter, rect, text, flags, ink, surface):
    """Draw a single UI label using the same grayscale coverage as the title menus."""
    if not rect.isEmpty():
        image = _label_image(text, painter.font(), rect.size(), flags, ink, surface, painter.device().devicePixelRatioF())
        painter.drawImage(rect.x(), rect.y() - 1, image)


def tabular_font(base: QFont) -> QFont:
    """Keep the surrounding UI face and give every digit the same advance."""
    font = QFont(base)
    font.setFeature(QFont.Tag("tnum"), 1)
    return font


def mono_font(size: int, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    font = QFont(mono_family(), size)
    font.setWeight(weight)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font
