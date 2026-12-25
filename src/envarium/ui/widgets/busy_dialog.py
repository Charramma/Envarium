"""模态忙碌对话框：为阻塞的长操作提供进度反馈与取消入口。"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class BusyDialog(QDialog):
    """不定长进度对话框。取消后保持打开，直到后台任务确认已中止。"""

    cancel_requested = Signal()

    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Envarium")
        self.setModal(True)
        self.setMinimumWidth(340)

        self._message = QLabel(label)
        self._message.setWordWrap(True)
        progress = QProgressBar()
        progress.setRange(0, 0)
        progress.setTextVisible(False)
        self._cancel_button = QPushButton("取消")
        self._cancel_button.clicked.connect(self._request_cancel)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self._cancel_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        layout.addWidget(self._message)
        layout.addWidget(progress)
        layout.addLayout(buttons)

    def mark_cancelling(self) -> None:
        self._message.setText("正在取消…")
        self._cancel_button.setEnabled(False)

    def reject(self) -> None:
        """按 Esc 或关闭窗口等同于点击取消，避免任务在后台失控。"""
        self._request_cancel()

    def _request_cancel(self) -> None:
        if not self._cancel_button.isEnabled():
            return
        self.cancel_requested.emit()
