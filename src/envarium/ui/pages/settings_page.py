"""设置页：主题、默认终端、镜像源与日志。"""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from envarium.core.mirror_presets import MIRRORS, Mirror
from envarium.core.models import TerminalKind
from envarium.infrastructure.config_store import AppConfig, ConfigStore, Theme
from envarium.infrastructure.logging_setup import log_directory
from envarium.services.mirror_service import MirrorService
from envarium.ui.labels import TERMINAL_LABELS
from envarium.ui.tasks import BackgroundRunner
from envarium.ui.widgets.combo import ComboBox
from envarium.ui.widgets.page_header import PageHeader
from envarium.ui.widgets.section_card import SectionCard


class SettingsPage(QWidget):
    theme_changed = Signal(object)

    def __init__(
        self,
        config: AppConfig,
        config_store: ConfigStore,
        mirror_service: MirrorService,
        runner: BackgroundRunner,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._config_store = config_store
        self._mirror_service = mirror_service
        self._runner = runner
        self._mirrors = {mirror.key: mirror for mirror in MIRRORS}

        header = PageHeader("设置", "外观、终端、镜像源与日志")

        theme_label = QLabel("主题")
        theme_label.setObjectName("FieldLabel")
        theme_label.setFixedWidth(110)
        self._theme_combo = ComboBox()
        self._theme_combo.addItem("浅色", Theme.LIGHT)
        self._theme_combo.addItem("深色", Theme.DARK)
        self._theme_combo.setCurrentIndex(self._theme_combo.findData(config.theme))
        self._theme_combo.setFixedWidth(160)
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        theme_row = QHBoxLayout()
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(12)
        theme_row.addWidget(theme_label)
        theme_row.addWidget(self._theme_combo)
        theme_row.addStretch(1)
        theme_hint = QLabel("切换后立即生效，并保存为当前用户的默认主题。")
        theme_hint.setObjectName("Hint")
        theme_hint.setWordWrap(True)
        appearance_card = SectionCard("外观")
        appearance_card.body.addLayout(theme_row)
        appearance_card.body.addWidget(theme_hint)

        terminal_label = QLabel("默认终端")
        terminal_label.setObjectName("FieldLabel")
        terminal_label.setFixedWidth(110)
        self._terminal_combo = ComboBox()
        for kind in TerminalKind:
            self._terminal_combo.addItem(TERMINAL_LABELS[kind], kind)
        self._terminal_combo.setCurrentIndex(
            max(0, self._terminal_combo.findData(config.terminal))
        )
        self._terminal_combo.setFixedWidth(200)
        self._terminal_combo.currentIndexChanged.connect(self._on_terminal_changed)
        terminal_row = QHBoxLayout()
        terminal_row.setContentsMargins(0, 0, 0, 0)
        terminal_row.setSpacing(12)
        terminal_row.addWidget(terminal_label)
        terminal_row.addWidget(self._terminal_combo)
        terminal_row.addStretch(1)
        terminal_hint = QLabel("从环境页打开终端时使用的终端程序。")
        terminal_hint.setObjectName("Hint")
        terminal_hint.setWordWrap(True)
        terminal_card = SectionCard("终端")
        terminal_card.body.addLayout(terminal_row)
        terminal_card.body.addWidget(terminal_hint)

        mirror_hint = QLabel(
            "仅修改当前用户级配置（pip.ini 与用户级 .condarc），不修改系统级配置或 base 环境；"
            "应用前会自动备份，可随时恢复。"
        )
        mirror_hint.setObjectName("Hint")
        mirror_hint.setWordWrap(True)
        mirror_label = QLabel("镜像源")
        mirror_label.setObjectName("FieldLabel")
        mirror_label.setFixedWidth(110)
        self._mirror_combo = ComboBox()
        for mirror in MIRRORS:
            self._mirror_combo.addItem(mirror.label, mirror.key)
        self._mirror_combo.setFixedWidth(220)
        self._mirror_button = QPushButton("应用镜像源")
        self._mirror_button.clicked.connect(self._apply_mirror)
        self._mirror_restore_button = QPushButton("恢复原始配置")
        self._mirror_restore_button.setEnabled(mirror_service.backup_available())
        self._mirror_restore_button.clicked.connect(self._restore_mirror)
        self._mirror_status = QLabel()
        self._mirror_status.setObjectName("Hint")
        mirror_row = QHBoxLayout()
        mirror_row.setContentsMargins(0, 0, 0, 0)
        mirror_row.setSpacing(8)
        mirror_row.addWidget(mirror_label)
        mirror_row.addWidget(self._mirror_combo)
        mirror_row.addWidget(self._mirror_button)
        mirror_row.addWidget(self._mirror_restore_button)
        mirror_row.addStretch(1)
        mirror_card = SectionCard("镜像源")
        mirror_card.body.addWidget(mirror_hint)
        mirror_card.body.addLayout(mirror_row)
        mirror_card.body.addWidget(self._mirror_status)

        log_label = QLabel("日志目录")
        log_label.setObjectName("FieldLabel")
        log_label.setFixedWidth(110)
        log_path = QLabel(str(log_directory()))
        log_path.setObjectName("Hint")
        log_path.setWordWrap(True)
        log_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        open_logs_button = QPushButton("打开日志目录")
        open_logs_button.clicked.connect(self._open_log_dir)
        export_logs_button = QPushButton("导出诊断日志…")
        export_logs_button.clicked.connect(self._export_logs)
        log_row = QHBoxLayout()
        log_row.setContentsMargins(0, 0, 0, 0)
        log_row.setSpacing(12)
        log_row.addWidget(log_label)
        log_row.addWidget(log_path, 1)
        log_buttons = QHBoxLayout()
        log_buttons.setContentsMargins(0, 0, 0, 0)
        log_buttons.setSpacing(8)
        log_buttons.addStretch(1)
        log_buttons.addWidget(open_logs_button)
        log_buttons.addWidget(export_logs_button)
        log_card = SectionCard("日志")
        log_card.body.addLayout(log_row)
        log_card.body.addLayout(log_buttons)

        container = QWidget()
        cards = QVBoxLayout(container)
        cards.setContentsMargins(0, 0, 6, 0)
        cards.setSpacing(16)
        cards.addWidget(appearance_card)
        cards.addWidget(terminal_card)
        cards.addWidget(mirror_card)
        cards.addWidget(log_card)
        cards.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(container)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.addWidget(header)
        layout.addWidget(scroll, 1)

    def _on_theme_changed(self, index: int) -> None:
        # Qt 会把枚举还原为 str，这里收敛回 Theme
        theme = Theme(self._theme_combo.itemData(index))
        if theme == self._config.theme:
            return
        self._config = self._config_store.update(
            lambda config: config.model_copy(update={"theme": theme})
        )
        self.theme_changed.emit(theme)

    def _on_terminal_changed(self, index: int) -> None:
        terminal = TerminalKind(self._terminal_combo.itemData(index))
        if terminal == self._config.terminal:
            return
        self._config = self._config_store.update(
            lambda config: config.model_copy(update={"terminal": terminal})
        )

    def _set_mirror_busy(self, busy: bool) -> None:
        self._mirror_button.setEnabled(not busy)
        self._mirror_restore_button.setEnabled(
            not busy and self._mirror_service.backup_available()
        )

    def _apply_mirror(self) -> None:
        mirror = self._mirrors[self._mirror_combo.currentData()]
        self._set_mirror_busy(True)
        self._mirror_status.setText("正在写入镜像配置…")
        self._runner.submit(
            lambda _cancel: self._mirror_service.apply(mirror),
            on_done=lambda _result: self._mirror_done(mirror),
            on_error=self._mirror_failed,
        )

    def _mirror_done(self, mirror: Mirror) -> None:
        self._set_mirror_busy(False)
        self._mirror_status.setText(f"已应用：{mirror.label}")

    def _mirror_failed(self, error: Exception) -> None:
        self._set_mirror_busy(False)
        self._mirror_status.setText("镜像配置失败")
        QMessageBox.critical(self, "镜像配置失败", str(error))

    def _restore_mirror(self) -> None:
        answer = QMessageBox.question(
            self,
            "恢复原始配置",
            "将用应用前备份的文件还原 pip.ini 与用户级 .condarc，并删除备份。是否继续？",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._set_mirror_busy(True)
        self._mirror_status.setText("正在恢复原始配置…")
        self._runner.submit(
            lambda _cancel: self._mirror_service.restore(),
            on_done=lambda _result: self._mirror_restored(),
            on_error=self._mirror_restore_failed,
        )

    def _mirror_restored(self) -> None:
        self._set_mirror_busy(False)
        self._mirror_status.setText("已恢复原始配置")

    def _mirror_restore_failed(self, error: Exception) -> None:
        self._set_mirror_busy(False)
        self._mirror_status.setText("恢复原始配置失败")
        QMessageBox.critical(self, "恢复原始配置失败", str(error))

    def _open_log_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_directory())))

    def _export_logs(self) -> None:
        source = log_directory() / "envarium.log"
        if not source.exists():
            QMessageBox.information(self, "暂无日志", "当前还没有生成日志文件。")
            return
        target, _selected = QFileDialog.getSaveFileName(
            self,
            "导出诊断日志",
            str(Path.home() / "envarium-diagnostics.log"),
            "日志文件 (*.log)",
        )
        if not target:
            return
        shutil.copy2(source, target)
        QMessageBox.information(self, "已导出", f"诊断日志已保存到：\n{target}")
