"""关于页：品牌信息、项目信息与第三方组件。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from envarium import __version__
from envarium.ui.widgets.page_header import PageHeader
from envarium.ui.widgets.section_card import SectionCard

_THIRD_PARTY = (
    ("PySide6 / Qt for Python", "LGPL-3.0"),
    ("platformdirs", "MIT"),
    ("pydantic", "MIT"),
)


class AboutPage(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        header = PageHeader("关于", "版本、项目与第三方组件")

        mark = QLabel("E")
        mark.setObjectName("BrandMark")
        mark.setFixedSize(40, 40)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name = QLabel("Envarium")
        name.setObjectName("AboutTitle")
        pill = QLabel(f"v{__version__}")
        pill.setObjectName("VersionPill")
        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(10)
        name_row.addWidget(name)
        name_row.addWidget(pill, 0, Qt.AlignmentFlag.AlignVCenter)
        name_row.addStretch(1)
        tagline = QLabel("统一发现与管理 Windows 上的 Python 环境。")
        tagline.setObjectName("PageSubtitle")
        tagline.setWordWrap(True)
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(4)
        brand_text.addLayout(name_row)
        brand_text.addWidget(tagline)
        hero = QFrame()
        hero.setObjectName("HeroCard")
        brand = QHBoxLayout(hero)
        brand.setContentsMargins(20, 18, 20, 18)
        brand.setSpacing(16)
        brand.addWidget(mark)
        brand.addLayout(brand_text, 1)

        info_card = SectionCard("项目信息")
        for key, value in (
            ("许可证", "MIT"),
            ("项目地址", "https://github.com/Charramma/Envarium"),
        ):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)
            key_label = QLabel(key)
            key_label.setObjectName("DetailKey")
            key_label.setFixedWidth(96)
            value_label = QLabel(value)
            value_label.setObjectName("DetailValue")
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(key_label)
            row.addWidget(value_label, 1)
            info_card.body.addLayout(row)

        third_card = SectionCard("第三方组件")
        for name_text, license_text in _THIRD_PARTY:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)
            component = QLabel(name_text)
            component.setObjectName("DetailValue")
            license_label = QLabel(license_text)
            license_label.setObjectName("Hint")
            row.addWidget(component)
            row.addStretch(1)
            row.addWidget(license_label)
            third_card.body.addLayout(row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(header)
        layout.addWidget(hero)
        layout.addWidget(info_card)
        layout.addWidget(third_card)
        layout.addStretch(1)
