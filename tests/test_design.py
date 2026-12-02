"""设计系统单元测试：令牌、QSS 生成、图标字形、主题服务。"""

from __future__ import annotations

import os
import tempfile
import unittest
from dataclasses import fields
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QHoverEvent, QTextLayout  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QMenu, QPushButton,
    QTabBar, QToolButton, QVBoxLayout, QWidget,
)

from zipmerge.ui.design import (  # noqa: E402
    COMPACT,
    COMFORTABLE,
    DARK,
    DEFAULT_ACCENT,
    DENSITIES,
    LIGHT,
    MODES,
    ThemeService,
    apply_window_effects,
    build_qss,
    glyph_png,
    icons,
    metrics_for_density,
    palette_for,
    qss_glyph_urls,
    qcolor,
    read_system_accent,
    read_system_mode,
    token_map,
)
from zipmerge.ui.design.qss import GLYPH_TOKENS  # noqa: E402
from zipmerge.ui.design.fonts import tabular_font, ui_font  # noqa: E402
from zipmerge.ui.design.pointer_light import PointerLights  # noqa: E402
from zipmerge.ui.design.settings_navigation import SettingsNavigation  # noqa: E402
from zipmerge.ui.design.tokens import (  # noqa: E402
    Metrics,
    Palette,
    darken,
    lighten,
    luminance,
    mix,
    normalize_accent,
    on_color,
    rgba,
)

_app: QApplication | None = None


def setUpModule() -> None:  # noqa: N802 - unittest 约定
    global _app
    _app = QApplication.instance() or QApplication([])


class TypographyTests(unittest.TestCase):
    def test_ui_resolves_both_scripts_at_all_four_weights(self):
        for weight in (400, 500, 600, 700):
            font = ui_font(14, QFont.Weight(weight))
            for text, family in (("ZipMerge 123", "Inter"), ("文件设置", "Noto Sans SC")):
                with self.subTest(weight=weight, text=text):
                    layout = QTextLayout(text, font)
                    layout.beginLayout()
                    layout.createLine().setLineWidth(400)
                    layout.endLayout()
                    faces = [run.rawFont() for run in layout.glyphRuns()]
                    self.assertTrue(faces)
                    self.assertEqual({face.familyName() for face in faces}, {family})
                    self.assertEqual({int(face.weight()) for face in faces}, {weight})

    def test_live_digits_keep_equal_advances(self):
        font = tabular_font(ui_font(14))
        self.assertEqual(font.featureValue(QFont.Tag("tnum")), 1)
        metrics = QFontMetricsF(font)
        self.assertEqual(len({metrics.horizontalAdvance(digit) for digit in "0123456789"}), 1)


class CaptionMenuTests(unittest.TestCase):
    def test_file_menu_face_anchor_and_compact_rows(self):
        from PySide6.QtCore import QPoint, QSize
        from zipmerge.ui.design.menus import CaptionMenuBar

        theme = ThemeService()
        theme.set_mode(DARK)
        bar = CaptionMenuBar(theme, None)
        self.addCleanup(bar.deleteLater)
        self.addCleanup(bar.close)
        bar.setStyleSheet(theme.stylesheet())
        bar.setFont(ui_font(14, QFont.Weight.Medium))
        menu = bar.add_popup("文件")
        self.addCleanup(menu.close)
        command = menu.addAction("设置")
        bar.add_popup("帮助").addAction("说明")
        bar.setGeometry(80, 80, 180, 26)
        bar.show()
        bar.setActiveAction(menu.menuAction())
        _app.processEvents()
        cell = bar.actionGeometry(menu.menuAction())
        self.assertEqual(cell.size(), QSize(56, 26))
        face = bar.grab().toImage()
        self.assertEqual(face.pixelColor(10, 13).name().upper(), theme.palette().hover)
        self.assertNotEqual(face.pixelColor(4, 13), face.pixelColor(10, 13))
        self.assertNotEqual(face.pixelColor(52, 13), face.pixelColor(10, 13))
        self.assertTrue(menu.isVisible())
        self.assertEqual(menu.pos(), bar.mapToGlobal(cell.bottomLeft() + QPoint(16, 1)))
        self.assertEqual(menu.actionGeometry(command).size(), QSize(168, 22))
        surface = menu.grab().toImage()
        self.assertEqual(surface.pixelColor(surface.width() - 1, surface.height() - 1).alpha(), 0)


class KeyboardFocusCueTests(unittest.TestCase):
    def setUp(self):
        theme = ThemeService()
        theme.set_mode(DARK)
        theme.set_accent(DEFAULT_ACCENT)
        self.colors = theme.palette()
        self.link = QColor(self.colors.link)
        self.window = QWidget()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        self.window.setStyleSheet(theme.stylesheet())
        layout = QVBoxLayout(self.window)
        self.tabs = QTabBar()
        self.tabs.addTab("Session")
        self.edit = QLineEdit()
        self.check = QCheckBox("Option")
        self.nav = SettingsNavigation(theme)
        self.nav.addItems(["First", "Second"])
        self.gear = QToolButton()
        self.gear.setObjectName("titleSettings")
        self.gear.setFixedSize(COMFORTABLE.caption_button_width, COMFORTABLE.caption_button_height)
        self.gear.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.blank = QLabel("Preview")
        for widget in (self.tabs, self.edit, self.check, self.nav, self.gear, self.blank):
            layout.addWidget(widget)
        self.window.resize(320, 360)
        self.window.show()
        self.window.activateWindow()
        _app.processEvents()

    def click(self, widget, point=None):
        if point is None:
            point = widget.rect().center()
        QTest.mouseClick(self.window.windowHandle(), Qt.MouseButton.LeftButton,
                         pos=widget.mapTo(self.window, point))
        _app.processEvents()

    def pixel(self, widget, point):
        image = widget.grab().toImage()
        scale = image.devicePixelRatio()
        return image.pixelColor(round(point.x() * scale), round(point.y() * scale))

    def left_edge(self, widget, rect=None):
        rect = widget.rect() if rect is None else rect
        return self.pixel(widget, QPoint(rect.left(), rect.center().y()))

    def test_editing_and_toggling_show_no_outer_ring_with_mouse_or_keyboard(self):
        top = QPoint(self.check.width() // 2, 0)
        resting_check_edge = self.pixel(self.check, top)
        self.click(self.edit)
        self.assertNotEqual(self.left_edge(self.edit), self.link)
        self.click(self.blank)
        self.assertTrue(self.edit.hasFocus())
        QTest.keyClicks(self.edit, "abc")
        self.assertEqual(self.edit.text(), "abc")
        self.assertNotEqual(self.left_edge(self.edit), self.link)
        self.assertEqual(self.pixel(self.edit, QPoint(self.edit.width() - 15, self.edit.height() // 2)), QColor(self.colors.hover))
        self.click(self.blank)
        self.assertTrue(self.edit.hasFocus())
        self.assertFalse(self.edit.property("keyboardFocus"))
        QTest.keyClick(self.edit, Qt.Key.Key_Tab)
        self.assertTrue(self.check.hasFocus())
        QTest.keyClick(self.check, Qt.Key.Key_Space)
        self.assertTrue(self.check.isChecked())
        self.assertEqual(self.pixel(self.check, top), resting_check_edge)
        self.click(self.check, QPoint(self.check.width() - 4, self.check.height() // 2))
        self.assertTrue(self.check.isChecked())
        self.click(self.check, QPoint(7, self.check.height() // 2))
        self.assertFalse(self.check.isChecked())
        self.assertEqual(self.pixel(self.check, top), resting_check_edge)

    def test_tabs_and_navigation_show_selection_without_an_outer_ring(self):
        self.tabs.setFocus(Qt.FocusReason.TabFocusReason)
        tab_rect = self.tabs.tabRect(0)
        self.assertNotEqual(self.left_edge(self.tabs, tab_rect), self.link)
        self.assertEqual(self.pixel(self.tabs, QPoint(tab_rect.center().x(), tab_rect.bottom())), QColor(self.colors.accent))
        self.click(self.edit)
        self.assertNotEqual(self.left_edge(self.tabs, tab_rect), self.link)
        self.assertEqual(self.tabs.currentIndex(), 0)
        row = self.nav.visualItemRect(self.nav.item(0))
        self.click(self.nav.viewport(), row.center())
        self.assertNotEqual(self.left_edge(self.nav.viewport(), row), self.link)
        self.assertEqual(self.pixel(self.nav.viewport(), QPoint(row.right() - 12, row.center().y())), QColor(self.colors.border_subtle))
        self.click(self.blank)
        self.assertTrue(self.nav.item(0).isSelected())
        self.assertNotEqual(self.left_edge(self.nav.viewport(), row), self.link)
        self.click(self.nav.viewport(), row.center())
        self.assertNotEqual(self.left_edge(self.nav.viewport(), row), self.link)
        empty = self.nav.viewport().rect().bottomLeft() + QPoint(8, -8)
        self.assertFalse(self.nav.indexAt(empty).isValid())
        self.click(self.nav.viewport(), empty)
        self.assertNotEqual(self.left_edge(self.nav.viewport(), row), self.link)
        QTest.keyClick(self.nav, Qt.Key.Key_Down)
        row = self.nav.visualItemRect(self.nav.currentItem())
        self.assertEqual(self.nav.currentRow(), 1)
        self.assertNotEqual(self.left_edge(self.nav.viewport(), row), self.link)
        self.assertEqual(self.pixel(self.nav.viewport(), QPoint(row.right() - 12, row.center().y())), QColor(self.colors.border_strong))
        self.click(self.edit)
        self.assertTrue(self.nav.currentItem().isSelected())
        self.assertNotEqual(self.left_edge(self.nav.viewport(), row), self.link)

    def test_settings_gear_has_a_neutral_keyboard_face_and_can_still_be_activated(self):
        activations = []
        self.gear.clicked.connect(lambda: activations.append(True))
        self.gear.setFocus(Qt.FocusReason.TabFocusReason)
        center = QPoint(self.gear.width() - 8, self.gear.height() // 2)
        self.assertEqual(self.pixel(self.gear, center), QColor(self.colors.border_subtle))
        self.assertNotEqual(self.pixel(self.gear, QPoint(center.x() - 6, 2)), self.link)
        QTest.keyClick(self.gear, Qt.Key.Key_Space)
        self.click(self.gear, center)
        self.assertEqual(activations, [True, True])
        self.assertFalse(self.gear.property("keyboardFocus"))


class PointerLightTests(unittest.TestCase):
    def setUp(self):
        self.window = QWidget()
        self.window.resize(360, 140)
        self.theme = ThemeService()
        self.theme.set_mode(DARK)
        self.window.setStyleSheet(self.theme.stylesheet())
        self.button = QPushButton(self.window)
        self.button.setCheckable(True)
        self.button.setGeometry(30, 35, 100, 36)
        self.combo = QComboBox(self.window)
        self.combo.addItems(("One", "Two"))
        self.combo.setGeometry(140, 35, 110, 36)
        self.window.show()
        self.window.activateWindow()
        _app.processEvents()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        self.lights = _app.findChild(PointerLights)
        self.contrast = self.enterContext(patch.object(self.lights.accessibility, "contrastPreference",
                                                       return_value=Qt.ContrastPreference.NoPreference))
        self.motion = self.enterContext(patch("zipmerge.ui.design.pointer_light.animations_enabled", return_value=True))

    def hover_gap(self):
        pos = QPoint(135, 53)
        _app.sendEvent(self.window, QHoverEvent(QEvent.Type.HoverEnter, pos, self.window.mapToGlobal(pos), pos))

    def finish_animation(self):
        for light in tuple(self.lights.active.values()):
            light.animation.setCurrentTime(light.animation.duration())

    def pixels(self):
        image = self.window.grab().toImage()
        scale = image.devicePixelRatio()
        return [image.pixelColor(round(x * scale), round(53 * scale)).red() for x in (35, 105, 125, 135, 145, 245)]

    def test_nearby_faces_share_one_clipped_gradient_in_each_theme(self):
        for mode, sign in ((DARK, 1), (LIGHT, -1)):
            with self.subTest(mode=mode):
                self.theme.set_mode(mode)
                self.window.setStyleSheet(self.theme.stylesheet())
                self.lights.clear()
                baseline = self.pixels()
                self.hover_gap()
                self.finish_animation()
                delta = [(now - before) * sign for now, before in zip(self.pixels(), baseline)]
                self.assertEqual([delta[i] for i in (0, 3, 5)], [0, 0, 0])
                self.assertGreater(delta[2], delta[1])
                self.assertGreater(delta[1], 0)
                self.assertAlmostEqual(delta[2], delta[4], delta=3)
                self.assertIs(self.window.childAt(125, 53), self.button)
                self.assertIs(self.window.childAt(145, 53), self.combo)
                _app.sendEvent(self.window, QEvent(QEvent.Type.HoverLeave))
                self.finish_animation()
                self.assertEqual(self.pixels(), baseline)

    def test_disabled_hidden_popup_and_accessibility_states_clear_the_light(self):
        self.hover_gap()
        self.finish_animation()
        self.button.setEnabled(False)
        self.assertNotIn(self.button, self.lights.active)
        self.combo.hide()
        self.combo.show()
        self.assertNotIn(self.combo, self.lights.active)
        self.button.setEnabled(True)
        self.hover_gap()
        self.assertIn(self.button, self.lights.active)
        menu = QMenu(self.window)
        menu.addAction("Option")
        menu.popup(self.window.mapToGlobal(QPoint(135, 60)))
        self.addCleanup(menu.close)
        self.hover_gap()
        self.assertFalse(self.lights.active)
        menu.close()
        self.motion.return_value = False
        self.hover_gap()
        self.assertFalse(self.lights.active)
        self.motion.return_value = True
        self.contrast.return_value = Qt.ContrastPreference.HighContrast
        self.hover_gap()
        self.assertFalse(self.lights.active)
        self.contrast.return_value = Qt.ContrastPreference.NoPreference
        self.hover_gap()
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.assertTrue(self.button.isChecked())
        self.assertFalse(self.lights.active)


class ColorMathTests(unittest.TestCase):
    @staticmethod
    def contrast_ratio(foreground: str, background: str) -> float:
        lighter, darker = sorted(
            (luminance(foreground), luminance(background)), reverse=True
        )
        return (lighter + 0.05) / (darker + 0.05)

    def test_mix_endpoints_and_middle(self) -> None:
        self.assertEqual(mix("#000000", "#FFFFFF", 0.0), "#000000")
        self.assertEqual(mix("#000000", "#FFFFFF", 1.0), "#FFFFFF")
        self.assertEqual(mix("#000000", "#FFFFFF", 0.5), "#808080")

    def test_lighten_darken(self) -> None:
        self.assertEqual(darken("#FFFFFF", 1.0), "#000000")
        self.assertEqual(lighten("#000000", 1.0), "#FFFFFF")

    def test_rgba_and_on_color(self) -> None:
        self.assertEqual(rgba("#0078D4", 0.5), "rgba(0, 120, 212, 0.50)")
        self.assertEqual(on_color("#FFFFFF"), "#000000")
        self.assertEqual(on_color("#101010"), "#FFFFFF")
        self.assertEqual(on_color("#0078D4"), "#FFFFFF")
        self.assertEqual(on_color("#4EA1FF"), "#000000")
        self.assertEqual(on_color("#F5C54A"), "#000000")

    def test_on_color_always_meets_wcag_aa_for_representative_accents(self) -> None:
        for accent in ("#0078D4", "#4EA1FF", "#F5C54A", "#123456"):
            with self.subTest(accent=accent):
                self.assertGreaterEqual(self.contrast_ratio(on_color(accent), accent), 4.5)

    def test_normalize_accent_falls_back(self) -> None:
        self.assertEqual(normalize_accent(None), DEFAULT_ACCENT)
        self.assertEqual(normalize_accent("zzz"), DEFAULT_ACCENT)
        self.assertEqual(normalize_accent("#0078d4"), "#0078D4")
        self.assertEqual(normalize_accent("0078D4"), "#0078D4")


class TokenTests(unittest.TestCase):
    @staticmethod
    def contrast_ratio(foreground: str, background: str) -> float:
        lighter, darker = sorted(
            (luminance(foreground), luminance(background)), reverse=True
        )
        return (lighter + 0.05) / (darker + 0.05)

    def test_modes_and_densities_registered(self) -> None:
        self.assertEqual(set(MODES), {DARK, LIGHT})
        self.assertEqual(set(DENSITIES), {"comfortable", "compact"})
        self.assertEqual(metrics_for_density("nope"), COMFORTABLE)

    def test_palette_fields_filled_for_both_modes(self) -> None:
        for mode in MODES:
            palette = palette_for(mode, "#0078D4")
            for field in fields(Palette):
                value = getattr(palette, field.name)
                self.assertIsInstance(value, str, field.name)
                self.assertTrue(value, f"{mode}.{field.name} 为空")

    def test_light_and_dark_differ(self) -> None:
        dark = palette_for(DARK)
        light = palette_for(LIGHT)
        self.assertNotEqual(dark.base, light.base)
        self.assertNotEqual(dark.text_primary, light.text_primary)

    def test_refreshed_palette_values(self) -> None:
        dark = palette_for(DARK, "#4EA1FF")
        light = palette_for(LIGHT, "#4EA1FF")
        self.assertEqual(
            (dark.base, dark.chrome, dark.layer, dark.card, dark.canvas),
            ("#141416", "#1B1B1D", "#202022", "#252628", "#18181A"),
        )
        self.assertEqual(
            (dark.text_primary, dark.text_secondary, dark.text_disabled, dark.success),
            ("#ECEEF1", "#A5AAB2", "#6E747C", "#3CCE76"),
        )
        self.assertEqual(dark.border_subtle, "#34373C")
        self.assertEqual(dark.border_strong, "#44484E")
        self.assertEqual(
            (light.base, light.chrome, light.layer, light.card, light.canvas),
            ("#E5E9EE", "#EDF0F4", "#F4F6F9", "#F8FAFC", "#EEF2F6"),
        )
        self.assertEqual(
            (light.text_primary, light.text_secondary, light.text_disabled),
            ("#1C232A", "#495766", "#7B8794"),
        )
        self.assertEqual(dark.accent, "#4EA1FF")
        self.assertEqual(light.accent, "#4793E9")
        self.assertEqual(dark.selection, "rgba(78, 161, 255, 0.18)")
        self.assertEqual(light.selection, "rgba(71, 147, 233, 0.14)")

    def test_text_contrast_across_primary_surfaces(self) -> None:
        for mode in MODES:
            palette = palette_for(mode)
            for surface in (palette.base, palette.layer, palette.card):
                with self.subTest(mode=mode, surface=surface, role="primary"):
                    self.assertGreaterEqual(
                        self.contrast_ratio(palette.text_primary, surface), 7.0
                    )
                with self.subTest(mode=mode, surface=surface, role="secondary"):
                    self.assertGreaterEqual(
                        self.contrast_ratio(palette.text_secondary, surface), 4.5
                    )
            # 禁用态不是正文信息，刻意保持更低层级；仍需与表面清晰区分。
            with self.subTest(mode=mode, role="disabled"):
                self.assertGreaterEqual(
                    self.contrast_ratio(palette.text_disabled, palette.layer), 3.0
                )

    def test_display_accent_is_visible_on_brightest_theme_surface(self) -> None:
        for mode in MODES:
            for raw in ("#4C4A48", "#0078D4", "#000000", "#FFFFFF", "#4EA1FF"):
                with self.subTest(mode=mode, raw=raw):
                    palette = palette_for(mode, raw)
                    self.assertGreaterEqual(
                        self.contrast_ratio(palette.accent, palette.card), 3.0
                    )
        self.assertNotEqual(palette_for(DARK, "#4C4A48").accent, "#4C4A48")
        self.assertEqual(palette_for(LIGHT, "#4C4A48").accent, "#4C4A48")

    def test_metrics_are_positive(self) -> None:
        for metrics in (COMFORTABLE, COMPACT):
            for field in fields(Metrics):
                self.assertGreater(getattr(metrics, field.name), 0, field.name)


class QssTests(unittest.TestCase):
    def test_token_map_covers_palette_fields(self) -> None:
        palette = palette_for(DARK)
        tokens = token_map(palette, COMFORTABLE)
        for field in fields(Palette):
            if field.name == "mode":
                continue
            self.assertIn(field.name, tokens, field.name)
            self.assertEqual(tokens[field.name], getattr(palette, field.name))

    def test_token_map_covers_metrics(self) -> None:
        tokens = token_map(palette_for(LIGHT), COMPACT)
        required = {
            "radius_control", "radius_panel", "space_xs", "space_sm", "space_md",
            "space_lg", "space_xl", "font_small", "font_body", "font_subtitle",
            "font_title", "row_height", "control_height", "icon_sm", "icon_md", "icon_lg",
        }
        self.assertTrue(required.issubset(tokens))
        self.assertEqual(tokens["row_height"], f"{COMPACT.row_height}px")

    def test_glyph_tokens_always_present(self) -> None:
        tokens = token_map(palette_for(DARK), COMFORTABLE)
        for name in GLYPH_TOKENS:
            self.assertIn(f"glyph_{name}", tokens)
            self.assertTrue(tokens[f"glyph_{name}"])

    def test_qss_fully_substituted(self) -> None:
        for mode in MODES:
            for density in DENSITIES:
                palette = palette_for(mode, "#0F7B0F")
                metrics = metrics_for_density(density)
                stylesheet = build_qss(palette, metrics, ui_family="Test UI", mono_family="Test Mono")
                self.assertNotIn("$", stylesheet, f"{mode}/{density} 仍有未替换占位符")
                self.assertIn(palette.accent, stylesheet)
                self.assertIn("Test UI", stylesheet)
                self.assertGreater(len(stylesheet), 5000)

    def test_visual_hierarchy_and_state_rules_are_present(self) -> None:
        palette = palette_for(DARK)
        stylesheet = build_qss(palette, COMFORTABLE)
        self.assertIn('QListWidget#settingsNavigation {', stylesheet)
        self.assertIn("background-color: transparent", stylesheet)
        self.assertIn("border: 1px solid transparent", stylesheet)
        self.assertIn("alternate-background-color: #202022", stylesheet)
        self.assertIn("QHeaderView { background-color: #202022", stylesheet)
        self.assertIn("background-color: #18181A", stylesheet)
        self.assertIn("border-left: 2px solid", stylesheet)
        self.assertIn(f"border-bottom: 2px solid {palette.accent}", stylesheet)
        self.assertIn('QWidget#temporaryArchiveCard[state="ready"]', stylesheet)
        self.assertIn('QWidget#temporaryArchiveCard[state="stale"]', stylesheet)
        self.assertIn('QWidget#temporaryArchiveCard[state="missing"]', stylesheet)
        self.assertIn("QToolBar {", stylesheet)
        self.assertIn("background-color: #1B1B1D", stylesheet)
        self.assertIn("QWidget#captionRow { background: #1B1B1D", stylesheet)
        self.assertIn("QStatusBar#sessionStatus { background: transparent", stylesheet)
        self.assertIn("QGroupBox {\n    background-color: #202022", stylesheet)

    def test_framenote_fill_and_readable_links_survive_accent_overrides(self) -> None:
        for mode in MODES:
            for color in (DEFAULT_ACCENT, "#000000", "#FFFFFF", "#0078D4", "#F5C54A"):
                palette = palette_for(mode, color)
                self.assertEqual(palette.accent_fill, color)
                for surface in (palette.card, palette.chrome, palette.layer, palette.canvas,
                                palette.base, palette.hover, palette.pressed):
                    self.assertGreaterEqual(ColorMathTests.contrast_ratio(palette.link, surface), 4.5)
                self.assertGreaterEqual(ColorMathTests.contrast_ratio(palette.on_accent, palette.accent_fill), 4.5)

    def test_missing_token_raises(self) -> None:
        with self.assertRaises(KeyError):
            # 故意剥掉一个颜色令牌，substitute 必须报错而不是静默留空
            from string import Template

            from zipmerge.ui.design.qss import QSS_TEMPLATE

            tokens = token_map(palette_for(DARK), COMFORTABLE)
            del tokens["accent"]
            Template.substitute(QSS_TEMPLATE, tokens)


class IconTests(unittest.TestCase):
    #: PLAN 6.2 明确列出的图标位，必须都能解析出字形。
    PLAN_ICONS: tuple[str, ...] = (
        "folder_zip", "archive_multiple", "music_note", "image", "document",
        "add", "delete", "save", "export", "import", "filter", "search",
        "arrow_sync", "checkmark", "warning",
    )

    def test_plan_icons_resolve(self) -> None:
        icon_set = icons()
        self.assertTrue(icon_set.loaded)
        for name in self.PLAN_ICONS:
            code = icon_set.code(name)
            self.assertIsNotNone(code, f"图标缺失：{name}")
            self.assertGreater(code or 0, 0)

    def test_unknown_icon_returns_none(self) -> None:
        self.assertIsNone(icons().code("definitely_not_an_icon"))

    def test_scaled_glyphs_keep_logical_bounds_without_clipping(self) -> None:
        for ratio in (1, 1.25, 1.5, 1.7, 2, 3, 4):
            with self.subTest(ratio=ratio):
                pixmap = icons().pixmap("folder_zip", 20, "#FFFFFF", ratio=ratio)
                self.assertAlmostEqual(pixmap.deviceIndependentSize().width(), 20, delta=0.5)
                image = pixmap.toImage()
                points = [(x, y) for y in range(image.height()) for x in range(image.width())
                          if image.pixelColor(x, y).alpha()]
                self.assertTrue(points)
                for axis in (0, 1):
                    self.assertGreater(min(p[axis] for p in points), 0)
                    self.assertLess(max(p[axis] for p in points), image.width() - 1)
                    self.assertAlmostEqual((max(p[axis] for p in points) - min(p[axis] for p in points) + 1) / ratio,
                                           16, delta=2)

    def test_qss_cache_replaces_old_images_and_supplies_high_dpi_variants(self) -> None:
        from PySide6.QtGui import QImage, QPixmap
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "checkmark-16-ffffff.png"
            old.write_bytes(b"old-renderer")
            path = Path(glyph_png("checkmark", 16, "#FFFFFF", root))
            self.assertNotEqual(path, old)
            for ratio in (1, 2, 3, 4):
                variant = path.with_stem(path.stem + (f"@{ratio}x" if ratio > 1 else ""))
                self.assertEqual(QImage(str(variant)).width(), 16 * ratio)
                self.assertEqual(QPixmap(str(variant)).deviceIndependentSize().width(), 16)

    def test_glyph_png_is_written_and_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = glyph_png("checkmark", 16, "#FFFFFF", root)
            self.assertTrue(first)
            self.assertTrue(Path(first).exists())
            second = glyph_png("checkmark", 16, "#FFFFFF", root)
            self.assertEqual(first, second)

    def test_qss_glyph_urls_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            urls = qss_glyph_urls(
                text_color="#FFFFFF",
                secondary_color="#AAAAAA",
                on_accent="#FFFFFF",
                accent="#0078D4",
                root=Path(tmp),
            )
        self.assertEqual(set(urls), set(GLYPH_TOKENS))
        self.assertTrue(all(url.startswith("url(") for url in urls.values()))

    def test_qcolor_parses_token_colors(self) -> None:
        # 设计令牌的 text_primary 等是 rgba() 字符串，QColor 本身不认
        color = qcolor(rgba("#FFFFFF", 0.89))
        self.assertTrue(color.isValid())
        self.assertEqual(color.name(), "#ffffff")
        self.assertEqual(color.alpha(), round(0.89 * 255))
        self.assertEqual(qcolor("#0078D4").name(), "#0078d4")

    def test_glyph_png_uses_rgba_token_color(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = glyph_png("chevron_down", 16, rgba("#FFFFFF", 0.60), Path(tmp))
            self.assertTrue(path)
            self.assertTrue(Path(path).exists())


class ThemeServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = ThemeService()

    def test_default_follows_system(self) -> None:
        self.assertEqual(self.service.effective_mode, read_system_mode())
        self.assertTrue(self.service.accent_is_system)

    def test_mode_switch_emits_and_updates_palette(self) -> None:
        seen: list[Palette] = []
        self.service.changed.connect(seen.append)
        initial = self.service.palette().mode
        target = LIGHT if initial == DARK else DARK
        self.service.set_mode(target)
        self.assertEqual(self.service.effective_mode, target)
        self.assertEqual(self.service.palette().mode, target)
        self.assertEqual(len(seen), 1)
        self.service.set_mode(target)  # 重复设置不重复发信号
        self.assertEqual(len(seen), 1)

    def test_density_switch_updates_metrics(self) -> None:
        seen: list[Metrics] = []
        self.service.metrics_changed.connect(seen.append)
        self.service.set_density("compact")
        self.assertEqual(self.service.metrics().row_height, COMPACT.row_height)
        self.assertEqual(len(seen), 1)

    def test_accent_override_and_reset(self) -> None:
        self.service.set_accent("#ff0000")
        self.assertFalse(self.service.accent_is_system)
        self.assertEqual(self.service.palette().accent, "#FF0000")
        self.service.set_accent(None)
        self.assertTrue(self.service.accent_is_system)

    def test_stylesheet_usable(self) -> None:
        stylesheet = self.service.stylesheet()
        self.assertNotIn("$", stylesheet)
        self.assertIn(self.service.palette().accent, stylesheet)


class PlatformTests(unittest.TestCase):
    def test_system_mode_is_known_value(self) -> None:
        self.assertIn(read_system_mode(), MODES)

    def test_system_accent_is_hex(self) -> None:
        accent = read_system_accent()
        self.assertRegex(accent, r"^#[0-9A-F]{6}$")

    def test_dwm_effects_degrade_silently(self) -> None:
        result = apply_window_effects(0, dark=True)
        self.assertEqual(set(result), {"dark_titlebar", "rounded", "backdrop"})
        self.assertFalse(any(result.values()))


if __name__ == "__main__":
    unittest.main()
