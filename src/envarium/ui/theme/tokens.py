"""设计令牌：颜色与排版的唯一来源，Light / Dark 各一套。"""

from __future__ import annotations

from dataclasses import dataclass

from envarium.infrastructure.config_store import Theme


@dataclass(frozen=True, slots=True)
class Palette:
    """颜色语义分工：accent 只表示可交互，success / warning / danger 只表示状态，
    kind_* 是环境类型的分类色，三者互不混用。"""

    window: str
    surface: str
    surface_alt: str
    hover: str
    border: str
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
    kind_python: str
    kind_conda: str
    kind_venv: str


LIGHT = Palette(
    window="#f3f3f3",
    surface="#ffffff",
    surface_alt="#fafafa",
    hover="#ededed",
    border="#e0e0e0",
    text="#1b1b1b",
    text_secondary="#5f6570",
    accent="#0a6fd8",
    accent_hover="#0859b0",
    accent_soft="#e7f1fd",
    on_accent="#ffffff",
    selection="#dbe8fb",
    success="#0f7b0f",
    warning="#9d5d00",
    danger="#c42b1c",
    kind_python="#4356c4",
    kind_conda="#0a6f6b",
    kind_venv="#8a4fb5",
)

DARK = Palette(
    window="#1f1f1f",
    surface="#272727",
    surface_alt="#2b2b2b",
    hover="#333333",
    border="#3a3a3a",
    text="#f5f5f5",
    text_secondary="#a6a6a6",
    accent="#4cc2ff",
    accent_hover="#7ad1ff",
    accent_soft="#1d3b4d",
    on_accent="#0b1c26",
    selection="#24455f",
    success="#6ccb5f",
    warning="#fce100",
    danger="#ff99a4",
    kind_python="#8e9cf5",
    kind_conda="#3ecfbf",
    kind_venv="#c79bf0",
)


@dataclass(frozen=True, slots=True)
class TerminalPalette:
    """运行日志的固定终端配色：深灰底浅灰字，避免纯黑纯白刺眼。"""

    background: str
    foreground: str
    command: str
    info: str
    error: str
    timestamp: str
    border: str


TERMINAL = TerminalPalette(
    background="#1f2227",
    foreground="#d6d6d6",
    command="#7cc4ff",
    info="#9aa0a6",
    error="#ff8a80",
    timestamp="#7a828c",
    border="#33383f",
)


def palette_for(theme: Theme) -> Palette:
    return DARK if theme is Theme.DARK else LIGHT
