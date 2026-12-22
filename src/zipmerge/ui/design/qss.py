"""由设计令牌生成全局 QSS。

颜色 / 圆角 / 间距 / 字号全部来自 :mod:`tokens`，本模块不硬编码任何具体值；
业务代码只给控件打 ``variant`` / ``role`` 动态属性，样式集中在这里维护。
"""

from __future__ import annotations

from string import Template
from typing import Mapping

from .tokens import Metrics, Palette, on_color, rgba

# QSS 里需要字形图片的子控件（QSS 不支持 data URI，也不认字体字形，只能用 PNG 路径）。
GLYPH_TOKENS: tuple[str, ...] = (
    "check",
    "menu_check",
    "chevron_down",
    "chevron_up",
    "chevron_right",
    "branch_right",
    "branch_down",
    "radio",
    "close",
)


def token_map(
    palette: Palette,
    metrics: Metrics,
    *,
    ui_family: str = "Segoe UI",
    mono_family: str = "Consolas",
    icon_family: str = "FluentSystemIcons-Regular",
    glyph_urls: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """把令牌对象摊平成 QSS 模板变量。"""
    tokens: dict[str, str] = {
        "ui_family": ui_family,
        "mono_family": mono_family,
        "icon_family": icon_family,
        # 颜色
        "base": palette.base,
        "chrome": palette.chrome,
        "layer": palette.layer,
        "card": palette.card,
        "canvas": palette.canvas,
        "hover": palette.hover,
        "pressed": palette.pressed,
        "divider": palette.divider,
        "border_subtle": palette.border_subtle,
        "border_strong": palette.border_strong,
        "text_primary": palette.text_primary,
        "text_secondary": palette.text_secondary,
        "text_disabled": palette.text_disabled,
        "disabled_fill": palette.disabled_fill,
        "disabled_edge": palette.disabled_edge,
        "accent": palette.accent,
        "accent_edge": palette.accent_edge,
        "accent_text": palette.accent_text,
        "link": palette.link,
        "accent_hover": palette.accent_hover,
        "accent_pressed": palette.accent_pressed,
        "on_accent": palette.on_accent,
        "on_accent_hover": on_color(palette.accent_hover),
        "on_accent_pressed": on_color(palette.accent_pressed),
        "on_danger": on_color(palette.danger),
        "danger": palette.danger,
        "danger_bg": palette.danger_bg,
        "warning": palette.warning,
        "success": palette.success,
        "waveform": palette.waveform,
        "source_badge": palette.source_badge,
        "selection": palette.selection,
        "selection_solid": palette.selection_solid,
        "selection_on_card": palette.selection_on_card,
        "overlay": rgba(palette.base, .72),
        "nav_icon": f"{metrics.nav_icon}px",
        "nav_padding_x": f"{metrics.space_tight - 1}px",
        "check_fill": palette.card if palette.mode == "light" else "#3B3B3B",
        "check_edge": palette.border_strong if palette.mode == "light" else "#858585",
        "check_hover_edge": "#4F4F4F" if palette.mode == "light" else "#ACACAC",
        "check_pressed_edge": "#8D8D8D" if palette.mode == "light" else "#6E6E6E",
        "check_hover_fill": palette.accent_hover if palette.mode == "light" else "#DFF2FE",
        "check_pressed_fill": palette.accent_pressed if palette.mode == "light" else "#71C8FC",
        "scrollbar": palette.scrollbar,
        "tooltip": palette.tooltip,
        # 度量
        "radius_control": f"{metrics.radius_control}px",
        "radius_small": f"{metrics.radius_small}px",
        "radius_panel": f"{metrics.radius_panel}px",
        "radius_section": f"{metrics.radius_section}px",
        "space_xs": f"{metrics.space_xs}px",
        "space_tight": f"{metrics.space_tight}px",
        "space_sm": f"{metrics.space_sm}px",
        "space_md": f"{metrics.space_md}px",
        "space_lg": f"{metrics.space_lg}px",
        "space_xl": f"{metrics.space_xl}px",
        "font_small": f"{metrics.font_small}px",
        "font_note": f"{metrics.font_note}px",
        "font_body": f"{metrics.font_body}px",
        "font_subtitle": f"{metrics.font_subtitle}px",
        "font_history": f"{metrics.font_history}px",
        "font_dialog": f"{metrics.font_dialog}px",
        "font_title": f"{metrics.font_title}px",
        "group_title_space": f"{metrics.font_body + metrics.space_lg}px",
        "row_height": f"{metrics.row_height}px",
        "control_height": f"{metrics.control_height}px",
        "icon_sm": f"{metrics.icon_sm}px",
        "icon_md": f"{metrics.icon_md}px",
        "icon_lg": f"{metrics.icon_lg}px",
    }
    provided = dict(glyph_urls or {})
    for name in GLYPH_TOKENS:
        value = provided.get(name)
        if not value:
            value = provided.get(f"glyph_{name}")
        tokens[f"glyph_{name}"] = value or "none"
    return tokens


QSS_TEMPLATE = Template(
    """
* { outline: none; }

QWidget {
    font-family: "Inter", "$ui_family";
    font-size: $font_body;
    color: $text_primary;
}

QMainWindow, QDialog, QWidget[role="workspace"] { background-color: $base; }
QMainWindow[integratedCaption="true"], QDialog[integratedCaption="true"] {
    background: transparent;
}
QWidget#captionRow { background: $chrome; }
QWidget[integratedCaption="true"] QWidget#captionRow { background: transparent; }
QTabWidget#sessions { background-color: $base; }
/* QScrollArea enables autoFillBackground on its content. Use the active app
   surface even when the Windows palette differs from the app theme. */
QScrollArea#renameRulesArea, QWidget#renameRulesViewport, QWidget#renameRulesContents {
    background-color: $base;
}
QWidget#panelTransition, QWidget#dropOutline {
    background: transparent; border: 2px solid $accent_edge; border-radius: $radius_panel;
}
QWidget#dropOutline { border-radius: $radius_control; }
QWidget[role="panel"] {
    background-color: $layer;
    border: 1px solid $divider;
    border-radius: $radius_panel;
}
[role="preview"] {
    background-color: $canvas;
    border: 1px solid $divider;
    border-radius: $radius_panel;
}
[role="empty"] {
    background-color: transparent;
    border: none;
    border-radius: $radius_control;
    color: $text_secondary;
}
[role="canvas"] {
    background-color: $canvas;
    border: 1px solid $divider;
    border-radius: $radius_control;
}
QWidget[role="card"], QFrame[role="card"] {
    background-color: $card;
    border: 1px solid $divider;
    border-radius: $radius_panel;
}
QWidget#temporaryArchiveCard {
    background-color: $card;
    border: 1px solid $divider;
    border-radius: $radius_control;
}
QWidget#temporaryArchiveCard[state="ready"] { border-color: $accent_edge; }
QWidget#temporaryArchiveCard[state="stale"] { border-color: $warning; }
QWidget#temporaryArchiveCard[state="missing"] { border-color: $danger; }
QFrame[role="separator"] { background-color: $divider; border: none; }

/* 文本 */
QLabel { background: transparent; }
QLabel[variant="secondary"], QLabel[role="empty"] { color: $text_secondary; font-size: $font_note; }
QLabel[variant="caption"] { color: $text_secondary; font-size: $font_small; }
QLabel[variant="settingsTitle"] { font-size: $font_dialog; font-weight: 600; }
QLabel[variant="historyTitle"] { font-size: $font_history; font-weight: 600; }
QLabel[role="emptyIcon"] {
    font-family: "$icon_family"; font-size: 24px; color: $text_secondary;
    background-color: $card; border: 1px solid $divider; border-radius: $radius_section;
}
QLabel[variant="disabled"] { color: $text_disabled; }
QLabel[variant="subtitle"] { color: $text_primary; font-size: $font_subtitle; font-weight: 600; }
QLabel[variant="title"] { font-size: $font_title; font-weight: 600; }
QLabel[variant="danger"] { color: $danger; }
QLabel[variant="warning"] { color: $warning; }
QLabel[variant="success"] { color: $success; }
QLabel[variant="glyph"] { font-family: "$icon_family"; color: $text_secondary; }
QLabel[variant="glyph"][on="accent"] { color: $accent_edge; }
QLabel[role="badge"] {
    background-color: $source_badge;
    color: #FFFFFF;
    border-radius: 4px;
    padding: 1px 6px;
    font-size: $font_small;
}

/* 按钮 */
QPushButton {
    background-color: $card;
    color: $text_primary;
    border: 1px solid $border_strong;
    border-radius: $radius_control;
    min-height: $control_height;
    padding: 0 14px;
}
QPushButton:hover { background-color: $hover; border-color: $text_secondary; }
QPushButton:pressed { background-color: $pressed; border-color: $text_secondary; }
QPushButton:disabled { color: $text_disabled; border-color: $disabled_edge; background-color: $disabled_fill; }
QPushButton[variant="primary"] { background-color: $accent; color: $on_accent; border-color: $accent_edge; font-weight: 600; }
QPushButton[variant="primary"]:hover { background-color: $accent_hover; color: $on_accent_hover; }
QPushButton[variant="primary"]:pressed { background-color: $accent_pressed; color: $on_accent_pressed; }
QPushButton[variant="primary"]:disabled { background-color: $disabled_fill; border-color: $disabled_edge; color: $text_disabled; }
QPushButton[variant="danger"] { background-color: $danger_bg; color: $text_primary; border-color: $danger; }
QPushButton[variant="danger"]:pressed { background-color: $danger; color: $on_danger; }
QPushButton[variant="ghost"] { background-color: transparent; border-color: transparent; }
QPushButton[variant="ghost"]:hover { background-color: $hover; }
QPushButton[variant="ghost"]:pressed { background-color: $pressed; }

QToolButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: $radius_control;
    padding: 4px;
}
QToolButton:hover { background-color: $hover; border-color: $text_secondary; }
QToolButton:pressed { background-color: $pressed; border-color: $text_secondary; }
QToolButton:disabled { color: $text_disabled; }
QToolButton:checked { background-color: $selection; border-color: $border_strong; }
QPushButton[keyboardFocus="true"]:focus:!pressed,
QToolButton[keyboardFocus="true"]:focus:!pressed { background-color: $border_subtle; border-color: $text_primary; }
QPushButton[variant="primary"][keyboardFocus="true"]:focus:!pressed { background-color: $accent_hover; color: $on_accent_hover; }
QPushButton[variant="danger"][keyboardFocus="true"]:focus:!pressed { background-color: $danger_bg; text-decoration: underline; }
QToolButton#titleSettings {
    margin: 2px 2px 2px 18px; padding: 0; border-radius: $radius_small;
    border: 1px solid transparent; background: transparent;
}
QToolButton#titleSettings:hover { background: $hover; }
QToolButton#titleSettings:pressed { background: $pressed; }
QToolButton#titleSettings[keyboardFocus="true"]:focus:!pressed { background-color: $border_subtle; }
QToolButton[role="captionHistory"] {
    margin: 0 9px 0 5px; padding: 0; border: 1px solid transparent; border-radius: $radius_small;
}
QToolButton[role="captionHistory"]:hover { background: $hover; }
QToolButton[role="captionHistory"]:pressed { background: $pressed; }
QToolButton[role="glyph"] { font-family: "$icon_family"; }

/* 输入 */
QLineEdit, QPlainTextEdit, QTextEdit {
    background-color: $card;
    border: 1px solid $border_strong;
    border-radius: $radius_control;
    padding: 4px 8px;
    selection-background-color: $selection_solid;
    selection-color: $text_primary;
}
QLineEdit { min-height: $control_height; padding: 0 8px; }
QLineEdit#namingDate { border-top-right-radius: 0; border-bottom-right-radius: 0; border-right: none; }
QToolButton#includeDate {
    background: $card; color: $text_secondary; border: 1px solid $border_strong;
    border-top-left-radius: 0; border-bottom-left-radius: 0;
    padding: 0 $space_xs; min-height: $control_height;
}
QToolButton#includeDate:checked { background: $selection_solid; color: $text_primary; }
QToolButton#includeDate:hover { border-color: $text_secondary; }
QToolButton#includeDate[keyboardFocus="true"]:focus:!pressed { background-color: $border_subtle; }
QToolButton#includeDate[keyboardFocus="true"]:checked:focus:!pressed { background-color: $selection_solid; border-color: $text_primary; }
QToolButton#includeDate:pressed { background: $pressed; }
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover { border-color: $text_secondary; }
QLineEdit[keyboardFocus="true"]:focus, QPlainTextEdit[keyboardFocus="true"]:focus,
QTextEdit[keyboardFocus="true"]:focus { background-color: $hover; }

QPlainTextEdit[role="mono"], QTextEdit[role="mono"] { font-family: "$mono_family"; }

QComboBox {
    background-color: $card;
    border: 1px solid $border_strong;
    border-radius: $radius_control;
    min-height: $control_height;
    padding: 0 8px;
}
QComboBox:hover { background-color: $hover; border-color: $text_secondary; }
QComboBox[keyboardFocus="true"]:focus, QComboBox:on { background-color: $hover; }
QComboBox#namingVersion QLineEdit { background: transparent; border: none; min-height: 0; padding: 0; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right; width: 24px; border: none; background: transparent; }
QComboBox::down-arrow { image: $glyph_chevron_down; width: 16px; height: 16px; }
QComboBox QAbstractItemView {
    background-color: $card;
    border: 1px solid $border_strong;
    border-radius: $radius_panel;
    padding: 4px;
    selection-background-color: $selection;
    selection-color: $text_primary;
    outline: none;
}

QSpinBox, QDoubleSpinBox {
    background-color: $card;
    border: 1px solid $border_strong;
    border-radius: $radius_control;
    min-height: $control_height;
    padding: 0 6px;
}
QSpinBox:hover, QDoubleSpinBox:hover { border-color: $text_secondary; }
QSpinBox[keyboardFocus="true"]:focus, QDoubleSpinBox[keyboardFocus="true"]:focus { background-color: $hover; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; width: 20px; border: none; background: transparent; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; width: 20px; border: none; background: transparent; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: $glyph_chevron_up; width: 12px; height: 12px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: $glyph_chevron_down; width: 12px; height: 12px; }

QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {
    color: $text_disabled; background-color: $disabled_fill; border-color: $disabled_edge;
}
QCheckBox, QRadioButton { spacing: $space_sm; background: transparent; border: 1px solid transparent; border-radius: $radius_small; }
QCheckBox::indicator, QRadioButton::indicator {
    width: 13px;
    height: 13px;
    border: 1px solid $check_edge;
    background-color: $check_fill;
}
QCheckBox::indicator { border-radius: 2px; }
QCheckBox::indicator:hover { border-color: $check_hover_edge; }
QCheckBox::indicator:pressed { border-color: $check_pressed_edge; }
QCheckBox::indicator:checked { background-color: $accent; border-color: $accent_edge; image: $glyph_check; }
QCheckBox::indicator:checked:hover { background-color: $check_hover_fill; }
QCheckBox::indicator:checked:pressed { background-color: $check_pressed_fill; }
QCheckBox::indicator:disabled { background-color: $disabled_fill; border-color: $disabled_edge; }
QRadioButton::indicator { border-radius: 8px; }
QRadioButton::indicator:hover { border-color: $accent_edge; }
QRadioButton::indicator:checked { border-color: $accent_edge; background-color: $card; image: $glyph_radio; }
QCheckBox[keyboardFocus="true"]::indicator:focus, QRadioButton[keyboardFocus="true"]::indicator:focus { border-color: $text_primary; }

/* 列表与树 */
QAbstractItemView {
    /* 列表 / 树直接落在面板表面；层级由面板填充而不是永久亮描边建立。 */
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: $radius_control;
    outline: none;
    selection-background-color: $selection;
    selection-color: $text_primary;
    /* 不使用斑马纹；即使个别视图误开交替行，也保持与普通行同色 */
    alternate-background-color: $layer;
}
QTreeView::item, QListView::item, QTableView::item { padding: 3px 4px; border-radius: 4px; }
/* 行分隔线：长列表里靠它分辨行，不依赖 hover */
QTreeView::item { border-bottom: 1px solid $divider; }
QTreeView::item:hover, QListView::item:hover { background-color: $hover; }
QTreeView::item:selected, QListView::item:selected {
    background-color: $selection;
    color: $text_primary;
}
QTreeView::branch { background: transparent; }
/* An opaque fill prevents native selection markers in ancestor branch cells. */
QTreeView::branch:selected { background-color: $selection_solid; border: none; }
QTreeView::branch:closed:has-children { image: $glyph_branch_right; }
QTreeView::branch:open:has-children { image: $glyph_branch_down; }

QHeaderView { background-color: $layer; border: none; }
QTreeView#targetTree::item, QWidget#sourcePanel QTreeView::item { min-height: $row_height; padding: 0 $space_xs; border-radius: 0; }
QWidget#sourcePanel QTreeView::item:selected:!active { background-color: $hover; }
QTreeView#targetTree::item:selected { background-color: $selection_solid; }
QListWidget#settingsNavigation {
    background: $card; border: 1px solid $divider; border-radius: $radius_section;
    padding: $space_xs $nav_padding_x;
}
QWidget#settingsChrome { background: $chrome; }
QWidget#settingsPanel { background: $canvas; border: 1px solid $divider; border-radius: $radius_section; }
QStackedWidget#settingsContents, QScrollArea#settingsPage, QWidget[role="settingsPage"] {
    background: $canvas; border: none;
}
QDialog[settingsDialog="true"] QPushButton { min-height: 21px; padding: 3px 9px; }
QDialog[settingsDialog="true"] QPushButton[role="projectLink"],
QDialog[settingsDialog="true"] QPushButton[role="shortcutRow"] { padding: 0; }
QWidget#settingsPanel QLineEdit, QWidget#settingsPanel QComboBox, QWidget#settingsPanel QSpinBox {
    min-height: 29px;
}
QWidget#settingsPanel QToolButton#browseFolder { min-width: 20px; min-height: 20px; }
QWidget#settingsPanel QWidget#themeChoice {
    background: $card; border: 1px solid $border_strong; border-radius: $radius_control;
}
QWidget#settingsPanel QWidget#themeChoice QPushButton {
    background: transparent; border: 1px solid transparent; border-radius: $radius_small;
    padding: 0 3px; min-height: 23px;
}
QWidget#settingsPanel QWidget#themeChoice QPushButton:hover { background: $hover; }
QWidget#settingsPanel QWidget#themeChoice QPushButton:pressed { background: $pressed; }
QWidget#settingsPanel QWidget#themeChoice QPushButton:checked {
    background: $accent; color: $on_accent; font-weight: 600;
}
QWidget#settingsPanel QWidget#themeChoice QPushButton[keyboardFocus="true"]:focus {
    border-color: $text_primary;
}
QFrame[role="infoCard"], QFrame[role="editorCard"], QPushButton[role="projectLink"] {
    background: $layer; border: 1px solid $divider; border-radius: $radius_panel;
}
QFrame#shortcutOverlay { background: $overlay; border: none; }
QPushButton[role="shortcutRow"] { padding: 0; background: transparent; border: 1px solid transparent; }
QPushButton[role="shortcutRow"]:hover { background: $hover; }
QLabel[variant="boundKey"], QLabel[variant="emptyKey"] {
    padding: 2px $space_sm; color: $link; border: 1px dashed $link; border-radius: $radius_small;
}
QLabel[variant="emptyKey"] { color: $text_secondary; border-color: $border_strong; }
QLabel[role="sectionIcon"], QLabel[variant="linkIcon"] { color: $link; font-family: "$icon_family"; font-size: $nav_icon; }
QLabel[variant="link"], QPushButton[variant="textLink"] { color: $link; }
QPushButton[variant="textLink"] { background: transparent; border: 1px solid transparent; padding: 0 $space_xs; }
QPushButton[role="projectLink"]:hover, QPushButton[variant="textLink"]:hover { background: $hover; }
QWidget[role="settingsCard"] {
    background: $layer; border: 1px solid $divider; border-radius: $radius_panel;
}
QWidget#outputPath {
    background: $card; border: 1px solid $border_strong; border-radius: $radius_control;
}
QWidget#outputPath:hover { border-color: $text_secondary; }
QWidget#outputPath[conflict="true"] { border-color: $warning; }
QLineEdit#outputDirectory, QLineEdit#outputFilename {
    background: transparent; border: none; border-radius: 0; padding: 0;
}
QLineEdit#outputFilename { color: $accent_text; font-weight: 500; }
QLineEdit#outputDirectory[keyboardFocus="true"]:focus { background: $hover; border-bottom: 1px solid $text_primary; }
QToolButton#browseOutput {
    border: none; border-left: 1px solid $divider; border-radius: $radius_control;
    border-top-left-radius: 0; border-bottom-left-radius: 0; padding: 0; min-height: $control_height;
}
QToolButton#editNamingTemplate, QToolButton#outputPassword {
    background: $card; border: 1px solid $border_strong; border-radius: $radius_control; padding: 0;
}
QToolButton#outputPassword { padding: 0 $space_sm; min-height: $control_height; }
QToolButton#editNamingTemplate:hover, QToolButton#outputPassword:hover { background: $hover; border-color: $text_secondary; }
QToolButton#editNamingTemplate:pressed, QToolButton#outputPassword:pressed { background: $pressed; }
QToolButton#editNamingTemplate[keyboardFocus="true"]:focus:!pressed,
QToolButton#outputPassword[keyboardFocus="true"]:focus:!pressed { background: $border_subtle; }
QHeaderView::section {
    background-color: $layer;
    color: $text_secondary;
    padding: 4px $space_sm;
    border: none;
    border-bottom: 1px solid $divider;

}

/* 标签页：分隔线画在标签栏底部，避免横线贴着工具栏造成「压住标签」的观感 */
QTabWidget::pane { border: none; background: transparent; }
QTabBar { background: transparent; }
QTabBar::tab {
    background: transparent;
    color: $text_secondary;
    padding: 5px 14px;
    margin-top: 4px;
    margin-right: 2px;
    border: none;
    border-top-left-radius: $radius_control;
    border-top-right-radius: $radius_control;
}
QTabBar#sessionTabs::tab { padding-left: $space_md; padding-right: 0; }
QTabBar#sessionTabs::tab:first { margin-left: $space_sm; }
QTabBar#sessionTabs::close-button { margin-right: $space_sm; }
QTabBar::tab:hover { background-color: $hover; color: $text_primary; }
QTabBar::tab:selected {
    background-color: $layer;
    color: $text_primary;
    border-bottom: 2px solid $accent_edge;
}
QTabBar::close-button { image: $glyph_close; subcontrol-position: right; }
QTabBar::close-button:hover { background-color: $hover; border-radius: 3px; }
QTabBar[keyboardFocus="true"]::tab:selected:focus { background-color: $border_subtle; }

/* 滚动条 */
QScrollBar:vertical { background: transparent; width: 12px; margin: 0; }
QScrollBar::handle:vertical { background-color: $scrollbar; border-radius: 3px; min-height: 32px; margin: 2px; }
QScrollBar::handle:vertical:hover { background-color: $border_strong; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 0; }
QScrollBar::handle:horizontal { background-color: $scrollbar; border-radius: 3px; min-width: 32px; margin: 2px; }
QScrollBar::handle:horizontal:hover { background-color: $border_strong; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; background: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: none; }
QScrollArea { background: transparent; border: none; }

/* 容器 */
QSplitter::handle { background-color: transparent; }
QSplitter::handle:horizontal { width: $space_sm; }
QSplitter::handle:vertical { height: $space_sm; }
QSplitter::handle:hover { background-color: $selection; }

QGroupBox {
    background-color: $layer;
    border: 1px solid $divider;
    border-radius: $radius_panel;
    margin-top: 0;
    padding: $space_lg;
    padding-top: $group_title_space;
}
QGroupBox::title {
    subcontrol-origin: padding;
    subcontrol-position: top left;
    left: $space_md;
    top: $space_sm;
    padding: 0 $space_xs;
    color: $text_primary;
    font-weight: 600;
}

QStatusBar#sessionStatus { background: transparent; color: $text_secondary; font-size: $font_small; }
QStatusBar::item { border: none; }

QToolBar {
    background-color: $chrome;
    border: none;
    border-bottom: 1px solid $divider;
    spacing: $space_xs;
    padding: $space_xs;
}
QToolBar QToolButton { padding: $space_xs $space_sm; min-height: $icon_lg; }
QToolBar#mainToolBar { padding: 0; spacing: $space_sm; }
QToolBar#mainToolBar QToolButton {
    background: $card; border: 1px solid $border_strong; border-radius: $radius_control;
    padding: 0 $space_sm; min-height: 32px;
}
QToolBar#mainToolBar QToolButton:hover { background: $hover; border-color: $text_secondary; }
QToolBar#mainToolBar QToolButton:pressed { background: $pressed; }
QToolBar#mainToolBar QToolButton[keyboardFocus="true"]:focus:!pressed:!checked { background-color: $border_subtle; }
QToolBar#mainToolBar QToolButton[emptySession="true"] {
    background: $accent; color: $on_accent; border-color: $accent;
}
QToolBar#mainToolBar QToolButton[emptySession="true"]:hover { background: $accent_hover; color: $on_accent_hover; }
QToolBar#mainToolBar QToolButton[emptySession="true"]:pressed { background: $accent_pressed; }
QToolBar#mainToolBar QToolButton:disabled { background: $disabled_fill; border-color: $disabled_edge; }
QToolBar::separator { width: 1px; background-color: $divider; margin: $space_xs; }
QToolBar#mainToolBar QToolButton[keyboardFocus="true"]:focus:!pressed:!checked,
QToolButton#editNamingTemplate[keyboardFocus="true"]:focus,
QToolButton#outputPassword[keyboardFocus="true"]:focus,
QLineEdit[keyboardFocus="true"]:focus, QComboBox[keyboardFocus="true"]:focus,
QAbstractSpinBox[keyboardFocus="true"]:focus, QTextEdit[keyboardFocus="true"]:focus,
QPlainTextEdit[keyboardFocus="true"]:focus { border-color: $text_primary; }
QTreeView[keyboardFocus="true"]::item:focus, QListWidget[keyboardFocus="true"]::item:focus {
    border-bottom: 1px solid $text_primary;
}
QToolBar#targetActions { background: transparent; border: none; padding: 0; }
QToolBar#targetActions QToolButton { padding: 2px $space_xs; }

QProgressBar {
    background-color: $canvas;
    border: none;
    border-radius: 3px;
    color: $text_secondary;
    text-align: center;
}
QProgressBar::chunk { background-color: $accent; border-radius: 3px; }
QProgressBar#taskProgress { background: $border_subtle; border-radius: 4px; }
QProgressBar#taskProgress::chunk { background: $accent; border-radius: 4px; }

QSlider { border: 1px solid transparent; border-radius: $radius_small; }
QSlider::groove:horizontal { height: 4px; background: $canvas; border: 1px solid $border_subtle; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $accent; border-radius: 2px; }
QSlider::handle:horizontal { background: $accent; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; }
QSlider::handle:horizontal:hover { background: $accent_hover; }
QSlider[keyboardFocus="true"]::handle:horizontal:focus { background: $text_primary; }

/* 菜单与提示 */
QMenu {
    background-color: $card;
    border: 1px solid $border_strong;
    border-radius: $radius_panel;
    padding: $space_xs;
}
/* Plain Qt menus keep the shared item style. The caption popups use aligned label
   and shortcut columns drawn by their own QProxyStyle. */
.QMenu::item { min-height: 22px; padding: 2px 24px; border-radius: $radius_small; }
.QMenu::item:selected { background-color: $selection; }
.QMenu::item:disabled { color: $text_disabled; }
.QMenu::indicator:checked { image: $glyph_menu_check; width: 14px; height: 14px; }
.QMenu::right-arrow { image: $glyph_chevron_right; width: 12px; height: 12px; }
QMenu::separator { height: 1px; background-color: $divider; margin: $space_xs $space_sm; }
QMenu { font-size: $font_body; font-weight: 400; }
QMenu#templatePopup { menu-scrollable: 1; }
QMenu#captionPopup { -qt-style-features: background-color; }
QMenuBar#captionMenu { background: $chrome; color: $text_secondary; font-size: $font_body; font-weight: 500; spacing: 0; mouse-tracking: 1; }

QToolTip {
    background-color: $tooltip;
    color: $text_primary;
    border: 1px solid $border_strong;
    border-radius: $radius_small;
    font-size: $font_small;
    padding: 4px $space_sm;
}
"""
)


def build_qss(
    palette: Palette,
    metrics: Metrics,
    *,
    ui_family: str = "Segoe UI",
    mono_family: str = "Consolas",
    icon_family: str = "FluentSystemIcons-Regular",
    glyph_urls: Mapping[str, str] | None = None,
) -> str:
    """生成完整 QSS；令牌缺失会抛 ``KeyError``，便于测试卡住不完整映射。"""
    return QSS_TEMPLATE.substitute(
        token_map(
            palette,
            metrics,
            ui_family=ui_family,
            mono_family=mono_family,
            icon_family=icon_family,
            glyph_urls=glyph_urls,
        )
    )
