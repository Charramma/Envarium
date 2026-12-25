"""设计令牌：颜色与排版的唯一来源，Light / Dark 各一套。"""

from __future__ import annotations

from dataclasses import dataclass

from envarium.infrastructure.config_store import Theme


@dataclass(frozen=True, slots=True)
class Palette:
    """颜色语义分工：accent 只表示可交互，success / warning / danger 只表示状态，
    kind_* 是环境类型的分类色，三者互不混用。sidebar* 是深墨侧栏的专用配色。"""

    window: str
    surface: str
    surface_alt: str
    hover: str
    border: str
    border_strong: str
    text: str
    text_secondary: str
    accent: str
    accent_hover: str
    accent_soft: str
    on_accent: str
    selection: str
    success: str
    warning: str
    danger: str
    warning_soft: str
    danger_soft: str
    success_soft: str
    kind_python: str
    kind_conda: str
    kind_venv: str
    sidebar: str
    sidebar_text: str
    sidebar_muted: str
    sidebar_hover: str
    sidebar_active: str
    sidebar_border: str


LIGHT = Palette(
    window="#f4f2ed",
    surface="#ffffff",
    surface_alt="#faf8f4",
    hover="#efede6",
    border="#e4e0d8",
    border_strong="#cfcac0",
    text="#171b1f",
    text_secondary="#687078",
    accent="#2f5bff",
    accent_hover="#2449db",
    accent_soft="#e9eeff",
    on_accent="#ffffff",
    selection="#e3eaff",
    success="#13795b",
    warning="#a65a0a",
    danger="#c2372f",
    warning_soft="#fcf0df",
    danger_soft="#fbeae8",
    success_soft="#e6f4ee",
    kind_python="#3b5bdb",
    kind_conda="#0e8074",
    kind_venv="#7a4cdb",
    sidebar="#0e1a22",
    sidebar_text="#f1f5f3",
    sidebar_muted="#8fa2ac",
    sidebar_hover="#172a34",
    sidebar_active="#1c3644",
    sidebar_border="#1d2e38",
)

DARK = Palette(
    window="#0c1117",
    surface="#141b23",
    surface_alt="#19222c",
    hover="#1f2a36",
    border="#2a3644",
    border_strong="#3b4a5a",
    text="#e8eef4",
    text_secondary="#92a0ae",
    accent="#6e96ff",
    accent_hover="#8baaff",
    accent_soft="#1b2c4e",
    on_accent="#071224",
    selection="#213258",
    success="#4cc38a",
    warning="#f0b44c",
    danger="#ff8078",
    warning_soft="#2e2517",
    danger_soft="#331f20",
    success_soft="#152c24",
    kind_python="#8a9cff",
    kind_conda="#3fcbbe",
    kind_venv="#be9af5",
    sidebar="#080d13",
    sidebar_text="#e7eef4",
    sidebar_muted="#7e8c9b",
    sidebar_hover="#121c27",
    sidebar_active="#16283f",
    sidebar_border="#1a2530",
)


@dataclass(frozen=True, slots=True)
class TerminalPalette:
    """运行日志的固定终端配色：深墨底浅灰字，亮色只用于命令与错误。"""

    background: str
    foreground: str
    command: str
    info: str
    error: str
    timestamp: str
    border: str


TERMINAL = TerminalPalette(
    background="#10171e",
    foreground="#d5dee6",
    command="#7fb8ff",
    info="#8d9aa8",
    error="#ff8e86",
    timestamp="#647382",
    border="#22303c",
)


def palette_for(theme: Theme) -> Palette:
    return DARK if theme is Theme.DARK else LIGHT
