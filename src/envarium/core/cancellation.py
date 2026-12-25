"""长操作取消：跨层传递的取消信号。"""

from __future__ import annotations

import threading


class CancelledError(RuntimeError):
    """用户主动取消了长操作；不是失败，界面应提示已取消。"""

    def __init__(self, message: str = "操作已取消。") -> None:
        super().__init__(message)


class CancelToken:
    """线程安全的取消开关：界面调用 cancel()，后台工作在安全点检查。"""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled:
            raise CancelledError
