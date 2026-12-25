"""左侧导航栏：品牌区、主导航、系统入口与版本徽标。"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class Sidebar(QWidget):
    page_selected = Signal(int)

    def __init__(
        self,
        items: Sequence[str],
        utilities: Sequence[str],
        version: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(216)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 20, 14, 16)
        layout.setSpacing(4)

        mark = QLabel("E")
        mark.setObjectName("BrandMark")
        mark.setFixedSize(40, 40)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("Envarium")
        title.setObjectName("AppTitle")
        subtitle = QLabel("Python 环境管理")
        subtitle.setObjectName("AppSubtitle")
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        brand_text.addWidget(title)
        brand_text.addWidget(subtitle)
        brand = QHBoxLayout()
        brand.setContentsMargins(0, 0, 0, 0)
        brand.setSpacing(10)
        brand.addWidget(mark)
        brand.addLayout(brand_text)
        brand.addStretch(1)
        layout.addLayout(brand)
        layout.addSpacing(20)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._group.idClicked.connect(self.page_selected)

        self._add_buttons(layout, items, 0)
        layout.addSpacing(18)
        divider = QFrame()
        divider.setObjectName("SidebarDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        layout.addSpacing(14)
        self._add_buttons(layout, utilities, len(items), utility=True)
        first = self._group.button(0)
        if first is not None:
            first.setChecked(True)

        layout.addStretch(1)
        badge = QLabel(f"v{version}")
        badge.setObjectName("VersionBadge")
        layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignLeft)

    def _add_buttons(
        self,
        layout: QVBoxLayout,
        texts: Sequence[str],
        offset: int,
        *,
        utility: bool = False,
    ) -> None:
        for position, text in enumerate(texts):
            button = QPushButton(text)
            button.setProperty("nav", True)
            if utility:
                button.setProperty("utility", True)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(button, offset + position)
            layout.addWidget(button)

    def select(self, index: int) -> None:
        button = self._group.button(index)
        if button is not None:
            button.setChecked(True)
            self.page_selected.emit(index)
