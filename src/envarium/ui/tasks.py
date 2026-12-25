"""把阻塞调用移出 GUI 线程的唯一入口。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, TypeVar

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal

from envarium.core.cancellation import CancelledError, CancelToken

logger = logging.getLogger(__name__)

T = TypeVar("T")


class JobHandle:
    """运行中任务的句柄。"""

    def __init__(self, token: CancelToken) -> None:
        self._token = token

    def cancel(self) -> None:
        self._token.cancel()


class _JobSignals(QObject):
    done = Signal(object)
    failed = Signal(object)
    cancelled = Signal()
    finished = Signal()
    line = Signal(str)


class _Job(QRunnable):
    def __init__(
        self,
        work: Callable[[CancelToken, Callable[[str], None]], Any],
        token: CancelToken,
    ) -> None:
        super().__init__()
        self.signals = _JobSignals()
        self._work = work
        self._token = token
        self.setAutoDelete(False)

    def run(self) -> None:
        try:
            self._token.raise_if_cancelled()
            result = self._work(self._token, self.signals.line.emit)
        except CancelledError:
            self.signals.cancelled.emit()
        except Exception as error:
            logger.exception("后台任务失败")
            self.signals.failed.emit(error)
        else:
            self.signals.done.emit(result)
        finally:
            self.signals.finished.emit()


class BackgroundRunner(QObject):
    """在独立线程池中执行工作函数，回调固定回到 GUI 线程。"""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._jobs: set[_Job] = set()

    def submit(
        self,
        work: Callable[[CancelToken], T],
        *,
        on_done: Callable[[T], None],
        on_error: Callable[[Exception], None] | None = None,
        on_cancelled: Callable[[], None] | None = None,
    ) -> JobHandle:
        """执行无输出的工作函数。"""
        return self._start(
            lambda cancel, _log: work(cancel),
            on_line=None,
            on_done=on_done,
            on_error=on_error,
            on_cancelled=on_cancelled,
        )

    def submit_stream(
        self,
        work: Callable[[Callable[[str], None], CancelToken], T],
        *,
        on_line: Callable[[str], None],
        on_done: Callable[[T], None],
        on_error: Callable[[Exception], None] | None = None,
        on_cancelled: Callable[[], None] | None = None,
    ) -> JobHandle:
        """执行会把过程日志逐行推给界面的工作函数。"""
        return self._start(
            lambda cancel, log: work(log, cancel),
            on_line=on_line,
            on_done=on_done,
            on_error=on_error,
            on_cancelled=on_cancelled,
        )

    def _start(
        self,
        work: Callable[[CancelToken, Callable[[str], None]], Any],
        *,
        on_line: Callable[[str], None] | None,
        on_done: Callable[[Any], None],
        on_error: Callable[[Exception], None] | None,
        on_cancelled: Callable[[], None] | None,
    ) -> JobHandle:
        token = CancelToken()
        job = _Job(work, token)
        if on_line is not None:
            job.signals.line.connect(on_line, Qt.ConnectionType.QueuedConnection)
        job.signals.done.connect(on_done, Qt.ConnectionType.QueuedConnection)
        if on_error is not None:
            job.signals.failed.connect(on_error, Qt.ConnectionType.QueuedConnection)
        if on_cancelled is not None:
            job.signals.cancelled.connect(on_cancelled, Qt.ConnectionType.QueuedConnection)
        job.signals.finished.connect(
            lambda: self._jobs.discard(job), Qt.ConnectionType.QueuedConnection
        )
        self._jobs.add(job)
        self._pool.start(job)
        return JobHandle(token)
