"""内容卡片：强调色标记 + 标题 + 可自由填充的正文布局。"""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget


class SectionCard(QFrame):
    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 14, 18, 16)
        outer.setSpacing(10)

        heading = QHBoxLayout()
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(8)
        accent = QFrame()
        accent.setObjectName("SectionAccent")
        accent.setFixedSize(3, 14)
        label = QLabel(title)
        label.setObjectName("SectionTitle")
        heading.addWidget(accent)
        heading.addWidget(label)
        heading.addStretch(1)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(8)
        outer.addLayout(heading)
        outer.addLayout(self.body)
        outer.addStretch(1)
