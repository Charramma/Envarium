"""把任意线程的崩溃提示转回界面线程显示。"""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QThread, Signal, Slot
from PySide6.QtWidgets import QApplication, QMessageBox


class CrashNotifier(QObject):
    """在界面线程弹出未处理异常提示。"""

    _message_ready = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._message_ready.connect(self._show, Qt.ConnectionType.QueuedConnection)

    def notify(self, message: str) -> None:
        app = QApplication.instance()
        if app is not None and QThread.currentThread() is app.thread():
            self._show(message)
            return
        self._message_ready.emit(message)

    @Slot(str)
    def _show(self, message: str) -> None:
        QMessageBox.critical(None, "Envarium 发生错误", message)
