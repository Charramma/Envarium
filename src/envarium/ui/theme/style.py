"""主题应用：由调色板生成全局 QSS 与调色板，确保原生控件与自绘控件一致。"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from string import Template

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from envarium.infrastructure.config_store import Theme
from envarium.ui.theme.tokens import DARK, TERMINAL, Palette, palette_for

_ASSETS = Path(__file__).resolve().parents[2] / "assets"

_QSS = Template(
    """
* {
    font-family: "Microsoft YaHei UI", "Segoe UI";
    font-size: 13px;
}
QMainWindow, QWidget#Root {
    background: $window;
    color: $text;
}
QDialog, QMessageBox {
    background: $window;
    color: $text;
}
QToolTip {
    background: $surface;
    border: 1px solid $border_strong;
    border-radius: 6px;
    color: $text;
    padding: 5px 8px;
}

/* 侧栏：深墨底 + 钴蓝选中态 */
QWidget#Sidebar {
    background: $sidebar;
    border: none;
    border-right: 1px solid $sidebar_border;
}
QLabel#BrandMark {
    background: $accent;
    border-radius: 10px;
    color: $on_accent;
    font-family: "Bahnschrift", "Microsoft YaHei UI", "Segoe UI";
    font-size: 20px;
    font-weight: 700;
}
QLabel#AppTitle {
    color: $sidebar_text;
    font-family: "Bahnschrift", "Microsoft YaHei UI", "Segoe UI";
    font-size: 18px;
    font-weight: 600;
}
QLabel#AppSubtitle {
    color: $sidebar_muted;
    font-size: 12px;
}
QFrame#SidebarDivider {
    background: $sidebar_border;
    border: none;
    max-height: 1px;
}
QLabel#VersionBadge {
    background: $sidebar_hover;
    border: 1px solid $sidebar_border;
    border-radius: 10px;
    color: $sidebar_muted;
    font-family: "Consolas";
    font-size: 11px;
    padding: 4px 10px;
}
QPushButton[nav="true"] {
    background: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 8px;
    color: $sidebar_muted;
    padding: 9px 12px;
    text-align: left;
}
QPushButton[nav="true"]:hover {
    background: $sidebar_hover;
    color: $sidebar_text;
}
QPushButton[nav="true"]:focus {
    border: none;
    border-left: 3px solid $accent;
}
QPushButton[nav="true"]:checked {
    background: $sidebar_active;
    border-left: 3px solid $accent;
    color: $sidebar_text;
    font-weight: 600;
}
QPushButton[nav="true"][utility="true"] {
    font-size: 12px;
    padding: 8px 12px;
}

/* 排版层级 */
QLabel#PageTitle {
    color: $text;
    font-family: "Bahnschrift", "Microsoft YaHei UI", "Segoe UI";
    font-size: 26px;
    font-weight: 600;
}
QLabel#PageSubtitle {
    color: $text_secondary;
    font-size: 13px;
}
QLabel#SectionTitle {
    color: $text;
    font-size: 14px;
    font-weight: 600;
}
QLabel#ItemTitle {
    color: $text;
    font-size: 13px;
    font-weight: 600;
}
QLabel#DetailTitle {
    color: $text;
    font-size: 15px;
    font-weight: 600;
}
QLabel#DetailKey {
    color: $text_secondary;
    font-size: 12px;
}
QLabel#FieldLabel {
    color: $text;
    font-size: 13px;
    font-weight: 500;
}
QLabel#DetailValue {
    color: $text;
}
QLabel#Hint, QLabel#EmptyHint, QLabel#StatusLabel {
    color: $text_secondary;
}
QLabel#StatusLabel[error="true"] {
    color: $danger;
}
QLabel#EmptyTitle {
    color: $text;
    font-size: 18px;
    font-weight: 600;
}
QLabel#DangerText {
    color: $danger;
    font-weight: 600;
}
QLabel#WarningLabel {
    background: $warning_soft;
    border: 1px solid $warning_soft;
    border-left: 3px solid $warning;
    border-radius: 8px;
    color: $warning;
    font-weight: 600;
    padding: 9px 12px;
}
QLabel#LogTitle {
    color: $text_secondary;
    font-size: 12px;
    font-weight: 600;
}
QLabel#LogDot {
    background: $success;
    border-radius: 4px;
}
QLabel#AboutTitle {
    color: $text;
    font-family: "Bahnschrift", "Microsoft YaHei UI", "Segoe UI";
    font-size: 22px;
    font-weight: 600;
}
QLabel#VersionPill {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
    color: $text_secondary;
    font-family: "Consolas";
    font-size: 11px;
    padding: 3px 9px;
}

/* 按钮：默认次级，Primary 强调，Danger 描边 */
QPushButton {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    color: $text;
    padding: 7px 14px;
}
QPushButton:hover {
    background: $hover;
    border-color: $border_strong;
}
QPushButton:pressed {
    background: $selection;
}
QPushButton:focus {
    border-color: $accent;
}
QPushButton:disabled {
    background: $surface_alt;
    border-color: $border;
    color: $text_secondary;
}
QPushButton#Primary {
    background: $accent;
    border: 1px solid $accent;
    color: $on_accent;
    font-weight: 600;
}
QPushButton#Primary:hover {
    background: $accent_hover;
    border-color: $accent_hover;
}
QPushButton#Primary:pressed {
    background: $accent_hover;
}
QPushButton#Primary:focus {
    border-color: $on_accent;
}
QPushButton#Primary:disabled {
    background: $accent_soft;
    border-color: $accent_soft;
    color: $text_secondary;
}
QPushButton#Danger {
    background: transparent;
    border: 1px solid $danger;
    color: $danger;
}
QPushButton#Danger:hover {
    background: $danger_soft;
    border-color: $danger;
}
QPushButton#Danger:focus {
    border-color: $danger;
}
QPushButton#Danger:disabled {
    background: transparent;
    border-color: $border;
    color: $text_secondary;
}
QFrame#RunLogPanel QPushButton {
    background: transparent;
    border: 1px solid $border;
    border-radius: 6px;
    color: $text_secondary;
    font-size: 12px;
    padding: 3px 10px;
}
QFrame#RunLogPanel QPushButton:hover {
    background: $hover;
    border-color: $border_strong;
    color: $text;
}
QFrame#RunLogPanel QPushButton:focus {
    border-color: $accent;
}
QFrame#RunLogPanel QPushButton:checked {
    background: $selection;
    border-color: $accent;
    color: $text;
}

/* 输入与弹出层 */
QLineEdit {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    color: $text;
    padding: 7px 11px;
    selection-background-color: $selection;
    selection-color: $text;
}
QLineEdit:hover {
    border-color: $border_strong;
}
QLineEdit:focus {
    border-color: $accent;
}
QLineEdit:disabled {
    background: $surface_alt;
    color: $text_secondary;
}
QComboBox {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    color: $text;
    min-height: 18px;
    padding: 7px 11px;
    selection-background-color: $selection;
    selection-color: $text;
    /* Fusion 默认用菜单式弹窗，会忽略 maxVisibleItems；0 表示改用列表式弹窗 */
    combobox-popup: 0;
}
QComboBox:hover {
    border-color: $border_strong;
}
QComboBox:focus, QComboBox:on {
    border-color: $accent;
}
QComboBox:disabled {
    background: $surface_alt;
    color: $text_secondary;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: center right;
    background: transparent;
    border: none;
    width: 28px;
}
QComboBox::down-arrow {
    image: url("$chevron");
    width: 12px;
    height: 8px;
}
QComboBox QAbstractItemView {
    background: $surface;
    border: 1px solid $border;
    color: $text;
    outline: 0;
    padding: 4px;
    selection-background-color: $selection;
    selection-color: $text;
}
QCheckBox {
    color: $text;
    spacing: 8px;
}
QCheckBox::indicator {
    background: $surface;
    border: 1px solid $border_strong;
    border-radius: 4px;
    height: 16px;
    width: 16px;
}
QCheckBox::indicator:hover {
    border-color: $accent;
}
QCheckBox::indicator:checked {
    background: $accent;
    border-color: $accent;
    image: url("$check");
}
QPlainTextEdit#RunLog {
    background: $terminal_background;
    border: 1px solid $terminal_border;
    border-radius: 8px;
    color: $terminal_foreground;
    padding: 8px 10px;
    selection-background-color: $terminal_border;
    selection-color: $terminal_foreground;
}
QPlainTextEdit#RunLog QScrollBar::handle:vertical,
QPlainTextEdit#RunLog QScrollBar::handle:horizontal {
    background: $terminal_border;
}
QPlainTextEdit#RunLog QScrollBar::handle:vertical:hover,
QPlainTextEdit#RunLog QScrollBar::handle:horizontal:hover {
    background: $terminal_timestamp;
}

/* 标签页 */
QTabWidget::pane {
    background: $surface;
    border: 1px solid $border;
    border-radius: 10px;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    color: $text_secondary;
    padding: 8px 14px;
}
QTabBar::tab:hover {
    color: $text;
}
QTabBar::tab:selected {
    border-bottom: 2px solid $accent;
    color: $text;
    font-weight: 600;
}

/* 表格 */
QTableView {
    background: $surface;
    alternate-background-color: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
    color: $text;
    gridline-color: $border;
    outline: none;
    selection-background-color: $selection;
    selection-color: $text;
}
QTableView::item {
    border: none;
    padding-left: 12px;
    padding-right: 8px;
}
QHeaderView {
    background: transparent;
}
QHeaderView::section {
    background: $surface;
    border: none;
    border-bottom: 1px solid $border;
    color: $text_secondary;
    font-size: 12px;
    font-weight: 600;
    padding: 10px 8px;
}
/* 卡片与容器 */
QFrame#Card, QFrame#DetailPanel, QFrame#RunLogPanel {
    background: $surface;
    border: 1px solid $border;
    border-radius: 14px;
}
QFrame#HeroCard {
    background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 1, stop: 0 $surface, stop: 1 $accent_soft);
    border: 1px solid $border;
    border-radius: 14px;
}
QFrame#CommandBar {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
}
QFrame#SectionAccent {
    background: $accent;
    border: none;
    border-radius: 1px;
}
QFrame#Separator {
    background: $border;
    border: none;
    max-height: 1px;
}

/* 菜单与进度 */
QMenu {
    background: $surface;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 6px;
}
QMenu::item {
    border-radius: 6px;
    padding: 7px 22px 7px 12px;
}
QMenu::item:selected {
    background: $selection;
    color: $text;
}
QMenu::item:disabled {
    color: $text_secondary;
}
QMenu::separator {
    background: $border;
    height: 1px;
    margin: 4px 8px;
}
QProgressBar {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 4px;
    color: $text;
    text-align: center;
}
QProgressBar::chunk {
    background: $accent;
    border-radius: 3px;
}
QProgressBar#UsageBar {
    background: $surface_alt;
    border: none;
    border-radius: 2px;
}
QProgressBar#UsageBar::chunk {
    background: $accent;
    border-radius: 2px;
}

/* 滚动区域与滚动条 */
QScrollArea {
    background: transparent;
    border: none;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: $border_strong;
    border-radius: 3px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover {
    background: $text_secondary;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: $border_strong;
    border-radius: 3px;
    min-width: 30px;
}
QScrollBar::handle:horizontal:hover {
    background: $text_secondary;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QScrollBar::add-page, QScrollBar::sub-page {
    background: transparent;
}
"""
)


def _apply_palette(palette: Palette) -> QPalette:
    """让对话框、原生指示器与占位文字跟随设计令牌，避免主题割裂。"""
    result = QPalette()
    roles = {
        QPalette.ColorRole.Window: palette.window,
        QPalette.ColorRole.WindowText: palette.text,
        QPalette.ColorRole.Base: palette.surface,
        QPalette.ColorRole.AlternateBase: palette.surface_alt,
        QPalette.ColorRole.Text: palette.text,
        QPalette.ColorRole.Button: palette.surface,
        QPalette.ColorRole.ButtonText: palette.text,
        QPalette.ColorRole.BrightText: palette.on_accent,
        QPalette.ColorRole.Highlight: palette.selection,
        QPalette.ColorRole.HighlightedText: palette.text,
        QPalette.ColorRole.ToolTipBase: palette.surface,
        QPalette.ColorRole.ToolTipText: palette.text,
        QPalette.ColorRole.PlaceholderText: palette.text_secondary,
        QPalette.ColorRole.Mid: palette.border,
        QPalette.ColorRole.Dark: palette.border_strong,
        QPalette.ColorRole.Light: palette.surface_alt,
    }
    for role, value in roles.items():
        result.setColor(role, QColor(value))
    return result


def build_stylesheet(palette: Palette) -> str:
    chevron = _ASSETS / (
        "chevron-down-dark.svg" if palette is DARK else "chevron-down-light.svg"
    )
    tokens = {f"terminal_{name}": value for name, value in asdict(TERMINAL).items()}
    tokens["chevron"] = chevron.as_posix()
    tokens["check"] = (_ASSETS / "check.svg").as_posix()
    return _QSS.substitute(asdict(palette) | tokens)


def apply_theme(app: QApplication, theme: Theme) -> None:
    palette = palette_for(theme)
    app.setPalette(_apply_palette(palette))
    app.setStyleSheet(build_stylesheet(palette))
