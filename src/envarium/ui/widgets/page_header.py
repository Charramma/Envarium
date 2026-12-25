"""统一的页面标题区：标题、副标题与右侧操作区。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget


class PageHeader(QWidget):
    def __init__(
        self, title: str, subtitle: str = "", parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(2)
        heading = QLabel(title)
        heading.setObjectName("PageTitle")
        text.addWidget(heading)
        if subtitle:
            hint = QLabel(subtitle)
            hint.setObjectName("PageSubtitle")
            hint.setWordWrap(True)
            text.addWidget(hint)
        layout.addLayout(text, 1)

        self._actions = QHBoxLayout()
        self._actions.setContentsMargins(0, 0, 0, 0)
        self._actions.setSpacing(8)
        self._actions.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(self._actions)

    def add_action(self, widget: QWidget) -> None:
        self._actions.addWidget(widget)
